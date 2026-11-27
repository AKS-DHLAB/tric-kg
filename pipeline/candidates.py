"""노드 후보의 출처(결정 62 · 66): 덤프 표제어 · 근거 입력(E4)의 본문 · 실록사전 · 정식 상태의 기존 노드.

3단계(LLM이 닫힌 선택지에서 고름)와 등록부 옮기기가 함께 쓴다. 후보마다 정의 한 줄을 붙여 동음이의를
LLM이 거르게 한다(정전 正殿 · 丁錢, 신부 新婦 · 信符).
"""
from __future__ import annotations

import re

from .common import DATA, norm_name, read_json
from .search import search

DUMP_DBS = "민백,반차도,주제어,관직"
# 짧은 이름(한 글자)은 본문의 낱말로 서 있을 때만 맞춘다(왕 -> 왕비 · 왕실에 걸리지 않게)
_PARTICLES = "이가은는을를의과와에께도로만"


def _word_in(name: str, body: str) -> int:
    if not name:
        return -1
    if len(name) >= 2:
        return body.find(name)
    m = re.search(rf"(?<![가-힣]){re.escape(name)}(?=[{_PARTICLES}]?(?![가-힣]))", body)
    return m.start() if m else -1


_e4_cache: dict = {}


def e4_texts() -> list[dict]:
    if "rows" not in _e4_cache:
        rows = []
        for p in sorted(DATA.glob("E4-*/01_register.json")):
            reg = read_json(p) or {}
            body = "\n".join(t.get("body", "") for t in reg.get("texts", []))
            rows.append({"input": reg.get("input_id", p.parent.name), "title": reg.get("title", ""),
                         "url": (reg.get("source") or {}).get("url", ""), "body": body})
        _e4_cache["rows"] = rows
    return _e4_cache["rows"]


def e4_hits(name: str) -> list[dict]:
    out = []
    for t in e4_texts():
        i = _word_in(name, t["body"])
        if i >= 0:
            a, b = max(0, i - 40), min(len(t["body"]), i + len(name) + 40)
            out.append({"db": "근거 입력", "db_label": f"근거 입력 {t['input']} 「{t['title']}」 본문",
                        "db_id": t["input"], "name": name, "hanja": "", "category": "근거 입력 본문의 낱말",
                        "gloss": " ".join(t["body"][a:b].split()), "url": t["url"]})
    return out


def dump_candidates(names: list[str], limit: int = 6) -> list[dict]:
    seen, out = set(), []
    for q in [n for n in names if n]:
        for r in search(q, db=DUMP_DBS, limit=limit):
            k = (r["db"], r["db_id"])
            if k in seen:
                continue
            seen.add(k)
            out.append({"db": r["db"], "db_label": r.get("db_label", r["db"]), "db_id": r["db_id"], "name": r["name"],
                        "hanja": r.get("hanja", ""), "category": r.get("category", ""),
                        "gloss": (r.get("gloss") or "")[:80], "url": r.get("url", ""),
                        "rule": r.get("rule_ko", "")})
    return out


def sillok_candidates(web, names: list[str], hanja: str = "") -> list[dict]:
    from .s4_evidence import search_sillok, sillok_excerpt
    seen, out = set(), []
    for q in [n for n in names if n]:
        for x in search_sillok(web, q):
            if x["url"] in seen:
                continue
            if norm_name(x["headword"]) != norm_name(q) and not norm_name(x["headword"]).startswith(norm_name(q)):
                continue
            seen.add(x["url"])
            out.append({"db": "조선왕조실록사전", "db_label": "조선왕조실록사전", "db_id": x.get("page_title", ""),
                        "name": x["headword"], "hanja": x.get("hanja", ""), "category": "실록사전 표제어",
                        "gloss": sillok_excerpt(web, x["page_title"])[:80] if x.get("page_title") else "",
                        "url": x["url"]})
            if len(out) >= 4:
                return out
    return out


def exact_source(name: str, hanja: str, subclass: str, web=None) -> dict | None:
    """이름이 그대로 걸리는 후보 하나(기계 판단). 한자가 둘 다 있으면 같아야 한다."""
    nh = norm_name(hanja)
    for c in dump_candidates([name], limit=10):
        if norm_name(c["name"]) != norm_name(name):
            continue
        if "인물" in c["category"] and subclass != "인물":
            continue
        if nh and c["hanja"] and nh != norm_name(c["hanja"]):
            continue
        return c
    hits = e4_hits(name)
    if hits:
        return hits[0]
    if web is not None:
        for c in sillok_candidates(web, [name]):
            if norm_name(c["name"]) == norm_name(name) and (not nh or not c["hanja"] or nh == norm_name(c["hanja"])):
                return c
    return None
