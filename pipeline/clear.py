"""지식그래프를 보관으로 옮기고 비운다."""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

from .mentions import ORIGIN
from .store import Store, db_path, dumps, get

WHAT = "걷어냄"
TABLES = ("node", "stmt", "stmt_ev", "exemplar", "scene", "cell", "doubt", "clash", "hint", "second")


class ClearError(Exception):
    pass


def _has(c: sqlite3.Connection, tab: str) -> bool:
    return c.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (tab,)).fetchone() is not None


def _norm_targets(targets: str | None) -> str | None:
    if targets is None:
        return None
    xs = [x.strip() for x in targets.split(",") if x.strip()]
    if not xs:
        raise ClearError("--targets가 비었습니다(레코드 id를 쉼표로 이어 적음)")
    return ",".join(xs)


def plan(c: sqlite3.Connection, label: str) -> dict:
    move = {t: (c.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] if _has(c, t) else 0) for t in TABLES}
    men = c.execute("SELECT COUNT(*) FROM mention WHERE origin = ?", (ORIGIN,)).fetchone()[0] if _has(c, "mention") else 0
    men_keep = c.execute("SELECT COUNT(*) FROM mention WHERE origin IS NOT ?", (ORIGIN,)).fetchone()[0] \
        if _has(c, "mention") else 0
    tg = c.execute("SELECT v FROM meta WHERE k = 'targets'").fetchone() if _has(c, "meta") else None
    dup = c.execute("SELECT COUNT(*) FROM archive WHERE what = ? AND name LIKE ? ESCAPE '\\'",
                    (WHAT, label.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "/%")).fetchone()[0] \
        if _has(c, "archive") else 0
    return {"옮겨 지움": move, "언급 지움(노드 이름 대조)": men, "언급 남김(다른 출처)": men_keep,
            "대상 의궤(지금)": (tg[0] if tg else ""), "같은 이름의 보관": dup}


def run(label: str, targets: str | None = None, dry: bool = False, st: Store | None = None,
        path: Path | str | None = None) -> dict:
    label = (label or "").strip()
    if not label:
        raise ClearError("--label(보관 이름)이 있어야 합니다")
    if "/" in label:
        raise ClearError("보관 이름에 '/'를 쓰지 않습니다(이름 뒤에 '/<표 이름>'을 붙임)")
    tg = _norm_targets(targets)
    if dry:
        p = Path(path) if path else (st.path if st else db_path())
        if not p.is_file():
            raise ClearError(f"저장 파일이 없습니다: {p}")
        c = sqlite3.connect(f"file:{p}?mode=ro", uri=True)
        try:
            res = plan(c, label)
        finally:
            c.close()
        res.update({"dry": True, "보관 이름": label, "대상 의궤(바꿀 값)": tg})
        if res["같은 이름의 보관"]:
            res["막힘"] = "같은 이름의 걷어냄 보관이 이미 있어 --dry 없이 돌리면 멈춥니다"
        return res
    if st is None:
        st = Store(path) if path else get()
    with st.tx() as c:
        res = plan(c, label)
        if res["같은 이름의 보관"]:
            raise ClearError(f"같은 이름의 걷어냄 보관이 이미 있습니다: {label}")
        for t in ("stmt", "doubt"):
            c.execute("INSERT OR REPLACE INTO meta(k, v) VALUES(?, ?)", (f"last_{t}", str(Store.new_id(c, t) - 1)))
        for t in TABLES:
            rows = [{k: r[k] for k in r.keys()} for r in c.execute(f"SELECT * FROM {t} ORDER BY rowid")]
            c.execute("INSERT INTO archive(what, name, data) VALUES(?,?,?)", (WHAT, f"{label}/{t}", dumps(rows)))
            c.execute(f"DELETE FROM {t}")
        c.execute("DELETE FROM mention WHERE origin = ?", (ORIGIN,))
        if tg is not None:
            c.execute("INSERT OR REPLACE INTO meta(k, v) VALUES('targets', ?)", (tg,))
        after = {"보관 이름": label, "셈": res["옮겨 지움"], "언급 지움": res["언급 지움(노드 이름 대조)"]}
        if tg is not None:
            after["대상 의궤"] = tg
        Store.log(c, "기계", WHAT, "archive", "지식그래프를 걷어내 보관에 옮김",
                  before=({"대상 의궤": res["대상 의궤(지금)"]} if tg is not None else None), after=after, memo=label)
    res.update({"dry": False, "보관 이름": label, "대상 의궤(바꾼 값)": tg})
    return res


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="tric clear", description="지식그래프를 보관에 옮기고 비운다")
    ap.add_argument("--label", required=True, help="보관 이름")
    ap.add_argument("--targets", help="대상 의궤 레코드 id(쉼표로 이음)")
    ap.add_argument("--dry", action="store_true", help="바꾸지 않고 셈만 본다")
    a = ap.parse_args(argv)
    try:
        res = run(a.label, a.targets, a.dry)
    except ClearError as ex:
        print(json.dumps({"오류": str(ex)}, ensure_ascii=False))
        return 1
    print(json.dumps(res, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
