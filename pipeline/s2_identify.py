"""분석 2단계: 요소 식별(LLM)."""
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

SYSTEM = "이미지에 보이는 요소를 주어진 하위 클래스로 적는다. 답은 주어진 JSON 스키마로만, 한국어로 낸다."

GUIDE_HEAD = """images에는 이미지마다 한 줄로 요약을, elements에는 보이는 요소를 아래 하위 클래스로 적는다.
"""

GUIDE_TAIL = """모르는 칸은 비운다.
"""


def guide() -> str:
    return GUIDE_HEAD + "\n".join(SCHEMA.guide_lines()) + "\n" + GUIDE_TAIL


PICTURE_NOTE = "이번 자료는 그림이다."


def build_prompt(reg: dict) -> str:
    if reg.get("kind") == "E1":
        lines = [PICTURE_NOTE, "", f"그림을 잘라 올린 이미지 {len(reg['images'])}장을 차례대로 붙였다:"]
    else:
        lines = [f"프레임 {len(reg['images'])}장을 시간 순서대로 붙였다:"]
    for im in reg["images"]:
        lines.append(f"  {im['index']}번 ({im['width']}x{im['height']})")
    lines += ["", guide()]
    return "\n".join(lines)


TEXT_SYSTEM = "글에 적힌 요소를 주어진 하위 클래스로 적는다. 답은 주어진 JSON 스키마로만, 한국어로 낸다."

TEXT_NOTE = "이번 자료는 글이다. images의 index와 요소의 images에는 구절 번호를 적는다."


def text_prompt(reg: dict) -> str:
    lines = [TEXT_NOTE, "", f"구절 {len(reg['passages'])}개:"]
    for p in reg["passages"]:
        lines += [f"[{p['index']}] {p['body']}", ""]
    lines += [guide()]
    return "\n".join(lines)


def _clean_text_elements(raw: list[dict], n: int) -> list[dict]:
    allowed = set(SUBCLASS_ENUM)
    defaults = {"hanja": "", "observation": "", "confidence": "추정", "colors": [], "wearer_or_user": "", "part_of": "",
                "painting_subject": "", "missing": [], "alternatives": [], "proposed_subclass": "", "note": ""}
    out = []
    for e in raw or []:
        if not isinstance(e, dict):
            continue
        e = {**defaults, **e}
        e["name"] = str(e.get("name") or "").strip()
        ps = e.get("passages") if e.get("passages") is not None else e.get("images")
        e["passages"] = sorted({i for i in (ps or ([1] if n == 1 else [])) if isinstance(i, int) and 1 <= i <= n})
        e["images"] = []
        if e.get("confidence") not in SCHEMA.values("confidence"):
            e["confidence"] = "추정"
        if not e["name"] or not e["passages"] or e.get("subclass") not in allowed:
            continue
        e["basis"] = "글에서"
        out.append(e)
    return out


def run_text(iid: str, reg: dict) -> dict:
    d = cut_dir(iid)
    meta = read_json(d / "input" / "meta.json") or {}
    pre = meta.get("elements")
    if pre is None and (d / "input" / "elements.json").is_file():
        pre = read_json(d / "input" / "elements.json")
        pre = pre.get("elements") if isinstance(pre, dict) else pre
    n = len(reg["passages"])
    if pre is not None:
        els, how, llm_file = _clean_text_elements(pre, n), "미리 식별(입력)", ""
    else:
        res = llm.call(d / "llm" / "02_identify.json", TEXT_SYSTEM, text_prompt(reg), [], RESP_SCHEMA,
                       label=f"2 요소 식별 {iid}")
        els, how, llm_file = _clean_text_elements(res.get("elements", []), n), "LLM", "llm/02_identify.json"
    out = {"input_id": iid, "at": now(), "llm": llm_file, "how": how, "schema_version": SCHEMA.version(),
           "images": [], "passages": [{"index": p["index"], "label": p["label"]} for p in reg["passages"]],
           "elements": els}
    write_json(d / "02_elements.json", out)
    print(f"[2 요소 식별] {iid}: 요소 {len(els)}개(글 씬 · {how})")
    return out


def run_scene(iid: str) -> dict:
    d = cut_dir(iid)
    reg = read_json(d / "01_register.json")
    if reg.get("passages"):
        return run_text(iid, reg)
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
