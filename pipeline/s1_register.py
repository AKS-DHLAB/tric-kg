"""분석 1단계: 등록."""
from __future__ import annotations

import csv
import hashlib
import shutil
import sys
from pathlib import Path

from PIL import Image

from .common import (SUBCLASS, cut_dir, now, read_json, records_event, registry_lock, tc_norm, write_json)
from .images import REGISTER_NOTE

REGISTER_NOTES = {
    "E1": REGISTER_NOTE, "E2": REGISTER_NOTE,
    "E3": "글자를 읽어(OCR) 둡니다. 그래프에는 넣지 않습니다.",
    "E4": "근거 후보를 찾을 때 먼저 씁니다. 본문에 요소 이름이 나오면 그 출처 주소가 근거 후보가 됩니다.",
    "E5": "근거 후보를 찾을 때 먼저 씁니다. 이름이 같으면 이 주소를 열어 표제어를 확인합니다.",
}


def _tree_hash(folder: Path) -> str:
    h = hashlib.sha256()
    for p in sorted(folder.rglob("*")):
        if p.is_file() and p.name != ".DS_Store":
            h.update(str(p.relative_to(folder)).encode())
            h.update(p.read_bytes())
    return h.hexdigest()


def stage_input(src: Path) -> str:
    src = src.resolve()
    meta = read_json(src / "meta.json")
    if not meta or "id" not in meta:
        raise SystemExit(f"meta.json이 없거나 id가 없습니다: {src}")
    iid = meta["id"]
    dst = cut_dir(iid) / "input"
    if dst.exists() and _tree_hash(dst) == _tree_hash(src):
        return iid
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(src, dst, ignore=shutil.ignore_patterns(".DS_Store"))
    return iid


def _work(meta: dict) -> dict:
    return meta.get("work") or meta.get("video") or {}


def _scene(meta: dict) -> dict:
    return meta.get("scene") or meta.get("cut") or {}


TARGET_KINDS = ("S1", "S2", "E1", "T1")


def is_target(meta: dict) -> bool:
    roles = meta.get("roles") or (["대상"] if meta.get("role") == "장면" else ["근거"])
    return "대상" in roles and meta.get("kind") in TARGET_KINDS


def _picture_meta(meta: dict) -> dict:
    if meta.get("kind") != "E1":
        return meta
    src, it = meta.get("source") or {}, meta.get("item") or {}
    m = dict(meta)
    m["work"] = {"medium": "회화", "title": meta.get("title", ""), "nature": "회화 · 도설", "url": src.get("url", ""),
                 "channel": src.get("org", ""), "date": it.get("period", ""), "episode": "", "platform": src.get("db", "")}
    m["scene"] = {"start": "", "end": "", "desc": it.get("caption", ""), "procedure": "", "procedure_basis": "",
                  "known": (meta.get("scene") or {}).get("known") or {}}
    m["files"] = [{**f, "timecode": f.get("timecode") or f"{i:02d}장"} for i, f in enumerate(meta.get("files", []), 1)]
    return m


def _text_meta(meta: dict) -> dict:
    if meta.get("kind") != "T1":
        return meta
    src, it = meta.get("source") or {}, meta.get("item") or {}
    m = dict(meta)
    m["work"] = {"medium": "문헌", "title": it.get("title") or meta.get("title", ""), "nature": "사료",
                 "url": src.get("url", ""), "channel": src.get("org", ""), "date": it.get("period", ""),
                 "episode": it.get("id", ""), "platform": src.get("db", "")}
    sc = meta.get("scene") or {}
    m["scene"] = {"start": "", "end": "", "desc": sc.get("desc", ""), "procedure": sc.get("procedure", ""),
                  "procedure_basis": sc.get("procedure_basis", ""), "known": sc.get("known") or {}}
    m["files"] = []
    return m


def passages(iid: str, meta: dict) -> list[dict]:
    d = (cut_dir(iid) / "input").resolve()
    out = []
    for i, t in enumerate(meta.get("texts") or [], 1):
        name = t.get("file") or ""
        p = (d / name).resolve()
        if not name or not p.is_relative_to(d) or not p.is_file():
            raise SystemExit(f"구절 파일이 없거나 input/ 안이 아닙니다: {name!r}")
        out.append({"index": i, "label": t.get("label", "") or f"구절 {i}", "key": t.get("key", ""),
                    "url": t.get("url", ""), "file": f"input/{name}", "body": p.read_text(encoding="utf-8").strip()})
    if not out:
        raise SystemExit("글 씬(T1)에 구절(texts)이 없습니다")
    return out


def _video_key(meta: dict) -> str:
    v = _work(meta)
    return v.get("url") or f"{v.get('title', '')}|{v.get('channel', '')}|{v.get('episode', '')}"


def _video_note(meta: dict) -> str:
    v = _work(meta)
    parts = []
    for k, label in [("nature", "작품 성격"), ("channel", "방송사 · 채널"), ("date", "날짜"),
                     ("episode", "회차"), ("url", "URL"), ("platform", "플랫폼")]:
        if v.get(k):
            parts.append(f"{label}: {v[k]}")
    checked = (meta.get("source") or {}).get("checked")
    if checked:
        parts.append(f"확인일: {checked}")
    return " · ".join(parts)


def register_scene(iid: str, meta: dict) -> dict:
    d = cut_dir(iid)
    cut = _scene(meta)
    work = _work(meta)
    start, end = tc_norm(cut.get("start", "")), tc_norm(cut.get("end", ""))
    with registry_lock() as reg:
        vkey = _video_key(meta)
        if vkey not in reg["videos"]:
            n = len(reg["videos"]) + 1
            reg["videos"][vkey] = {"id": f"W{n:02d}", "title": work.get("title", "")}
        wid = reg["videos"][vkey]["id"]
        ckey = f"{wid}|{start}|{end}"
        if ckey in reg["cuts"] and reg["cuts"][ckey].get("input", iid) != iid:
            ckey += f"|{iid}"
        if ckey not in reg["cuts"]:
            n = sum(1 for c in reg["cuts"].values() if c["video"] == wid) + 1
            reg["cuts"][ckey] = {"id": f"{wid}-K{n:02d}", "video": wid, "input": iid}
        kid = reg["cuts"][ckey]["id"]

    nodes, edges, images = [], [], []
    nodes.append({"id": wid, "class": SUBCLASS["work"][0], "subclass": "work", "name": work.get("title", ""),
                  "note": _video_note(meta), "상태": "정식"})
    cut_note = " · ".join(x for x in [cut.get("desc", ""), f"입력 {iid}"] if x)
    nodes.append({"id": kid, "class": SUBCLASS["scene"][0], "subclass": "scene", "name": meta.get("title", ""),
                  "timecode": f"{start}~{end}" if start else "", "note": cut_note, "상태": "정식"})
    edges.append({"source": wid, "relation": "dcterms:hasPart", "target": kid, "층": "층4", "출처": iid})
    for i, f in enumerate(meta.get("files", []), 1):
        p = d / "input" / f["file"]
        if not p.exists():
            raise SystemExit(f"이미지 파일이 없습니다: {p}")
        with Image.open(p) as im:
            w, h = im.size
        iid_img = f"{kid}-I{i:02d}"
        tc = tc_norm(f.get("timecode", "")) if ":" in (f.get("timecode") or "") else (f.get("timecode") or "")
        images.append({"id": iid_img, "index": i, "file": f"input/{f['file']}", "timecode": tc,
                       "width": w, "height": h})
        nodes.append({"id": iid_img, "class": SUBCLASS["frame"][0], "subclass": "frame", "name": f"{tc} 프레임",
                      "timecode": tc, "note": "", "상태": "정식"})
        edges.append({"source": kid, "relation": "dcterms:hasPart", "target": iid_img, "층": "층4", "출처": iid})
    known = cut.get("known") or {}
    human = {
        "people": [x for x in known.get("people", []) if x],
        "groups": [x for x in known.get("groups", []) if x],
        "events": [x for x in known.get("events", []) if x],
        "places": [x for x in known.get("places", []) if x],
        "procedure": cut.get("procedure", ""),
        "procedure_basis": cut.get("procedure_basis", ""),
        "work_event": work.get("event", "") if records_event(work.get("nature", "")) else "",
    }
    topic = meta.get("topic") or meta.get("scene_type") or []
    w_rec = {"id": wid, "title": work.get("title", ""), "url": work.get("url", ""),
             "nature": work.get("nature", ""), "medium": work.get("medium", "영상")}
    s_rec = {"id": kid, "start": start, "end": end, "desc": cut.get("desc", ""),
             "procedure": cut.get("procedure", ""), "procedure_basis": cut.get("procedure_basis", "")}
    return {"input_id": iid, "kind": meta.get("kind"), "roles": ["대상"], "graph": True, "at": now(), "medium": work.get("medium", "영상"),
            "topic": topic, "title": meta.get("title", ""), "sequence": meta.get("sequence") or {},
            "work": w_rec, "scene": s_rec, "human": human,
            "role": "장면", "scene_type": topic, "video": w_rec, "cut": s_rec,
            "images": images, "nodes": nodes, "edges": edges}


def register_evidence(iid: str, meta: dict) -> dict:
    d = cut_dir(iid) / "input"
    kind = meta.get("kind")
    topic = meta.get("topic") or meta.get("scene_type") or []
    rec = {"input_id": iid, "kind": kind, "roles": meta.get("roles") or ["근거"], "role": "근거", "graph": False,
           "at": now(), "title": meta.get("title", ""), "topic": topic, "scene_type": topic,
           "source": meta.get("source", {}), "related_elements": meta.get("related_elements", []),
           "files": [f["file"] for f in meta.get("files", [])], "texts": [], "urls": []}
    if kind in ("E1", "E2"):
        rec["note"] = REGISTER_NOTES[kind]
    elif kind == "E3":
        rec["note"] = REGISTER_NOTES[kind]
    elif kind == "E4":
        for t in meta.get("texts", []):
            body = (d / t["file"]).read_text(encoding="utf-8")
            rec["texts"].append({"file": t["file"], "body": body})
        rec["note"] = REGISTER_NOTES[kind]
    elif kind == "E5":
        for t in meta.get("texts", []):
            with open(d / t["file"], encoding="utf-8-sig", newline="") as f:
                for row in csv.DictReader(f):
                    rec["urls"].append({"name": row.get("name", ""), "subclass": row.get("subclass", ""),
                                        "url": row.get("aks_url", ""), "note": row.get("note", "")})
        rec["note"] = REGISTER_NOTES[kind]
    return rec


def run(iid: str) -> dict:
    meta = read_json(cut_dir(iid) / "input" / "meta.json")
    if meta is None:
        raise SystemExit(f"입력이 없습니다: data/{iid}/input/meta.json")
    rec = register_scene(iid, _text_meta(_picture_meta(meta))) if is_target(meta) else register_evidence(iid, meta)
    if rec["graph"] and meta.get("kind") == "T1":
        rec["passages"] = passages(iid, meta)
        rec["item"] = meta.get("item") or {}
    write_json(cut_dir(iid) / "01_register.json", rec)
    if rec["graph"] and rec.get("passages"):
        print(f"[1 등록] {iid}: {rec['scene']['id']} · 구절 {len(rec['passages'])}개(글 씬)")
    elif rec["graph"]:
        print(f"[1 등록] {iid}: {rec['scene']['id']} · 프레임 {len(rec['images'])}장")
    else:
        print(f"[1 등록] {iid}: 근거 입력({rec['kind']}) 등록만")
    return rec


if __name__ == "__main__":
    run(sys.argv[1])
