"""스키마 정본(schema/schema.json)을 읽고, 코드가 쓰는 표를 만들고, 손으로 고친 파일을 점검한다(결정 51 · 68).

- 코드는 이 모듈의 함수로만 스키마를 본다. 하위 클래스와 관계의 이름 · 설명은 view이고, 코드가 기대는 것은 코드뿐이다.
- 고침은 셋: 더함(언제나 됨), 그만 씀(status "retired": 선택지에서 빠지고 옛 데이터는 유효),
  막음(status "blocked": 영향받는 행을 `impact`로 보이고 옮긴 뒤에만 쓴다).
- 판을 올릴 때마다 schema/versions/<판>.json에 사본을 남긴다(`check --save`). 점검은 바로 앞 판과 비교한다.

명령:
  uv run python -m pipeline.schema check          손으로 고친 파일 점검(앞 판과 비교 포함)
  uv run python -m pipeline.schema check --save   점검이 통과하면 지금 판의 사본을 남김
  uv run python -m pipeline.schema impact         막거나 그만 쓴 항목에 걸리는 지금 결과(out/)의 행
"""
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
    """노드 id 앞 글자의 풀이(D-0002): {"S": "Status", ...}. 정본은 안내 > 용어의 '번호 읽기' 표(server/용어.md)라
    스키마 화면과 꾸러미가 그 표를 읽어 쓴다(풀이를 두 곳에 적지 않게)."""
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
    """'S' -> 'S(Status)'. 풀이가 없으면 글자만."""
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
    """코드 -> (상위 클래스, id 접두어). 매체의 접두어는 W(씬 · 프레임은 W##-K## 꼴)."""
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
    """2단계 LLM이 프레임에서 고를 수 있는 하위 클래스(쓰는 중인 것만)."""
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


# 코드가 이름으로 부르는 관계(판 5, EKC 2025의 이름, D-0020). 옛 이름 -> 새 이름은 옮기기(tric migrate ekc2025)가 쓴다
WITHIN = "ekc:isLocatedIn"          # 공간 계층(한 단계 위로만), 옛 tric:within
BROADER = "ekc:isKindOf"            # 의례의 상위 유형, 옛 skos:broader
HELD_IN = "ekc:isPerformedAt"       # 의례가 치러지는 곳(규범), 옛 tric:heldIn
NEXT = "edm:isNextInSequenceTo"     # 의례의 차례(A가 B 다음), 옛 edm:isNextInSequence
HELD_AT = "ekc:isHeldAt"            # 행사가 열린 곳(사람이 노드 화면에서, 판 7)
DOCUMENTS = "ekc:documents"         # 기록(의궤 · 회화 · 문헌)이 기록한 일(사건), 저작이 기록한 행사
WORN_IN = "ekc:isWornIn"            # 복장 · 복식을 입는 의례(규범, 근거 글 · 사람이 노드 화면에서, 판 9)
RENAMED_RELS = {"tric:within": WITHIN, "skos:broader": BROADER, "tric:heldIn": HELD_IN, "edm:isNextInSequence": NEXT}


def upper_iri(upper: str) -> str:
    """상위 클래스 -> 접두어 꼴 주소(ekc:Clothing · tric:Scene). 표에 없으면 ekc:<이름>."""
    return (load()["fixed"].get("upper_iri") or {}).get(upper) or f"ekc:{upper}"


def ekc_class(code: str, genre: str = "") -> str:
    """하위 클래스가 잇는 EKC 2025 클래스(ekc:의례 등). 없으면 빈 글. 사료 기준은 갈래가 맞을 때만(ekc_genre)."""
    v = subclasses().get(code) or {}
    if v.get("ekc_genre") and v["ekc_genre"] != genre:
        return ""
    return v.get("ekc_class") or ""


def ekc_info() -> dict:
    """바탕 어휘의 판(release · namespace · ontology · version_iri · doi)."""
    return dict(load()["fixed"].get("ekc") or {})


def relation_status(rel: str, s_sub: str, t_sub: str) -> str | None:
    """'active' · 'blocked' · 'retired' 또는 None(스키마에 없는 짝). 막음이 허용보다 앞선다."""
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


# 실존하는 개체: 이것이 낀 관계는 규범이 아니라 사실(결정 75 ②). 고유한 곳(지역 · 시설 · 전각 · 구획)도 실존한다(판 3)
FACT_SUBCLASSES = ("인물", "단체", "사건", "행사", "지역", "시설", "전각", "구획")


def pair_layer(rel: str, s_sub: str, t_sub: str) -> str:
    """관계의 층: 매체 구조 · 씬 관찰 · 사실 · 규범(결정 75 ②).

    짝에 적힌 층이 있으면 그것, depicts는 씬 관찰, 시작이나 끝이 실존하는 것(인물 · 단체 · 사건 · 행사)이면
    사실, 나머지(유형끼리의 일반 규칙)는 규범.
    """
    r = relations().get(rel) or {}
    for p in r.get("pairs", []):
        if s_sub in _expand(p["from"], s_sub) and t_sub in _expand(p["to"], s_sub) and p.get("layer"):
            return p["layer"]
    if rel == "ekc:depicts":
        return "씬 관찰"
    if s_sub in FACT_SUBCLASSES or t_sub in FACT_SUBCLASSES:
        return "사실"
    return "규범"


def extra_fields() -> dict[str, dict]:
    return {k: v for k, v in load()["extra_fields"].items() if v.get("status", "active") == "active"}


def topics() -> list[str]:
    return [k for k, v in load()["topics"].items() if v.get("status", "active") == "active"]


def prompt_part(names: list[str]) -> dict:
    """LLM 응답 재사용 열쇠에 넣을 스키마 부분(D18). 그 단계가 실제로 쓰는 것만."""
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
    """2단계 안내문의 하위 클래스 설명(D20: 스키마에서 만든다)."""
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


# ---------- 점검 ----------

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
    # EKC 2025(판 5): 상위 클래스마다 주소, 하위 클래스가 잇는 EKC 클래스는 ekc: 꼴(이름은 EKC 파일의 글자 그대로, NFC)
    iri = fx.get("upper_iri")
    if iri is not None:
        for u in uppers:
            if not re.fullmatch(r"(ekc|tric):[A-Za-z]+", str(iri.get(u, ""))):
                err.append(f"상위 클래스 {u}: 주소(upper_iri)가 없거나 꼴이 틀림")
    for k, v in subs.items():
        ec = v.get("ekc_class")
        if ec is not None and (not re.fullmatch(r"ekc:\S+", ec) or unicodedata.normalize("NFC", ec) != ec):
            err.append(f"하위 클래스 {k}: ekc_class 꼴({ec})")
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
    # 고정 칸 · 고정 하위 클래스 · 고정 관계는 코드와 함께 바꿀 때만: 판을 올리고 그 판의 changes에 "fixed_changed": true를 적는다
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
    # 상위 클래스 · 접두어를 옮기는 것은 바탕 어휘를 바꿀 때뿐(판 5, D-0020): 그 판의 changes에 fixed_changed와 함께
    # "moved_subclasses"로 적고, 저장된 값은 옮기기 명령(tric migrate)이 함께 옮긴다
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
    """막은 짝 · 그만 쓴 하위 클래스 · 관계에 걸리는 지금 결과의 행(D8의 영향 보고)."""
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
