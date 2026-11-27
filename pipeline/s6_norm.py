"""규범 관계의 최소판(결정 70): 씬이 아니라 근거에서 규범 관계를 짓는다. 결과는 data/<자리>/06_norm.json이고
5단계가 층 "규범"(인물 · 단체 · 사건 · 행사가 끼면 "사실")으로 싣는다.

두 길:
1. 반차도 직책별 복식(덤프 15049061, 기계): 직책 이름이 정식 신분 노드와 같고(한자가 둘 다 있으면 같아야 함)
   복식 이름이 정식 복식 · 복장 노드와 같으면 `신분 ekc:wears 복식`. 검증 "기계 초안", 근거는 덤프의 레코드.
   자리: data/규범-반차도/06_norm.json
2. 근거 입력의 글(E4, LLM): 본문에 이름이 나오는 정식 노드들과, 그 하위 클래스 짝에 스키마가 허용하는
   규범 관계(채우는 것에 "근거"가 든 짝)만 보이고, 글이 분명히 말하는 관계만 인용과 함께 고르게 한다.
   인용이 본문에 그대로 없으면 버린다. 검증 "LLM 초안". 자리: data/<E4 id>/06_norm.json

돌리기: uv run tric norm   (반차도 + 모든 E4, 그다음 5단계는 따로)
"""
from __future__ import annotations

import csv
import re

from . import llm
from . import schema as SCHEMA
from .candidates import _word_in
from .common import DATA, ROOT, cut_dir, norm_name, now, read_json, registry, write_json

BANCHADO = ROOT / "dumps" / "15049061"
NORM_DIR = DATA / "규범-반차도"


def _ko(s: str) -> tuple[str, str]:
    m = re.match(r"^(.*?)\((.*?)\)\s*$", s or "")
    return (m.group(1).strip(), m.group(2).strip()) if m else ((s or "").strip(), "")


def _formal(cons: dict) -> dict:
    return {nid: c for nid, c in cons.items() if c.get("status", "정식") == "정식" and not SCHEMA.is_media(c["subclass"])}


def banchado() -> dict:
    files = sorted(BANCHADO.glob("*.csv")) if BANCHADO.exists() else []
    if not files:
        print("[6 규범] 반차도 덤프(15049061)가 없다. 건너뜀")
        return {}
    cons = _formal(registry()["concepts"])
    by_name: dict[tuple[str, str], list[tuple[str, dict]]] = {}
    for nid, c in cons.items():
        by_name.setdefault((c["subclass"], norm_name(c["name"])), []).append((nid, c))

    def find(sub: str, name: str, hanja: str):
        for nid, c in by_name.get((sub, norm_name(name)), []):
            if hanja and c.get("hanja") and "?" not in hanja and norm_name(hanja) != norm_name(c["hanja"]):
                continue
            return nid
        return None

    rels: dict[tuple, dict] = {}
    with open(files[0], encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            pn, ph = _ko(r.get("직책명", ""))
            s = find("개념(신분)", pn, ph) or find("개념(역할)", pn, ph)  # 행사 직책(정사 · 사자 등)은 역할 노드
            if not s:
                continue
            fn, fh = _ko(r.get("복식명", ""))
            t = find("복식", fn, fh) or find("복장", fn, fh)
            if not t:
                continue
            k = (s, "ekc:wears", t)
            row = rels.setdefault(k, {"source": s, "relation": "ekc:wears", "target": t, "근거": "", "quote": "",
                                      "검증": "기계 초안", "records": []})
            row["records"].append(r.get("복식착용 아이디", ""))
    out = []
    for row in rels.values():
        recs = sorted(set(row.pop("records")))
        row["근거"] = ";".join(f"덤프15049061/{x}" for x in recs)
        row["quote"] = f"반차도 직책별 복식 착용 정보 {', '.join(recs)}"
        if SCHEMA.relation_allowed(row["relation"], cons[row["source"]]["subclass"], cons[row["target"]]["subclass"]):
            out.append(row)
    res = {"source": "반차도 직책별 복식 착용 정보(덤프 15049061)", "at": now(), "schema_version": SCHEMA.version(),
           "relations": out}
    write_json(NORM_DIR / "06_norm.json", res)
    print(f"[6 규범] 반차도: 관계 {len(out)}")
    return res


SYSTEM = ("너는 한국 전통 의례 · 복식 근거 글을 읽고 지식그래프의 규범 관계를 고르는 담당이다. 글이 분명히 말하는 관계만 "
          "고르고, 짐작하지 않는다. 고른 관계마다 그 근거가 되는 글의 한 구절을 고치지 않고 그대로 인용한다. "
          "답은 주어진 JSON 스키마로만 낸다.")

RESP = {"type": "object", "properties": {"relations": {"type": "array", "items": {"type": "object", "properties": {
    "source": {"type": "string"}, "relation": {"type": "string"}, "target": {"type": "string"},
    "quote": {"type": "string"}}, "required": ["source", "relation", "target", "quote"]}}},
    "required": ["relations"]}


def _menu(present: dict) -> list[str]:
    """본문에 나온 노드의 하위 클래스 짝에 허용되는 규범 관계(근거로 채우는 것)."""
    subs = {c["subclass"] for c in present.values()}
    lines = []
    for rel, v in SCHEMA.relations().items():
        if rel in ("ekc:depicts", "dcterms:isReplacedBy", "owl:sameAs", "edm:isRelatedTo"):
            continue
        for p in v.get("pairs", []):
            if p.get("status", "active") != "active" or "근거" not in (p.get("filled_by") or []):
                continue
            fr = [x for x in SCHEMA._expand(p["from"], "") if x in subs]
            to = [x for x in SCHEMA._expand(p["to"], "") if x in subs]
            if fr and to:
                lines.append(f"- {rel}: {' · '.join(fr)} -> {' · '.join(to)} ({v.get('desc', '')})")
    return lines


def e4(iid: str) -> dict:
    d = cut_dir(iid)
    reg = read_json(d / "01_register.json") or {}
    if reg.get("kind") != "E4":
        return {}
    body = "\n".join(t.get("body", "") for t in reg.get("texts", []))
    cons = _formal(registry()["concepts"])
    present = {nid: c for nid, c in cons.items() if len(c["name"]) >= 2 and _word_in(c["name"], body) >= 0}
    menu = _menu(present)
    res_rel = []
    if len(present) >= 2 and menu:
        names = "\n".join(f"- {c['name']}({c['subclass']})" for c in sorted(present.values(), key=lambda c: c["name"]))
        prompt = (f"근거 글: 「{reg.get('title', '')}」({(reg.get('source') or {}).get('org', '')})\n\n{body}\n\n"
                  f"이 글에 이름이 나오는 노드:\n{names}\n\n쓸 수 있는 관계(시작 -> 끝의 하위 클래스):\n" + "\n".join(menu)
                  + "\n\n위 노드끼리, 위 관계로, 글이 분명히 말하는 것만 고른다. source · target에는 노드 이름을 그대로 적고, "
                  "quote에는 그 근거가 되는 글의 구절을 그대로(30~120자) 적는다. 없으면 빈 목록.")
        res = llm.call(d / "llm" / "06_norm.json", SYSTEM, prompt, [], RESP, label=f"6 규범 관계 {iid}")
        by = {norm_name(c["name"]): nid for nid, c in present.items()}
        flat = re.sub(r"\s+", "", body)
        for r in res.get("relations", []):
            s, t = by.get(norm_name(r.get("source", ""))), by.get(norm_name(r.get("target", "")))
            q = (r.get("quote") or "").strip()
            if not s or not t or s == t or not q or re.sub(r"\s+", "", q) not in flat:
                continue
            if not SCHEMA.relation_allowed(r.get("relation", ""), present[s]["subclass"], present[t]["subclass"]):
                continue
            res_rel.append({"source": s, "relation": r["relation"], "target": t, "quote": q, "검증": "LLM 초안"})
    src = (reg.get("source") or {}).get("url", "")
    ver = {u["url"]: u for u in (read_json(d / "04_verify.json") or {}).get("urls", [])}
    base = src if src and (ver.get(src) or {}).get("opened") else iid
    for r in res_rel:
        r["근거"] = base
    out = {"source": iid, "at": now(), "schema_version": SCHEMA.version(), "nodes_in_text": sorted(present),
           "relations": res_rel}
    write_json(d / "06_norm.json", out)
    print(f"[6 규범] {iid}: 글에 나온 정식 노드 {len(present)} · 관계 {len(res_rel)}")
    return out


def run(iid: str | None = None) -> None:
    if iid:
        e4(iid)
        return
    banchado()
    for p in sorted(DATA.glob("E4-*/01_register.json")):
        e4(p.parent.name)
