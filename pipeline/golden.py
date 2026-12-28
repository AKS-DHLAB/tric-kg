"""씬의 장면칸, 승인, 골든 셋의 받아들임 조건. 조건은 conditions()에서 더한다."""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path

from . import grade
from .common import append_jsonl, now, read_jsonl, var_dir

CELLS = ("칸1", "칸2", "칸3")
HUMAN_STATES = ("닫음", "해당 없음")
SOURCE_KINDS = ("글에서", "그림에서", "영상에서")
WOVEN = "진술을 엮음"
GOLDEN_KINDS = (*SOURCE_KINDS, WOVEN)
WAIT, OK, NO = "승인 대기", "승인", "거부"
MIN_NODES, MIN_EDGES = 1, 1
KIND_SOURCE = {"S1": "영상에서", "S2": "영상에서", "E1": "그림에서", "T1": "글에서"}


def description_source(kind: str, meta: dict) -> str:
    v = ((meta or {}).get("scene") or {}).get("description_source", "")
    return v if v in SOURCE_KINDS or v == WOVEN else KIND_SOURCE.get(kind, "")


def _keys(e: dict) -> list[str]:
    return [k for k in (e.get("근거") or "").split(";") if k]


def cell_of_depicts(sub: str) -> str | None:
    return None


def scene_statements(sid: str, vids: list[str], edges: list[dict], subs: dict[str, str], ex_xid: dict[str, str],
                     event_of: dict[str, list[str]]) -> dict[str, list[dict]]:
    return {c: [] for c in CELLS}


def cell_state(stmts: list[dict], human: dict | None) -> dict:
    keys = {k for e in stmts for k in _keys(e)}
    if keys:
        return {"상태": "있음", "근거_수": len(keys), "까닭": ""}
    h = human or {}
    if h.get("state") in HUMAN_STATES:
        return {"상태": h["state"], "근거_수": 0, "까닭": h.get("why", "")}
    return {"상태": "비어 있음" if not stmts else "근거 없음", "근거_수": 0, "까닭": ""}


def label(st: dict) -> str:
    if st["상태"] in ("있음", "추정"):
        return f"{st['상태']}(근거 {st['근거_수']})"
    if st["상태"] == "해당 없음":
        return f"해당 없음({st['까닭']})" if st.get("까닭") else "해당 없음"
    return st["상태"]


WOVEN_COND = "엮은 진술의 사람 확인 끝남"


def conditions(sid: str, vids: list[str], v_state: dict[str, str], cells: dict[str, dict], edges: list[dict],
               nodes_in: set[str], node_status: dict[str, str],
               cell_stmts: dict[str, list[dict]] | None = None, weave: dict | None = None) -> list[tuple[str, bool, str]]:
    return []


def subset(sid: str, vids: list[str], edges: list[dict], chunk_edges: set[int], xids: set[str]) -> tuple[set[str], list[int]]:
    idx = [i for i in range(len(edges)) if (i in chunk_edges or (edges[i].get("출처") or "") in xids)
           and edges[i].get("층") != "층4"]
    reach = {sid, *vids}
    changed = True
    while changed:
        changed = False
        for i in idx:
            e = edges[i]
            a, b = e["source"] in reach, e["target"] in reach
            if a != b:
                reach.add(e["target"] if a else e["source"])
                changed = True
    keep = [i for i in idx if edges[i]["source"] in reach and edges[i]["target"] in reach]
    return reach, keep


class Approvals:

    _lock = threading.Lock()

    def __init__(self, file: Path | str | None = None, clock=time.time):
        self.file = Path(file) if file else var_dir() / "scene_approvals" / "events.jsonl"
        self.clock = clock

    def events(self, sid: str | None = None) -> list[dict]:
        return [e for e in read_jsonl(self.file) if isinstance(e, dict) and isinstance(e.get("scene"), str)
                and e.get("state") in (WAIT, OK, NO) and (sid is None or e["scene"] == sid)]

    def states(self) -> dict[str, str]:
        out = {}
        for e in self.events():
            out[e["scene"]] = e["state"]
        return out

    def decide(self, by: str, sid: str, approve: bool, reason: str, approvers: list[str], unmet: list[str]) -> dict:
        reason = " ".join((reason or "").split())[:500]
        if by not in approvers:
            raise PermissionError("씬을 골든 셋으로 받는 것은 승인자만 할 수 있습니다")
        if approve and unmet:
            raise ValueError("받아들임 조건을 채우지 못했습니다: " + " · ".join(unmet))
        if not approve and not reason:
            raise ValueError("거부에는 사유를 적어 주세요")
        with self._lock:
            row = {"n": len(read_jsonl(self.file)) + 1, "t": now(), "by": by, "scene": sid,
                   "state": OK if approve else NO, "reason": reason}
            append_jsonl(self.file, row)
        return row


def report(nodes: dict[str, dict], edges: list[dict], per_cut: dict, scene_meta: dict[str, tuple[str, dict]],
           approvals: dict[str, str], weaves: dict[str, dict] | None = None, seats: dict[str, str] | None = None) -> dict:
    weaves, seats = weaves or {}, seats or {}
    subs = {nid: n.get("subclass", "") for nid, n in nodes.items()}
    status = {nid: n.get("상태", "") for nid, n in nodes.items()}
    v_state = {nid: n.get("승인", "") for nid, n in nodes.items() if n.get("subclass") == "모범 예시"}
    ex_xid = {}
    for e in edges:
        x = e.get("출처") or ""
        if x.startswith("M1-") and e.get("relation") in ("dcterms:type", "edm:happenedAt", "dcterms:hasPart",
                                                          "ekc:participatesIn", "ekc:isUsedIn"):
            for end in (e["source"], e["target"]):
                if subs.get(end) == "모범 예시":
                    ex_xid[end] = x
    event_of: dict[str, list[str]] = {}
    for e in edges:
        if e.get("relation") == "dcterms:hasPart" and subs.get(e["target"]) == "모범 예시":
            event_of.setdefault(e["target"], []).append(e["source"])
    scenes = {}
    golden_nodes: set[str] = set()
    golden_edges: set[int] = set()
    for iid, pc in per_cut.items():
        sid = pc.get("cut")
        if not sid or sid not in nodes:
            continue
        kind, meta = scene_meta.get(sid, ("", {}))
        src = description_source(kind, meta)
        vids = sorted({e["target"] for e in edges if e.get("source") == sid and e.get("relation") == "tric:reenacts"})
        stmts = scene_statements(sid, vids, edges, subs, ex_xid, event_of)
        human = ((meta.get("scene") or {}).get("cells") or {})
        cells = {c: cell_state(stmts[c], human.get(c)) for c in CELLS}
        nset, eidx = subset(sid, vids, edges, pc.get("edges") or set(), {ex_xid[v] for v in vids if v in ex_xid})
        conds = conditions(sid, vids, v_state, cells, edges, nset, status, stmts, weaves.get(sid))
        golden_ok = src in GOLDEN_KINDS
        parts_ok = len(nset) >= MIN_NODES and len(eidx) >= MIN_EDGES
        state = approvals.get(sid, WAIT)
        scenes[sid] = {"input": iid, "묘사_출처": src, "사료 기준": vids, "칸": {c: label(cells[c]) for c in CELLS},
                       "칸_자세히": cells,
                       "칸_진술": {c: list(dict.fromkeys(n for e in stmts[c] if (n := e.get("_from") if e.get("_woven") else e.get("_stmt")) is not None))
                                for c in CELLS},
                       "조건": [{"이름": n, "채움": ok, "까닭": why} for n, ok, why in conds],
                       "골든_대상": golden_ok, "부품": {"노드": len(nset), "관계": len(eidx), "채움": parts_ok},
                       "승인": state if golden_ok else "", "자리": seats.get(sid, "")}
        if golden_ok and state == OK and sid not in seats:
            golden_nodes |= nset
            golden_edges |= set(eidx)
    return {"scenes": scenes, "golden": {"nodes": sorted(golden_nodes), "edges": sorted(golden_edges)}}


def unmet(rep_scene: dict) -> list[str]:
    out = [f"{c['이름']}({c['까닭']})" for c in rep_scene["조건"] if not c["채움"]]
    if not rep_scene["골든_대상"]:
        out.insert(0, "골든 셋에 들 수 있는 묘사_출처가 아님")
    if not rep_scene["부품"]["채움"]:
        out.append(f"최소 부품(노드 {rep_scene['부품']['노드']}/{MIN_NODES} · 관계 {rep_scene['부품']['관계']}/{MIN_EDGES})")
    return out


def to_json(rep: dict) -> str:
    return json.dumps(rep, ensure_ascii=False, indent=2)
