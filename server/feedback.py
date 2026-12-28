"""건의의 저장."""
from __future__ import annotations

import csv
import fcntl
import io
import json
import os
import time
from pathlib import Path

from pipeline.common import josa

from .auth import iso

STATUSES = ["새 건의", "보는 중", "반영함", "반영 안 함"]
DONE = ("반영함", "반영 안 함")
MAX_TEXT = 5000
MAX_PAGE = 500


class FeedbackError(Exception):
    def __init__(self, code: int, msg: str):
        super().__init__(msg)
        self.code, self.msg = code, msg


def clean_text(text: str) -> str:
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not text:
        raise FeedbackError(400, "글이 비어 있습니다")
    if len(text) > MAX_TEXT:
        raise FeedbackError(400, f"글은 {MAX_TEXT}자까지 쓸 수 있습니다")
    return text


def clean_page(page: str) -> str:
    page = (page or "").strip()
    if (not page.startswith("/") or page.startswith("//") or "\\" in page or len(page) > MAX_PAGE
            or any(ord(c) < 32 for c in page)):
        return ""
    return page


def fold(events: list[dict]) -> dict[int, dict]:
    items: dict[int, dict] = {}
    for e in events:
        n, kind = e.get("id"), e.get("ev")
        if kind == "create" and isinstance(n, int) and n not in items:
            items[n] = {"id": n, "by": e.get("by", ""), "page": e.get("page", ""), "created_at": e.get("at", ""),
                        "updated_at": e.get("at", ""), "status": STATUSES[0], "text": e.get("text", ""),
                        "versions": [{"at": e.get("at", ""), "text": e.get("text", "")}], "status_log": []}
        elif kind == "edit" and n in items and e.get("by") == items[n]["by"]:
            it = items[n]
            it["text"], it["updated_at"] = e.get("text", ""), e.get("at", "")
            it["versions"].append({"at": e.get("at", ""), "text": e.get("text", "")})
        elif kind == "status" and n in items and e.get("to") in STATUSES:
            it = items[n]
            it["status_log"].append({"at": e.get("at", ""), "by": e.get("by", ""), "from": it["status"], "to": e["to"]})
            it["status"] = e["to"]
    return items


def _parse(raw: bytes) -> list[dict]:
    out = []
    for line in raw.decode("utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            e = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(e, dict):
            out.append(e)
    return out


class Store:
    def __init__(self, path: Path, clock=time.time):
        self.path = Path(path)
        self.clock = clock


    def events(self) -> list[dict]:
        try:
            with open(self.path, "rb") as f:
                fcntl.flock(f.fileno(), fcntl.LOCK_SH)
                try:
                    return _parse(f.read())
                finally:
                    fcntl.flock(f.fileno(), fcntl.LOCK_UN)
        except FileNotFoundError:
            return []

    def items(self) -> dict[int, dict]:
        return fold(self.events())

    def get(self, n: int) -> dict | None:
        return self.items().get(n)


    def _append(self, make) -> dict:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(self.path, os.O_RDWR | os.O_CREAT | os.O_APPEND, 0o600)
        with os.fdopen(fd, "r+b") as f:
            fcntl.flock(f.fileno(), fcntl.LOCK_EX)
            try:
                f.seek(0)
                raw = f.read()
                ev = make(fold(_parse(raw)))
                ev = {"ev": ev.pop("ev"), "id": ev.pop("id"), "at": iso(self.clock()), **ev}
                line = json.dumps(ev, ensure_ascii=False) + "\n"
                if raw and not raw.endswith(b"\n"):
                    line = "\n" + line
                f.write(line.encode("utf-8"))
                f.flush()
                os.fsync(f.fileno())
            finally:
                fcntl.flock(f.fileno(), fcntl.LOCK_UN)
        return ev

    def create(self, alias: str, text: str, page: str) -> int:
        text, page = clean_text(text), clean_page(page)
        ev = self._append(lambda items: {"ev": "create", "id": max(items, default=0) + 1, "by": alias,
                                         "text": text, "page": page})
        return ev["id"]

    def edit(self, n: int, alias: str, text: str) -> int:
        text = clean_text(text)

        def make(items):
            it = items.get(n)
            if it is None:
                raise FeedbackError(404, f"{josa(f'건의 #{n}', '이/가')} 없습니다")
            if it["by"] != alias:
                raise FeedbackError(403, "쓴 사람만 고칠 수 있습니다")
            if it["text"] == text:
                raise FeedbackError(400, "바뀐 것이 없습니다")
            return {"ev": "edit", "id": n, "by": alias, "text": text}

        self._append(make)
        return len(self.get(n)["versions"])

    def set_status(self, n: int, alias: str, status: str, admins: list[str]) -> None:
        if alias not in admins:
            raise FeedbackError(403, "상태는 관리자만 바꿀 수 있습니다")
        if status not in STATUSES:
            raise FeedbackError(400, f"알 수 없는 상태: {status}")

        def make(items):
            it = items.get(n)
            if it is None:
                raise FeedbackError(404, f"{josa(f'건의 #{n}', '이/가')} 없습니다")
            if it["status"] == status:
                raise FeedbackError(400, "이미 그 상태입니다")
            return {"ev": "status", "id": n, "by": alias, "from": it["status"], "to": status}

        self._append(make)


def _cell(v) -> str:
    s = str(v)
    return "'" + s if s[:1] in ("=", "+", "-", "@", "\t", "\r") else s


def to_csv(items: list[dict], page_url) -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["번호", "상태", "쓴 사람", "만든 때", "마지막으로 고친 때", "판 수", "화면", "글"])
    for it in items:
        w.writerow([_cell(x) for x in (it["id"], it["status"], it["by"], it["created_at"], it["updated_at"],
                                       len(it["versions"]), page_url(it["page"]) if it["page"] else "", it["text"])])
    return ("﻿" + buf.getvalue()).encode("utf-8")
