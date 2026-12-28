"""바뀐 기록. 덧붙이기만 한다."""
from __future__ import annotations

import threading
import time
from pathlib import Path

from pipeline.common import append_jsonl, read_jsonl


def iso(t: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S+09:00", time.localtime(t))


class Changes:
    def __init__(self, var: Path, clock=time.time):
        self.file = Path(var) / "changes" / "events.jsonl"
        self.clock = clock
        self.lock = threading.Lock()

    def add(self, by: str, what: str, input_id: str = "", detail: str = "", before=None, after=None,
            job: int | None = None) -> int:
        with self.lock:
            n = len(self.all()) + 1
            row = {"n": n, "at": iso(self.clock()), "by": by, "what": what, "input": input_id, "detail": detail,
                   "job": job, "before": before, "after": after}
            append_jsonl(self.file, row)
            return n

    def all(self) -> list[dict]:
        return [r for r in read_jsonl(self.file) if isinstance(r, dict)]
