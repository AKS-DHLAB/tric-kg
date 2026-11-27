"""2단계 요소 식별(LLM): 씬의 프레임 여러 장을 한 번에 넣고, 보이는 요소 · 관찰 · 확신도를 받는다.

LLM에는 프레임만 간다(결정 53 · 59 · 71). 제목 · 설명 · 메모 · 사람 칸은 보내지 않는다.
고를 수 있는 하위 클래스와 그 설명은 스키마 정본에서 만든다(schema/schema.json, D20).
한 씬의 프레임을 묶어 한 번에 부른다(한 장만 보면 틀리는 요소가 있어서).
근거 입력 E3(문헌 쪽 이미지)은 여기서 OCR을 한다(그래프에는 넣지 않음).

출력: data/<id>/02_elements.json(장면) · data/<id>/02_ocr.json(E3)
"""
from __future__ import annotations

import difflib
import sys

from . import llm
from . import schema as SCHEMA
from .common import cut_dir, now, read_json, write_json

SUBCLASS_ENUM = SCHEMA.llm_pickable()

RESP_SCHEMA = {
    "type": "object",
    "properties": {
        "images": {"type": "array", "items": {"type": "object", "properties": {
            "index": {"type": "integer"},
            "summary": {"type": "string"},
            "non_representational": {"type": "array", "items": {"type": "string"}},
        }, "required": ["index", "summary", "non_representational"]}},
        "elements": {"type": "array", "items": {"type": "object", "properties": {
            "name": {"type": "string"},
            "hanja": {"type": "string"},
            "subclass": {"type": "string", "enum": SUBCLASS_ENUM},
            "observation": {"type": "string"},
            "confidence": {"type": "string", "enum": SCHEMA.values("confidence")},
            "images": {"type": "array", "items": {"type": "integer"}},
            "colors": {"type": "array", "items": {"type": "string"}},
            "wearer_or_user": {"type": "string"},
            "part_of": {"type": "string"},
            "painting_subject": {"type": "string"},
            "missing": {"type": "array", "items": {"type": "string"}},
            "alternatives": {"type": "array", "items": {"type": "string"}},
            "proposed_subclass": {"type": "string"},
            "note": {"type": "string"},
        }, "required": ["name", "hanja", "subclass", "observation", "confidence", "images", "colors",
                        "wearer_or_user", "part_of", "painting_subject", "missing", "alternatives",
                        "proposed_subclass", "note"]}},
    },
    "required": ["images", "elements"],
}

SYSTEM = (
    "너는 조선 시대 의례 · 복식 · 기물의 고증을 돕는 분석가다. 영상의 한 씬에서 뽑은 프레임 여러 장을 보고, "
    "화면에 보이는 요소를 지식그래프의 하위 클래스로 식별한다. 보이는 것만 적고, 단정할 수 없으면 확신도를 낮춘다. "
    "답은 주어진 JSON 스키마로만 낸다. 모든 글은 한국어로 쓴다."
)

GUIDE_HEAD = """할 일

1. images: 프레임마다
   - index: 프레임 번호.
   - summary: 무엇을 보여 주는 프레임인지 한 줄(예: "신부가 수모의 부축을 받아 절함").
   - non_representational: 재현이 아닌 것(현대 조명기 · 마이크 · 스피커 · 배너 · 현수막 · 관객 · 방송사 로고 · 워터마크 · 자막 · 현대 건물 설비 등). 없으면 빈 목록.

2. elements: 화면에 보이는 요소를 아래 하위 클래스로 식별한다. 실존 인물 · 단체 · 사건 · 행사는 화면만으로 알 수 없으므로 적지 않는다(사람이 따로 적는다).
"""

GUIDE_TAIL = """
   요소마다
   - name: 표준 명칭(사전의 표제어 꼴, 한국어). 일반 낱말(예: "옷", "모자")보다 전통 명칭을 쓰되, 모르면 보이는 대로의 일반 명칭과 낮은 확신도.
   - hanja: 아는 경우만. 모르면 빈 글.
   - observation: 화면에서 보이는 그대로의 기술(색 · 모양 · 위치 · 누가). 해석과 판정을 넣지 않는다.
   - confidence: 확실(여러 프레임에서 분명) · 추정(보이나 명칭이나 정체가 갈릴 수 있음) · 불확실.
   - images: 그 요소가 보이는 프레임 번호를 모두.
   - colors: 복식 · 복장 · 물품이면 보이는 색을 모두(예: ["홍", "청"]). 색만 다른 같은 옷은 하나로 적고 색을 여럿 적는다. 아니면 빈 목록.
   - wearer_or_user: 복식 · 복장 · 물품이면 누가 입거나 쓰는지(위의 신분 이름으로, 여럿이면 쉼표). 아니면 빈 글.
   - part_of: 복장을 이루는 복식이면 그 복장의 이름, 건축 요소면 그것이 붙거나 설치된 자리(장소)의 이름. 아니면 빈 글.
   - painting_subject: 그림이 있는 병풍 · 물품이면 그림의 갈래 · 주제(예: 모란도, 십장생도, 화조도). 병풍 자체에 사전 이름이 있으면(일월오봉도) 그 이름을 name에 적고 이 칸은 비운다. 아니면 빈 글.
   - missing: 개념(의례)이면 그 의례의 규범상 있어야 하나 화면에 보이지 않는 요소. 아니면 빈 목록.
   - alternatives: 명칭이 갈릴 수 있으면 다른 후보 명칭(예: 화관과 족두리). 없으면 빈 목록.
   - proposed_subclass: 미분류일 때만. 새 범주를 둔다면 그 이름과 정의 한 줄. 아니면 빈 글.
   - note: 판단의 까닭이나 주의할 점. 미분류면 왜 어느 하위 클래스에도 맞지 않는지. 없으면 빈 글.

지킬 것
- 같은 요소는 한 번만 적고, 보인 프레임 번호를 모두 나열한다. 같은 이름의 복식을 여러 사람이 입었으면 하나로 적고 wearer_or_user에 모두 적는다.
- 명칭은 여러 프레임을 함께 보고 정한다. 한 장에서 가려지거나 작게 보인 것은 다른 장에서 확인한다.
- 비재현 요소(현대 설비 · 로고 · 자막 등)는 elements에 넣지 않고 images의 non_representational에만 적는다.
- 화면이 고증과 다를 수 있다. 판정은 하지 않고 보이는 대로 적는다.
- 요소는 많을수록 좋지 않다. 지식그래프의 노드가 될 만한 것(전통 의례 · 복식 · 기물 · 공간 · 건축 요소 · 역할)만 적는다. 대략 8~25개.
"""


def guide() -> str:
    return GUIDE_HEAD + "\n".join(SCHEMA.guide_lines()) + "\n" + GUIDE_TAIL


PICTURE_NOTE = ("이번 자료는 영상이 아니라 그림(회화 · 도설)이다. 아래의 '프레임'은 그림 한 점을 잘라 올린 이미지를 가리키고, "
                "'씬'은 그 그림 전체를 가리킨다. 그림이 그린 것(사람 · 복식 · 기물 · 자리)을 식별한다. 그림 자체(종이 · 비단 · 표구 · "
                "화제 글씨 · 낙관)는 요소가 아니라 비재현으로 적는다.")


def build_prompt(reg: dict) -> str:
    """프레임만(결정 59). 제목 · 설명 · 메모 · 사람 칸은 넣지 않는다. 그림(E1)이면 매체만 알린다(내용 힌트는 넣지 않음, v0.5.0 4.7)."""
    if reg.get("kind") == "E1":
        lines = [PICTURE_NOTE, "", f"그림을 잘라 올린 이미지 {len(reg['images'])}장을 차례대로 붙였다:"]
    else:
        lines = [f"프레임 {len(reg['images'])}장을 시간 순서대로 붙였다:"]
    for im in reg["images"]:
        lines.append(f"  {im['index']}번 ({im['width']}x{im['height']})")
    lines += ["", guide()]
    return "\n".join(lines)


def run_scene(iid: str) -> dict:
    d = cut_dir(iid)
    reg = read_json(d / "01_register.json")
    prompt = build_prompt(reg)
    paths = [d / im["file"] for im in reg["images"]]
    res = llm.call(d / "llm" / "02_identify.json", SYSTEM, prompt, paths, RESP_SCHEMA, label=f"2 요소 식별 {iid}")

    n = len(reg["images"])
    allowed = set(SUBCLASS_ENUM)
    els = []
    for e in res.get("elements", []):
        e["images"] = sorted({i for i in e.get("images", []) if 1 <= i <= n})
        e["name"] = (e.get("name") or "").strip()
        if not e["name"] or not e["images"] or e.get("subclass") not in allowed:
            continue
        e["basis"] = "화면"
        els.append(e)
    out = {"input_id": iid, "at": now(), "llm": "llm/02_identify.json", "schema_version": SCHEMA.version(),
           "images": res.get("images", []), "elements": els}
    write_json(d / "02_elements.json", out)
    print(f"[2 요소 식별] {iid}: 요소 {len(els)}개")
    return out


OCR_SCHEMA = {"type": "object", "properties": {
    "text": {"type": "string"},
    "figures": {"type": "array", "items": {"type": "string"}},
    "notes": {"type": "string"},
}, "required": ["text", "figures", "notes"]}

OCR_SYSTEM = ("너는 문헌 쪽 이미지에서 글자를 읽어 옮기는 OCR 담당이다. 보이는 글자를 줄 순서대로 그대로 옮기고, "
              "고치거나 요약하지 않는다. 답은 주어진 JSON 스키마로만 낸다.")


def run_ocr(iid: str) -> dict:
    d = cut_dir(iid)
    meta = read_json(d / "input" / "meta.json")
    paths = [d / "input" / f["file"] for f in meta.get("files", [])]
    prompt = (f"문헌 쪽 이미지 {len(paths)}장. 서지: {(meta.get('item') or {}).get('biblio', '')}\n"
              "text: 쪽의 글자를 위에서 아래로 그대로 옮긴다(머리글 · 쪽 번호 · 표 안의 글 포함). "
              "표는 칸을 ' | '로 나눈다. 한자는 한자 그대로.\n"
              "figures: 그림 · 도판마다 무엇을 그린 것인지 한 줄.\nnotes: 읽기 어려운 곳.")
    res = llm.call(d / "llm" / "02_ocr.json", OCR_SYSTEM, prompt, paths, OCR_SCHEMA, label=f"OCR {iid}")
    out = {"input_id": iid, "at": now(), "llm": "llm/02_ocr.json", **res}
    # 글자 층(pdftotext)이 있으면 비교한다
    ref = d / "input" / "text" / "pdftotext.txt"
    if ref.exists():
        a = "".join(ref.read_text(encoding="utf-8").split())
        b = "".join(res.get("text", "").split())
        out["compare_pdftotext"] = {
            "ratio": round(difflib.SequenceMatcher(None, a, b, autojunk=False).ratio(), 3),
            "chars_pdftotext": len(a), "chars_ocr": len(b),
            "note": "공백을 지운 글자열의 일치율(difflib). 1에 가까울수록 같다.",
        }
    write_json(d / "02_ocr.json", out)
    print(f"[OCR] {iid}: {len(res.get('text', ''))}자" +
          (f" · pdftotext와 일치율 {out['compare_pdftotext']['ratio']}" if "compare_pdftotext" in out else ""))
    return out


def run(iid: str) -> dict:
    reg = read_json(cut_dir(iid) / "01_register.json")
    if reg is None:
        raise SystemExit(f"1단계가 먼저입니다: {iid}")
    if reg["graph"]:
        return run_scene(iid)
    if reg["kind"] == "E3":
        return run_ocr(iid)
    print(f"[2] {iid}: 근거 입력({reg['kind']})은 이 단계가 없다")
    return {}


if __name__ == "__main__":
    run(sys.argv[1])
