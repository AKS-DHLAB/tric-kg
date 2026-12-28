"""검수 판정 기록."""
from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from typing import Callable

from . import schema as SCHEMA
from .common import ROOT, append_jsonl

VALUES = ("일치", "차이", "그 밖", "근거 없음", "요소가 틀림", "근거가 서로 다름")
CONFLICT = "근거가 서로 다름"
WRONG = "요소가 틀림"
SHOULD_NOT = "그 밖"
NEED_MEMO: tuple[str, ...] = ()
COMPARE_LAYOUT = ("일치", "차이", "근거 없음")
SEEN, ABSENT, UNSURE = "재현에 보임(LLM이 놓침)", "재현에 없음", "판정 불가"
COMPARE_MISSING = (SEEN, ABSENT, UNSURE)
LABELS = {"판정": {"일치": "일치", "차이": "차이", SHOULD_NOT: SHOULD_NOT, "근거 없음": "근거 없음", WRONG: WRONG,
                    CONFLICT: CONFLICT},
          "정체 확인": {"일치": "맞는 대상", "차이": "다른 대상", SHOULD_NOT: SHOULD_NOT, "근거 없음": "근거 없음",
                    CONFLICT: CONFLICT}}
HUMAN = ("인간 확인", "인간 수정")
NONE_NOTE = "사람이 맞는 후보 없음으로 봄"
DEPICTS = "ekc:depicts"
REPLACED = "사람이 맞는 노드로 바꿈"
CARRY = ("관찰", "근거_이미지", "색", "입은_사람", "속한_것", "그림_주제", "시기")
MEMO_MAX = 2000
SEP = " · "


class ReviewError(Exception):
    def __init__(self, code: int, msg: str):
        super().__init__(msg)
        self.code, self.msg = code, msg


def default_file() -> Path:
    v = os.environ.get("TRIC_VAR")
    return (Path(v) if v else ROOT / "var") / "reviews" / "events.jsonl"


def iso(t: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S+09:00", time.localtime(t))


def judged_kind(subclass: str) -> str | None:
    return SCHEMA.judged(subclass) if subclass else None


def label(kind: str | None, value: str) -> str:
    return LABELS.get(kind or "판정", LABELS["판정"]).get(value, value)


def values_for(kind: str | None) -> tuple[str, ...]:
    return tuple(v for v in VALUES if v in LABELS.get(kind or "판정", LABELS["판정"]))


class State:

    def __init__(self, events: list[dict], merged: dict[str, str] | None = None):
        self.events = events
        self.merged = dict(merged or {})
        self.judges: dict[tuple, list[dict]] = {}
        self.evidence: dict[str, list[dict]] = {}
        self.attached: dict[str, list[dict]] = {}
        self.closed: dict[str, list[dict]] = {}
        self.compares: dict[tuple, list[dict]] = {}
        for ev in events:
            if self.merged:
                for k in ("target", "node", "to"):
                    if ev.get(k) in self.merged:
                        ev = {**ev, k: self.merged[ev[k]], "merged_from": ev[k]}
                if ev.get("ev") == "judge" and ev.get("to") and ev["to"] == ev.get("target"):
                    ev = {**ev, "value": "", "to": "", "moot": "합친 뒤 옛 노드와 고른 노드가 같아짐"}
            if ev.get("ev") == "judge":
                self.judges.setdefault(key_of(ev), []).append(ev)
            elif ev.get("ev") == "evidence":
                self.evidence.setdefault(ev.get("node", ""), []).append(ev)
            elif ev.get("ev") == "attach":
                self.attached.setdefault(ev.get("node", ""), []).append(ev)
            elif ev.get("ev") == "closed":
                self.closed.setdefault(ev.get("node", ""), []).append(ev)
            elif ev.get("ev") == "compare":
                self.compares.setdefault((ev["input"], ev["exemplar"], ev["row"]), []).append(ev)
        self._drop_stale_replaced()

    def _drop_stale_replaced(self) -> None:
        for h in list(self.judges.values()):
            last = h[-1]
            to = last.get("to")
            if not (last.get("value") and to and to != last.get("target")):
                continue
            lives: list[list[float]] = []
            run = False
            for ev in h:
                n = int(ev.get("n") or 0)
                on = ev.get("value") == last["value"] and ev.get("to") == to
                if on and not run:
                    lives.append([n, float("inf")])
                elif run and not on:
                    lives[-1][1] = n
                run = on
            born = int(lives[-1][0])
            nk = (last.get("input", ""), last.get("source", ""), last.get("relation") or DEPICTS, to)
            if nk in self.judges:
                if any(not any(a <= int(ev.get("n") or 0) < b for a, b in lives) for ev in self.judges[nk]):
                    continue
                kept = [ev for ev in self.judges[nk] if int(ev.get("n") or 0) > born]
                if kept:
                    self.judges[nk] = kept
                else:
                    del self.judges[nk]

    def compare(self, iid: str, ex: str, row: str) -> dict | None:
        h = self.compares.get((iid, ex, row))
        return h[-1] if h and h[-1].get("value") else None

    def compares_of(self, iid: str, ex: str) -> dict[str, dict]:
        return {k[2]: h[-1] for k, h in self.compares.items() if k[0] == iid and k[1] == ex and h[-1].get("value")}

    def attachments(self, nid: str) -> list[dict]:
        last: dict[str, dict] = {}
        for ev in self.attached.get(nid, []):
            last.pop(ev["url"], None)
            last[ev["url"]] = ev
        return [ev for ev in last.values() if not ev.get("removed")]

    def attach_after(self, nid: str, n: int) -> dict | None:
        later = [a for a in self.attachments(nid) if int(a.get("n") or 0) > n]
        return later[-1] if later else None

    def closed_now(self, nid: str) -> dict | None:
        h = self.closed.get(nid)
        return h[-1] if h and h[-1].get("value") else None

    def last_n(self, key: tuple) -> int:
        h = self.judges.get(key)
        return int(h[-1].get("n") or 0) if h else 0

    def judgment(self, key: tuple) -> dict | None:
        h = self.judges.get(key)
        return h[-1] if h and h[-1].get("value") else None

    def pick(self, nid: str) -> dict | None:
        h = self.evidence.get(nid)
        return h[-1] if h and h[-1].get("value") is not None else None

    def changed(self, nid: str, machine: dict[str, str]) -> bool:
        p = self.pick(nid)
        return p is not None and p["value"] != (machine.get(nid) or "")

    def current(self) -> list[dict]:
        return [h[-1] for h in self.judges.values() if h[-1].get("value")]

    def replacements(self, iid: str | None = None) -> list[dict]:
        return [ev for ev in self.current() if ev.get("to") and ev.get("to") != ev.get("target")
                and (iid is None or ev.get("input") == iid)]

    def replaced_by(self, iid: str, source: str, target: str) -> dict | None:
        return next((ev for ev in self.replacements(iid) if ev["source"] == source and ev["to"] == target), None)


def _valid(ev) -> bool:
    if not isinstance(ev, dict):
        return False
    if ev.get("ev") == "judge":
        return all(isinstance(ev.get(k), str) for k in ("input", "source", "relation", "target", "value")) \
            and ev["value"] in VALUES + ("",) and isinstance(ev.get("to", ""), str) and isinstance(ev.get("근거", ""), str)
    if ev.get("ev") == "evidence":
        v = ev.get("value")
        return isinstance(ev.get("node"), str) and (v is None or (isinstance(v, str) and (v == "" or v.startswith(("http://", "https://")))))
    if ev.get("ev") == "attach":
        return isinstance(ev.get("node"), str) and isinstance(ev.get("url"), str) and ev["url"].startswith(("http://", "https://"))
    if ev.get("ev") == "closed":
        return isinstance(ev.get("node"), str) and isinstance(ev.get("value"), bool)
    if ev.get("ev") == "compare":
        return all(isinstance(ev.get(k), str) for k in ("input", "exemplar", "row", "value")) \
            and ev["value"] in COMPARE_LAYOUT + COMPARE_MISSING + ("",)
    return False


def key_of(ev: dict) -> tuple:
    return (ev.get("input", ""), ev.get("source", ""), ev.get("relation", ""), ev.get("target", ""))


class Reviews:
    def __init__(self, file: Path | str | None = None, clock=time.time):
        self.file = Path(file) if file else default_file()
        self.clock = clock
        self.lock = threading.Lock()
        self._cache: tuple | None = None

    def events(self) -> list[dict]:
        if not self.file.exists():
            return []
        out = []
        for line in self.file.read_bytes().decode("utf-8", errors="replace").splitlines():
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            if _valid(ev):
                out.append(ev)
        return out

    def state(self, merged: dict[str, str] | None = None) -> State:
        try:
            st = self.file.stat()
            sig = (st.st_mtime_ns, st.st_size, tuple(sorted((merged or {}).items())))
        except FileNotFoundError:
            sig = None
        if self._cache and self._cache[0] == sig:
            return self._cache[1]
        s = State(self.events(), merged)
        self._cache = (sig, s)
        return s

    def _append(self, row: dict) -> dict:
        with self.lock:
            evs = self.events()
            row = {"n": max((e.get("n") for e in evs if isinstance(e.get("n"), int)), default=0) + 1, **row}
            append_jsonl(self.file, row)
            self._cache = None
            return row

    def judge(self, by: str, input_id: str, source: str, relation: str, target: str, value: str,
              memo: str = "", to: str = "", evidence: str | None = None) -> dict:
        value, memo, to = (value or "").strip(), (memo or "").strip(), (to or "").strip()
        if to and (value not in (WRONG, "차이") or to == target):
            raise ReviewError(400, "맞는 노드로 바꾸려면 요소가 틀림(정체 확인이면 다른 대상)으로 판정하고, 다른 노드를 고르세요")
        if value not in VALUES + ("",):
            raise ReviewError(400, f"판정 값은 {', '.join(VALUES)} 가운데 하나여야 합니다")
        if relation != "ekc:depicts":
            raise ReviewError(400, "판정은 depicts(검수 항목)에만 달 수 있습니다")
        if len(memo) > MEMO_MAX:
            raise ReviewError(400, f"메모는 {MEMO_MAX}자까지 적을 수 있습니다")
        row = {"ev": "judge", "t": iso(self.clock()), "by": by, "input": input_id, "source": source,
               "relation": relation, "target": target, "value": value, "memo": memo}
        if to:
            row["to"] = to
        if evidence is not None:
            keys = [k.strip() for k in str(evidence).split(";") if k.strip()]
            if any(":" not in k or len(k) > 300 for k in keys):
                raise ReviewError(400, "판정에 쓴 근거는 근거목록의 키(예: 민백:E0015366)로 적어 주세요")
            row["근거"] = ";".join(dict.fromkeys(keys))
        return self._append(row)

    def pick_evidence(self, by: str, node: str, value: str | None, memo: str = "") -> dict:
        memo = (memo or "").strip()
        if len(memo) > MEMO_MAX:
            raise ReviewError(400, f"메모는 {MEMO_MAX}자까지 적을 수 있습니다")
        if value is not None and value and not value.startswith(("http://", "https://")):
            raise ReviewError(400, "근거는 후보의 주소 가운데서 고르세요")
        return self._append({"ev": "evidence", "t": iso(self.clock()), "by": by, "node": node, "value": value,
                             "memo": memo})

    def attach(self, by: str, node: str, rec: dict, memo: str = "") -> dict:
        memo = (memo or "").strip()
        if len(memo) > MEMO_MAX:
            raise ReviewError(400, f"메모는 {MEMO_MAX}자까지 적을 수 있습니다")
        url = (rec.get("url") or "").strip()
        if not url.startswith(("http://", "https://")) or len(url) > 500:
            raise ReviewError(400, "붙일 주소가 http(s) 주소가 아닙니다")
        return self._append({"ev": "attach", "t": iso(self.clock()), "by": by, "node": node, "url": url,
                             "db": str(rec.get("db") or ""), "headword": str(rec.get("headword") or "")[:200],
                             "hanja": str(rec.get("hanja") or "")[:200], "excerpt": str(rec.get("excerpt") or "")[:600],
                             "headword_same": bool(rec.get("headword_same")), "memo": memo})

    def detach(self, by: str, node: str, url: str) -> dict:
        return self._append({"ev": "attach", "t": iso(self.clock()), "by": by, "node": node, "url": url, "removed": True,
                             "memo": ""})

    def close(self, by: str, node: str, value: bool, memo: str = "") -> dict:
        memo = (memo or "").strip()
        if len(memo) > MEMO_MAX:
            raise ReviewError(400, f"메모는 {MEMO_MAX}자까지 적을 수 있습니다")
        return self._append({"ev": "closed", "t": iso(self.clock()), "by": by, "node": node, "value": bool(value), "memo": memo})

    def compare(self, by: str, input_id: str, exemplar: str, row: str, value: str, memo: str = "") -> dict:
        allowed = COMPARE_LAYOUT if row == "layout" else COMPARE_MISSING
        if value and value not in allowed:
            raise ReviewError(400, f"이 줄에서 고를 수 있는 값이 아닙니다: {value}")
        memo = (memo or "").strip()[:MEMO_MAX]
        return self._append({"ev": "compare", "t": iso(self.clock()), "by": by, "input": input_id, "exemplar": exemplar,
                             "row": row, "value": value, "memo": memo})


def is_replaced(e: dict) -> bool:
    return e.get("relation") == DEPICTS and (e.get("관계_설명") or "").startswith(REPLACED)


def replaced_edge(old: dict, ev: dict, old_name: str = "") -> dict:
    e = {k: "" for k in old}
    e.update({k: old.get(k, "") for k in CARRY})
    who = old_name or ev["target"]
    e.update({"source": old["source"], "relation": DEPICTS, "target": ev["to"], "검증": "인간 수정", "판정": "",
              "층": old.get("층") or "층3", "선택": "선택지", "출처": old.get("출처") or ev.get("input", ""),
              "관계_설명": f"{REPLACED}: {who}({ev['target']}) 대신 · {ev.get('by', '')} · {(ev.get('t') or '')[:10]}"})
    return e


def target_ok(cons: dict, nid: str) -> bool:
    c = cons.get(nid)
    return bool(c) and c.get("status") != "그만 씀"


def sync_replacements(edges: list[dict], scene_input: dict[str, str], st: State,
                      name_of: Callable[[str], str] | None = None,
                      node_ok: Callable[[str], bool] | None = None) -> list[dict]:
    scene_of = {i: sid for sid, i in scene_input.items()}
    reps = [ev for ev in st.replacements() if scene_of.get(ev["input"]) == ev["source"] and (node_ok is None or node_ok(ev["to"]))]
    prev = {(e["source"], e["target"]): e for e in edges if is_replaced(e) and e.get("source") in scene_input}
    keep = [e for e in edges if not (is_replaced(e) and e.get("source") in scene_input)]
    have = {(e["source"], e["target"]): e for e in keep if e.get("relation") == DEPICTS}
    kept: list[dict] = []
    added: list[dict] = []
    for _ in range(5):
        more = False
        for ev in reps:
            k = (ev["source"], ev["to"])
            if k in have:
                continue
            if k in prev:
                e = prev[k]
                kept.append(e)
            else:
                old = have.get((ev["source"], ev["target"]))
                if old is None:
                    continue
                e = replaced_edge(old, ev, name_of(ev["target"]) if name_of else "")
                added.append(e)
            have[k] = e
            more = True
        if not more:
            break
    edges[:] = keep + kept + added
    return added


def overlay(nodes: dict[str, dict], edges: list[dict], scene_input: dict[str, str], machine: dict[str, str],
            st: State, base_verify: Callable[[tuple], str | None] | None = None, human: set[str] | frozenset = frozenset()) -> None:
    for nid, n in nodes.items():
        if SCHEMA.is_media(n.get("subclass", "")):
            continue
        p = st.pick(nid)
        if p is not None:
            n["aks_url"], n["근거_상태"] = p["value"], "사람 확인"
        elif n.get("근거_상태") == "사람 확인":
            n["aks_url"] = machine.get(nid) or ""
            n["근거_상태"] = ("사람 확인" if nid in human else "자동 후보") if n["aks_url"] else ""
        parts = [x for x in (n.get("note") or "").split(SEP) if x]
        want = p is not None and p["value"] == ""
        if (NONE_NOTE in parts) != want:
            parts = [x for x in parts if x != NONE_NOTE] + ([NONE_NOTE] if want else [])
            n["note"] = SEP.join(parts)
    for e in edges:
        if e.get("relation") != "ekc:depicts" or e.get("source") not in scene_input:
            continue
        k3 = (e["source"], e["relation"], e["target"])
        tgt = e["target"]
        n = nodes.get(tgt) or {}
        j = st.judgment((scene_input[e["source"]], *k3)) if judged_kind(n.get("subclass", "")) else None
        if j and j.get("근거"):
            e["근거"], e["근거_상태"] = j["근거"], "사람 확인"
        rep = is_replaced(e)
        if j:
            e["판정"] = j["value"]
            e["검증"] = "인간 수정" if rep or st.changed(tgt, machine) else "인간 확인"
        else:
            e["판정"] = ""
            if rep:
                e["검증"] = "인간 수정"
            elif e.get("검증") in HUMAN:
                e["검증"] = (base_verify(k3) if base_verify else None) or "LLM 초안"
