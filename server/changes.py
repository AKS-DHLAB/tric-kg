"""바뀐 기록(결정 17 · 40): 누가(키의 별칭) 언제 무엇을 바꿨나. 덧붙이기만 한다(var/changes/events.jsonl).

바꾼 것마다 옛 값 · 새 값을 함께 둔다(meta.json을 고쳤으면 고치기 전의 meta.json 전체). 되돌릴 때 이것을 본다.
"""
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
