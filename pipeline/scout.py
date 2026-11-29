"""0단계 영상에서 씬 찾기(결정 45): 유튜브 주소 하나에서 분석할 만한 씬과 프레임을 제안한다.

사람이 캡처를 떠서 올리던 일을 돕는 보조 장치다. 결과는 제안이고, 사람이 화면에서 확인한 뒤 올리기로 넘긴다.
영상 파일은 자료로 받지도 남기지도 않는다(결정 37): 받은 영상은 var/scout/<번호>/에만 두고 하루 뒤 지운다.
자료로 남는 것은 지금처럼 프레임 이미지 + 영상 주소 + 타임코드다.

절차(고정된 단계. LLM은 2 · 4에서만 부른다)
  0. 살펴보기(돈 안 듦): yt-dlp로 제목 · 채널 · 길이 · 챕터를 읽는다. 받을 형식을 고른다(720p 이하 · 영상 줄기만)
  1. 받기: 영상을 통째로 받는다(구간만 받기는 느려서 쓰지 않는다)
  2. 훑기: 볼 범위에서 프레임을 고르게(많아야 120장, 간격 3초 이상) 뽑아 12장 묶음 그림으로 만들고,
     LLM 1번이 구간 후보(분석할 만한 장면이 이어지는 구간)를 4개까지 고른다
  3. 좁히기: 구간 후보마다 앞뒤 3초를 더한 범위에서 프레임을 촘촘히(많아야 48장) 뽑아 6장 묶음 그림으로 만들고,
     ffmpeg로 화면 전환 시각을 잰다
  4. 고르기: 구간 후보마다 LLM 1번이 그 구간을 씬(같은 곳에서 같은 일이 이어지는 구간, 결정 10)으로 나누고,
     씬마다 본 프레임 가운데 분석에 쓸 2~6장을 번호로 고른다. 구간 후보 넷은 나란히 부른다
  5. 뽑기: 고른 시각의 프레임을 긴 변 1280 이하로 뽑는다

도구는 모두 uv가 깐 꾸러미에서 온다: yt-dlp(+ JS 실행기 deno), imageio-ffmpeg(ffmpeg 실행 파일). ffprobe는 없다.
받은 영상은 믿지 않는 자료다: 따로 둔 폴더에서 ffmpeg로만 읽고, 하위 프로세스에는 키 · 별칭 환경 변수를 넘기지 않는다.
"""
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

MAX_SPAN = 20 * 60          # LLM이 한 번에 보는 범위(초)
COARSE_MAX = 120            # 훑기 프레임 수의 상한
COARSE_MIN_STEP = 3         # 훑기 간격의 하한(초)
COARSE_SHEET = (4, 3, 384)  # 묶음 그림: 가로 칸 · 세로 칸 · 칸의 너비(px). 4 x 384 = 1536(LLM이 줄이지 않고 보는 크기 안)
FINE_MAX = 48               # 좁히기 프레임 수의 상한(구간 후보 하나). 47초까지는 1초 간격으로 본다
FINE_SHEET = (3, 2, 512)
FINE_MARGIN = 3             # 좁힐 때 씬의 앞뒤로 더 보는 초
MAX_SPANS = 4               # 훑기가 고르는 구간 후보의 수(= 고르기 호출 수의 상한)
MAX_SPAN_LEN = 180          # 구간 후보 하나의 길이 상한(초). 넘으면 앞쪽만 본다
MAX_SPLIT = 4               # 구간 후보 하나를 나누는 씬의 수
MAX_SCENES = 12             # 찾기 하나가 내는 씬의 수. 넘으면 뒤에 고른 구간의 씬부터 뺀다
MAX_FRAMES = 12             # 씬 하나의 프레임 수 상한(올리기의 상한과 같다)
FRAME_EDGE = 1280           # 뽑는 프레임의 긴 변
MAX_HEIGHT = 720
MAX_VIDEO_BYTES = 1500 * 1024 * 1024
VIDEO_TTL = 24 * 3600       # 받은 영상을 두는 시간(초)
META_TIMEOUT = 45
DOWNLOAD_TIMEOUT = 40 * 60
SCENE_CUT = 0.3             # ffmpeg 화면 전환 점수의 문턱

STATES = ("살펴봄", "줄 섬", "도는 중", "끝", "실패")
# 회당 어림(달러)의 기본값. 지난 기록(out/llm_calls.jsonl)에 같은 단계가 있으면 그 평균을 쓴다
# 회당 기본값(기록이 없을 때, 하한 · 상한 모두): 본 사이트 장부의 key 길(claude-sonnet-5-5, 2026-11-19~11-25)에서 가장 비쌌던
# 호출(훑기 0.068달러 n=5 · 고르기 0.069달러 n=17)을 올림(v0.12.2, B-0043. 그 전 0.05 · 0.06은 평균에 가까워 상한이 낮았다)
UNIT_USD = {"0 씬 훑기": 0.07, "0 씬 고르기": 0.07}


class ScoutError(Exception):
    pass


# ---------- 자리 ----------

def var_dir() -> Path:
    v = os.environ.get("TRIC_VAR")
    return Path(v) if v else ROOT / "var"


def tag(n: int) -> str:
    """찾기 번호의 이름(V003). LLM 호출 기록 · 작업 제목 · 바뀐 기록에 쓴다."""
    return f"V{int(n):03d}"


def tc(sec: float) -> str:
    """초 -> '01:27' · '01:02:52'(자료의 타임코드와 같은 꼴)."""
    s = max(0, int(round(sec)))
    h, m, s = s // 3600, s % 3600 // 60, s % 60
    return f"{h:02d}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def tc_sec(text: str) -> int | None:
    """'1:27' · '01:02:52' · '87' -> 초. 꼴이 틀리면 None."""
    t = (text or "").strip()
    if not re.fullmatch(r"\d{1,5}(:\d{1,2}){0,2}", t):
        return None
    n = 0
    for p in t.split(":"):
        n = n * 60 + int(p)
    return n


def video_id(url: str) -> str:
    """유튜브 주소에서 영상 번호만 뽑는다. 유튜브 주소가 아니면 빈 글."""
    u = (url or "").strip()
    if len(u) > 300 or not re.match(r"(?i)^(https?://)?([a-z0-9-]+\.)?(youtube\.com|youtu\.be)/", u):
        return ""
    m = YT_RE.search(u)
    return m.group(1) if m else ""


def watch_url(vid: str, t: float | None = None) -> str:
    return f"https://www.youtube.com/watch?v={vid}" + (f"&t={int(t)}s" if t is not None else "")


class Store:
    """찾기 기록: var/scout/<번호>/state.json. 서버(화면)와 작업(하위 프로세스)이 함께 읽고 쓴다(파일 잠금)."""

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
        """하루가 지난 영상 파일을 지운다(프레임 · 묶음 그림 · 기록은 남는다). 도는 중인 찾기는 건드리지 않는다. 지운 수."""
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
        """같은 영상 · 같은 범위 · 같은 주제 · 같은 메모로 이미 끝낸 찾기(다시 돌리지 않고 그것을 보인다)."""
        for st in self.all():
            if st.get("video") == vid and st.get("state") == "끝" and st.get("span") == span \
                    and st.get("topic") == topic and (st.get("hint") or "") == hint:
                return st
        return None


# ---------- 도구(yt-dlp · ffmpeg) ----------

def _env() -> dict:
    """하위 프로세스에 줄 환경: 가상환경의 bin(deno · yt-dlp)을 PATH 앞에. 키 · 별칭 따위는 넘기지 않는다."""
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
    # -I: 지금 폴더 · 사용자 설정에서 코드를 읽지 않는다. --ignore-config: 사용자 yt-dlp 설정을 읽지 않는다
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
    """받을 형식: 영상 줄기만(소리 없음) · 720p 이하 · h264를 먼저. 크기 상한을 넘으면 더 낮은 것."""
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
    """살펴보기(돈 안 듦): 제목 · 채널 · 길이 · 챕터 · 받을 형식. 영상은 받지 않는다."""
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
    """yt-dlp의 올린 날(20210927)을 2021-09-27로. 꼴이 다르면 그대로(v0.8.2)."""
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
    """영상의 t초 프레임 한 장을 jpg로. width를 주면 그 너비로, edge를 주면 긴 변이 그 이하가 되게."""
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
    """여러 시각의 프레임을 나란히 뽑는다. 뽑힌 것만 (시각, 파일)로."""
    def one(t):
        p = folder / f"f_{int(round(t * 10)):07d}.jpg"
        return (t, p) if grab(video, t, p, width=width) else None

    with ThreadPoolExecutor(max_workers=4) as ex:
        return [x for x in ex.map(one, times) if x]


def scene_cuts(video: Path, a: float, b: float) -> list[float]:
    """a~b초에서 ffmpeg가 잰 화면 전환 시각(영상 안의 초). 못 재면 빈 목록."""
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
    except TypeError:  # 옛 Pillow
        return ImageFont.load_default()


def make_sheets(frames: list[tuple[str, Path]], folder: Path, spec: tuple[int, int, int]) -> list[Path]:
    """프레임을 묶음 그림(jpg)으로. frames: (칸에 찍을 글, 파일). 칸마다 왼쪽 아래에 글을 찍는다."""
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


# ---------- LLM에 주는 글과 답의 꼴 ----------

COARSE_SYSTEM = (
    "너는 전통문화를 다룬 영상에서 고증 분석에 쓸 장면을 찾는 조수다. 영상에서 일정한 간격으로 뽑은 프레임의 묶음 그림을 보고, "
    "분석할 만한 장면이 이어지는 구간을 고른다. 화면에 보이는 것을 근거로 삼고, 확실하지 않은 것은 추정이라고 적는다. "
    "고증이 맞는지는 판단하지 않는다. 답은 주어진 JSON 스키마로만 내고, 모든 글은 한국어로 쓴다."
)

COARSE_GUIDE = f"""할 일

1. overview: 본 범위가 어떤 영상인지 두세 문장(장면이 어떻게 이어지는지, 짧게 이어 붙인 편집본인지 길게 찍은 것인지, 화면 자막이 있는지).
2. spans: 분석할 만한 장면이 이어지는 구간을 좋은 것부터 {MAX_SPANS}개까지. 다음 단계에서 구간마다 촘촘히 다시 보고 씬으로 나눈다.
   길이는 10초에서 2분쯤. 짧은 컷을 이어 붙인 영상이면 관련된 컷이 이어지는 구간을 하나로 잡는다(나누는 것은 다음 단계가 한다).
   고르는 기준: 그 구간에서 프레임을 뽑았을 때 서로 다른 요소(인물의 신분 · 복식 · 기물 · 의례의 절차 · 공간)가 여럿 식별될 것.
   사람이 적은 주제에 맞는 구간을 먼저 고른다. 사람이 짚은 지점이 있으면 그 지점을 포함하는 구간을 맨 앞에 둔다.
   피할 것: 제목 화면 · 안내 그림 · 인터뷰 · 객석만 보이는 구간 · 주제와 상관없는 구간. 서로 겹치는 구간.
   - start · end: 칸에 찍힌 시각으로 적는다(분:초 또는 시:분:초). 그 장면이 확실히 보이는 첫 프레임과 끝 프레임의 시각이다.
     프레임 사이에서 바뀐 것은 알 수 없으니 넘겨짚어 넓히지 않는다.
   - title: 구간의 짧은 이름(예: 초례상 앞에서 맞절).
   - what: 무슨 장면인가 한두 문장. 보이는 대로.
   - why: 왜 분석할 만한가. 식별될 만한 요소를 든다.
3. note: 확인하지 못한 것과 사람이 알아야 할 것(화질, 위아래 검은 띠, 자막이 가리는 것 등). 없으면 빈 글.

맞는 구간이 하나도 없으면 spans를 비우고 note에 까닭을 적는다."""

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

FINE_SYSTEM = (
    "너는 전통문화를 다룬 영상의 한 구간을 씬으로 나누고, 씬마다 고증 분석에 쓸 프레임을 고르는 조수다. 구간의 앞뒤를 촘촘히 뽑은 "
    "프레임의 묶음 그림을 본다. 보이는 대로만 적고, 확실하지 않은 것은 추정이라고 적는다. "
    "고증이 맞는지는 판단하지 않는다. 답은 주어진 JSON 스키마로만 내고, 모든 글은 한국어로 쓴다."
)

FINE_GUIDE = f"""할 일

1. scenes: 본 범위에 든 씬을 시간 순서대로 {MAX_SPLIT}개까지.
   씬 = 같은 곳에서 같은 일이 이어지는 구간이다. 화면이 바뀌어 장소나 하는 일이 달라지면 다른 씬으로 나눈다
   (짧은 컷을 이어 붙인 영상이면 컷 하나가 씬 하나일 수 있다). 같은 곳의 같은 일을 다른 각도에서 찍은 컷은 한 씬으로 묶는다.
   분석할 것이 없는 컷(객석 · 손 · 휴대전화 화면 · 안내 그림)은 씬으로 적지 않는다. 씬이 {MAX_SPLIT}개보다 많으면 분석할 것이 많은 씬을 남긴다.
   고를 프레임이 한 장뿐인 씬은 따로 적지 않는다(같은 곳의 같은 일이면 옆 씬에 붙이고, 아니면 뺀다).
   - start · end: 그 씬이 보이는 첫 프레임과 끝 프레임의 시각. 칸에 찍힌 시각 가운데서 고른다. 씬끼리 겹치지 않게.
   - title: 씬의 짧은 이름(예: 왕비 등단).
   - what: 무슨 장면인가 한두 문장. 보이는 대로.
   - procedure: 의례 절차의 이름을 알 수 있으면 적는다(화면 자막에서). 모르면 빈 글.
   - procedure_basis: 그 이름을 어디서 알았나(화면 자막 · 장면으로 추정). procedure가 비면 빈 글.
   - frames: 그 씬에서 분석에 쓸 프레임을 번호로. 한 씬에 2~6장(길게 이어지는 씬은 4~6장, 한두 컷뿐인 씬은 2~3장), 시간 순서대로.
     서로 다른 것이 보이게 고른다: 공간과 배치가 보이는 전경, 주요 인물의 전신, 복식의 세부, 기물, 동작.
     피한다: 흐린 프레임, 화면이 바뀌는 중이라 두 장면이 겹친 프레임, 주요 대상이 가려진 프레임, 거의 같은 프레임 둘.
     · n: 프레임 번호.  · shows: 그 프레임에 보이는 것 한 줄(보이는 대로. 확실하지 않으면 추정이라고).
2. note: 이 구간에서 확인하지 못한 것. 없으면 빈 글."""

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


# ---------- 답 다듬기 ----------

def clean_spans(raw: list[dict], a: int, b: int) -> list[dict]:
    """훑기의 답을 범위 안으로 다듬는다: 시각이 읽히지 않거나 범위 밖이면 빼고, 너무 길면 줄이고, 겹치면 뒤의 것을 뺀다."""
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
    """고르기의 답(구간 하나를 나눈 씬들)을 다듬는다. shown: 그 구간에서 LLM이 본 프레임의 시각(번호 1부터).
    프레임 번호가 없는 것 · 거듭 고른 것 · 다른 씬이 이미 쓴 것은 빼고, 프레임이 없는 씬은 뺀다.
    씬의 범위는 본 범위 안에서 읽히면 그것을, 아니면 고른 프레임이 걸친 범위를 쓴다(고른 프레임은 늘 범위 안에 든다)."""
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


# ---------- 어림 ----------

def estimate(reserved_usd: float = 0.0) -> dict:
    """찾기 한 번의 어림(화면의 어림 상자와 같은 꼴): 훑기 1번 + 고르기 0~4번(구간 후보마다 1번).
    하한은 훑기의 평균, 상한은 훑기 · 고르기 각각 가장 비쌌던 호출로(pipeline/estimate.py unit_costs, B-0043)."""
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
    if llm.off():   # LLM을 부르지 않는 사이트(견본, v0.8.4): 훑기는 늘 LLM이라 찾지 않는다(영상도 받지 않음)
        ok, why = False, llm.OFF_WHY
    detail = {"0 씬 훑기": (1, 1), "0 씬 고르기": (0, MAX_SPANS)}
    return {"route": route, "model": model, "unit_usd": unit, "unit_high_usd": high, "calls_min": 1, "calls_max": 1 + MAX_SPANS,
            "usd_min": round(lo, 3), "usd_max": round(hi, 3), "remaining_usd": rem, "remaining_text": rem_text,
            "reserved_usd": reserved, "allowed": ok, "why": why,
            "inputs": [{"input": "씬 찾기", "calls_min": 1, "calls_max": 1 + MAX_SPANS, "usd_min": round(lo, 3),
                        "usd_max": round(hi, 3), "detail": detail}]}


# ---------- 돌리기 ----------

def check_span(duration: int, start: str, end: str) -> tuple[int, int]:
    """사람이 적은 볼 구간을 초로. 비우면 영상 전체(20분까지만). 어긋나면 ScoutError."""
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
    """찾기 하나를 끝까지(받기 -> 훑기 -> 좁히기 -> 고르기 -> 뽑기). 작업(하위 프로세스)이 부른다."""
    from . import llm
    store = store or Store()
    st = store.get(n)
    if st is None:
        raise SystemExit(f"없는 찾기입니다: {n}")
    d = store.dir(n)
    with contextlib.suppress(Exception):  # 하루가 지난 다른 찾기의 영상을 먼저 치운다(디스크)
        store.sweep()
    say = lambda text: (print(f"[{tag(n)}] {text}", flush=True),  # noqa: E731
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

        # 훑기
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

        # 좁히기 · 고르기(구간 후보마다 LLM 1번, 나란히)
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

        # 씬을 시간 순서로 늘어놓고(겹치면 뒤의 것을 줄인다) 프레임을 뽑는다. 너무 많으면 뒤에 고른(덜 좋은) 구간의 씬부터 뺀다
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
    except BaseException as e:  # LLM 오류 · 끊김 따위: 기록에 남기고 그대로 올린다
        msg = _scrub(f"{type(e).__name__}: {e}")[:400]
        store.update(n, lambda s: s.update({"state": "실패", "stage": "", "error": msg, "ended": now()}))
        raise


# ---------- 사람이 고치기(영상이 남아 있는 동안) ----------

def _scene(st: dict, k: int) -> dict:
    sc = next((x for x in st.get("scenes") or [] if x.get("k") == k), None)
    if sc is None:
        raise ScoutError("없는 씬입니다")
    return sc


def _mark(x: dict, keep: set[int] | None) -> None:
    """화면에서 체크를 푼 프레임에 off를 단다(keep = 체크한 프레임의 차례, 1부터). None이면 그대로."""
    if keep is None:
        return
    for j, f in enumerate(x.get("frames") or [], 1):
        if j in keep:
            f.pop("off", None)
        else:
            f["off"] = True


def mark_off(store: Store, n: int, k: int, keep: set[int]) -> dict:
    """체크를 푼 프레임을 적어 둔다(v0.8.2: 프레임을 옮기거나 더해 화면을 다시 그려도 체크가 되살아나지 않게)."""
    return store.update(n, lambda s: _mark(_scene(s, k), keep))


def nudge(store: Store, n: int, k: int, i: int, delta: float, keep: set[int] | None = None) -> dict:
    """씬 k의 i번째 프레임을 delta초 옮겨 다시 뽑는다. keep: 그때 화면에서 체크한 프레임(옮긴 프레임은 체크를 그대로 둔다)."""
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
    """씬 k에 사람이 적은 시각의 프레임을 더한다(더한 프레임은 체크). keep: 그때 화면에서 체크한 프레임."""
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
