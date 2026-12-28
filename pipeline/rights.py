"""이용 조건이 제외인 DB를 가린다."""
from __future__ import annotations

from .store import Store


def src_db(key: str) -> str:
    return (key or "").split(":", 1)[0]


def excluded(st: Store) -> set[str]:
    return {r["db"] for r in st.q("SELECT db FROM dbinfo WHERE rights = '제외'")}


def usable(st: Store, key: str, ex: set[str] | None = None) -> bool:
    return src_db(key) not in (excluded(st) if ex is None else ex)


def impact(st: Store, db: str) -> tuple[int, int]:
    ex = excluded(st) | {db}
    per: dict[int, list[str]] = {}
    for r in st.q("SELECT e.stmt, e.src FROM stmt_ev e JOIN stmt s ON s.id = e.stmt WHERE s.state != '거부' AND e.kind = '근거'"):
        per.setdefault(r["stmt"], []).append(src_db(r["src"]))
    using = [sid for sid, dbs in per.items() if db in dbs]
    alone = [sid for sid in using if all(d in ex for d in per[sid])]
    return len(using), len(alone)
