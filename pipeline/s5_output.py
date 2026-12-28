"""분석 5단계: 점검과 출력."""
from __future__ import annotations

import shutil
import sys

from . import accept, checks, edtf, exemplar, golden, grade, images, names, nodes as NODES, pull, rdf, reviews
from . import schema as SCHEMA
from . import sources as SOURCES
from .common import DATA, EDGE_COLS, NODE_COLS, OUT, now, read_json, registry, source_meta, write_csv, write_json
from .s4_evidence import attach_db

GRAPH_FORMAT = 7


def add_shared(per_cut: dict, edges: list[dict]) -> None:
    shared = sorted(set().union(*((per_cut.get(b) or {}).get("edges", set()) for b in ("_등록부", "_모범 예시"))))
    for pc in per_cut.values():
        if pc.get("cut"):
            pc["edges"].update(k for k in shared if edges[k]["source"] in pc["nodes"] and edges[k]["target"] in pc["nodes"])


def _scene_dirs() -> list[str]:
    ids = []
    for p in sorted(DATA.glob("*/03_match.json")):
        ids.append(p.parent.name)
    return ids


def source_url(c: dict) -> str:
    src = (c or {}).get("source") or {}
    if src.get("url") and (src.get("checked") or {}).get("opened") and attach_db(src["url"]):
        return src["url"]
    return ""


def human_defaults(cons: dict, evid: dict[str, dict]) -> set[str]:
    return {nid for nid, c in cons.items() if source_url(c)}


def machine_defaults(cons: dict, evid: dict[str, dict]) -> dict[str, str]:
    out = {nid: (ev.get("aks_url") or "") for nid, ev in evid.items()}
    for nid, c in cons.items():
        u = source_url(c)
        if u:
            out[nid] = u
    return out


def _node_row(c: dict, ev: dict) -> dict:
    note = []
    if source_url(c):
        ev = {**ev, "aks_url": source_url(c)}
    if c.get("period_basis"):
        note.append(f"사용 시기 근거: {c['period_basis']}")
    if c.get("seed_note"):
        note.append(c["seed_note"])
    if c.get("basis") == "사람 칸":
        note.append("사람 칸에서(LLM이 고르지 않음)")
    if c.get("status_note"):
        note.append(names.note(c["status_note"]))
    if ev.get("texts") and not ev.get("aks_url"):
        note.append("근거: " + "; ".join(f"{t['db']} 「{t['title']}」 본문" for t in ev["texts"]) + "(글 근거 후보)")
    pr = c.get("proposal") or {}
    terms = "; ".join(f"{t.get('term')}({t.get('found', 0)})" for t in pr.get("search_terms", []))
    return {"id": c["id"], "class": c["class"], "subclass": c["subclass"], "name": c["name"],
            "hanja": c.get("hanja", ""), "period": c.get("period", ""), "timecode": "",
            "aks_url": ev.get("aks_url", ""), "상태": c.get("status", "제안"),
            "근거_상태": (c.get("evidence_status", "자동 후보") if ev.get("aks_url") else ""),
            "다른_이름": ";".join(c.get("aliases", [])),
            "제안_까닭": pr.get("reason", "") or (names.note(c.get("status_note", "")) if c.get("status", "제안") == "제안" else ""),
            "제안_범주": pr.get("category", ""), "찾은_낱말": terms,
            "그림": images.cell(c) if c.get("images") and c.get("status") != "그만 씀" else "",
            "note": " · ".join(note)}


def assemble(review_state: "reviews.State | None" = None) -> dict:
    cons = registry()["concepts"]
    nodes: dict[str, dict] = {}
    edges: list[dict] = []
    edge_keys: dict[tuple, int] = {}
    per_cut: dict[str, dict] = {}
    evid_all: dict[str, dict] = {}
    human_checks = []

    merged, gone = accept.merged_map(cons), accept.dropped(cons)
    moved: set[str] = set()
    st = review_state if review_state is not None else reviews.Reviews().state(merged)
    replaced: list[int] = []

    def mp(nid: str) -> str:
        if nid in merged:
            moved.add(nid)
            return merged[nid]
        return nid

    def mp_ids(v: str) -> str:
        out = []
        for x in filter(None, (s.strip() for s in (v or "").split(";"))):
            x = mp(x)
            if x not in gone and x not in out:
                out.append(x)
        return ";".join(out)

    def add_edge(e: dict, cut: str, key_extra: tuple = ()):
        k = (e["source"], e["relation"], e["target"]) + tuple(key_extra)
        if k in edge_keys:
            row = edges[edge_keys[k]]
            for col in ("출처", "근거_이미지", "색", "입은_사람", "누락"):
                cur = [x for x in (row.get(col) or "").split(";") if x]
                for x in (e.get(col) or "").split(";"):
                    if x and x not in cur:
                        cur.append(x)
                row[col] = ";".join(cur)
            if e.get("관찰") and e["관찰"] not in (row.get("관찰") or ""):
                row["관찰"] = " / ".join(x for x in (row.get("관찰"), e["관찰"]) if x)
            per_cut[cut]["edges"].add(edge_keys[k])
            return
        edge_keys[k] = len(edges)
        edges.append({c: e.get(c, "") for c in EDGE_COLS})
        per_cut[cut]["edges"].add(edge_keys[k])

    for iid in _scene_dirs():
        d = DATA / iid
        reg = read_json(d / "01_register.json")
        s2 = read_json(d / "02_elements.json") or {"images": []}
        m = read_json(d / "03_match.json")
        if not reg or not reg.get("graph") or m is None or "human_statements" not in m:
            continue
        ev = (read_json(d / "04_evidence.json") or {}).get("nodes", {})
        evid_all.update(ev)
        scene_id = (reg.get("scene") or reg["cut"])["id"]
        per_cut[iid] = {"nodes": set(), "edges": set(), "cut": scene_id}
        img_info = {i.get("index"): i for i in s2.get("images", [])}
        for n in reg["nodes"]:
            n = dict(n)
            if n["subclass"] == "frame":
                idx = next(im["index"] for im in reg["images"] if im["id"] == n["id"])
                info = img_info.get(idx)
                if info:
                    n["name"] = f"{n['timecode']} {info.get('summary', '')}".strip()
                    nr = [x for x in info.get("non_representational", []) if x]
                    n["note"] = ("비재현: " + " · ".join(nr)) if nr else ""
            nodes[n["id"]] = n
            per_cut[iid]["nodes"].add(n["id"])
        for e in reg["edges"]:
            add_edge(e, iid)
        for nid in m.get("node_ids", []):
            if mp(nid) not in gone:
                per_cut[iid]["nodes"].add(mp(nid))
        gone_dep: dict[str, dict] = {}
        for dp in m["depicts"]:
            e = dict(dp)
            e["target"] = mp(dp["target"])
            if e["target"] in gone:
                gone_dep[e["target"]] = {c: e.get(c, "") for c in EDGE_COLS}
                continue
            for col in ("입은_사람", "속한_것"):
                if e.get(col):
                    e[col] = mp_ids(e[col])
            if reg.get("passages") and e.get("근거"):
                e["근거_상태"] = "자동 후보"
            else:
                e["근거"], e["근거_상태"] = "", ""
            add_edge(e, iid)
        for hs in m["human_statements"]:
            e = dict(hs)
            e["source"], e["target"] = mp(e["source"]), mp(e["target"])
            if e["source"] in gone or e["target"] in gone:
                continue
            add_edge(e, iid)
        for _ in range(5):
            more = False
            for ev in st.replacements(iid):
                k_old = edge_keys.get((scene_id, reviews.DEPICTS, ev["target"]))
                old = edges[k_old] if k_old is not None else gone_dep.get(ev["target"])
                to = ev["to"]
                if ev["source"] != scene_id or old is None or (scene_id, reviews.DEPICTS, to) in edge_keys \
                        or to in gone or not reviews.target_ok(cons, to):
                    continue
                add_edge(reviews.replaced_edge(old, ev, (cons.get(ev["target"]) or {}).get("name", "")), iid)
                replaced.append(edge_keys[(scene_id, reviews.DEPICTS, to)])
                per_cut[iid]["nodes"].add(to)
                more = True
            if not more:
                break
        if m.get("human_check") and not m["human_check"].get("same"):
            human_checks.append({"input": iid, **m["human_check"]})

    for p in sorted(DATA.glob("*/06_read.json")):
        nm = read_json(p) or {}
        iid = p.parent.name
        per_cut.setdefault(iid, {"nodes": set(), "edges": set(), "cut": ""})
        for r in nm.get("relations", []):
            r = {**r, "source": mp(r["source"]), "target": mp(r["target"])}
            if r["source"] in gone or r["target"] in gone or r["source"] == r["target"]:
                continue
            ss, ts = (cons.get(r["source"]) or {}).get("subclass", ""), (cons.get(r["target"]) or {}).get("subclass", "")
            e = {"source": r["source"], "relation": r["relation"], "target": r["target"], "근거": r.get("근거", ""),
                 "근거_상태": "자동 후보", "검증": r.get("검증", "LLM 초안"), "층": SCHEMA.pair_layer(r["relation"], ss, ts),
                 "선택": "선택지", "출처": iid, "관찰": r.get("quote", ""), "관계_설명": r.get("note", "")}
            add_edge(e, iid)
            per_cut[iid]["nodes"].update({r["source"], r["target"]})
            k = edge_keys.get((e["source"], e["relation"], e["target"]))
            for pc in per_cut.values():
                if pc["cut"] and k is not None and {r["source"], r["target"]} <= pc["nodes"]:
                    pc["edges"].add(k)

    ex_store = exemplar.default()
    ex_nodes, ex_edges = exemplar.graph(ex_store, cons)
    extra_used: set[str] = set()
    for n in ex_nodes:
        nodes[n["id"]] = n
    per_cut.setdefault("_모범 예시", {"nodes": set(), "edges": set(), "cut": ""})
    for e in ex_edges:
        e = {**e, "source": mp(e["source"]), "target": mp(e["target"])}
        if e["source"] in gone or e["target"] in gone:
            continue
        for col in ("신분", "역할"):
            if e.get(col):
                e[col] = mp_ids(e[col])
        add_edge(e, "_모범 예시", ("모범 예시", e.get("출처", ""), e.get("신분", ""), e.get("역할", "")))
        extra_used.update({e["source"], e["target"]})
    ex_node = {m["id"]: m.get("node_id") for m in ex_store.all()}
    evid_all["_등록부의 근거"] = {"candidates": checked_urls(cons)}
    evid_all["_모범 예시의 사료"] = {"candidates": exemplar.source_urls(ex_store)}
    ex_year = {m["id"]: ((m.get("exemplar") or {}).get("when") or {}).get("year", "") for m in ex_store.all()}

    scene_periods: dict[str, str] = {}
    for iid, pc in list(per_cut.items()):
        if not pc.get("cut"):
            continue
        meta = source_meta(iid) or {}
        sc = meta.get("scene") or {}
        links = exemplar.links_of(meta)
        period = (sc.get("period") or "").strip()
        if not period:
            period = next((ex_year.get(x["exemplar"]) for x in links if ex_year.get(x["exemplar"])), "")
        if period:
            scene_periods[pc["cut"]] = period
        for x in links:
            vid = ex_node.get(x["exemplar"])
            if not vid or vid not in nodes:
                continue
            cmp_rows = st.compares_of(iid, x["exemplar"])
            missing = [k for k, v in cmp_rows.items() if v.get("value") == reviews.ABSENT]
            for aspect, row in (("측면1", "layout"), ("측면2", "action")):
                add_edge({"source": pc["cut"], "relation": "tric:reenacts", "target": vid, "반영_요소": aspect,
                          "검증": "입력 메타", "층": "층3", "선택": "선택지", "출처": iid, "시기": period,
                          "누락": ";".join(exemplar.row_names(x["exemplar"], missing, ex_store)) if aspect == "측면1" else "",
                          "판정": (cmp_rows.get(row) or {}).get("value", ""),
                          "관계_설명": x.get("note", "")}, iid, (aspect,))
            pc["nodes"].add(vid)
        roles = (sc.get("known") or {}).get("people_roles") or {}
        if roles:
            for k in pc["edges"]:
                e = edges[k]
                if e["relation"] != "ekc:depicts" or e["source"] != pc["cut"]:
                    continue
                c = cons.get(e["target"]) or {}
                r = roles.get(c.get("name", "")) if c.get("subclass") == "인물" else None
                if isinstance(r, dict):
                    e["신분"], e["역할"] = mp_ids(r.get("status", "")), mp_ids(r.get("role", ""))
                    pc["nodes"].update(x for x in (e["신분"], e["역할"]) if x)

    per_cut.setdefault("_등록부", {"nodes": set(), "edges": set(), "cut": ""})
    for nid, c in cons.items():
        if not NODES.active(c) or nid in gone:
            continue
        for x in c.get("links") or []:
            to = mp(x.get("to", ""))
            if to in gone or to not in cons or not NODES.active(cons[to]):
                continue
            add_edge({"source": nid, "relation": x["rel"], "target": to, "근거": x.get("근거", ""),
                      "근거_상태": "사람 확인" if x.get("검증") == "인간 확인" else ("자동 후보" if x.get("근거") else ""),
                      "검증": x.get("검증", "인간 확인"),
                      "층": SCHEMA.pair_layer(x["rel"], c["subclass"], cons[to]["subclass"]), "선택": "선택지",
                      "관계_설명": x.get("note", "")}, "_등록부")
            extra_used.update({nid, to})
    extra_used.update(nid for nid, c in cons.items() if c.get("made") and NODES.active(c) and nid not in gone)
    per_cut["_등록부"]["nodes"].update(extra_used)
    add_shared(per_cut, edges)

    used_all = set().union(*(pc["nodes"] for pc in per_cut.values())) if per_cut else set()
    for nid in sorted(used_all):
        if nid in nodes or nid not in cons:
            continue
        nodes[nid] = _node_row(cons[nid], evid_all.get(nid) or {})
    for old in sorted(moved):
        new = merged[old]
        if new not in nodes or old in nodes or old not in cons:
            continue
        nodes[old] = _node_row(cons[old], {})
        h = cons[old].get("handled") or {}
        edges.append({**{c: "" for c in EDGE_COLS}, "source": old, "relation": "dcterms:isReplacedBy", "target": new,
                      "검증": "인간 확인", "관계_설명": f"사람이 합침({h.get('by', '')} · {(h.get('at') or '')[:10]})"})
    for k in replaced:
        edges[k]["근거"], edges[k]["근거_상태"] = "", ""
    for sid, pr in scene_periods.items():
        if sid in nodes:
            nodes[sid]["period"] = pr
    scene_input = {pc["cut"]: iid for iid, pc in per_cut.items() if pc["cut"]}
    machine = machine_defaults(cons, evid_all)
    reviews.overlay(nodes, edges, scene_input, machine, st, human=human_defaults(cons, evid_all))
    cat = catalog_for(nodes, cons, ex_store)
    ex_list = [{"xid": m["id"], "node": m.get("node_id"), "genre": (m.get("exemplar") or {}).get("genre", ""),
                "year": ex_year.get(m["id"], ""), "ritual": ((m.get("exemplar") or {}).get("ritual") or {}).get("node", "")}
               for m in ex_store.all()]
    scene_event = scene_event_years(per_cut, ex_node, ex_year)
    finish(nodes, edges, per_cut, cat, ex_list, scene_event, st, scene_input)
    return {"nodes": nodes, "edges": edges, "per_cut": {k: v for k, v in per_cut.items() if not k.startswith("_")},
            "evidence": evid_all, "human_checks": human_checks, "review_state": st, "scene_periods": scene_periods,
            "catalog": cat, "scene_event": scene_event,
            "grade_years": {"scene": scene_event, "exemplar": {x: edtf.normalize(y) for x, y in ex_year.items() if y}}}


def catalog_for(nodes: dict, cons: dict, ex_store) -> SOURCES.Catalog:
    node_url = {nid: (n.get("aks_url") or "") for nid, n in nodes.items()}
    input_url = {}
    for d in sorted(DATA.glob("*/input/meta.json")):
        m = read_json(d) or {}
        u = (m.get("source") or {}).get("url") if isinstance(m.get("source"), dict) else m.get("url")
        if isinstance(u, str) and u.startswith("http"):
            input_url[d.parent.parent.name] = u
    cat = SOURCES.Catalog(node_url=node_url, input_url=input_url)
    cat.sakey_map = {}
    for x in exemplar.source_entries(ex_store):
        k = cat.add_url(x["url"], x["title"], x["given"], x["sakey"]) if x["url"] else None
        if not k:
            k = cat.add_ref(f"사료:{x['sakey']}", x["title"], given=x["given"], sakey=x["sakey"])
        cat.sakey_map[f"사료:{x['sakey']}"] = k
    for r in sorted(DATA.glob("*/01_register.json")):
        reg = read_json(r) or {}
        it = reg.get("item") or {}
        given = {"자료_종류": it.get("level", ""), "시기": edtf.normalize(it.get("period", "")), "기록물": it.get("title", "")}
        for ps in reg.get("passages") or []:
            title = " ".join(x for x in (it.get("title", ""), ps.get("label", "")) if x)
            if ps.get("key") and ":" in ps["key"]:
                cat.add_ref(ps["key"], title, url=ps.get("url", ""), given=given)
            elif ps.get("url"):
                cat.add_url(ps["url"], title, given)
    for nid, n in nodes.items():
        if n.get("aks_url"):
            cat.add_url(n["aks_url"], n.get("name", ""))
    return cat


def scene_event_years(per_cut: dict, ex_node: dict, ex_year: dict) -> dict[str, str]:
    out = {}
    for iid, pc in per_cut.items():
        if not pc.get("cut"):
            continue
        meta = source_meta(iid) or {}
        for x in exemplar.links_of(meta):
            if ex_year.get(x["exemplar"]):
                out[pc["cut"]] = edtf.normalize(ex_year[x["exemplar"]])
                break
        else:
            if meta.get("kind") == "T1" and (meta.get("item") or {}).get("period"):
                out[pc["cut"]] = edtf.normalize(meta["item"]["period"])
    return out


def convert_evidence(cat: SOURCES.Catalog, e: dict) -> None:
    toks = [(cat.sakey_map.get(t, t) if t.startswith("사료:") else t) for t in (e.get("근거") or "").split(";") if t]
    a, r = cat.split(";".join(toks))
    e["근거"] = a
    e["참고"] = ";".join(dict.fromkeys(x for x in (r.split(";") + (e.get("참고") or "").split(";")) if x))


def judgement_evidence(edges: list[dict], scene_links: dict[str, list[str]],
                       aspect_rows: dict[tuple[str, str], list[str]] | None = None) -> None:
    aspect_rows = aspect_rows or {}
    rows: dict[str, dict[str, list[str]]] = {}
    for e in edges:
        x = e.get("출처") or ""
        if not x.startswith("M1-") or grade.pulled(e):
            continue
        for end in (e.get("source"), e.get("target"), *(e.get("신분") or "").split(";"), *(e.get("역할") or "").split(";")):
            if end:
                rows.setdefault(x, {}).setdefault(end, []).extend(k for k in (e.get("근거") or "").split(";") if k)
    for e in edges:
        if e.get("relation") == "tric:reenacts" and not e.get("근거"):
            keys = [k for k in (aspect_rows.get((e.get("target", ""), e.get("반영_요소", ""))) or [])]
            if keys:
                e["근거"], e["근거_상태"] = ";".join(dict.fromkeys(keys)), "자동 후보"
    for e in edges:
        if e.get("relation") != reviews.DEPICTS or e.get("근거"):
            continue
        keys = []
        for x in scene_links.get(e.get("source", ""), []):
            keys += (rows.get(x) or {}).get(e.get("target", ""), [])
        if keys:
            e["근거"] = ";".join(dict.fromkeys(keys))
            e["근거_상태"] = "자동 후보"


def finish(nodes: dict, edges: list[dict], per_cut: dict, cat: SOURCES.Catalog, ex_list: list[dict],
           scene_event: dict[str, str], st, scene_input: dict[str, str]) -> None:
    for n in nodes.values():
        if n.get("period"):
            n["period"] = edtf.normalize(n["period"])
    appr = golden.Approvals().states()
    for iid, pc in per_cut.items():
        sid = pc.get("cut")
        if not sid or sid not in nodes:
            continue
        meta = source_meta(iid) or {}
        sc = meta.get("scene") or {}
        src = golden.description_source(meta.get("kind", ""), meta)
        nodes[sid]["묘사_출처"] = src
        if meta.get("kind") == "T1":
            reg = read_json(DATA / iid / "01_register.json") or {}
            nodes[sid]["묘사"] = "\n\n".join(p.get("body", "") for p in reg.get("passages") or [])[:3000]
        else:
            nodes[sid]["묘사"] = (sc.get("description") or sc.get("text") or "").strip()[:3000]
        nodes[sid]["승인"] = appr.get(sid, golden.WAIT) if src in golden.GOLDEN_KINDS else ""
    for e in edges:
        e["시기"] = edtf.normalize(e.get("시기"))
        convert_evidence(cat, e)
    scene_links: dict[str, list[str]] = {}
    for iid, pc in per_cut.items():
        if pc.get("cut"):
            scene_links[pc["cut"]] = [x["exemplar"] for x in exemplar.links_of(source_meta(iid) or {})]
    aspect_rows = {}
    for m in exemplar.default().all():
        ex = m.get("exemplar") or {}
        for aspect, f in (("측면1", "layout"), ("측면2", "action")):
            row = ex.get(f) or {}
            if row.get("text") and row.get("conf") != "미상" and m.get("node_id"):
                toks = [cat.sakey_map.get(f"사료:{exemplar.sakey(m['id'], b)}", "") for b in row.get("basis") or []]
                aspect_rows[(m["node_id"], aspect)] = [k for k in toks if SOURCES.is_aks_key(k)]
    judgement_evidence(edges, scene_links, aspect_rows)
    more, clash = pull.run(edges, ex_list, cat.info)
    base = len(edges)
    for e in more:
        edges.append({c: e.get(c, "") for c in EDGE_COLS})
    per_cut.setdefault("_모범 예시", {"nodes": set(), "edges": set(), "cut": ""})["edges"].update(range(base, len(edges)))
    clash_rows = {base + i for i in clash}
    ex_year = {x["xid"]: x.get("year", "") for x in ex_list}
    for i, e in enumerate(edges):
        x = e.get("출처") or ""
        if e.get("source") in scene_event and e.get("층") == "층3":
            yr = scene_event[e["source"]]
        elif x in ex_year:
            yr = edtf.normalize(ex_year[x])
        else:
            yr = e.get("시기", "")
        e["근거_등급"] = grade.of(e, cat.info, yr, conflict=i in clash_rows)
        cat.count(e.get("근거"))
        cat.count(e.get("참고"))
    add_shared(per_cut, edges)


def golden_report(a: dict) -> dict:
    scene_meta = {}
    for iid, pc in a["per_cut"].items():
        if pc.get("cut"):
            meta = source_meta(iid) or {}
            scene_meta[pc["cut"]] = (meta.get("kind", ""), meta)
    return golden.report(a["nodes"], a["edges"], a["per_cut"], scene_meta, golden.Approvals().states())


GOLDEN_DIR = "golden"


def golden_files(gold: dict, node_rows: list[dict], edges: list[dict], cat: SOURCES.Catalog) -> None:
    d = OUT / GOLDEN_DIR
    d.mkdir(parents=True, exist_ok=True)
    keep_n = set(gold["golden"]["nodes"])
    rows_e = [{**edges[i], "참고": ""} for i in gold["golden"]["edges"]]
    write_csv(d / "nodes.csv", NODE_COLS, [n for n in node_rows if n["id"] in keep_n])
    write_csv(d / "edges.csv", EDGE_COLS, rows_e)
    used = {k for e in rows_e for k in (e.get("근거") or "").split(";") if k}
    write_csv(d / "sources.csv", SOURCES.COLS, [r for r in cat.rows() if r["키"] in used])
    scenes = {sid: r for sid, r in gold["scenes"].items() if r["골든_대상"] and r["승인"] == golden.OK}
    write_csv(d / "scene_cells.csv", ["씬", "자료", "묘사_출처", *golden.CELLS, "노드", "관계"],
              [{"씬": sid, "자료": r["input"], "묘사_출처": r["묘사_출처"], **r["칸"], "노드": r["부품"]["노드"],
                "관계": r["부품"]["관계"]} for sid, r in sorted(scenes.items())])


def opened_evidence(a: dict) -> dict:
    evid = dict(a["evidence"])
    verified = [u for p in sorted(DATA.glob("*/04_verify.json")) for u in (read_json(p) or {}).get("urls", [])]
    evid["_근거 입력 주소"] = {"candidates": [{"url": u["url"], "opened": bool(u.get("opened"))} for u in verified if u.get("url")]}
    st = a["review_state"]
    evid["_사람이 붙인 근거"] = {"candidates": [{"url": x["url"], "opened": True} for nid in st.attached for x in st.attachments(nid)]}
    return evid


def checked_urls(cons: dict) -> list[dict]:
    out = []
    for c in cons.values():
        src = c.get("source") or {}
        if src.get("url") and src.get("checked"):
            out.append({"url": src["url"], "opened": bool(src["checked"].get("opened"))})
        for x in c.get("links") or []:
            if (x.get("근거") or "").startswith("http") and "열어 봄" in x:
                out.append({"url": x["근거"], "opened": bool(x["열어 봄"])})
    return out


def run(iid: str | None = None) -> dict:
    from . import common, migrate_ekc2025
    if OUT == common.OUT:
        for line in migrate_ekc2025.ensure(by="5단계"):
            print(f"[EKC 2025 옮기기] {line}")
    a = assemble()
    nodes, edges = a["nodes"], a["edges"]
    order = {"W": 0, "R": 1, "S": 2, "B": 3, "F": 4, "M": 5, "L": 6, "A": 7, "D": 8, "P": 9, "G": 10, "V": 11, "X": 12}
    node_rows = sorted(nodes.values(), key=lambda n: (order.get(n["id"][0], 99), n["id"]))
    write_csv(OUT / "nodes.csv", NODE_COLS, node_rows)
    write_csv(OUT / "edges.csv", EDGE_COLS, edges)
    write_csv(OUT / "sources.csv", SOURCES.COLS, a["catalog"].rows())
    write_json(OUT / "grade_years.json", a["grade_years"])
    gold = golden_report(a)
    write_json(OUT / "golden.json", gold)
    write_csv(OUT / "scene_cells.csv", ["씬", "자료", "묘사_출처", "승인", *golden.CELLS, "노드", "관계", "못 채운 조건"],
              [{"씬": sid, "자료": r["input"], "묘사_출처": r["묘사_출처"], "승인": r["승인"], **r["칸"],
                "노드": r["부품"]["노드"], "관계": r["부품"]["관계"], "못 채운 조건": " / ".join(golden.unmet(r))}
               for sid, r in sorted(gold["scenes"].items())])
    golden_files(gold, node_rows, edges, a["catalog"])
    for cid, pc in a["per_cut"].items():
        d = DATA / cid
        if not (d / "03_match.json").exists():
            continue
        write_csv(d / "05_nodes.csv", NODE_COLS, [n for n in node_rows if n["id"] in pc["nodes"]])
        write_csv(d / "05_edges.csv", EDGE_COLS, [edges[i] for i in sorted(pc["edges"])])
    shutil.copy2(SCHEMA.SCHEMA_FILE, OUT / "schema.json")
    for old in ("provisional.csv",):
        if (OUT / old).exists():
            (OUT / old).unlink()
    notices = exemplar.alerts(node_rows, edges, a["scene_periods"])
    notices.append(("골든 셋 후보의 받아들임 조건",
                    [f"{sid}: {' / '.join(golden.unmet(r))}" for sid, r in sorted(gold["scenes"].items())
                     if r["골든_대상"] and golden.unmet(r)]))
    extra = checks.run(node_rows, edges, opened_evidence(a), a["human_checks"], notices)
    report = {"at": now(), "schema_version": SCHEMA.version(), "graph_format": GRAPH_FORMAT, **extra}
    write_json(OUT / "check.json", report)
    lines = [f"점검 {report['at']} · 스키마 판 {report['schema_version']}", ""]
    for c in extra["checks"]:
        lines.append(f"- [{'통과' if c['ok'] else ('오류' if c['blocking'] else '알림')}] {c['name']}: {c['summary']}")
        for x in c.get("errors", [])[:50]:
            lines.append(f"    {x}")
    (OUT / "check.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    n_triples = rdf.build(node_rows, edges, a["per_cut"], images.by_ref(registry()["concepts"]), cells=gold["scenes"])
    from . import package
    package.build()
    ok_all = all(c["ok"] for c in extra["checks"] if c.get("blocking", True))
    n_prop = sum(1 for n in node_rows if n.get("상태") == "제안")
    print(f"[5 점검 · 출력] 노드 {len(node_rows)}(제안 {n_prop}) · 관계 {len(edges)} · RDF 트리플 {n_triples} · "
          f"점검 {'통과' if ok_all else '오류 있음(out/check.txt)'}")
    report["ok"] = ok_all
    return report


if __name__ == "__main__":
    sys.exit(0 if run(sys.argv[1] if len(sys.argv) > 1 else None)["ok"] else 2)
