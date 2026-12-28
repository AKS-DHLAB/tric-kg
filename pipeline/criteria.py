"""판정 항목의 이름과 규칙을 schema/판정항목.csv에서 읽는다. 규칙 칸은 비어 있다."""
from __future__ import annotations

import csv
import re

from .common import ROOT

FILE = ROOT / "schema" / "판정항목.csv"
OWN = {"줄": "사료 기준 줄 확인", "장면칸": "빈 장면칸", "빠짐": "묶음에서 빠짐", "의심": "의심 풀기", "2차": "재판정(2차 판정의 수정 제안)"}


def rows() -> dict[str, dict]:
    out: dict[str, dict] = {}
    if FILE.is_file():
        with FILE.open(encoding="utf-8-sig", newline="") as f:
            for r in csv.reader(f):
                if len(r) >= 7 and re.fullmatch(r"[A-E]\d", r[1] or ""):
                    out[r[1]] = {"판정 항목": r[2], "값": r[3], "규칙": r[4], "누가": r[5], "속성": r[6]}
    return out


NAMES = {k: v["판정 항목"].replace(" · ", ", ") for k, v in rows().items()}


def name(row: str) -> str:
    return NAMES.get(row) or OWN.get(row) or row


_KEY = {"갈래": "범주", "누락 확인": "누락 요소 확인"}


def key_name(key: str) -> str:
    return _KEY.get(key, key)


def said(what: str, target: str = "") -> str:
    w = what or ""
    if target.startswith("node:"):
        w = re.sub(r"(^|, )갈래 ", r"\1범주 ", w)
    return re.sub(r"^누락 확인", "누락 요소 확인", w) if target.startswith("scene:") else w
