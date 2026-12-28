"""근거끼리 말이 다른 진술의 기록. 후보를 찾고 짝의 종류를 가르는 규칙은 들어 있지 않다(candidates()와 pair_kind()가 그 자리)."""
from __future__ import annotations

from .store import Store

OPEN, SAME, DIFF = "열림", "어긋나지 않음", "근거가 서로 다름"
PAIRED = "다른 짝"
CONFLICT_KIND, PAIRED_KIND = "충돌", "다른 짝"


def pair_kind(la: str | None, lb: str | None) -> str:
    """'근거가 서로 다름'으로 정한 두 진술의 종류를 가르는 자리. 여기서는 모두 충돌로 본다."""
    return CONFLICT_KIND


def candidates(st: Store) -> list[tuple[int, int]]:
    """기계가 찾는 후보(진술 번호의 짝)를 돌려주는 자리. 여기서는 찾지 않고, 사람이 알린 것만 다룬다."""
    return []


def raised(st: Store) -> list:
    return st.q("SELECT * FROM clash WHERE b IS NULL AND state = ? ORDER BY id", OPEN)


def _diff_pairs(st: Store) -> list[tuple[int, int | None, dict]]:
    """'근거가 서로 다름'으로 정한 짝(a, b, 진술 번호 -> 층). 거부된 진술이 낀 짝은 뺀다."""
    rows = st.q("SELECT a, b FROM clash WHERE state = ?", DIFF)
    ids = sorted({x for r in rows for x in (r["a"], r["b"]) if x})
    info: dict[int, tuple[str, str]] = {}
    if ids:
        q = ",".join("?" * len(ids))
        for r in st.q(f"SELECT id, layer, state FROM stmt WHERE id IN ({q})", *ids):
            info[r["id"]] = (r["layer"] or "", r["state"] or "")
    out = []
    for r in rows:
        a, b = r["a"], r["b"]
        if any(x and info.get(x, ("", ""))[1] == "거부" for x in (a, b)):
            continue
        out.append((a, b, {x: info.get(x, ("", ""))[0] for x in (a, b) if x}))
    return out


def _of_kind(st: Store, kind: str) -> dict[int, int]:
    out: dict[int, int] = {}
    for a, b, lay in _diff_pairs(st):
        if a and b and pair_kind(lay.get(a), lay.get(b)) == kind:
            out[a], out[b] = b, a
    return out


def flagged(st: Store) -> set[int]:
    """충돌인 진술의 번호(짝이 아직 없는 것 포함)."""
    out = set(_of_kind(st, CONFLICT_KIND))
    out.update(a for a, b, _ in _diff_pairs(st) if a and not b)
    return out


def paired(st: Store) -> dict[int, int]:
    """다른 짝인 진술 번호 -> 짝 진술 번호."""
    return _of_kind(st, PAIRED_KIND)


def apart(st: Store) -> dict[int, int]:
    """둘 다 아닌 짝: 진술 번호 -> 짝 진술 번호."""
    return _of_kind(st, "")
