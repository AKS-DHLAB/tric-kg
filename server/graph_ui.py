"""지식그래프 > 시각화(v0.7.3, B-0026 · D-0010): 지금의 그래프 전체를 힘 배치로 그린다.

- /graph/view: 한눈에와 같은 그래프(out/nodes.csv · edges.csv에 지금의 판정 · 고른 근거를 겹친 것, app.all_graph)를
  쪽 안의 JSON으로 넘기고, 그리기 · 끌기 · 확대 · 거름 · 이웃만 보기는 static/graphview.js가 한다(바깥 라이브러리 없음).
- ?node=<id>(&hops=1|2|3): 그 노드를 고른 채로 연다(노드 화면의 "시각화에서 보기"가 쓴다).
- ?scene=<자료 id>[,<자료 id>…](v0.8.3, D-0013): 그 장면들의 덩어리만 보인다(장면 거름). 노드 · 관계마다 든 장면(sc)을 함께 넘긴다.
- 읽기만 한다. 돈이 들지 않고 아무것도 고치지 않는다.

app.py의 도우미를 함수 안에서만 부른다(exemplar_ui와 같은 까닭).
"""
from __future__ import annotations

import json
import re

from . import app as A

# 관계 이름(한국어). app.REL_KO(SPARQL 단추)에 없는 것을 더한다
REL_MORE = {"administrates": "주관", "isUsedIn": "쓰임", "isPerformedAt": "치러지는 곳", "isKindOf": "상위 유형", "documents": "기록",
            "mentions": "언급", "isRelatedTo": "연관", "currentLocation": "소장처", "sameAs": "같음", "isReplacedBy": "대신하는 것",
            "isHeldAt": "열린 곳", "isWornIn": "입는 의례"}
LAYERS = ["씬 관찰", "사실", "규범", "매체 구조"]
MEDIA_KIND = {"work": "저작", "영상": "저작", "scene": "씬", "컷": "씬", "frame": "프레임", "이미지": "프레임"}


def rel_label(rel: str) -> str:
    local = rel.split(":", 1)[-1]
    return {**A.REL_KO, **REL_MORE}.get(local, local)


def layer_of(e: dict, nodes: dict) -> str:
    """관계의 층. 옛 결과(층 칸 없음)에서는 매체끼리의 hasPart를 매체 구조로, depicts를 씬 관찰로 읽는다."""
    if e.get("층"):
        return e["층"]
    s, t = nodes.get(e["source"], {}), nodes.get(e["target"], {})
    if e["relation"] == "dcterms:hasPart" and A.is_media(s.get("subclass", "")) and A.is_media(t.get("subclass", "")):
        return "매체 구조"
    if e["relation"] in ("ekc:depicts", "tric:reenacts"):
        return "씬 관찰"
    return ""


def exemplar_sources() -> dict[str, dict]:
    """사료 기준 노드 id -> {"xid": M1 번호, "url": 사료 기준 화면, "when": 때, "src": [{"no", "title", "url", "quote"}]}.
    사료는 사료 기준 안의 글(제목 · 주소 · 인용)로만 있고 그래프의 노드가 아니라서, 시각화가 따로 받아 오른쪽 설명에 보인다."""
    store = getattr(getattr(A._req, "app", None), "exemplars", None)
    out: dict[str, dict] = {}
    if store is None:
        return out
    for m in store.all():
        nid, ex = m.get("node_id", ""), m.get("exemplar") or {}
        if not nid:
            continue
        src = []
        for s in ex.get("sources") or []:
            if not isinstance(s, dict):
                continue
            url = s.get("url", "") if re.match(r"(?i)https?://", s.get("url") or "") else ""
            src.append({"no": s.get("no", ""), "title": s.get("title", "") or url, "url": url, "quote": s.get("quote", "")})
        out[nid] = {"xid": m["id"], "url": A.U(f"/exemplar/{m['id']}"), "when": ((ex.get("when") or {}).get("text") or ""),
                    "src": src}
    return out


def payload() -> dict:
    nodes, edges = A.all_graph()
    frames = A.frame_images()
    scene_in = A.scene_index()
    parts = A.scene_parts(nodes, edges)   # 장면 덩어리(v0.8.3): 노드 · 관계마다 든 장면의 차례
    n_sc: dict[str, list[int]] = {}
    e_sc: dict[tuple, list[int]] = {}
    for k, p in enumerate(parts):
        for x in p["nodes"]:
            n_sc.setdefault(x, []).append(k)
        for x in p["edges"]:
            e_sc.setdefault(x, []).append(k)
    ex_src = exemplar_sources()
    ns = []
    for nid, n in nodes.items():
        sub = n.get("subclass", "")
        x = {"id": nid, "name": n.get("name", "") or nid, "cls": n.get("class", ""), "sub": A.sub_name(sub),
             "media": MEDIA_KIND.get(sub, "") if A.is_media(sub) else "", "ex": sub == "모범 예시",
             "st": n.get("상태", "") or "정식", "ok": n.get("승인", ""), "hanja": n.get("hanja", ""),
             "period": n.get("period", ""), "tc": n.get("timecode", ""),
             "aks": n["aks_url"] if re.match(r"(?i)https?://", n.get("aks_url") or "") else "",
             "img": frames.get(nid, ""), "input": scene_in.get(nid, ""), "sc": n_sc.get(nid, [])}
        if x["ex"] and nid in ex_src:   # 사료 기준(보라 마름모)을 누르면 그 사료가 오른쪽에 보이게(v0.11.0, 건의 #17)
            x["xs"] = ex_src[nid]
        ns.append(x)
    pend = A.pending_keys()
    es = []
    for e in edges:
        if e["source"] not in nodes or e["target"] not in nodes:
            continue
        es.append({"s": e["source"], "t": e["target"], "rel": rel_label(e["relation"]), "code": e["relation"],
                   "layer": layer_of(e, nodes), "conf": e.get("확신도", ""), "judge": e.get("판정", ""), "ver": e.get("검증", ""),
                   "pend": (e["source"], e["relation"], e["target"]) in pend, "sc": e_sc.get((e["source"], e["relation"], e["target"]), [])})
    scenes = [{"iid": p["iid"], "id": p["id"], "name": p["name"], "work": p["work"],
               "nn": sum(1 for x in p["nodes"] if not A.is_media(nodes[x].get("subclass", "")))} for p in parts]
    return {"nodes": ns, "edges": es, "scenes": scenes}


CSS = """
.gv{background:var(--card);border:1px solid var(--line);border-radius:8px;overflow:hidden}
.gv:fullscreen{border-radius:0;display:flex;flex-direction:column}.gv:fullscreen .gv-main{flex:1;height:auto;min-height:0}
.gv-bar{display:flex;flex-wrap:wrap;gap:6px 12px;align-items:center;padding:8px 12px;border-bottom:1px solid var(--line);background:#f6f3ec;font-size:14px}
.gv-bar input[type=search]{font:inherit;padding:3px 8px;border:1px solid var(--line);border-radius:5px;width:min(260px,60vw)}
.gv-bar button{font:inherit;font-size:13.5px;padding:2px 10px;border:1px solid var(--line);border-radius:5px;background:#fff;cursor:pointer}
.gv-bar button:hover{border-color:var(--accent)}.gv-bar .count{color:var(--muted);font-size:13px;margin-left:auto}
.gv-main{display:grid;grid-template-columns:1fr 310px;height:max(520px,calc(100vh - 250px))}
.gv-main svg{width:100%;height:100%;display:block;touch-action:none;cursor:grab;background:#fff;user-select:none;-webkit-user-select:none}
.gv-main svg.panning{cursor:grabbing}
.gv-side{border-left:1px solid var(--line);overflow-y:auto;padding:10px 14px;font-size:14px;background:#fbfaf7}
.gv-side h3{margin:12px 0 4px;font-size:14px}.gv-side h3:first-child{margin-top:0}
.gv-side label{display:flex;gap:6px;align-items:center;margin:2px 0;cursor:pointer}.gv-side label .n{margin-left:auto;color:var(--muted);font-size:12.5px}
.gv-side .sw{display:inline-block;width:12px;height:12px;border-radius:50%;flex:none}.gv-side .sw.sq{border-radius:2px}
.gv-side .ln{display:inline-block;width:22px;height:0;border-top:2px solid;flex:none}
.gv-side .nm{font-size:18px;font-weight:700;margin:0 0 2px;line-height:1.35}.gv-side .kv2{font-size:13px;color:var(--muted)}
.gv-side ul{list-style:none;padding:0;margin:4px 0}.gv-side li{padding:2px 0;border-bottom:1px dotted var(--line);font-size:13.5px}
.gv-side li a{cursor:pointer}.gv-side .rl{color:var(--muted);font-size:12.5px}.gv-side .acts{display:flex;flex-wrap:wrap;gap:6px;margin:8px 0}
.gv-side .acts a,.gv-side .acts button{font:inherit;font-size:13px;padding:2px 9px;border:1px solid var(--line);border-radius:5px;background:#fff;
 cursor:pointer;text-decoration:none;color:var(--fg)}
.gv-side .thumbs{display:flex;gap:4px;flex-wrap:wrap;margin:6px 0}.gv-side .thumbs img{width:88px;height:50px;object-fit:cover;border:1px solid var(--line);border-radius:3px}
.gv-focus{background:#fffdf6;border-bottom:1px solid #e2c98a;padding:5px 12px;font-size:14px}
.gv-focus button{font:inherit;font-size:13px;margin-left:8px}
.gv-sc{background:#f4f8f1;border-bottom:1px solid #b9d2ad;padding:5px 12px;font-size:14px;display:flex;flex-wrap:wrap;gap:4px 8px;align-items:center}
.gv-sc .chip{display:inline-flex;align-items:center;gap:4px;border:1px solid #b9d2ad;border-radius:12px;background:#fff;padding:0 4px 0 9px;font-size:13px}
.gv-sc .chip button{border:0;background:none;cursor:pointer;font-size:14px;line-height:1;padding:0 4px;color:var(--muted)}
.gv-sc>button{font:inherit;font-size:13px}.gv-sc .both{color:#b45f06}
.gv-side .work{font-size:12.5px;color:var(--muted);margin:6px 0 0}.gv-side .scl{max-height:260px;overflow-y:auto;margin:2px 0 4px}
.gv-side .srcbox{background:#f6f0fa;border:1px solid #d8c6e6;border-left:4px solid #8a5aa8;border-radius:6px;padding:6px 10px 8px;margin:8px 0 10px}
.gv-side .srcbox h3{margin:0 0 2px;color:#6a3f86}.gv-side .srcbox ol{margin:4px 0;padding-left:0;list-style:none}
.gv-side .srcbox li{padding:3px 0;border-bottom:1px dotted #d8c6e6}.gv-side .srcbox .q{font-size:12.5px;color:var(--muted);margin-top:1px;line-height:1.45}
.gv-side .srcbox ul{margin:2px 0 4px}.gv-side .srcbox .sub{margin:6px 0 2px;font-weight:600}
#gv .n.both>.shape{stroke:#d9822b;stroke-width:3.2px}
#gv .e{fill:none}#gv .n{cursor:pointer}#gv .n text{font-size:11.5px;paint-order:stroke;stroke:#fff;stroke-width:3px;stroke-linejoin:round;pointer-events:none}
#gv.nolabel .n:not(.hub):not(.hi) text{display:none}
#gv.dim .n:not(.hi){opacity:.13}#gv.dim .e:not(.hi){opacity:.05}#gv .n.sel>.shape{stroke:#1d1d1b;stroke-width:3px}
#gv .el{font-size:10px;fill:#6b5e48;paint-order:stroke;stroke:#fff;stroke-width:3px;pointer-events:none;text-anchor:middle}
@media (max-width:860px){.gv-main{grid-template-columns:1fr;grid-template-rows:62vh auto;height:auto}.gv-side{border-left:0;border-top:1px solid var(--line)}}
"""


def view() -> bytes:
    U = A.U
    data = payload()
    js = lambda v: json.dumps(v, ensure_ascii=False).replace("</", "<\\/")  # noqa: E731
    n_know = sum(1 for n in data["nodes"] if not n["media"])
    head = ("<h1>지식그래프 시각화</h1><p class='muted'>지금의 지식그래프 전체입니다"
            f"(<a href='{U('/graph')}'>한눈에</a>와 같은 그래프). 노드를 두 번 누르면 그 이웃만 남습니다. "
            "여기서 무엇을 눌러도 저장된 그래프는 바뀌지 않습니다.</p>")
    n_pend = sum(1 for e in data["edges"] if e["pend"])
    if n_pend:
        head += (f"<p class='note small'>점선 관계 {n_pend}개는 판정이 그래프 파일(내려받기, SPARQL)에 아직 반영되지 않았습니다. "
                 "곧 자동으로 반영됩니다.</p>")
    if not n_know:
        return A.page("시각화", head + "<p class='note'>아직 그래프에 노드가 없습니다. 등록에서 장면을 가져와 장면 작업에서 분석하면 생깁니다. "
                      f"<a href='{U('/help/gojong')}'>고종 즉위 따라 하기</a></p>")
    q = A._req.query
    first = q.get("node", "") if re.fullmatch(r"[A-Za-z0-9-]{1,40}", q.get("node", "")) else ""
    hops = int(q["hops"]) if q.get("hops") in ("1", "2", "3") else 1
    known = {x["iid"] for x in data["scenes"]}
    scenes = [x for x in q.get("scene", "").split(",") if x in known][:20]
    cfg = {"colors": A.CLASS_COLOR, "classKo": A.CLASS_KO, "classes": A.CLASS_ORDER, "layers": LAYERS, "idBase": A.url("/id/"), "sparql": A.url("/sparql?node="),
           "first": first, "hops": hops, "scenes": scenes, "zipBase": A.url("/download/tric-kg_")}
    body = f"""<style>{CSS}</style>{head}
<div class="gv" id="gvbox">
<div class="gv-bar"><input type="search" id="gv-q" list="gv-names" placeholder="노드 이름 · 번호로 찾기" aria-label="노드 찾기">
<datalist id="gv-names"></datalist>
<button type="button" id="gv-fit" title="보이는 노드가 모두 들어오게">전체 보기</button>
<button type="button" id="gv-relayout" title="옮겨 둔 노드를 풀고 다시 배치">다시 배치</button>
<label><input type="checkbox" id="gv-labels"> 이름 모두</label>
<button type="button" id="gv-full">전체 화면</button>
<span class="count" id="gv-count"></span></div>
<div class="gv-sc" id="gv-sc" hidden></div>
<div class="gv-focus" id="gv-focus" hidden></div>
<div class="gv-main"><svg id="gv" role="img" aria-label="지식그래프 그림"></svg><aside class="gv-side" id="gv-side"></aside></div>
</div>
<p class="small muted">프레임과 그만 쓴 노드는 처음에 감춰 둡니다. 제안 노드는 점선 테두리입니다.
네모는 저작, 씬, 프레임 같은 매체이고, 마름모는 사료 기준, 동그라미는 지식 노드입니다. 동그라미가 클수록 이어진 관계가 많습니다.
마름모를 누르면 오른쪽에 그 사료 기준의 사료가 나옵니다.</p>
<script>const G={js(data)},CFG={js(cfg)};</script>
<script src="{U('/static/graphview.js')}"></script>"""
    return A.page("시각화", body)


def get(h, path: str):
    if path == "/graph/view":
        h._send(200, view())
        return True
    return None
