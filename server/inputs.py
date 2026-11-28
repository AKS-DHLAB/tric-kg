"""입력 다루기: 웹에서 올리기(결정 8 · 14 · 36 · 37 · 65), 입력 목록, 갈래 바꾸기(17), 사람 칸 고치기(65).

입력 하나는 폴더 하나다(지원 입력 형태 3절): meta.json + images/ + text/. 원본 자리는 둘이다.
  표준입력/<id>/   개발 내내 쓰는 표준 입력
  올린입력/<id>/   웹으로 올린 입력(결정 38의 added_by · added_at)
파이프라인은 이 폴더를 data/<id>/input/으로 복사해 돈다(1단계 stage_input).

올리기는 세 번에 나눠 받는다. PHP 래퍼가 multipart를 넘기지 못하므로(php://input이 비어 옴) 파일은 한 번에 하나씩
본문 그대로(application/octet-stream) 받는다.
  1. 시작: 종류를 받아 임시 자리(var/uploads/<표>/)를 짓는다
  2. 파일: 이미지 하나(8 MiB까지). 꼴(jpg · png · webp)과 열리는지를 확인하고 크기를 잰다
  3. 마침: 칸을 받아 meta.json을 쓰고 입력 id를 붙여 올린입력/<id>/로 옮긴다
영상 파일은 받지 않는다(결정 37): 프레임 이미지 + 유튜브 주소 + 타임코드.

중복(결정 40의 6): 이미지마다 sha256 지문을 두고, 마칠 때 이미 있는 자료와 비교한다. 내용이 통째로 같으면(모든 이미지 · 같은 글 본문 ·
같은 AKS 주소 목록) 받지 않고, 일부만 겹치면(이미지 몇 장 · 같은 영상의 겹치는 구간 · 같은 출처 주소 · 주소 몇 개) 알린 뒤
"그래도 올리기"(force)를 받는다. 지운 자료는 비교하지 않는다.

지우기(결정 40의 3): 지우지 않고 보관/지운-자료/<id>-<때>/로 옮긴다(원본 + data/<id>). 번호는 다시 쓰지 않는다
(var/inputs/removed.jsonl). 되살리기는 명령줄(도구/자료-되살리기.py).
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import re
import secrets
import shutil
import threading
import time
from pathlib import Path

from PIL import Image

from pipeline.common import (
    DATA,
    EVENT_NATURE,
    INPUTS,
    ROOT,
    append_jsonl,
    read_json,
    records_event,
    read_jsonl,
    write_json,
)

UPLOADS = ROOT / "올린입력"
TRASH = ROOT / "보관" / "지운-자료"
MAX_FILE = 8 * 1024 * 1024          # 래퍼(index.php)의 MAX_BODY와 같다
MAX_FILES = 12
DRAFT_TTL = 24 * 3600
IMG_MAGIC = [(b"\xff\xd8\xff", "jpg"), (b"\x89PNG\r\n\x1a\n", "png")]
TC_RE = re.compile(r"^\d{1,2}(:\d{2}){1,2}$")
URL_RE = re.compile(r"^https?://[^\s<>\"'{}|\\^`]{3,500}$")  # RDF(주소 꼴)로 옮길 수 없는 글자는 받지 않는다
MAX_PIXELS = 40_000_000  # 한 장의 화소 수(풀었을 때 메모리. 4천만 화소면 RGB 120MB쯤)

# 종류(결정 36)와 갈래의 기본값(결정 15)
KINDS = {
    "S1": {"name": "영상 씬", "roles": ["대상"], "images": True, "timecode": True, "scene": True},
    "S2": {"name": "캡처 묶음", "roles": ["대상"], "images": True, "timecode": True, "scene": True},
    "E1": {"name": "회화 · 도설 이미지", "roles": ["대상", "근거"], "images": True},
    "E2": {"name": "유물 사진", "roles": ["근거"], "images": True},
    "E3": {"name": "문헌 쪽 이미지", "roles": ["근거"], "images": True},
    "E4": {"name": "글", "roles": ["근거"], "text": True},
    "E5": {"name": "AKS 레코드 주소", "roles": ["근거"], "urls": True},
}
ROLES = ("대상", "근거")
EXEMPLAR_KIND = "M1"  # pipeline/exemplar.py KIND
NATURES = [EVENT_NATURE, "드라마(사극)", "다큐", "애니메이션", "그 밖에"]
HUMAN_LIST = ("people", "groups", "events", "places")


class InputError(Exception):
    def __init__(self, msg: str, code: int = 400, **extra):
        super().__init__(msg)
        self.msg, self.code, self.extra = msg, code, extra


YT_RE = re.compile(r"(?:youtube\.com/(?:watch\?(?:[^#\s]*&)?v=|shorts/|embed/|live/)|youtu\.be/)([A-Za-z0-9_-]{11})")


def video_key(url: str) -> str:
    """같은 영상인지 맞출 열쇠. 유튜브는 영상 번호로(watch?v= · youtu.be · shorts · embed 모두 같게), 그 밖에는 주소를 다듬어서."""
    u = (url or "").strip()
    if not u:
        return ""
    m = YT_RE.search(u)
    if m:
        return "yt:" + m.group(1)
    return re.sub(r"^https?://(www\.)?", "", u.split("#")[0]).rstrip("/").lower()


def scene_span(m: dict) -> tuple[str, str, bool]:
    """장면의 (시작, 끝, 프레임에서 짐작했나). 구간을 적지 않았으면 프레임 타임코드의 처음 · 끝(v0.8.2: 빈 물결표 · 겹침을
    알 수 없음을 막는다). 둘 다 없으면 빈 글."""
    sc = m.get("scene") or m.get("cut") or {}
    start, end = sc.get("start") or "", sc.get("end") or ""
    if start and end:
        return start, end, False
    tcs = sorted((t for t in (f.get("timecode") or "" for f in m.get("files") or []) if tc_sec(t) is not None), key=tc_sec)
    if not tcs:
        return start, end, False
    return start or tcs[0], end or tcs[-1], True


def tc_sec(tc: str) -> int | None:
    """'01:27' · '1:02:52' -> 초. 빈칸 · 꼴이 틀리면 None."""
    if not tc or not TC_RE.match(tc):
        return None
    n = 0
    for p in tc.split(":"):
        n = n * 60 + int(p)
    return n


def text_fp(body: str) -> str:
    """글 본문의 지문: 공백을 모두 걷어 낸 뒤의 sha256."""
    return hashlib.sha256("".join((body or "").split()).encode("utf-8")).hexdigest()


def _s(v, n: int = 500) -> str:
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", str(v or "")).strip()[:n]


def _list(v, n: int = 40, dot: bool = True) -> list[str]:
    """여럿을 적은 칸을 나눈다. dot=False(사건): 이름에 ‘ · ’가 들어가므로(1866년 고종 · 명성후 가례) 쉼표 · 줄바꿈으로만(v0.10.4)."""
    if isinstance(v, str):
        v = re.split(r"[,;\n·]" if dot else r"[,;\n]", v)
    return [x for x in (_s(i, 100) for i in (v or [])) if x][:n]


def sniff_image(data: bytes) -> str | None:
    for magic, ext in IMG_MAGIC:
        if data.startswith(magic):
            return ext
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return None


class Inputs:
    """입력의 원본 자리 · 임시 자리를 쥔다. 시험은 자리를 임시 폴더로 바꿔 끼운다."""

    def __init__(self, var: Path, std: Path = INPUTS, uploads: Path = UPLOADS, data: Path = DATA, clock=time.time,
                 trash: Path = TRASH):
        self.std, self.uploads, self.data, self.trash = Path(std), Path(uploads), Path(data), Path(trash)
        self.drafts = Path(var) / "uploads"
        self.removed_file = Path(var) / "inputs" / "removed.jsonl"
        self._sha: dict[tuple, str] = {}
        self.clock = clock
        self.lock = threading.Lock()

    # ----- 목록 -----

    def source(self, iid: str) -> Path | None:
        """입력 id의 원본 폴더(올린입력이 먼저)."""
        if not re.fullmatch(r"[A-Z]\d-\d{2}(-\d{1,2})?", iid or "") or iid.startswith(EXEMPLAR_KIND + "-"):
            return None
        for root in (self.uploads, self.std):
            p = root / iid
            if (p / "meta.json").exists():
                return p
        return None

    def all(self) -> list[dict]:
        out = {}
        for root, where in ((self.std, "표준입력"), (self.uploads, "올린입력")):
            if not root.exists():
                continue
            for p in sorted(root.glob("*/meta.json")):
                if p.parent.name.startswith(("_", ".")):
                    continue
                m = read_json(p) or {}
                if m.get("kind") == EXEMPLAR_KIND:  # 모범 예시는 같은 자리에 두지만 자료가 아니다(모범 예시 화면에서 다룸)
                    continue
                iid = m.get("id") or p.parent.name
                out[iid] = {"id": iid, "where": where, "path": p.parent, "meta": m}
        for iid, x in out.items():
            d = self.data / iid
            x["stages"] = {
                1: (d / "01_register.json").exists(),
                2: (d / "02_elements.json").exists() or (d / "02_ocr.json").exists(),
                3: (d / "03_match.json").exists(),
                4: (d / "04_evidence.json").exists() or (d / "04_verify.json").exists(),
                5: (d / "05_nodes.csv").exists(),
            }
            reg = read_json(d / "01_register.json") or {}
            x["graph"] = bool(reg.get("graph"))
        return sorted(out.values(), key=lambda x: (x["id"][0] != "S", x["id"]))

    def next_id(self, kind: str) -> str:
        nums = []
        for root in (self.std, self.uploads, self.data):
            if root.exists():
                for p in root.iterdir():
                    m = re.fullmatch(rf"{kind}-(\d{{2}})(-\d+)?", p.name)
                    if m:
                        nums.append(int(m.group(1)))
        for p in (self.std / "_옛판-261118").glob(f"{kind}-*") if (self.std / "_옛판-261118").exists() else []:
            m = re.match(rf"{kind}-(\d{{2}})", p.name)
            if m:
                nums.append(int(m.group(1)))
        for r in self.removed():  # 지운 자료의 번호는 다시 쓰지 않는다(판정 · 비용 기록이 그 번호를 가리킨다)
            m = re.fullmatch(rf"{kind}-(\d{{2}})(-\d+)?", r.get("id", ""))
            if m:
                nums.append(int(m.group(1)))
        return f"{kind}-{max(nums, default=0) + 1:02d}"

    # ----- 지우기(보관으로 옮김) -----

    def removed(self) -> list[dict]:
        return [r for r in read_jsonl(self.removed_file) if isinstance(r, dict) and isinstance(r.get("id"), str)]

    def remove(self, iid: str, by: str, exemplar: bool = False) -> dict:
        """자료 하나를 보관으로 옮긴다(원본 폴더 + data/<id>). 돌려주는 것은 남긴 기록 한 줄.
        exemplar: 사료 기준(M1, 올린입력에만 있음)를 옮긴다. 자료 목록 · source()는 사료 기준을 빼므로 따로 찾는다."""
        with self.lock:
            if exemplar:
                p = self.uploads / iid
                ok = re.fullmatch(EXEMPLAR_KIND + r"-\d{2,4}", iid or "") and (read_json(p / "meta.json") or {}).get("kind") == EXEMPLAR_KIND
                src = p if ok else None
            else:
                src = self.source(iid)
            if src is None:
                raise InputError(f"없는 자료: {iid}", 404)
            meta = read_json(src / "meta.json") or {}
            where = "올린입력" if src.parent.resolve() == self.uploads.resolve() else "표준입력"
            t = self.clock()
            stamp = time.strftime("%y%m%d-%H%M", time.localtime(t))
            dst, k = self.trash / f"{iid}-{stamp}", 1
            while dst.exists():
                k += 1
                dst = self.trash / f"{iid}-{stamp}-{k}"
            dst.mkdir(parents=True)
            shutil.move(str(src), str(dst / "원본"))
            d = self.data / iid
            if d.exists():
                shutil.move(str(d), str(dst / "data"))
            row = {"id": iid, "by": by, "at": time.strftime("%Y-%m-%dT%H:%M:%S+09:00", time.localtime(t)), "where": where,
                   "kind": meta.get("kind", ""), "title": meta.get("title", ""), "to": dst.name}
            write_json(dst / "지움.json", row)
            append_jsonl(self.removed_file, row)
            return row

    # ----- 중복 -----

    def _file_sha(self, p: Path) -> str:
        try:
            st = p.stat()
        except OSError:
            return ""
        k = (str(p), st.st_mtime_ns, st.st_size)
        if k not in self._sha:
            self._sha[k] = hashlib.sha256(p.read_bytes()).hexdigest()
        return self._sha[k]

    def image_index(self) -> dict[str, set[str]]:
        """이미지 지문 -> 그 이미지가 든 자료 id들. meta.json에 지문이 없는 옛 자료는 파일에서 한 번 계산해 둔다."""
        idx: dict[str, set[str]] = {}
        for x in self.all():
            for f in x["meta"].get("files") or []:
                sha = f.get("sha256") or self._file_sha(x["path"] / f.get("file", ""))
                if sha:
                    idx.setdefault(sha, set()).add(x["id"])
        return idx

    def duplicates(self, kind: str, meta: dict, files: list[dict], body: str = "", rows: list[dict] | None = None
                   ) -> tuple[list[dict], list[dict]]:
        """이미 있는 자료와 비교해 (받지 않을 것, 알릴 것)을 돌려준다. 항목은 {"id", "why"}."""
        block: dict[str, str] = {}
        warn: dict[str, list[str]] = {}
        if files:
            idx, hit = self.image_index(), {}
            for f in files:
                for iid in idx.get(f.get("sha256") or "", ()):
                    hit[iid] = hit.get(iid, 0) + 1
            for iid, n in hit.items():
                if n == len(files):
                    block[iid] = f"올린 이미지 {n}장이 모두 {iid}에 있음"
                else:
                    warn.setdefault(iid, []).append(f"이미지 {n}장이 같음")
        others = self.all()
        if KINDS[kind].get("scene"):
            vk = video_key((meta.get("work") or {}).get("url", ""))
            a = scene_span(meta)   # 구간을 적지 않았으면 프레임 타임코드로
            a0, a1 = tc_sec(a[0]), tc_sec(a[1])
            for x in others if vk else []:
                m = x["meta"]
                if video_key((m.get("work") or m.get("video") or {}).get("url", "")) != vk:
                    continue
                os0, os1, _ = scene_span(m)
                osc = {"start": os0, "end": os1}
                b0, b1 = tc_sec(os0), tc_sec(os1)
                a1_, b1_ = (a1 if a1 is not None else a0), (b1 if b1 is not None else b0)
                if a0 is None or b0 is None:
                    warn.setdefault(x["id"], []).append("같은 영상(구간을 적지 않아 겹치는지 알 수 없음)")
                elif a0 <= b1_ and b0 <= a1_:
                    warn.setdefault(x["id"], []).append(f"같은 영상의 겹치는 구간({osc.get('start', '')}~{osc.get('end', '')})")
        else:
            src = video_key((meta.get("source") or {}).get("url", ""))
            fp = text_fp(body) if body else ""
            urls = {video_key(r.get("aks_url", "")) for r in rows or []} - {""}
            for x in others:
                m = x["meta"]
                if "scene" in m or "cut" in m:
                    continue
                if src and video_key((m.get("source") or {}).get("url", "")) == src:
                    warn.setdefault(x["id"], []).append("출처 주소가 같음")
                for t in m.get("texts") or []:
                    p = x["path"] / t.get("file", "")
                    if not p.is_file():
                        continue
                    if fp and p.suffix == ".md" and text_fp(p.read_text(encoding="utf-8", errors="replace")) == fp:
                        block[x["id"]] = f"글 본문이 {x['id']}와 같음"
                    if urls and p.suffix == ".csv":
                        with open(p, encoding="utf-8-sig", newline="") as fh:
                            have = {video_key(r.get("aks_url", "")) for r in csv.DictReader(fh)} - {""}
                        both = urls & have
                        if both and urls == have:
                            block[x["id"]] = f"AKS 주소 목록이 {x['id']}와 같음"
                        elif both:
                            warn.setdefault(x["id"], []).append(f"AKS 주소 {len(both)}개가 같음")
        return ([{"id": i, "why": w} for i, w in sorted(block.items())],
                [{"id": i, "why": " · ".join(ws)} for i, ws in sorted(warn.items()) if i not in block])

    # ----- 올리기 -----

    def _draft(self, token: str, alias: str) -> tuple[Path, dict]:
        if not re.fullmatch(r"[A-Za-z0-9_-]{16,40}", token or ""):
            raise InputError("올리던 내용을 찾지 못했습니다. 처음부터 다시 올리세요.", 404)
        d = self.drafts / token
        st = read_json(d / "draft.json")
        if not st:
            raise InputError("올리던 내용이 없거나 기한(24시간)이 지났습니다. 처음부터 다시 올리세요.", 404)
        if st["by"] != alias:
            raise InputError("다른 사람이 시작한 올리기입니다", 403)
        return d, st

    def _sweep(self) -> None:
        if not self.drafts.exists():
            return
        for d in self.drafts.iterdir():
            st = read_json(d / "draft.json")
            if st is None:  # 표를 짓는 중(draft.json을 아직 쓰지 않음)이면 폴더의 때로 본다
                try:
                    t = d.stat().st_mtime
                except OSError:
                    continue
            else:
                t = st.get("t", 0)
            if self.clock() - t > DRAFT_TTL:
                shutil.rmtree(d, ignore_errors=True)

    def start(self, alias: str, kind: str) -> str:
        if kind not in KINDS:
            raise InputError(f"알 수 없는 종류: {kind}")
        with self.lock:  # 동시에 시작해도 다른 요청의 지우기가 짓는 중인 표를 지우지 않게
            self._sweep()
            token = secrets.token_urlsafe(18)
            d = self.drafts / token
            (d / "images").mkdir(parents=True)
            write_json(d / "draft.json", {"by": alias, "kind": kind, "t": self.clock(), "files": []})
        return token

    def add_file(self, token: str, alias: str, name: str, data: bytes) -> dict:
        with self.lock:
            d, st = self._draft(token, alias)
            if not KINDS[st["kind"]].get("images"):
                raise InputError(f"{KINDS[st['kind']]['name']}에는 이미지를 올릴 수 없습니다")
            if len(st["files"]) >= MAX_FILES:
                raise InputError(f"이미지는 {MAX_FILES}장까지")
            if not data or len(data) > MAX_FILE:
                raise InputError(f"이미지 하나는 {MAX_FILE // 1024 // 1024} MiB까지(빈 파일도 안 됨)", 413)
            ext = sniff_image(data)
            if not ext:
                raise InputError("jpg, png, webp 이미지만 받습니다. 영상 파일은 받지 않습니다.", 415)
            try:
                with Image.open(io.BytesIO(data)) as im:
                    im.verify()
                with Image.open(io.BytesIO(data)) as im:
                    w, h = im.size
            except Exception:  # noqa: BLE001 - 압축 폭탄(Pillow의 DecompressionBombError)도 여기서 거절
                raise InputError("이미지가 열리지 않습니다. 깨진 파일이거나 너무 큽니다.", 415)
            if w * h > MAX_PIXELS:
                raise InputError(f"이미지가 너무 큽니다({w}×{h}). 한 장에 4,000만 화소까지 받습니다(정사각형이면 한 변 약 6,300픽셀).", 413)
            sha = hashlib.sha256(data).hexdigest()
            twin = next((i for i, f in enumerate(st["files"], 1) if f.get("sha256") == sha), 0)
            if twin:
                raise InputError(f"이번에 올린 {twin}번째 이미지와 같습니다. 같은 이미지는 한 번만 올리세요.", 409)
            k = len(st["files"]) + 1
            fname = f"images/I{k:02d}.{ext}"
            (d / fname).write_bytes(data)
            st["files"].append({"file": fname, "width": w, "height": h, "original_name": _s(name, 120), "bytes": len(data),
                                "sha256": sha})
            write_json(d / "draft.json", st)
            same = sorted(self.image_index().get(sha, ()))  # 이미 있는 자료의 같은 이미지(올리는 중에 알림)
            return {"index": k, "width": w, "height": h, "file": fname, "same": same}

    def finish(self, token: str, alias: str, data: dict, today: str, at: str) -> str:
        with self.lock:
            d, st = self._draft(token, alias)
            kind = st["kind"]
            spec = KINDS[kind]
            meta = self.build_meta(kind, data, st["files"], alias, today, at)
            if spec.get("images") and not st["files"]:
                raise InputError("이미지를 한 장 이상 올리세요.")
            body, rows = "", []
            if spec.get("text"):
                body = _s(data.get("body"), 90_000)
                if len(body) < 20:
                    raise InputError("본문을 20자 이상 넣으세요.")
            if spec.get("urls"):
                rows = self.parse_urls(data.get("urls", ""))
                if not rows:
                    raise InputError("AKS 레코드 주소를 한 줄에 하나씩 넣으세요. ‘이름, 주소’ 형식도 됩니다.")
            block, warn = self.duplicates(kind, meta, st["files"], body, rows)
            if block:
                raise InputError("이미 있는 자료와 같아 받지 않았습니다. " + ", ".join(x["why"] for x in block)
                                 + ". 쓰임을 바꾸려면 그 자료의 설정에서 바꾸세요.", 409, same=block)
            if warn and not data.get("force"):
                raise InputError("이미 있는 자료와 겹칩니다. " + ", ".join(f"{x['id']}({x['why']})" for x in warn)
                                 + ". 다른 자료가 맞으면 ‘그래도 올리기’를 누르세요.", 409, same=warn, warn=True)
            if spec.get("text"):
                (d / "text").mkdir(exist_ok=True)
                (d / "text" / "body.md").write_text(body + "\n", encoding="utf-8")
                meta["texts"] = [{"file": "text/body.md", "chars": len(body)}]
            if spec.get("urls"):
                (d / "text").mkdir(exist_ok=True)
                buf = io.StringIO()
                w = csv.DictWriter(buf, fieldnames=["name", "subclass", "aks_url", "note"])
                w.writeheader()
                w.writerows(rows)
                (d / "text" / "aks_urls.csv").write_text(buf.getvalue(), encoding="utf-8")
                meta["texts"] = [{"file": "text/aks_urls.csv", "desc": f"이름, 하위 클래스, 주소, 비고. {len(rows)}줄"}]
            iid = self.next_id(kind)
            meta["id"] = iid
            write_json(d / "meta.json", meta)
            (d / "draft.json").unlink()
            if not spec.get("images"):
                shutil.rmtree(d / "images", ignore_errors=True)
            self.uploads.mkdir(parents=True, exist_ok=True)
            shutil.move(str(d), str(self.uploads / iid))
            return iid

    @staticmethod
    def parse_urls(text: str) -> list[dict]:
        rows = []
        for line in str(text or "").splitlines()[:200]:
            line = line.strip()
            if not line:
                continue
            parts = [x.strip() for x in re.split(r"[,\t]", line)]
            url = next((x for x in parts if URL_RE.match(x)), "")
            if not url:
                continue
            name = next((x for x in parts if x and x != url), "")
            rows.append({"name": _s(name, 100), "subclass": "", "aks_url": url, "note": ""})
        return rows

    @staticmethod
    def human_from(data: dict) -> dict:
        h = data.get("human") or {}
        return {k: _list(h.get(k), dot=k != "events") for k in HUMAN_LIST} | {
            "procedure": _s(h.get("procedure"), 100), "procedure_basis": _s(h.get("procedure_basis"), 200),
            "work_event": _s(h.get("work_event"), 200)}

    def build_meta(self, kind: str, data: dict, files: list[dict], alias: str, today: str, at: str) -> dict:
        spec = KINDS[kind]
        title = _s(data.get("title"), 200)
        if not title:
            raise InputError("제목을 넣으세요.")
        roles = [r for r in _list(data.get("roles")) if r in ROLES] or spec["roles"]
        meta = {"id": "", "kind": kind, "kind_name": spec["name"], "roles": roles, "title": title,
                "topic": _list(data.get("topic"), 10)}
        if spec.get("scene"):
            w = data.get("work") or {}
            sc = data.get("scene") or {}
            url = _s(w.get("url"), 500)
            if url and not URL_RE.match(url):
                raise InputError("저작 주소(유튜브 등)의 형식이 맞지 않습니다.")
            if not _s(w.get("title"), 200):
                raise InputError("저작(영상) 제목을 넣으세요.")
            h = self.human_from(data)
            meta["work"] = {"medium": "영상", "title": _s(w.get("title"), 200), "nature": _s(w.get("nature"), 100),
                            "channel": _s(w.get("channel"), 100), "date": _s(w.get("date"), 40),
                            "episode": _s(w.get("episode"), 100), "url": url, "platform": _s(w.get("platform"), 60),
                            # 저작이 기록한 행사는 작품 성격이 재현 행사 · 시연일 때만(D-0020 9)
                            "event": h["work_event"] if records_event(w.get("nature")) else ""}
            start, end = _s(sc.get("start"), 12), _s(sc.get("end"), 12)
            for v in (start, end):
                if v and not TC_RE.match(v):
                    raise InputError(f"타임코드는 분:초 또는 시:분:초 형식으로 적으세요(지금 {v}).")
            meta["scene"] = {"start": start, "end": end, "desc": _s(sc.get("desc"), 2000),
                             "procedure": h["procedure"], "procedure_basis": h["procedure_basis"],
                             "known": {k: h[k] for k in HUMAN_LIST}}
            seq = data.get("sequence") or {}
            if _s(seq.get("name")):
                try:
                    order = int(seq.get("order") or 0)
                except (TypeError, ValueError):
                    order = 0
                meta["sequence"] = {"name": _s(seq.get("name"), 200), "order": order}
        else:
            src = data.get("source") or {}
            url = _s(src.get("url"), 500)
            if url and not URL_RE.match(url):
                raise InputError("출처 주소의 형식이 맞지 않습니다.")
            meta["source"] = {"org": _s(src.get("org"), 100), "db": _s(src.get("db"), 60), "url": url, "checked": today}
            it = data.get("item") or {}
            if kind in ("E1", "E2", "E3"):
                meta["item"] = {"caption": _s(it.get("caption"), 1000), "holder": _s(it.get("holder"), 100),
                                "period": _s(it.get("period"), 60), "biblio": _s(it.get("biblio"), 500)}
            meta["related_elements"] = _list(data.get("related_elements"))
        if files:
            tcs = data.get("timecodes") or []
            out = []
            for i, f in enumerate(files):
                row = {k: f[k] for k in ("file", "width", "height", "original_name")}
                if f.get("sha256"):
                    row["sha256"] = f["sha256"]
                if spec.get("timecode"):
                    tc = _s(tcs[i] if i < len(tcs) else "", 12)
                    if not TC_RE.match(tc):
                        raise InputError(f"{i + 1}번째 이미지의 타임코드가 없거나 형식이 맞지 않습니다(분:초).")
                    row["timecode"] = tc
                out.append(row)
            meta["files"] = out
        meta["license"] = _s(data.get("license"), 500) or ("내부 분석용. 산출물에는 작품 정보 · 타임코드 · URL만 남긴다."
                                                           if spec.get("scene") else "")
        if spec.get("scene"):
            meta["source"] = {"checked": today}
        meta["note"] = _s(data.get("note"), 2000)
        meta["added_by"], meta["added_at"] = alias, at
        return meta

    # ----- 고치기(갈래 · 사람 칸) -----

    def update_meta(self, iid: str, fn) -> tuple[dict, dict]:
        """원본 meta.json을 고친다(옛 판을 돌려줌). data/<id>/input/의 사본은 다음 1단계가 다시 복사한다."""
        with self.lock:
            p = self.source(iid)
            if p is None:
                raise InputError(f"없는 자료: {iid}", 404)
            old = read_json(p / "meta.json") or {}
            new = json.loads(json.dumps(old, ensure_ascii=False))
            fn(new)
            write_json(p / "meta.json", new)
            return old, new

    def set_roles(self, iid: str, roles: list[str]) -> tuple[dict, dict]:
        roles = [r for r in ROLES if r in roles]
        if not roles:
            raise InputError("쓰임을 하나 이상 고르세요(분석 대상, 근거).")

        def f(m):
            m["roles"] = roles
            m.pop("role", None)
        return self.update_meta(iid, f)

    def set_human(self, iid: str, data: dict) -> tuple[dict, dict]:
        h = self.human_from({"human": data})
        # 고유 장소는 공간 계층(지역 · 시설 · 전각 · 구획)에 있는 이름만 받는다(스키마 판 3). 없으면 먼저 노드를 만든다
        from pipeline.common import registry
        from pipeline.nodes import PLACE_LEVELS, find_name
        cons = registry().get("concepts", {})
        miss = [x for x in h["places"] if not find_name(cons, PLACE_LEVELS, x)]
        if miss:
            raise InputError(f"장소 계층에 없는 곳입니다: {', '.join(miss)}. 홈 > 등록 > 노드 만들기의 장소 계층에서 근거와 함께 먼저 만드세요.")

        def f(m):
            if "scene" not in m:
                raise InputError("사람이 아는 정보는 영상 씬과 캡처 묶음에만 있습니다.")
            m["scene"]["procedure"], m["scene"]["procedure_basis"] = h["procedure"], h["procedure_basis"]
            known = m["scene"].setdefault("known", {})
            for k in HUMAN_LIST:
                known[k] = h[k]
            pr = known.get("people_roles")
            if isinstance(pr, dict):  # 신분 · 역할(극 중 시기 칸에서 고름)은 그대로 두되, 인물 목록에서 지운 사람의 것은 뺀다
                known["people_roles"] = {p: r for p, r in pr.items() if p in h["people"]}
            w = m.setdefault("work", {})
            w["event"] = h["work_event"] if records_event(w.get("nature")) else ""   # 재현 행사 · 시연일 때만(D-0020 9)
        return self.update_meta(iid, f)
