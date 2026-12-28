"""그래프와 해석법을 압축 파일 하나로 묶는다."""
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
    "근거목록.csv": "진술의 근거로 쓴 자료(근거목록 키 · DB · 이용 조건 · 자료 종류 · 시기 · 쓰인 진술 수)",
    "씬의칸.csv": "씬마다 장면칸의 상태와 받아들임 조건",
    "골든셋/": "승인된 사료 씬과 거기서 닿는 노드 · 진술만(참고 칸 뺌), 그 근거목록과 장면칸",
    "물음/": "kg.ttl에 던지는 SPARQL 물음(.rq)과 지은 때의 답(.csv): 등급별 진술 수, 근거가 서로 다른 진술, 씬의 장면칸",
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
    media = lambda n: SCHEMA.is_media(n.get("subclass", ""))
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
         "- 이 장면에서 나온 관계: 씬이 요소를 묘사함(depicts, 검수 항목), 사람이 아는 정보에서 온 관계, 사료 기준에 이은 관계(tric:reenacts).",
         "- 장소 계층, 유형처럼 장면과 상관없는 관계 가운데 양쪽 노드가 모두 이 장면에 있는 것(다른 장면의 관찰은 넣지 않음).",
         "- 노드는 다른 장면과 함께 씁니다. 같은 id가 다른 장면의 그래프에도 나오면 같은 것입니다.", "",
         "RDF로는 전체 꾸러미의 `kg.ttl`에서 `?st tric:inScene id:" + sid + "`인 관계(tric:Statement)가 이 장면의 그래프입니다.", ""]
    return "\n".join(L)


def scene_zip(iid: str) -> tuple[str, bytes] | None:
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
            if e.get("to"):
                v += f" (맞는 노드로 바꿈: {e['to']})"
        elif ev == "attach":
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
    L += ["## 하위 클래스", "",
         "| 하위 클래스 | 상위 | EKC 2025 | 접두어 | 판정 | 뜻 | 예 |", "|---|---|---|---|---|---|---|"]
    for code, s in (sc.get("subclasses") or {}).items():
        if s.get("status", "active") != "active":
            continue
        ekc = (s.get("ekc_class") or "") + (f"(갈래 {s['ekc_genre']}일 때)" if s.get("ekc_genre") and s.get("ekc_class") else "")
        L.append(f"| {_cell(s.get('name') or code)} | {_cell(s.get('upper'))} | {_cell(ekc)} | {_cell(SCHEMA.prefix_text(s.get('prefix', '')))} | "
                 f"{_cell(s.get('judged') or '하지 않음')} | {_cell(s.get('desc'))} | {_cell((s.get('examples') or [])[:6])} |")
    L += ["", "판정 칸: `판정`은 일치 · 차이 · 그 밖 · 근거 없음 · 요소가 틀림으로, `정체 확인`은 맞는 대상 · 다른 대상 · 그 밖 · 근거 없음으로 사람이 판정합니다. "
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
    ekc = (sc.get("fixed") or {}).get("ekc") or {}
    L = []
    if ekc:
        L += [f"### 바탕 어휘: {ekc.get('release', '')}", "",
              f"관계와 클래스의 이름은 한국학중앙연구원의 EKC 데이터 모델({ekc.get('release', '')}, DOI {ekc.get('doi', '')})을 따릅니다. "
              f"`ekc:`는 `{ekc.get('namespace', '')}`입니다. `kg.ttl`의 노드는 타입이 둘입니다. 상위 클래스(예: `ekc:Clothing`)와, "
              "하위 클래스가 잇는 EKC 클래스(예: 복식은 `ekc:복식`, 의례 개념은 `ekc:의례`)입니다. 씬과 프레임은 EKC에 맞는 클래스가 없어 "
              "TRIC 고유 `tric:Scene` · `tric:Frame`으로 둡니다. 하위 클래스마다 잇는 EKC 클래스는 `스키마.md`에 있습니다.", ""]
    return L


def site_line() -> str:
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
    media = lambda n: SCHEMA.is_media(n.get("subclass", ""))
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
        "- 그 장면에서 나온 관계와 연결된 노드: 씬이 요소를 묘사함(depicts), 사람이 아는 정보에서 온 관계, 사료 기준에 이은 관계(tric:reenacts).",
        "- 장소 계층, 유형처럼 장면과 상관없는 관계 가운데 양쪽 노드가 모두 그 장면에 있는 것(다른 장면의 관찰은 넣지 않음).", "",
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
        "- **관계의 `판정`**(depicts에만): 사람이 고른 값(일치, 차이, 그 밖, 근거 없음, 요소가 틀림). 까닭은 판정기록.csv의 메모에 있습니다. "
        "빈칸이면 아직 사람이 보지 않은 것입니다.",
        "- **`요소가 틀림`인 줄은 빼고 쓰세요.** 그 관계와 끝 노드는 그래프에서 지우지 않고 판정만 달아 둡니다. "
        "그 노드가 다른 씬에서는 맞게 나왔을 수 있으니 노드가 아니라 관계(줄)를 빼세요. "
        "사람이 맞는 노드를 알아 바꿨으면 같은 씬에 그 노드로 가는 depicts가 따로 있습니다(검증 `인간 수정`, 판정기록.csv의 ‘맞는 노드로 바꿈’).",
        "- **`근거_등급`**: 등급 모듈이 돌려준 값. 이 저장소에는 등급을 매기는 규칙이 없어 모두 해당 없음입니다. 근거 칸은 근거목록.csv의 키(AKS 자료만), AKS 밖 자료는 참고 칸입니다.",
        "- **사료 기준**(`subclass` 값은 옛 이름 `모범 예시`, 노드 칸 `승인`): 사람이 사료를 보고 쓴 기준입니다. 재현 장면이 `tric:reenacts`로 이어집니다. "
        "기준으로 믿을 것은 `승인 = 승인`인 것이고, 승인 대기는 아직 승인자가 보지 않은 것입니다.",
        "- **`층`**: 진술의 층.", "",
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
    if not (OUT / "nodes.csv").exists() or not (OUT / "edges.csv").exists():
        return None
    nodes, edges = read_csv(OUT / "nodes.csv"), read_csv(OUT / "edges.csv")
    check = read_json(OUT / "check.json") or {}
    if review_events is None:
        review_events = reviews.Reviews().events()
    scols, srows = sources()
    rcols, rrows = review_rows(review_events)
    pics, prows = images.shipped(nodes, registry().get("concepts", {}))
    parts = scene_parts({n["id"] for n in nodes if n.get("subclass") == "scene"})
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
    for src, dst in (("sources.csv", "근거목록.csv"), ("scene_cells.csv", "씬의칸.csv")):
        if (OUT / src).exists():
            files.append((dst, (OUT / src).read_bytes()))
    gd = OUT / "golden"
    for name in ("nodes.csv", "edges.csv", "sources.csv", "scene_cells.csv"):
        if (gd / name).exists():
            files.append((f"골든셋/{ {'sources.csv': '근거목록.csv', 'scene_cells.csv': '씬의칸.csv'}.get(name, name)}",
                          (gd / name).read_bytes()))
    from . import queries
    files += queries.run(OUT / "kg.ttl")
    tmp = OUT / (NAME + ".tmp")
    _zip(files, FOLDER, (check.get("at") or now())[:19], tmp)
    os.replace(tmp, OUT / NAME)
    return OUT / NAME


def contents() -> list[tuple[str, int]]:
    p = OUT / NAME
    if not p.exists():
        return []
    with zipfile.ZipFile(p) as z:
        return [(i.filename.split("/", 1)[-1], i.file_size) for i in z.infolist()]


if __name__ == "__main__":
    p = build()
    print(f"[꾸러미] {p}" if p else "[꾸러미] 아직 그래프가 없다(5단계를 먼저 돌린다)")
    sys.exit(0 if p else 1)
