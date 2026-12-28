"""옛 사이트의 자료를 저장의 보관 표에 넣는다."""
from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

from .store import Store, dumps, get

OLD_WHATS = ("옛 그래프", "옛 기록", "옛 올린 자료", "옛 자료")


def _jsonl(p: Path) -> list:
    out = []
    if p.is_file():
        for ln in p.read_text(encoding="utf-8").splitlines():
            if ln.strip():
                try:
                    out.append(json.loads(ln))
                except ValueError:
                    pass
    return out


def run(old: Path, st: Store | None = None) -> dict:
    st = st or get()
    items: list[tuple[str, str, object]] = []
    for name in ("nodes.csv", "edges.csv", "sources.csv", "scene_cells.csv"):
        p = old / "out" / name
        if p.is_file():
            items.append(("옛 그래프", name, list(csv.DictReader(p.open(encoding="utf-8-sig")))))
    for sub in ("reviews", "exemplars", "changes", "feedback", "scene_approvals"):
        for p in sorted((old / "var" / sub).glob("*.jsonl")) if (old / "var" / sub).is_dir() else []:
            items.append(("옛 기록", f"{sub}/{p.name}", _jsonl(p)))
    for p in sorted((old / "올린입력").glob("*/meta.json")) if (old / "올린입력").is_dir() else []:
        items.append(("옛 올린 자료", p.parent.name, json.loads(p.read_text(encoding="utf-8"))))
    for p in sorted((old / "data").glob("*/input/meta.json")) if (old / "data").is_dir() else []:
        items.append(("옛 자료", p.parent.parent.name, json.loads(p.read_text(encoding="utf-8"))))
    with st.tx() as c:
        c.execute(f"DELETE FROM archive WHERE what IN ({','.join('?' * len(OLD_WHATS))})", OLD_WHATS)
        for what, name, data in items:
            c.execute("INSERT INTO archive(what, name, data) VALUES(?,?,?)", (what, name, dumps(data)))
        Store.log(c, "기계", "보관", "archive", "옛 사이트 자료를 보관에 넣음", after={"수": len(items)}, memo=str(old.name))
    return {"보관": len(items)}


def main(argv: list[str]) -> int:
    print(json.dumps(run(Path(argv[0])), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
