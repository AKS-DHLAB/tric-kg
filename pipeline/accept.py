"""제안 노드를 사람이 처리하는 일(결정 42): 합치기 · 정식으로 올리기 · 버리기 · 되돌리기.

제안 노드 = 3단계에서 LLM이 닫힌 선택지에 맞는 것이 없다고 해서 들어온 노드(등록부 out/registry.json의 status "제안").
제안은 LLM의 선택지에 넣지 않는다(장면마다 따로 같은 이름을 제안했다는 것이 받아들일 근거다). 사람이 넷 가운데 하나로 처리한다.

- 합치기: 같은 대상인 다른 노드(정식이나 다른 제안)에 합친다. 합친 노드는 status "그만 씀" + replaced_by, 합친 곳의
  다른 이름(aliases)에 그 이름이 든다. 5단계가 관계의 끝을 합친 곳으로 옮겨 싣고 `합친 노드 dcterms:isReplacedBy 합친 곳`을 남긴다.
- 정식으로: status "정식". 사전 항목을 찾아 붙였으면(결정 41의 근거 붙이기) how "사전 항목", 근거 자료나 모범 예시의
  사료 기사를 가리켰으면 how "근거"(pipeline/nodes.py promote_with_basis, v0.5.0 물음 14: 근거 없이 정식이 되는 길은 없앰). 장면에서 LLM이 적은 요소 이름을 다른 이름에 넣어, 뒤 장면은 이름이 같다는 것만으로 LLM 없이 이어진다.
- 버리기: status "그만 씀"(replaced_by 없음). 5단계가 그 노드와 그 노드로 가는 관계를 그래프에 싣지 않는다.
- 되돌리기: 처리하기 전(제안)으로.

모두 등록부만 고친다(파일 잠금). 그래프 파일은 그 뒤의 5단계가 다시 짓는다. 무엇을 했는지는 노드의 handled 칸에 남는다.
"""
from __future__ import annotations

from .common import DATA, josa, norm_name, now, read_json, registry_lock

MERGED, PROMOTED, DROPPED = "합침", "정식으로", "버림"


class AcceptError(Exception):
    pass


def merged_map(cons: dict) -> dict[str, str]:
    """합친 노드 id -> 합친 곳의 노드 id(여러 번 합쳤으면 맨 끝). 고리가 생기면 그 노드는 뺀다."""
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
    """사람이 버린 노드(그래프에 싣지 않는다)."""
    return {nid for nid, c in cons.items() if c.get("status") == "그만 씀" and not c.get("replaced_by")
            and (c.get("handled") or {}).get("action") == DROPPED}


def scene_uses(nid: str | None = None) -> dict[str, list[dict]]:
    """노드 id -> 그 이름을 제안한 장면들(data/*/03_match.json의 proposals). 장면마다 LLM이 따로 낸 답이다.
    줄: {"input", "scene", "name", "element", "reason", "category", "search"}. nid를 주면 그 노드만."""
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
    """장면에서 LLM이 그 노드로 이은 요소에 적은 이름(노드 이름과 다른 것)."""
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
    """제안 nid를 노드 into에 합친다. (고치기 전의 nid, 고친 뒤의 nid)를 돌려준다."""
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
    """제안 nid를 정식으로. how: "사전 항목"(사람이 사전 항목을 찾아 붙임) · "근거"(근거 자료 · 모범 예시의 사료 기사를 가리킴)."""
    with registry_lock() as reg:
        return promote_in(reg["concepts"], nid, by, how)


def promote_in(cons: dict, nid: str, by: str, how: str) -> tuple[dict, dict]:
    """promote의 몸(등록부 잠금 안에서 부른다: 근거를 가리켜 정식으로 올리기가 한 덩이로 쓰게)."""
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
    """사람이 처리한 것을 처리하기 전(제안)으로 되돌린다."""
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
            if "was_source" in h:  # 근거를 가리켜 올린 것: 붙인 근거와 "사람 확인"을 거둔다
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
