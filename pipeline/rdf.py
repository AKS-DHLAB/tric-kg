"""표를 RDF(Turtle)로 옮긴다."""
from __future__ import annotations

from rdflib import RDF, RDFS, Graph, Literal, Namespace, URIRef
import os
import re
import unicodedata
import urllib.parse
from pathlib import Path

from rdflib.namespace import DCTERMS, FOAF, OWL, SKOS, XSD

from . import schema as SCHEMA
from .clash import PAIRED
from .common import OUT, config, now, read_json, DATA
from .s4_evidence import db_name
from .sources import DB_NAMES as SRC_DB, db_of as src_db_of

_BAD_IRI = {c: f"%{ord(c):02X}" for c in ' <>"{}|\\^`'}


def ext_uri(u: str) -> URIRef:
    return URIRef("".join(_BAD_IRI.get(c, c) for c in u))


EKC = Namespace(SCHEMA.ekc_info().get("namespace") or "http://dh.aks.ac.kr/ontologies/ekc#")
EDM = Namespace("http://www.europeana.eu/schemas/edm/")
DEFAULT_PORT = 8760


def site_port() -> int:
    v = os.environ.get("TRIC_PORT", "")
    if v.isdigit():
        return int(v)
    try:
        return int(config().get("server", {}).get("port") or DEFAULT_PORT)
    except (OSError, ValueError, TypeError):
        return DEFAULT_PORT


def site_set() -> str:
    try:
        v = str(config().get("server", {}).get("site") or "").rstrip("/")
    except (OSError, ValueError):
        v = ""
    return v if re.fullmatch(r"https?://[^\s<>\"{}|\\^`]+", v) else ""


def site_base() -> str:
    return site_set() or f"http://localhost:{site_port()}"


BASE = site_base()
TRIC = Namespace(BASE + "/vocab#")
ID = Namespace(BASE + "/id/")

PREFIXES = {"ekc": EKC, "edm": EDM, "dcterms": DCTERMS, "owl": OWL, "tric": TRIC, "id": ID, "rdf": RDF, "rdfs": RDFS,
            "xsd": XSD, "skos": SKOS, "foaf": FOAF}

SPARQL_PREFIXES = "\n".join(f"PREFIX {k}: <{v}>" for k, v in PREFIXES.items())


def rel_uri(rel: str) -> URIRef:
    p, local = rel.split(":", 1)
    return URIRef(str(PREFIXES[p]) + unicodedata.normalize("NFC", local))


def node_uri(nid: str) -> URIRef:
    return ID[nid]


def source_uri(key: str) -> URIRef:
    return ID["source/" + urllib.parse.quote(key, safe="")]


def build(nodes: list[dict], edges: list[dict], per_cut: dict, pictures: dict[str, dict] | None = None,
          cells: dict[str, dict] | None = None, path: Path | str | None = None, sources: list[dict] | None = None) -> int:
    g = Graph()
    for k, v in PREFIXES.items():
        g.bind(k, v)
    info = SCHEMA.ekc_info()
    g.add((URIRef(str(TRIC).rstrip("#")), RDFS.comment,
           Literal("TRIC 지식그래프 파이프라인의 어휘(임시 주소). 노드 속성과 관계 속성(관계마다 세운 tric:Statement)을 담음.",
                   lang="ko")))
    for cls, label, note in ((TRIC.Scene, "씬", "글로 된 장면 묘사(저작의 부분). 사료에 있는 장면 묘사, 그림이나 영상에서 옮긴 것, 확인한 진술을 엮은 것이 있음. EKC 2025에 맞는 클래스가 없어 TRIC 고유로 둠."),
                             (TRIC.Frame, "프레임", "씬에서 뽑은 정지 이미지 한 장. EKC 2025에 맞는 클래스가 없어 TRIC 고유로 둠.")):
        g.add((cls, RDF.type, OWL.Class))
        g.add((cls, RDFS.label, Literal(label, lang="ko")))
        g.add((cls, RDFS.comment, Literal(note, lang="ko")))
    g.add((TRIC.pairedWith, RDF.type, OWL.ObjectProperty))
    g.add((TRIC.pairedWith, RDFS.domain, TRIC.Statement))
    g.add((TRIC.pairedWith, RDFS.range, TRIC.Statement))
    g.add((TRIC.pairedWith, RDFS.label, Literal("다른 짝 짝", lang="ko")))
    g.add((TRIC.pairedWith, RDFS.comment,
           Literal("다른 짝으로 적은 두 진술의 짝. 양쪽에서 서로를 가리킴.", lang="ko")))
    g.add((TRIC.secondReview, RDF.type, OWL.DatatypeProperty))
    g.add((TRIC.secondReview, RDFS.domain, TRIC.Statement))
    g.add((TRIC.secondReview, RDFS.label, Literal("2차 판정", lang="ko")))
    g.add((TRIC.secondReview, RDFS.comment,
           Literal("연구진이 1차 판정한 진술을 다른 사람이 다시 본 상태: 아직, 동의, 전문가 검수 필요, 직접 수정(반영 전), 직접 수정, 수정 제안, 보류, 다시 확인 가운데 하나. "
                   "동의, 전문가 검수 필요, 직접 수정이 끝난 것. 2차 판정의 대상이 아닌 진술에는 없음.", lang="ko")))
    g.add((TRIC.expertReview, RDF.type, OWL.DatatypeProperty))
    g.add((TRIC.expertReview, RDFS.label, Literal("전문가 검수", lang="ko")))
    g.add((TRIC.expertReview, RDFS.comment,
           Literal("연구진이 지금 풀지 않고 분야별 전문가의 검수가 필요하다고 남긴 까닭. 노드, 진술(tric:Statement), 근거 자료에 까닭마다 하나씩 둠. "
                   "남긴 것이 없으면 없음.", lang="ko")))
    for k_, v_ in SCHEMA.subclasses().items():
        if v_.get("parent"):
            u_ = rel_uri(f"tric:{k_}")
            g.add((u_, RDF.type, OWL.Class))
            g.add((u_, RDFS.label, Literal(v_["name"], lang="ko")))
            g.add((u_, RDFS.comment, Literal(f"{SCHEMA.display_name(v_['parent'])}의 하위 클래스. {v_.get('desc', '')}", lang="ko")))
            if SCHEMA.ekc_class(v_["parent"]):
                g.add((u_, RDFS.subClassOf, rel_uri(SCHEMA.ekc_class(v_["parent"]))))
    g.add((TRIC.Scene, RDFS.subClassOf, EKC.Record))
    gid = URIRef(str(ID).rstrip("/"))
    g.add((gid, DCTERMS.created, Literal(now())))
    g.add((gid, DCTERMS.conformsTo, URIRef(f"{BASE}/schema/{SCHEMA.version()}")))
    if info.get("version_iri"):
        ver = URIRef(info["version_iri"])
        g.add((gid, DCTERMS.conformsTo, ver))
        g.add((ver, RDFS.label, Literal(info.get("release", ""))))
        if info.get("ontology"):
            g.add((ver, DCTERMS.isVersionOf, URIRef(info["ontology"])))
        if info.get("doi"):
            g.add((ver, RDFS.seeAlso, URIRef("https://doi.org/" + info["doi"])))

    cut_info = {}
    for iid, pc in per_cut.items():
        reg = read_json(DATA / iid / "01_register.json")
        if reg and pc.get("cut"):
            cut_info[pc["cut"]] = reg

    for n in nodes:
        u = node_uri(n["id"])
        g.add((u, RDF.type, rel_uri(SCHEMA.upper_iri(n["class"]))))
        sub_cls = SCHEMA.ekc_class(n["subclass"], n.get("갈래", ""))
        if sub_cls:
            g.add((u, RDF.type, rel_uri(sub_cls)))
        if SCHEMA.parent(n["subclass"]):
            g.add((u, RDF.type, rel_uri(f"tric:{n['subclass']}")))
        for x in n.get("_expert") or ():
            g.add((u, TRIC.expertReview, Literal(x, lang="ko")))
        g.add((u, TRIC.id, Literal(n["id"])))
        g.add((u, TRIC["class"], Literal(n["class"])))
        g.add((u, TRIC.subclass, Literal(n["subclass"])))
        g.add((u, RDFS.label, Literal(n["name"], lang="ko")))
        g.add((u, TRIC.subclassName, Literal(SCHEMA.display_name(n["subclass"]), lang="ko")))
        if n.get("상태"):
            g.add((u, TRIC.status, Literal(n["상태"])))
        if n.get("근거_상태"):
            g.add((u, TRIC.evidenceStatus, Literal(n["근거_상태"])))
        if n.get("승인"):
            g.add((u, TRIC.approval, Literal(n["승인"])))
        if n.get("묘사_출처"):
            g.add((u, TRIC.descriptionSource, Literal(n["묘사_출처"])))
        if n.get("묘사"):
            g.add((u, DCTERMS.description, Literal(n["묘사"], lang="ko")))
        if n.get("원문_날짜"):
            g.add((u, TRIC.originalDate, Literal(n["원문_날짜"])))
        for a in filter(None, (n.get("다른_이름") or "").split(";")):
            g.add((u, SKOS.altLabel, Literal(a, lang="ko")))
        for col, prop in [("제안_까닭", TRIC.proposalReason), ("제안_범주", TRIC.proposedSubclass),
                          ("찾은_낱말", TRIC.searchTerms)]:
            if n.get(col):
                g.add((u, prop, Literal(n[col])))
        for col, prop in [("hanja", TRIC.hanja), ("period", TRIC.period), ("timecode", TRIC.timecode),
                          ("note", TRIC.note)]:
            if n.get(col):
                g.add((u, prop, Literal(n[col])))
        if n.get("aks_url"):
            g.add((u, TRIC.aksUrl, ext_uri(n["aks_url"])))
            g.add((u, TRIC.aksDb, Literal(db_name(n["aks_url"]))))
        for ref in filter(None, (x.strip() for x in (n.get("그림") or "").split(";"))):
            inside = not ref.startswith(("http://", "https://"))
            img = URIRef(urllib.parse.quote(ref, safe="/")) if inside else ext_uri(ref)
            g.add((u, FOAF.depiction if inside else TRIC.imageAt, img))
            x = (pictures or {}).get(ref)
            if x:
                if inside or ref == x.get("url"):
                    g.add((img, RDF.type, FOAF.Image))
                if x.get("license"):
                    g.add((img, DCTERMS.rights, Literal(x["license"])))
                if x.get("page") and x["page"] != ref:
                    g.add((img, DCTERMS.source, ext_uri(x["page"])))
                g.add((img, TRIC.sourceInput, Literal(x["input"])))
        if n["subclass"] == "scene" and n["id"] in cut_info:
            reg = cut_info[n["id"]]
            g.add((u, TRIC.inputId, Literal(reg["input_id"])))
            for st in reg.get("topic") or reg.get("scene_type", []):
                g.add((u, TRIC.topic, Literal(st, lang="ko")))
        if n["subclass"] == "work":
            for reg in cut_info.values():
                w = reg.get("work") or reg.get("video") or {}
                if w.get("id") == n["id"]:
                    if w.get("url"):
                        g.add((u, TRIC.url, ext_uri(w["url"])))
                    if w.get("nature"):
                        g.add((u, TRIC.nature, Literal(w["nature"])))
                    if w.get("medium"):
                        g.add((u, TRIC.medium, Literal(w["medium"])))
                    break

    in_scene: dict[int, list[str]] = {}
    for pc in per_cut.values():
        if pc.get("cut"):
            for k in pc.get("edges") or ():
                in_scene.setdefault(k, []).append(pc["cut"])
    seen_st: dict[str, int] = {}
    st_of: dict[int, URIRef] = {}
    pairs: list[tuple[int, int]] = []
    woven_of: list[tuple[dict, URIRef]] = []
    for i, e in enumerate(edges):
        s, t, rel = node_uri(e["source"]), node_uri(e["target"]), rel_uri(e["relation"])
        g.add((s, rel, t))
        key = f"st/{e['source']}/{e['relation'].replace(':', '_')}/{e['target']}"
        src_in = (e.get("출처") or "").strip()
        if re.fullmatch(r"M1-\d{2,4}", src_in):
            key += "/" + "-".join(re.sub(r"[^A-Za-z0-9]+", "-", x).strip("-")
                                  for x in (src_in, e.get("신분") or "", e.get("역할") or "") if x)
        if e.get("반영_요소"):
            key += "/" + {"측면1": "layout", "측면2": "action"}.get(e["반영_요소"], "aspect")
        seen_st[key] = seen_st.get(key, 0) + 1
        st = ID[key if seen_st[key] == 1 else f"{key}/{seen_st[key]}"]
        g.add((st, RDF.type, TRIC.Statement))
        if e.get("_stmt") not in (None, ""):
            st_of[int(e["_stmt"])] = st
            if e.get("다른_짝") not in (None, ""):
                pairs.append((int(e["_stmt"]), int(e["다른_짝"])))
                if e.get("판정") and e["판정"] != PAIRED:
                    g.add((st, TRIC.judgement, Literal(PAIRED)))
        if e.get("_woven") and e.get("_from") is not None:
            woven_of.append((e, st))
        if e.get("_second"):
            g.add((st, TRIC.secondReview, Literal(e["_second"])))
        for x in e.get("_expert") or ():
            g.add((st, TRIC.expertReview, Literal(x, lang="ko")))
        if e["relation"] == "ekc:depicts":
            g.add((st, RDF.type, TRIC.ReviewItem))
        g.add((st, TRIC.subject, s))
        g.add((st, TRIC.predicate, rel))
        g.add((st, TRIC.object, t))
        for sc in sorted(set(in_scene.get(i, ()))):
            g.add((st, TRIC.inScene, node_uri(sc)))
        for ev in filter(None, (e.get("근거") or "").split(";")):
            g.add((st, TRIC.evidence, Literal(ev)))
            g.add((st, TRIC.evidenceDb, Literal(SRC_DB.get(src_db_of(ev), src_db_of(ev)))))
        for ev in filter(None, (e.get("참고") or "").split(";")):
            g.add((st, DCTERMS.references, Literal(ev)))
        if e.get("일부만") == "예":
            g.add((st, TRIC.partOnly, Literal(True)))
        for img in filter(None, (e.get("근거_이미지") or "").split(";")):
            g.add((st, TRIC.evidenceImage, node_uri(img.strip())))
        for col, prop in [("관찰", TRIC.observation), ("근거_등급", TRIC.evidenceGrade), ("판정", TRIC.judgement),
                          ("원문_날짜", TRIC.originalDate), ("반영_요소", TRIC.aspect),
                          ("검증", TRIC.verification), ("시기", TRIC.period), ("근거_상태", TRIC.evidenceStatus),
                          ("층", TRIC.layer), ("선택", TRIC.choice), ("그림_주제", TRIC.paintingSubject),
                          ("관계_설명", TRIC.relationNote)]:
            if e.get(col):
                g.add((st, prop, Literal(e[col])))
        for col, prop in [("누락", TRIC.missing), ("색", TRIC.color), ("출처", TRIC.sourceInput)]:
            for m in filter(None, (e.get(col) or "").split(";")):
                g.add((st, prop, Literal(m.strip())))
        for col, prop in [("입은_사람", TRIC.wornBy), ("속한_것", TRIC.partOfInScene), ("신분", TRIC.statusInEvent),
                          ("역할", TRIC.roleInEvent)]:
            for m in filter(None, (e.get(col) or "").split(";")):
                m = m.strip()
                g.add((st, prop, node_uri(m) if re.fullmatch(r"[A-Z]\d{2,}", m) else Literal(m)))

    for a, b in pairs:
        if a in st_of and b in st_of:
            g.add((st_of[a], TRIC.pairedWith, st_of[b]))

    for r in sources or []:
        if r.get("_expert"):
            u = source_uri(r["키"])
            g.add((u, TRIC.sourceKey, Literal(r["키"])))
            if r.get("이름"):
                g.add((u, RDFS.label, Literal(r["이름"], lang="ko")))
            for x in r["_expert"]:
                g.add((u, TRIC.expertReview, Literal(x, lang="ko")))

    woven = [(e["source"], int(e["_from"]), u) for e, u in woven_of if int(e["_from"]) in st_of]
    if woven:
        g.add((TRIC.wovenFrom, RDF.type, OWL.ObjectProperty))
        g.add((TRIC.wovenFrom, RDFS.range, TRIC.Statement))
        g.add((TRIC.wovenFrom, RDFS.label, Literal("엮은 진술", lang="ko")))
        g.add((TRIC.wovenFrom, RDFS.comment,
               Literal("진술을 엮어 만든 씬이 어느 진술을 엮었는지. 씬 노드에서는 엮은 진술 모두로, 그 씬이 그리는 줄(tric:Statement)에서는 그 줄이 나온 진술로 이음.", lang="ko")))
        for sc, n, u in woven:
            g.add((u, TRIC.wovenFrom, st_of[n]))
            g.add((node_uri(sc), TRIC.wovenFrom, st_of[n]))

    parts_ = [r for r in (sources or []) if r.get("위_자료")]
    rules_ = [r for r in (sources or []) if r.get("종류_덧붙임")]
    titles = {r.get("키"): r.get("이름", "") for r in (sources or [])}

    def prop_note(prop: URIRef, label: str, note: str) -> None:
        g.add((prop, RDF.type, OWL.DatatypeProperty))
        g.add((prop, RDFS.label, Literal(label, lang="ko")))
        g.add((prop, RDFS.comment, Literal(note, lang="ko")))

    def source_node(k: str) -> URIRef:
        u = source_uri(k)
        g.add((u, TRIC.sourceKey, Literal(k)))
        if titles.get(k):
            g.add((u, RDFS.label, Literal(titles[k], lang="ko")))
        return u
    if parts_ or rules_:
        prop_note(TRIC.sourceKey, "근거목록 키",
                  "근거목록 키. 문장 노드의 tric:evidence 값과 같은 글이라 그 글로 이음. 구절과 그 위 자료에 둠")
    if rules_:
        prop_note(TRIC.kindNote, "종류 덧붙임",
                  "자료의 종류에 덧붙이는 값.")
        for r in rules_:
            g.add((source_node(r["키"]), TRIC.kindNote, Literal(r["종류_덧붙임"])))
    if parts_:
        prop_note(TRIC.passageRange, "구절의 범위",
                  "구절(근거 자료 안의 한 대목)의 범위: 시작 면과 그 면의 첫 글자 ~ 끝 면과 그 면의 끝 글자. 사람이 읽는 글임")
        g.add((TRIC.originalDate, RDFS.comment,
               Literal("사료에 적힌 날짜 글 그대로. 구절에 달면 그 구절의 날짜 글", lang="ko")))
        for r in parts_:
            pu, wu = source_node(r["키"]), source_node(r["위_자료"])
            g.add((pu, DCTERMS.isPartOf, wu))
            if r.get("범위"):
                g.add((pu, TRIC.passageRange, Literal(r["범위"])))
            if r.get("원문_날짜"):
                g.add((pu, TRIC.originalDate, Literal(r["원문_날짜"])))
            if r.get("시기"):
                g.add((pu, TRIC.period, Literal(r["시기"])))

    for sid, r in (cells or {}).items():
        su = node_uri(sid)
        for c, st in (r.get("칸_자세히") or {}).items():
            cu = URIRef(f"{su}/cell/{urllib.parse.quote(c)}")
            g.add((su, TRIC.cell, cu))
            g.add((cu, TRIC.cellName, Literal(c, lang="ko")))
            g.add((cu, TRIC.cellState, Literal(st.get("상태", ""))))
            g.add((cu, TRIC.cellLabel, Literal((r.get("칸") or {}).get(c, ""))))
            g.add((cu, TRIC.evidenceCount, Literal(int(st.get("근거_수") or 0))))
        if r.get("골든_대상"):
            g.add((su, TRIC.goldenCandidate, Literal(True)))

    dest = Path(path) if path else OUT / "kg.ttl"
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".tmp")
    g.serialize(tmp, format="turtle")
    os.replace(tmp, dest)
    return len(g)
