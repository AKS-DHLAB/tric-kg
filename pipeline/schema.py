"""스키마(schema/schema.json)를 읽고 점검한다. 점검: python -m pipeline.schema check"""
from __future__ import annotations

import csv
import json
import re
import sys
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCHEMA_FILE = ROOT / "schema" / "schema.json"
VERSIONS = ROOT / "schema" / "versions"

GLOSSARY_FILE = ROOT / "server" / "용어.md"


def prefix_gloss() -> dict[str, str]:
    try:
        text = GLOSSARY_FILE.read_text(encoding="utf-8")
    except OSError:
        return {}
    out: dict[str, str] = {}
    sec = text.split("## 번호 읽기", 1)[1].split("\n## ", 1)[0] if "## 번호 읽기" in text else ""
    for line in sec.splitlines():
        m = re.match(r"^\|\s*([A-Z])\s*\|\s*([^|]+?)\s*\|", line)
        if m:
            out[m.group(1)] = m.group(2)
    return out


def prefix_text(prefix: str) -> str:
    g = prefix_gloss().get((prefix or "")[:1], "")
    return f"{prefix}({g})" if prefix and g else (prefix or "")


MEDIA_ID_RE = {
    "work": re.compile(r"^W\d{2,}$"),
    "scene": re.compile(r"^W\d{2,}-K\d{2,}$"),
    "frame": re.compile(r"^W\d{2,}-K\d{2,}-I\d{2,}$"),
}

_cache: dict = {"mtime": None, "data": None}


def load() -> dict:
    m = SCHEMA_FILE.stat().st_mtime
    if _cache["mtime"] != m:
        with open(SCHEMA_FILE, encoding="utf-8") as f:
            _cache["data"] = json.load(f)
        _cache["mtime"] = m
    return _cache["data"]


def version() -> int:
    return int(load()["schema_version"])


def values(kind: str) -> list[str]:
    return list(load()["fixed"]["values"][kind])


def media() -> list[str]:
    return list(load()["fixed"]["media"])


def subclasses(active_only: bool = False) -> dict[str, dict]:
    subs = load()["subclasses"]
    return {k: v for k, v in subs.items() if not active_only or v.get("status", "active") == "active"}


def subclass_table() -> dict[str, tuple[str, str]]:
    return {k: (v["upper"], v["prefix"][0]) for k, v in subclasses().items()}


def display_name(code: str) -> str:
    return (subclasses().get(code) or {}).get("name", code)


def is_media(code: str) -> bool:
    return code in media()


def concept_subclasses() -> list[str]:
    return [k for k in subclasses() if not is_media(k)]


def depicts_targets() -> set[str]:
    return {k for k, v in subclasses(True).items() if v.get("depicts_target")}


def llm_pickable() -> list[str]:
    return [k for k, v in subclasses(True).items() if v.get("llm_pick") in ("예", "유형만")]


def judged(code: str) -> str | None:
    return (subclasses().get(code) or {}).get("judged")


def _expand(spec, src: str | None = None) -> set[str]:
    if spec == "@depicts_target":
        return depicts_targets()
    if spec == "@concepts":
        return set(concept_subclasses())
    if spec == "@any":
        return set(subclasses())
    if spec == "@same":
        return {src} if src else set(subclasses())
    return set(spec)


def relations() -> dict[str, dict]:
    return load()["relations"]


WITHIN = "ekc:isLocatedIn"
BROADER = "ekc:isKindOf"
HELD_IN = "ekc:isPerformedAt"
NEXT = "edm:isNextInSequenceTo"
HELD_AT = "ekc:isHeldAt"
DOCUMENTS = "ekc:documents"
WORN_IN = "ekc:isWornIn"
RENAMED_RELS = {"tric:within": WITHIN, "skos:broader": BROADER, "tric:heldIn": HELD_IN, "edm:isNextInSequence": NEXT}


def upper_iri(upper: str) -> str:
    return (load()["fixed"].get("upper_iri") or {}).get(upper) or f"ekc:{upper}"


def parent(code: str) -> str:
    return (subclasses().get(code) or {}).get("parent") or ""


def with_children(code: str) -> tuple[str, ...]:
    return (code, *(k for k, v in subclasses().items() if v.get("parent") == code))


def ekc_class(code: str, genre: str = "") -> str:
    v = subclasses().get(code) or {}
    if v.get("ekc_genre") and v["ekc_genre"] != genre:
        return ""
    return v.get("ekc_class") or ""


def ekc_info() -> dict:
    return dict(load()["fixed"].get("ekc") or {})


def relation_status(rel: str, s_sub: str, t_sub: str) -> str | None:
    r = relations().get(rel)
    if not r:
        return None
    found = None
    for p in r.get("pairs", []):
        if s_sub in _expand(p["from"], s_sub) and t_sub in _expand(p["to"], s_sub):
            st = p.get("status", "active")
            if st == "blocked":
                return "blocked"
            if st == "active" or found is None:
                found = st
    return found


def relation_allowed(rel: str, s_sub: str, t_sub: str) -> bool:
    return relation_status(rel, s_sub, t_sub) == "active"


def pair_layer(rel: str, s_sub: str, t_sub: str) -> str:
    r = relations().get(rel) or {}
    for p in r.get("pairs", []):
        if s_sub in _expand(p["from"], s_sub) and t_sub in _expand(p["to"], s_sub) and p.get("layer"):
            return p["layer"]
    return "층3" if rel == "ekc:depicts" else "층1"


def extra_fields() -> dict[str, dict]:
    return {k: v for k, v in load()["extra_fields"].items() if v.get("status", "active") == "active"}


def topics() -> list[str]:
    return [k for k, v in load()["topics"].items() if v.get("status", "active") == "active"]


def prompt_part(names: list[str]) -> dict:
    s = load()
    out = {}
    for n in names:
        if n == "subclasses":
            out[n] = {k: {f: v.get(f) for f in ("name", "desc", "examples", "neighbors", "name_rule", "llm_pick", "status")}
                      for k, v in s["subclasses"].items()}
        else:
            out[n] = s.get(n) if n in s else s["fixed"].get(n)
    return out


def guide_lines() -> list[str]:
    lines = []
    for k in llm_pickable():
        v = subclasses()[k]
        ex = ", ".join(v.get("examples", []))
        line = f"   - {v['name']}: {v.get('desc', '')}"
        if ex:
            line += f"(예: {ex})"
        if v.get("neighbors"):
            line += f" 헷갈리는 이웃: {v['neighbors']}"
        if v.get("name_rule"):
            line += f" 이름 짓기: {v['name_rule']}"
        lines.append(line)
    return lines


def check(data: dict | None = None, prev: dict | None = None) -> list[str]:
    s = data if data is not None else load()
    err: list[str] = []
    fx = s.get("fixed", {})
    vals = fx.get("values", {})
    uppers = set(fx.get("upper_classes", {}))
    subs = s.get("subclasses", {})
    item_st = set(vals.get("item_status", []))
    filled = set(vals.get("filled_by", []))
    for m in fx.get("media", []):
        if m not in subs:
            err.append(f"매체 {m}이(가) subclasses에 없음")
    if fx.get("unclassified") not in subs:
        err.append("미분류 하위 클래스가 없음")
    prefixes: dict[str, list[str]] = {}
    for k, v in subs.items():
        for f in ("name", "upper", "prefix", "status", "llm_pick"):
            if f not in v:
                err.append(f"하위 클래스 {k}: {f} 칸이 없음")
        if v.get("upper") not in uppers:
            err.append(f"하위 클래스 {k}: 상위 클래스 {v.get('upper')}가 고정 칸에 없음")
        if v.get("status") not in item_st:
            err.append(f"하위 클래스 {k}: 상태 {v.get('status')}")
        if v.get("llm_pick") not in ("예", "유형만", "아니오"):
            err.append(f"하위 클래스 {k}: llm_pick {v.get('llm_pick')}")
        if v.get("judged") not in (None, "판정", "정체 확인"):
            err.append(f"하위 클래스 {k}: judged {v.get('judged')}")
        if k not in fx.get("media", []):
            p = v.get("prefix", "")
            if not re.fullmatch(r"[A-Z]", p):
                err.append(f"하위 클래스 {k}: 접두어는 대문자 하나({p})")
            prefixes.setdefault(p, []).append(k)
    for p, ks in prefixes.items():
        ups = {subs[k]["upper"] for k in ks}
        if len(ups) > 1:
            err.append(f"접두어 {p}를 상위 클래스가 다른 하위 클래스가 함께 씀: {ks}")
    iri = fx.get("upper_iri")
    if iri is not None:
        for u in uppers:
            if not re.fullmatch(r"(ekc|tric):[A-Za-z]+", str(iri.get(u, ""))):
                err.append(f"상위 클래스 {u}: 주소(upper_iri)가 없거나 꼴이 틀림")
    for k, v in subs.items():
        ec = v.get("ekc_class")
        if ec is not None and (not re.fullmatch(r"ekc:\S+", ec) or unicodedata.normalize("NFC", ec) != ec):
            err.append(f"하위 클래스 {k}: ekc_class 꼴({ec})")
        if v.get("parent") is not None:
            up = subs.get(v["parent"]) or {}
            if not up or up.get("parent") or (up.get("upper"), up.get("prefix")) != (v.get("upper"), v.get("prefix")):
                err.append(f"하위 클래스 {k}: 위의 하위 클래스(parent) {v['parent']}가 없거나 상위 클래스 · 접두어가 다름")
        if v.get("ekc_genre") is not None and v["ekc_genre"] not in vals.get("exemplar_genre", []):
            err.append(f"하위 클래스 {k}: ekc_genre {v['ekc_genre']}")

    def chk_spec(spec, where):
        if isinstance(spec, str):
            if spec not in ("@depicts_target", "@concepts", "@any", "@same"):
                err.append(f"{where}: 모르는 표지 {spec}")
            return
        for x in spec:
            if x not in subs:
                err.append(f"{where}: 없는 하위 클래스 {x}")

    for rel, r in s.get("relations", {}).items():
        if not re.fullmatch(r"[a-z]+:[A-Za-z]+", rel):
            err.append(f"관계 이름 꼴: {rel}")
        for i, p in enumerate(r.get("pairs", []), 1):
            w = f"관계 {rel} 짝 {i}"
            chk_spec(p.get("from"), w)
            chk_spec(p.get("to"), w)
            if p.get("status", "active") not in item_st:
                err.append(f"{w}: 상태 {p.get('status')}")
            for fb in p.get("filled_by", []):
                if fb not in filled:
                    err.append(f"{w}: 채우는 쪽 {fb}")
            if p.get("layer") and p["layer"] not in vals.get("layer", []):
                err.append(f"{w}: 층 {p['layer']}")
    for k, v in s.get("extra_fields", {}).items():
        chk_spec(v.get("applies_to", []), f"덧칸 {k}")
    vers = [c.get("version") for c in s.get("changes", [])]
    if s.get("schema_version") not in vers:
        err.append(f"changes에 판 {s.get('schema_version')}의 기록(누가 · 언제 · 왜)이 없음")
    for c in s.get("changes", []):
        for f in ("version", "at", "by", "why"):
            if not c.get(f):
                err.append(f"changes 판 {c.get('version')}: {f} 칸이 비었음")

    if prev is None:
        prev = _prev_version(s.get("schema_version"))
    if prev is not None:
        err += _compare(prev, s)
    return err


def _prev_version(cur) -> dict | None:
    if not VERSIONS.exists():
        return None
    vs = sorted(int(p.stem) for p in VERSIONS.glob("*.json") if p.stem.isdigit())
    if not vs:
        return None
    last = vs[-1]
    with open(VERSIONS / f"{last}.json", encoding="utf-8") as f:
        prev = json.load(f)
    if prev == load() and cur == last:
        return None
    return prev


def _compare(prev: dict, cur: dict) -> list[str]:
    err = []
    same_content = {k: v for k, v in prev.items() if k not in ("schema_version", "changes")} == \
                   {k: v for k, v in cur.items() if k not in ("schema_version", "changes")}
    if not same_content and cur.get("schema_version", 0) <= prev.get("schema_version", 0):
        err.append(f"내용이 바뀌었는데 판 번호가 그대로({cur.get('schema_version')}). 판을 올리고 changes에 적는다")
    declared = cur.get("schema_version", 0) > prev.get("schema_version", 0) and any(
        c.get("version") == cur.get("schema_version") and c.get("fixed_changed") is True for c in cur.get("changes", []))
    if prev.get("fixed") != cur.get("fixed"):
        if not declared:
            err.append("고정 칸(fixed)이 바뀜. 고정 칸은 손으로 고치지 않는다(코드와 함께 바꿀 때만: 판을 올리고 "
                       "그 판의 changes에 \"fixed_changed\": true를 적는다)")
    for sec in ("subclasses", "relations", "extra_fields", "topics"):
        for k in prev.get(sec, {}):
            if k not in cur.get(sec, {}):
                err.append(f"{sec}의 {k}가 지워짐. 지우지 않고 status를 retired로 둔다")
    moved = set()
    if declared:
        for c in cur.get("changes", []):
            if c.get("version") == cur.get("schema_version"):
                moved.update(c.get("moved_subclasses") or [])
    for k, v in prev.get("subclasses", {}).items():
        c = cur.get("subclasses", {}).get(k)
        if c and (c.get("upper") != v.get("upper") or c.get("prefix") != v.get("prefix")) and k not in moved:
            err.append(f"하위 클래스 {k}의 상위 클래스 · 접두어가 바뀜(id가 바뀌므로 안 됨). 새 하위 클래스를 더하고 옮긴다")
        if v.get("fixed") and c and c != v and not declared:
            err.append(f"고정 하위 클래스 {k}가 바뀜")
    for rel, v in prev.get("relations", {}).items():
        c = cur.get("relations", {}).get(rel)
        if c and len(c.get("pairs", [])) < len(v.get("pairs", [])):
            err.append(f"관계 {rel}의 짝이 지워짐. 지우지 않고 status를 retired · blocked로 둔다")
        if v.get("fixed") and c and c != v and not declared:
            err.append(f"고정 관계 {rel}가 바뀜")
    return err


def impact(nodes_csv: Path | None = None, edges_csv: Path | None = None) -> list[str]:
    nodes_csv = nodes_csv or ROOT / "out" / "nodes.csv"
    edges_csv = edges_csv or ROOT / "out" / "edges.csv"
    if not nodes_csv.exists():
        return []
    with open(nodes_csv, encoding="utf-8-sig", newline="") as f:
        nodes = {r["id"]: r for r in csv.DictReader(f)}
    with open(edges_csv, encoding="utf-8-sig", newline="") as f:
        edges = list(csv.DictReader(f))
    subs = subclasses()
    out = []
    for n in nodes.values():
        v = subs.get(n["subclass"])
        if v is None:
            out.append(f"노드 {n['id']} {n['name']}: 스키마에 없는 하위 클래스 {n['subclass']}")
        elif v.get("status") == "retired":
            out.append(f"노드 {n['id']} {n['name']}: 그만 쓴 하위 클래스 {n['subclass']}(옛 데이터로는 유효)")
    for e in edges:
        s, t = nodes.get(e["source"]), nodes.get(e["target"])
        if not s or not t:
            continue
        st = relation_status(e["relation"], s["subclass"], t["subclass"])
        if st in ("blocked", None):
            out.append(f"관계 {e['source']}({s['subclass']}) {e['relation']} {e['target']}({t['subclass']}): "
                       f"{'막은 짝' if st else '스키마에 없는 짝'}. 그만 쓰거나 다른 관계 · 노드로 옮긴다")
        elif st == "retired":
            out.append(f"관계 {e['source']} {e['relation']} {e['target']}: 그만 쓴 짝(옛 데이터로는 유효)")
    return out


def main(argv: list[str]) -> int:
    cmd = argv[0] if argv else "check"
    if cmd == "check":
        err = check()
        if err:
            print("스키마 점검: 오류 " + str(len(err)))
            for e in err:
                print("  - " + e)
            return 1
        print(f"스키마 점검: 통과(판 {version()}, 하위 클래스 {len(subclasses())}, 관계 {len(relations())})")
        if "--save" in argv:
            VERSIONS.mkdir(parents=True, exist_ok=True)
            p = VERSIONS / f"{version()}.json"
            p.write_text(json.dumps(load(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            print(f"사본: {p.relative_to(ROOT)}")
        return 0
    if cmd == "impact":
        rows = impact()
        print("\n".join(rows) if rows else "걸리는 행 없음")
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
