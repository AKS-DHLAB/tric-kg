"""자료가 없는 칸을 다른 진술로 채우는 규칙의 자리표시 모듈. 규칙은 들어 있지 않고 아무것도 채우지 않는다."""
from __future__ import annotations

from typing import Callable


def run(edges: list[dict], exemplars: list[dict], info: Callable[[str], dict] | None = None) -> tuple[list[dict], set[int]]:
    """돌려줌: (더할 관계 줄들, 그 가운데 근거끼리 말이 다른 줄의 차례)."""
    return [], set()
