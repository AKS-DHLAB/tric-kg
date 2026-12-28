"""노드와 관계의 표가 스키마에 맞는지 보는 스크립트."""
import csv
REL = {"dcterms:hasPart","edm:isNextInSequence","dcterms:type","ekc:participatesIn","ekc:administrates",
       "ekc:wears","edm:isRelatedTo","ekc:isUsedIn","ekc:goesWith","edm:happenedAt","ekc:documents",
       "ekc:depicts","ekc:mentions","edm:currentLocation","owl:sameAs"}
nodes = {r["id"]: r for r in csv.DictReader(open("nodes.csv", encoding="utf-8-sig"))}
edges = list(csv.DictReader(open("edges.csv", encoding="utf-8-sig")))
parts = {(e["source"], e["target"]) for e in edges if e["relation"] == "dcterms:hasPart"}
err = []
for i, e in enumerate(edges, 2):
    s, r, t = e["source"], e["relation"], e["target"]
    if s not in nodes or t not in nodes: err.append(f"{i}: 없는 노드 {s}→{t}")
    if r not in REL: err.append(f"{i}: 허용되지 않은 관계 {r}")
    if r == "ekc:depicts":
        if nodes.get(s, {}).get("subclass") == "이미지": err.append(f"{i}: 이미지에서 depicts")
        for img in filter(None, e["근거_이미지"].split(";")):
            if (s, img) not in parts: err.append(f"{i}: {img}는 {s}의 이미지가 아님")
for n in nodes.values():
    if n["subclass"] == "이미지" and not n["timecode"]: err.append(f"{n['id']}: timecode 없음")
print("\n".join(err) or "OK")
