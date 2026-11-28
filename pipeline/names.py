"""저장 값의 화면 이름(B-0038 2번 묶음, D-0022).

작업 · 찾기 상태, 작업 이름, 바뀐 기록 갈래, 근거를 찾은 길, 비용 단계, 노드 비고는 저장한 값을 그대로 두고 화면에 낼 때만 이 표로 바꾼다.
옛 기록도 새 이름으로 보이고 자료를 옮기지 않는다. 작업을 값으로 찾는 코드(판정 반영 작업 찾기 · 상태 비교)는 저장 값을 그대로 본다.
새로 만드는 작업 이름과 비고는 처음부터 새 꼴로 쓴다(옛 이름은 OLD_*로 알아본다).
"""
from __future__ import annotations

import re

# 작업 상태(server/jobs.py STATES). 승인 대기 · 실패 · 취소는 그대로
JOB_STATE = {"기다림": "차례 기다림", "도는 중": "진행 중", "끝": "끝남"}
# 영상에서 씬 찾기 하나의 상태(pipeline/scout.py STATES). 줄 선 뒤로는 작업의 상태를 따르므로 작업 상태 이름도 든다
SCOUT_STATE = {"살펴봄": "찾기 전", "줄 섬": "차례 기다림", **JOB_STATE}

# 옛 작업 이름 조각 -> 새 이름 조각(앞에서부터 차례로 바꾼다). 바뀐 기록의 내용 칸에 든 작업 이름도 같은 표로 바꾼다
_OLD_TITLE = (("판정 반영(5단계)", "판정 반영"), ("5단계만 다시 짓기", "그래프만 다시 만들기"),
              ("초기화 뒤 빈 그래프 짓기(5단계)", "초기화 뒤 빈 그래프 만들기"),
              (" 뒤 다시 짓기(5단계)", " 뒤 그래프 다시 만들기"), (" 쓰임 고침(등록만 다시)", " 쓰임 고침"))
OLD_REBUILD_TITLE = "판정 반영(5단계)"

# 옛 비고 조각(정식으로 올린 제안 노드) -> 새 조각
_OLD_NOTE = (("사람이 근거를 가리켜 정식으로 올림", "사람이 근거를 골라 정식 노드로 올림"),
             ("사람이 사전 항목을 찾아 붙여 정식으로 올림", "사람이 사전 항목을 붙여 정식 노드로 올림"),
             ("사전 항목을 찾아 붙여 정식으로", "사전 항목을 붙여 정식 노드로"))

# 바뀐 기록 갈래(server/changes.py에 저장된 what). v0.10.2부터 사료 기준 갈래는 새 이름으로 쓴다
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


# 옛 이름 '모범 예시'가 든 비고 · 출처 글(사료 기준 노드 "모범 예시 M1-01", 그 사료로 정식이 된 노드 "모범 예시 M1-01의 사료 2").
# 하위 클래스 키 · 출처 db 값 '모범 예시'는 저장 값이라 그대로 둔다(B-0042, D-0023)
_OLD_EXEMPLAR = re.compile(r"모범 예시(?= M\d-\d{2})")


def note(t: str) -> str:
    t = t or ""
    for a, b in _OLD_NOTE:
        t = t.replace(a, b)
    return _OLD_EXEMPLAR.sub("사료 기준", t)


def source_label(t: str) -> str:
    """출처 표지(db_label)의 화면 이름: 사료 기준의 사료는 v0.10.2 앞에 '모범 예시 M1-01의 사료 2'로 적었다."""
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
    """바뀐 기록의 내용 칸: 작업 이름 · 비고의 옛 조각을 새 조각으로."""
    return note(job_title(t))


def stage(label: str) -> str:
    """비용 단계 이름(호출 이름)에서 앞의 단계 번호를 뗀다: '2 요소 식별 S1-01' -> '요소 식별 S1-01'."""
    return re.sub(r"^\d+ ", "", label or "")


VIA_NAMES = ("사람이 붙임", "사람이 올림", "덤프에서 고름", "자동 검색")


def via(v: str) -> str:
    """근거 후보를 찾은 길(저장 값)의 화면 이름. 배지(server/app.py source_badge)와 같은 넷."""
    v = v or ""
    if v.startswith("사람이 붙임"):
        return "사람이 붙임"
    if re.match(r"근거 입력 [A-Z]\d-\d{2}", v):
        return "사람이 올림"
    if v.startswith("3단계 선택") and "조선왕조실록사전" not in v:
        return "덤프에서 고름"
    return "자동 검색" if v else ""
