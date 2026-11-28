"""5단계 점검 · 출력(스크립트): 끝난 씬을 모두 모아 nodes.csv · edges.csv를 쓰고, 점검하고, RDF로 옮긴다.

- out/nodes.csv, out/edges.csv: 스키마 정본(schema/schema.json)의 노드 칸 · Statement 칸. depicts의 판정은 사람 몫이라
  검수 판정 기록(var/reviews/events.jsonl, pipeline/reviews.py)에 있는 것만 채운다(검증 인간 확인 · 인간 수정, 고른 근거).
- data/<id>/05_nodes.csv, 05_edges.csv: 그 씬이 닿는 부분(장면 덩어리, v0.8.3 · D-0013): 그 장면이 말한 관계(관찰 · 사람이 아는 정보 ·
  재현 잇기)와 그 끝 노드, 그리고 장면에 기대지 않는 관계(규범 · 등록부 · 사료 기준) 가운데 두 끝이 모두 그 장면에 드는 것.
  덩어리끼리는 노드를 함께 쓴다. 같은 덩어리가 kg.ttl의 tric:inScene과 꾸러미의 장면별/로 나간다.
- out/check.txt, out/check.json: 스키마를 읽어 만든 점검(설계안 8-2절 스크립트의 점검 포함).
- out/kg.ttl: RDF(Turtle). out/schema.json: 이 결과를 만든 스키마 판의 사본.
- 규범 관계(근거에서 온 것)는 data/<근거 입력 id>/06_norm.json이 있으면 싣는다(결정 70).
- 사람이 처리한 제안 노드(결정 42, pipeline/accept.py): 합친 노드로 가던 관계는 합친 곳으로 옮겨 싣고(같은 씬의 겹친 관계는
  하나로) `합친 노드 dcterms:isReplacedBy 합친 곳`을 남긴다. 버린 노드와 그 노드로 가는 관계는 싣지 않는다.
- 사람이 붙인 AKS 레코드(결정 41)는 판정 기록에 있고, 고른 근거로 겹친다. 점검 "URL 응답"은 그 주소도 열어 본 것으로 안다.
"""
from __future__ import annotations

import shutil
import sys

from . import accept, checks, exemplar, images, names, nodes as NODES, rdf, reviews
from . import schema as SCHEMA
from .common import DATA, EDGE_COLS, NODE_COLS, OUT, now, read_json, registry, source_meta, write_csv, write_json
from .s4_evidence import attach_db

# 그래프 파일의 꼴(out/check.json의 graph_format). 올리면 서버가 처음 뜰 때 5단계를 한 번 다시 짓는다(server/app.py serve)
# 2(v0.8.3): 장면 덩어리에 등록부 · 사료 기준의 관계, kg.ttl의 tric:inScene, 꾸러미의 장면별/
# 3(v0.9.0): RDF 이름의 바탕이 설정 site, 비면 그 서버 자기 주소 http://localhost:<port>(D-0016). 꾸러미 읽어보기의 웹 줄은 site가 있을 때만
# 4(v0.10.0): EKC 2025(D-0020). ekc: 정식 이름공간, 상위 클래스 넷 · 씬 · 프레임(tric:Scene · tric:Frame), 하위 클래스의 EKC 클래스, 관계 이름 넷
# 5(v0.10.1): 스키마 판 6(설명 글에서 내부 기록 번호를 걷음, D-0022) · 노드 비고의 옛 이름을 새 이름으로(B-0038 2번)
# 6(v0.10.2): 스키마 판 7 · 사료 기준의 옛 이름 '모범 예시'를 비고 · 이름표에서 걷음(B-0042) · 기록한 일 · 열린 곳 · 앞 절차 잇기
GRAPH_FORMAT = 6


def add_shared(per_cut: dict, edges: list[dict]) -> None:
    """장면 덩어리(v0.8.3, D-0013): 장면에 기대지 않는 관계(등록부 · 사료 기준)도 두 끝이 모두 그 장면에 들면 그 장면의 것으로 본다
    (규범 관계와 같은 규칙). 노드는 늘리지 않는다. 씬 관찰은 그 장면이 말한 것만 든다(다른 장면의 관찰이 섞이지 않게)."""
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
    """사람이 만든 노드 · 씨앗의 근거 주소: 서버 · 명령이 열어 확인한 AKS 레코드 주소면 그것, 아니면 빈 글(v0.5.0 4.8)."""
    src = (c or {}).get("source") or {}
    if src.get("url") and (src.get("checked") or {}).get("opened") and attach_db(src["url"]):
        return src["url"]
    return ""


def human_defaults(cons: dict, evid: dict[str, dict]) -> set[str]:
    """기본 aks_url이 사람이 만든 노드의 확인한 근거 주소인 노드(reviews.overlay가 근거_상태를 사람 확인으로 둔다)."""
    return {nid for nid, c in cons.items() if source_url(c)}


def machine_defaults(cons: dict, evid: dict[str, dict]) -> dict[str, str]:
    """노드 id -> 사람이 근거를 고르지 않았을 때의 aks_url: 사람이 만든 노드의 확인한 근거 주소(source_url), 없으면 4단계가 고른 것.
    5단계와 서버 화면의 겹침(reviews.overlay)이 같은 값을 쓴다. 근거 주소를 빼면 사람이 만든 노드(근거_상태 사람 확인)의
    주소를 겹침이 '고른 것을 지웠다'로 읽어 지운다(v0.7.0에서 찾음)."""
    out = {nid: (ev.get("aks_url") or "") for nid, ev in evid.items()}
    for nid, c in cons.items():   # 사람이 붙이고 서버가 확인한 근거 주소가 4단계의 자동 후보보다 앞선다
        u = source_url(c)
        if u:
            out[nid] = u
    return out


def _node_row(c: dict, ev: dict) -> dict:
    note = []
    # 사람이 만든 노드 · 씨앗처럼 4단계를 거치지 않은 노드는, 서버 · 명령이 열어 확인한 근거 주소를 aks_url로 싣는다(v0.5.0 4.8)
    if source_url(c):   # 사람이 붙이고 확인한 근거 주소가 4단계의 자동 후보보다 앞선다(v0.7.0)
        ev = {**ev, "aks_url": source_url(c)}
    if c.get("period_basis"):
        note.append(f"사용 시기 근거: {c['period_basis']}")
    if c.get("seed_note"):
        note.append(c["seed_note"])
    if c.get("basis") == "사람 칸":
        note.append("사람 칸에서(LLM이 고르지 않음)")
    if c.get("status_note"):
        note.append(names.note(c["status_note"]))  # 옛 비고도 새 이름으로(B-0038 2번, 저장 값은 그대로)
    if ev.get("texts") and not ev.get("aks_url"):
        note.append("근거: " + "; ".join(f"{t['db']} 「{t['title']}」 본문" for t in ev["texts"]) + "(글 근거 후보)")
    pr = c.get("proposal") or {}
    terms = "; ".join(f"{t.get('term')}({t.get('found', 0)})" for t in pr.get("search_terms", []))
    return {"id": c["id"], "class": c["class"], "subclass": c["subclass"], "name": c["name"],
            "hanja": c.get("hanja", ""), "period": c.get("period", ""), "timecode": "",
            "aks_url": ev.get("aks_url", ""), "상태": c.get("status", "제안"),
            "근거_상태": (c.get("evidence_status", "자동 후보") if ev.get("aks_url") else ""),
            "다른_이름": ";".join(c.get("aliases", [])),
            # 옛 판에서 옮겨 온 제안 노드는 proposal이 없고 status_note에 까닭이 있다
            "제안_까닭": pr.get("reason", "") or (names.note(c.get("status_note", "")) if c.get("status", "제안") == "제안" else ""),
            "제안_범주": pr.get("category", ""), "찾은_낱말": terms,
            "그림": images.cell(c) if c.get("images") and c.get("status") != "그만 씀" else "",  # 합친 노드의 그림은 싣지 않음
            "note": " · ".join(note)}


def assemble(review_state: "reviews.State | None" = None) -> dict:
    """review_state를 주지 않으면 검수 판정 기록(reviews.default_file())을 읽어 겹친다."""
    cons = registry()["concepts"]
    nodes: dict[str, dict] = {}
    edges: list[dict] = []
    edge_keys: dict[tuple, int] = {}
    per_cut: dict[str, dict] = {}
    evid_all: dict[str, dict] = {}
    human_checks = []

    merged, gone = accept.merged_map(cons), accept.dropped(cons)
    moved: set[str] = set()  # 이번 그래프에서 실제로 옮겨 실은 합친 노드
    # 사람의 판정 기록(결정 80): 맞는 노드로 바꾸기(v0.6.0)와 비교 판정의 누락 칸이 쓴다
    st = review_state if review_state is not None else reviews.Reviews().state(merged)
    replaced: list[int] = []  # 바꾸기로 생긴 depicts(근거는 노드 행을 지은 뒤 채운다)

    def mp(nid: str) -> str:
        if nid in merged:
            moved.add(nid)
            return merged[nid]
        return nid

    def mp_ids(v: str) -> str:
        """입은_사람 · 속한_것: ';'로 이은 노드 id(나 글). 합친 노드는 합친 곳으로, 버린 노드는 뺀다."""
        out = []
        for x in filter(None, (s.strip() for s in (v or "").split(";"))):
            x = mp(x)
            if x not in gone and x not in out:
                out.append(x)
        return ";".join(out)

    def add_edge(e: dict, cut: str, key_extra: tuple = ()):
        """key_extra: 같은 (시작, 관계, 끝)이라도 따로 둘 문장의 열쇠(모범 예시의 줄: 출처 · 신분 · 역할).
        모범 예시의 사람 줄 둘이 같은 신분 · 다른 역할이거나, 모범 예시의 wears가 반차도 규범의 짝과 같아도 접히지 않게."""
        k = (e["source"], e["relation"], e["target"]) + tuple(key_extra)
        if k in edge_keys:
            row = edges[edge_keys[k]]
            # 같은 관계가 또 나왔다(여러 자료가 같은 관계를 말함 · 합친 노드의 관계가 합친 곳의 것과 겹침): 목록 칸은 합친다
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
            continue  # 옛 판(스키마 판 1 전)의 결과는 싣지 않는다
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
        gone_dep: dict[str, dict] = {}  # 버린 노드로 가던 depicts: 싣지 않되, 사람이 그 항목을 맞는 노드로 바꿨으면 그 바탕
        for dp in m["depicts"]:
            e = dict(dp)
            e["target"] = mp(dp["target"])
            if e["target"] in gone:
                gone_dep[e["target"]] = {c: e.get(c, "") for c in EDGE_COLS}
                continue
            for col in ("입은_사람", "속한_것"):
                if e.get(col):
                    e[col] = mp_ids(e[col])
            e["근거"] = (ev.get(e["target"]) or {}).get("aks_url", "")
            e["근거_상태"] = "자동 후보" if e["근거"] else ""
            add_edge(e, iid)
        for hs in m["human_statements"]:
            e = dict(hs)
            e["source"], e["target"] = mp(e["source"]), mp(e["target"])
            if e["source"] in gone or e["target"] in gone:
                continue
            add_edge(e, iid)
        # 맞는 노드로 바꾸기(v0.6.0, B-0020): 그 장면에 새 depicts(검증 인간 수정). 옛 depicts는 요소가 틀림으로 남는다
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

    # 규범 관계(근거에서, 결정 70)
    for p in sorted(DATA.glob("*/06_norm.json")):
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
            # 두 끝이 모두 나오는 씬의 화면에도 "그 밖의 관계"로 보이게 그 씬의 05_edges.csv에 싣는다
            k = edge_keys.get((e["source"], e["relation"], e["target"]))
            for pc in per_cut.values():
                if pc["cut"] and k is not None and {r["source"], r["target"]} <= pc["nodes"]:
                    pc["edges"].add(k)

    # 모범 예시(v0.5.0 4.1): 노드와 그 관계(사실 · 규범 층, 검증 입력 메타)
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
        for col in ("신분", "역할"):  # 합친 노드는 합친 곳으로, 버린 노드는 뺀다
            if e.get(col):
                e[col] = mp_ids(e[col])
        add_edge(e, "_모범 예시", ("모범 예시", e.get("출처", ""), e.get("신분", ""), e.get("역할", "")))
        extra_used.update({e["source"], e["target"]})
    ex_node = {m["id"]: m.get("node_id") for m in ex_store.all()}
    # 열어 본 주소(점검 "URL 응답"): 등록부의 근거와 모범 예시의 사료. 노드 id와 겹치지 않는 열쇠로 둔다
    evid_all["_등록부의 근거"] = {"candidates": checked_urls(cons)}
    evid_all["_모범 예시의 사료"] = {"candidates": exemplar.source_urls(ex_store)}
    ex_year = {m["id"]: ((m.get("exemplar") or {}).get("when") or {}).get("year", "") for m in ex_store.all()}

    # 재현 잇기 · 극 중 시기 · 사람의 신분과 역할(v0.5.0 4.2 · 4.4 · 4.6): 원본 meta.json에서 읽는다(3단계를 다시 돌지 않음)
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
            add_edge({"source": pc["cut"], "relation": "tric:reenacts", "target": vid, "확신도": x.get("conf", "추정"),
                      "검증": "입력 메타", "층": "씬 관찰", "선택": "선택지", "출처": iid, "시기": period,
                      "누락": ";".join(exemplar.row_names(x["exemplar"], missing, ex_store)),
                      "판정": (cmp_rows.get("layout") or {}).get("value", ""),  # 배치 · 인원 · 자세의 비교 판정
                      "관계_설명": x.get("note", "")}, iid)
            pc["nodes"].add(vid)
        roles = (sc.get("known") or {}).get("people_roles") or {}
        if roles:
            for k in pc["edges"]:
                e = edges[k]
                if e["relation"] != "ekc:depicts" or e["source"] != pc["cut"]:
                    continue
                c = cons.get(e["target"]) or {}
                r = roles.get(c.get("name", "")) if c.get("subclass") == "인물" else None
                if isinstance(r, dict):  # 합친 노드는 합친 곳으로, 버린 노드는 뺀다
                    e["신분"], e["역할"] = mp_ids(r.get("status", "")), mp_ids(r.get("role", ""))
                    pc["nodes"].update(x for x in (e["신분"], e["역할"]) if x)

    # 등록부 수준의 관계(사람 · 씨앗, v0.5.0 4.5): 공간 계층 · 장소 유형 · 의례의 상위 유형과 구성 절차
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
                      "확신도": x.get("확신도", "확실"), "검증": x.get("검증", "인간 확인"),
                      "층": SCHEMA.pair_layer(x["rel"], c["subclass"], cons[to]["subclass"]), "선택": "선택지",
                      "관계_설명": x.get("note", "")}, "_등록부")
            extra_used.update({nid, to})
    # 사람이 만든 노드(노드 만들기 · 씨앗)는 아직 어느 장면 · 모범 예시에도 쓰이지 않았어도 그래프에 든다(v0.7.0, D-0007:
    # 세종처럼 사람이 손으로 넓혀 가는 그래프). 장면에서 나온 노드는 그 장면이 빠지면 함께 빠진다(그대로)
    extra_used.update(nid for nid, c in cons.items() if c.get("made") and NODES.active(c) and nid not in gone)
    per_cut["_등록부"]["nodes"].update(extra_used)
    add_shared(per_cut, edges)   # 장면 덩어리(v0.8.3)

    used_all = set().union(*(pc["nodes"] for pc in per_cut.values())) if per_cut else set()
    for nid in sorted(used_all):
        if nid in nodes or nid not in cons:
            continue
        nodes[nid] = _node_row(cons[nid], evid_all.get(nid) or {})
    # 합친 노드(결정 42): 그만 씀 상태로 남기고 합친 곳으로 잇는다(id는 바꾸지 않는다, 결정 46)
    for old in sorted(moved):
        new = merged[old]
        if new not in nodes or old in nodes or old not in cons:
            continue
        nodes[old] = _node_row(cons[old], {})
        h = cons[old].get("handled") or {}
        edges.append({**{c: "" for c in EDGE_COLS}, "source": old, "relation": "dcterms:isReplacedBy", "target": new,
                      "검증": "인간 확인", "관계_설명": f"사람이 합침({h.get('by', '')} · {(h.get('at') or '')[:10]})"})
    for k in replaced:  # 바꾸기로 생긴 depicts의 근거: 끝 노드의 aks_url(다른 depicts와 같게)
        edges[k]["근거"] = (nodes.get(edges[k]["target"]) or {}).get("aks_url", "")
        edges[k]["근거_상태"] = "자동 후보" if edges[k]["근거"] else ""
    # 극 중 시기(4.4): 씬 노드의 period 칸
    for sid, pr in scene_periods.items():
        if sid in nodes:
            nodes[sid]["period"] = pr
    # 사람의 판정 · 고른 근거(결정 80): 같은 열쇠의 마지막 것. 기록은 지우지 않으므로 대상을 뺐다 되돌려도 다시 붙는다
    scene_input = {pc["cut"]: iid for iid, pc in per_cut.items() if pc["cut"]}
    machine = machine_defaults(cons, evid_all)
    reviews.overlay(nodes, edges, scene_input, machine, st, human=human_defaults(cons, evid_all))
    return {"nodes": nodes, "edges": edges, "per_cut": {k: v for k, v in per_cut.items() if not k.startswith("_")},
            "evidence": evid_all, "human_checks": human_checks, "review_state": st, "scene_periods": scene_periods}


def opened_evidence(a: dict) -> dict:
    """점검 "URL 응답"에 넘길 것: 4단계가 열어 본 후보에, 근거 입력의 주소와 사람이 붙인 레코드를 더한다."""
    # 근거 입력(E4 · E5)의 주소를 4단계가 열어 본 결과도 점검에 넣는다(규범 관계의 근거 칸이 그 주소를 쓴다)
    evid = dict(a["evidence"])
    verified = [u for p in sorted(DATA.glob("*/04_verify.json")) for u in (read_json(p) or {}).get("urls", [])]
    evid["_근거 입력 주소"] = {"candidates": [{"url": u["url"], "opened": bool(u.get("opened"))} for u in verified if u.get("url")]}
    # 사람이 붙인 AKS 레코드(결정 41)는 붙일 때 서버가 열어 본 것이다
    st = a["review_state"]
    evid["_사람이 붙인 근거"] = {"candidates": [{"url": x["url"], "opened": True} for nid in st.attached for x in st.attachments(nid)]}
    return evid


def checked_urls(cons: dict) -> list[dict]:
    """사람이 만든 노드 · 씨앗의 근거 주소(서버 · 명령이 열어 봄). 점검 "URL 응답"이 열어 본 것으로 안다."""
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
    # 옛 판(EKC 1.1)의 저장된 값이면 먼저 옮긴다(v0.10.0: 옛 백업을 되살린 뒤 · 새 판을 올린 뒤 처음 짓는 때). 옮겼으면 표지가 있어 그냥 지나간다
    from . import common, migrate_ekc2025
    if OUT == common.OUT:   # 시험이 출력 자리를 임시 out/으로 바꿔 부르면 옮기지 않는다(옮기기는 정해진 자리의 자료를 고친다)
        for line in migrate_ekc2025.ensure(by="5단계"):
            print(f"[EKC 2025 옮기기] {line}")
    a = assemble()
    nodes, edges = a["nodes"], a["edges"]
    order = {"W": 0, "R": 1, "S": 2, "B": 3, "F": 4, "M": 5, "L": 6, "A": 7, "D": 8, "P": 9, "G": 10, "V": 11, "X": 12}
    node_rows = sorted(nodes.values(), key=lambda n: (order.get(n["id"][0], 99), n["id"]))
    write_csv(OUT / "nodes.csv", NODE_COLS, node_rows)
    write_csv(OUT / "edges.csv", EDGE_COLS, edges)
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
    # 점검
    extra = checks.run(node_rows, edges, opened_evidence(a), a["human_checks"],
                       exemplar.alerts(node_rows, edges, a["scene_periods"]))
    report = {"at": now(), "schema_version": SCHEMA.version(), "graph_format": GRAPH_FORMAT, **extra}
    write_json(OUT / "check.json", report)
    lines = [f"점검 {report['at']} · 스키마 판 {report['schema_version']}", ""]
    for c in extra["checks"]:
        lines.append(f"- [{'통과' if c['ok'] else ('오류' if c['blocking'] else '알림')}] {c['name']}: {c['summary']}")
        for x in c.get("errors", [])[:50]:
            lines.append(f"    {x}")
    (OUT / "check.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    n_triples = rdf.build(node_rows, edges, a["per_cut"], images.by_ref(registry()["concepts"]))
    from . import package  # 최종 꾸러미(결정 85): 그래프를 지을 때마다 압축 파일도 함께
    package.build()
    ok_all = all(c["ok"] for c in extra["checks"] if c.get("blocking", True))
    n_prop = sum(1 for n in node_rows if n.get("상태") == "제안")
    print(f"[5 점검 · 출력] 노드 {len(node_rows)}(제안 {n_prop}) · 관계 {len(edges)} · RDF 트리플 {n_triples} · "
          f"점검 {'통과' if ok_all else '오류 있음(out/check.txt)'}")
    report["ok"] = ok_all
    return report


if __name__ == "__main__":
    sys.exit(0 if run(sys.argv[1] if len(sys.argv) > 1 else None)["ok"] else 2)
