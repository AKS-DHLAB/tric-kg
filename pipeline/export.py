"""저장에서 그래프 파일(표와 RDF)을 뽑는다."""
from __future__ import annotations

import csv
import io
import json
import os
import threading
import time
import zipfile
from pathlib import Path

from . import acts, golden, goldset, rdf
from . import second as SECOND
from .common import OUT, now
from .store import Store, get
from .view import EDGE_COLS, NODE_COLS, build

SRC_COLS = goldset.SRC_COLS


def _csv(cols: list[str], rows: list[dict]) -> str:
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=cols, extrasaction="ignore", lineterminator="\n")
    w.writeheader()
    for r in rows:
        w.writerow({c: r.get(c, "") for c in cols})
    return "﻿" + buf.getvalue()


def _write(p: Path, text: str) -> None:
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, p)


def run(st: Store | None = None) -> dict:
    st = st or get()
    rev0 = st.rev()
    v = build(st)
    OUT.mkdir(parents=True, exist_ok=True)
    nodes = [{c: n.get(c, "") for c in NODE_COLS} for n in v["nodes"].values()]
    edges = [{c: e.get(c, "") for c in EDGE_COLS} for e in v["edges"]]
    used: dict[str, int] = {}
    for e in edges:
        for k in [x for x in (e.get("근거") or "").split(";") + (e.get("참고") or "").split(";") if x]:
            used[k] = used.get(k, 0) + 1
    srows = goldset.source_rows(st, used)
    rep = v["report"]
    _write(OUT / "nodes.csv", _csv(NODE_COLS, nodes))
    _write(OUT / "edges.csv", _csv(EDGE_COLS, edges))
    _write(OUT / "sources.csv", _csv(SRC_COLS, srows))
    _write(OUT / "golden.json", json.dumps(rep, ensure_ascii=False, indent=1))
    cells = [{"씬": sid, "승인": r["승인"], **r["칸"], "노드": r["부품"]["노드"], "관계": r["부품"]["관계"],
              "못 채운 조건": " / ".join(golden.unmet(r))} for sid, r in sorted(rep["scenes"].items())]
    _write(OUT / "scene_cells.csv", _csv(["씬", "승인", *golden.CELLS, "노드", "관계", "못 채운 조건"], cells))
    per_cut = {}
    for sid, s in v["scenes"].items():
        code = v["code_of"][sid]
        per_cut[code] = {"cut": sid, "nodes": set(), "edges": {i for i, e in enumerate(v["edges"]) if e.get("출처") == code}}
    sec = SECOND.state_map(st, v)
    marks = acts.expert_marks(st.q)
    xids = {r["node"]: r["id"] for r in st.q("SELECT id, node FROM exemplar")}
    for n in nodes:
        n["_expert"] = goldset.node_expert(marks, n["id"], xids.get(n["id"], ""))
    goldset.mark_sources(marks, srows)
    rdf_edges = [{**r, **{k: e[k] for k in ("_stmt", "다른_짝", "_woven", "_from") if e.get(k) is not None}, "_second": sec.get(f"stmt:{e.get('_stmt')}", ""),
                  "_expert": acts.expert_whys(marks, f"stmt:{e.get('_stmt')}")}
                 for r, e in zip(edges, v["edges"])]
    n_triples = rdf.build(nodes, rdf_edges, per_cut, cells=rep["scenes"], sources=srows)
    gs = goldset.write(st, v, OUT)
    at = now()
    readme = (f"# TRIC 지식그래프 꾸러미\n\n만든 때: {at}\n\n- nodes.csv · edges.csv: 노드와 관계(진술)\n"
              "- sources.csv: 근거목록(쓰인 근거만)\n- scene_cells.csv: 씬마다 장면칸과 받아들임 조건\n"
              "- kg.ttl: RDF(Turtle)\n- golden/: 골든 셋(승인된 씬에서 닿는 것 가운데 사람이 정한 것만, golden/README.md)\n")
    with zipfile.ZipFile(OUT / "tric-kg.zip.tmp", "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("README.md", readme)
        for name in ("nodes.csv", "edges.csv", "sources.csv", "scene_cells.csv", "kg.ttl", "golden.json"):
            z.write(OUT / name, name)
        for name, b in gs["golden"]["files"].items():
            z.writestr("golden/" + name, b)
    os.replace(OUT / "tric-kg.zip.tmp", OUT / "tric-kg.zip")
    with st.tx(bump=False) as c:
        c.execute("INSERT OR REPLACE INTO meta(k, v) VALUES('exported_rev', ?)", (str(rev0),))
    return {"노드": len(nodes), "관계": len(edges), "트리플": n_triples, "근거": len(srows),
            "골든 셋 씬": sum(1 for r in rep["scenes"].values() if r["승인"] == golden.OK and not r["자리"]),
            "골든 셋": {k: x for k, x in gs["golden"].items() if k != "files"},
            "중간본": {k: x for k, x in gs["interim"].items() if k != "files"}}


class Exporter:

    def __init__(self, st: Store, delay: float = 2.0):
        self.st, self.delay = st, delay
        self._ev = threading.Event()
        self.last_error = ""
        self.last_at = ""
        threading.Thread(target=self._loop, daemon=True).start()

    def poke(self) -> None:
        self._ev.set()

    def dirty(self) -> bool:
        return str(self.st.rev()) != self.st.meta("exported_rev", "")

    def _loop(self) -> None:
        while True:
            self._ev.wait(timeout=30)
            self._ev.clear()
            time.sleep(self.delay)
            if not self.dirty():
                continue
            try:
                run(self.st)
                self.last_error, self.last_at = "", now()
            except Exception as ex:
                import traceback
                traceback.print_exc()
                self.last_error = f"{type(ex).__name__}: {ex}"


def main(argv: list[str]) -> int:
    print(json.dumps(run(), ensure_ascii=False))
    return 0
