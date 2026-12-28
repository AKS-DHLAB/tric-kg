"""제안 노드를 사람이 처리하는 일: 합치기, 정식으로 올리기, 버리기, 되돌리기."""
from __future__ import annotations

from .common import DATA, josa, norm_name, now, read_json, registry_lock

MERGED, PROMOTED, DROPPED = "합침", "정식으로", "버림"


class AcceptError(Exception):
    pass


def merged_map(cons: dict) -> dict[str, str]:
    out = {}
    for nid, c in cons.items():
        if c.get("status") != "그만 씀" or not c.get("replaced_by"):
            continue
        seen, cur = {nid}, c["replaced_by"]
        while cur in cons and cons[cur].get("status") == "그만 씀" and cons[cur].get("replaced_by") and cur not in seen:
            seen.add(cur)
            cur = cons[cur]["replaced_by"]
        if cur in cons and cur not in seen:
            out[nid] = cur
    return out


def dropped(cons: dict) -> set[str]:
    return {nid for nid, c in cons.items() if c.get("status") == "그만 씀" and not c.get("replaced_by")
            and (c.get("handled") or {}).get("action") == DROPPED}


def scene_uses(nid: str | None = None) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for p in sorted(DATA.glob("*/03_match.json")):
        m = read_json(p) or {}
        if "human_statements" not in m:
            continue
        names = {e.get("index"): e.get("name", "") for e in m.get("elements", [])}
        for x in m.get("proposals", []):
            if nid and x.get("node") != nid:
                continue
            out.setdefault(x.get("node", ""), []).append({
                "input": m.get("input_id", p.parent.name), "scene": m.get("scene_id") or m.get("cut_id", ""),
                "name": x.get("name", ""), "element": names.get(x.get("element"), ""), "reason": x.get("reason", ""),
                "category": x.get("category", ""), "search": x.get("search", [])})
    return out


def _element_names(nid: str) -> list[str]:
    out = []
    for p in sorted(DATA.glob("*/03_match.json")):
        m = read_json(p) or {}
        for e in m.get("elements", []):
            if e.get("node_id") == nid and e.get("name") and e["name"] not in out:
                out.append(e["name"])
    return out


def _proposal(cons: dict, nid: str) -> dict:
    c = cons.get(nid)
    if c is None:
        raise AcceptError(f"없는 노드입니다: {nid}")
    if c.get("status") != "제안":
        raise AcceptError(f"{josa(nid + ' ' + c.get('name', ''), '은/는')} 제안 노드가 아닙니다(지금 상태: {c.get('status', '')}). 이미 처리했으면 되돌린 뒤에 하세요.")
    return c


def merge(nid: str, into: str, by: str) -> tuple[dict, dict]:
    with registry_lock() as reg:
        cons = reg["concepts"]
        c = _proposal(cons, nid)
        t = cons.get(into)
        if t is None or into == nid:
            raise AcceptError("합칠 곳의 노드를 고르세요(자기 자신에게는 합칠 수 없습니다).")
        if t.get("status") not in ("정식", "제안"):
            raise AcceptError(f"{josa(into + ' ' + t.get('name', ''), '은/는')} 그만 쓰는 노드라 합칠 수 없습니다.")
        if t.get("subclass") != c.get("subclass"):
            raise AcceptError(f"종류가 같은 노드에만 합칠 수 있습니다({nid}는 {c.get('subclass')}, {into}는 {t.get('subclass')}).")
        before = dict(c)
        names = [x for x in [c["name"]] + list(c.get("aliases") or []) + _element_names(nid) if x]
        have = {norm_name(t["name"])} | {norm_name(a) for a in t.get("aliases") or []}
        added = []
        for x in names:
            if norm_name(x) not in have:
                have.add(norm_name(x))
                added.append(x)
        t.setdefault("aliases", []).extend(added)
        added_inputs = [i for i in c.get("inputs") or [] if i not in (t.get("inputs") or [])]
        t.setdefault("inputs", []).extend(added_inputs)
        c["handled"] = {"action": MERGED, "by": by, "at": now(), "into": into, "added_aliases": added,
                        "added_inputs": added_inputs, "was_note": c.get("status_note", "")}
        c["status"], c["replaced_by"] = "그만 씀", into
        c["status_note"] = f"{into} {t['name']}에 합침({by})"
        return before, dict(c)


def promote(nid: str, by: str, how: str) -> tuple[dict, dict]:
    with registry_lock() as reg:
        return promote_in(reg["concepts"], nid, by, how)


def promote_in(cons: dict, nid: str, by: str, how: str) -> tuple[dict, dict]:
    if how not in ("사전 항목", "근거"):
        raise AcceptError("정식으로 올리는 방법은 사전 항목을 붙이는 것과 근거를 가리키는 것, 둘뿐입니다. 근거 없이는 올릴 수 없습니다.")
    c = _proposal(cons, nid)
    if c.get("subclass") == "미분류":
        raise AcceptError("미분류 노드는 정식으로 올릴 수 없습니다(종류가 정해지지 않았습니다). 맞는 종류의 노드에 합치거나 버리세요.")
    before = dict(c)
    have = {norm_name(c["name"])} | {norm_name(a) for a in c.get("aliases") or []}
    added = []
    for x in _element_names(nid):
        if norm_name(x) not in have:
            have.add(norm_name(x))
            added.append(x)
    c.setdefault("aliases", []).extend(added)
    c["handled"] = {"action": PROMOTED, "by": by, "at": now(), "how": how, "added_aliases": added,
                    "was_note": c.get("status_note", "")}
    c["status"] = "정식"
    c["status_note"] = ("사람이 사전 항목을 붙여 정식 노드로 올림" if how == "사전 항목"
                        else "사람이 근거를 골라 정식 노드로 올림") + f"({by})"
    return before, dict(c)


def discard(nid: str, by: str) -> tuple[dict, dict]:
    with registry_lock() as reg:
        cons = reg["concepts"]
        c = _proposal(cons, nid)
        before = dict(c)
        c["handled"] = {"action": DROPPED, "by": by, "at": now(), "was_note": c.get("status_note", "")}
        c["status"] = "그만 씀"
        c.pop("replaced_by", None)
        c["status_note"] = f"사람이 버림({by})"
        return before, dict(c)


def revert(nid: str, by: str) -> tuple[dict, dict]:
    with registry_lock() as reg:
        cons = reg["concepts"]
        c = cons.get(nid)
        h = (c or {}).get("handled")
        if c is None or not h:
            raise AcceptError(f"{josa(nid, '은/는')} 사람이 처리한 제안 노드가 아닙니다.")
        before = dict(c)
        if h.get("action") == MERGED and h.get("into") in cons:
            t = cons[h["into"]]
            t["aliases"] = [a for a in t.get("aliases") or [] if a not in (h.get("added_aliases") or [])]
            t["inputs"] = [i for i in t.get("inputs") or [] if i not in (h.get("added_inputs") or [])]
        if h.get("action") == PROMOTED:
            c["aliases"] = [a for a in c.get("aliases") or [] if a not in (h.get("added_aliases") or [])]
            if "was_source" in h:
                if h["was_source"] is None:
                    c.pop("source", None)
                else:
                    c["source"] = h["was_source"]
                if h.get("was_evidence_status") is None:
                    c.pop("evidence_status", None)
                else:
                    c["evidence_status"] = h["was_evidence_status"]
        c["status"] = "제안"
        c.pop("replaced_by", None)
        c["status_note"] = h.get("was_note", "") or "선택지 없음(3단계)"
        c.pop("handled", None)
        c.setdefault("handled_log", []).append({**h, "reverted_by": by, "reverted_at": now()})
        return before, dict(c)
