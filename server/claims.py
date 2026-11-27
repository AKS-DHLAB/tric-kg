"""검수 나눠 맡기(결정 40의 5): 장면(자료) 하나를 누가 검수하겠다고 맡았나. 잠금이 아니라 표시다.

- 덧붙이기만 한다: var/reviews/claims.jsonl. 줄 하나가 사건 하나 {"n", "t", "by", "input", "value": "맡음" | "놓음", "from"}.
  같은 자료의 마지막 사건이 지금 상태다. "from"은 남이 맡고 있던 것을 가져왔을 때 그 사람.
- 맡지 않은 장면도 누구나 판정할 수 있다. 맡기는 "이어서 검수"가 여는 차례(내가 맡은 장면 -> 아무도 안 맡은 장면)와
  화면의 표시에만 쓰인다. 판정 기록(events.jsonl)과 그래프에는 들지 않는다.
"""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path

from pipeline.common import append_jsonl


def iso(t: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S+09:00", time.localtime(t))


class Claims:
    def __init__(self, var: Path, clock=time.time):
        self.file = Path(var) / "reviews" / "claims.jsonl"
        self.clock = clock
        self.lock = threading.Lock()
        self._cache: tuple | None = None

    def _events(self) -> list[dict]:
        if not self.file.exists():
            return []
        out = []
        for line in self.file.read_bytes().decode("utf-8", errors="replace").splitlines():
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            if isinstance(ev, dict) and isinstance(ev.get("input"), str) and ev.get("value") in ("맡음", "놓음") \
                    and isinstance(ev.get("by"), str):
                out.append(ev)
        return out

    def state(self) -> dict[str, dict]:
        """자료 id -> 지금 맡은 사건({"by", "t"}). 놓았으면 없다."""
        try:
            st = self.file.stat()
            sig = (st.st_mtime_ns, st.st_size)
        except FileNotFoundError:
            sig = None
        if self._cache and self._cache[0] == sig:
            return self._cache[1]
        cur: dict[str, dict] = {}
        for ev in self._events():
            if ev["value"] == "맡음":
                cur[ev["input"]] = ev
            else:
                cur.pop(ev["input"], None)
        self._cache = (sig, cur)
        return cur

    def who(self, iid: str) -> str:
        c = self.state().get(iid)
        return c["by"] if c else ""

    def set(self, by: str, iid: str, take: bool) -> dict | None:
        """맡기(take) · 놓기. 바뀐 것이 없으면 None. 놓기는 맡은 사람 본인이 한다(남의 것을 가져오려면 맡기)."""
        with self.lock:
            cur = self.state().get(iid)
            if take and cur and cur["by"] == by:
                return None
            if not take and (not cur or cur["by"] != by):
                return None
            evs = self._events()
            row = {"n": len(evs) + 1, "t": iso(self.clock()), "by": by, "input": iid, "value": "맡음" if take else "놓음"}
            if take and cur:
                row["from"] = cur["by"]
            append_jsonl(self.file, row)
            self._cache = None
            return row
