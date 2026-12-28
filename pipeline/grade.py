"""근거 등급의 자리표시 모듈. 규칙은 들어 있지 않고 모든 진술에 "해당 없음"을 돌려준다. 자기 등급 규칙은 of()와 fact_grade()에 넣는다."""
from __future__ import annotations

from typing import Callable

CONFLICT = "근거가 서로 다름"
PULLED_HEAD = "끌어옴("
NA = "해당 없음"
LAYER1, LAYER2, SCENE, MEDIA = "층1", "층2", "층3", "층4"
VALUES = (NA,)               # 쓰는 등급 값. 더하면 schema/schema.json의 evidence_grade에도 더한다
LABEL: dict[str, str] = {}   # 등급 값 -> 화면에 붙일 표시


def label(g: str) -> str:
    return LABEL.get(g or "", "")


def pulled(e: dict) -> bool:
    return (e.get("관계_설명") or "").startswith(PULLED_HEAD)


def fact_grade(keys: list[str], info: Callable[[str], dict], event_period: str) -> str:
    """근거 자료의 키들로 등급을 정하는 자리."""
    return NA


def of(e: dict, info: Callable[[str], dict], event_period: str = "", conflict: bool = False) -> str:
    """진술 하나의 등급을 정하는 자리. e: 관계 줄, info: 근거 자료의 키 -> 그 자료의 값."""
    return NA
