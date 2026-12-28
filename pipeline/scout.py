"""유튜브 영상에서 분석할 씬과 프레임을 제안한다."""
from __future__ import annotations

import contextlib
import fcntl
import json
import math
import os
import re
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from .common import ROOT, now, read_json, write_json

YT_RE = re.compile(r"(?:youtube\.com/(?:watch\?(?:[^#\s]*&)?v=|shorts/|embed/|live/)|youtu\.be/)([A-Za-z0-9_-]{11})(?![A-Za-z0-9_-])")
ID_RE = re.compile(r"[A-Za-z0-9_-]{11}")

MAX_SPAN = 20 * 60
COARSE_MAX = 120
COARSE_MIN_STEP = 3
COARSE_SHEET = (4, 3, 384)
FINE_MAX = 48
FINE_SHEET = (3, 2, 512)
FINE_MARGIN = 3
MAX_SPANS = 4
MAX_SPAN_LEN = 180
MAX_SPLIT = 4
MAX_SCENES = 12
MAX_FRAMES = 12
FRAME_EDGE = 1280
MAX_HEIGHT = 720
MAX_VIDEO_BYTES = 1500 * 1024 * 1024
VIDEO_TTL = 24 * 3600
META_TIMEOUT = 45
DOWNLOAD_TIMEOUT = 40 * 60
SCENE_CUT = 0.3

STATES = ("살펴봄", "줄 섬", "도는 중", "끝", "실패")
UNIT_USD = {"0 씬 훑기": 0.07, "0 씬 고르기": 0.07}


class ScoutError(Exception):
    pass


def var_dir() -> Path:
    v = os.environ.get("TRIC_VAR")
    return Path(v) if v else ROOT / "var"


def tag(n: int) -> str:
    return f"V{int(n):03d}"


def tc(sec: float) -> str:
    s = max(0, int(round(sec)))
    h, m, s = s // 3600, s % 3600 // 60, s % 60
    return f"{h:02d}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def tc_sec(text: str) -> int | None:
    t = (text or "").strip()
    if not re.fullmatch(r"\d{1,5}(:\d{1,2}){0,2}", t):
        return None
    n = 0
    for p in t.split(":"):
        n = n * 60 + int(p)
    return n


def video_id(url: str) -> str:
    u = (url or "").strip()
    if len(u) > 300 or not re.match(r"(?i)^(https?://)?([a-z0-9-]+\.)?(youtube\.com|youtu\.be)/", u):
        return ""
    m = YT_RE.search(u)
    return m.group(1) if m else ""


def watch_url(vid: str, t: float | None = None) -> str:
    return f"https://www.youtube.com/watch?v={vid}" + (f"&t={int(t)}s" if t is not None else "")


class Store:

    def __init__(self, var: Path | str | None = None, clock=time.time):
        self.home = Path(var) / "scout" if var else var_dir() / "scout"
        self.clock = clock

    def dir(self, n: int) -> Path:
        return self.home / f"{int(n):04d}"

    def get(self, n: int) -> dict | None:
        return read_json(self.dir(n) / "state.json")

    def all(self) -> list[dict]:
        out = []
        if self.home.is_dir():
            for d in sorted(self.home.iterdir(), reverse=True):
                if d.is_dir() and d.name.isdigit():
                    st = read_json(d / "state.json")
                    if st:
                        out.append(st)
        return out

    @contextlib.contextmanager
    def _lock(self):
        self.home.mkdir(parents=True, exist_ok=True)
        with open(self.home / ".lock", "w") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(f, fcntl.LOCK_UN)

    def create(self, by: str, vid: str, meta: dict) -> int:
        with self._lock():
            n = max((int(d.name) for d in self.home.iterdir() if d.is_dir() and d.name.isdigit()), default=0) + 1
            self.dir(n).mkdir(parents=True)
            write_json(self.dir(n) / "state.json", {
                "id": n, "by": by, "at": now(), "video": vid, "url": watch_url(vid), "meta": meta, "state": "살펴봄",
                "stage": "", "topic": [], "hint": "", "span": None, "job": None, "error": "", "overview": "", "note": "",
                "scenes": [], "video_file": "", "video_at": None, "uploaded": []})
        return n

    def update(self, n: int, fn) -> dict:
        with self._lock():
            st = self.get(n)
            if st is None:
                raise ScoutError(f"없는 찾기입니다: {n}")
            fn(st)
            write_json(self.dir(n) / "state.json", st)
            return st

    def video(self, n: int) -> Path | None:
        st = self.get(n) or {}
        p = self.dir(n) / st["video_file"] if st.get("video_file") else None
        return p if p and p.is_file() else None

    def sweep(self) -> int:
        k = 0
        for st in self.all():
            if st.get("state") in ("줄 섬", "도는 중") or not st.get("video_file"):
                continue
            p = self.dir(st["id"]) / st["video_file"]
            if not p.exists() or self.clock() - (st.get("video_at") or 0) > VIDEO_TTL:
                with contextlib.suppress(OSError):
                    p.unlink()
                self.update(st["id"], lambda s: s.update({"video_file": "", "video_gone": now()}))
                k += 1
        return k

    def same(self, vid: str, span, topic: list[str], hint: str) -> dict | None:
        for st in self.all():
            if st.get("video") == vid and st.get("state") == "끝" and st.get("span") == span \
                    and st.get("topic") == topic and (st.get("hint") or "") == hint:
                return st
        return None


def _env() -> dict:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("ANTHROPIC_", "TRIC_", "CLAUDE"))}
    env["PATH"] = str(Path(sys.executable).parent) + os.pathsep + env.get("PATH", "")
    return env


def ffmpeg() -> str:
    import imageio_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()


def _scrub(text: str) -> str:
    text = (text or "").replace(str(ROOT.resolve()), "<루트>").replace(str(Path.home()), "~")
    return re.sub(r"\s+", " ", text).strip()


def _ytdlp(args: list[str], timeout: int) -> subprocess.CompletedProcess:
    cmd = [sys.executable, "-I", "-m", "yt_dlp", "--ignore-config", "--no-playlist", "--no-warnings", *args]
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=_env(), cwd=str(Path.home()))
    except subprocess.TimeoutExpired:
        raise ScoutError(f"유튜브가 {timeout}초 안에 답하지 않았습니다")


def _yt_fail(p: subprocess.CompletedProcess, what: str) -> ScoutError:
    err = _scrub((p.stderr or "").strip().splitlines()[-1] if (p.stderr or "").strip() else "")[:300]
    hint = ""
    low = err.lower()
    if "sign in" in low or "bot" in low or "429" in low:
        hint = " 유튜브가 이 서버의 요청을 막은 것으로 보입니다. 이 영상은 캡처해서 ‘올리기’로 올리세요."
    elif "private" in low or "unavailable" in low or "removed" in low:
        hint = " 영상이 비공개이거나 없어졌습니다."
    return ScoutError(f"{what}: {err or f'오류 코드 {p.returncode}'}.{hint}")


def pick_format(formats: list[dict]) -> dict | None:
    cand = []
    for f in formats or []:
        h, vc = f.get("height"), f.get("vcodec") or "none"
        if vc == "none" or not h or h > MAX_HEIGHT or not f.get("format_id"):
            continue
        if (f.get("format_note") or "") == "storyboard" or (f.get("protocol") or "") == "mhtml":
            continue
        size = f.get("filesize") or f.get("filesize_approx") or 0
        cand.append({"format_id": str(f["format_id"]), "height": int(h), "width": int(f.get("width") or 0), "bytes": int(size),
                     "ext": f.get("ext") or "", "avc": vc.startswith("avc1"), "video_only": (f.get("acodec") or "none") == "none",
                     "tbr": float(f.get("tbr") or 0)})
    if not cand:
        return None
    ok = [c for c in cand if c["bytes"] <= MAX_VIDEO_BYTES] or [min(cand, key=lambda c: c["bytes"] or 1 << 62)]
    return max(ok, key=lambda c: (c["height"], c["avc"], c["video_only"], c["ext"] == "mp4", -c["tbr"]))


def fetch_meta(vid: str) -> dict:
    if not ID_RE.fullmatch(vid or ""):
        raise ScoutError("유튜브 영상 주소가 아닙니다")
    p = _ytdlp(["--skip-download", "--dump-single-json", watch_url(vid)], META_TIMEOUT)
    if p.returncode != 0 or not p.stdout.strip():
        raise _yt_fail(p, "영상 정보를 읽지 못했습니다")
    try:
        d = json.loads(p.stdout)
    except json.JSONDecodeError:
        raise ScoutError("영상 정보를 읽지 못했습니다")
    live = d.get("live_status") or ""
    if live in ("is_live", "is_upcoming", "post_live"):
        raise ScoutError("지금 중계 중이거나 아직 시작하지 않은 영상입니다. 다시보기가 올라온 뒤에 하세요")
    dur = int(d.get("duration") or 0)
    if dur <= 0:
        raise ScoutError("영상의 길이를 알 수 없습니다")
    fmt = pick_format(d.get("formats") or [])
    if fmt is None:
        raise ScoutError("받을 수 있는 영상 형식이 없습니다(720p 이하)")
    chapters = [{"start": int(c.get("start_time") or 0), "end": int(c.get("end_time") or 0), "title": str(c.get("title") or "")[:100]}
                for c in (d.get("chapters") or [])[:60]]
    return {"id": vid, "title": str(d.get("title") or "")[:200], "channel": str(d.get("channel") or d.get("uploader") or "")[:100],
            "upload_date": str(d.get("upload_date") or "")[:8], "duration": dur, "description": str(d.get("description") or "")[:600],
            "chapters": chapters, "live_status": live, "format": fmt, "checked": now()}


def ymd(v: str) -> str:
    v = str(v or "")
    return f"{v[:4]}-{v[4:6]}-{v[6:8]}" if re.fullmatch(r"\d{8}", v) else v


def download(vid: str, fmt: dict, dest: Path) -> Path:
    dest.mkdir(parents=True, exist_ok=True)
    for old in dest.glob("video.*"):
        old.unlink()
    p = _ytdlp(["-f", fmt["format_id"], "--max-filesize", str(MAX_VIDEO_BYTES + (100 << 20)), "--no-part",
                "-o", str(dest / "video.%(ext)s"), watch_url(vid)], DOWNLOAD_TIMEOUT)
    got = sorted(x for x in dest.glob("video.*") if x.is_file())
    if p.returncode != 0 or not got:
        raise _yt_fail(p, "영상을 받지 못했습니다")
    return got[0]


def grab(video: Path, t: float, out: Path, width: int | None = None, edge: int | None = None) -> bool:
    out.parent.mkdir(parents=True, exist_ok=True)
    if width:
        vf, q = f"scale={width}:-2", "4"
    else:
        e = edge or FRAME_EDGE
        vf, q = f"scale='if(gte(iw,ih),min({e},iw),-2)':'if(gte(iw,ih),-2,min({e},ih))'", "2"
    with contextlib.suppress(OSError):
        out.unlink()
    try:
        subprocess.run([ffmpeg(), "-v", "error", "-nostdin", "-y", "-ss", f"{max(0.0, float(t)):.2f}", "-i", str(video),
                        "-frames:v", "1", "-vf", vf, "-q:v", q, str(out)], capture_output=True, timeout=60, env=_env())
    except subprocess.TimeoutExpired:
        return False
    return out.is_file() and out.stat().st_size > 0


def grab_many(video: Path, times: list[float], folder: Path, width: int) -> list[tuple[float, Path]]:
    def one(t):
        p = folder / f"f_{int(round(t * 10)):07d}.jpg"
        return (t, p) if grab(video, t, p, width=width) else None

    with ThreadPoolExecutor(max_workers=4) as ex:
        return [x for x in ex.map(one, times) if x]


def scene_cuts(video: Path, a: float, b: float) -> list[float]:
    try:
        p = subprocess.run([ffmpeg(), "-hide_banner", "-nostdin", "-ss", f"{a:.2f}", "-t", f"{max(0.1, b - a):.2f}", "-i", str(video),
                            "-vf", f"select='gt(scene,{SCENE_CUT})',showinfo", "-an", "-f", "null", "-"],
                           capture_output=True, text=True, timeout=300, env=_env())
    except subprocess.TimeoutExpired:
        return []
    return sorted({round(a + float(x), 1) for x in re.findall(r"pts_time:([0-9.]+)", p.stderr or "")})[:60]


def _font(size: int):
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def make_sheets(frames: list[tuple[str, Path]], folder: Path, spec: tuple[int, int, int]) -> list[Path]:
    cols, rows, cw = spec
    per = cols * rows
    folder.mkdir(parents=True, exist_ok=True)
    for old in folder.glob("sheet_*.jpg"):
        old.unlink()
    if not frames:
        return []
    with Image.open(frames[0][1]) as im:
        ch = max(2, round(cw * im.height / im.width))
    font = _font(max(16, cw // 19))
    out = []
    for k in range(0, len(frames), per):
        chunk = frames[k:k + per]
        nrow = math.ceil(len(chunk) / cols)
        sheet = Image.new("RGB", (cols * cw, nrow * ch), (24, 24, 24))
        draw = ImageDraw.Draw(sheet)
        for i, (label, p) in enumerate(chunk):
            x, y = (i % cols) * cw, (i // cols) * ch
            with Image.open(p) as im:
                sheet.paste(im.convert("RGB").resize((cw, ch)), (x, y))
            box = draw.textbbox((0, 0), label, font=font)
            w, h = box[2] - box[0] + 10, box[3] - box[1] + 10
            draw.rectangle([x, y + ch - h, x + w, y + ch], fill=(0, 0, 0))
            draw.text((x + 5, y + ch - h + 3 - box[1]), label, fill=(255, 255, 255), font=font)
            draw.rectangle([x, y, x + cw - 1, y + ch - 1], outline=(24, 24, 24))
        p = folder / f"sheet_{len(out) + 1:02d}.jpg"
        sheet.save(p, "JPEG", quality=85)
        out.append(p)
    return out


COARSE_SYSTEM = "프레임 묶음을 보고 장면이 이어지는 구간을 고른다. 답은 주어진 JSON 스키마로만, 한국어로 낸다."

COARSE_GUIDE = f"""overview에 영상의 요약을, spans에 구간을 {MAX_SPANS}개까지 적는다. start와 end는 칸에 찍힌 시각이다."""

COARSE_SCHEMA = {
    "type": "object",
    "properties": {
        "overview": {"type": "string"},
        "spans": {"type": "array", "items": {"type": "object", "properties": {
            "start": {"type": "string"}, "end": {"type": "string"}, "title": {"type": "string"},
            "what": {"type": "string"}, "why": {"type": "string"},
        }, "required": ["start", "end", "title", "what", "why"]}},
        "note": {"type": "string"},
    },
    "required": ["overview", "spans", "note"],
}

FINE_SYSTEM = "구간을 씬으로 나누고 씬마다 프레임을 고른다. 답은 주어진 JSON 스키마로만, 한국어로 낸다."

FINE_GUIDE = f"""scenes에 씬을 시간 순서대로 {MAX_SPLIT}개까지 적는다. frames에는 고른 프레임의 번호를 적는다."""

FINE_SCHEMA = {
    "type": "object",
    "properties": {
        "scenes": {"type": "array", "items": {"type": "object", "properties": {
            "start": {"type": "string"}, "end": {"type": "string"}, "title": {"type": "string"}, "what": {"type": "string"},
            "procedure": {"type": "string"}, "procedure_basis": {"type": "string"},
            "frames": {"type": "array", "items": {"type": "object", "properties": {
                "n": {"type": "integer"}, "shows": {"type": "string"}}, "required": ["n", "shows"]}},
        }, "required": ["start", "end", "title", "what", "procedure", "procedure_basis", "frames"]}},
        "note": {"type": "string"},
    },
    "required": ["scenes", "note"],
}


def coarse_prompt(st: dict, a: int, b: int, step: int, n_frames: int, n_sheets: int) -> str:
    m = st["meta"]
    cols, rows, _ = COARSE_SHEET
    ch = " / ".join(f"{tc(c['start'])} {c['title']}" for c in m.get("chapters") or []) or "없음"
    return "\n".join([
        "영상 정보(유튜브에 적힌 것이다. 화면과 다를 수 있다)",
        f"- 제목: {m.get('title', '')}",
        f"- 채널: {m.get('channel', '')} · 올린 날: {m.get('upload_date', '')} · 길이: {tc(m.get('duration', 0))}",
        f"- 설명(앞부분): {(m.get('description') or '없음').strip()}",
        f"- 챕터: {ch}",
        "",
        "사람이 적은 것",
        f"- 주제: {' · '.join(st.get('topic') or []) or '적지 않음'}",
        f"- 짚은 지점 · 메모: {st.get('hint') or '없음'}",
        "",
        f"본 범위: {tc(a)} ~ {tc(b)}. {step}초 간격으로 뽑은 프레임 {n_frames}장을 묶음 그림 {n_sheets}장으로 시간 순서대로 붙였다.",
        f"묶음 그림 하나에 프레임이 {cols * rows}장까지 들어 있다(왼쪽 위에서 오른쪽으로, 그다음 아랫줄). "
        "칸마다 왼쪽 아래에 그 프레임의 영상 안 시각이 찍혀 있다.",
        "",
        COARSE_GUIDE,
    ])


def fine_prompt(sp: dict, a: float, b: float, step: float, n_frames: int, n_sheets: int, cuts: list[float], topic: list[str]) -> str:
    cols, rows, _ = FINE_SHEET
    return "\n".join([
        "앞 단계에서 고른 구간 하나를 촘촘히 다시 본다.",
        f"- 구간: {tc(sp['start'])} ~ {tc(sp['end'])} 「{sp.get('title', '')}」",
        f"- 앞 단계의 설명: {sp.get('what', '')}",
        f"- 사람이 적은 주제: {' · '.join(topic) or '적지 않음'}",
        f"- 본 범위: {tc(a)} ~ {tc(b)}. {step:g}초 간격으로 뽑은 프레임 {n_frames}장(번호 1~{n_frames})을 묶음 그림 {n_sheets}장으로 붙였다.",
        f"- ffmpeg가 잰 화면 전환 시각(참고): {', '.join(tc(x) for x in cuts) or '없음'}",
        f"묶음 그림 하나에 프레임이 {cols * rows}장까지 들어 있다(왼쪽 위에서 오른쪽으로, 그다음 아랫줄). "
        "칸마다 왼쪽 아래에 '번호 · 시각'이 찍혀 있다.",
        "",
        FINE_GUIDE,
    ])


def clean_spans(raw: list[dict], a: int, b: int) -> list[dict]:
    out: list[dict] = []
    for x in raw or []:
        s, e = tc_sec(str(x.get("start", ""))), tc_sec(str(x.get("end", "")))
        if s is None or e is None:
            continue
        s, e = max(a, s), min(b, e)
        if e < s:
            continue
        e = min(e, s + MAX_SPAN_LEN)
        if any(s <= o["end"] and e >= o["start"] for o in out):
            continue
        out.append({"start": s, "end": e, "title": str(x.get("title", ""))[:100], "what": str(x.get("what", ""))[:600],
                    "why": str(x.get("why", ""))[:600]})
        if len(out) >= MAX_SPANS:
            break
    return out


def clean_split(raw: list[dict], shown: list[float], sp: dict, c: int) -> list[dict]:
    lo, hi = int(shown[0]), int(math.ceil(shown[-1]))
    used: set[int] = set()
    out = []
    for x in raw or []:
        picks = []
        for f in x.get("frames") or []:
            i = f.get("n")
            if not isinstance(i, int) or not 1 <= i <= len(shown) or i in used:
                continue
            used.add(i)
            picks.append({"t": shown[i - 1], "shows": str(f.get("shows", ""))[:300]})
        picks = sorted(picks, key=lambda f: f["t"])[:MAX_FRAMES]
        if not picks:
            continue
        s, e = tc_sec(str(x.get("start", ""))), tc_sec(str(x.get("end", "")))
        if s is None or e is None or not lo <= s <= e <= hi:
            s, e = int(picks[0]["t"]), int(math.ceil(picks[-1]["t"]))
        s, e = min(s, int(picks[0]["t"])), max(e, int(math.ceil(picks[-1]["t"])))
        out.append({"start": s, "end": e, "title": str(x.get("title", ""))[:100] or sp.get("title", ""),
                    "what": str(x.get("what", ""))[:600], "why": sp.get("why", ""), "procedure": str(x.get("procedure", ""))[:100],
                    "procedure_basis": str(x.get("procedure_basis", ""))[:200], "span": c, "picks": picks})
        if len(out) >= MAX_SPLIT:
            break
    return out


def coarse_times(a: int, b: int) -> tuple[int, list[int]]:
    step = max(COARSE_MIN_STEP, math.ceil((b - a) / COARSE_MAX))
    return step, list(range(a, max(a + 1, b), step))


def fine_times(s: int, e: int, lo: int, hi: int) -> tuple[float, list[float]]:
    a, b = max(lo, s - FINE_MARGIN), min(hi, e + FINE_MARGIN)
    span = max(1, b - a)
    step = max(1, math.ceil(span / (FINE_MAX - 1)))
    ts = [float(t) for t in range(a, b + 1, step)]
    return float(step), ts


def frame_name(k: int, t: float) -> str:
    return f"frames/K{k:02d}_{int(round(t * 10)):07d}.jpg"


def estimate(reserved_usd: float = 0.0) -> dict:
    from . import estimate as est
    from . import llm
    route, model = llm.route_and_model()
    unit, high = est.unit_costs(defaults=UNIT_USD)
    lo = unit["0 씬 훑기"]
    hi = high["0 씬 훑기"] + high["0 씬 고르기"] * MAX_SPANS
    rem, rem_text = est.remaining()
    reserved = round(max(0.0, float(reserved_usd or 0)), 3)
    free = None if rem is None else rem - reserved
    ok = free is None or hi * 1.5 <= free
    why = "" if ok else f"예상 비용 상한의 1.5배({hi * 1.5:.2f}달러)가 남은 돈({(free if free is not None else 0):.2f}달러)보다 큽니다"
    if llm.off():
        ok, why = False, llm.OFF_WHY
    detail = {"0 씬 훑기": (1, 1), "0 씬 고르기": (0, MAX_SPANS)}
    return {"route": route, "model": model, "unit_usd": unit, "unit_high_usd": high, "calls_min": 1, "calls_max": 1 + MAX_SPANS,
            "usd_min": round(lo, 3), "usd_max": round(hi, 3), "remaining_usd": rem, "remaining_text": rem_text,
            "reserved_usd": reserved, "allowed": ok, "why": why,
            "inputs": [{"input": "씬 찾기", "calls_min": 1, "calls_max": 1 + MAX_SPANS, "usd_min": round(lo, 3),
                        "usd_max": round(hi, 3), "detail": detail}]}


def check_span(duration: int, start: str, end: str) -> tuple[int, int]:
    s_txt, e_txt = (start or "").strip(), (end or "").strip()
    if not s_txt and not e_txt:
        if duration > MAX_SPAN:
            raise ScoutError(f"영상이 {tc(duration)}로 깁니다. 볼 구간을 {MAX_SPAN // 60}분 안으로 적으세요")
        return 0, duration
    a = tc_sec(s_txt) if s_txt else 0
    b = tc_sec(e_txt) if e_txt else None
    if a is None or (e_txt and b is None):
        raise ScoutError("볼 구간은 분:초 또는 시:분:초 형식으로 적으세요(예: 48:00 ~ 62:00)")
    if b is None:
        b = min(duration, a + MAX_SPAN)
    b = min(b, duration)
    if a >= b:
        raise ScoutError(f"볼 구간의 시작이 끝보다 뒤이거나 영상 길이({tc(duration)}) 밖입니다")
    if b - a > MAX_SPAN:
        raise ScoutError(f"볼 구간은 한 번에 {MAX_SPAN // 60}분까지입니다(지금 {tc(b - a)})")
    if b - a < 6:
        raise ScoutError("볼 구간은 6초 이상이어야 합니다")
    return a, b


def run(n: int, store: Store | None = None) -> dict:
    from . import llm
    store = store or Store()
    st = store.get(n)
    if st is None:
        raise SystemExit(f"없는 찾기입니다: {n}")
    d = store.dir(n)
    with contextlib.suppress(Exception):
        store.sweep()
    say = lambda text: (print(f"[{tag(n)}] {text}", flush=True),
                        store.update(n, lambda s: s.update({"state": "도는 중", "stage": text})))
    try:
        if not st.get("span"):
            raise ScoutError("볼 구간이 정해지지 않았습니다")
        a, b = st["span"]
        video = store.video(n)
        if video is None:
            fmt = st["meta"]["format"]
            say(f"영상 받는 중({fmt.get('height')}p" + (f", {fmt['bytes'] / 1e6:.0f}MB" if fmt.get("bytes") else "") + ")")
            t0 = time.time()
            video = download(st["video"], fmt, d)
            store.update(n, lambda s: s.update({"video_file": video.name, "video_at": store.clock(),
                                                "video_bytes": video.stat().st_size}))
            print(f"  받음: {video.stat().st_size / 1e6:.1f}MB · {time.time() - t0:.0f}초", flush=True)

        step, times = coarse_times(a, b)
        say(f"훑는 중: {tc(a)}~{tc(b)}에서 {step}초 간격 프레임 {len(times)}장")
        shutil.rmtree(d / "coarse", ignore_errors=True)
        got = grab_many(video, [float(t) for t in times], d / "coarse", COARSE_SHEET[2])
        if len(got) < 2:
            raise ScoutError("영상에서 프레임을 뽑지 못했습니다(영상 파일이 깨졌거나 볼 구간이 영상 밖입니다)")
        sheets = make_sheets([(tc(t), p) for t, p in got], d / "coarse", COARSE_SHEET)
        prompt = coarse_prompt(st, a, b, step, len(got), len(sheets))
        say(f"LLM이 구간을 고르는 중(묶음 그림 {len(sheets)}장)")
        res = llm.call(d / "llm" / "coarse.json", COARSE_SYSTEM, prompt, sheets, COARSE_SCHEMA, label=f"0 씬 훑기 {tag(n)}")
        spans = clean_spans(res.get("spans") or [], a, b)
        print(f"  구간 후보 {len(spans)}개: " + ", ".join(f"{tc(x['start'])}~{tc(x['end'])}" for x in spans), flush=True)

        shutil.rmtree(d / "fine", ignore_errors=True)
        shutil.rmtree(d / "frames", ignore_errors=True)
        for old in (d / "llm").glob("fine_C*.json"):
            old.unlink()
        dur = int(st["meta"]["duration"])
        topic = st.get("topic") or []

        def split(c: int, sp: dict) -> tuple[list[dict], str]:
            fstep, ftimes = fine_times(sp["start"], sp["end"], 0, max(0, dur - 1))
            folder = d / "fine" / f"C{c:02d}"
            fgot = grab_many(video, ftimes, folder, FINE_SHEET[2])
            if len(fgot) < 2:
                return [], "이 구간에서 프레임을 뽑지 못했습니다"
            fsheets = make_sheets([(f"{i} · {tc(t)}", p) for i, (t, p) in enumerate(fgot, 1)], folder, FINE_SHEET)
            cuts = scene_cuts(video, fgot[0][0], fgot[-1][0])
            fp = fine_prompt(sp, fgot[0][0], fgot[-1][0], fstep, len(fgot), len(fsheets), cuts, topic)
            fres = llm.call(d / "llm" / f"fine_C{c:02d}.json", FINE_SYSTEM, fp, fsheets, FINE_SCHEMA,
                            label=f"0 씬 고르기 C{c:02d} {tag(n)}")
            return clean_split(fres.get("scenes") or [], [t for t, _ in fgot], sp, c), str(fres.get("note", ""))[:600]

        if spans:
            say(f"구간 {len(spans)}개를 씬으로 나누고 프레임을 고르는 중")
        with ThreadPoolExecutor(max_workers=MAX_SPANS) as ex:
            parts = list(ex.map(lambda x: split(*x), enumerate(spans, 1)))
        for sp, (_, note) in zip(spans, parts):
            sp["note"] = note

        found_all = [x for found, _ in parts for x in found]
        while len(found_all) > MAX_SCENES:
            found_all.remove(max(found_all, key=lambda x: (x["span"], x["start"])))
        scenes: list[dict] = []
        for sc in sorted(found_all, key=lambda x: (x["start"], x["end"])):
            if scenes and sc["start"] <= scenes[-1]["end"]:
                sc["picks"] = [f for f in sc["picks"] if f["t"] > scenes[-1]["end"]]
                if not sc["picks"]:
                    continue
                sc["start"] = max(scenes[-1]["end"] + 1, min(sc["start"], int(sc["picks"][0]["t"])))
            scenes.append(sc)
        say(f"씬 {len(scenes)}개의 프레임을 뽑는 중")
        for k, sc in enumerate(scenes, 1):
            frames = []
            for f in sc.pop("picks"):
                name = frame_name(k, f["t"])
                if grab(video, f["t"], d / name):
                    with Image.open(d / name) as im:
                        w, h = im.size
                    frames.append({"t": f["t"], "file": name, "shows": f["shows"], "width": w, "height": h, "by": "LLM"})
            sc.update({"k": k, "frames": frames})
            print(f"  씬 {k}: {tc(sc['start'])}~{tc(sc['end'])} {sc['title']} · 프레임 {len(frames)}장", flush=True)
        return store.update(n, lambda s: s.update({
            "state": "끝", "stage": "", "error": "", "ended": now(), "overview": str(res.get("overview", ""))[:1000],
            "note": str(res.get("note", ""))[:1000], "spans": spans, "scenes": scenes,
            "coarse": {"step": step, "frames": len(got), "sheets": len(sheets)}}))
    except ScoutError as e:
        store.update(n, lambda s: s.update({"state": "실패", "stage": "", "error": str(e), "ended": now()}))
        print(f"실패: {e}", file=sys.stderr, flush=True)
        raise SystemExit(1)
    except BaseException as e:
        msg = _scrub(f"{type(e).__name__}: {e}")[:400]
        store.update(n, lambda s: s.update({"state": "실패", "stage": "", "error": msg, "ended": now()}))
        raise


def _scene(st: dict, k: int) -> dict:
    sc = next((x for x in st.get("scenes") or [] if x.get("k") == k), None)
    if sc is None:
        raise ScoutError("없는 씬입니다")
    return sc


def _mark(x: dict, keep: set[int] | None) -> None:
    if keep is None:
        return
    for j, f in enumerate(x.get("frames") or [], 1):
        if j in keep:
            f.pop("off", None)
        else:
            f["off"] = True


def mark_off(store: Store, n: int, k: int, keep: set[int]) -> dict:
    return store.update(n, lambda s: _mark(_scene(s, k), keep))


def nudge(store: Store, n: int, k: int, i: int, delta: float, keep: set[int] | None = None) -> dict:
    video = store.video(n)
    if video is None:
        raise ScoutError("받은 영상을 이미 지웠습니다(받고 하루 뒤에 지웁니다). 같은 주소로 다시 찾으면 됩니다")
    st = store.get(n)
    sc = _scene(st, k)
    if not 1 <= i <= len(sc["frames"]):
        raise ScoutError("없는 프레임입니다")
    dur = int(st["meta"]["duration"])
    t = round(min(max(0.0, sc["frames"][i - 1]["t"] + delta), max(0.0, dur - 0.5)), 1)
    if any(abs(f["t"] - t) < 0.05 for j, f in enumerate(sc["frames"], 1) if j != i):
        raise ScoutError(f"{tc(t)}의 프레임은 이미 있습니다")
    name = frame_name(k, t)
    if not grab(video, t, store.dir(n) / name):
        raise ScoutError(f"{tc(t)}의 프레임을 뽑지 못했습니다")
    with Image.open(store.dir(n) / name) as im:
        w, h = im.size

    def fn(s):
        _mark(_scene(s, k), keep)
        f = _scene(s, k)["frames"][i - 1]
        f.update({"t": t, "file": name, "width": w, "height": h, "by": "사람", "shows": f.get("shows", "")})
        _scene(s, k)["frames"].sort(key=lambda x: x["t"])
    return store.update(n, fn)


def add_frame(store: Store, n: int, k: int, text: str, keep: set[int] | None = None) -> dict:
    video = store.video(n)
    if video is None:
        raise ScoutError("받은 영상을 이미 지웠습니다(받고 하루 뒤에 지웁니다). 같은 주소로 다시 찾으면 됩니다")
    st = store.get(n)
    sc = _scene(st, k)
    t = tc_sec(text)
    if t is None or t >= int(st["meta"]["duration"]):
        raise ScoutError("더할 시각은 영상 안의 분:초로 적으세요")
    if len(sc["frames"]) >= MAX_FRAMES:
        raise ScoutError(f"프레임은 씬 하나에 {MAX_FRAMES}장까지입니다")
    if any(abs(f["t"] - t) < 0.05 for f in sc["frames"]):
        raise ScoutError(f"{tc(t)}의 프레임은 이미 있습니다")
    name = frame_name(k, float(t))
    if not grab(video, float(t), store.dir(n) / name):
        raise ScoutError(f"{tc(t)}의 프레임을 뽑지 못했습니다")
    with Image.open(store.dir(n) / name) as im:
        w, h = im.size

    def fn(s):
        x = _scene(s, k)
        _mark(x, keep)
        x["frames"].append({"t": float(t), "file": name, "shows": "", "width": w, "height": h, "by": "사람"})
        x["frames"].sort(key=lambda f: f["t"])
    return store.update(n, fn)
