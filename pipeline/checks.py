"""스키마를 읽어 그래프를 점검한다."""
from __future__ import annotations

import re

from . import edtf
from . import schema as SCHEMA
from .clash import PAIRED
from .common import NODE_COLS


def _check(name: str, errors: list[str], blocking: bool = True, ok_text: str = "") -> dict:
    return {"name": name, "ok": not errors, "blocking": blocking, "errors": errors,
            "summary": (ok_text or "문제 없음") if not errors else f"{len(errors)}건"}


def no_quote(edges: list[dict], name=lambda i: "") -> list[str]:
    return [(f"진술 {e['_stmt']} " if e.get("_stmt") is not None else "") + f"{e['source']} {e['relation']} {e['target']} {name(e['target'])}".strip()
            + f": {', '.join(e['_noquote'])}" for e in edges if e.get("_noquote") and e.get("_from") is None]


def run(nodes: list[dict], edges: list[dict], evidence: dict, human_checks: list[dict] | None = None,
        notices: list[tuple[str, list[str]]] | None = None) -> dict:
    by_id = {n["id"]: n for n in nodes}
    subs = SCHEMA.subclasses()
    out = []

    err = []
    for n in nodes:
        sub = n["subclass"]
        if sub in SCHEMA.MEDIA_ID_RE:
            if not SCHEMA.MEDIA_ID_RE[sub].match(n["id"]):
                err.append(f"{n['id']}: {SCHEMA.display_name(sub)}의 id 형식이 아님")
        elif sub in subs:
            prefix, upper = subs[sub]["prefix"], subs[sub]["upper"]
            if not re.match(rf"^{prefix}\d{{2,}}$", n["id"]):
                err.append(f"{n['id']}: {sub}의 접두어는 {prefix}")
            if n["class"] != upper:
                err.append(f"{n['id']}: {sub}의 상위 클래스는 {upper}(지금 {n['class']})")
        else:
            err.append(f"{n['id']}: 스키마에 없는 하위 클래스 {sub}")
        if n.get("상태") and n["상태"] not in SCHEMA.values("node_status"):
            err.append(f"{n['id']}: 상태 값이 틀림({n['상태']})")
    out.append(_check("id 형식 · 클래스 · 상태", err))

    err = [f"{n.get('id') or '?'}: 필수 칸 {c} 빈칸" for n in nodes for c in ("id", "class", "subclass", "name")
           if not (n.get(c) or "").strip()]
    text_scene = {n["id"] for n in nodes if n.get("묘사_출처") == "글에서"}
    err += [f"{e['source']} {e['relation']} {e['target']}: 근거_이미지 빈칸(LLM 초안인 depicts)" for e in edges
            if e["relation"] == "ekc:depicts" and e.get("검증") == "LLM 초안" and not e.get("근거_이미지")
            and e["source"] not in text_scene]
    err += [f"{e['source']} {e['relation']} {e['target']}: 근거 빈칸" for e in edges
            if e["relation"] == "ekc:depicts" and e["source"] in text_scene and not e.get("근거")]
    err += [f"{n['id']}: 프레임의 타임코드 없음" for n in nodes if n["subclass"] == "frame" and not n.get("timecode")]
    out.append(_check("필수 칸의 빈칸", err))

    err = []
    parts = {(e["source"], e["target"]) for e in edges if e["relation"] == "dcterms:hasPart"}
    for e in edges:
        s, t = by_id.get(e["source"]), by_id.get(e["target"])
        if not s or not t:
            err.append(f"{e['source']} {e['relation']} {e['target']}: 없는 노드")
            continue
        st = SCHEMA.relation_status(e["relation"], s["subclass"], t["subclass"])
        if st is None:
            err.append(f"{e['source']}({s['subclass']}) {e['relation']} {e['target']}({t['subclass']}): 스키마에 없는 짝")
        elif st == "blocked":
            err.append(f"{e['source']}({s['subclass']}) {e['relation']} {e['target']}({t['subclass']}): 막은 짝")
        if e["relation"] == "ekc:depicts":
            if s["subclass"] == "frame":
                err.append(f"{e['source']}: 프레임에서 depicts")
            for img in filter(None, (e.get("근거_이미지") or "").split(";")):
                if (e["source"], img) not in parts:
                    err.append(f"{e['source']} -> {e['target']}: {img}는 {e['source']}의 프레임이 아님")
        if e["relation"] == "edm:isRelatedTo" and not (e.get("관계_설명") or "").strip():
            err.append(f"{e['source']} edm:isRelatedTo {e['target']}: 관계_설명 빈칸(isRelatedTo에는 필수)")
        if e.get("층") and e["층"] not in SCHEMA.values("layer"):
            err.append(f"{e['source']} {e['relation']} {e['target']}: 층 값이 틀림({e['층']})")
    out.append(_check("관계의 시작 -> 끝(스키마)", err))

    err = []
    ver, judg, choice = (SCHEMA.values("verification"), SCHEMA.values("judgement"), SCHEMA.values("choice"))
    for e in edges:
        if e["relation"] != "ekc:depicts":
            continue
        k = f"{e['source']} -> {e['target']}"
        if e.get("검증") not in ver:
            err.append(f"{k}: 검증 값이 틀림({e.get('검증')})")
        if e.get("판정") and e["판정"] not in judg and e["판정"] != PAIRED:
            err.append(f"{k}: 판정 값이 틀림({e['판정']})")
        if e.get("선택") and e["선택"] not in choice:
            err.append(f"{k}: 선택 값이 틀림({e['선택']})")
    out.append(_check("depicts의 검증 · 판정 · 선택", err))

    grades = SCHEMA.values("evidence_grade")
    err = [f"{e['source']} {e['relation']} {e['target']}: 근거 등급 값이 틀림({e['근거_등급']})" for e in edges
           if e.get("근거_등급") and e["근거_등급"] not in grades]
    err += [f"{e['source']} {e['relation']} {e['target']}: 시기가 EDTF 꼴이 아님({e['시기']})" for e in edges
            if e.get("시기") and not edtf.valid(e["시기"])]
    err += [f"{n['id']} {n['name']}: 시기가 EDTF 꼴이 아님({n['period']})" for n in nodes
            if n.get("period") and not edtf.valid(n["period"])]
    out.append(_check("근거 등급 · 시기(EDTF)", err))

    opened = {}
    for ev in evidence.values():
        for c in ev.get("candidates", []):
            opened[c["url"]] = c.get("opened", False)
        for t in ev.get("texts", []):
            if t.get("url"):
                opened[t["url"]] = opened.get(t["url"]) or t.get("opened", False)
    err = []
    for n in nodes:
        u = n.get("aks_url")
        if u and not opened.get(u, False):
            err.append(f"{n['id']}: aks_url이 열린 것으로 확인되지 않음 {u}")
    out.append(_check("URL 응답(4단계에서 열어 봄)", err))

    prop = [f"{n['id']} {n['name']}({SCHEMA.display_name(n['subclass'])}): {n.get('제안_까닭', '')}" for n in nodes if n.get("상태") == "제안"]
    out.append(_check("선택지 없음 · 제안 노드(점선, 수에서 뺌)", prop, blocking=False, ok_text="없음"))
    hc = [f"{h['input']}: 사람이 적은 절차 {h.get('procedure_name')}({h.get('procedure')}), LLM이 고른 의례 "
          f"{', '.join(h.get('llm_rituals', [])) or '없음'}" for h in (human_checks or [])]
    out.append(_check("사람이 적은 절차와 LLM이 고른 의례가 다름(검수에서 볼 것)", hc, blocking=False, ok_text="없음"))
    diff = [f"{e['source']} -> {e['target']} {by_id.get(e['target'], {}).get('name', '')}: {e['판정']}" for e in edges
            if e["relation"] == "ekc:depicts" and e.get("판정") in ("차이", "그 밖", "근거 없음", "요소가 틀림")]
    out.append(_check("사람이 차이 · 그 밖 · 근거 없음 · 요소가 틀림으로 판정한 검수 항목(메모는 판정 기록에)", diff, blocking=False, ok_text="없음"))
    nm = lambda i: by_id.get(i, {}).get("name", "")
    nojust = [f"{e['source']} -> {e['target']} {nm(e['target'])}: {e['판정']}" for e in edges
              if e["relation"] == "ekc:depicts" and e.get("판정") in ("일치", "차이", "그 밖") and not e.get("근거")]
    out.append(_check("판정에 쓴 근거가 빈 검수 항목", nojust, blocking=False, ok_text="없음"))
    out.append(_check("원문 인용이 없는 근거", no_quote(edges, nm), blocking=False, ok_text="없음"))
    miss = [f"{n['id']} {n['name']}({SCHEMA.display_name(n['subclass'])})" for n in nodes
            if not SCHEMA.is_media(n["subclass"]) and not n.get("aks_url")]
    out.append(_check("AKS 근거 후보가 없는 노드(검수에서 먼저 볼 것)", miss, blocking=False, ok_text="없음"))
    for name, rows in notices or []:
        out.append(_check(name, rows, blocking=False, ok_text="없음"))
    return {"checks": out, "columns": NODE_COLS}
