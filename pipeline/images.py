"""노드에 잇는 근거 그림(v0.6.0, B-0018 · D-0004의 2 · D-0005의 1, 개발/v0.6.0-계획.md 2절).

- 관리자가 근거 자료(E1 회화 · E2 유물 사진 · E3 문헌 쪽)의 그림 파일을 지식 노드에 잇는다. 등록부(out/registry.json)의
  노드 칸 images: [{"input", "file", "by", "at"}]. 재현 장면의 프레임은 잇지 않는다(이용 조건이 내부 분석용).
- 꾸러미(tric-kg.zip)에는 이용 조건이 재배포를 허락하는 그림(공공누리 제0~4유형)만 실물로 넣는다: images/<자료 id>/<파일>.
  그래프(nodes.csv의 그림 칸 · kg.ttl의 foaf:depiction)는 꾸러미 안의 그 상대 경로로 가리킨다.
- 그 밖의 그림은 싣지 않고 주소만 둔다: 그 그림의 원 주소, 없으면 출처 항목의 주소(kg.ttl은 tric:imageAt).
  주소도 없으면(논문 PDF의 쪽 등) 그래프에는 싣지 않고 그림목록.csv에만 적는다.
- 이용 조건은 meta.json의 license를 읽는다. 파일마다 다르면 "images/01.webp: …… ; images/02.webp: ……" 꼴로 적혀 있다.
"""
from __future__ import annotations

import re
from pathlib import Path, PurePosixPath

from . import schema as SCHEMA
from .common import DATA, INPUTS, UPLOADS, now, read_json, registry_lock, source_meta

KINDS = ("E1", "E2", "E3")
IMG_EXT = {".webp", ".jpg", ".jpeg", ".png", ".gif"}
KOGL = re.compile(r"공공누리\s*제?\s*[0-4]\s*유형")
# 재배포를 막는 말: 부정(아님 · 불가 · 금지)이나 내부 분석용이 함께 있으면 공공누리라는 말이 있어도 넣지 않는다(잘못 넣는 것보다 빼는 쪽)
NOT_FREE = re.compile(r"아님|아니|불가|금지|내부\s*분석|비공개|무단")
FOLDER = "images"
IN_BUNDLE, URL_ONLY, NOT_SHIPPED = "실물", "주소만", "싣지 않음"
# 근거 자료(회화 · 유물 사진) 등록 기록의 비고(v0.6.0 전에는 "이번 판은 등록만 한다")
REGISTER_NOTE = ("분석하지 않는다. 관리자가 노드 화면에서 지식 노드에 그림으로 이으면, 재배포가 허락된 그림(공공누리)은 "
                 "꾸러미에 실물로, 그 밖은 주소만 그래프에 든다(지원 입력 형태 5절).")


class ImageError(Exception):
    pass


def _per_file(text: str, file: str) -> str:
    """'images/01.webp: A ; images/02.webp: B' 꼴이면 그 파일의 몫을, 아니면 글 전체를."""
    text = (text or "").strip()
    parts = [p.strip() for p in re.split(r"\s*;\s*", text) if p.strip()]
    tagged = {}
    for p in parts:
        m = re.match(r"^([A-Za-z0-9_./-]+\.[A-Za-z0-9]{2,5})\s*:\s*(.+)$", p)
        if m:
            tagged[m.group(1)] = m.group(2).strip()
    if tagged:
        return tagged.get(file, "")
    return text


def license_of(meta: dict, file: str) -> str:
    for f in meta.get("files") or []:
        if f.get("file") == file and (f.get("license") or "").strip():
            return f["license"].strip()
    return _per_file(meta.get("license") or "", file)


def redistributable(lic: str) -> bool:
    """재배포가 허락된 이용 조건인가: 공공누리 제0~4유형(출처를 밝히면 넘길 수 있음)이고, 막는 말이 함께 있지 않다."""
    return bool(KOGL.search(lic or "")) and not NOT_FREE.search(lic or "")


def image_url_of(meta: dict, file: str) -> str:
    """그 그림의 원 주소(파일 칸의 image_url, 없으면 source.image_url의 그 파일 몫)."""
    for f in meta.get("files") or []:
        if f.get("file") == file and (f.get("image_url") or "").startswith("http"):
            return f["image_url"].strip()
    u = _per_file((meta.get("source") or {}).get("image_url") or "", file)
    return u if u.startswith("http") else ""


def bundle_path(iid: str, file: str) -> str:
    """꾸러미 안의 자리: images/<자료 id>/<파일>(파일 앞의 images/는 뗀다). 예: images/E2-01/01.webp."""
    parts = PurePosixPath(file).parts
    if parts and parts[0] == FOLDER:
        parts = parts[1:]
    return "/".join((FOLDER, iid, *parts))


def _safe(file: str) -> bool:
    p = PurePosixPath(file or "")
    return bool(file) and not p.is_absolute() and ".." not in p.parts and p.suffix.lower() in IMG_EXT


def local_file(iid: str, file: str) -> Path | None:
    """그 그림 파일(data/<id>/input/의 사본이 먼저, 없으면 원본 입력 폴더)."""
    if not re.fullmatch(r"[A-Za-z0-9-]{1,40}", iid or "") or not _safe(file):
        return None
    for p in (DATA / iid / "input" / file, UPLOADS / iid / file, INPUTS / iid / file):
        if p.is_file():
            return p
    return None


def info(iid: str, file: str, meta: dict | None = None) -> dict | None:
    """그림 하나의 정보. 근거 자료(E1 · E2 · E3)의 meta.json에 적힌 파일이 아니면 None."""
    if not _safe(file):
        return None
    meta = meta if meta is not None else (source_meta(iid) or {})
    if (meta.get("kind") or "") not in KINDS or not any(f.get("file") == file for f in meta.get("files") or []):
        return None
    src, item = meta.get("source") or {}, meta.get("item") or {}
    lic = license_of(meta, file)
    ok = redistributable(lic)
    url = image_url_of(meta, file)
    page = (src.get("url") or "").strip() if (src.get("url") or "").startswith("http") else ""
    path = bundle_path(iid, file)
    ref = path if ok else (url or page)
    return {"input": iid, "file": file, "kind": meta.get("kind", ""), "title": meta.get("title", ""), "license": lic,
            "redistribute": ok, "path": path, "url": url, "page": page, "org": src.get("org", ""),
            "from": src.get("from", ""), "holder": item.get("holder", ""), "caption": item.get("caption", ""),
            "related": list(meta.get("related_elements") or []), "ref": ref,
            "ship": IN_BUNDLE if ok else (URL_ONLY if ref else NOT_SHIPPED),
            "exists": local_file(iid, file) is not None}


def candidates() -> list[dict]:
    """이을 수 있는 그림 모두: data/에 등록된 근거 자료(E1 · E2 · E3)의 그림 파일."""
    out = []
    for p in sorted(DATA.glob("*/01_register.json")) if DATA.exists() else []:
        reg = read_json(p) or {}
        if (reg.get("kind") or "") not in KINDS:
            continue
        iid = p.parent.name
        meta = source_meta(iid) or {}
        for f in meta.get("files") or []:
            x = info(iid, f.get("file", ""), meta)
            if x and x["exists"]:
                out.append(x)
    return out


def matching(name: str, pool: list[dict] | None = None) -> list[dict]:
    """이름이 같은 자료(제목 · 다루는 요소)의 그림: 노드 화면이 먼저 보인다."""
    if not name:
        return []
    return [x for x in (pool if pool is not None else candidates()) if name == x["title"] or name in x["related"]]


def of_node(c: dict) -> list[dict]:
    """그 노드에 이은 그림. 자료가 지워졌거나 파일이 없으면 {"input", "file", "missing": True}."""
    out = []
    for x in c.get("images") or []:
        i = info(x.get("input", ""), x.get("file", ""))
        out.append({**i, "by": x.get("by", ""), "at": x.get("at", "")} if i and i["exists"]
                   else {"input": x.get("input", ""), "file": x.get("file", ""), "missing": True,
                         "by": x.get("by", ""), "at": x.get("at", "")})
    return out


def cell(c: dict) -> str:
    """nodes.csv의 그림 칸: 꾸러미 안의 상대 경로(실물) · 주소(주소만)를 ;로."""
    return ";".join(dict.fromkeys(x["ref"] for x in of_node(c) if not x.get("missing") and x.get("ref")))


def can_have(c: dict) -> bool:
    sub = c.get("subclass", "")
    return bool(c) and not SCHEMA.is_media(sub) and sub not in ("모범 예시", "미분류") and c.get("status") != "그만 씀"


def link(nid: str, iid: str, file: str, by: str, remove: bool = False) -> tuple[dict, dict]:
    """노드에 그림을 잇거나(remove=False) 뗀다. (고치기 전, 고친 뒤)의 images 칸."""
    if not remove and info(iid, file) is None:
        raise ImageError("근거 자료(회화 · 유물 사진 · 문헌 쪽)의 그림 파일이 아니다")
    with registry_lock() as reg:
        c = reg["concepts"].get(nid)
        if not c:
            raise ImageError(f"없는 노드: {nid}")
        if not remove and not can_have(c):
            raise ImageError("그림을 이을 수 있는 노드가 아니다(매체 · 모범 예시 · 미분류 · 그만 쓴 노드)")
        before = list(c.get("images") or [])
        same = [x for x in before if x.get("input") == iid and x.get("file") == file]
        if remove:
            if not same:
                raise ImageError("이은 적이 없는 그림이다")
            c["images"] = [x for x in before if x not in same]
        else:
            if same:
                raise ImageError("이미 이은 그림이다")
            c["images"] = before + [{"input": iid, "file": file, "by": by, "at": now()}]
        if not c["images"]:
            c.pop("images")
        return {"images": before}, {"images": list(c.get("images") or [])}


def shipped(node_rows: list[dict], cons: dict) -> tuple[list[tuple[str, Path]], list[dict]]:
    """꾸러미에 넣을 것: (꾸러미 안의 자리, 실제 파일)의 목록과 그림목록.csv의 줄(이은 그림마다 하나)."""
    files: dict[str, Path] = {}
    rows = []
    for n in node_rows:
        c = cons.get(n["id"])
        if not c or not c.get("images") or c.get("status") == "그만 씀":  # 합친 노드의 그림은 싣지 않는다
            continue
        for x in of_node(c):
            if x.get("missing"):
                rows.append({"그림": "", "꾸러미에": "없어짐(자료나 파일이 없음)", "노드": n["id"], "노드_이름": n.get("name", ""),
                             "자료": x["input"], "파일": x["file"]})
                continue
            if x["redistribute"]:
                p = local_file(x["input"], x["file"])
                if p:
                    files[x["path"]] = p
            rows.append({"그림": x["ref"], "꾸러미에": x["ship"], "노드": n["id"], "노드_이름": n.get("name", ""),
                         "자료": x["input"], "자료_제목": x["title"], "파일": x["file"], "이용_조건": x["license"],
                         "출처_기관": x["org"], "출처_주소": x["page"], "그림_주소": x["url"], "소장처": x["holder"],
                         "설명": x["caption"] or x["from"]})
    return sorted(files.items()), rows


LIST_COLS = ["그림", "꾸러미에", "노드", "노드_이름", "자료", "자료_제목", "파일", "이용_조건", "출처_기관", "출처_주소",
             "그림_주소", "소장처", "설명"]


def by_ref(cons: dict) -> dict[str, dict]:
    """그림 칸의 값(상대 경로 · 주소) -> 그 그림의 정보(kg.ttl이 그림 쪽에 이용 조건 · 출처를 단다)."""
    out = {}
    for c in cons.values():
        for x in of_node(c) if c.get("images") else []:
            if not x.get("missing") and x.get("ref"):
                out.setdefault(x["ref"], x)
    return out
