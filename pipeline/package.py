"""최종 지식그래프 꾸러미(결정 85): 결과물과 해석법(읽어보기.md)을 압축 파일 하나(out/tric-kg.zip)로 묶는다.

5단계가 그래프를 지을 때마다 함께 짓는다. 넣는 것은 그래프(nodes.csv · edges.csv · kg.ttl), 스키마, 점검 결과, 판정 기록,
자료 목록, 읽어보기다. 내부 작업 파일(AKS 캐시 · 등록부 · LLM 호출 기록)과 프레임 이미지는 넣지 않는다
(이미지는 저작권 때문에 빼고 출처 주소와 타임코드만 남긴다).
노드에 이은 근거 그림(v0.6.0, pipeline/images.py)은 재배포가 허락된 것만 images/<자료 id>/<파일>로 넣고, 그림목록.csv에
이은 그림마다 이용 조건 · 출처를 적는다(D-0005).
장면 덩어리(v0.8.3, D-0013): 5단계가 장면마다 쓴 data/<자료 id>/05_nodes.csv · 05_edges.csv를 장면별/<자료 id>_<씬 id>/에 넣는다.
장면 하나만 담은 작은 꾸러미(scene_zip)는 웹의 장면 화면 · 한눈에서 받는다.
"""
from __future__ import annotations

import csv
import io
import os
import sys
import zipfile
from pathlib import Path

from . import images, reviews
from . import schema as SCHEMA
from .common import DATA, OUT, config, josa, now, read_csv, read_json, registry

NAME = "tric-kg.zip"
FOLDER = "tric-kg"
BOM = "﻿"

DESCRIBE = {
    "읽어보기.md": "무엇이 들어 있고 어떻게 읽는지. 이것부터 보세요",
    "nodes.csv": "노드(점) 한 줄에 하나",
    "edges.csv": "관계(선) 한 줄에 하나",
    "kg.ttl": "같은 내용의 RDF(Turtle)",
    "스키마.md": "그래프의 규칙을 사람이 읽는 표로",
    "스키마.json": "그래프의 규칙(기계가 읽는 정본)",
    "점검.txt": "그래프를 만들 때 한 점검의 결과",
    "판정기록.csv": "사람이 단 판정과 고른 근거의 기록(누가, 언제, 메모)",
    "자료목록.csv": "그래프의 바탕 자료(영상 주소, 씬 구간, 프레임 타임코드, 근거 자료의 출처)",
    "그림목록.csv": "노드에 이은 근거 그림의 이용 조건과 출처 표기. 꾸러미에 실물로 넣었는지도 적음",
    "images/": "재배포가 허락된 근거 그림(받은 그대로). nodes.csv의 그림 칸과 kg.ttl이 상대 경로로 가리킵니다",
    "장면별/": "장면마다 그 장면의 노드(nodes.csv)와 관계(edges.csv). 폴더 이름은 <자료 id>_<씬 id>",
}

NODE_HELP = {
    "id": "노드 id. 첫 글자가 하위 클래스를 가리킴(스키마.md의 접두어). 저작 W01 > 씬 W01-K01 > 프레임 W01-K01-I01",
    "class": "상위 클래스(EKC 2025): " + " · ".join(k for k in SCHEMA.load()["fixed"]["upper_classes"] if k not in ("Scene", "Frame"))
             + ". 씬 · 프레임은 TRIC 고유 Scene · Frame",
    "subclass": "하위 클래스(스키마.md)",
    "name": "이름(AKS 표제어를 그대로 씀)",
    "hanja": "한자",
    "period": "때(사건 · 사료 기준 · 씬의 극 중 시기) · 사용 시기(물건 · 개념이 쓰인 범위)",
    "승인": "사료 기준의 승인 상태(승인 대기 · 승인 · 거부). 기준으로 믿을 것은 승인",
    "timecode": "씬 · 프레임의 타임코드(분:초)",
    "aks_url": "근거로 삼은 AKS 레코드 주소. 빈칸이면 근거 후보를 찾지 못함",
    "그림": "노드에 이은 근거 그림(;로 나눔). images/로 시작하면 이 꾸러미 안의 파일, http로 시작하면 꾸러미에 넣지 못한 그림의 주소(그림목록.csv)",
    "note": "비고(저작이면 작품 성격 · 채널 · 날짜 · 영상 주소)",
}
EDGE_HELP = {
    "source": "시작 노드 id",
    "relation": "관계(스키마.md). ekc:depicts는 ‘씬이 그 요소를 묘사한다’는 뜻이고, 한 줄이 검수 항목 하나",
    "target": "끝 노드 id",
}


def _csv(cols: list[str], rows: list[dict]) -> str:
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=cols, extrasaction="ignore", lineterminator="\r\n")
    w.writeheader()
    w.writerows(rows)
    return BOM + buf.getvalue()


def sources() -> tuple[list[str], list[dict]]:
    """자료 목록: 그래프가 어디에서 왔나(영상 주소 · 씬 구간 · 프레임 타임코드, 근거 자료의 출처)."""
    cols = ["자료", "종류", "쓰임", "제목", "저작_id", "저작_제목", "저작_주소", "작품_성격", "씬_id", "씬_시작", "씬_끝",
            "프레임(타임코드)", "출처_기관", "출처_주소"]
    rows = []
    for p in sorted(DATA.glob("*/01_register.json")) if DATA.exists() else []:
        r = read_json(p) or {}
        w = r.get("work") or r.get("video") or {}
        sc = r.get("scene") or r.get("cut") or {}
        src = r.get("source") or {}
        rows.append({
            "자료": p.parent.name, "종류": r.get("kind", ""), "쓰임": " · ".join(r.get("roles") or []), "제목": r.get("title", ""),
            "저작_id": w.get("id", ""), "저작_제목": w.get("title", ""), "저작_주소": w.get("url", ""), "작품_성격": w.get("nature", ""),
            "씬_id": sc.get("id", ""), "씬_시작": sc.get("start", ""), "씬_끝": sc.get("end", ""),
            "프레임(타임코드)": "; ".join(f"{i.get('id', '')}({i.get('timecode', '')})" for i in r.get("images") or []),
            "출처_기관": src.get("org", ""), "출처_주소": src.get("url", ""),
        })
    return cols, rows


def scene_parts(scene_ids: set[str] | None) -> list[tuple[str, str, Path, Path]]:
    """장면 덩어리 파일: (자료 id, 씬 id, 05_nodes.csv, 05_edges.csv). scene_ids를 주면 지금 그래프에 그 씬이 있는 것만
    (꾸러미: 옛 판에서 남은 05 파일은 뺀다). None이면 05 파일이 있는 장면 모두(장면 화면이 그리는 것과 같은 것을 받게)."""
    out = []
    for p in sorted(DATA.glob("*/01_register.json")) if DATA.exists() else []:
        r = read_json(p) or {}
        sid = (r.get("scene") or r.get("cut") or {}).get("id", "")
        pn, pe = p.parent / "05_nodes.csv", p.parent / "05_edges.csv"
        if r.get("graph") and sid and (scene_ids is None or sid in scene_ids) and pn.exists() and pe.exists():
            out.append((p.parent.name, sid, pn, pe))
    return out


def _zip(files: list[tuple[str, bytes]], folder: str, at: str, target) -> None:
    try:
        stamp = (int(at[0:4]), int(at[5:7]), int(at[8:10]), int(at[11:13]), int(at[14:16]), int(at[17:19]))
    except ValueError:
        stamp = (2026, 1, 1, 0, 0, 0)
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in files:
            zi = zipfile.ZipInfo(f"{folder}/{name}", date_time=stamp)
            zi.compress_type = zipfile.ZIP_DEFLATED
            zi.external_attr = 0o644 << 16
            z.writestr(zi, data)


def scene_readme(iid: str, sid: str, row: dict, nodes: list[dict], edges: list[dict], at: str) -> str:
    media = lambda n: SCHEMA.is_media(n.get("subclass", ""))  # noqa: E731
    know = [n for n in nodes if not media(n)]
    dep = [e for e in edges if e.get("relation") == "ekc:depicts" and e.get("source") == sid]
    judged = [e for e in dep if e.get("판정")]
    layers: dict[str, int] = {}
    for e in edges:
        layers[e.get("층") or "(층 없음)"] = layers.get(e.get("층") or "(층 없음)", 0) + 1
    span = " ~ ".join(x for x in (row.get("씬_시작", ""), row.get("씬_끝", "")) if x)
    L = [f"# 장면 {sid}의 그래프: 읽어보기", "",
         f"- 자료: {iid} · {row.get('제목', '')}",
         f"- 저작: {row.get('저작_id', '')} {row.get('저작_제목', '')}" + (f" ({row['저작_주소']})" if row.get("저작_주소") else ""),
         f"- 구간: {span or '(적지 않음)'} · 프레임 {row.get('프레임(타임코드)', '') or '없음'}",
         f"- 만든 때: {at}",
         f"- 담긴 것: 지식 노드 {len(know)} · 관계 {len(edges)} · 묘사(depicts) {len(dep)}개 가운데 사람이 판정한 것 {len(judged)}개",
         "- 관계의 층: " + " · ".join(f"{k} {v}" for k, v in sorted(layers.items(), key=lambda kv: -kv[1])), "",
         "## 무엇이 담겼나", "",
         "TRIC 지식그래프 전체에서 이 장면의 노드와 관계만 뽑았습니다. 칸의 뜻과 거르는 법은 전체 꾸러미의 `읽어보기.md`와 같습니다.", "",
         "- 이 장면에서 나온 관계: 씬이 요소를 묘사함(depicts, 검수 항목), 사람이 아는 정보에서 온 관계, 사료 기준에 이은 관계(tric:reenacts), 매체 구조(저작 > 씬 > 프레임).",
         "- 규범, 장소 계층, 유형, 사료 기준의 사실처럼 장면과 상관없는 관계 가운데 양쪽 노드가 모두 이 장면에 있는 것(다른 장면의 관찰은 넣지 않음).",
         "- 노드는 다른 장면과 함께 씁니다. 같은 id가 다른 장면의 그래프에도 나오면 같은 것입니다.", "",
         "RDF로는 전체 꾸러미의 `kg.ttl`에서 `?st tric:inScene id:" + sid + "`인 관계(tric:Statement)가 이 장면의 그래프입니다.", ""]
    return "\n".join(L)


def scene_zip(iid: str) -> tuple[str, bytes] | None:
    """장면 하나의 덩어리만 담은 작은 꾸러미: (파일 이름, 내용). 그 장면의 05 파일이 없으면(아직 분석 전 · 그래프에 넣지 않는 자료) None.
    장면 화면의 "이 씬의 그래프"와 같은 파일을 담는다."""
    got = next(((i, sid, pn, pe) for i, sid, pn, pe in scene_parts(None) if i == iid), None)
    if got is None:
        return None
    _, sid, pn, pe = got
    _, srows = sources()
    row = next((r for r in srows if r["자료"] == iid), {})
    at = ((read_json(OUT / "check.json") or {}).get("at") or now())[:19]
    files = [("읽어보기.md", scene_readme(iid, sid, row, read_csv(pn), read_csv(pe), at).encode("utf-8")),
             ("nodes.csv", pn.read_bytes()), ("edges.csv", pe.read_bytes())]
    buf = io.BytesIO()
    name = f"tric-kg_{iid}"
    _zip(files, name, at, buf)
    return name + ".zip", buf.getvalue()


def review_rows(events: list[dict]) -> tuple[list[str], list[dict]]:
    cols = ["번호", "때", "누가", "무엇", "자료", "시작", "관계", "끝", "노드", "값", "메모"]
    rows = []
    for e in events:
        ev = e.get("ev")
        if ev == "judge":
            what, v = "판정", e.get("value") or "(판정 지움)"
            if e.get("to"):  # 맞는 노드로 바꾸기(v0.6.0): 그 장면에 끝 노드를 to로 바꾼 새 depicts가 생긴다
                v += f" (맞는 노드로 바꿈: {e['to']})"
        elif ev == "attach":  # 사람이 찾아 붙인 AKS 레코드(결정 41)
            what = "근거 뗌" if e.get("removed") else "근거 붙임"
            v = e.get("url", "") + (f" 「{e['headword']}」" if e.get("headword") else "") + ("" if e.get("headword_same", True) or e.get("removed") else " (표제어 다름)")
        elif ev == "closed":
            what, v = "근거 찾기", "찾아봤으나 없음" if e.get("value") else "다시 엶"
        else:
            what, v = "근거 고름", e.get("value")
            v = "(고른 것 지움)" if v is None else (v or "(맞는 것 없음)")
        rows.append({"번호": e.get("n", ""), "때": e.get("t", ""), "누가": e.get("by", ""),
                     "무엇": what, "자료": e.get("input", ""), "시작": e.get("source", ""),
                     "관계": e.get("relation", ""), "끝": e.get("target", ""), "노드": e.get("node", "") or e.get("to", ""), "값": v,
                     "메모": e.get("memo", "")})
    return cols, rows


def _cell(v) -> str:
    if isinstance(v, (list, tuple)):
        v = " · ".join(str(x) for x in v)
    return str(v if v is not None else "").replace("|", "/").replace("\n", " ")


def schema_md() -> str:
    """스키마(schema.json)를 사람이 읽는 표로."""
    sc = SCHEMA.load()
    fx = sc.get("fixed") or {}
    L = [f"# 스키마 판 {sc.get('schema_version')}", "",
         "그래프의 규칙입니다. 기계가 읽는 정본은 `스키마.json`이고, 이 글은 그것을 표로 옮긴 것입니다.", ""]
    L += [x.replace("### ", "## ", 1) if x.startswith("### ") else x for x in ekc_lines(sc)]
    iri = fx.get("upper_iri") or {}
    if iri:
        L += ["## 상위 클래스", "", "| 상위 클래스 | 주소 |", "|---|---|"]
        L += [f"| {_cell(lab)} | {_cell(iri.get(u, ''))} |" for u, lab in (fx.get("upper_classes") or {}).items()]
        L.append("")
    ax = sc.get("tric_axes") or {}
    if ax.get("rows"):
        L += ["## TRIC 고유 모형: 고증에 필요한 네 축", "", ax.get("about", ""), "",
              "| 축 | TRIC 고유 | EKC · dcterms로 안 되는 까닭 | 쓰는 곳 |", "|---|---|---|---|"]
        L += [f"| {_cell(r['axis'])} | {_cell(r['ours'])} | {_cell(r['why'])} | {_cell(r['where'])} |" for r in ax["rows"]]
        L.append("")
    L += ["## 하위 클래스", "",
         "| 하위 클래스 | 상위 | EKC 2025 | 접두어 | 판정 | 뜻 | 예 |", "|---|---|---|---|---|---|---|"]
    for code, s in (sc.get("subclasses") or {}).items():
        if s.get("status", "active") != "active":
            continue
        ekc = (s.get("ekc_class") or "") + (f"(갈래 {s['ekc_genre']}일 때)" if s.get("ekc_genre") and s.get("ekc_class") else "")
        L.append(f"| {_cell(s.get('name') or code)} | {_cell(s.get('upper'))} | {_cell(ekc)} | {_cell(SCHEMA.prefix_text(s.get('prefix', '')))} | "
                 f"{_cell(s.get('judged') or '하지 않음')} | {_cell(s.get('desc'))} | {_cell((s.get('examples') or [])[:6])} |")
    L += ["", "판정 칸: `판정`은 일치 · 차이 · 없어야 함 · 근거 없음 · 요소가 틀림으로, `정체 확인`은 맞는 대상 · 다른 대상 · 없어야 함 · 근거 없음으로 사람이 판정합니다. "
          "`하지 않음`은 판정하지 않는 하위 클래스입니다.", "", "## 관계", "", "| 관계 | 뜻 | 시작 -> 끝 |", "|---|---|---|"]
    for rel, r in (sc.get("relations") or {}).items():
        pairs = []
        for p in r.get("pairs") or []:
            if p.get("status", "active") != "active":
                continue
            to = p.get("to")
            to = {"@depicts_target": "묘사할 수 있는 하위 클래스", "@any": "아무 것"}.get(to, to) if isinstance(to, str) else to
            pairs.append(f"{_cell(p.get('from'))} -> {_cell(to)}")
        L.append(f"| {rel} | {_cell(r.get('desc'))} | {_cell('; '.join(pairs))} |")
    L += ["", "## 값", "", "| 칸 | 값 |", "|---|---|"]
    names = {"confidence": "확신도", "judgement": "판정", "verification": "검증", "node_status": "상태(노드)",
             "evidence_status": "근거_상태", "layer": "층", "choice": "선택"}
    for k, lab in names.items():
        L.append(f"| {lab} | {_cell((fx.get('values') or {}).get(k))} |")
    L += ["", "## 추가 칸(관계에 붙는 칸)", "", "| 칸 | 뜻 |", "|---|---|"]
    for k, x in (sc.get("extra_fields") or {}).items():
        L.append(f"| {k} | {_cell(x.get('desc'))} |")
    return "\n".join(L) + "\n"


def ekc_lines(sc: dict) -> list[str]:
    """읽어보기 · 스키마.md의 바탕 어휘(EKC 2025)와 세 층(D-0020)."""
    ekc = (sc.get("fixed") or {}).get("ekc") or {}
    tl = sc.get("three_layers") or {}
    L = []
    if ekc:
        L += [f"### 바탕 어휘: {ekc.get('release', '')}", "",
              f"관계와 클래스의 이름은 한국학중앙연구원의 EKC 데이터 모델({ekc.get('release', '')}, DOI {ekc.get('doi', '')})을 따릅니다. "
              f"`ekc:`는 `{ekc.get('namespace', '')}`입니다. `kg.ttl`의 노드는 타입이 둘입니다. 상위 클래스(예: `ekc:Clothing`)와, "
              "하위 클래스가 잇는 EKC 클래스(예: 복식은 `ekc:복식`, 의례 개념은 `ekc:의례`)입니다. 씬과 프레임은 EKC에 맞는 클래스가 없어 "
              "TRIC 고유 `tric:Scene` · `tric:Frame`으로 둡니다. 하위 클래스마다 잇는 EKC 클래스는 `스키마.md`에 있습니다.", ""]
    if tl.get("rows"):
        L += ["### 세 층: 의례 유형, 실제 있었던 일, 기록", "",
              "실제 있었던 일을 가운데 두고, 위로 그 일의 유형을, 아래로 그 일을 적은 기록을 잇습니다.", "",
              "| 층 | 상위 클래스 | 하위 클래스 | 예 | 잇는 관계 |", "|---|---|---|---|---|"]
        L += [f"| {_cell(r['layer'])} | {_cell(r['upper'])} | {_cell(r['ours'])} | {_cell(r['example'])} | {_cell(r['links'])} |"
              for r in tl["rows"]]
        L += ["", "재현 장면(씬)은 화면에 보이는 의례 유형과 요소를 `ekc:depicts`로, 재현하려 한 실제 일을 `tric:reenacts`(사료 기준)로 잇습니다. "
              "오늘의 재현 행사를 찍은 영상만 저작에서 `ekc:documents`로 행사를 잇습니다.", ""]
    return L


def site_line() -> str:
    """읽어보기의 웹 주소 한 줄: 이 사이트의 바깥 주소(config [server] site)와 들어가는 법(키 · 견본은 키 없이, v0.8.4).
    site가 비면(D-0016의 원칙) 빈 글: 바탕이 그 서버 자기 주소(localhost)라 받은 사람에게 열리는 주소가 아니다."""
    from .rdf import site_set
    site = site_set()
    if not site:
        return ""
    try:
        open_ = bool(str(config()["server"].get("open_as") or "").strip())
    except (OSError, ValueError, KeyError):
        open_ = False
    return f"{site}/ " + ("(견본: 접근 키 없이 누구나 열 수 있음)" if open_ else "(접근 키가 있어야 함)")


def readme(nodes: list[dict], edges: list[dict], check: dict, n_events: int, n_sources: int,
           n_pics: int = 0, n_shipped: int = 0, n_scenes: int = 0) -> str:
    sc = SCHEMA.load()
    fx = sc.get("fixed") or {}
    media = lambda n: SCHEMA.is_media(n.get("subclass", ""))  # noqa: E731
    know = [n for n in nodes if not media(n)]
    ok = [n for n in know if n.get("상태", "") in ("", "정식")]
    prop = [n for n in know if n.get("상태") == "제안"]
    dep = [e for e in edges if e.get("relation") == "ekc:depicts"]
    judged = [e for e in dep if e.get("판정")]
    scenes = [n for n in nodes if n.get("subclass") == "scene"]
    works = [n for n in nodes if n.get("subclass") == "work"]
    with_url = sum(1 for n in ok if n.get("aks_url"))
    checks = check.get("checks") or []
    bad = [c for c in checks if not c.get("ok") and c.get("blocking", True)]
    warn = [c for c in checks if not c.get("ok") and not c.get("blocking", True)]
    nf, sf = fx.get("node_fields") or {}, fx.get("statement_fields") or {}
    from .rdf import PREFIXES
    PFX = [f"PREFIX {k}: <{v}>" for k, v in PREFIXES.items() if k in ("ekc", "rdfs")]
    ef = {k: v.get("desc", "") for k, v in (sc.get("extra_fields") or {}).items()}
    L = [
        "# TRIC 지식그래프 꾸러미: 읽어보기", "",
        f"- 만든 때: {check.get('at') or now()}",
        f"- 스키마 판: {sc.get('schema_version')}",
        f"- 담긴 것: 저작(영상) {len(works)} · 씬 {len(scenes)} · 지식 노드 {len(ok)}({josa(f'제안 {len(prop)}', '은/는')} 따로) · 관계 {len(edges)}",
        f"- 검수: 묘사(depicts) 관계 {len(dep)}개 가운데 사람이 판정한 것 {len(judged)}개",
        f"- 점검: {'오류 ' + str(len(bad)) + '건' if bad else '막는 오류 없음'}" + (f" · 알림 {len(warn)}건" if warn else "") + "(점검.txt)", "",
        "## 1. 이것은 무엇인가", "",
        "사료와 한국학중앙연구원(AKS) 자료에 근거한 전통문화 지식그래프입니다. 재현 행사나 사극 같은 영상의 장면은 이 근거와 비교해 사람이 검수합니다. "
        "LLM이 장면의 프레임에서 요소를 찾고 닫힌 선택지에서 개념을 고르면, 검색으로 찾은 AKS 레코드를 근거 후보로 붙입니다. "
        "사람은 그 결과를 하나씩 판정합니다.", "",
        "**초안입니다.** 사람의 판정이 끝나지 않은 관계가 섞여 있습니다. 믿고 쓰려면 4절의 칸으로 거르세요. "
        "AKS 주소는 직접 열어 맞는 내용인지 확인하세요.", "",
        "## 2. 파일", "",
        "| 파일 | 무엇 | 여는 법 |", "|---|---|---|",
        "| `읽어보기.md` | 이 글 | 글 편집기 |",
        "| `nodes.csv` | 노드(점) 한 줄에 하나 | 엑셀 · 스프레드시트(UTF-8) |",
        "| `edges.csv` | 관계(선) 한 줄에 하나 | 엑셀 · 스프레드시트(UTF-8) |",
        "| `kg.ttl` | CSV와 같은 내용의 RDF(Turtle). 둘 중 편한 것을 쓰면 됨 | Protégé · GraphDB · rdflib, SPARQL |",
        "| `스키마.md` · `스키마.json` | 그래프의 규칙(하위 클래스, 관계, 값). md는 사람용 표, json은 기계용 정본 | 글 편집기 |",
        "| `점검.txt` | 그래프를 만들 때 한 점검의 결과 | 글 편집기 |",
        f"| `판정기록.csv` | 사람이 단 판정과 고른 근거의 기록 {n_events}줄(누가 · 언제 · 메모, 지운 것과 이력 포함) | 엑셀 |",
        f"| `자료목록.csv` | 그래프가 나온 자료 {n_sources}개(영상 주소, 씬 구간, 프레임 타임코드, 근거 자료의 출처) | 엑셀 |",
        f"| `그림목록.csv` | 노드에 이은 근거 그림 {n_pics}줄(꾸러미에 실물로 넣었는지, 이용 조건, 출처 표기) | 엑셀 |",
        f"| `images/` | 재배포가 허락된 근거 그림 {n_shipped}장(받은 그대로) | 그림 보기 |",
        f"| `장면별/` | 장면 {n_scenes}개의 그래프. 폴더(`<자료 id>_<씬 id>`)마다 그 장면의 `nodes.csv`, `edges.csv`(3절 ‘장면별로 보기’) | 엑셀 |", "",
        "프레임 이미지는 저작권 때문에 넣지 않았습니다. 영상 주소와 타임코드로 그 장면을 찾으세요.", "",
        "### 노드의 그림", "",
        "관리자가 회화, 유물 사진, 문헌 쪽 같은 근거 자료의 그림을 노드에 이었습니다. 이용 조건이 재배포를 허락하는 것(공공누리 제0~4유형)만 "
        "`images/<자료 id>/<파일>`에 실물로 넣었고, `nodes.csv`의 `그림` 칸과 `kg.ttl`의 `foaf:depiction`이 그 상대 경로를 가리킵니다. "
        "꾸러미를 푼 폴더에서 `kg.ttl`을 읽으면 상대 주소가 그림 파일을 바로 가리킵니다. "
        "그 밖의 그림은 넣지 않고 원 기관의 주소만 둡니다(`그림` 칸의 `http…`, `kg.ttl`의 `tric:imageAt`). "
        "그림을 다시 쓸 때는 `그림목록.csv`의 이용 조건대로 출처를 밝혀 주세요.", "",
        "## 3. 읽는 법", "",
        "### 노드 id", "",
        "- 매체: 저작 `W01` > 씬 `W01-K01` > 프레임 `W01-K01-I01`. 저작은 영상 하나, 씬은 그 안의 한 구간, 프레임은 씬에서 뽑은 그림 한 장입니다.",
        "- 지식 노드: 첫 글자가 하위 클래스를 나타냅니다(예: `F12`는 복식, `R03`은 의례 개념). 한 글자를 여러 하위 클래스가 함께 쓰므로 "
        "정확한 종류는 `nodes.csv`의 subclass 칸에서 보세요. 글자의 풀이는 아래와 같습니다.", "",
        "| 글자 | 풀이 |", "|---|---|",
        *[f"| {k} | {_cell(v)} |" for k, v in SCHEMA.prefix_gloss().items()], "",
        "- 하위 클래스마다의 글자는 `스키마.md`의 하위 클래스 표에 있습니다.",
        "- 같은 이름의 요소가 여러 씬에 나오면 노드 하나를 함께 씁니다.", "",
        *ekc_lines(sc),
        "### 장면별로 보기", "",
        "`장면별/<자료 id>_<씬 id>/`의 `nodes.csv`와 `edges.csv`가 그 장면의 그래프입니다(칸은 아래와 같음). 장면의 그래프에는 다음이 포함됩니다.",
        "- 그 장면에서 나온 관계와 연결된 노드: 씬이 요소를 묘사함(depicts), 사람이 아는 정보에서 온 관계, 사료 기준에 이은 관계(tric:reenacts), 매체 구조.",
        "- 규범, 장소 계층, 유형, 사료 기준의 사실처럼 장면과 상관없는 관계 가운데 양쪽 노드가 모두 그 장면에 있는 것(다른 장면의 관찰은 넣지 않음).", "",
        "장면의 그래프끼리는 노드를 함께 씁니다(같은 id면 같은 것). 전체 `edges.csv`의 `출처` 칸은 그 관계를 말한 자료 id이고, "
        "`kg.ttl`에서는 관계마다 `tric:inScene`이 그 관계가 포함된 장면(씬 노드)을 가리킵니다(여러 장면이면 여럿). 5절에 예시 질의가 있습니다.", "",
        "### nodes.csv의 칸", "", "| 칸 | 뜻 |", "|---|---|",
    ]
    for c in read_cols(OUT / "nodes.csv"):
        L.append(f"| {c} | {_cell(NODE_HELP.get(c) or nf.get(c, ''))} |")
    L += ["", "### edges.csv의 칸", "", "| 칸 | 뜻 |", "|---|---|"]
    for c in read_cols(OUT / "edges.csv"):
        L.append(f"| {c} | {_cell(EDGE_HELP.get(c) or sf.get(c) or ef.get(c, ''))} |")
    L += [
        "", "## 4. 믿을 만한 것만 거르기", "",
        "- **노드의 `상태`**: `정식`은 AKS 등 후보 출처의 표제어와 이어진 노드이거나, 사람이 근거 자료나 사료 기준의 사료 기사를 골라 "
        "정식 노드로 올린 노드입니다(`note`에 그 근거). `제안`은 맞는 선택지가 없어 LLM이 새로 제안한 노드로, "
        "아직 사람이 받아들이지 않았습니다(까닭은 `제안_까닭`). 통계에서는 제안을 뺍니다. `그만 씀`은 사람이 다른 노드에 합쳐 그만 쓰는 노드이고, "
        "합친 곳은 `dcterms:isReplacedBy` 관계의 끝입니다. 합쳐진 노드를 가리키던 관계는 이미 합친 곳으로 옮겨 실었습니다. 사람이 버린 제안은 싣지 않습니다.",
        "- **노드의 `근거_상태`**: `자동 후보`는 분석이 붙인 것, `사람 확인`은 사람이 검수에서 고르거나 AKS에서 찾아 붙인 것입니다"
        "(붙인 기록은 판정기록.csv의 ‘근거 붙임’).",
        "- **관계의 `검증`**: `LLM 초안`(LLM이 프레임을 보고 적음), `기계 초안`(덤프 레코드에서 기계가 만듦), `입력 메타`(사람이 자료를 올릴 때 적음), "
        "`인간 확인`(사람이 판정함, 근거는 기계가 고른 그대로), `인간 수정`(사람이 판정하면서 근거를 기계와 다르게 고른 관계, "
        "또는 검수에서 맞는 노드로 바꿔 고른 depicts). "
        "사람이 봤다는 표시일 뿐 맞다는 뜻은 아니므로, 맞는 것만 고르려면 `판정`을 보세요.",
        "- **관계의 `판정`**(depicts에만): `일치`(관찰이 근거와 맞음), `차이`(근거와 다름. 무엇이 다른지는 판정기록.csv의 메모), "
        "`없어야 함`(LLM은 맞게 봤으나 그 장면의 시기, 장소, 상황에 맞지 않는 것. 재현의 잘못이며, 어느 사료나 규범, 시기에 어긋나는지는 메모), "
        "`근거 없음`(요소는 맞으나 비교할 근거를 찾지 못함), `요소가 틀림`(LLM이 화면의 것을 잘못 알아봐 그 요소가 이 씬에 없음. "
        "무엇으로 보이는지는 메모). 인물, 단체, 사건, 고유 장소는 `일치`를 맞는 대상, `차이`를 다른 대상으로 읽고, `없어야 함`(대상은 맞으나 그 장면의 때나 자리에 맞지 않음)과 `근거 없음`은 같은 뜻입니다. "
        "빈칸이면 아직 사람이 보지 않은 것입니다.",
        "- **`요소가 틀림`인 줄은 빼고 쓰세요.** 그 관계와 끝 노드는 그래프에서 지우지 않고 판정만 달아 둡니다. "
        "그 노드가 다른 씬에서는 맞게 나왔을 수 있으니 노드가 아니라 관계(줄)를 빼세요. "
        "사람이 맞는 노드를 알아 바꿨으면 같은 씬에 그 노드로 가는 depicts가 따로 있습니다(검증 `인간 수정`, 판정기록.csv의 ‘맞는 노드로 바꿈’).",
        "- **`확신도`**: LLM이 스스로 매긴 값(확실, 추정, 불확실)으로, 사람의 판정이 아닙니다. 사료 기준에서 온 관계는 사람이 사료를 보고 매긴 값(확실, 추정)입니다.",
        "- **사료 기준**(`subclass` 값은 옛 이름 `모범 예시`, 노드 칸 `승인`): 사람이 사료나 의례서를 보고 쓴 기준입니다. 재현 장면이 `tric:reenacts`로 이어집니다. "
        "기준으로 믿을 것은 `승인 = 승인`인 것이고, 승인 대기는 아직 승인자가 보지 않은 것입니다. 사료가 말하지 않는 것은 오류가 아닙니다.",
        "- **`층`**: `씬 관찰`(이 씬에서 보인 것), `규범`(근거 자료가 말하는 일반 규칙), `사실`(실존 인물, 단체, 사건, 행사의 일), "
        "`매체 구조`(저작 > 씬 > 프레임).", "",
        f"지금 꾸러미에서 근거 주소(aks_url)가 있는 정식 노드는 {with_url} / {len(ok)}개입니다.", "",
        "확정된 것만 쓰려면 nodes.csv에서 `상태 = 정식`인 줄, edges.csv에서 `판정 = 일치`인 줄과 사람이 적은 `검증 = 입력 메타`인 줄만 남기세요. "
        "초안까지 쓰려면 `판정 = 요소가 틀림`인 줄만 빼세요.", "",
        "## 5. SPARQL 예시", "",
        "`kg.ttl`을 읽어 들인 뒤 쓰세요. 이름에는 언어 태그 @ko가 붙어 있으니 `\"활옷\"@ko`처럼 쓰세요.", "",
        "```sparql",
        *PFX,
        "# 활옷이 나오는 씬",
        "SELECT ?scene ?title WHERE { ?scene ekc:depicts ?x . ?x rdfs:label \"활옷\"@ko . ?scene rdfs:label ?title }",
        "```", "",
        "```sparql",
        *PFX,
        "# 여러 씬에 나오는 요소",
        "SELECT ?name (COUNT(DISTINCT ?scene) AS ?n) WHERE { ?scene ekc:depicts ?x . ?x rdfs:label ?name }",
        "GROUP BY ?name HAVING (COUNT(DISTINCT ?scene) > 1) ORDER BY DESC(?n)",
        "```", "",
        "```sparql",
        "PREFIX tric: <" + PREFIXES["tric"] + ">",
        *PFX,
        "# 사람이 '요소가 틀림'으로 판정한 묘사 관계를 뺀 것(씬과 요소)",
        "SELECT ?scene ?name WHERE {",
        "  ?st a tric:ReviewItem ; tric:subject ?scene ; tric:object ?x . ?x rdfs:label ?name .",
        "  FILTER NOT EXISTS { ?st tric:judgement \"요소가 틀림\" }",
        "}",
        "```", "",
        "```sparql",
        "PREFIX tric: <" + PREFIXES["tric"] + ">",
        "PREFIX id: <" + PREFIXES["id"] + ">",
        "# 장면 하나(W01-K01)의 그래프: 그 장면에 포함된 관계와 양쪽 노드",
        "SELECT ?from ?rel ?to ?layer WHERE {",
        "  ?st tric:inScene id:W01-K01 ; tric:subject ?from ; tric:predicate ?rel ; tric:object ?to .",
        "  OPTIONAL { ?st tric:layer ?layer }",
        "}",
        "```", "",
        "## 6. 만든 곳", "",
        "TRIC 지식그래프(시연판). " + (f"웹: {site_line()}. " if site_line() else "") +
        "웹 맨 위 메뉴 띠의 ‘도움말’에 쓰는 법과 만드는 과정이, ‘결과 > SPARQL’에 예시 질의가 더 있습니다.", "",
    ]
    return "\n".join(L)


def read_cols(path: Path) -> list[str]:
    if not path.exists():
        return []
    with open(path, encoding="utf-8-sig", newline="") as f:
        return next(csv.reader(f), [])


def build(review_events: list[dict] | None = None) -> Path | None:
    """out/tric-kg.zip을 짓는다. nodes.csv가 없으면(아직 5단계 전) None."""
    if not (OUT / "nodes.csv").exists() or not (OUT / "edges.csv").exists():
        return None
    nodes, edges = read_csv(OUT / "nodes.csv"), read_csv(OUT / "edges.csv")
    check = read_json(OUT / "check.json") or {}
    if review_events is None:
        review_events = reviews.Reviews().events()
    scols, srows = sources()
    rcols, rrows = review_rows(review_events)
    pics, prows = images.shipped(nodes, registry().get("concepts", {}))  # 노드에 이은 그림(재배포가 허락된 것만 실물)
    parts = scene_parts({n["id"] for n in nodes if n.get("subclass") == "scene"})   # 장면 덩어리(v0.8.3)
    files: list[tuple[str, bytes]] = [
        ("읽어보기.md", readme(nodes, edges, check, len(rrows), len(srows), len(prows), len(pics), len(parts)).encode("utf-8")),
        ("nodes.csv", (OUT / "nodes.csv").read_bytes()),
        ("edges.csv", (OUT / "edges.csv").read_bytes()),
    ]
    if (OUT / "kg.ttl").exists():
        files.append(("kg.ttl", (OUT / "kg.ttl").read_bytes()))
    files += [("스키마.md", schema_md().encode("utf-8")), ("스키마.json", SCHEMA.SCHEMA_FILE.read_bytes())]
    if (OUT / "check.txt").exists():
        files.append(("점검.txt", (OUT / "check.txt").read_bytes()))
    files += [("판정기록.csv", _csv(rcols, rrows).encode("utf-8")), ("자료목록.csv", _csv(scols, srows).encode("utf-8"))]
    files.append(("그림목록.csv", _csv(images.LIST_COLS, prows).encode("utf-8")))
    files += [(path, p.read_bytes()) for path, p in pics]
    for iid, sid, pn, pe in parts:
        files += [(f"장면별/{iid}_{sid}/nodes.csv", pn.read_bytes()), (f"장면별/{iid}_{sid}/edges.csv", pe.read_bytes())]
    tmp = OUT / (NAME + ".tmp")
    _zip(files, FOLDER, (check.get("at") or now())[:19], tmp)
    os.replace(tmp, OUT / NAME)
    return OUT / NAME


def contents() -> list[tuple[str, int]]:
    """꾸러미에 든 파일과 크기(화면에 보일 것)."""
    p = OUT / NAME
    if not p.exists():
        return []
    with zipfile.ZipFile(p) as z:
        return [(i.filename.split("/", 1)[-1], i.file_size) for i in z.infolist()]


if __name__ == "__main__":
    p = build()
    print(f"[꾸러미] {p}" if p else "[꾸러미] 아직 그래프가 없다(5단계를 먼저 돌린다)")
    sys.exit(0 if p else 1)
