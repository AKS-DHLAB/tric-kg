"""꾸러미에 넣는 SPARQL 질의와 그 답."""
from __future__ import annotations

import csv
import io
from pathlib import Path

from rdflib import Graph

from .rdf import SPARQL_PREFIXES

QUERIES: dict[str, tuple[str, str]] = {
    "등급별-진술-수": ("층과 등급마다의 진술 수", """
SELECT ?층 ?등급 (COUNT(?st) AS ?진술_수) WHERE {
  ?st a tric:Statement .
  OPTIONAL { ?st tric:layer ?층 }
  OPTIONAL { ?st tric:evidenceGrade ?g }
  BIND(COALESCE(?g, "") AS ?등급)
} GROUP BY ?층 ?등급 ORDER BY ?층 ?등급
"""),
    "근거가-서로-다른-진술": ("판정이 근거가 서로 다름인 진술", """
SELECT ?주어 ?관계 ?목적어 ?판정 ?근거 WHERE {
  ?st a tric:Statement ; tric:judgement ?판정 ; tric:subject ?s ; tric:predicate ?관계 ; tric:object ?o .
  FILTER(STR(?판정) = "근거가 서로 다름")
  ?s tric:id ?주어 . ?o tric:id ?목적어 .
  OPTIONAL { ?st tric:evidence ?근거 }
} ORDER BY ?주어 ?목적어
"""),
    "씬의-칸": ("씬마다 장면칸의 상태와 근거 수", """
SELECT ?씬 ?묘사_출처 ?승인 ?칸 ?상태 ?표시 ?근거_수 WHERE {
  ?sc tric:id ?씬 ; tric:cell ?c .
  ?c tric:cellName ?칸 ; tric:cellState ?상태 ; tric:cellLabel ?표시 ; tric:evidenceCount ?근거_수 .
  OPTIONAL { ?sc tric:descriptionSource ?묘사_출처 }
  OPTIONAL { ?sc tric:approval ?승인 }
} ORDER BY ?씬 ?칸
"""),
}


def text(name: str) -> str:
    what, body = QUERIES[name]
    return f"# {what}\n{SPARQL_PREFIXES}\n{body.strip()}\n"


def answer(g: Graph, name: str) -> str:
    res = g.query(text(name))
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow([str(v) for v in res.vars])
    for row in res:
        w.writerow(["" if x is None else str(x) for x in row])
    return "﻿" + buf.getvalue()


def run(ttl: Path) -> list[tuple[str, bytes]]:
    if not ttl.exists():
        return []
    g = Graph()
    g.parse(ttl, format="turtle")
    out: list[tuple[str, bytes]] = []
    for name in QUERIES:
        out.append((f"물음/{name}.rq", text(name).encode("utf-8")))
        out.append((f"물음/{name}.csv", answer(g, name).encode("utf-8")))
    return out
