"""분석 3단계: 개념 매칭(LLM)."""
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

SYSTEM = "요소마다 주어진 후보 가운데 같은 대상을 고른다. 답은 주어진 JSON 스키마로만, 한국어로 낸다."

GUIDE = """choices에 요소마다 하나씩 적는다. choice는 고른 후보의 번호이고, 맞는 후보가 없으면 비운다.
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
    for c in dump_candidates(names):
        add(c)
    for x in names:
        for c in e4_hits(x):
            add(c)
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
    d = cut_dir(iid)
    reg, s2, s3 = (read_json(d / f) for f in ("01_register.json", "02_elements.json", "03_match.json"))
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

    cons = registry()["concepts"]
    resolved: dict[int, str] = {}
    pending: list[tuple[int, dict, list[dict]]] = []
    for i, e in enumerate(elements, 1):
        e["index"] = i
        own = [x for x in (e["name"], e.get("hanja", "")) if x]
        hit = _reg_match(cons, e["subclass"], own) if e["subclass"] != "미분류" else None
        if hit:
            resolved[i] = hit
            e["match"] = "기존(이름 일치)"
            e["choice"] = "선택지"
            continue
        pending.append((i, e, build_candidates(cons, _names(e), web)))

    rounds = []
    answers: dict[int, dict] = {}
    if pending:
        prompt = build_prompt(scene_id, pending)
        res = llm.call(d / "llm" / "03_match.json", SYSTEM, prompt, [], RESP, label=f"3 개념 매칭 {iid}")
        answers = {a["element"]: a for a in res.get("choices", []) if isinstance(a.get("element"), int)}
        rounds.append({"round": 1, "elements": [i for i, _, _ in pending],
                       "candidates": {f"E{i}": cands for i, _, cands in pending}})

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

        human_nodes, proc_id, event_id = _human_nodes(reg, cons, iid, web, log)
        concepts = dict(cons)
    web.save()

    for i, e in enumerate(elements, 1):
        e["node_id"] = resolved[i]

    img_ids = {im["index"]: im["id"] for im in reg["images"]}
    psg_ref = {p["index"]: (p.get("key") or p.get("url") or "") for p in reg.get("passages") or []}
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
                                 "wearers": [], "part_of": "", "painting": [], "choice": "선택지 없음", "psg": set()})
        x["psg"].update(e.get("passages") or [])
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
            "확신도": max(x["conf"], key=lambda c: RANK.get(c, 9)),
            "누락": ";".join(x["missing"]) if sub == "개념(의례)" else "",
            "근거_이미지": ";".join(img_ids[i] for i in sorted(x["imgs"])),
            "근거": ";".join(dict.fromkeys(psg_ref[i] for i in sorted(x["psg"]) if psg_ref.get(i))),
            "판정": "", "검증": "LLM 초안", "층": "층3", "선택": x["choice"], "출처": iid,
            "색": ";".join(x["colors"]) if sub in ("복식", "복장", "물품", "의장") else "",
            "입은_사람": ";".join(x["wearers"]) if sub in ("복식", "복장", "물품", "의장") else "",
            "속한_것": x["part_of"],
            "그림_주제": ";".join(x["painting"]) if sub in ("물품", "의장") else "",
            "elements": x["elements"],
        })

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
HUMAN_LOG = ("사람 칸의 장소 ", "사람이 적은 절차 ", LEFT_LOG)
HUMAN_ONLY = ("인물", "단체", "사건", "행사")


def _human_nodes(reg: dict, cons: dict, iid: str, web, log: list[str]) -> tuple[list[tuple[str, str]], str, str]:
    h = reg.get("human") or {}
    human_nodes: list[tuple[str, str]] = []
    for key, sub in (("people", "인물"), ("groups", "단체"), ("events", "사건")):
        for name in h.get(key, []):
            human_nodes.append((sub, _human_node(cons, sub, name, iid, web)))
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
    human_statements = []
    llm_targets = {dp["target"] for dp in depicts}
    for sub, nid in human_nodes:
        if nid in llm_targets:
            continue
        human_statements.append({"source": scene_id, "relation": "ekc:depicts", "target": nid, "검증": "입력 메타",
                                 "층": "층3", "선택": "선택지", "출처": iid, "판정": ""})
    human_check = {}
    if proc_id:
        llm_rituals = sorted({dp["target"] for dp in depicts
                              if (concepts.get(dp["target"]) or {}).get("subclass") == "개념(의례)"})
        same = proc_id in llm_targets
        human_check = {"procedure": proc_id, "procedure_name": concepts[proc_id]["name"],
                       "llm_rituals": llm_rituals, "same": same}
        if not same:
            human_statements.append({"source": scene_id, "relation": "ekc:depicts", "target": proc_id, "검증": "입력 메타",
                                     "층": "층3", "선택": "선택지", "출처": iid, "판정": ""})
            log.append(f"사람이 적은 절차 {concepts[proc_id]['name']}({proc_id})와 LLM이 고른 의례 "
                       f"{[(concepts.get(r) or {}).get('name', r) for r in llm_rituals]}가 다름 -> 검수")
    if event_id:
        human_statements.append({"source": work_id, "relation": "ekc:documents", "target": event_id, "검증": "입력 메타",
                                 "층": "층3", "선택": "선택지", "출처": iid, "판정": ""})
    return human_statements, human_check


def _run_keep(iid: str, d, reg: dict, old: dict) -> dict:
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
