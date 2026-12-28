"""저장된 값을 화면의 이름으로 바꾼다."""
from __future__ import annotations

import re

JOB_STATE = {"기다림": "차례 기다림", "도는 중": "진행 중", "끝": "끝남"}
SCOUT_STATE = {"살펴봄": "찾기 전", "줄 섬": "차례 기다림", **JOB_STATE}

_OLD_TITLE = (("판정 반영(5단계)", "판정 반영"), ("5단계만 다시 짓기", "그래프만 다시 만들기"),
              ("초기화 뒤 빈 그래프 짓기(5단계)", "초기화 뒤 빈 그래프 만들기"),
              (" 뒤 다시 짓기(5단계)", " 뒤 그래프 다시 만들기"), (" 쓰임 고침(등록만 다시)", " 쓰임 고침"))
OLD_REBUILD_TITLE = "판정 반영(5단계)"

_OLD_NOTE = (("사람이 근거를 가리켜 정식으로 올림", "사람이 근거를 골라 정식 노드로 올림"),
             ("사람이 사전 항목을 찾아 붙여 정식으로 올림", "사람이 사전 항목을 붙여 정식 노드로 올림"),
             ("사전 항목을 찾아 붙여 정식으로", "사전 항목을 붙여 정식 노드로"))

_CHANGE = {"재현 이음": "사료 기준에 이음", "재현 뗌": "사료 기준에서 뗌", "제안 정식으로": "제안을 정식 노드로"}


def job_state(st: str) -> str:
    return JOB_STATE.get(st or "", st or "")


def scout_state(st: str) -> str:
    return SCOUT_STATE.get(st or "", st or "")


def job_title(t: str) -> str:
    t = t or ""
    for a, b in _OLD_TITLE:
        t = t.replace(a, b)
    return t


_OLD_EXEMPLAR = re.compile(r"모범 예시(?= M\d-\d{2})")


def note(t: str) -> str:
    t = t or ""
    for a, b in _OLD_NOTE:
        t = t.replace(a, b)
    return _OLD_EXEMPLAR.sub("사료 기준", t)


def source_label(t: str) -> str:
    t = t or ""
    return "사료 기준" if t == "모범 예시" else _OLD_EXEMPLAR.sub("사료 기준", t)


def change_what(w: str) -> str:
    w = w or ""
    if w in _CHANGE:
        return _CHANGE[w]
    if w.startswith("모범 예시"):
        return "사료 기준" + w[len("모범 예시"):]
    if w.startswith("작업 ") and w[3:] in JOB_STATE:
        return "작업 " + JOB_STATE[w[3:]]
    return w


def change_detail(t: str) -> str:
    return note(job_title(t))


def stage(label: str) -> str:
    return re.sub(r"^\d+ ", "", label or "")


VIA_NAMES = ("사람이 붙임", "사람이 올림", "덤프에서 고름", "자동 검색")


def via(v: str) -> str:
    v = v or ""
    if v.startswith("사람이 붙임"):
        return "사람이 붙임"
    if re.match(r"근거 입력 [A-Z]\d-\d{2}", v):
        return "사람이 올림"
    if v.startswith("3단계 선택") and "조선왕조실록사전" not in v:
        return "덤프에서 고름"
    return "자동 검색" if v else ""
