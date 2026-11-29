"""검수 판정 기록(결정 80 · 17 · 18 · 19 · 25): 사람이 검수 단위(depicts)에 단 판정과, 노드마다 고른 AKS 근거.

- 덧붙이기만 한다: $TRIC_VAR/reviews/events.jsonl(TRIC_VAR가 없으면 ROOT/var/reviews/events.jsonl). 줄 하나가 사건 하나.
  판정 {"n", "ev": "judge", "t", "by", "input", "source", "relation", "target", "value", "memo"[, "to"]}
    value: 일치 · 차이 · 없어야 함 · 근거 없음 · 요소가 틀림(스키마 판 3). 빈 글이면 판정 지우기.
    없어야 함 = 요소는 맞게 봤으나 그 장면(이 때 · 이 일 · 이 자리)에 있으면 안 된다(재현의 잘못, 메모 필수).
    차이(무엇이 다른지) · 요소가 틀림(무엇으로 보이는지)은 메모가 있어야 한다.
    요소가 틀림 = LLM이 화면의 것을 잘못 알아봤다(그 요소가 이 장면에 없다). 정체 확인(인물 · 단체 · 사건 · 고유 장소)에는
    쓰지 않는다("다른 대상"이 같은 뜻이다). 없어야 함은 정체 확인에도 쓴다(v0.12.2, B-0051: 대상은 맞는데 그 장면의 때 · 자리에
    맞지 않음. 예: 1897년 장면의 1902년 건물).
    to(v0.6.0, B-0020): 맞는 노드로 바꾸기. value는 요소가 틀림(정체 확인이면 차이 = 다른 대상)이고, 그 장면에 새 depicts
    (씬 -> to, 검증 인간 수정, 판정 빈칸)가 생긴다. 이 판정이 지금 판정(마지막 사건)인 동안만 산다. 지우거나 다른 값으로 고치면
    새 depicts도 없어진다. 다른 장면은 그대로다(노드 단위의 합치기와 다름).
  근거 {"n", "ev": "evidence", "t", "by", "node", "value", "memo"}
    value: 고른 주소(4단계가 열어 본 후보나 사람이 붙인 레코드 가운데), "" = 맞는 것 없음, null = 고른 것 지우기(기계 기본값으로 돌아감).
  붙임 {"n", "ev": "attach", "t", "by", "node", "url", "db", "headword", "hanja", "excerpt", "headword_same", "memo"}
    사람이 찾아 붙인 AKS 레코드(결정 41). 서버가 주소를 실제로 열어 본 것만 적는다. 4단계의 후보 파일과 따로 여기에 두므로
    다시 분석해도 남는다. "removed": true인 줄은 그 주소를 뗀 것이다.
  비교 {"n", "ev": "compare", "t", "by", "input", "exemplar", "row", "value", "memo"}(v0.5.0 4.3)
    모범 예시와 비교 화면의 판정. row "layout"은 배치 · 인원 · 자세(일치 · 차이 · 근거 없음), "miss:<칸>:<줄의 내용(노드 id)>"는
    사료에 있는데 재현 쪽 짝이 없는 줄(재현에 보임(LLM이 놓침) · 재현에 없음 · 판정 불가). 재현에 없음은 reenacts의 누락 칸에 든다.
  닫음 {"n", "ev": "closed", "t", "by", "node", "value": true | false, "memo"}
    true = 찾아봤으나 없음(근거 찾기 목록에서 내림), false = 다시 엶. 그래프에는 들지 않는다(그래프의 판정은 근거 없음 그대로).
- 열쇠: 판정은 (입력 id, 시작, 관계, 끝), 근거는 노드 id(모든 씬에 함께 든다). 같은 열쇠에 여럿이면 마지막이
  그래프에 든다. 앞의 것은 이력으로 남는다.
- 제안 노드를 다른 노드에 합치면(결정 42) 합친 노드에 달린 판정 · 근거를 합친 곳의 것으로 읽는다(State의 merged).
  기록의 줄은 고치지 않는다. 합친 것을 되돌리면 다시 제 노드의 것으로 읽힌다.
- 기록은 지우지 않는다. 대상을 빼서 depicts가 없어져도 판정은 남고, 되돌리면 같은 열쇠로 다시 붙는다(결정 17).
- 서버(저장하자마자 화면에 겹침)와 5단계(그래프 파일 nodes.csv · edges.csv · kg.ttl에 채움)가 overlay() 하나를 함께 쓴다.
- 스키마 칸은 늘리지 않는다: 메모와 판정한 사람은 그래프가 아니라 이 기록과 바뀐 기록(var/changes)에 둔다.
  그래프에 드는 것은 판정 · 검증(인간 확인 · 인간 수정) · 근거 · 근거_상태(사람 확인) · aks_url이다.
"""
from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from typing import Callable

from . import schema as SCHEMA
from .common import ROOT, append_jsonl

VALUES = ("일치", "차이", "없어야 함", "근거 없음", "요소가 틀림")
WRONG = "요소가 틀림"
SHOULD_NOT = "없어야 함"   # 스키마 판 3: 요소는 맞게 봤으나 그 장면(때 · 일 · 자리)에 있으면 안 됨(재현의 잘못)
NEED_MEMO = ("차이", SHOULD_NOT, WRONG)
# 모범 예시와 비교(v0.5.0 4.3): 비교 화면에서만 다는 판정. 배치 · 인원 · 자세 줄과, 사료에 있는데 재현 쪽 짝이 없는 줄
COMPARE_LAYOUT = ("일치", "차이", "근거 없음")
SEEN, ABSENT, UNSURE = "재현에 보임(LLM이 놓침)", "재현에 없음", "판정 불가"
COMPARE_MISSING = (SEEN, ABSENT, UNSURE)
# 스키마의 judged 값(하위 클래스마다)에 따라 같은 값을 다른 이름으로 보인다
LABELS = {"판정": {"일치": "일치", "차이": "차이", SHOULD_NOT: SHOULD_NOT, "근거 없음": "근거 없음", WRONG: WRONG},
          "정체 확인": {"일치": "맞는 대상", "차이": "다른 대상", SHOULD_NOT: SHOULD_NOT, "근거 없음": "근거 없음"}}
HUMAN = ("인간 확인", "인간 수정")
NONE_NOTE = "사람이 맞는 후보 없음으로 봄"
DEPICTS = "ekc:depicts"
REPLACED = "사람이 맞는 노드로 바꿈"   # 바꾸기로 생긴 depicts의 관계_설명 머리(서버가 앞서 지은 파일 위에 겹칠 때 가려낸다)
# 바꾸기로 생긴 새 depicts가 옛 항목에서 옮겨 받는 칸(화면의 것을 다시 이름 붙인 것이라 관찰 · 프레임 · 색 · 입은 사람은 그대로)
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
    """'판정' · '정체 확인' · None(판정하지 않음: 매체 · 근거 쪽 · 미분류)."""
    return SCHEMA.judged(subclass) if subclass else None


def label(kind: str | None, value: str) -> str:
    return LABELS.get(kind or "판정", LABELS["판정"]).get(value, value)


def values_for(kind: str | None) -> tuple[str, ...]:
    """그 갈래(판정 · 정체 확인)에서 고를 수 있는 값(VALUES의 차례). 정체 확인에는 '요소가 틀림'이 없다."""
    return tuple(v for v in VALUES if v in LABELS.get(kind or "판정", LABELS["판정"]))


class State:
    """기록 전부를 읽어 열쇠마다 모은 것."""

    def __init__(self, events: list[dict], merged: dict[str, str] | None = None):
        self.events = events
        self.merged = dict(merged or {})  # 합친 노드 id -> 합친 곳의 노드 id
        self.judges: dict[tuple, list[dict]] = {}
        self.evidence: dict[str, list[dict]] = {}
        self.attached: dict[str, list[dict]] = {}
        self.closed: dict[str, list[dict]] = {}
        self.compares: dict[tuple, list[dict]] = {}   # (입력 id, 모범 예시 id, 줄) -> 사건들
        for ev in events:
            if self.merged:
                for k in ("target", "node", "to"):
                    if ev.get(k) in self.merged:
                        ev = {**ev, k: self.merged[ev[k]], "merged_from": ev[k]}
                if ev.get("ev") == "judge" and ev.get("to") and ev["to"] == ev.get("target"):
                    # 옛 노드를 고른 노드에 합쳤다(옛 것 = 고른 것): 사람은 그 노드가 맞다고 했으므로 요소가 틀림으로 읽지 않는다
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
        """바꾸기로 생긴 새 항목의 판정은 그 바꾸기가 생긴 뒤의 것만 센다. 바꾸기를 지웠다가 다시 같은 노드로 바꾸면
        지난번 새 항목에 달았던 판정이 되살아나지 않게(새 항목은 판정이 빈 채로 생긴다). 같은 값으로 다시 판정해
        바꾸기를 이어 받은 동안은 하나로 본다(그동안 새 항목에 단 판정은 그대로).
        v0.8.2: 바꾼 노드가 이 장면에 이미 있던 항목이면(바꾸기가 살아 있지 않던 때에 단 판정이 있음) 그 항목의
        판정은 바꾸기와 상관없으므로 하나도 버리지 않는다."""
        for h in list(self.judges.values()):
            last = h[-1]
            to = last.get("to")
            if not (last.get("value") and to and to != last.get("target")):
                continue
            # 이 바꾸기가 살아 있던 동안(같은 값 · 같은 노드로 이어진 판정들)을 [시작, 끝)으로. 마지막이 지금의 것.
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
                    continue  # 바꾸기 밖에서 판정한 적이 있다 = 원래 있던 항목
                kept = [ev for ev in self.judges[nk] if int(ev.get("n") or 0) > born]
                if kept:
                    self.judges[nk] = kept
                else:
                    del self.judges[nk]

    def compare(self, iid: str, ex: str, row: str) -> dict | None:
        """비교 화면의 판정 하나(마지막 것, 지웠으면 None)."""
        h = self.compares.get((iid, ex, row))
        return h[-1] if h and h[-1].get("value") else None

    def compares_of(self, iid: str, ex: str) -> dict[str, dict]:
        return {k[2]: h[-1] for k, h in self.compares.items() if k[0] == iid and k[1] == ex and h[-1].get("value")}

    def attachments(self, nid: str) -> list[dict]:
        """사람이 그 노드에 붙인 AKS 레코드(뗀 것은 뺌). 같은 주소를 다시 붙였으면 마지막 것."""
        last: dict[str, dict] = {}
        for ev in self.attached.get(nid, []):
            last.pop(ev["url"], None)
            last[ev["url"]] = ev
        return [ev for ev in last.values() if not ev.get("removed")]

    def attach_after(self, nid: str, n: int) -> dict | None:
        """사건 번호 n 뒤에 그 노드에 붙인 레코드가 있으면 그 가운데 마지막 것(근거 없음 판정 뒤에 근거가 생겼나)."""
        later = [a for a in self.attachments(nid) if int(a.get("n") or 0) > n]
        return later[-1] if later else None

    def closed_now(self, nid: str) -> dict | None:
        """'찾아봤으나 없음'으로 닫혀 있으면 그 사건."""
        h = self.closed.get(nid)
        return h[-1] if h and h[-1].get("value") else None

    def last_n(self, key: tuple) -> int:
        """그 열쇠의 마지막 판정 사건 번호(지운 것도 셈). 없으면 0. 화면을 연 뒤 남이 판정했는지 가릴 때 쓴다."""
        h = self.judges.get(key)
        return int(h[-1].get("n") or 0) if h else 0

    def judgment(self, key: tuple) -> dict | None:
        """지금 그래프에 드는 판정(마지막 사건). 지운 것이면 None."""
        h = self.judges.get(key)
        return h[-1] if h and h[-1].get("value") else None

    def pick(self, nid: str) -> dict | None:
        """사람이 고른 근거(마지막 사건). 고른 적이 없거나 지웠으면 None. value ""는 맞는 것 없음."""
        h = self.evidence.get(nid)
        return h[-1] if h and h[-1].get("value") is not None else None

    def changed(self, nid: str, machine: dict[str, str]) -> bool:
        """사람이 근거를 기계 기본값과 다르게 골랐나(그 노드로 가는 판정된 depicts는 인간 수정)."""
        p = self.pick(nid)
        return p is not None and p["value"] != (machine.get(nid) or "")

    def current(self) -> list[dict]:
        """열쇠마다 지금 판정(지운 것은 뺌)."""
        return [h[-1] for h in self.judges.values() if h[-1].get("value")]

    def replacements(self, iid: str | None = None) -> list[dict]:
        """지금 살아 있는 '맞는 노드로 바꾸기'(마지막 판정에 to가 있는 것). iid를 주면 그 자료의 것만."""
        return [ev for ev in self.current() if ev.get("to") and ev.get("to") != ev.get("target")
                and (iid is None or ev.get("input") == iid)]

    def replaced_by(self, iid: str, source: str, target: str) -> dict | None:
        """그 장면의 새 항목(끝 노드 target)을 낳은 바꾸기 판정."""
        return next((ev for ev in self.replacements(iid) if ev["source"] == source and ev["to"] == target), None)


def _valid(ev) -> bool:
    """읽을 사건인가: dict이고, 칸의 자료형이 맞는가."""
    if not isinstance(ev, dict):
        return False
    if ev.get("ev") == "judge":
        return all(isinstance(ev.get(k), str) for k in ("input", "source", "relation", "target", "value")) \
            and ev["value"] in VALUES + ("",) and isinstance(ev.get("to", ""), str)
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
        # 깨진 줄(잘린 쓰기 · 꼴이 틀린 줄 · 깨진 바이트)은 건너뛴다. 줄 하나 때문에 화면과 5단계가 멈추지 않게
        for line in self.file.read_bytes().decode("utf-8", errors="replace").splitlines():
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            if _valid(ev):
                out.append(ev)
        return out

    def state(self, merged: dict[str, str] | None = None) -> State:
        """파일이 바뀌지 않았으면 앞서 읽은 것을 쓴다. merged(합친 노드 -> 합친 곳)를 주면 그렇게 옮겨 읽은 것."""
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
            append_jsonl(self.file, row)  # 앞 줄이 잘렸으면 줄을 바꾼 뒤 쓴다
            self._cache = None
            return row

    def judge(self, by: str, input_id: str, source: str, relation: str, target: str, value: str,
              memo: str = "", to: str = "") -> dict:
        """to: 맞는 노드로 바꾸기(v0.6.0). value는 요소가 틀림이나 차이(정체 확인의 다른 대상)여야 한다."""
        value, memo, to = (value or "").strip(), (memo or "").strip(), (to or "").strip()
        if to and (value not in (WRONG, "차이") or to == target):
            raise ReviewError(400, "맞는 노드로 바꾸려면 요소가 틀림(정체 확인이면 다른 대상)으로 판정하고, 다른 노드를 고르세요")
        if value not in VALUES + ("",):
            raise ReviewError(400, f"판정 값은 {', '.join(VALUES)} 가운데 하나여야 합니다")
        if relation != "ekc:depicts":
            raise ReviewError(400, "판정은 depicts(검수 항목)에만 달 수 있습니다")
        if value == "차이" and not memo:
            raise ReviewError(400, "차이(정체 확인이면 다른 대상) 판정에는 무엇이 다른지 메모를 꼭 적어 주세요")
        if value == WRONG and not memo:
            raise ReviewError(400, "요소가 틀림 판정에는 화면의 것이 무엇으로 보이는지 메모를 꼭 적어 주세요")
        if value == SHOULD_NOT and not memo:
            raise ReviewError(400, "없어야 함 판정에는 어느 사료, 규범, 시기에 어긋나는지 메모를 꼭 적어 주세요")
        if len(memo) > MEMO_MAX:
            raise ReviewError(400, f"메모는 {MEMO_MAX}자까지 적을 수 있습니다")
        row = {"ev": "judge", "t": iso(self.clock()), "by": by, "input": input_id, "source": source,
               "relation": relation, "target": target, "value": value, "memo": memo}
        if to:
            row["to"] = to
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
        """사람이 찾은 AKS 레코드를 노드에 붙인다. rec: url · db · headword · hanja · excerpt · headword_same(서버가 열어 본 것)."""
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
        """찾아봤으나 없음(True) · 다시 엶(False)."""
        memo = (memo or "").strip()
        if len(memo) > MEMO_MAX:
            raise ReviewError(400, f"메모는 {MEMO_MAX}자까지 적을 수 있습니다")
        return self._append({"ev": "closed", "t": iso(self.clock()), "by": by, "node": node, "value": bool(value), "memo": memo})

    def compare(self, by: str, input_id: str, exemplar: str, row: str, value: str, memo: str = "") -> dict:
        """비교 화면의 판정(v0.5.0 4.3). row: "layout"(배치 · 인원 · 자세) · "miss:<칸>:<줄의 내용(노드 id)>"(사료에 있는데 재현 쪽 짝이 없는 줄).
        value가 빈 글이면 지우기. 차이는 메모가 있어야 한다."""
        allowed = COMPARE_LAYOUT if row == "layout" else COMPARE_MISSING
        if value and value not in allowed:
            raise ReviewError(400, f"이 줄에서 고를 수 있는 값이 아닙니다: {value}")
        memo = (memo or "").strip()[:MEMO_MAX]
        if value == "차이" and not memo:
            raise ReviewError(400, "차이는 무엇이 다른지 메모를 적어 주세요")
        return self._append({"ev": "compare", "t": iso(self.clock()), "by": by, "input": input_id, "exemplar": exemplar,
                             "row": row, "value": value, "memo": memo})


def is_replaced(e: dict) -> bool:
    """맞는 노드로 바꾸기로 생긴 depicts인가."""
    return e.get("relation") == DEPICTS and (e.get("관계_설명") or "").startswith(REPLACED)


def replaced_edge(old: dict, ev: dict, old_name: str = "") -> dict:
    """바꾸기 판정 ev로 옛 depicts(old)에서 새 depicts를 짓는다. 근거(끝 노드의 aks_url)는 부르는 쪽이 채운다."""
    e = {k: "" for k in old}
    e.update({k: old.get(k, "") for k in CARRY})
    who = old_name or ev["target"]
    e.update({"source": old["source"], "relation": DEPICTS, "target": ev["to"], "검증": "인간 수정", "판정": "",
              "층": old.get("층") or "씬 관찰", "선택": "선택지", "출처": old.get("출처") or ev.get("input", ""),
              "관계_설명": f"{REPLACED}: {who}({ev['target']}) 대신 · {ev.get('by', '')} · {(ev.get('t') or '')[:10]}"})
    return e


def target_ok(cons: dict, nid: str) -> bool:
    """바꾸기로 고른 노드를 그래프에 실을 수 있나: 등록부에 있고 그만 쓰지 않음(버린 제안 · 합친 노드가 아님).
    합친 노드는 State가 합친 곳으로 옮겨 읽으므로 여기에 오지 않는다. 5단계와 서버가 함께 쓴다."""
    c = cons.get(nid)
    return bool(c) and c.get("status") != "그만 씀"


def sync_replacements(edges: list[dict], scene_input: dict[str, str], st: State,
                      name_of: Callable[[str], str] | None = None,
                      node_ok: Callable[[str], bool] | None = None) -> list[dict]:
    """서버가 그래프 파일 위에 겹칠 때: edges(제자리)의 바꾸기로 생긴 depicts를 지금 기록에 맞춘다.
    - 더는 살아 있지 않은 것(판정을 지움 · to 없이 고침 · 고른 노드를 버림)은 뺀다.
    - 살아 있고 파일에 이미 있는 것(5단계가 지음: 신분 · 역할까지 채움)은 그대로 둔다. 옛 depicts가 파일에 없어도
      (옛 노드를 버려 5단계가 옛 줄을 싣지 않음) 5단계가 지은 새 줄은 둔다.
    - 살아 있는데 파일에 없는 것(방금 바꿈)은 옛 depicts에서 짓는다(replaced_edge). 옛 depicts가 그 장면에 없으면
      (다시 분석해 없어짐) 싣지 않고, 고른 노드가 이미 그 장면에 있으면 새로 만들지 않는다.
    더한 줄을 돌려준다(근거는 부르는 쪽이 끝 노드의 aks_url로 채운다). 5단계는 s5_output이 같은 replaced_edge로 짓는다."""
    scene_of = {i: sid for sid, i in scene_input.items()}
    reps = [ev for ev in st.replacements() if scene_of.get(ev["input"]) == ev["source"] and (node_ok is None or node_ok(ev["to"]))]
    prev = {(e["source"], e["target"]): e for e in edges if is_replaced(e) and e.get("source") in scene_input}
    keep = [e for e in edges if not (is_replaced(e) and e.get("source") in scene_input)]
    have = {(e["source"], e["target"]): e for e in keep if e.get("relation") == DEPICTS}
    kept: list[dict] = []
    added: list[dict] = []
    for _ in range(5):  # 바꾼 항목을 또 바꾼 기록까지 따라간다(고리는 have가 끊는다)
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
    """노드 행(id -> 행) · 관계 행에 판정 · 고른 근거를 제자리에서 겹친다. 몇 번 겹쳐도 같다.

    scene_input: 씬 id -> 입력 id(판정의 열쇠). machine: 노드 id -> 4단계가 고른 기계 기본 aks_url.
    base_verify: (시작, 관계, 끝) -> 사람 판정 전의 검증(화면이 앞서 반영된 파일 위에 겹칠 때, 지운 판정을 되돌리려고).
    """
    for nid, n in nodes.items():
        if SCHEMA.is_media(n.get("subclass", "")):
            continue
        p = st.pick(nid)
        if p is not None:
            n["aks_url"], n["근거_상태"] = p["value"], "사람 확인"
        elif n.get("근거_상태") == "사람 확인":  # 앞서 반영된 것인데 지금은 고른 것을 지웠다: 기계 기본값으로
            n["aks_url"] = machine.get(nid) or ""
            # human: 기본값이 사람이 노드를 만들며 붙이고 서버가 열어 확인한 근거 주소인 노드(v0.7.0). 그 기본값은 사람 확인이다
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
        g = e.get("근거") or ""
        if g == "" or g.startswith("http"):  # depicts의 근거는 끝 노드의 aks_url(사람 칸의 입력 id 같은 것은 건드리지 않음)
            p = st.pick(tgt)
            if p is not None:
                e["근거"], e["근거_상태"] = p["value"], "사람 확인"
            elif e.get("근거_상태") == "사람 확인":
                e["근거"] = machine.get(tgt) or ""
                e["근거_상태"] = "자동 후보" if e["근거"] else ""
        n = nodes.get(tgt) or {}
        j = st.judgment((scene_input[e["source"]], *k3)) if judged_kind(n.get("subclass", "")) else None
        rep = is_replaced(e)  # 사람이 바꿔 고른 관계는 판정 전에도 뒤에도 인간 수정
        if j:
            e["판정"] = j["value"]
            e["검증"] = "인간 수정" if rep or st.changed(tgt, machine) else "인간 확인"
        else:
            e["판정"] = ""
            if rep:
                e["검증"] = "인간 수정"
            elif e.get("검증") in HUMAN:
                e["검증"] = (base_verify(k3) if base_verify else None) or "LLM 초안"
