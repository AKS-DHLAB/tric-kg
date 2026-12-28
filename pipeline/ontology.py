"""ontology.ttl(OWL)을 짓는다."""
from __future__ import annotations

import json

from rdflib import RDF, RDFS, BNode, Graph, Literal, Namespace, URIRef
from rdflib.namespace import DCTERMS, OWL, SKOS, XSD

from . import schema as SCHEMA
from .common import josa
from .rdf import PREFIXES, TRIC, rel_uri

TEXT_FILE = SCHEMA.ROOT / "schema" / "온톨로지.json"
DCAM = Namespace("http://purl.org/dc/dcam/")
EKC_DOC = "http://dh.aks.ac.kr/ontologies/ekc"
DEFINED = {"ekc": EKC_DOC, "edm": "http://www.europeana.eu/schemas/edm/", "dcterms": "http://purl.org/dc/terms/"}
DEFINED_BY = {"edm:isNextInSequenceTo": EKC_DOC}
USE = "TRIC에서의 쓰임: "
OWN = "TRIC에서 정한 {}이고 정의도 TRIC에서 적음."
RANGE = {"수": XSD.integer, "참거짓": XSD.boolean}


def texts() -> dict:
    return json.loads(TEXT_FILE.read_text(encoding="utf-8"))


def active_pairs(rel: str) -> list[tuple[list[str], list[str]]]:
    order = list(SCHEMA.subclasses())
    return [tuple(sorted(SCHEMA._expand(p[x]), key=order.index) for x in ("from", "to"))
            for p in SCHEMA.relations()[rel].get("pairs", []) if p.get("status", "active") == "active"]


def _side(keys: list[str]) -> str:
    out = [SCHEMA.display_name(k) for k in SCHEMA.subclasses() if k not in keys]
    if not out:
        return "모든 범주"
    return josa(", ".join(out), "을/를") + " 뺀 모든 범주" if len(out) <= 3 else ", ".join(map(SCHEMA.display_name, keys))


def scope_note(rel: str) -> str:
    return "이을 수 있는 짝: " + " ".join(f"{_side(a)}에서 {josa(_side(b), '으로/로')}." for a, b in active_pairs(rel))


def build() -> tuple[bytes, dict]:
    t, subs = texts(), SCHEMA.subclasses()
    g = Graph()
    for k, v in {**PREFIXES, "dcam": DCAM}.items():
        g.bind(k, v)
    n = {"클래스": 0, "관계": 0, "속성": 0}

    onto = URIRef(str(TRIC).rstrip("#"))
    src = {k: URIRef(v["iri"]) for k, v in t["sources"].items()}

    def term(u: URIRef, kind: str, typ: URIRef, label: str, comment: str, doc: str = "") -> URIRef:
        n[kind] += 1
        g.add((u, RDF.type, typ))
        g.add((u, RDFS.label, Literal(label, lang="ko")))
        g.add((u, RDFS.comment, Literal((USE if doc else "") + comment, lang="ko")))
        g.add((u, RDFS.isDefinedBy, URIRef(doc) if doc else onto))
        return u

    def quote(u: URIRef, name: str) -> None:
        q = t["quotes"][name]
        g.add((u, DCTERMS.source, src[q["source"]]))
        for text, lang in q["definition"]:
            g.add((u, SKOS.definition, Literal(text, lang=lang or None)))
        if q["note"]:
            g.add((u, SKOS.editorialNote, Literal(q["note"], lang="ko")))

    def root(u: URIRef, r: dict | None, what: str) -> None:
        if r:
            g.add((u, DCTERMS.source, src[r["source"]]))
        g.add((u, SKOS.editorialNote, Literal(r["note"] if r else OWN.format(what), lang="ko")))

    g.add((onto, RDF.type, OWL.Ontology))
    g.add((onto, RDFS.label, Literal(t["head"]["label"], lang="ko")))
    g.add((onto, RDFS.comment, Literal(t["head"]["comment"], lang="ko")))
    g.add((onto, OWL.versionInfo, Literal(f"스키마 판 {SCHEMA.version()}")))
    g.add((onto, DCTERMS.conformsTo, URIRef(SCHEMA.ekc_info()["version_iri"])))
    for x in t["head"]["notes"]:
        g.add((onto, SKOS.editorialNote, Literal(x, lang="ko")))
    for k, v in t["sources"].items():
        g.add((onto, DCTERMS.source, src[k]))
        g.add((src[k], RDFS.label, Literal(v["label"])))
        g.add((src[k], RDFS.comment, Literal(v["comment"], lang="ko")))
        if v.get("license"):
            g.add((src[k], DCTERMS.license, URIRef(v["license"])))
        if v.get("version_of"):
            g.add((src[k], OWL.versionInfo, Literal(v["label"])))
            g.add((src[k], DCTERMS.isVersionOf, URIRef(v["version_of"])))

    for iri, (label, comment) in t["upper"].items():
        quote(term(rel_uri(iri), "클래스", OWL.Class, label, comment, EKC_DOC), iri)
    for iri, up in {v["ekc_class"]: v["upper"] for v in subs.values() if v.get("ekc_class")}.items():
        u = term(rel_uri(iri), "클래스", OWL.Class, iri.split(":", 1)[1], "EKC 2025의 클래스를 그대로 씀.", EKC_DOC)
        quote(u, iri)
        g.add((u, RDFS.subClassOf, rel_uri(SCHEMA.upper_iri(up))))

    cls = {k: TRIC[t["classes"][k][0]] for k in subs}
    for i, (k, v) in enumerate(subs.items()):
        term(cls[k], "클래스", OWL.Class, SCHEMA.display_name(k), t["classes"][k][1])
        root(cls[k], t["roots"].get(k), "클래스")
        up = "ekc:Record" if k == "scene" else SCHEMA.ekc_class(k) or SCHEMA.upper_iri(v["upper"])
        if rel_uri(up) != cls[k]:
            g.add((cls[k], RDFS.subClassOf, rel_uri(up)))
        r = BNode(f"r{i:03d}")
        g.add((cls[k], OWL.equivalentClass, r))
        g.add((r, RDF.type, OWL.Restriction))
        g.add((r, OWL.onProperty, TRIC.subclass))
        g.add((r, OWL.hasValue, Literal(k)))
    for name, (label, comment, up) in t["records"].items():
        root(term(TRIC[name], "클래스", OWL.Class, label, comment), None, "클래스")
        if up:
            g.add((TRIC[name], RDFS.subClassOf, TRIC[up]))

    for rel in SCHEMA.relations():
        pairs = active_pairs(rel)
        if not pairs or rel == "owl:sameAs":
            continue
        doc = DEFINED_BY.get(rel) or DEFINED.get(rel.split(":", 1)[0], "")
        u = term(rel_uri(rel), "관계", OWL.ObjectProperty, *t["relations"][rel], doc)
        if doc:
            quote(u, rel)
        else:
            root(u, None, "관계")
        g.add((u, SKOS.scopeNote, Literal(scope_note(rel), lang="ko")))
        for prop, side in ((DCAM.domainIncludes, 0), (DCAM.rangeIncludes, 1)):
            keys = {k for p in pairs for k in p[side]}
            if keys != set(subs):
                for k in keys:
                    g.add((u, prop, cls[k]))
    for name, (label, kind, comment) in t["properties"].items():
        u = term(TRIC[name], "속성", OWL.ObjectProperty if kind == "노드" else OWL.DatatypeProperty, label, comment)
        if kind in RANGE:
            g.add((u, RDFS.range, RANGE[kind]))
    top = "".join(f"# {x}".rstrip() + "\n" for x in t["head"]["top"]) + "\n"
    return top.encode("utf-8") + g.serialize(format="turtle", encoding="utf-8"), n
