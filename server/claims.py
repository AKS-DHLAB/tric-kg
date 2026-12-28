"""장면을 누가 검수하겠다고 맡았는지. 잠금이 아니라 표시다."""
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
