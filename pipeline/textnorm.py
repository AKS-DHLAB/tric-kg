"""호환 한자와 통합 한자를 맞춘다."""
from __future__ import annotations

import unicodedata


def fold(ch: str) -> str:
    n = unicodedata.normalize("NFKC", ch)
    return n if len(n) == 1 else ch


def flat(text: str) -> tuple[str, list[int]]:
    out, idx = [], []
    for i, ch in enumerate(text or ""):
        if not ch.isspace():
            out.append(fold(ch))
            idx.append(i)
    return "".join(out), idx


def key(s: str) -> str:
    return flat(s)[0]
