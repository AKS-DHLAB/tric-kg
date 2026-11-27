"""nodes.csv · edges.csv를 RDF(Turtle)로 옮긴다. 원본은 CSV이고 RDF는 거기서 만든다(설계 명세 5절).

- 관계 이름은 표준 어휘의 접두어 꼴 그대로(dcterms:hasPart, ekc:depicts ...).
- 바탕 어휘는 EKC 2025 [v2025.1.17](v0.10.0, D-0020): ekc: = http://dh.aks.ac.kr/ontologies/ekc#. 그래프 머리(id 노드)에
  dcterms:conformsTo로 EKC 판 IRI와 스키마 판을 단다. EKC 파일은 불러오지 않는다(owl:imports 없음).
- 노드의 타입은 둘: 상위 클래스(ekc:Clothing 등, 씬 · 프레임은 TRIC 고유 tric:Scene · tric:Frame)와, 하위 클래스가 잇는
  EKC 2025 클래스(ekc:복식 · ekc:의례 등, 스키마의 ekc_class). 한국어 이름은 NFC로 둔다(EKC 파일의 글자와 같게).
- 관계 속성(관찰 · 확신도 · 근거_이미지 · 판정 · 검증 ...)은 트리플에 바로 붙지 않으므로, 관계 하나마다
  tric:Statement 노드를 세워 속성을 붙인다. depicts의 것은 tric:ReviewItem(검수 단위)이기도 하다.
  `컷 ekc:depicts 요소` 트리플은 EKC 그대로 따로 둔다. 표준 SPARQL만으로 질의할 수 있다(RDF-star를 쓰지 않음).
- 장면 덩어리(v0.8.3, D-0013): 관계가 어느 장면의 덩어리에 드는지를 `Statement tric:inScene 씬`으로 단다(5단계의 per_cut과 같음,
  data/<id>/05_edges.csv). 여러 장면에 드는 관계는 그 수만큼. 이름 붙은 그래프(TriG)로 나누지 않아 kg.ttl 하나로 질의한다.
- 노드가 참조한 AKS DB의 이름은 주소에서 뽑아 tric:aksDb로 둔다.
- 노드에 이은 근거 그림(v0.6.0, nodes.csv의 그림 칸): 꾸러미에 실물로 든 것은 `노드 foaf:depiction <images/…>`(상대 주소:
  읽는 도구가 이 파일의 자리에 붙여 푼다), 주소만 둔 것은 `노드 tric:imageAt <주소>`. 그림 쪽에 이용 조건(dcterms:rights) ·
  출처 항목(dcterms:source) · 자료 id(tric:sourceInput).
"""
from __future__ import annotations

from rdflib import RDF, RDFS, Graph, Literal, Namespace, URIRef
import os
import re
import unicodedata
import urllib.parse

from rdflib.namespace import DCTERMS, FOAF, OWL, SKOS, XSD

from . import schema as SCHEMA
from .common import OUT, config, now, read_json, DATA
from .s4_evidence import db_name

_BAD_IRI = {c: f"%{ord(c):02X}" for c in ' <>"{}|\\^`'}


def ext_uri(u: str) -> URIRef:
    """바깥 주소를 RDF 주소로. 주소 꼴에 쓸 수 없는 글자(공백 · <>"{}|\\^`)는 %로 바꿔, 주소 하나 때문에 kg.ttl을 못 쓰는 일이 없게."""
    return URIRef("".join(_BAD_IRI.get(c, c) for c in u))


EKC = Namespace(SCHEMA.ekc_info().get("namespace") or "http://dh.aks.ac.kr/ontologies/ekc#")   # EKC 2025(D-0020)
EDM = Namespace("http://www.europeana.eu/schemas/edm/")
# 우리 것의 주소(D-0016): config [server] site가 있으면 그 아래, 비면(원칙) 그 서버 자기 주소 http://localhost:<port> 아래로 짓는다.
# 영구 주소를 두지 않는다(단기 과제이고, 지은 그래프는 내려받아 로컬에서 열고 쓴다). 웹 화면의 링크는 사이트 안 주소라 이 바탕과 상관없다.
# 포트는 TRIC_PORT(tric serve --port가 넣음, 작업의 하위 프로세스도 받음) · config [server] port · 8760의 차례.
DEFAULT_PORT = 8760


def site_port() -> int:
    v = os.environ.get("TRIC_PORT", "")
    if v.isdigit():
        return int(v)
    try:
        return int(config().get("server", {}).get("port") or DEFAULT_PORT)
    except (OSError, ValueError, TypeError):   # 설정 파일이 없거나 꼴이 틀림(TOMLDecodeError는 ValueError)
        return DEFAULT_PORT


def site_set() -> str:
    """config [server] site가 주소 꼴이면 그것(끝의 / 는 뗌), 아니면 빈 글."""
    try:
        v = str(config().get("server", {}).get("site") or "").rstrip("/")
    except (OSError, ValueError):
        v = ""
    return v if re.fullmatch(r"https?://[^\s<>\"{}|\\^`]+", v) else ""


def site_base() -> str:
    """RDF 주소의 바탕: config [server] site, 비거나 주소 꼴이 아니면 http://localhost:<port>."""
    return site_set() or f"http://localhost:{site_port()}"


BASE = site_base()
TRIC = Namespace(BASE + "/vocab#")    # 이 파이프라인의 어휘
ID = Namespace(BASE + "/id/")

PREFIXES = {"ekc": EKC, "edm": EDM, "dcterms": DCTERMS, "owl": OWL, "tric": TRIC, "id": ID, "rdf": RDF, "rdfs": RDFS,
            "xsd": XSD, "skos": SKOS, "foaf": FOAF}

SPARQL_PREFIXES = "\n".join(f"PREFIX {k}: <{v}>" for k, v in PREFIXES.items())


def rel_uri(rel: str) -> URIRef:
    """접두어 꼴 이름(ekc:depicts · ekc:의례 · tric:Scene)을 주소로. 한국어 이름은 NFC로(NFD면 다른 주소가 된다)."""
    p, local = rel.split(":", 1)
    return URIRef(str(PREFIXES[p]) + unicodedata.normalize("NFC", local))


def node_uri(nid: str) -> URIRef:
    return ID[nid]


def build(nodes: list[dict], edges: list[dict], per_cut: dict, pictures: dict[str, dict] | None = None) -> int:
    """pictures: 그림 칸의 값 -> 그 그림의 정보(pipeline/images.by_ref). 없으면 그림 쪽의 이용 조건 · 출처를 달지 않는다."""
    g = Graph()
    for k, v in PREFIXES.items():
        g.bind(k, v)
    info = SCHEMA.ekc_info()
    g.add((URIRef(str(TRIC).rstrip("#")), RDFS.comment,
           Literal("TRIC 지식그래프 파이프라인의 어휘(임시 주소). 노드 속성 · 관계 속성(관계마다 세운 tric:Statement)을 담는다.",
                   lang="ko")))
    for cls, label, note in ((TRIC.Scene, "씬", "한곳에서 끊김 없이 이어지는 한 동작(저작의 부분). EKC 2025에 맞는 클래스가 없어 TRIC 고유로 둔다."),
                             (TRIC.Frame, "프레임", "씬에서 뽑은 정지 이미지 한 장. EKC 2025에 맞는 클래스가 없어 TRIC 고유로 둔다.")):
        g.add((cls, RDF.type, OWL.Class))
        g.add((cls, RDFS.label, Literal(label, lang="ko")))
        g.add((cls, RDFS.comment, Literal(note, lang="ko")))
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
            # 꾸러미 안의 경로는 조각마다 %로 바꿔 둔다(빈칸 · 한글 파일 이름도 상대 주소가 되게. 풀면 같은 파일)
            img = URIRef(urllib.parse.quote(ref, safe="/")) if inside else ext_uri(ref)
            g.add((u, FOAF.depiction if inside else TRIC.imageAt, img))
            x = (pictures or {}).get(ref)
            if x:
                if inside or ref == x.get("url"):  # 주소만이고 그림 주소가 없어 항목 쪽을 가리키면 그림이 아니다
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

    in_scene: dict[int, list[str]] = {}  # 관계 차례 -> 그 관계가 드는 장면(씬 노드 id)
    for pc in per_cut.values():
        if pc.get("cut"):
            for k in pc.get("edges") or ():
                in_scene.setdefault(k, []).append(pc["cut"])
    seen_st: dict[str, int] = {}
    for i, e in enumerate(edges):
        s, t, rel = node_uri(e["source"]), node_uri(e["target"]), rel_uri(e["relation"])
        g.add((s, rel, t))
        key = f"st/{e['source']}/{e['relation'].replace(':', '_')}/{e['target']}"
        # 모범 예시의 줄은 같은 세 짝이 여럿일 수 있다(같은 신분 · 다른 역할의 사람 줄, 반차도 규범과 같은 wears).
        # 주소 끝에 출처 · 신분 · 역할을 붙여, 칸이 섞이지 않고 앞 줄을 지우거나 고쳐도 주소가 다른 문장으로 옮겨 가지 않게 한다
        src_in = (e.get("출처") or "").strip()
        if re.fullmatch(r"M1-\d{2,4}", src_in):
            key += "/" + "-".join(re.sub(r"[^A-Za-z0-9]+", "-", x).strip("-")
                                  for x in (src_in, e.get("신분") or "", e.get("역할") or "") if x)
        seen_st[key] = seen_st.get(key, 0) + 1
        st = ID[key if seen_st[key] == 1 else f"{key}/{seen_st[key]}"]  # 그래도 겹치면(없어야 함) 차례 번호
        g.add((st, RDF.type, TRIC.Statement))
        if e["relation"] == "ekc:depicts":
            g.add((st, RDF.type, TRIC.ReviewItem))
        g.add((st, TRIC.subject, s))
        g.add((st, TRIC.predicate, rel))
        g.add((st, TRIC.object, t))
        for sc in sorted(set(in_scene.get(i, ()))):
            g.add((st, TRIC.inScene, node_uri(sc)))
        for ev in filter(None, (e.get("근거") or "").split(";")):
            if ev.startswith("http"):
                g.add((st, TRIC.evidence, ext_uri(ev)))
                g.add((st, TRIC.evidenceDb, Literal(db_name(ev))))
            elif re.fullmatch(r"[A-Za-z0-9-]{1,40}", ev):
                g.add((st, TRIC.evidenceNode, node_uri(ev)))   # 노드 id · 입력 id
            else:
                g.add((st, TRIC.evidenceText, Literal(ev)))    # 덤프 레코드 등(예: 덤프15049061/S055W001)
        for img in filter(None, (e.get("근거_이미지") or "").split(";")):
            g.add((st, TRIC.evidenceImage, node_uri(img.strip())))
        for col, prop in [("관찰", TRIC.observation), ("확신도", TRIC.confidence), ("판정", TRIC.judgement),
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

    OUT.mkdir(parents=True, exist_ok=True)
    # 다 쓴 뒤 바꿔 끼운다(쓰는 도중에 SPARQL이 반쯤 쓰인 파일을 읽지 않게)
    tmp = OUT / "kg.ttl.tmp"
    g.serialize(tmp, format="turtle")
    os.replace(tmp, OUT / "kg.ttl")
    return len(g)
