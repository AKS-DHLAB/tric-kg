"""시기를 EDTF로 읽고 비교한다."""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

_YEAR = r"-?[0-9]{4}"
_DATE = rf"{_YEAR}(?:-[0-9]{{2}}(?:-[0-9]{{2}})?)?"
RE_DATE = re.compile(rf"^({_DATE})$")
RE_UNCERTAIN = re.compile(rf"^({_DATE})[?~%]$")
RE_RANGE = re.compile(rf"^({_DATE})/({_DATE})$")
RE_ONEOF = re.compile(r"^\[\s*(-?[0-9]{4})\s*,\s*(-?[0-9]{4})\s*\]$")
RE_UPTO = re.compile(r"^(?:\[\.\.([0-9]{4})\]|\.\.([0-9]{4}))$")
RE_UNSPEC = re.compile(r"^([0-9]{1,3})X{1,3}$")


@dataclass(frozen=True)
class Period:
    kind: str
    lo: int | None = None
    hi: int | None = None
    text: str = ""


def normalize(s: str | None) -> str:
    t = " ".join(str(s or "").split())
    k = unicodedata.normalize("NFKC", t)
    if re.fullmatch(r"[0-9X\-/~?%\[\],. ]+", k):
        t = k
    if not t:
        return ""
    t = t.replace(" ", "")
    m = re.fullmatch(r"([0-9]{3,4})(?:[-~/]([0-9]{3,4}))?", t)
    if m and (not m.group(2) or len(m.group(2)) >= 3):
        a = m.group(1).zfill(4)
        if not m.group(2):
            return a
        b = m.group(2).zfill(4)
        return f"{a}/{b}" if int(b) >= int(a) else t
    m = RE_ONEOF.match(t)
    if m:
        return f"[{m.group(1)},{m.group(2)}]"
    m = RE_UPTO.match(t)
    if m:
        return f"[..{m.group(1) or m.group(2)}]"
    return t


def _y(date: str) -> int:
    neg = date.startswith("-")
    return int(("-" if neg else "") + date.lstrip("-")[:4])


def parse(s: str | None) -> Period:
    t = normalize(s)
    if not t:
        return Period("빈칸")
    if m := RE_DATE.match(t):
        y = _y(m.group(1))
        return Period("해", y, y, t)
    if m := RE_UNCERTAIN.match(t):
        y = _y(m.group(1))
        return Period("확실하지 않음", y, y, t)
    if m := RE_RANGE.match(t):
        a, b = _y(m.group(1)), _y(m.group(2))
        return Period("범위", min(a, b), max(a, b), t) if a != b else Period("해", a, a, t)
    if m := RE_ONEOF.match(t):
        a, b = int(m.group(1)), int(m.group(2))
        return Period("둘 중 하나", min(a, b), max(a, b), t)
    if m := RE_UPTO.match(t):
        return Period("늦어도", None, int(m.group(1)), t)
    if m := RE_UNSPEC.match(t):
        width = 10 ** (4 - len(m.group(1)))
        lo = int(m.group(1)) * width
        return Period("세기", lo, lo + width - 1, t)
    return Period("알 수 없음", text=t)


def valid(s: str | None) -> bool:
    return parse(s).kind != "알 수 없음"


