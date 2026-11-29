"""3단계 개념 매칭: 2단계 요소를 닫힌 선택지에서 고르고, 사람 칸을 노드로 세운다(결정 56 · 62~66 · 70 · 71).

- 선택지(후보)는 정식 상태의 기존 노드 · 덤프 표제어 · 근거 입력(E4)의 본문 · 실록사전에서만 온다(pipeline/candidates.py).
  기존 정식 노드와 이름이 그대로 같으면 LLM 없이 잇는다.
- LLM은 후보 가운데 같은 대상을 고르거나 "선택지 없음"과 까닭 · 제안 이름 · 다시 찾을 낱말(3개까지)을 낸다.
  낱말이 있으면 파이프라인이 다시 찾아 한 번 더 묻는다. 그래도 없으면 상태 "제안" 노드(그래프에서 점선, 수에서 뺌).
  범주부터 맞지 않으면 미분류(X).
- LLM은 관계를 내지 않는다(결정 70). 씬에서 본 "누가 입었나 · 어디에 속하나 · 색 · 그림 주제"는 depicts의 칸으로 둔다.
- 사람 칸(인물 · 단체 · 사건 · 장소 · 절차 · 행사)은 LLM 없이 노드로 세우고 검증 "입력 메타"로 넣는다.
  사람이 적은 절차와 LLM이 고른 의례가 다르면 human_check에 남겨 검수에 올린다.
  사람 칸을 고쳐 빠진 이름은 그 노드의 inputs에서 이 자료를 빼고, 사람 칸에서 생긴 노드가 어느 자료도 가리키지 않으면
  그만 씀으로 돌린다(v0.12.2, B-0044. 같은 이름을 다시 적으면 되살린다).

출력: data/<id>/03_match.json
"""
from __future__ import annotations

import json
import re
import sys

from . import llm
from . import schema as SCHEMA
from .candidates import dump_candidates, e4_hits, exact_source, sillok_candidates
from .common import SUBCLASS, cut_dir, new_node_id, norm_name, now, read_json, read_jsonl, registry, registry_lock, write_json
from .s2_identify import SUBCLASS_ENUM
from .s4_evidence import Web

MAX_CANDS = 8
RANK = {c: i for i, c in enumerate(SCHEMA.values("confidence"))}

RESP = {
    "type": "object",
    "properties": {"choices": {"type": "array", "items": {"type": "object", "properties": {
        "element": {"type": "integer"},
        "choice": {"type": "string"},
        "subclass": {"type": "string", "enum": SUBCLASS_ENUM},
        "reason": {"type": "string"},
        "proposed_name": {"type": "string"},
        "proposed_category": {"type": "string"},
        "search_terms": {"type": "array", "items": {"type": "string"}},
    }, "required": ["element", "choice", "subclass", "reason", "proposed_name", "proposed_category", "search_terms"]}}},
    "required": ["choices"],
}

SYSTEM = ("너는 조선 시대 의례 · 복식 · 기물 지식그래프의 개념 매칭 담당이다. 영상의 한 씬에서 식별된 요소를 "
          "주어진 후보(기존 노드 · 사전 표제어 · 근거 글의 낱말) 가운데 같은 대상에 잇는다. 후보에 없는 이름을 지어내지 않는다. "
          "답은 주어진 JSON 스키마로만, 한국어로 낸다.")

GUIDE = """할 일: choices에 위 요소마다 하나씩.
- choice: 그 요소와 같은 대상(같은 지시 대상)인 후보의 번호(예: "C2"). 표기 차이 · 한자 병기 차이는 같은 대상이다.
  비슷하지만 다른 대상(화관과 족두리, 단령과 곤룡포)이나 이름만 같은 다른 뜻(뜻풀이로 가린다: 정전 正殿과 丁錢, 신부 新婦와 信符)은 고르지 않는다.
  기존 노드와 사전 표제어가 같은 대상이면 기존 노드를 고른다. 색만 다른 이름(홍단령)보다 바탕 이름(단령)을 고른다.
- 맞는 후보가 없으면 choice는 빈 글(선택지 없음). reason에 왜 못 찾았는지, proposed_name에 새로 만든다면 쓸 이름(사전 표제어 꼴),
  search_terms에 다시 찾아볼 낱말을 3개까지(다른 이름 · 상위어 · 한자). 더 찾을 것이 없으면 빈 목록.
- subclass: 요소의 하위 클래스. 틀렸으면 고친다. 어느 하위 클래스에도 맞지 않으면 미분류로 두고 proposed_category에 새 범주의 이름과 정의 한 줄.
- reason: 한 줄.
"""


def _short(s: str, n: int = 70) -> str:
    s = " ".join((s or "").split())
    return s if len(s) <= n else s[:n] + "…"


def _names(e: dict) -> list[str]:
    out = [e["name"]] + [a for a in e.get("alternatives", []) if a]
    if e.get("hanja"):
        out.append(e["hanja"])
    seen, res = set(), []
    for x in out:
        k = norm_name(x)
        if k and k not in seen:
            seen.add(k)
            res.append(x)
    return res


def _reg_match(cons: dict, sub: str, names: list[str]) -> str | None:
    nn = {norm_name(x) for x in names}
    for c in cons.values():
        if c.get("status") != "정식" or c["subclass"] != sub:
            continue
        if norm_name(c["name"]) in nn or nn & {norm_name(a) for a in c.get("aliases", [])}:
            return c["id"]
    return None


def build_candidates(cons: dict, names: list[str], web, skip: set | None = None) -> list[dict]:
    skip = set(skip or ())
    out: list[dict] = []
    taken_src = set()
    nn = {norm_name(x) for x in names}

    def add(c: dict):
        k = (c["db"], c["db_id"])
        if k in skip or k in taken_src:
            return
        taken_src.add(k)
        out.append(c)

    # 1) 정식 상태의 기존 노드(이름 · 다른 이름이 걸리는 것)
    for c in sorted(cons.values(), key=lambda c: c["id"]):
        if c.get("status") != "정식":
            continue
        names_c = {norm_name(c["name"])} | {norm_name(a) for a in c.get("aliases", [])}
        if nn & names_c or any(x and (x in norm_name(c["name"])) for x in nn if len(x) >= 2):
            src = c.get("source") or {}
            if src.get("db_id"):
                taken_src.add((src.get("db"), src.get("db_id")))
            add({"db": "registry", "db_label": f"기존 노드 {c['id']}", "db_id": c["id"], "name": c["name"],
                 "hanja": c.get("hanja", ""), "category": f"{c['class']}/{c['subclass']}",
                 "gloss": src.get("gloss", "") or ", ".join(c.get("aliases", [])), "url": src.get("url", "")})
    # 2) 덤프 표제어
    for c in dump_candidates(names):
        add(c)
    # 3) 근거 입력의 본문
    for x in names:
        for c in e4_hits(x):
            add(c)
    # 4) 실록사전: 이름이 그대로 같은 후보가 아직 없을 때만
    if web is not None and not any(norm_name(c["name"]) in nn for c in out):
        for c in sillok_candidates(web, names[:2]):
            add(c)
    exact = [c for c in out if norm_name(c["name"]) in nn]
    rest = [c for c in out if norm_name(c["name"]) not in nn]
    reg_first = sorted(exact, key=lambda c: c["db"] != "registry") + sorted(rest, key=lambda c: c["db"] != "registry")
    return reg_first[:MAX_CANDS]


def build_prompt(scene_id: str, items: list[tuple[int, dict, list[dict]]], note: str = "") -> str:
    lines = [f"씬 {scene_id}에서 식별된 요소와 그 후보:", ""]
    if note:
        lines += [note, ""]
    for i, e, cands in items:
        alts = ", ".join(e.get("alternatives", []))
        lines.append(f"E{i} | {e['subclass']} | {e['name']} | {e.get('hanja', '')} | 다른 후보: {alts or '없음'} | "
                     f"확신도 {e['confidence']} | 관찰: {_short(e['observation'])}")
        if e.get("prev_reason"):
            lines.append(f"   (1차에서 못 찾음: {e['prev_reason']})")
        if cands:
            for j, c in enumerate(cands, 1):
                lines.append(f"   C{j} | {c['db_label']} | {c['name']} | {c.get('hanja', '')} | {c.get('category', '')} | "
                             f"{_short(c.get('gloss', ''), 60)}")
        else:
            lines.append("   (후보 없음)")
        lines.append("")
    lines.append(GUIDE)
    return "\n".join(lines)


def _new_id(cons: dict, subclass: str) -> str:
    return new_node_id(cons, SUBCLASS[subclass][1])


def _node_for_candidate(cons: dict, cand: dict, sub: str, e: dict, iid: str) -> str:
    if cand["db"] == "registry":
        nid = cand["db_id"]
    else:
        nid = next((c["id"] for c in cons.values() if c.get("status") != "그만 씀" and c["subclass"] == sub and (
            ((c.get("source") or {}).get("db"), (c.get("source") or {}).get("db_id")) == (cand["db"], cand["db_id"])
            or (c.get("status") == "정식" and norm_name(c["name"]) == norm_name(cand["name"])))), None)
        if not nid:
            nid = _new_id(cons, sub)
            cons[nid] = {"id": nid, "class": SUBCLASS[sub][0], "subclass": sub, "name": cand["name"],
                         "hanja": cand.get("hanja", ""), "aliases": [], "first_input": iid, "basis": "화면",
                         "status": "정식", "evidence_status": "자동 후보",
                         "source": {k: cand.get(k, "") for k in ("db", "db_label", "db_id", "name", "hanja", "url", "gloss")},
                         "status_note": f"후보 {cand['db_label']} {cand['db_id']}에서 고름", "inputs": []}
    c = cons[nid]
    if norm_name(e["name"]) != norm_name(c["name"]) and e["name"] not in c.setdefault("aliases", []):
        c["aliases"].append(e["name"])
    if iid not in c.setdefault("inputs", []):
        c["inputs"].append(iid)
    return nid


def _proposal(cons: dict, sub: str, name: str, reason: str, category: str, terms: list[dict], iid: str) -> str:
    nid = next((c["id"] for c in cons.values() if c.get("status") == "제안" and c["subclass"] == sub
                and norm_name(c["name"]) == norm_name(name)), None)
    if not nid:
        # 사람이 합쳤거나 버린 제안(결정 42, pipeline/accept.py)과 이름이 같으면 새로 만들지 않고 그 노드를 다시 쓴다.
        # 5단계가 합친 곳으로 옮겨 싣거나(합침) 싣지 않는다(버림)
        nid = next((c["id"] for c in cons.values() if c.get("status") == "그만 씀" and c.get("handled")
                    and c["subclass"] == sub and norm_name(c["name"]) == norm_name(name)), None)
    if not nid:
        nid = _new_id(cons, sub)
        cons[nid] = {"id": nid, "class": SUBCLASS[sub][0], "subclass": sub, "name": name, "hanja": "",
                     "aliases": [], "first_input": iid, "basis": "화면", "status": "제안",
                     "status_note": "선택지 없음(3단계)", "proposal": {"reason": reason, "category": category,
                                                                   "search_terms": terms}, "inputs": []}
    c = cons[nid]
    if iid not in c.setdefault("inputs", []):
        c["inputs"].append(iid)
    return nid


def _human_node(cons: dict, sub: str, name: str, iid: str, web) -> str:
    def same(c):
        return norm_name(c["name"]) == norm_name(name) or norm_name(name) in {norm_name(a) for a in c.get("aliases", [])}
    nid = next((c["id"] for c in cons.values() if c["subclass"] == sub and c.get("status") != "그만 씀" and same(c)), None)
    # 사람 칸에서 빠져 그만 쓴 노드(B-0044)와 이름이 같으면 그 노드를 되살린다(같은 id라 옛 판정이 다시 붙는다)
    nid = nid or next((c["id"] for c in cons.values() if c["subclass"] == sub and c.get("left_human") and same(c)), None)
    if nid:
        c = cons[nid]
        c.pop("left_human", None)
        if c.get("status") != "정식":
            c["status"] = "정식"
            c["status_note"] = f"사람 칸({iid})에 적힘"
        c["basis"] = "사람 칸"
    else:
        nid = _new_id(cons, sub)
        src = exact_source(name, "", sub, web) if sub in ("개념(의례)",) else None
        cons[nid] = {"id": nid, "class": SUBCLASS[sub][0], "subclass": sub, "name": name, "hanja": "",
                     "aliases": [], "first_input": iid, "basis": "사람 칸", "status": "정식",
                     "status_note": f"사람 칸({iid})에 적힘", "inputs": []}
        if src:
            cons[nid]["source"] = {k: src.get(k, "") for k in ("db", "db_label", "db_id", "name", "hanja", "url")}
            cons[nid]["evidence_status"] = "자동 후보"
    if iid not in cons[nid].setdefault("inputs", []):
        cons[nid]["inputs"].append(iid)
    return nid


def _split(s: str) -> list[str]:
    return [x.strip() for x in re.split(r"[,·、/]| 및 |와 |과 ", s or "") if x.strip()]


def can_keep(iid: str, meta: dict | None = None) -> bool:
    """요소 식별 · 매칭 결과를 그대로 두고 사람 칸만 다시 지을 수 있나(2 · 3단계 결과가 있고 프레임 수가 같음).
    사람이 아는 정보는 2단계 지시문에 들어가지 않으므로(결정 59) 사람 칸 · 쓰임을 고쳐도 요소를 다시 식별할 까닭이 없다.
    meta: 1단계를 돌기 전에 묻는 쪽(웹)이 넘기는 새 원본 meta. 그때의 01_register.json은 앞서 대상에서 뺄 때 쓴 것
    (graph 거짓, 프레임 없음)일 수 있으므로, 대상인지와 프레임 수를 이 meta로 본다. 없으면 01_register.json으로 본다(1단계 뒤)."""
    d = cut_dir(iid)
    reg, s2, s3 = (read_json(d / f) for f in ("01_register.json", "02_elements.json", "03_match.json"))
    # 3단계 결과가 지금 꼴(사람 칸이 따로 있음)이고 지금의 2단계 결과로 지은 것이어야 한다
    # (다시 분석이 3단계에서 멈추면 새 02와 옛 03이 남는다. 그 03을 쓰면 요소와 프레임이 어긋난다)
    if not (s2 and s3 and all(k in s3 for k in ("elements", "depicts", "human_statements"))):
        return False
    if (s3.get("elements_at") or s3.get("at") or "") < (s2.get("at") or ""):
        return False
    if meta is not None:
        from .s1_register import is_target
        target, frames = is_target(meta), len(meta.get("files") or [])
    else:
        target, frames = bool(reg and reg.get("graph")), len((reg or {}).get("images") or [])
    return target and (len(s2.get("images") or []) or frames) == frames


def run(iid: str, keep_elements: bool = False) -> dict:
    """keep_elements: 앞서 지은 03_match.json의 요소 · 매칭 · depicts를 그대로 두고 사람 칸(5 · 7)만 다시 짓는다(LLM 없음)."""
    d = cut_dir(iid)
    reg = read_json(d / "01_register.json")
    s2 = read_json(d / "02_elements.json")
    if not reg or not reg.get("graph"):
        print(f"[3] {iid}: 대상 입력이 아니다")
        return {}
    if s2 is None:
        raise SystemExit(f"2단계가 먼저입니다: {iid}")
    if keep_elements:
        if not can_keep(iid):
            raise SystemExit(f"앞서 만든 3단계 결과가 없거나 프레임이 바뀌었습니다: {iid}(tric run으로 다시 분석하세요)")
        return _run_keep(iid, d, reg, read_json(d / "03_match.json"))
    scene_id = (reg.get("scene") or reg["cut"])["id"]
    work_id = (reg.get("work") or reg["video"])["id"]
    elements = [dict(e) for e in s2["elements"]]
    web = Web()
    log: list[str] = []

    # 1) 기계: 정식 노드와 이름이 그대로 같으면 잇는다. 아니면 후보를 모은다.
    cons = registry()["concepts"]
    resolved: dict[int, str] = {}
    pending: list[tuple[int, dict, list[dict]]] = []
    for i, e in enumerate(elements, 1):
        e["index"] = i
        # 요소 이름(과 한자)만 본다. LLM이 적은 "다른 후보 이름"(alternatives)은 다른 대상일 수 있어 후보 찾기에만 쓴다
        own = [x for x in (e["name"], e.get("hanja", "")) if x]
        hit = _reg_match(cons, e["subclass"], own) if e["subclass"] != "미분류" else None
        if hit:
            resolved[i] = hit
            e["match"] = "기존(이름 일치)"
            e["choice"] = "선택지"
            continue
        pending.append((i, e, build_candidates(cons, _names(e), web)))

    # 2) LLM 1차
    rounds = []
    answers: dict[int, dict] = {}
    if pending:
        prompt = build_prompt(scene_id, pending)
        res = llm.call(d / "llm" / "03_match.json", SYSTEM, prompt, [], RESP, label=f"3 개념 매칭 {iid}")
        answers = {a["element"]: a for a in res.get("choices", []) if isinstance(a.get("element"), int)}
        rounds.append({"round": 1, "elements": [i for i, _, _ in pending],
                       "candidates": {f"E{i}": cands for i, _, cands in pending}})

    # 3) 선택지 없음 + 낱말 -> 다시 찾아 한 번 더
    retry = []
    for i, e, cands in pending:
        a = answers.get(i, {})
        if (a.get("choice") or "").strip():
            continue
        terms = [t for t in a.get("search_terms", []) if t][:3]
        if not terms:
            continue
        shown = {(c["db"], c["db_id"]) for c in cands}
        more = build_candidates(cons, terms, web, skip=shown)
        e["search_log"] = [{"term": t, "found": sum(1 for c in more if norm_name(t) in norm_name(c["name"]))} for t in terms]
        if more:
            e2 = dict(e, prev_reason=a.get("reason", ""))
            retry.append((i, e2, more))
    answers2: dict[int, dict] = {}
    if retry:
        prompt2 = build_prompt(scene_id, retry, note="1차에서 맞는 후보가 없던 요소다. 다시 찾은 후보를 보고 고른다.")
        res2 = llm.call(d / "llm" / "03_match_2.json", SYSTEM, prompt2, [], RESP, label=f"3 개념 매칭(한 번 더) {iid}")
        answers2 = {a["element"]: a for a in res2.get("choices", []) if isinstance(a.get("element"), int)}
        rounds.append({"round": 2, "elements": [i for i, _, _ in retry],
                       "candidates": {f"E{i}": cands for i, _, cands in retry}})
    cand_of = {i: c for i, _, c in pending}
    cand2_of = {i: c for i, _, c in retry}

    # 4) 등록부에 반영
    proposals = []
    with registry_lock() as reg_all:
        cons = reg_all["concepts"]
        for i, e, _ in pending:
            a1, a2 = answers.get(i, {}), answers2.get(i)
            a, cands = (a2, cand2_of[i]) if a2 and (a2.get("choice") or "").strip() else (a1, cand_of[i])
            sub = a.get("subclass") if a.get("subclass") in SUBCLASS_ENUM else e["subclass"]
            m = re.fullmatch(r"C(\d+)", (a.get("choice") or "").strip())
            if m and 1 <= int(m.group(1)) <= len(cands) and sub != "미분류":
                cand = cands[int(m.group(1)) - 1]
                if cand["db"] == "registry" and cand["db_id"] in cons and cons[cand["db_id"]]["subclass"] != sub:
                    sub = cons[cand["db_id"]]["subclass"]
                resolved[i] = _node_for_candidate(cons, cand, sub, e, iid)
                e["match"] = "기존(LLM)" if cand["db"] == "registry" else f"후보({cand['db_label']})"
                e["choice"] = "선택지"
                e["choice_reason"] = a.get("reason", "")
                continue
            last = a2 or a1
            name = (last.get("proposed_name") or e["name"]).strip()
            reason = last.get("reason", "") or "답 없음"
            category = last.get("proposed_category", "") or e.get("proposed_subclass", "")
            e["choice"] = "선택지 없음"
            e["choice_reason"] = reason
            # LLM이 내놓은 이름이 정식 노드의 이름 · 다른 이름과 같으면 그 노드에 잇는다(사람이 받아들인 제안이 다시 제안으로 생기지 않게)
            hit = _reg_match(cons, sub, [name]) if sub != "미분류" else None
            if hit:
                resolved[i] = hit
                e["match"] = "기존(제안한 이름이 같음)"
                if iid not in cons[hit].setdefault("inputs", []):
                    cons[hit]["inputs"].append(iid)
                log.append(f"E{i} {e['name']}: 선택지에는 없었으나 제안한 이름({name})과 정식 노드 {hit}의 이름이 같아 그 노드에 이음")
                continue
            resolved[i] = _proposal(cons, sub, name, reason, category, e.get("search_log", []), iid)
            e["match"] = "선택지 없음"
            proposals.append({"element": i, "node": resolved[i], "name": name, "subclass": sub, "reason": reason,
                              "category": category, "search": e.get("search_log", [])})
        for i, e in enumerate(elements, 1):
            if e.get("match") == "기존(이름 일치)":
                c = cons[resolved[i]]
                if iid not in c.setdefault("inputs", []):
                    c["inputs"].append(iid)

        # 5) 사람 칸(LLM 없음)
        human_nodes, proc_id, event_id = _human_nodes(reg, cons, iid, web, log)
        concepts = dict(cons)
    web.save()

    for i, e in enumerate(elements, 1):
        e["node_id"] = resolved[i]

    # 6) depicts: 화면에 보인 요소마다, 노드마다 하나로 묶는다
    img_ids = {im["index"]: im["id"] for im in reg["images"]}
    by_name: dict[str, str] = {}
    for e in elements:
        for x in [e["name"]] + e.get("alternatives", []):
            by_name.setdefault(norm_name(x), e["node_id"])
        by_name.setdefault(norm_name(concepts[e["node_id"]]["name"]), e["node_id"])
    status_nodes = {e["node_id"] for e in elements if concepts[e["node_id"]]["subclass"] in ("개념(신분)", "개념(역할)")}
    dep: dict[str, dict] = {}
    for e in elements:
        nid = e["node_id"]
        x = dep.setdefault(nid, {"obs": [], "conf": [], "imgs": set(), "missing": [], "elements": [], "colors": [],
                                 "wearers": [], "part_of": "", "painting": [], "choice": "선택지 없음"})
        x["obs"].append(e.get("observation", ""))
        x["conf"].append(e.get("confidence", "불확실"))
        x["imgs"].update(e["images"])
        x["missing"] += [m for m in e.get("missing", []) if m and m not in x["missing"]]
        x["elements"].append(e["index"])
        x["colors"] += [c for c in e.get("colors", []) if c and c not in x["colors"]]
        for w in _split(e.get("wearer_or_user", "")):
            wid = by_name.get(norm_name(w))
            v = wid if wid in status_nodes else f"{w}(노드 없음)"
            if v not in x["wearers"]:
                x["wearers"].append(v)
        if e.get("part_of") and not x["part_of"]:
            pid = by_name.get(norm_name(e["part_of"]))
            x["part_of"] = pid if pid and pid != nid else f"{e['part_of']}(노드 없음)"
        if e.get("painting_subject") and e["painting_subject"] not in x["painting"]:
            x["painting"].append(e["painting_subject"])
        if e.get("choice") == "선택지":
            x["choice"] = "선택지"
    depicts = []
    for nid, x in dep.items():
        sub = concepts[nid]["subclass"]
        depicts.append({
            "source": scene_id, "relation": "ekc:depicts", "target": nid,
            "관찰": " / ".join(dict.fromkeys(o for o in x["obs"] if o)),
            "확신도": max(x["conf"], key=lambda c: RANK.get(c, 9)),  # 묶으면 낮은 쪽(결정 45)
            "누락": ";".join(x["missing"]) if sub == "개념(의례)" else "",
            "근거_이미지": ";".join(img_ids[i] for i in sorted(x["imgs"])),
            "판정": "", "검증": "LLM 초안", "층": "씬 관찰", "선택": x["choice"], "출처": iid,
            "색": ";".join(x["colors"]) if sub in ("복식", "복장", "물품") else "",
            "입은_사람": ";".join(x["wearers"]) if sub in ("복식", "복장", "물품") else "",
            "속한_것": x["part_of"],
            "그림_주제": ";".join(x["painting"]) if sub == "물품" else "",
            "elements": x["elements"],
        })

    # 7) 사람 칸의 문장(검증 "입력 메타")
    human_statements, human_check = _human_statements(human_nodes, proc_id, event_id, depicts, concepts,
                                                      scene_id, work_id, iid, log)

    node_ids = sorted({e["node_id"] for e in elements} | {s["target"] for s in human_statements})
    out = {"input_id": iid, "cut_id": scene_id, "scene_id": scene_id, "work_id": work_id, "at": now(),
           "schema_version": SCHEMA.version(), "llm": "llm/03_match.json",
           "elements": elements, "depicts": depicts, "human_statements": human_statements,
           "human_check": human_check, "proposals": proposals, "rounds": rounds,
           "relations": [], "node_ids": node_ids, "context_nodes": [], "log": log}
    write_json(d / "03_match.json", out)
    n_new = sum(1 for e in elements if str(e.get("match", "")).startswith("후보"))
    print(f"[3 개념 매칭] {iid}: 요소 {len(elements)} -> 노드 {len(set(resolved.values()))}"
          f"(기존 {sum(1 for e in elements if str(e.get('match', '')).startswith('기존'))} · 후보에서 새로 {n_new} · "
          f"선택지 없음 {len(proposals)}) · depicts {len(depicts)} · 사람 칸 {len(human_statements)}"
          f" · LLM {len(rounds)}회")
    return out


LEFT_LOG = "사람 칸에서 빠짐 "
HUMAN_LOG = ("사람 칸의 장소 ", "사람이 적은 절차 ", LEFT_LOG)  # 사람 칸에서 나온 기록 줄(사람 칸만 다시 지을 때 새로 씀)
HUMAN_ONLY = ("인물", "단체", "사건", "행사")   # 사람 칸으로만 생기는 종류(LLM이 고르지 않는다)


def _human_nodes(reg: dict, cons: dict, iid: str, web, log: list[str]) -> tuple[list[tuple[str, str]], str, str]:
    """5) 사람 칸(인물 · 단체 · 사건 · 고유 장소 · 절차 · 행사)을 노드로(LLM 없음). 등록부 잠금 안에서 부른다."""
    h = reg.get("human") or {}
    human_nodes: list[tuple[str, str]] = []
    for key, sub in (("people", "인물"), ("groups", "단체"), ("events", "사건")):
        for name in h.get(key, []):
            human_nodes.append((sub, _human_node(cons, sub, name, iid, web)))
    # 고유한 곳은 공간 계층(지역 · 시설 · 전각 · 구획)의 노드에서만 고른다(스키마 판 3). 없는 이름은 노드를 만들지 않는다
    # (사람이 노드 만들기에서 단계 · 상위 · 근거와 함께 만든다. 웹의 칸도 계층에 있는 이름만 받는다)
    from .nodes import PLACE_LEVELS, find_name
    for name in h.get("places", []):
        pid = find_name(cons, PLACE_LEVELS, name)
        if pid:
            if iid not in cons[pid].setdefault("inputs", []):
                cons[pid]["inputs"].append(iid)
            human_nodes.append((cons[pid]["subclass"], pid))
        else:
            log.append(f"사람 칸의 장소 {name}: 공간 계층에 없는 이름이라 잇지 않음(홈 > 등록 > 노드 만들기의 장소 계층에서 먼저 만든다)")
    proc_id = _human_node(cons, "개념(의례)", h["procedure"], iid, web) if h.get("procedure") else ""
    event_id = _human_node(cons, "행사", h["work_event"], iid, web) if h.get("work_event") else ""
    _drop_left(cons, iid, {nid for _, nid in human_nodes} | {event_id}, log)
    return human_nodes, proc_id, event_id


def _drop_left(cons: dict, iid: str, now_ids: set[str], log: list[str]) -> None:
    """이 자료의 사람 칸에서 빠진 노드(인물 · 단체 · 사건 · 행사 · 고유 장소)의 inputs에서 이 자료를 뺀다(v0.12.2, B-0044).
    사람 칸에서 생긴 노드(사람이 만든 것 · 씨앗이 아님)가 그래서 어느 자료도 가리키지 않고 다른 데서도 쓰이지 않으면 그만 씀으로
    돌린다. 지우지 않는다: id는 다시 쓰지 않고(결정 46), 같은 이름이 다시 오면 _human_node가 되살린다.
    절차(개념(의례))는 LLM도 고르므로 건드리지 않는다."""
    from .nodes import PLACE_LEVELS, active
    used = None
    for nid, c in cons.items():
        if nid in now_ids or c.get("subclass") not in (*HUMAN_ONLY, *PLACE_LEVELS) or iid not in (c.get("inputs") or []):
            continue
        c["inputs"] = [x for x in c["inputs"] if x != iid]
        if (c["inputs"] or c.get("made") or c.get("basis") != "사람 칸" or c.get("subclass") not in HUMAN_ONLY
                or not active(c)):
            continue
        used = _used_elsewhere(cons) if used is None else used
        if nid in used:
            continue
        c["status"], c["status_note"] = "그만 씀", f"{iid}의 사람 칸에서 빠져 어느 자료도 가리키지 않음"
        c["left_human"] = {"input": iid, "at": now()}
        log.append(f"{LEFT_LOG}{nid} {c['name']}({c['subclass']}): 어느 자료도 가리키지 않아 그만 씀(같은 이름을 다시 적으면 되살림)")


def _used_elsewhere(cons: dict) -> set[str]:
    """사람 칸 밖에서 쓰는 노드: 등록부 관계의 두 끝 · 사료 기준의 칸 · 맞는 노드로 바꾸기에서 고른 노드."""
    from . import exemplar
    from .reviews import default_file
    used: set[str] = set()
    for nid, c in cons.items():
        for x in c.get("links") or []:
            used.update({nid, x.get("to", "")})

    def walk(o):
        if isinstance(o, dict):
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)
        elif isinstance(o, str) and o in cons:
            used.add(o)
    for m in exemplar.default().all():
        walk(m.get("exemplar") or {})
    used.update(ev["to"] for ev in read_jsonl(default_file()) if isinstance(ev, dict) and ev.get("ev") == "judge" and ev.get("to"))
    return used


def _human_statements(human_nodes, proc_id: str, event_id: str, depicts: list[dict], concepts: dict,
                      scene_id: str, work_id: str, iid: str, log: list[str]) -> tuple[list[dict], dict]:
    """7) 사람 칸의 문장(검증 "입력 메타")과 절차 확인(사람이 적은 절차와 LLM이 고른 의례가 다르면 검수)."""
    human_statements = []
    llm_targets = {dp["target"] for dp in depicts}
    for sub, nid in human_nodes:
        if nid in llm_targets:
            continue
        human_statements.append({"source": scene_id, "relation": "ekc:depicts", "target": nid, "검증": "입력 메타",
                                 "층": "씬 관찰", "선택": "선택지", "출처": iid, "판정": ""})
    human_check = {}
    if proc_id:
        llm_rituals = sorted({dp["target"] for dp in depicts
                              if (concepts.get(dp["target"]) or {}).get("subclass") == "개념(의례)"})
        same = proc_id in llm_targets
        human_check = {"procedure": proc_id, "procedure_name": concepts[proc_id]["name"],
                       "llm_rituals": llm_rituals, "same": same}
        if not same:
            human_statements.append({"source": scene_id, "relation": "ekc:depicts", "target": proc_id, "검증": "입력 메타",
                                     "층": "씬 관찰", "선택": "선택지", "출처": iid, "판정": ""})
            log.append(f"사람이 적은 절차 {concepts[proc_id]['name']}({proc_id})와 LLM이 고른 의례 "
                       f"{[(concepts.get(r) or {}).get('name', r) for r in llm_rituals]}가 다름 -> 검수")
    if event_id:
        human_statements.append({"source": work_id, "relation": "ekc:documents", "target": event_id, "검증": "입력 메타",
                                 "층": "씬 관찰", "선택": "선택지", "출처": iid, "판정": ""})
    return human_statements, human_check


def _run_keep(iid: str, d, reg: dict, old: dict) -> dict:
    """사람 칸만 다시(요소 · 매칭 · depicts · 제안은 앞서 지은 그대로). LLM을 부르지 않는다."""
    scene_id = (reg.get("scene") or reg["cut"])["id"]
    work_id = (reg.get("work") or reg["video"])["id"]
    log = [x for x in old.get("log") or [] if not str(x).startswith(HUMAN_LOG)]
    web = Web()
    with registry_lock() as reg_all:
        cons = reg_all["concepts"]
        human_nodes, proc_id, event_id = _human_nodes(reg, cons, iid, web, log)
        concepts = dict(cons)
    web.save()
    depicts = old["depicts"]
    human_statements, human_check = _human_statements(human_nodes, proc_id, event_id, depicts, concepts,
                                                      scene_id, work_id, iid, log)
    elements = old["elements"]
    node_ids = sorted({e["node_id"] for e in elements if e.get("node_id")} | {x["target"] for x in depicts}
                      | {x["target"] for x in human_statements})
    out = {**old, "input_id": iid, "cut_id": scene_id, "scene_id": scene_id, "work_id": work_id, "at": now(),
           "human_statements": human_statements, "human_check": human_check, "node_ids": node_ids, "log": log,
           "elements_at": old.get("elements_at") or old.get("at", "")}
    write_json(d / "03_match.json", out)
    print(f"[3 사람 칸만] {iid}: 요소 · 매칭은 {out['elements_at']}의 것 그대로 · depicts {len(depicts)} · "
          f"사람 칸 {len(human_statements)} · LLM 0회")
    return out


if __name__ == "__main__":
    run(sys.argv[1])
