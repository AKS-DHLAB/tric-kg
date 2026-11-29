"""로컬 서버: 자료 올리기 · 분석 · 검수 · 지식그래프 보기와 내려받기(설계 명세 5절). 127.0.0.1에만 묶는다.

원본은 파일(out/nodes.csv · edges.csv, data/<id>/의 단계별 파일)이고, 서버는 그것을 읽어 보여 준다.
검수의 단위는 depicts 관계 하나(검수 항목)다.

쪽(v0.1.0, 결정 85: 메뉴는 홈 · 자료 · 검수 · 지식그래프 · 현황 · 사용법):
  /                          홈: 무엇을 하는 곳인가 · 네 걸음 · 지금 할 일 · 건의 칸
  /inputs · /inputs/evidence · /inputs/all · /upload   자료: 장면 카드 · 근거 자료 · 모두(표) · 올리기
  /input/<자료 id>           자료 하나: 진행 띠(올림 → 분석 → 검수) · 프레임 · 노드 · 그래프 그림 · 검수 항목 목록 · 설정
  /input/<자료 id>/item/<n>  검수 항목 하나(depicts 하나): 판정 상자 · 근거 이미지 · 관찰 · 닫힌 선택지 · AKS 근거 후보
  /input/<자료 id>/item/<n>/replace  맞는 노드로 바꾸기(v0.6.0, server/replace_ui.py)
  /images/<자료 id>/<파일>   노드에 이은 근거 그림(kg.ttl의 상대 주소가 웹에서 풀리는 자리, v0.6.0, server/images_ui.py)
  /review · /reviews · /proposals                      검수: 할 일 · 판정 모음 · 제안 모음
  /graph · /search · /sparql · /schema · /download     지식그래프: 한눈에 · 검색 · SPARQL · 스키마 · 내려받기(압축 파일)
  /graph/view                지식그래프 시각화(힘 배치 그림, v0.7.3, server/graph_ui.py · static/graphview.js)
  /status · /jobs · /cost · /changes · /checks · /feedback   현황: 요약 · 작업 · 비용 · 바뀐 기록 · 점검 · 건의
  /help                      사용법(server/사용법.md)
  /id/<노드 id>              노드 하나(RDF 이름 <바탕>/id/<id>의 화면, 바탕은 pipeline/rdf.py site_base · D-0016)
  /vocab                     tric: 어휘의 주소(-> /schema)
  /schema/<판>               스키마 그 판(RDF의 dcterms:conformsTo가 가리킴)
  /files/...                 단계별 중간 파일(data/ · out/의 json · csv · txt · md · ttl)
  /api/sparql                POST query=...&csrf=... -> JSON
  /login · /logout           접근 키로 로그인(결정 1~5) · 로그아웃(POST)
  /feedback/<번호>           건의 하나(옛 판 · 상태 기록), POST .../edit(쓴 사람) · .../status(관리자)
  /feedback.csv              건의 목록 CSV(UTF-8 BOM, 엑셀에서 열림)
  /static/...                정적 파일(로그인 없이)

로그인 화면 · 정적 파일 말고는 모든 쪽과 /api/*가 로그인을 요구한다. POST는 세션의 CSRF 토큰(본문의 csrf 칸)을 확인한다.
열린 사이트(견본, v0.8.4, D-0014): config [server] open_as가 있으면 키 없이 들어온 사람마다 그 이름의 손님 세션을 준다
(사람마다 따로, 쿠키는 그 답에). 손님은 로그인한 보통 사람과 같고, 키가 있는 사람은 /login으로 들어온다.

프록시: 앞에 둔 웹 서버(예: PHP 래퍼)가 https://<호스트>/<앞머리>/<경로>를 http://127.0.0.1:8760/<경로>로 넘기고
X-Forwarded-Prefix(/<앞머리>) · X-Forwarded-Proto를 덧붙인다. 앱이 만드는 모든 주소(링크 · 폼 action · Location ·
정적 파일 · 쿠키 Path)는 url() 하나로 앞머리를 붙인다. 머리가 없으면(맥에서 바로 열 때) 앞머리는 빈 글이다.
"""
from __future__ import annotations

import contextlib
import html
import json
import math
import mimetypes
import re
import secrets
import sys
import threading
import time
import urllib.parse
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from pipeline import schema as SCHEMA
from pipeline.common import DATA, OUT, ROOT, config, josa, norm_name, read_csv, read_json, records_event, registry
from pipeline import accept, exemplar, rdf, reviews, scout
from pipeline import names as NM
from pipeline.s4_evidence import db_name

from . import auth, changes, claims, feedback, inputs, jobs, sparql
from . import exemplar_ui as XUI
from . import images_ui as IUI
from . import replace_ui as RUI
from . import data_ui as DUI
from . import graph_ui as GUI

STATIC = Path(__file__).resolve().parent / "static"
E = html.escape
# 상위 클래스(스키마 판 5, EKC 2025, D-0020)의 색 · 이름표. 이름표는 스키마 고정 칸의 것. 매체(저작 · 씬 · 프레임)는 매체 색을 따로 쓴다
CLASS_COLOR = {"Actor": "#b5523b", "Place": "#3f7f4f", "Architecture": "#6f7f2a", "Object": "#3d6aa8", "Clothing": "#2a8584",
               "Record": "#6b6458", "Event": "#8a5aa8", "Concept": "#b0812b", "Work": "#2b2622", "Scene": "#5d5750", "Frame": "#a29a8e"}
CLASS_KO = dict(SCHEMA.load()["fixed"]["upper_classes"])
# 표 · 개별 데이터의 차례(매체 빼고)
CLASS_ORDER = ["Actor", "Place", "Architecture", "Object", "Clothing", "Record", "Event", "Concept"]
# 장면의 검수 항목 · 그림의 차례. 건축 요소(Architecture)를 장소(Place) 앞에 두고 복식 · 복장(Clothing)을 물품(Object) 뒤에 두어
# EKC 1.1 때(건축 요소가 Place, 복식 · 복장이 Object)의 항목 번호가 그대로다
DEPICT_ORDER = ["Concept", "Actor", "Event", "Architecture", "Place", "Object", "Clothing", "Record"]
SAFE_EXT = {".json", ".csv", ".txt", ".md", ".ttl", ".jsonl"}
IMG_EXT = {".jpg", ".jpeg", ".png", ".webp"}


# ---------- 요청마다의 자리(프록시 앞머리 · 세션) ----------

_req = threading.local()
LOOPBACK = {"127.0.0.1", "::1"}
PREFIX_RE = re.compile(r"(/(?!\.\.?(?:/|$))[A-Za-z0-9._~-]+)+")  # 조각 '.' · '..'은 받지 않는다
SID_COOKIE, LOGIN_COOKIE = "tric_kg_sid", "tric_kg_login"
MAX_BODY = 100_000


def request_prefix(header: str | None, client_ip: str) -> str:
    """X-Forwarded-Prefix(예: /tric-kg/index.php)는 요청이 루프백(127.0.0.1)에서 왔을 때만 믿는다. 꼴이 이상하면 빈 글."""
    if client_ip not in LOOPBACK or not header:
        return ""
    p = header.strip().rstrip("/")
    return p if len(p) <= 100 and PREFIX_RE.fullmatch(p) else ""


def prefix() -> str:
    return getattr(_req, "prefix", "")


def H(u: str) -> str:
    """href에 넣을 바깥 주소: http(s)만 이스케이프해 넣고, 그 밖의 scheme(javascript: 등)은 '#'."""
    return E(u) if re.match(r"(?i)https?://", u or "") else "#"


def U(path: str) -> str:
    """HTML 속성에 넣을 주소: 앞머리를 붙이고 이스케이프한다."""
    return E(url(path))


def img_url(iid: str, file: str) -> str:
    return U(f"/img/{iid}/{file}")


def session() -> auth.Session | None:
    return getattr(_req, "session", None)


def parse_cookies(header: str | None) -> dict[str, str]:
    out: dict[str, str] = {}
    for part in (header or "").split(";"):
        k, sep, v = part.strip().partition("=")
        if sep and k and k not in out:
            out[k] = v.strip().strip('"')
    return out


def parse_body(raw: str, ctype: str) -> dict[str, str]:
    if ctype.split(";")[0].strip().lower() == "application/json":
        try:
            d = json.loads(raw or "{}")
        except (ValueError, RecursionError):  # 꼴이 틀린 JSON · 너무 큰 수 · 너무 깊은 중첩
            return {}
        return {str(k): str(v) for k, v in d.items()} if isinstance(d, dict) else {}
    return {k: v[0] for k, v in urllib.parse.parse_qs(raw, keep_blank_values=True).items()}


def safe_next(n: str) -> str:
    """로그인 뒤 돌아갈 앱 안의 주소. 바깥 주소 · 로그인 · 로그아웃이면 '/'."""
    n = feedback.clean_page(n)
    if not n or " " in n or n.split("?")[0] in ("/login", "/logout"):
        return "/"
    return n


def loc(path: str) -> str:
    """Location 머리의 값(앞머리를 붙이고, 글자 밖의 것은 %로)."""
    return urllib.parse.quote(url(path), safe="/?&=%#:;,+@!$'()*~._-")


# ---------- 자료 읽기 ----------

def scene_ids() -> list[str]:
    if not DATA.exists():
        return []
    out = []
    for d in sorted(DATA.iterdir()):
        reg = read_json(d / "01_register.json")
        if reg and reg.get("graph"):
            out.append(d.name)
    return out


def load_cut(iid: str) -> dict | None:
    d = DATA / iid
    reg = read_json(d / "01_register.json")
    if not reg or not reg.get("graph"):
        return None
    c = {
        "iid": iid, "reg": reg, "meta": read_json(d / "input" / "meta.json") or {},
        "s2": read_json(d / "02_elements.json") or {"images": [], "elements": []},
        "s3": read_json(d / "03_match.json"), "s4": (read_json(d / "04_evidence.json") or {}).get("nodes", {}),
        "nodes": {n["id"]: n for n in read_csv(d / "05_nodes.csv")}, "edges": read_csv(d / "05_edges.csv"),
    }
    st = review_state()
    if st is not None and c["edges"]:  # 저장한 판정 · 고른 근거를 곧바로 겹쳐 보인다(그래프 파일은 판정 반영 작업이 고침)
        si = {reg_scene(reg).get("id", ""): iid}
        fill_replaced(c["nodes"], reviews.sync_replacements(c["edges"], si, st, cons_name, replace_ok))  # 맞는 노드로 바꾸기(v0.6.0)
        base = base_verify(c["s3"])
        reviews.overlay(c["nodes"], c["edges"], si, machine_evidence(), st, base.get, human_evidence())
    return c


def scene_parts(nodes: dict | None = None, edges: list[dict] | None = None) -> list[dict]:
    """장면 덩어리(v0.8.3, D-0013): 5단계가 장면마다 쓴 05_nodes.csv · 05_edges.csv. 지금 그래프에 그 씬이 있는 장면만.
    edges(지금의 관계)를 주면, 판정 반영 전에 화면에만 겹친 바꾸기의 depicts(그 씬에서 나감)와 그 끝도 그 장면에 넣는다."""
    nodes = all_nodes() if nodes is None else nodes
    out = []
    for iid in scene_ids():
        d = DATA / iid
        reg = read_json(d / "01_register.json") or {}
        sid = reg_scene(reg).get("id", "")
        if sid not in nodes or not (d / "05_edges.csv").exists():
            continue
        ns = {n["id"] for n in read_csv(d / "05_nodes.csv")}
        es = {(e["source"], e["relation"], e["target"]) for e in read_csv(d / "05_edges.csv")}
        for e in edges or ():
            if e["source"] == sid and e["relation"] == "ekc:depicts":
                es.add((sid, "ekc:depicts", e["target"]))
                ns.add(e["target"])
        w = reg_work(reg)
        out.append({"iid": iid, "id": sid, "name": nodes[sid].get("name") or sid, "work": w.get("title", ""), "work_id": w.get("id", ""),
                    "nodes": {x for x in ns if x in nodes}, "edges": es})
    return out


def cons_now() -> dict:
    """등록부의 노드(요청 하나에 한 번 읽는다. exemplar_ui의 cons()와 같은 자리)."""
    got = getattr(_req, "cons", None)
    if got is None:
        got = _req.cons = registry().get("concepts", {})
    return got


def cons_name(nid: str) -> str:
    return (cons_now().get(nid) or {}).get("name", "")


def replace_ok(nid: str) -> bool:
    """바꾸기로 고른 노드를 화면에 실을 수 있나(5단계와 같은 거르기, pipeline.reviews.target_ok)."""
    return reviews.target_ok(cons_now(), nid)


def registry_row(nid: str) -> dict | None:
    """그래프 파일에 아직 없는 등록부 노드의 행(5단계와 같은 꼴, pipeline.s5_output._node_row)."""
    from pipeline.s5_output import _node_row
    c = cons_now().get(nid)
    return _node_row(c, evidence_nodes().get(nid) or {}) if c else None


def fill_replaced(nodes: dict[str, dict], added: list[dict]) -> None:
    """바꾸기로 더한 depicts: 끝 노드의 행이 없으면 등록부에서 더하고, 근거는 끝 노드의 aks_url(5단계와 같게)."""
    for e in added:
        if e["target"] not in nodes:
            row = registry_row(e["target"])
            if row:
                nodes[e["target"]] = row
        e["근거"] = (nodes.get(e["target"]) or {}).get("aks_url", "")
        e["근거_상태"] = "자동 후보" if e["근거"] else ""


def merged_nodes() -> dict[str, str]:
    """사람이 다른 노드에 합친 제안 노드 -> 합친 곳(결정 42). 등록부에서 읽는다(요청 하나에 한 번)."""
    got = getattr(_req, "merged", None)
    if got is None:
        got = _req.merged = accept.merged_map(registry().get("concepts", {}))
    return got


def review_state() -> "reviews.State | None":
    app = getattr(_req, "app", None)
    return app.reviews.state(merged_nodes()) if app is not None else None


def base_verify(m: dict | None) -> dict[tuple, str]:
    """사람 판정 전의 검증(03_match.json의 depicts · 사람 칸 관계). 5단계와 같이 먼저 나온 것이 이긴다."""
    out: dict[tuple, str] = {}
    for e in (m or {}).get("depicts", []) + (m or {}).get("human_statements", []):
        out.setdefault((e.get("source"), e.get("relation"), e.get("target")), e.get("검증", ""))
    return out


def is_current(c: dict) -> bool:
    """이 씬의 결과가 스키마 판 1로 돈 것인가(옛 판의 03_match.json에는 human_statements가 없다)."""
    return bool(c.get("s3")) and "human_statements" in c["s3"]


def all_graph() -> tuple[dict[str, dict], list[dict]]:
    """out/nodes.csv · edges.csv에 지금의 판정 · 고른 근거를 겹친 것."""
    nodes = {n["id"]: n for n in read_csv(OUT / "nodes.csv")}
    edges = read_csv(OUT / "edges.csv")
    st = review_state()
    if st is not None and (st.judges or st.evidence or any(n.get("근거_상태") == "사람 확인" for n in nodes.values())
                           or any(e.get("검증") in reviews.HUMAN for e in edges)):
        si = scene_index()
        cache: dict[str, dict] = {}

        def base(k3):
            iid = si.get(k3[0])
            if iid and iid not in cache:
                cache[iid] = base_verify(read_json(DATA / iid / "03_match.json"))
            return cache.get(iid, {}).get(k3)
        fill_replaced(nodes, reviews.sync_replacements(edges, si, st, cons_name, replace_ok))  # 맞는 노드로 바꾸기(v0.6.0)
        reviews.overlay(nodes, edges, si, machine_evidence(), st, base, human_evidence())
    return nodes, edges


def all_nodes() -> dict[str, dict]:
    return all_graph()[0]


def all_edges() -> list[dict]:
    return all_graph()[1]


# ---------- 쪽의 뼈대 ----------

CSS = """
:root{--bg:#fbfaf7;--fg:#1d1d1b;--muted:#6b6a65;--line:#dedbd2;--card:#fff;--accent:#7a3b2e;--warn:#9a6b00;--bad:#a33}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font:15px/1.6 -apple-system,"Apple SD Gothic Neo","Noto Sans KR","Malgun Gothic",sans-serif}
header{background:#2b2622;color:#f3efe6;padding:10px 20px;display:flex;gap:14px;align-items:center;flex-wrap:wrap}
header a{color:#f3efe6;text-decoration:none;margin-right:14px}header b{font-size:16px;margin-right:16px}
main{max-width:1240px;margin:0 auto;padding:18px 20px 40px}
h1{font-size:22px;margin:6px 0 4px}h2{font-size:18px;margin:26px 0 8px;border-bottom:1px solid var(--line);padding-bottom:4px}
h3{font-size:15px;margin:16px 0 6px}
.muted{color:var(--muted)}.small{font-size:13px}
table{border-collapse:collapse;width:100%;background:var(--card);font-size:14px}
th,td{border:1px solid var(--line);padding:5px 8px;text-align:left;vertical-align:top}th{background:#f1eee6;font-weight:600}
.cards{display:grid;grid-template-columns:repeat(auto-fill,minmax(270px,1fr));gap:12px}
.card{background:var(--card);border:1px solid var(--line);border-radius:6px;padding:10px 12px}
.card a{text-decoration:none;color:inherit}.card .work{white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.badge{display:inline-block;padding:0 7px;border-radius:9px;font-size:12px;border:1px solid var(--line);background:#f6f3ec;margin-right:4px;white-space:nowrap}
.b-확실{background:#e3f1e5;border-color:#a8cfae}.b-추정{background:#fbf1d9;border-color:#e2c98a}.b-불확실{background:#f8e1df;border-color:#e0a9a3}
.b-prov{background:#efe5f7;border-color:#c9addf}.b-none{background:#f8e1df;border-color:#e0a9a3}
.imgs{display:flex;gap:8px;flex-wrap:wrap}.imgs figure{margin:0;background:var(--card);border:1px solid var(--line);padding:4px;max-width:270px}.imgs.big figure{max-width:530px}
.imgs img{display:block;max-height:150px;max-width:min(260px,100%);height:auto}.imgs figcaption{font-size:12px;color:var(--muted)}
.imgs.big img{max-height:300px;max-width:min(520px,100%)}.imgs figure{max-width:100%}
.cls{border-left:5px solid #999;padding-left:10px;margin:10px 0}
.kv{display:grid;grid-template-columns:140px 1fr;gap:4px 12px;background:var(--card);border:1px solid var(--line);padding:10px 12px}
.kv div:nth-child(odd){color:var(--muted)}.kv div{min-width:0;overflow-wrap:anywhere}
textarea{width:100%;min-height:230px;font:13px/1.45 ui-monospace,Menlo,monospace;padding:8px;border:1px solid var(--line)}
button,select{font:inherit;padding:5px 12px}
.err{color:var(--bad);white-space:pre-wrap}pre{background:#f4f1ea;padding:10px;overflow:auto;font-size:13px}
.nav{display:flex;justify-content:space-between;margin:8px 0}
svg text{font-family:inherit}
a{color:var(--accent)}
header .who{margin-left:auto;display:flex;gap:8px;align-items:center;font-size:13px}
header .who button{padding:1px 10px;font-size:13px}
form.inline{display:inline;margin:0}
.fbtext{white-space:pre-wrap;background:var(--card);border:1px solid var(--line);padding:10px 12px}
textarea.fbedit{min-height:130px;font:inherit}
.st-0{background:#e8eefa;border-color:#a9bde3}.st-1{background:#fbf1d9;border-color:#e2c98a}
.st-2{background:#e3f1e5;border-color:#a8cfae}.st-3{background:#eeeeee;border-color:#c4c4c4}
.login{max-width:440px;margin:12vh auto;background:var(--card);border:1px solid var(--line);border-radius:8px;padding:22px 26px}
.login label{display:block;margin-top:12px;font-weight:600}
.login input[type=password]{width:100%;font:inherit;padding:8px;margin:6px 0 14px;border:1px solid var(--line);border-radius:4px}
.b-prop{background:#fff;border:1px dashed #8a5aa8;color:#6b3f8a}.b-old{background:#eee;border-color:#bbb;color:#666}
.b-meta{background:#e8eefa;border-color:#a9bde3}
tr.prop td{background:#fcfaff}tr.prop td:first-child{border-left:3px dashed #8a5aa8}
header form.q{display:inline-flex;gap:4px}header form.q input{font:inherit;font-size:13px;padding:2px 8px;width:150px;border:0;border-radius:3px}
header form.q button{font-size:13px;padding:1px 8px}
.judge{background:#fffdf6;border:1px solid #e2c98a;border-radius:6px;padding:4px 14px 12px;margin:10px 0 6px}
.judge h2{border:0;margin:10px 0 6px}.warnline{background:#fbf1d9;padding:4px 8px;border-radius:4px}
.judge-form textarea{min-height:60px;font:inherit;font-size:14px}
.judge h2 .jfold{float:right;font-size:13px;padding:2px 12px;margin:0 0 0 8px;border-radius:5px;cursor:pointer}
.judge .jfold-note{display:none}.judge.folded{padding-bottom:4px}.judge.folded>:not(h2){display:none}
.judge.folded h2{margin:6px 0 2px}.judge.folded h2 .jhint{display:none}.judge.folded h2 .jfold-note{display:inline}
.btns{margin:6px 0;display:flex;gap:8px;align-items:center;flex-wrap:wrap}.btns button{font-weight:600}
button.quiet{font-weight:400;background:#f4f1ea;border:1px solid var(--line)}
ul.tight{margin:0;padding-left:18px}label.pick{display:block;margin:2px 0}
.b-일치{background:#e3f1e5;border-color:#a8cfae}.b-차이{background:#f8e1df;border-color:#e0a9a3}.b-근거없음{background:#eeeeee;border-color:#c4c4c4}
.b-요소가틀림{background:#efe5f7;border-color:#c9addf}.b-없어야함{background:#fde7cf;border-color:#e3a35c}
.b-승인대기{background:#fbf1d9;border-color:#e2c98a}.b-승인{background:#e3f1e5;border-color:#a8cfae}.b-거부{background:#f8e1df;border-color:#e0a9a3}
.pbar{display:flex;gap:2px;margin:8px 0 2px}.pbar a{flex:1;min-width:5px;height:16px;border:1px solid #c9c4b8;background:#fff;border-radius:2px}
.pbar a.v-일치{background:#7dbb88;border-color:#5f9f6b}.pbar a.v-차이{background:#dc8b82;border-color:#c06a61}
.pbar a.v-근거없음{background:#b3b3b3;border-color:#979797}.pbar a.v-요소가틀림{background:#9a72b8;border-color:#7d569c}
.pbar a.v-없어야함{background:#e3a35c;border-color:#c7853d}.pbar a.v-승인대기{background:#fff;border-color:#c9c4b8}
.pbar a.v-승인{background:#7dbb88;border-color:#5f9f6b}.pbar a.v-거부{background:#dc8b82;border-color:#c06a61}
.pbar a.skip{background:repeating-linear-gradient(45deg,#efeae0,#efeae0 3px,#fbfaf7 3px,#fbfaf7 6px)}
.pbar a.redo{outline:2px solid #d98b1f;outline-offset:-1px}
.pbar a.now{outline:2px solid var(--fg);outline-offset:1px;position:relative;z-index:1}.pbar a:hover{filter:brightness(.9)}
.plegend{font-size:12px;color:var(--muted);display:flex;gap:10px;flex-wrap:wrap;align-items:center}
.plegend i{display:inline-block;width:11px;height:11px;border:1px solid #c9c4b8;border-radius:2px;vertical-align:-1px;margin-right:3px;background:#fff}
.inav{display:flex;gap:12px;align-items:center;margin:8px 0;flex-wrap:wrap}.inav .sp{flex:1}
.ask{font-size:21px;margin:14px 0 2px;line-height:1.4}.ask b{background:#fff3c9;padding:0 3px;border-radius:3px}
.def{margin:2px 0 10px;color:var(--muted)}
.cmp{display:grid;grid-template-columns:minmax(0,1.15fr) minmax(0,1fr);gap:16px;align-items:start}
.cmp>div{min-width:0}.cmp h2{margin-top:6px;font-size:16px}
.cmp .imgs.big{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:8px}.cmp .imgs.big.one{grid-template-columns:minmax(0,1fr)}
.cmp .imgs.big figure{max-width:none}.cmp .imgs.big img{width:100%;max-width:100%;max-height:none}
.cmp .imgs.big.photos img{max-height:320px;object-fit:contain;background:#f4f1ea}
.pane{background:var(--card);border:1px solid var(--line);border-radius:6px;padding:8px 12px;margin:0 0 10px}
.pane h3{margin:2px 0 6px}.pane p{margin:4px 0}.obs{font-size:15.5px}
label.cand{display:block;border:1px solid var(--line);border-radius:6px;padding:6px 10px;margin:6px 0;cursor:pointer;background:#fff}
label.cand:has(input:checked){border-color:#5f9f6b;background:#f3faf4}label.cand .ex{display:block;font-size:13px;color:var(--muted);margin-left:22px}
label.cand.off{cursor:default;opacity:.7}
.judge{position:sticky;bottom:0;z-index:5;box-shadow:0 -6px 14px rgba(0,0,0,.07)}
.jbtns{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:8px;margin:6px 0}
.jbtns button{font:inherit;text-align:left;padding:8px 12px;border:2px solid var(--line);border-radius:8px;background:#fff;cursor:pointer}
.jbtns button b{display:block;font-size:16px}.jbtns button small{display:block;color:var(--muted);font-size:12.5px;line-height:1.35}
.jbtns button.jv-일치{border-color:#7dbb88}.jbtns button.jv-차이{border-color:#dc8b82}.jbtns button.jv-근거없음{border-color:#b3b3b3}
.jbtns button.jv-요소가틀림{border-color:#9a72b8}.jbtns button.jv-없어야함{border-color:#e3a35c}
.exrow{border-left:4px solid #e3a35c;background:#fffaf3}.tree{list-style:none;padding-left:18px;margin:2px 0}.tree li{margin:2px 0}
ul.tree.top{padding-left:0}.rowform{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:6px;align-items:end;margin:4px 0 8px}
.rowform label{font-size:12.5px;color:var(--muted);display:block}.rowform input,.rowform select,.rowform textarea{width:100%;font:inherit;font-size:14px}.rowform input[type=radio],.rowform input[type=checkbox]{width:auto;margin:0 4px 0 0;vertical-align:middle}
fieldset.ex{border:1px solid var(--line);border-radius:6px;background:var(--card);margin:12px 0;padding:6px 14px 10px}fieldset.ex legend{font-weight:600}
.hist{font-size:13.5px;margin:4px 0;padding-left:18px}.jbtns button:hover{background:#fffdf6}.jbtns button.cur{background:#fff3c9}
.jbtns button.armed{box-shadow:0 0 0 3px #ffd27a}
details.memo{margin:4px 0}details.memo summary{cursor:pointer;font-size:13px;color:var(--muted)}
.danger{border:1px solid #e0a9a3;background:#fdf3f2;border-radius:6px;padding:8px 14px;margin:12px 0}
tr.done td{color:#999}tr.done a{color:#999}tr.done .badge{opacity:.6}
mark{background:#fff27a;color:inherit;padding:0 .15em;border-radius:2px}
button.bad{background:#a33;color:#fff;border:1px solid #a33;border-radius:5px;font-weight:600;padding:6px 16px;cursor:pointer}
.cbar{display:inline-block;width:90px;height:8px;background:#eee9dd;border-radius:4px;vertical-align:middle;overflow:hidden}
.cbar i{display:block;height:100%;background:#8a5aa8}
.acts{display:grid;grid-template-columns:repeat(auto-fit,minmax(270px,1fr));gap:12px}
.act{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:10px 14px}.act h3{margin:2px 0 6px}
.act select{font:inherit;max-width:100%}
pre.llm{white-space:pre-wrap;word-break:break-word;max-height:520px;overflow:auto;background:#fbfaf7;border:1px solid var(--line);
 border-radius:6px;padding:10px 12px;font-size:12.5px;line-height:1.5}
.qgroups{display:grid;grid-template-columns:repeat(auto-fit,minmax(280px,1fr));gap:12px;margin:12px 0 6px}
.qgroup{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:8px 12px 12px}.qgroup h3{margin:2px 0 8px}
.qbtns{display:flex;flex-direction:column;gap:6px}
.qb{font:inherit;text-align:left;background:#fff;border:1px solid var(--line);border-radius:6px;padding:6px 10px;cursor:pointer;line-height:1.35}
.qb:hover{border-color:var(--accent)}.qb.on{border-color:var(--accent);background:#fffdf6;box-shadow:inset 3px 0 0 var(--accent)}
.qb b{display:block;font-weight:600}.rels{display:block;font-size:11.5px;color:var(--muted);margin-top:2px}
i.rel{font-style:normal;display:inline-block;border:1px solid #9bb4d6;background:#f1f5fb;color:#2f5488;border-radius:8px;padding:0 6px;margin:1px 2px 1px 0}
i.rel.x{border-style:dashed;border-color:#c9c4b8;background:#fff;color:var(--muted)}i.rel.hop{border-color:#8a5aa8;background:#f6f0fa;color:#6b3f8a}
.askline{font-size:19px;font-weight:600;margin:16px 0 4px;padding:10px 14px;background:#fffdf6;border:1px solid var(--accent);border-radius:8px}
.askline .slot{font:inherit;font-weight:700;padding:2px 6px;border:2px solid var(--accent);border-radius:6px;background:#fff;margin:0 2px}
.qcols{display:grid;grid-template-columns:minmax(300px,2fr) 3fr;gap:16px;align-items:start;margin-top:8px}.qcols h3{margin:6px 0}
.qleft{position:sticky;top:8px}pre.qv{white-space:pre-wrap;word-break:break-word;font-size:12.5px;line-height:1.55;margin:0}
pre.qv .ln{display:block;min-height:1.55em}pre.qv .hl{background:#fbe9a8;border-radius:3px}pre.qv .hl.flash{animation:hl 1.4s ease-out}
.askline{scroll-margin-top:8px}
@keyframes hl{0%{background:#f3b23c}100%{background:#fbe9a8}}
.qleft textarea{width:100%;min-height:330px;font:12.5px/1.5 ui-monospace,Menlo,monospace}
.qright{min-width:0;overflow-x:auto}table.qres td{vertical-align:top}img.thumb{width:112px;height:63px;object-fit:cover;border-radius:4px;border:1px solid var(--line);display:block}
@media (max-width:900px){.qcols{grid-template-columns:1fr}.qleft{position:static}}
.btn,button.quiet,td .btn{white-space:nowrap}
.who-claim{font-size:13px}.note{background:#f1f5fb;border:1px solid #c9d6ea;border-radius:6px;padding:8px 12px;margin:8px 0}
td{overflow-wrap:anywhere}
header a.on{border-bottom:2px solid #ffd27a;padding-bottom:1px}header a.home{font-weight:700;font-size:16px}
.tabs{background:#efeae0;border-bottom:1px solid var(--line);padding:0 20px;display:flex;gap:2px;flex-wrap:wrap}
.tabs a{padding:7px 12px;text-decoration:none;color:var(--fg);border-bottom:3px solid transparent;font-size:14px}
.tabs a.on{border-color:var(--accent);font-weight:600}
.flash{background:#e3f1e5;border:1px solid #a8cfae;border-radius:6px;padding:7px 12px;margin:0 0 12px}
.lockband{background:#fdf3dc;border:1px solid #e3c77c;border-radius:6px;padding:7px 12px;margin:0 0 12px}
.demo-note{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:10px 16px;max-width:860px}.demo-note h2{font-size:15px;margin:4px 0 6px}.demo-note ul{margin:0;padding-left:20px}.demo-note li{margin:3px 0}
.lead{font-size:16px;max-width:860px}
.sframes{display:grid;grid-template-columns:repeat(auto-fill,minmax(230px,1fr));gap:10px;margin:8px 0}
.sframes figure{max-width:none}.sframes img{width:100%;max-width:100%;max-height:none}
.sframes figcaption{font-size:12.5px;color:var(--fg)}.sframes figcaption div{margin-top:3px}
.sframes figure:has(input[name=f]:not(:checked)){opacity:.45}.sframes button{font-size:12px;padding:1px 8px}
.sheets img{display:block;max-width:100%;border:1px solid var(--line);margin:6px 0}
.steps{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:12px;margin:14px 0}
.step{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:12px 14px;display:flex;flex-direction:column;gap:6px}
.step .no{font-size:13px;color:var(--muted)}.step h3{margin:0;font-size:17px}.step p{margin:0;font-size:14px;flex:1}
.step .stat{font-size:13px;color:var(--muted)}
.btn,button.btn{display:inline-block;background:var(--accent);color:#fff;text-decoration:none;padding:6px 16px;border-radius:5px;
 font:inherit;font-weight:600;border:1px solid var(--accent);cursor:pointer}
.btn.ghost{background:#fff;color:var(--accent)}button.btn:disabled{opacity:.45;cursor:not-allowed}
.band{display:flex;margin:12px 0 0;flex-wrap:wrap}
.band .s{flex:1;min-width:160px;padding:8px 14px;background:#efeae0;border:1px solid var(--line);margin-right:-1px}
.band .s.done{background:#e3f1e5;border-color:#a8cfae}.band .s.now{background:#fffdf6;outline:2px solid var(--accent);outline-offset:-2px;font-weight:600;z-index:1}
.band .s small{display:block;font-weight:400;color:var(--muted);font-size:12.5px}
.next{background:#fffdf6;border:1px solid #e2c98a;border-top:0;border-radius:0 0 8px 8px;padding:12px 16px;margin:0 0 14px}
.next p{margin:4px 0}
.tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:10px;margin:12px 0}
.tile{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:10px 12px;text-decoration:none;color:inherit;display:block}
.tile b{display:block;font-size:20px}.tile span{font-size:13px;color:var(--muted)}.tile.bad{border-color:#e0a9a3;background:#fdf3f2}
details.fold{background:var(--card);border:1px solid var(--line);border-radius:6px;padding:6px 14px;margin:14px 0}
details.fold>summary{cursor:pointer;font-weight:600;padding:2px 0}
details.fold.sub{margin:8px 0 10px;background:#fbfaf7}details.fold.sub>summary{font-weight:500;font-size:14px}
details.fold.sub>summary .badge{font-weight:400;margin-left:6px}details.fold.sub[open]{background:var(--card)}details.fold h3:first-of-type{margin-top:10px}
.pagefoot{max-width:1240px;margin:0 auto;padding:0 20px 28px;color:var(--muted);font-size:12px}
.pagefoot a{color:inherit}
.fbbox textarea{min-height:70px;font:inherit;font-size:14px}
ul.todo{list-style:none;padding:0;margin:8px 0}ul.todo li{background:var(--card);border:1px solid var(--line);border-left:4px solid var(--accent);
 border-radius:4px;padding:7px 12px;margin:6px 0}ul.todo li.calm{border-left-color:#a8cfae}
.bigpick{display:flex;gap:12px;flex-wrap:wrap;margin:10px 0}
.bigpick label{flex:1;min-width:240px;background:var(--card);border:2px solid var(--line);border-radius:8px;padding:10px 14px;cursor:pointer}
.bigpick label:has(input:checked){border-color:var(--accent);background:#fffdf6}.bigpick small{display:block;color:var(--muted)}
.doc h2{margin-top:30px}.doc li{margin:3px 0}.doc code{background:#f1eee6;padding:0 4px;border-radius:3px;font-size:13px}
video.walk{display:block;width:100%;max-width:1000px;height:auto;background:#2b2722;border-radius:6px;margin:8px 0}
@media (max-width:860px){.cmp{grid-template-columns:1fr}}
@media (max-height:640px){.judge{position:static}}
@media (max-width:640px){main{padding:12px 12px 40px}.kv{grid-template-columns:1fr}.kv div:nth-child(odd){margin-top:6px}
 header{padding:8px 12px;gap:8px}.tabs{padding:0 8px}table{font-size:13px}.judge{position:static}}
.subnav{margin:2px 0 8px;color:var(--muted)}.subnav b{color:var(--fg)}
.scene-step{margin:4px 0;color:var(--accent)}
.jbtns kbd{display:inline-block;min-width:16px;font:11px/16px ui-monospace,Menlo,monospace;border:1px solid #bbb;border-radius:3px;background:#fff;color:#555;text-align:center;margin-right:3px}
button:disabled,.btn:disabled{opacity:.45;cursor:not-allowed}
.tl{margin:8px 0 4px;max-width:760px}.tl-bar{position:relative;height:34px;background:#efeae0;border:1px solid var(--line);border-radius:5px;touch-action:none;cursor:pointer}
.tl-ch{position:absolute;top:3px;bottom:3px;border:1px solid #d6cdbb;background:#f8f4ea;border-radius:3px;padding:0 3px;font-size:11px;overflow:hidden;white-space:nowrap;text-overflow:ellipsis;cursor:pointer;color:var(--muted)}
.tl-ch:hover{background:#fff;border-color:var(--accent)}.tl-ch span{pointer-events:none}
.tl-sel{position:absolute;top:0;bottom:0;background:rgba(122,59,46,.22);border-left:2px solid var(--accent);border-right:2px solid var(--accent);pointer-events:none}
.tl-h{position:absolute;top:-4px;width:14px;height:40px;margin-left:-7px;background:var(--accent);border-radius:4px;cursor:ew-resize;box-shadow:0 1px 3px rgba(0,0,0,.3)}
.tl-ticks{position:relative;height:18px;font-size:11px;color:var(--muted)}.tl-ticks span{position:absolute;transform:translateX(-50%)}
.tl-ticks span{white-space:nowrap}.tl-ticks span:first-child{transform:none}.tl-ticks span:last-child{transform:translateX(-100%)}
/* v0.8.0: 맨 위 메뉴 띠 · 메뉴 · 홈 카드 · 도움말과 건의 상자(D-0011 · D-0012) */
header .crumb{opacity:.6;margin:0 6px 0 -6px}header a.sidename{font-weight:700;font-size:16px;color:#ffd27a}
header form.q input{width:190px}header .who .jobs{background:#4a3f36;border-radius:9px;padding:0 9px;margin:0;font-size:12px}
header a.hb{border:1px solid #6d6258;border-radius:4px;padding:0 9px;margin:0;font-size:13px}header a.hb:hover{background:#4a3f36}
header details.admin{position:relative;font-size:13px}header details.admin summary{cursor:pointer;border:1px solid #6d6258;border-radius:4px;padding:0 9px;list-style:none}
header details.admin summary::-webkit-details-marker{display:none}
header details.admin div{position:absolute;right:0;top:26px;background:#2b2622;border:1px solid #6d6258;border-radius:4px;padding:6px 0;z-index:30;min-width:130px}
header details.admin div a{display:block;padding:3px 14px;margin:0;white-space:nowrap}header details.admin div a:hover{background:#4a3f36}
#session-extend button{background:#ffd27a;border:0;border-radius:3px;font-weight:600}
span.xs{border-bottom:1px dotted #b7b1a5}.tile.xs{cursor:default}.tile .xh{display:block;font-size:12px;margin-top:4px;color:var(--muted)}.xnote{color:var(--muted);font-size:13px;background:#f3efe6;border-radius:4px;padding:1px 8px;white-space:nowrap}
.homecards{display:flex;align-items:stretch;gap:6px;margin:18px 0}.harrow{align-self:center;font-size:22px;color:var(--muted)}
.hcard{flex:1;display:flex;flex-direction:column;background:var(--card);border:1px solid var(--line);border-radius:8px;padding:14px 16px;
 text-decoration:none;color:inherit;min-width:0;position:relative}
.hcard:hover{border-color:var(--accent);box-shadow:0 2px 8px rgba(0,0,0,.08)}.hcard h2{border:0;margin:4px 0 6px;font-size:20px;padding:0}
.hcard .no{position:absolute;right:14px;top:10px;font-size:28px;font-weight:700;color:#e4ddd0}.hcard p{margin:4px 0}
.hcard .stat{margin-top:auto;padding-top:8px;font-size:13px;color:var(--accent);font-weight:600}.hcard .hnext{color:var(--muted)}
[hidden]{display:none!important}
.modal{display:none;position:fixed;inset:0;background:rgba(30,25,20,.45);z-index:50;align-items:flex-start;justify-content:center;padding:40px 12px;overflow:auto}
.modal:target,.modal.open{display:flex}.mbox{background:var(--bg);border-radius:8px;max-width:620px;width:100%;padding:16px 20px;position:relative;box-shadow:0 8px 30px rgba(0,0,0,.25)}
.mbox.wide{max-width:980px}.mbox h2{margin-top:0}.mbox .mx{position:absolute;right:16px;top:12px}.mbox textarea{min-height:140px;font:14px/1.5 inherit}
.hfig{margin:8px 0}.hfig img{max-width:100%;border:1px solid var(--line);border-radius:4px}.hlist li{margin:4px 0}
.hlist li::marker{font-weight:700;color:#c0392b}
.stepbar{display:flex;gap:0;margin:10px 0 14px;flex-wrap:wrap}.stepbar>a,.stepbar>span{flex:1;min-width:150px;padding:8px 12px;border:1px solid var(--line);
 background:#f6f3ec;text-decoration:none;color:var(--fg);font-size:14px;margin-right:-1px}
.stepbar .done{background:#e3f1e5}.stepbar .now{background:#fff;border-color:var(--accent);box-shadow:inset 0 -3px 0 var(--accent);font-weight:600;position:relative}
.stepbar .no{display:inline-block;width:20px;height:20px;border-radius:10px;background:#d8d2c6;color:#fff;text-align:center;font-size:12px;line-height:20px;margin-right:6px}
.stepbar .done .no{background:#6a9f72}.stepbar .now .no{background:var(--accent)}
.stepnav{display:flex;justify-content:space-between;margin:16px 0}
@media (max-width:820px){.homecards{flex-direction:column}.harrow{transform:rotate(90deg)}header form.q input{width:140px}}
"""


# 프록시가 보안 머리(Referrer-Policy · X-Frame-Options)를 아래로 넘기지 않으므로 쪽 안에 둔다: 바깥으로 주소를 흘리지 않고,
# 다른 쪽의 틀(iframe) 안에서는 열리지 않게(클릭재킹)
HEAD_SAFE = ('<meta name="referrer" content="no-referrer">'
             "<script>if(top!==self){try{top.location=self.location.href}catch(e){document.documentElement.style.display='none'}}</script>")


VERSION = "0.12.5"
# 쪽(v0.8.0, D-0011 · D-0012): 홈의 카드 넷이 차례로 등록 → 장면 작업 → 검수 → 결과. 쪽마다 주소 앞머리(/reg · /work · /qa · /kg).
# 화면마다 주인 쪽이 있고(owner), 쪽 안에서는 다른 쪽 주인 화면으로 가는 링크가 없다(page()가 글로 바꾼다). 옆 쪽으로는 홈을 거쳐 간다.
SIDES = {"reg": "등록", "work": "장면 작업", "qa": "검수", "kg": "결과"}
SIDE_RE = re.compile(r"/(reg|work|qa|kg)(?=/|$)")
TABS = {
    "reg": [("/nodes/new", "노드 만들기"), ("/inputs/evidence", "근거 자료"), ("/scout", "장면 가져오기"), ("/exemplars", "사료 기준 쓰기")],
    "work": [("/inputs", "장면 목록")],
    "qa": [("/review", "할 일"), ("/review/approve", "승인"), ("/review/evidence", "근거 찾기"), ("/reviews", "판정 모음"),
           ("/proposals", "제안 모음")],
    "kg": [("/graph", "한눈에"), ("/graph/view", "시각화"), ("/graph/places", "장소 계층"), ("/graph/rituals", "의례 나무"),
           ("/sparql", "SPARQL"), ("/schema", "스키마"), ("/download", "내려받기")],
}
# 관리(관리자만 메뉴에 보임. 화면은 지금처럼 로그인한 누구나 열 수 있다) · 안내: 어느 쪽에서나 그 쪽 안에서 열린다
ADMIN_TABS = [("/status", "요약"), ("/jobs", "작업"), ("/cost", "비용"), ("/changes", "바뀐 기록"), ("/checks", "점검"),
              ("/data", "데이터"), ("/inputs/all", "모두(표)"), ("/feedback", "건의 목록")]
HELP_TABS = [("/help", "사용법"), ("/help/steps", "세부 절차"), ("/help/terms", "용어"), ("/help/video", "따라 하기 영상"),
             ("/help/gojong", "고종 즉위 따라 하기"), ("/help/wedding", "왕실 혼례 따라 하기"),
             ("/help/history", "판 기록")]   # v0.12.1: 따라 하기 영상(D-0030) · v0.12.3: 판 기록(D-0032)
# 쪽 안의 탭 가운데 어느 것이 켜지나: 탭 주소의 가장 긴 앞이 맞는 것, 아니면 아래의 갈음
_TAB_ALIAS = {
    "reg": {"/graph/places": "/nodes/new", "/graph/rituals": "/nodes/new", "/nodes/": "/nodes/new", "/upload": "/scout",
            "/input/": "/inputs/evidence", "/exemplar/": "/exemplars"},
    "work": {"/input/": "/inputs"},
    "qa": {"/input/": "/review", "/exemplar/": "/review/approve"},
    "kg": {"/vocab": "/schema", "/files/": "/download"},
}
# 주인 쪽(앞이 맞는 첫 줄). ""는 함께 쓰는 화면(들어온 쪽의 메뉴로 보임)
_OWNER = (("/nodes/new", "reg"), ("/inputs/evidence", "reg"), ("/upload", "reg"), ("/scout", "reg"), ("/exemplars", "reg"),
          ("/inputs/all", ""), ("/inputs/delete", ""), ("/inputs", "work"),
          ("/review", "qa"), ("/reviews", "qa"), ("/proposals", "qa"),
          ("/graph/places", ""), ("/graph/rituals", ""), ("/graph", "kg"), ("/sparql", "kg"), ("/schema", "kg"), ("/vocab", "kg"),
          ("/download", "kg"))
# 쪽 앞머리를 붙이지 않는 주소: 홈 · 로그인 · 정적 파일 · API · 그림 · 파일 받기
_NOSIDE = ("/static/", "/api/", "/login", "/logout", "/favicon.ico", "/img/", "/src/", "/images/", "/raw/", "/feedback.csv",
           "/session/", "/download/tric-kg_", "/media/")
_NOSIDE_RE = re.compile(r"/scout/\d+/img/.*|/index\.html|/")   # v0.8.2: 되살리기 화면(/data/restore/<백업>)은 쪽 안에서 연다
ADMIN_PAGES = ("/status", "/jobs", "/job/", "/cost", "/changes", "/checks", "/data", "/inputs/all", "/inputs/delete", "/feedback")


def _under(path: str, pre: str) -> bool:
    return path == pre or path.startswith(pre + "/")


def _target_ids() -> set[str]:
    """분석 대상인 자료(장면 작업 쪽의 주인). 요청 하나에서 한 번만 센다."""
    got = getattr(_req, "target_ids", None)
    if got is None:
        app = getattr(_req, "app", None)
        got = {x["id"] for x in app.inputs.all() if x["graph"] or input_target(x["meta"])} if app else set()
        _req.target_ids = got
    return got


def owner(path: str) -> str | None:
    """화면의 주인 쪽: 'reg' · 'work' · 'qa' · 'kg', 함께 쓰는 화면은 '', 쪽이 없는 주소(홈 · 정적 파일 · API 등)는 None."""
    if path.startswith(_NOSIDE) or _NOSIDE_RE.fullmatch(path):
        return None
    m = re.match(r"/input/([A-Za-z0-9-]+)(/[a-z-]+)?", path)
    if m:
        sub = m.group(2) or ""
        if sub in ("/item", "/claim"):
            return "qa"
        if sub == "/compare":
            return "work"
        return "work" if m.group(1) in _target_ids() else "reg"  # 쓰임에서 대상을 빼면 근거 자료(등록 쪽)가 된다
    m = re.fullmatch(r"/exemplar/M1-\d{2,4}(/[a-z]+)?(/.*)?", path)
    if m:
        return {"": "", "/v": "", "/edit": "", "/decide": "qa"}.get(m.group(1) or "", "reg")  # 고치기는 승인자도 검수 쪽에서 한다
    for pre, side in _OWNER:
        if _under(path, pre):
            return side
    return ""


def cur_side() -> str | None:
    return getattr(_req, "side", None)


def side_of(path: str) -> str:
    """이 주소에 붙일 쪽 앞머리('/reg' 꼴, 없으면 빈 글): 주인 쪽, 함께 쓰는 화면이면 지금 쪽."""
    if not path.startswith("/") or SIDE_RE.match(path):
        return ""
    o = owner(re.split(r"[?#]", path, maxsplit=1)[0])
    if o is None:
        return ""
    side = o or cur_side()
    return "/" + side if side else ""


def url(path: str) -> str:
    """앱 안의 주소('/cut/S1-01' 꼴)에 프록시 앞머리와 쪽 앞머리를 붙인다. 링크 · 폼 action · Location · 정적 파일 모두 이것으로
    (쿠키 Path는 프록시 앞머리만)."""
    return prefix() + side_of(path) + path


_A_RE = re.compile(r"<a\b[^>]*?\bhref=(?:'([^']*)'|\"([^\"]*)\")[^>]*>(.*?)</a>", re.S)
_CLS_RE = re.compile(r"\bclass=(?:'([^']*)'|\"([^\"]*)\")")


def strip_cross(html_: str, side: str | None) -> str:
    """쪽 안에서 다른 쪽 주인 화면으로 가는 링크를 글로 바꾼다(D-0011: 옆 쪽으로는 홈을 거쳐서만). 홈 · 쪽 없는 화면에서는 그대로."""
    if not side:
        return html_
    pre = re.compile(re.escape(prefix()) + r"/(reg|work|qa|kg)(?=[/?#]|$)")

    def rep(m):
        mm = pre.match(m.group(1) if m.group(1) is not None else m.group(2))
        if mm and mm.group(1) != side:
            name = E(SIDES[mm.group(1)])
            tip = f"{name} 메뉴의 화면(홈에서 {josa(name, '으로/로')})"
            cm = _CLS_RE.search(m.string, m.start(), m.start(3))
            cls = (cm.group(1) or cm.group(2) or "") if cm else ""
            if "tile" in cls.split():  # 요약 타일은 상자 꼴을 지키고 링크만 뺀다(건너는 자리의 글을 상자 안에)
                return f"<div class='{cls} xs' title='{tip}'>{m.group(3)}<span class='xh'>홈 › {name}에서</span></div>"
            return f"<span class='xs' title='{tip}'>{m.group(3)}</span>"
        return m.group(0)
    return _A_RE.sub(rep, html_)


def cross_note(side: str, what: str) -> str:
    """쪽을 건너는 자리의 글(링크 없이): 예) 검수 대기 3건 · 홈 > 검수에서."""
    return f"<span class='xnote'>{what} · 홈 &gt; {E(SIDES[side])}에서</span>"


def _tab_on(tabs: list[tuple[str, str]], path: str, alias: dict[str, str]) -> str:
    best = max((h for h, _ in tabs if _under(path, h)), key=len, default="")
    if best:
        return best
    return next((v for k, v in alias.items() if path == k or (k.endswith("/") and path.startswith(k))), "")


def menu_html(path: str) -> tuple[str, str]:
    """머리줄의 쪽 이름과 탭 줄. 관리 화면은 관리 탭(관리자), 안내는 안내 탭, 그 밖에는 그 쪽의 탭."""
    side = cur_side()
    head = (f"<a class='home' href='{U('/')}'>TRIC 지식그래프</a>"
            + (f"<span class='crumb'>›</span><a class='sidename' href='{E(prefix())}/{side}'>{E(SIDES[side])}</a>" if side else ""))
    s = session()
    if any(_under(path, p) or path.startswith(p) and p.endswith("/") for p in ADMIN_PAGES) and s and sees_admin(s):
        tabs = ADMIN_TABS
    elif _under(path, "/help"):
        tabs = [t for t in HELP_TABS if t[0] not in help_hidden()]
    elif side:
        tabs = TABS[side]
    else:
        return head, ""
    on = _tab_on(tabs, path, _TAB_ALIAS.get(side or "", {}) if tabs is TABS.get(side or "") else {})
    return head, ("<nav class='tabs'>" + "".join(f'<a href="{U(h)}"{" class=on" if h == on else ""}>{E(t)}</a>' for h, t in tabs)
                  + "</nav>")


def running_jobs() -> tuple[int, int]:
    """(도는 · 기다리는 작업, 승인 대기)."""
    app = getattr(_req, "app", None)
    if app is None:
        return 0, 0
    js = app.jobs.all()
    return sum(1 for j in js if j["state"] in ("기다림", "도는 중")), sum(1 for j in js if j["state"] == "승인 대기")


def site_note() -> str:
    """맨 아래 줄에 붙는 이 사이트의 꼴(견본, v0.8.4): 키 없이 열림 · LLM을 부르지 않음."""
    from pipeline import llm
    app = getattr(_req, "app", None)
    return ((" · 견본: 키 없이 누구나 쓸 수 있음" if app is not None and app.open_as else "")
            + (" · LLM을 부르지 않음" if llm.off() else ""))


def page(title: str, body: str) -> bytes:
    s = session()
    path = getattr(_req, "path", "/")
    side = cur_side()
    who = head = script = flash = boxes = ""
    if s is not None:
        left = _req.app.auth.left(s)
        warn = left < SESSION_WARN
        run, wait = running_jobs()
        jobs_ = ""
        if run or (wait and is_admin(s.alias)):
            jobs_ = (f"<a class='jobs' href='{U('/jobs')}'>작업 {run}개 진행 중" + (f" · 승인 대기 {wait}" if wait and is_admin(s.alias) else "")
                     + "</a>")
        admin = ""
        if sees_admin(s):   # v0.9.2: 열린 사이트의 손님에게도 보인다(화면만, 단추는 화면마다 그대로 관리자만)
            admin = ("<details class='admin'><summary>관리</summary><div>"
                     + "".join(f"<a href='{U(h)}'>{E(t)}</a>" for h, t in ADMIN_TABS) + "</div></details>")
        if s.guest:   # 열린 사이트의 손님(v0.8.4): 남은 시간 · 연장 · 로그아웃이 없다. 키가 있는 사람(관리자)은 로그인한다
            who = (f"<span class='who'>{jobs_}<b title='키 없이 들어온 사람(견본)'>{E(s.alias)}</b>"
                   f"<a class='hb' href='#help-box' data-box='help-box'>도움말</a><a class='hb' href='#fb-box' data-box='fb-box'>건의</a>"
                   f"{admin}<a class='hb' href='{U('/login')}'>키로 로그인</a></span>")
        else:
            who = (f"<span class='who'>{jobs_}<b>{E(s.alias)}</b><span id='session-left' data-left='{left}' data-login='{U('/login')}'>"
                   f"남은 시간 {left // 3600}:{left % 3600 // 60:02d}</span>"
                   f"<form method='post' action='{U('/session/extend')}' class='inline' id='session-extend'{'' if warn else ' hidden'}>"
                   f"<input type='hidden' name='csrf' value='{E(s.csrf)}'><input type='hidden' name='back' value='{E(_req.page or '/')}'>"
                   "<button type='submit' title='지금부터 3시간으로'>연장</button></form>"
                   f"<a class='hb' href='#help-box' data-box='help-box'>도움말</a><a class='hb' href='#fb-box' data-box='fb-box'>건의</a>"
                   f"{admin}<form method='post' action='{U('/logout')}' class='inline'><input type='hidden' name='csrf' value='{E(s.csrf)}'>"
                   "<button type='submit'>로그아웃</button></form></span>")
        head = f"<meta name='csrf' content='{E(s.csrf)}'>"
        script = f"<script src='{U('/static/app.js')}'></script>"
        if s.flash:  # 방금 한 일의 알림(저장 · 작업 넣음 등). 한 번 보이고 지운다
            text, link, *lab = s.flash
            s.flash = None
            flash = f"<div class='flash'>{E(text)}" + (f" <a href='{U(link)}'>{E(lab[0] if lab else '보기')}</a>" if link else "") + "</div>"
        boxes = help_box(path, side) + fb_box()
        flash += lock_band(path)
    links, tabs = menu_html(path)
    nav = (f'<header>{links}'
           f'<form class="q" method="get" action="{U("/search")}"><input name="q" placeholder="노드 · 덤프 찾기" aria-label="검색">'
           f'<button type="submit">찾기</button></form>{who}</header>{tabs}')
    # 맨 아래의 판 번호는 안내 > 판 기록으로(v0.12.3, D-0032)
    foot = (f"<div class='pagefoot'>TRIC 지식그래프 <a href='{U('/help/history')}' title='판 기록'>v{VERSION}</a>"
            f" · 시연용 · 판정은 사람이 합니다{site_note()}</div>")
    main = strip_cross(flash + body, side)
    return (f'<!doctype html><html lang="ko"><head><meta charset="utf-8"><meta name="viewport" '
            f'content="width=device-width,initial-scale=1"><title>{E(title)}</title>{head}{HEAD_SAFE}<style>{CSS}</style></head>'
            f'<body>{nav}<main>{main}</main>{boxes}{foot}{script}</body></html>').encode("utf-8")


SESSION_WARN = 600  # 끝 10분 전부터 연장 단추(D-0012)


def fb_box() -> str:
    """건의 상자(D-0012): 머리줄 「건의」로 어느 화면에서나 연다. 지금 화면 주소가 함께 간다. 보내도 화면을 떠나지 않는다(app.js가
    fetch로 보냄, 스크립트가 없으면 폼으로 보내고 이 화면으로 돌아온다)."""
    s = session()
    return (f"<div class='modal' id='fb-box' role='dialog' aria-label='건의'><div class='mbox'>"
            f"<a class='mx' href='#' data-close>닫기</a><h2>건의</h2>"
            f"<p class='muted small'>고칠 것, 바라는 것, 이상한 것을 적어 주세요. 이 화면의 주소가 함께 갑니다. 로그인한 사람 모두가 보고, 상태는 관리자가 바꿉니다.</p>"
            f"<form method='post' action='{U('/feedback')}' class='fbbox'>"
            f"<input type='hidden' name='csrf' value='{E(s.csrf)}'><input type='hidden' name='page' value='{E(_req.page or '/')}'>"
            "<textarea name='text' maxlength='5000' required placeholder='무엇이 어떻게 이상한지, 무엇을 바라는지'></textarea>"
            f"<p><button type='submit' class='btn'>보내기</button> <span class='fb-msg small'></span>"
            f"<a class='small' style='float:right' href='{U('/feedback')}'>지난 건의 보기</a></p></form></div></div>")


# ---------- 화면 도움말(D-0012) ----------
# 화면마다 server/도움말/<열쇠>.md에 미리 쓴 해설과 static/help-<열쇠>.webp(번호 상자를 그려 찍은 그림, 도구/도움말-찍기.mjs).
# 글의 꼴: "# 제목", "안내: <웹 안내의 주소>"(없어도 됨), 문단, "1. `CSS 선택자` 해설"(선택자는 그림 찍기만 쓰고 화면에는 내지 않음)

HELP_DIR = Path(__file__).resolve().parent / "도움말"
_HELP_KEYS = (  # (주소 꼴, 쪽(None이면 아무 쪽), 열쇠)
    (r"/", None, "home"), (r"/nodes/new", None, "reg-nodes-new"),
    (r"/graph/places", "reg", "reg-places"), (r"/graph/rituals", "reg", "reg-rituals"),
    (r"/graph/places", None, "kg-places"), (r"/graph/rituals", None, "kg-rituals"),
    (r"/inputs/evidence", None, "reg-evidence"), (r"/upload", None, "reg-upload"), (r"/scout", None, "reg-scout"),
    (r"/scout/\d+", None, "reg-scout-one"), (r"/scout/\d+/llm", None, "llm-log"),
    (r"/exemplars", None, "reg-exemplars"), (r"/exemplars/new", None, "reg-exemplar-new"),
    (r"/exemplar/M1-\d+/edit", None, "reg-exemplar-new"), (r"/exemplar/M1-\d+(/v/\d+)?", "qa", "qa-exemplar"),
    (r"/exemplar/M1-\d+(/v/\d+)?", None, "exemplar"), (r"/exemplar/M1-\d+/delete", None, "exemplar"),
    (r"/inputs", None, "work-scenes"), (r"/input/[A-Za-z0-9-]+/item/\d+", None, "qa-item"),
    (r"/input/[A-Za-z0-9-]+/item/\d+/replace", None, "qa-replace"), (r"/input/[A-Za-z0-9-]+/compare/M1-\d+", None, "work-compare"),
    (r"/input/[A-Za-z0-9-]+/llm", None, "llm-log"), (r"/input/[A-Za-z0-9-]+/delete", None, "input-delete"),
    (r"/input/[A-Za-z0-9-]+", "reg", "reg-evidence-one"), (r"/input/[A-Za-z0-9-]+", None, "work-scene"),
    (r"/review", None, "qa-todo"), (r"/review/approve", None, "qa-approve"), (r"/review/evidence", None, "qa-evidence"),
    (r"/review/evidence/[A-Za-z0-9-]+", None, "qa-evidence-one"), (r"/reviews", None, "qa-reviews"),
    (r"/proposals", None, "qa-proposals"), (r"/proposals/[A-Za-z0-9-]+", None, "qa-proposal"),
    (r"/graph", None, "kg-graph"), (r"/graph/view", None, "kg-view"), (r"/sparql", None, "kg-sparql"),
    (r"/schema(/\d+)?", None, "kg-schema"), (r"/download", None, "kg-download"),
    (r"/id/[A-Za-z0-9-]+(/images)?", None, "node"), (r"/search", None, "search"), (r"/help(/[a-z]+)?", None, "help"),
    (r"/feedback(/\d+)?", None, "feedback"), (r"/status", None, "admin-status"), (r"/jobs", None, "admin-jobs"),
    (r"/job/\d+", None, "admin-job"), (r"/cost", None, "admin-cost"), (r"/changes", None, "admin-changes"),
    (r"/checks", None, "admin-checks"), (r"/data(/.*)?", None, "admin-data"), (r"/inputs/all", None, "admin-all"),
    (r"/inputs/delete", None, "admin-data"),
)
_help_cache: dict[str, tuple[float, dict]] = {}


def help_key(path: str, side: str | None) -> str:
    for pat, sd, key in _HELP_KEYS:
        if (sd is None or sd == side) and re.fullmatch(pat, path):
            return key
    return ""


def help_doc(key: str) -> dict | None:
    p = HELP_DIR / f"{key}.md"
    if not key or not p.is_file():
        return None
    mt = p.stat().st_mtime
    got = _help_cache.get(key)
    if got and got[0] == mt:
        return got[1]
    d = {"title": "", "guide": "", "lead": [], "items": [], "path": "", "who": ""}
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.rstrip()
        m = re.match(r"(\d+)\. `([^`]+)` (.+)", line)
        if m:
            d["items"].append((int(m.group(1)), m.group(2), m.group(3)))
        elif line.startswith("# ") and not d["title"]:
            d["title"] = line[2:].strip()
        elif line.startswith("안내: ") and not d["guide"]:
            d["guide"] = line[4:].strip()
        elif line.startswith(("주소: ", "누구: ")):  # 그림 찍기(도구/도움말-찍기.mjs)가 쓰는 줄: 열 화면 · 누구로
            d["path" if line.startswith("주소") else "who"] = line[4:].strip()
        elif line and not d["items"]:
            d["lead"].append(line)
    _help_cache[key] = (mt, d)
    return d


def _inline(t: str) -> str:
    """도움말 글의 **굵게** · `글자`만."""
    t = E(t)
    t = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", t)
    return re.sub(r"`(.+?)`", r"<code>\1</code>", t)


def help_keys() -> list[str]:
    """도움말 글이 있어야 할 열쇠 모두(장면 화면은 단계마다)."""
    out = []
    for _, _, k in _HELP_KEYS:
        more = {"work-scene": [f"{k}-{n}" for n in range(1, len(SCENE_STEPS) + 1)], "reg-scout-one": [k, k + "-start"]}
        for x in more.get(k, [k]):
            if x not in out:
                out.append(x)
    return out


def help_box(path: str, side: str | None) -> str:
    key = help_key(path, side) + getattr(_req, "help_suffix", "")  # 장면 화면은 단계마다(view_input이 둔다)
    d = help_doc(key)
    img = next((f"help-{key}.{x}" for x in ("webp", "png") if key and (STATIC / f"help-{key}.{x}").is_file()), "")
    body = ""
    if d:
        body += f"<h2>도움말: {E(d['title'])}</h2>"
        body += "".join(f"<p>{_inline(x)}</p>" for x in d["lead"])
        if img:
            body += (f"<figure class='hfig'><img src='{U('/static/' + img)}' alt='이 화면의 그림(번호 상자)' loading='lazy'>"
                     "<figcaption class='muted small'>고종 즉위 따라 하기 자료로 찍은 그림입니다.</figcaption></figure>")
        if d["items"]:
            body += "<ol class='hlist'>" + "".join(f"<li value='{n}'>{_inline(t)}</li>" for n, _, t in d["items"]) + "</ol>"
    else:
        body += "<h2>도움말</h2><p class='muted'>이 화면의 도움말은 아직 없습니다.</p>"
    guide = d["guide"] if d and d["guide"] else "/help"
    body += (f"<p class='small'>더 자세히: <a href='{U(guide)}'>이 화면의 안내</a> · <a href='{U('/help/steps')}'>세부 절차</a> · "
             f"<a href='{U('/help/terms')}'>용어</a></p>")
    return (f"<div class='modal' id='help-box' role='dialog' aria-label='도움말' data-key='{E(key)}'><div class='mbox wide'>"
            f"<a class='mx' href='#' data-close>닫기</a>{body}</div></div>")


def bare_page(title: str, body: str) -> bytes:
    """로그인 화면처럼 위 메뉴 · 건의 칸이 없는 쪽."""
    return (f'<!doctype html><html lang="ko"><head><meta charset="utf-8"><meta name="viewport" '
            f'content="width=device-width,initial-scale=1"><title>{E(title)}</title>{HEAD_SAFE}<style>{CSS}</style></head>'
            f'<body><main>{body}</main></body></html>').encode("utf-8")


def conf_badge(c: str) -> str:
    return f'<span class="badge b-{E(c)}">{E(c)}</span>' if c else ""


def aks_link(url: str) -> str:
    if not url:
        return '<span class="badge b-none">근거 후보 없음</span>'
    return f'<a href="{H(url)}" target="_blank" rel="noopener noreferrer">{E(db_name(url))}</a>'


# ---------- 스키마로 읽는 이름(결정 51 · 67) ----------

OLD_MEDIA = {"영상", "컷", "이미지"}  # 스키마 판 1 전의 결과(옛 out/)도 깨지지 않게


def is_media(sub: str) -> bool:
    return SCHEMA.is_media(sub) or sub in OLD_MEDIA


def sub_name(sub: str) -> str:
    """하위 클래스의 화면 이름. 모범 예시는 화면에서 사료 기준으로 부른다(D-0011, 그래프의 값은 그대로)."""
    return "사료 기준" if sub == "모범 예시" else SCHEMA.display_name(sub)


def sub_prefix(sub: str, nid: str = "") -> str:
    p = (SCHEMA.subclasses().get(sub) or {}).get("prefix", "")
    return p[0] if p else (nid[:1] if nid else "")


def counted(n: dict) -> bool:
    """수에 드는 노드: 매체가 아니고, 제안 · 그만 씀이 아닌 것(결정 56 · 64: 제안은 점선, 수에서 뺌)."""
    return not is_media(n["subclass"]) and n.get("상태", "") in ("", "정식")


def status_badge_node(n: dict) -> str:
    st = n.get("상태", "")
    if st == "제안":
        return " <span class='badge b-prop' title='선택지 없음: 사람이 받아들이기 전의 노드(점선, 수에서 뺌)'>제안</span>"
    if st == "그만 씀":
        return " <span class='badge b-old'>그만 씀</span>"
    return ""


def node_link(nid: str, nodes: dict, show_id: bool = True) -> str:
    n = nodes.get(nid)
    if not n:
        return E(nid)
    return (f"<a href='{U('/id/' + nid)}'>{E(n['name'])}</a>" + (f" <span class='muted small'>{E(nid)}</span>" if show_id else "")
            + status_badge_node(n))


def ids_to_names(v: str, nodes: dict) -> str:
    """입은_사람 · 속한_것: 노드 id면 이름으로, 아니면 글 그대로."""
    out = []
    for x in filter(None, (s.strip() for s in (v or "").replace(",", ";").split(";"))):
        out.append(node_link(x, nodes, show_id=False) if x in nodes else E(x))
    return " · ".join(out)


def extra_cells(e: dict, nodes: dict) -> str:
    """depicts의 덧칸(색 · 착용 신분 · 속한 것 · 그림 주제)을 한 칸에."""
    parts = []
    if e.get("색"):
        parts.append("색 " + E(e["색"].replace(";", " · ")))
    if e.get("입은_사람"):
        parts.append("입은 · 쓴 사람 " + ids_to_names(e["입은_사람"], nodes))
    if e.get("속한_것"):
        parts.append("속한 것 " + ids_to_names(e["속한_것"], nodes))
    if e.get("그림_주제"):
        parts.append("그림 주제 " + E(e["그림_주제"]))
    return "<br>".join(parts)


def reg_work(reg: dict) -> dict:
    return reg.get("work") or reg.get("video") or {}


def reg_scene(reg: dict) -> dict:
    return reg.get("scene") or reg.get("cut") or {}


def span_text(m: dict) -> str:
    """장면의 구간 글. 구간을 적지 않았으면 프레임 타임코드의 처음~끝(v0.8.2, 빈 물결표 대신). m: 올린 meta 또는 등록 결과
    (images에 timecode)."""
    a, b, guess = inputs.scene_span({**m, "files": m.get("files") or m.get("images") or []})
    if not a and not b:
        return "구간 없음"
    return f"{a}~{b}" + ("(프레임 시각)" if guess else "")


def reg_topic(reg: dict) -> list[str]:
    return reg.get("topic") or reg.get("scene_type") or []


def topic_badges(reg: dict) -> str:
    return "".join(f"<span class='badge'>{E(t)}</span>" for t in reg_topic(reg))


HUMAN_LABEL = {"people": "인물", "groups": "단체", "events": "사건", "places": "고유 장소", "procedure": "절차",
               "work_event": "저작이 기록한 행사"}


def human_rows(reg: dict) -> str:
    """사람 칸(meta.json에 사람이 적은 것, 결정 65 · 71). LLM에는 넣지 않고, 그래프에는 검증 '입력 메타'로 든다."""
    h = reg.get("human") or {}
    rows = []
    for k, lab in HUMAN_LABEL.items():
        v = h.get(k)
        if not v:
            continue
        if isinstance(v, list):
            v = " · ".join(x.get("name", "") if isinstance(x, dict) else str(x) for x in v)
        if k == "procedure" and h.get("procedure_basis"):
            v = f"{v} ({h['procedure_basis']})"
        rows.append(f"<div>{lab}</div><div>{E(str(v))}</div>")
    return "".join(rows)


# ---------- 전체 ----------

def judge_badge(e: dict, t: dict) -> str:
    """검수 단위 목록의 판정 칸."""
    kind = reviews.judged_kind(t.get("subclass", ""))
    if kind is None:
        return "<span class='muted small'>판정 안 함</span>"
    v = e.get("판정", "")
    if not v:
        return "<span class=muted>미판정</span>"
    return f"<span class='badge b-{E(v.replace(' ', ''))}'>{E(reviews.label(kind, v))}</span>"


def judge_progress(c: dict) -> tuple[int, int]:
    """(판정한 것, 판정할 것): 판정하는 하위 클래스로 가는 검수 단위만 센다."""
    items = [e for e in depicts_items(c) if reviews.judged_kind(c["nodes"].get(e["target"], {}).get("subclass", ""))]
    return sum(1 for e in items if e.get("판정")), len(items)


ACTIVE = ("승인 대기", "기다림", "도는 중")
PHASE_CLASS = {"분석 전": "", "승인 대기": "b-추정", "분석 중": "b-추정", "분석 실패": "b-차이", "검수 전": "b-meta", "검수 중": "b-meta",
               "검수 끝": "b-확실", "근거 자료": "", "등록 전": ""}


def input_states() -> dict[str, dict]:
    """자료마다 지금 어디까지 왔나(홈 · 자료 · 검수 · 현황이 함께 쓴다). 요청 하나에서 한 번만 센다."""
    got = getattr(_req, "states", None)
    if got is not None:
        return got
    app = _req.app
    active: dict[str, dict] = {}
    for j in app.jobs.all():
        if j["state"] in ACTIVE:
            for i in j.get("inputs") or []:
                active[i] = j
    out: dict[str, dict] = {}
    for x in app.inputs.all():
        iid, m = x["id"], x["meta"]
        st = {"x": x, "target": x["graph"] or input_target(m), "job": active.get(iid), "failed": last_failed(iid),
              "judged": 0, "to_judge": 0, "next": None, "items": 0, "analyzed": False, "cut": None,
              "claim": app.claims.who(iid), "redo": []}
        if x["graph"]:
            c = load_cut(iid)
            st["cut"] = c
            if c and c["nodes"] and is_current(c):
                st["analyzed"] = True
                items = depicts_items(c)
                st["items"] = len(items)
                for k, e in enumerate(items, 1):
                    if reviews.judged_kind(c["nodes"].get(e["target"], {}).get("subclass", "")):
                        st["to_judge"] += 1
                        if e.get("판정"):
                            st["judged"] += 1
                            if evidence_since(iid, e, c["s4"].get(e["target"], {})):
                                st["redo"].append(k)  # 근거 없음으로 판정한 뒤에 근거가 생겼다: 다시 판정(결정 41)
                        elif st["next"] is None:
                            st["next"] = k
        j = st["job"]
        if j:
            st["phase"] = "승인 대기" if j["state"] == "승인 대기" else "분석 중"
        elif not st["target"]:
            st["phase"] = "근거 자료" if x["stages"].get(1) else "등록 전"
        elif not st["analyzed"]:
            st["phase"] = "분석 실패" if st["failed"] else "분석 전"
        elif st["to_judge"] and st["judged"] >= st["to_judge"] and not st["redo"]:
            st["phase"] = "검수 끝"
        else:
            st["phase"] = "검수 중" if st["judged"] else "검수 전"
        out[iid] = st
    _req.states = out
    return out


def phase_badge(st: dict) -> str:
    ph = st["phase"]
    txt = ph + (f" {st['judged']} / {st['to_judge']}" if ph in ("검수 전", "검수 중", "검수 끝") and st["to_judge"] else "")
    return f"<span class='badge {PHASE_CLASS.get(ph, '')}'>{E(txt)}</span>"


def first_todo() -> tuple[str, int] | None:
    """"이어서 검수"가 여는 항목(자료 id, 번호): 내가 맡은 장면 -> 아무도 맡지 않은 장면의 첫 미판정 항목.
    남이 맡은 장면은 건너뛴다(결정 40의 5). 그런 것만 남았으면 None."""
    s = session()
    me = s.alias if s else ""
    best = None
    for iid, st in input_states().items():
        k = st["redo"][0] if st["redo"] else st["next"]
        if not k or (st["claim"] and st["claim"] != me):
            continue
        # 근거가 새로 생겨 다시 판정할 항목을 먼저(결정 41), 그 안에서는 내가 맡은 장면을 먼저
        rank = (0 if st["redo"] else 1, 0 if me and st["claim"] == me else 1)
        if best is None or rank < best[0]:
            best = (rank, iid, k)
    return (best[1], best[2]) if best else None


def others_left() -> int:
    """남이 맡은 장면에 남은 미판정 항목 수."""
    s = session()
    me = s.alias if s else ""
    return sum(st["to_judge"] - st["judged"] for st in input_states().values() if st["claim"] and st["claim"] != me)


def claim_text(st: dict) -> str:
    """장면을 누가 맡았나(카드 · 표에 쓰는 짧은 글)."""
    s = session()
    who = st.get("claim") or ""
    if not who:
        return ""
    return "내가 맡음" if s and who == s.alias else f"{who} 맡음"


def graph_counts() -> dict:
    nodes = read_csv(OUT / "nodes.csv")
    know = [n for n in nodes if counted(n)]
    return {"nodes": len(know), "props": sum(1 for n in nodes if not is_media(n["subclass"]) and n.get("상태") == "제안"),
            "edges": len(read_csv(OUT / "edges.csv")), "at": (read_json(OUT / "check.json") or {}).get("at", "")}


def pending_graph() -> int:
    """그래프 파일(out/)에 아직 들지 않은 판정 수: 마지막으로 지은 뒤에 남긴 판정(판정 반영 작업이 저절로 넣는다)."""
    at = (read_json(OUT / "check.json") or {}).get("at", "")
    st = review_state()
    if st is None or not at:
        return 0
    return sum(1 for e in st.events if e.get("ev") in ("judge", "evidence", "attach", "compare") and e.get("t", "") > at)


def pending_keys() -> set[tuple]:
    """그래프 파일에 아직 들지 않은 판정의 관계 (씬 노드, 관계, 끝 노드): 시각화에서 점선(v0.8.0)."""
    got = getattr(_req, "pending", None)
    if got is not None:
        return got
    at = (read_json(OUT / "check.json") or {}).get("at", "")
    st = review_state()
    got = set()
    if st is not None and at:
        for ev in st.events:
            if ev.get("ev") == "judge" and ev.get("t", "") > at:
                got.add((ev.get("source", ""), ev.get("relation", ""), ev.get("target", "")))
    _req.pending = got
    return got


def view_home() -> bytes:
    """홈(D-0011 · D-0012): 카드 넷만, 차례대로. 카드를 누르면 그 쪽으로 들어간다. 옆 쪽으로는 이 홈을 거쳐 간다."""
    app = _req.app
    sts = input_states()
    scenes = [st for st in sts.values() if st["target"]]
    evid = [st for st in sts.values() if not st["target"]]
    n_before = sum(1 for st in scenes if st["phase"] in ("분석 전", "분석 실패"))
    n_run = sum(1 for st in scenes if st["phase"] == "분석 중")
    n_wait = sum(1 for st in scenes if st["phase"] == "승인 대기")   # v0.8.2: 분석 중과 따로(관리자의 시작을 기다림)
    tj, tm = sum(st["judged"] for st in scenes), sum(st["to_judge"] for st in scenes)
    n_redo = sum(len(st["redo"]) for st in scenes)
    xs = app.exemplars
    xstates = xs.states()
    ex_all = xs.all()
    ex_wait = sum(1 for m in ex_all if xstates.get(m["id"], exemplar.WAIT) == exemplar.WAIT)
    g = graph_counts()
    n_scout = len(app.scout.all()) if hasattr(app.scout, "all") else 0
    cards = [
        ("reg", "1", "등록", "노드, 근거 자료, 사료 기준을 만들고 영상에서 장면을 가져옵니다.",
         [f"근거 자료 {len(evid)}", f"사료 기준 {len(ex_all)}", f"영상 찾기 {n_scout}"],
         "가져온 장면은 장면 작업에 나타납니다."),
        ("work", "2", "장면 작업", "장면마다 사람이 아는 정보를 적고 분석합니다. 검수가 끝나면 사료 기준과 연결해 비교합니다.",
         [f"장면 {len(scenes)}", f"분석 전 {n_before}", f"분석 중 {n_run}"] + ([f"승인 대기 {n_wait}"] if n_wait else []),
         f"분석을 기다리는 장면 {n_before}개" if n_before else "분석을 기다리는 장면 없음"),
        ("qa", "3", "검수", "분석이 찾은 요소를 프레임, 근거와 비교해 판정합니다. 사료 기준도 여기서 승인합니다.",
         [f"판정 {tj} / {tm}", f"사료 기준 승인 대기 {ex_wait}"] + ([f"다시 판정 {n_redo}"] if n_redo else []),
         f"남은 판정 {tm - tj}개" if tm - tj else "남은 판정 없음"),
        ("kg", "4", "결과", "판정이 반영된 지식그래프를 보고, 질의하고, 내려받습니다.",
         [f"노드 {g['nodes']}", f"관계 {g['edges']}"] + ([f"{g['at'][5:16].replace('T', ' ')}에 생성"] if g["at"] else []),
         "판정은 자동으로 반영됩니다."),
    ]
    b = ["<h1>TRIC 지식그래프</h1>"
         "<p class='lead'>사료와 한국학중앙연구원(AKS) 자료에 근거한 전통문화 지식그래프입니다. "
         "재현 행사나 사극 같은 영상의 장면은 이 근거와 비교해 사람이 검수합니다.</p>",
         "<div class='homecards'>"]
    for i, (side, no, name, what, stats, nxt) in enumerate(cards):
        if i:
            b.append("<span class='harrow' aria-hidden='true'>→</span>")
        b.append(f"<a class='hcard' href='{E(prefix())}/{side}'><span class='no'>{no}</span><h2>{E(name)}</h2><p>{E(what)}</p>"
                 f"<p class='stat'>{' · '.join(E(x) for x in stats)}</p><p class='hnext small'>{E(nxt)}</p></a>")
    b.append("</div>")
    note = str(config()["server"].get("demo_note", "") or "").strip() if app.open_as else ""
    if note:   # v0.9.2(D-0018): 견본 홈의 안내(두 예시 · 되살리는 때 · 눌러 볼 곳). 줄마다 한 항목
        b.append("<div class='demo-note'><h2>견본 안내</h2><ul>"
                 + "".join(f"<li>{E(x.strip())}</li>" for x in note.splitlines() if x.strip()) + "</ul></div>")
    return page("TRIC 지식그래프", "".join(b))


def view_graph() -> bytes:
    nodes, edges = all_nodes(), all_edges()
    ids = scene_ids()
    regs = {iid: read_json(DATA / iid / "01_register.json") or {} for iid in ids}
    chk = read_json(OUT / "check.json") or {}
    b = ["<h1>지식그래프 한눈에</h1><p class='muted'>지금까지 분석한 장면을 모두 모은 그래프입니다"
         + (f"({E(chk['at'][:16].replace('T', ' '))}에 생성, 스키마 판 {E(str(chk.get('schema_version', '')))})" if chk.get("at") else "")
         + ".</p>"]
    n_pend = pending_graph()
    b.append(f"<p class='note small'>그래프 파일에 아직 반영되지 않은 판정이 <b>{n_pend}건</b> 있습니다. 자동으로 반영되며, "
             "시각화에서는 점선으로 보입니다.</p>" if n_pend else "<p class='small muted'>판정은 모두 그래프 파일에 반영됐습니다.</p>")
    # 상위클래스별 노드 수(제안 · 그만 씀 · 매체는 뺌)
    hist = [n for n in nodes.values() if counted(n)]
    props = [n for n in nodes.values() if not is_media(n["subclass"]) and n.get("상태") == "제안"]
    b.append("<h2>상위클래스별 노드</h2>"
             f"<p class='muted small'>정식 노드만 셉니다. <a href='{U('/proposals')}'>제안 노드 {len(props)}개</a>는 "
             "그래프에서 점선으로 보이고 수에서 뺍니다.</p><table><tr><th>상위클래스</th><th>하위(접두어)</th>"
             "<th>노드 수</th><th>AKS 주소 있음</th><th>참조한 DB</th><th>예</th><th>제안(수에서 뺌)</th></tr>")
    groups: dict[tuple, list] = {}
    for n in hist + props:
        groups.setdefault((n["class"], n["subclass"]), []).append(n)
    order = CLASS_ORDER
    for (cl, sub), ns in sorted(groups.items(), key=lambda kv: (order.index(kv[0][0]) if kv[0][0] in order else 9, kv[0][1])):
        ok = [n for n in ns if counted(n)]
        pr = [n for n in ns if not counted(n)]
        dbs = sorted({db_name(n["aks_url"]) for n in ok if n["aks_url"]})
        ex = ", ".join(E(n["name"]) for n in ok[:8]) + (" …" if len(ok) > 8 else "")
        b.append(f"<tr><td style='border-left:5px solid {CLASS_COLOR.get(cl, '#999')}'>{E(cl)}</td>"
                 f"<td>{E(sub_name(sub))}({E(sub_prefix(sub, ns[0]['id']))})</td>"
                 f"<td>{len(ok)}</td><td>{sum(1 for n in ok if n['aks_url'])}</td><td>{E(', '.join(dbs))}</td><td>{ex}</td>"
                 f"<td class='small'>{len(pr) or ''}</td></tr>")
    b.append(f"<tr><th colspan=2>합계</th><th>{len(hist)}</th><th>{sum(1 for n in hist if n['aks_url'])}</th>"
             f"<th colspan=2></th><th>{len(props)}</th></tr></table>")
    # DB별 레코드 수
    by_db: dict[str, set] = {}
    for n in hist:
        if n["aks_url"]:
            by_db.setdefault(db_name(n["aks_url"]), set()).add(n["aks_url"])
    b.append("<h2>참조한 AKS DB별 레코드 수</h2><table><tr><th>DB</th><th>레코드 수</th></tr>")
    for db, s in sorted(by_db.items(), key=lambda kv: -len(kv[1])):
        b.append(f"<tr><td>{E(db)}</td><td>{len(s)}</td></tr>")
    b.append(f"<tr><td>근거 후보 없음(검수에서 확인)</td><td>{sum(1 for n in hist if not n['aks_url'])} 노드</td></tr></table>")
    # 관계의 층
    layers: dict[str, int] = {}
    for e in edges:
        layers[e.get("층") or "(빈칸)"] = layers.get(e.get("층") or "(빈칸)", 0) + 1
    if layers:
        b.append("<h2>관계의 층</h2><p class='muted small'>‘씬 관찰’은 이 씬에서 보인 것, ‘사실’은 실존 인물, 단체, 사건, 행사에 관한 것입니다. "
                 "‘규범’은 근거가 말하는 일반 규칙, ‘매체 구조’는 저작 &gt; 씬 &gt; 프레임입니다.</p>"
                 "<table><tr><th>층</th><th>관계 수</th></tr>"
                 + "".join(f"<tr><td>{E(k)}</td><td>{v}</td></tr>" for k, v in sorted(layers.items(), key=lambda kv: -kv[1]))
                 + "</table>")
    # 장면 덩어리(v0.8.3, D-0013)
    parts = scene_parts(nodes, edges)
    if parts:
        know = lambda p: {x for x in p["nodes"] if not is_media(nodes[x]["subclass"])}  # noqa: E731
        kn = {p["iid"]: know(p) for p in parts}
        b.append(f"<h2 id='scenes'>장면별 그래프 ({len(parts)})</h2><p class='muted small'>장면마다 그 장면에서 나온 관계와 "
                 "연결된 노드를 모았습니다. "
                 "여러 장면을 함께 보려면 시각화에서 장면을 고르세요.</p>"
                 "<table><tr><th>장면</th><th>저작</th><th>지식 노드</th><th>관계</th><th>다른 장면과 함께 쓰는 노드</th><th>보기 · 받기</th></tr>")
        for p in parts:
            others = set().union(*(v for k, v in kn.items() if k != p["iid"])) if len(parts) > 1 else set()
            b.append(f"<tr><td>{E(p['name'])} <span class='muted small'>{E(p['id'])} · 자료 {E(p['iid'])}</span></td><td>{E(p['work'])}</td>"
                     f"<td>{len(kn[p['iid']])}</td><td>{len(p['edges'])}</td><td>{len(kn[p['iid']] & others)}</td>"
                     f"<td class='small' style='white-space:nowrap'><a href='{U('/graph/view?scene=' + p['iid'])}'>시각화</a> · "
                     f"<a href='{U('/sparql?node=' + p['id'])}'>SPARQL</a> · "
                     f"<a href='{U('/download/tric-kg_' + p['iid'] + '.zip')}' download>받기(zip)</a></td></tr>")
        b.append("</table>")
    # 재사용된 노드
    scene_topic, scene_input = {}, {}
    for iid in ids:
        sid = reg_scene(regs[iid]).get("id", "")
        scene_topic[sid] = reg_topic(regs[iid])
        scene_input[sid] = iid
    use: dict[str, set] = {}
    for e in edges:
        if e["relation"] == "ekc:depicts":
            use.setdefault(e["target"], set()).add(e["source"])
    reused = [(t, cs) for t, cs in use.items() if len(cs) > 1 and t in nodes and counted(nodes[t])]
    reused.sort(key=lambda x: (-len({st for c in x[1] for st in scene_topic.get(c, [])}), -len(x[1]), nodes[x[0]]["name"]))
    b.append(f"<h2>여러 장면에 나오는 노드 ({len(reused)})</h2><p class='muted small'>"
             "여러 주제의 장면에 나오는 노드를 앞에 두었습니다.</p><table><tr><th>노드</th><th>하위 클래스</th>"
             "<th>주제</th><th>씬</th></tr>")
    for t, cs in reused:
        types = sorted({st for c in cs for st in scene_topic.get(c, [])})
        links = " ".join(f"<a href='{U('/input/' + scene_input[c])}'>{E(c)}</a>" if c in scene_input else E(c) for c in sorted(cs))
        b.append(f"<tr><td>{node_link(t, nodes)}</td><td>{E(sub_name(nodes[t]['subclass']))}</td>"
                 f"<td>{E(', '.join(types))} ({len(types)})</td><td>{links}</td></tr>")
    b.append("</table>")
    return page("지식그래프", "".join(b))


def view_checks() -> bytes:
    chk = read_json(OUT / "check.json")
    b = ["<h1>점검</h1><p class='muted small'>그래프를 만들 때마다 자동으로 확인한 결과입니다. 오류는 고쳐야 하고, "
         "알림은 살펴보면 됩니다.</p>"]
    if not chk:
        b.append("<p class='muted'>아직 점검 결과가 없습니다. 분석이 한 번 끝나면 생깁니다.</p>")
        return page("점검", "".join(b))
    b.append(f"<p>{E(chk.get('at', '')[:16].replace('T', ' '))} · 스키마 판 {E(str(chk.get('schema_version', '?')))}</p>"
             "<table><tr><th>점검</th><th>결과</th></tr>")
    for c in chk["checks"]:
        res = "통과" if c["ok"] else (f"알림 {E(str(c['summary']))}" if not c["blocking"] else f"<span class='err'>오류 {E(str(c['summary']))}</span>")
        b.append(f"<tr><td>{E(c['name'])}</td><td>{res}</td></tr>")
    b.append("</table>")
    txt = OUT / "check.txt"
    if txt.exists():
        b.append(f"<h2>전문</h2><pre>{E(txt.read_text(encoding='utf-8', errors='replace'))}</pre>")
    return page("점검", "".join(b))


# ---------- 씬 ----------

def cut_svg(c: dict) -> str:
    """씬 -> 요소의 depicts와 그 밖의 관계를 그린 그림(서버에서 그린 SVG). 제안 노드는 점선."""
    nodes, edges = c["nodes"], c["edges"]
    cut_id = reg_scene(c["reg"]).get("id", "")
    dep = [e["target"] for e in edges if e["relation"] == "ekc:depicts" and e["source"] == cut_id]
    rel = other_edges(c)
    others = sorted({x for e in rel for x in (e["source"], e["target"])} - set(dep) - {cut_id})
    order = [x for x in DEPICT_ORDER if any(nodes.get(i, {}).get("class") == x for i in dep + others)]  # 그림 위의 범례
    key = lambda i: (DEPICT_ORDER.index(nodes[i]["class"]) if i in nodes and nodes[i]["class"] in DEPICT_ORDER else 9,
                     nodes.get(i, {}).get("subclass", ""), i)
    dep.sort(key=key)
    W, H = 1000, 760
    cx, cy = W / 2, H / 2
    pos = {cut_id: (cx, cy)}
    r1 = 250
    for k, i in enumerate(dep):
        a = 2 * math.pi * k / max(1, len(dep)) - math.pi / 2
        pos[i] = (cx + r1 * 1.45 * math.cos(a), cy + r1 * math.sin(a))
    r2 = 335
    for k, i in enumerate(others):
        a = 2 * math.pi * (k + .5) / max(1, len(others)) - math.pi / 2
        pos[i] = (cx + r2 * 1.4 * math.cos(a), cy + r2 * math.sin(a))
    s = [f'<svg viewBox="0 0 {W} {H}" width="100%" style="background:#fff;border:1px solid #dedbd2">',
         '<defs><marker id="ar" viewBox="0 0 10 10" refX="10" refY="5" markerWidth="6" markerHeight="6" orient="auto">'
         '<path d="M0,0L10,5L0,10z" fill="#777"/></marker></defs>']
    for i in dep:
        x, y = pos[i]
        dash = ' stroke-dasharray="4,3"' if nodes.get(i, {}).get("상태") == "제안" else ""
        s.append(f'<line x1="{cx:.0f}" y1="{cy:.0f}" x2="{x:.0f}" y2="{y:.0f}" stroke="#ccc" stroke-width="1"{dash}/>')
    for e in rel:
        if e["source"] not in pos or e["target"] not in pos:
            continue
        (x1, y1), (x2, y2) = pos[e["source"]], pos[e["target"]]
        mx, my = (x1 + x2) / 2 + (y2 - y1) * .12, (y1 + y2) / 2 - (x2 - x1) * .12
        s.append(f'<path d="M{x1:.0f},{y1:.0f} Q{mx:.0f},{my:.0f} {x2:.0f},{y2:.0f}" fill="none" stroke="#8a7f6a" '
                 f'stroke-width="1.2" marker-end="url(#ar)"><title>{E(e["relation"])} ({E(e.get("층", ""))})</title></path>')
        s.append(f'<text x="{(x1 + 2 * mx + x2) / 4:.0f}" y="{(y1 + 2 * my + y2) / 4:.0f}" font-size="9" fill="#8a7f6a" '
                 f'text-anchor="middle">{E(e["relation"].split(":")[1])}</text>')
    s.append(f'<circle cx="{cx}" cy="{cy}" r="34" fill="#2b2622"/><text x="{cx}" y="{cy + 4}" fill="#fff" font-size="12" '
             f'text-anchor="middle">{E(cut_id)}</text>')
    for i, (x, y) in pos.items():
        if i == cut_id or i not in nodes:
            continue
        n = nodes[i]
        col = CLASS_COLOR.get(n["class"], "#888")
        prop = n.get("상태") == "제안"
        dash = ' stroke-dasharray="5,3"' if prop or i not in dep else ""
        label = n["name"] if len(n["name"]) <= 9 else n["name"][:8] + "…"
        w = 16 + 12.5 * len(label)
        s.append(f'<g{" opacity=.75" if prop else ""}><title>{E(n["name"])} ({E(sub_name(n["subclass"]))}, {E(i)}'
                 f'{", 제안" if prop else ""})</title>'
                 f'<rect x="{x - w / 2:.0f}" y="{y - 13:.0f}" width="{w:.0f}" height="26" rx="13" fill="#fff" '
                 f'stroke="{col}" stroke-width="2"{dash}/><text x="{x:.0f}" y="{y + 4:.0f}" font-size="12.5" '
                 f'text-anchor="middle" fill="{col}">{E(label)}</text></g>')
    lx = 12
    for cl in order:
        s.append(f'<rect x="{lx}" y="12" width="12" height="12" fill="{CLASS_COLOR[cl]}"/>'
                 f'<text x="{lx + 16}" y="22" font-size="11">{cl}</text>')
        lx += 32 + 7 * len(cl)
    s.append(f'<text x="12" y="{H - 12}" font-size="11" fill="#777">회색 선: 씬 -depicts-> 요소 · 갈색 화살표: 그 밖의 관계(사람이 아는 정보 등) · '
             f'점선 테두리: 제안 노드, 또는 depicts 없이 관계로만 닿는 노드</text></svg>')
    return "".join(s)


def other_edges(c: dict) -> list[dict]:
    """depicts와 매체 구조(저작 > 씬 > 프레임) 말고의 관계(사람 칸 · 근거에서 온 것)."""
    nodes = c["nodes"]
    return [e for e in c["edges"] if e["relation"] != "ekc:depicts" and e.get("층") != "매체 구조"
            and not (e["relation"] == "dcterms:hasPart" and is_media(nodes.get(e["source"], {}).get("subclass", "")))]


def depicts_items(c: dict) -> list[dict]:
    cut_id = reg_scene(c["reg"]).get("id", "")
    items = [e for e in c["edges"] if e["relation"] == "ekc:depicts" and e["source"] == cut_id]
    order = DEPICT_ORDER
    cls = lambda e: c["nodes"].get(e["target"], {}).get("class", "Object")
    items.sort(key=lambda e: (c["nodes"].get(e["target"], {}).get("상태") == "제안",
                              order.index(cls(e)) if cls(e) in order else 9,
                              c["nodes"].get(e["target"], {}).get("subclass", ""), e["target"]))
    return items


def sequence_nav(iid: str, reg: dict) -> str:
    """같은 시퀀스(meta.json의 sequence, 결정 31)의 앞뒤 씬."""
    seq = reg.get("sequence") or {}
    if not seq.get("name"):
        return ""
    mates = []
    for j in scene_ids():
        r = read_json(DATA / j / "01_register.json") or {}
        s = r.get("sequence") or {}
        if s.get("name") == seq["name"]:
            mates.append((s.get("order", 0), j, r.get("title", "")))
    mates.sort()
    links = " · ".join(f"<b>{o}. {E(j)}</b>" if j == iid else f"<a href='{U('/input/' + j)}' title='{E(t)}'>{o}. {E(j)}</a>"
                       for o, j, t in mates)
    return f"<div>시퀀스</div><div>{E(seq['name'])}<br><span class='small'>{links}</span></div>"


def scene_body(iid: str, c: dict, parts: tuple = ("info", "frames", "results")) -> str:
    """장면 자료의 본문: 정보 · 프레임 · (분석이 끝났으면) 노드 · 그래프 그림 · 검수 항목 목록.
    parts로 고른 것만(장면 작업의 단계마다 나눠 보임, v0.8.0)."""
    reg = c["reg"]
    v, sc = reg_work(reg), reg_scene(reg)
    s2img = {i.get("index"): i for i in c["s2"].get("images", [])}
    base = base_verify(c["s3"])
    b = []
    if "info" in parts:
        b.append("<div class='kv'>"
                 f"<div>씬</div><div>{E(sc.get('id', ''))} · {E(span_text(reg))} {topic_badges(reg)}</div>"
             f"<div>저작</div><div><a href='{U('/id/' + v.get('id', ''))}'>{E(v.get('id', ''))}</a> · {E(v.get('title', ''))}"
             + (f" · <a href='{H(v['url'])}' target='_blank' rel='noopener noreferrer'>{E(v['url'])}</a>" if v.get("url") else "")
             + f"</div><div>작품 성격</div><div>{E(v.get('nature', ''))}</div>"
             + sequence_nav(iid, reg)
             + f"<div>씬 설명</div><div>{E(sc.get('desc', ''))} <span class='muted small'>(사람이 적은 설명, LLM에는 넣지 않음)</span></div>"
             + human_rows(reg) + "</div>")
    if "frames" in parts:
        b.append(f"<h2>프레임 ({len(reg.get('images', []))})</h2><p class='muted small'>LLM에는 이 프레임만 보냅니다. 씬 설명과 사람이 아는 정보는 보내지 않습니다.</p><div class='imgs'>")
        for im in reg.get("images", []):
            info = s2img.get(im["index"], {})
            nr = info.get("non_representational", [])
            b.append(f"<figure><a href='{img_url(iid, im['file'])}' target='_blank'><img src='{img_url(iid, im['file'])}' loading='lazy'></a>"
                     f"<figcaption><b>{E(im['id'])}</b> · {E(im['timecode'])}<br>{E(info.get('summary', ''))}"
                     + (f"<br><span title='{E(' · '.join(nr))}'>비재현 {len(nr)}건</span>" if nr else "") + "</figcaption></figure>")
        b.append("</div>")
    if "results" not in parts:
        return "".join(b)
    if c["s3"] and not is_current(c):
        b.append("<p class='err'>이 장면의 결과는 옛 스키마 판으로 만든 것이라 그래프에 싣지 않습니다. 위의 ‘분석 시작’으로 다시 분석하세요.</p>")
        return "".join(b)
    if not c["nodes"]:
        return "".join(b)
    items = depicts_items(c)
    dep_by_t = {e["target"]: (k + 1, e) for k, e in enumerate(items)}
    hist = [n for n in c["nodes"].values() if not is_media(n["subclass"])]
    n_ok = sum(1 for n in hist if counted(n))
    b.append(f"<h2>상위클래스별 개별 데이터 ({n_ok}" + (f" + 제안 {len(hist) - n_ok}" if len(hist) > n_ok else "") + ")</h2>")
    for cl in CLASS_ORDER:
        ns = sorted([n for n in hist if n["class"] == cl], key=lambda n: (n.get("상태") == "제안", n["subclass"], n["id"]))
        if not ns:
            continue
        b.append(f"<div class='cls' style='border-color:{CLASS_COLOR[cl]}'><h3>{CLASS_KO[cl]} · {sum(1 for n in ns if counted(n))}</h3>"
                 "<table><tr><th>노드</th><th>하위 클래스</th><th>관찰(LLM)</th><th>확신도</th><th>추가 칸</th><th>AKS DB · 레코드</th><th>비고</th></tr>")
        for n in ns:
            k, e = dep_by_t.get(n["id"], (None, None))
            obs = e["관찰"] if e else ""
            name = f"<a href='{U(f'/input/{iid}/item/{k}')}'>{E(n['name'])}</a>" if k else E(n["name"])
            rec = aks_link(n["aks_url"])
            if n["aks_url"]:
                ev = c["s4"].get(n["id"], {})
                cand = next((x for x in node_candidates(n["id"], ev) if x["url"] == n["aks_url"]), None)
                if cand:
                    rec += f" <span class='small'>‘{E(cand.get('headword', ''))}’</span>"
            row_cls = " class='prop'" if n.get("상태") == "제안" else ""
            conf = conf_badge(e.get("확신도", "")) if e else "<span class=small>depicts 없음</span>"
            if e and (e.get("검증") == "입력 메타" or base.get((e["source"], e["relation"], e["target"])) == "입력 메타"):
                conf = "<span class='badge b-meta'>사람이 적음</span>"  # 판정해 검증이 인간 확인이 되어도 사람 칸에서 온 것은 그대로 표시
            b.append(f"<tr{row_cls}><td>{name} <span class='muted small'>{E(n['id'])}</span>{' ' + E(n['hanja']) if n.get('hanja') else ''}"
                     f"{status_badge_node(n)}</td><td>{E(sub_name(n['subclass']))}</td><td class='small'>{E(obs)}</td><td>{conf}</td>"
                     f"<td class='small'>{extra_cells(e, c['nodes']) if e else ''}</td>"
                     f"<td>{rec}</td><td class='small muted'>{E(n.get('제안_까닭') or n.get('note', ''))}</td></tr>")
        b.append("</table></div>")
    b.append(f"<h2>이 장면의 그래프</h2><p class='small'>이 장면에 포함된 노드와 관계입니다. "
             f"<a href='{U('/download/tric-kg_' + iid + '.zip')}' download>이 장면만 받기(zip)</a> · "
             f"<a href='{U('/graph/view?scene=' + iid)}'>시각화에서 이 장면만 보기</a></p>" + cut_svg(c))
    nm = lambda i: node_link(i, c["nodes"], show_id=False) if i in c["nodes"] else E(i)
    rel = other_edges(c)
    if rel:
        b.append(f"<h3>그 밖의 관계 ({len(rel)})</h3><table><tr><th>시작</th><th>관계</th><th>끝</th><th>층</th><th>검증</th><th>근거</th></tr>")
        for e in rel:
            b.append(f"<tr><td>{nm(e['source'])}</td><td>{E(e['relation'])}</td><td>{nm(e['target'])}</td><td>{E(e.get('층', ''))}</td>"
                     f"<td class='small'>{E(e.get('검증', ''))}</td>"
                     f"<td>{aks_link(e['근거']) if e.get('근거', '').startswith('http') else E(e.get('근거', ''))}</td></tr>")
        b.append("</table>")
    jn, jm = judge_progress(c)
    b.append(f"<h2 id='items'>검수 항목 {len(items)} · 판정 {jn} / {jm}</h2>{progress_bar(iid, c, items, 0)}{LEGEND}"
             "<p class='muted small'>요소 하나가 검수 항목 하나입니다. "
             "‘선택지 없음’은 LLM이 맞는 항목을 찾지 못해 새로 제안한 것입니다."
             "</p><table><tr><th>#</th><th>요소</th><th>확신도</th><th>선택</th><th>근거 이미지</th>"
             "<th>근거 후보</th><th>판정</th><th>검증</th></tr>")
    for k, e in enumerate(items, 1):
        imgs = ", ".join(x.split("-")[-1] for x in (e.get("근거_이미지") or "").split(";") if x)
        t = c["nodes"].get(e["target"], {})
        row_cls = " class='prop'" if t.get("상태") == "제안" else ""
        b.append(f"<tr{row_cls}><td>{k}</td><td><a href='{U(f'/input/{iid}/item/{k}')}'>{E(t.get('name', e['target']))}</a> "
                 f"<span class='muted small'>{E(sub_name(t.get('subclass', '')))}</span>{status_badge_node(t)}</td>"
                 f"<td>{conf_badge(e.get('확신도', ''))}</td><td class='small'>{E(e.get('선택', ''))}</td><td class='small'>{E(imgs)}</td>"
                 f"<td>{aks_link(t.get('aks_url', '') or (e.get('근거') if (e.get('근거') or '').startswith('http') else ''))}</td>"
                 f"<td>{judge_badge(e, t)}</td><td class='small'>{E(e.get('검증', ''))}</td></tr>")
    b.append("</table>")
    m = c["s3"] or {}
    hc = m.get("human_check") or {}
    if hc and not hc.get("same", True):
        b.append(f"<p class='err'>사람이 적은 절차({E(str(hc.get('procedure_name', '')))})와 LLM이 고른 의례"
                 f"({E(', '.join(hc.get('llm_rituals', [])) or '없음')})가 다릅니다. 검수에서 확인하세요.</p>")
    if m.get("proposals"):
        b.append("<h3>선택지 없음 · 제안</h3><table><tr><th>검수 항목</th><th>제안 노드</th><th>까닭</th><th>새 범주</th><th>다시 찾은 낱말</th></tr>")
        item_of = {}
        for k, e in enumerate(items, 1):
            item_of.setdefault(e["target"], k)
        for p in m["proposals"]:
            k = item_of.get(p.get("node", ""))   # v0.8.2: 2단계의 요소 번호 대신 위 표의 항목 번호로
            first = (f"<a href='{U(f'/input/{iid}/item/{k}')}'>{k}</a>" if k else "<span class='muted'>항목 없음</span>") \
                + f" <span class='muted small'>(요소 {E(str(p.get('element', '')))})</span>"
            b.append(f"<tr><td>{first}</td><td>{node_link(p.get('node', ''), c['nodes'])}</td>"
                     f"<td class='small'>{E(p.get('reason', ''))}</td><td class='small'>{E(p.get('category', ''))}</td>"
                     f"<td class='small'>{E(search_log_text(p.get('search')))}</td></tr>")
        b.append("</table>")
    if m.get("log"):
        b.append("<h3>분석이 남긴 알림</h3><ul class='small'>" + "".join(f"<li>{E(str(x))}</li>" for x in m["log"]) + "</ul>")
    if (DATA / iid / "llm").is_dir():
        b.append(f"<p class='small'><a href='{U(f'/input/{iid}/llm')}'>이 장면에서 LLM에 실제로 보낸 것과 받은 답 보기</a></p>")
    return "".join(b)


def search_log_text(v) -> str:
    """3단계에서 다시 찾은 낱말: [{"term", "found"}] -> '활옷 차림(0) · ...'."""
    if isinstance(v, str):
        return v
    out = []
    for x in v or []:
        out.append(f"{x.get('term', '')}({x.get('found', '')})" if isinstance(x, dict) else str(x))
    return " · ".join(out)


_OPENED: dict = {"key": None, "urls": set(), "machine": {}, "nodes": {}}


def _url_key(u: str) -> str:
    return urllib.parse.unquote(html.unescape(u or "")).strip().rstrip("/")


def _evidence_files() -> dict:
    """4단계 결과(data/*/04_evidence.json · 04_verify.json)를 한 번 읽어 둔다. 파일이 바뀌면 다시 읽는다.
    urls: 실제로 열어 본(HTTP 200) 주소. machine: 노드 id -> 4단계가 고른 기계 기본 aks_url(5단계처럼 뒤의 씬이 이김)."""
    files = sorted(DATA.glob("*/04_evidence.json")) + sorted(DATA.glob("*/04_verify.json"))
    key = tuple((str(p), p.stat().st_mtime_ns) for p in files)
    if key == _OPENED["key"]:
        return _OPENED
    s: set[str] = set()
    machine: dict[str, str] = {}
    by_node: dict[str, dict] = {}
    for p in files:
        d = read_json(p) or {}
        for nid, nd in (d.get("nodes") or {}).items():
            s.update(_url_key(c["url"]) for c in nd.get("candidates") or [] if c.get("opened") is True and c.get("url"))
            machine[nid] = nd.get("aks_url") or ""
            by_node[nid] = nd
        s.update(_url_key(u["url"]) for u in d.get("urls") or [] if u.get("opened") is True and u.get("url"))
    _OPENED.update(key=key, urls=s, machine=machine, nodes=by_node)
    return _OPENED


def opened_urls() -> set[str]:
    """실제로 열어 본 주소: 4단계가 연 것과, 사람이 붙일 때 서버가 연 것(결정 41), 사람이 노드를 만들 때 서버가 열어 표제어를
    확인한 근거 주소(v0.8.2)."""
    s = set(_evidence_files()["urls"])
    st = review_state()
    if st is not None and st.attached:
        s |= {_url_key(a["url"]) for nid in st.attached for a in st.attachments(nid)}
    for c in (registry().get("concepts") or {}).values():
        src = c.get("source") or {}
        if src.get("url") and (src.get("checked") or {}).get("opened"):
            s.add(_url_key(src["url"]))
    return s


def evidence_nodes() -> dict[str, dict]:
    """노드 id -> 4단계의 결과(후보 · 자동으로 고른 것 · 글 근거). 여러 장면에 나오면 뒤 장면의 것."""
    return _evidence_files()["nodes"]


def node_candidates(nid: str, ev: dict) -> list[dict]:
    """그 노드의 AKS 근거 후보: 4단계가 찾은 것 + 사람이 찾아 붙인 것(결정 41. 붙일 때 서버가 열어 본 것이다).
    사람이 노드를 만들 때 붙여 서버가 열어 본 주소(source_url)도 넣는다(v0.12.0): 4단계를 거치지 않은 노드(맞는 노드로 바꾸기에서
    고른 사람이 만든 노드 등)는 그 주소가 4단계 후보에 없어 '근거 후보 없음'으로 보였다."""
    out = list(ev.get("candidates", []))
    cons = getattr(_req, "reg_cons", None)
    if cons is None:
        cons = _req.reg_cons = registry().get("concepts", {})
    con = cons.get(nid) or {}
    from pipeline.s5_output import source_url
    su = source_url(con)
    if su and all(x.get("url") != su for x in out):
        s, mk = con.get("source") or {}, con.get("made") or {}
        out.append({"url": su, "db": s.get("db_label") or s.get("db", ""), "headword": s.get("name", ""), "hanja": s.get("hanja", ""),
                    "excerpt": s.get("gloss", ""), "opened": True, "http_status": (s.get("checked") or {}).get("http_status", 200),
                    "via": "사람이 붙임(" + " · ".join(x for x in ("노드를 만들 때", mk.get("by", ""),
                                                                   (mk.get("at") or "")[:16].replace("T", " ")) if x) + ")",
                    "headword_differs": bool(s.get("name")) and norm_name(s.get("name", "")) != norm_name(con.get("name", ""))})
    st = review_state()
    for a in (st.attachments(nid) if st is not None else []):
        out.append({"url": a["url"], "db": a.get("db", ""), "headword": a.get("headword", ""), "hanja": a.get("hanja", ""),
                    "excerpt": a.get("excerpt", ""), "opened": True, "http_status": 200,
                    "via": f"사람이 붙임({a.get('by', '')} · {a.get('t', '')[:16].replace('T', ' ')})",
                    "headword_differs": not a.get("headword_same")})
    return out


def input_added() -> dict[str, str]:
    """자료 id -> 올린 때(요청 하나에 한 번)."""
    got = getattr(_req, "added", None)
    if got is None:
        got = _req.added = {x["id"]: x["meta"].get("added_at") or "" for x in _req.app.inputs.all()}
    return got


_VIA_INPUT = re.compile(r"근거 입력 ([A-Z]\d-\d{2}(?:-\d{1,2})?)")


def evidence_since(iid: str, e: dict, ev: dict) -> dict | None:
    """이 항목을 '근거 없음'으로 판정한 뒤에 근거가 생겼나(결정 41의 4). 생겼으면 {"t", "what"}.
    사람이 AKS 레코드를 붙였거나, 판정한 뒤에 올린 근거 자료가 이 요소에 걸린 것이다. 다시 판정하면 풀린다."""
    st = review_state()
    j = st.judgment(review_key(iid, e)) if st is not None else None
    if not j or j.get("value") != "근거 없음":
        return None
    a = st.attach_after(e["target"], int(j.get("n") or 0))
    if a:
        return {"t": a.get("t", ""), "what": f"{josa(a.get('by', ''), '이/가')} AKS 레코드 ‘{a.get('headword', '')}’"
                                             f"{particle(a.get('headword', ''), '을/를')} 붙였습니다"}
    added = input_added()
    for x in ev.get("candidates", []):
        m = _VIA_INPUT.match(x.get("via") or "")
        if m and x.get("opened") is True and added.get(m.group(1), "") > j.get("t", ""):
            return {"t": added[m.group(1)], "what": f"근거 자료 {m.group(1)}의 주소 목록에 이 요소의 레코드가 있습니다"}
    for x in ev.get("texts", []):
        if added.get(x.get("input", ""), "") > j.get("t", ""):
            return {"t": added[x["input"]], "what": f"근거 자료 {x['input']}의 글에 이 요소의 이름이 나옵니다"}
    return None


def machine_evidence() -> dict[str, str]:
    """사람이 근거를 고르지 않았을 때의 aks_url(5단계와 같은 값: 4단계가 고른 것, 없으면 사람이 만든 노드의 확인한 근거 주소)."""
    from pipeline.s5_output import machine_defaults
    return machine_defaults(registry()["concepts"], _evidence_files()["nodes"])


def human_evidence() -> set[str]:
    """기본 aks_url이 사람이 만든 노드의 확인한 근거 주소인 노드(겹침이 근거_상태를 사람 확인으로 둔다)."""
    from pipeline.s5_output import human_defaults
    return human_defaults(registry()["concepts"], _evidence_files()["nodes"])


def checked_link(url: str, inner: str) -> str:
    """화면의 바깥 링크는 4단계가 열어 본 주소만 싣는다(시연 계획 3절). 안 연 주소는 링크 없이 표지만 단다."""
    if not url:
        return inner
    if _url_key(url) in opened_urls():
        return f"<a href='{H(url)}' target='_blank' rel='noopener noreferrer'>{inner}</a>"
    return f"{inner} <span class='muted small' title='{E(url)}'>(주소 열어 보지 않음)</span>"


def round_candidates(m: dict, el_index) -> list[tuple[int, list]]:
    """3단계에서 그 요소에 보인 닫힌 선택지(왕복마다)."""
    out = []
    for r in (m or {}).get("rounds", []):
        cands = (r.get("candidates") or {}).get(f"E{el_index}")
        if cands is not None:
            out.append((r.get("round", 0), cands))
    return out


JUDGE_HELP = {
    "판정": [("일치", "이 요소가 맞고, 모습이 근거와 맞습니다."),
             ("차이", "이 요소는 맞는데 근거와 다른 데가 있습니다. 무엇이 다른지 적어 주세요."),
             ("없어야 함", "LLM은 맞게 봤지만 이 장면의 시기, 장소, 상황에 맞지 않습니다. 어느 사료나 규범, 시기에 어긋나는지 적어 주세요."),
             ("근거 없음", "이 요소는 맞는데 비교할 근거를 찾지 못했습니다."),
             ("요소가 틀림", "화면의 것은 이 요소가 아닙니다(LLM이 잘못 알아봄). 무엇으로 보이는지 적거나 아래에서 맞는 노드로 바꾸세요.")],
    "정체 확인": [("일치", "화면의 대상이 바로 이 인물(단체, 사건, 곳)입니다."),
                  ("차이", "다른 대상입니다. 누구(무엇)인지 적어 주세요."),
                  ("없어야 함", "대상은 맞지만 이 장면의 시기, 장소, 상황에 맞지 않습니다(예: 장면의 해에 아직 없던 건물). "
                                "어느 사료나 규범, 시기에 어긋나는지 적어 주세요."),
                  ("근거 없음", "이 대상인지 가릴 근거를 찾지 못했습니다.")],
}
MEMO_HINT = {"차이": "무엇이 다른지", "없어야 함": "어느 사료, 규범, 시기에 어긋나는지", "요소가 틀림": "화면의 것이 무엇으로 보이는지"}


def particle(word, pair: str) -> str:
    """낱말 뒤에 붙을 조사만(낱말과 조사 사이에 표지 · 괄호가 낄 때)."""
    w = str(word)
    return josa(w, pair)[len(w):]


def review_key(iid: str, e: dict) -> tuple:
    return (iid, e["source"], e["relation"], e["target"])


def judge_history(rows: list[dict], kind: str | None, what: str) -> str:
    if not rows:
        return ""
    out = [f"<p class='small'>{what} 이력 {len(rows)}건(마지막 것이 그래프에 반영됨)</p><table>"
           "<tr><th>#</th><th>때</th><th>누가</th><th>값</th><th>메모</th></tr>"]
    for i, r in reversed(list(enumerate(rows, 1))):
        v = r.get("value")
        val = ("판정 지우기" if v == "" else reviews.label(kind, v)) if r.get("ev") == "judge" else \
              ("고른 것 지우기(자동으로 고른 것으로)" if v is None else "맞는 것 없음" if v == "" else aks_link(v))
        if r.get("ev") == "judge" and r.get("to"):
            val += f" → 맞는 노드 {cons_name(r['to']) or r['to']}({r['to']})"
        out.append(f"<tr><td>{i}</td><td>{E(r.get('t', '')[:16].replace('T', ' '))}</td><td>{E(r.get('by', ''))}</td>"
                   f"<td>{val if r.get('ev') == 'evidence' and v else E(val)}</td><td>{E(r.get('memo', ''))}</td></tr>")
    return "".join(out) + "</table>"


def source_badge(via: str) -> str:
    """AKS 근거가 어디에서 왔나(결정 40의 4): 덤프에서 고름 · 자동 검색 · 사람이 올림 · 사람이 붙임.
    이름은 pipeline/names.py via()와 같고, 저장된 찾은 길(날것)은 마우스를 올리면 보인다(B-0038 2번)."""
    via = via or ""
    if via.startswith("사람이 붙임"):
        return (f"<span class='badge b-확실' title='{E(via)}. 사람이 AKS에서 찾아 주소를 붙였고, 서버가 그 주소를 열어 표제어를 확인했습니다'>"
                "사람이 붙임</span>")
    m = re.match(r"근거 입력 ([A-Z]\d-\d{2}(?:-\d{1,2})?)", via)
    if m:
        return (f"<a class='badge b-meta' href='{U('/input/' + m.group(1))}' "
                f"title='사람이 올린 근거 자료 {E(m.group(1))}의 주소 목록에 있던 것. {E(via)}'>사람이 올림</a>")
    if via.startswith("3단계 선택") and "조선왕조실록사전" not in via:
        return f"<span class='badge' title='받아 둔 AKS 덤프의 표제어 가운데서 분석이 고른 사전 항목. {E(via)}'>덤프에서 고름</span>"
    if via:
        return f"<span class='badge' title='분석이 민백 검색이나 실록사전에 이름으로 물어 찾은 항목. {E(via)}'>자동 검색</span>"
    return ""


def dump_gloss(name: str, url_: str) -> str:
    """받아 둔 덤프에서 그 주소의 표제어에 달린 정의 한 줄(4단계 후보에 앞부분이 비어 있을 때 쓴다)."""
    if not name or not url_:
        return ""
    try:
        from pipeline.candidates import DUMP_DBS
        from pipeline.search import search
        for r in search(name, db=DUMP_DBS, limit=10):
            if _url_key(r.get("url", "")) == _url_key(url_):
                return r.get("gloss") or ""
    except Exception:  # noqa: BLE001 - 색인이 없어도 화면은 열리게
        pass
    return ""


def clean_excerpt(x: str, n: int = 150) -> str:
    """사전 본문의 앞부분에서 위키 표지(=='''총론'''==)를 걷어 내고 줄인다."""
    x = re.sub(r"=+\s*'*[^='\n]{0,30}'*\s*=+", " ", x or "").replace("'''", "")
    x = " ".join(x.split())
    return x[:n] + ("…" if len(x) > n else "")


LEGEND = ("<div class='plegend'><span>칸 하나가 검수 항목 하나입니다.</span>"
          "<span><i style='background:#7dbb88'></i>일치</span><span><i style='background:#dc8b82'></i>차이</span>"
          "<span><i style='background:#e3a35c'></i>없어야 함</span>"
          "<span><i style='background:#b3b3b3'></i>근거 없음</span><span><i style='background:#9a72b8'></i>요소가 틀림</span>"
          "<span><i></i>아직</span><span><i style='background:#b3b3b3;outline:2px solid #d98b1f;outline-offset:-1px'></i>근거가 생김: 다시 판정</span></div>")


def progress_bar(iid: str, c: dict, items: list[dict], now: int) -> str:
    """칸 나눈 진행 막대(결정 40의 9): 항목마다 한 칸, 판정 값의 색, 지금 칸에 테두리."""
    cells = []
    for i, e in enumerate(items, 1):
        t = c["nodes"].get(e["target"], {})
        kind = reviews.judged_kind(t.get("subclass", ""))
        v = e.get("판정", "")
        if kind is None:
            cls, txt = "skip", "판정하지 않는 종류"
        elif v:
            cls, txt = "v-" + v.replace(" ", ""), reviews.label(kind, v)
            if v == "근거 없음" and evidence_since(iid, e, c["s4"].get(e["target"], {})):
                cls, txt = cls + " redo", "근거 없음으로 판정한 뒤에 근거가 생겼습니다. 다시 판정하세요."
        else:
            cls, txt = "todo", "아직 판정하지 않음"
        tip = E(f"{i}. {t.get('name', e['target'])}: {txt}")
        cells.append(f"<a href='{U(f'/input/{iid}/item/{i}')}' class='{cls}{' now' if i == now else ''}' title='{tip}' aria-label='{tip}'"
                     + (" aria-current='true'" if i == now else "") + "></a>")
    return f"<div class='pbar' id='pbar'>{''.join(cells)}</div>"


def claim_form(iid: str, who: str, back: str) -> str:
    """장면 맡기 · 놓기(결정 40의 5). 잠금이 아니라 표시다."""
    s = session()
    if s and who == s.alias:
        txt, btn, val = "내가 검수를 맡은 장면", "놓기", "0"
    elif who:
        txt, btn, val = f"{josa(who, '이/가')} 검수를 맡은 장면", "내가 넘겨받기", "1"
    else:
        txt, btn, val = "아직 아무도 검수를 맡지 않은 장면", "내가 맡기", "1"
    return (f"<form method='post' action='{U('/input/' + iid + '/claim')}' class='inline who-claim'>{csrf_field()}"
            f"<input type='hidden' name='take' value='{val}'><input type='hidden' name='back' value='{E(back)}'>"
            f"<span class='muted'>{E(txt)}</span> <button type='submit' class='quiet'>{btn}</button></form>")


def next_item(c: dict, items: list[dict], k: int) -> int | None:
    """k 다음의 아직 판정하지 않은 항목(끝까지 없으면 앞에서부터). 없으면 None."""
    def todo(i: int) -> bool:
        e = items[i - 1]
        if not reviews.judged_kind(c["nodes"].get(e["target"], {}).get("subclass", "")):
            return False
        return not e.get("판정") or bool(evidence_since(c.get("iid", ""), e, c["s4"].get(e["target"], {})))
    for i in list(range(k + 1, len(items) + 1)) + list(range(1, k)):
        if todo(i):
            return i
    return None


def evidence_pane(e: dict, t: dict, ev: dict, pickable: bool) -> str:
    """비교할 근거: AKS 레코드(열어 볼 링크 + 고르기)와 근거 자료의 글. 고르기는 판정 폼(judge-form)과 함께 저장된다."""
    st = review_state()
    nid = e["target"]
    p = st.pick(nid) if st else None
    machine = ev.get("aks_url", "") or machine_evidence().get(nid, "") or ""   # 4단계가 고른 것, 없으면 사람이 만든 노드의 확인한 주소
    seen, rows = set(), []
    cands = node_candidates(nid, ev)
    vias: dict[str, list[str]] = {}  # 같은 주소가 여러 길로 왔으면(덤프에서 고름 + 사람이 올림) 표지를 모두 단다
    for x in cands:
        b_ = source_badge(x.get("via", ""))
        if x.get("url") and b_ and b_ not in vias.setdefault(x["url"], []):
            vias[x["url"]].append(b_)
    for x in cands:
        u = x.get("url", "")
        if not u or u in seen:
            continue
        seen.add(u)
        ok = x.get("opened") is True
        on = (p is not None and p["value"] == u) or (p is None and u == machine)
        head = f"{E(x.get('headword', ''))}" + (f"({E(x['hanja'])})" if x.get("hanja") else "")
        link = (f"<a href='{H(u)}' target='_blank' rel='noopener noreferrer'><b>{head}</b> 열어 보기</a>" if ok
                else f"<b>{head}</b> <span class='badge b-none'>주소가 열리지 않아 고를 수 없음</span>")
        marks = " ".join(vias.get(u, []))
        if x.get("hanja_differs") in (True, "True"):
            marks += " <span class='badge b-none' title='사전 항목의 한자가 분석이 적은 한자와 다릅니다. 소리만 같은 다른 낱말일 수 있습니다'>한자 다름</span>"
        if x.get("headword_differs"):
            marks += " <span class='badge b-none' title='붙인 레코드의 표제어가 이 요소의 이름과 다릅니다. 사람이 같은 대상이라고 보고 붙였습니다'>표제어 다름</span>"
        if u == machine:
            marks += " <span class='badge' title='사람이 고르기 전에 분석이 근거로 삼은 것'>자동으로 고른 것</span>"
        if p is not None and p["value"] == u:
            marks += f" <span class='badge b-확실'>{E(p.get('by', ''))} 고름</span>"
        radio = (f"<input type='radio' name='pick' value='{E(u)}' form='judge-form'{' checked' if on else ''}{'' if ok else ' disabled'}> "
                 if pickable else "")
        rows.append(f"<label class='cand{'' if ok and pickable else ' off'}'>{radio}{link} "
                    f"<span class='small muted'>{E(x.get('db', ''))}</span> {marks}"
                    f"<span class='ex'>{E(clean_excerpt(x.get('excerpt') or dump_gloss(x.get('headword', ''), u), 170))}</span></label>")
    b = ["<div class='pane' id='evidence'><h3>비교할 근거: AKS 사전 항목</h3>"]
    if rows:
        if pickable:
            b.append("<p class='small muted'>이 요소에 맞는 항목 하나를 고르세요. 판정과 함께 저장됩니다.</p>")
            on = p is not None and p["value"] == ""
            rows.append(f"<label class='cand'><input type='radio' name='pick' value='none' form='judge-form'{' checked' if on else ''}> "
                        "이 가운데 맞는 것 없음</label>")
        b.append("".join(rows))
        if pickable:
            b.append("<p class='small muted'>고른 근거는 이 요소가 나오는 다른 장면에도 함께 쓰입니다.</p>")
    else:
        b.append("<p><span class='badge b-none'>근거 후보 없음</span> 사전에서 이름이 같은 항목을 찾지 못했습니다. "
                 "아래 글이나 사진으로도 가릴 수 없으면 ‘근거 없음’으로 판정하세요.</p>")
    if pickable:
        b.append(f"<p class='small'>맞는 항목이 없으면 <a href='{U('/review/evidence/' + nid)}'>이 요소의 근거 찾기</a>에서 "
                 "AKS 레코드 주소를 붙이거나 글, 사진을 근거 자료로 올리세요. 지금은 ‘근거 없음’으로 판정하고 넘어가도 됩니다. "
                 "이 요소는 근거 찾기 목록에 남습니다.</p>")
    b.append("</div>")
    if ev.get("texts"):
        b.append("<div class='pane'><h3>근거 자료의 글에 이 이름이 나온 곳</h3>")
        for x in ev["texts"]:
            name = f"{E(x['db'])} ‘{E(x['title'])}’"
            link = (f"<a href='{H(x['url'])}' target='_blank' rel='noopener noreferrer'>{name} 열어 보기</a>" if x.get("opened")
                    else f"{name} <span class='badge b-none'>주소가 열리지 않음</span>")
            b.append(f"<p>{link} <a class='badge b-meta' href='{U('/input/' + x['input'])}' title='사람이 올린 근거 자료 {E(x['input'])}의 글'>"
                     f"사람이 올림</a><br><span class='small'>{E(x['snippet'])}</span></p>")
        b.append("</div>")
    return "".join(b)


# 아래에 붙은 판단 칸(검수 판정 · 사료 기준 승인)의 접기 단추. 스크립트가 붙이며 드러낸다(스크립트가 없으면 숨은 채)
FOLD_BTN = ("<button type='button' class='quiet jfold' hidden aria-expanded='true' "
            "title='이 칸을 한 줄로 접거나 다시 펼칩니다. 이 브라우저가 기억해 다음 화면에서도 그대로입니다'>접기</button>")


def judge_panel(iid: str, k: int, e: dict, t: dict, kind: str, c: dict, items: list[dict]) -> str:
    """판정 한 번에 저장: 판정 값 + (위에서 고른) 근거. 화면 아래에 붙어 있다."""
    st = review_state()
    key = review_key(iid, e)
    cur = st.judgment(key) if st else None
    s = session()
    btns = []
    for n, (v, h) in enumerate(JUDGE_HELP[kind], 1):
        need = f" data-need-memo='{E(MEMO_HINT[v])}'" if v in reviews.NEED_MEMO else ""
        on = " cur" if cur and cur["value"] == v else ""
        btns.append(f"<button type='submit' name='value' value='{E(v)}' class='jv-{E(v.replace(' ', ''))}{on}'{need} data-key='{n}' "
                    f"data-name='{E(reviews.label(kind, v))}' "
                    f"title='키보드 {n}'><b><kbd>{n}</kbd> {E(reviews.label(kind, v))}</b><small>{E(h)}</small></button>")
    now_txt = ""
    if cur:
        now_txt = (f"<p>지금 판정: <span class='badge b-{E(cur['value'].replace(' ', ''))}'>{E(reviews.label(kind, cur['value']))}</span>"
                   f"<span class='small muted'>{E(cur.get('by', ''))} · {E(cur.get('t', '')[5:16].replace('T', ' '))}</span>"
                   + (f" → 맞는 노드 <a href='{U('/id/' + cur['to'])}'>{E(cons_name(cur['to']) or cur['to'])}</a>" if cur.get("to") else "")
                   + (f" <span class='small'>메모: {E(cur['memo'])}</span>" if cur.get("memo") else "")
                   + " <button type='submit' name='value' value='지우기' class='quiet' form='judge-form'>판정 지우기</button></p>")
    nxt = next_item(c, items, k)
    after = "저장하면 다음 항목으로 넘어갑니다." if nxt else "이 장면의 마지막 미판정 항목입니다."
    hint = "차이" if kind == "판정" else "다른 대상"
    # 접기(v0.12.4, B-0031): 낮은 화면에서 아래에 붙은 이 칸이 장면을 가리면 한 줄로 접는다. 접어도 키보드로 판정된다
    fold_note = ((f"지금 판정 ‘{reviews.label(kind, cur['value'])}’. " if cur else "")
                 + f"접어 두었습니다. 키보드 1~{len(btns)}로도 판정됩니다.")
    return (f"<form method='post' action='{U(f'/input/{iid}/item/{k}/judge')}' class='judge judge-form' id='judge-form' data-fold='judge'>"
            f"<input type='hidden' name='csrf' value='{E(s.csrf) if s else ''}'>"
            f"<input type='hidden' name='source' value='{E(e['source'])}'><input type='hidden' name='relation' value='{E(e['relation'])}'>"
            f"<input type='hidden' name='target' value='{E(e['target'])}'>"
            f"<input type='hidden' name='seen' value='{st.last_n(key) if st else 0}'>"
            f"<h2 id='judge'>{FOLD_BTN}{'정체 확인' if kind == '정체 확인' else '판정'} <span class='small muted jhint'>누르면 바로 저장됩니다(키보드 1~{len(btns)}). "
            f"{after} 누가 판정했는지 남고, 언제든 고칠 수 있습니다.</span><span class='small muted jfold-note'>{E(fold_note)}</span></h2>"
            f"{now_txt}<div class='jbtns'>{''.join(btns)}</div>"
            f"<details class='memo' id='memo'><summary>메모 적기({E(hint)}"
            + (", 없어야 함, 요소가 틀림" if kind == "판정" else ", 없어야 함") + "에는 꼭 적어 주세요)</summary>"
            f"<textarea name='memo' maxlength='{reviews.MEMO_MAX}' placeholder='이 판정에 붙는 메모. 근거가 경향만 말하면(예: 많이 입었다) "
            "차이로 적되 오류라고 단정하지 마세요'></textarea><div id='memo-go'></div></details></form>")


def view_conflict(iid: str, k: int, name: str, kind: str, other: dict, form: dict) -> bytes:
    """화면을 연 뒤 남이 같은 항목을 판정했다: 덮지 않고 그 판정을 보이며 다시 묻는다(결정 40의 5)."""
    s = session()
    theirs = "판정 지움" if not other.get("value") else reviews.label(kind, other["value"])
    mine = reviews.label(kind, form.get("value", "")) if form.get("value") != "지우기" else "판정 지우기"
    keep = "".join(f"<input type='hidden' name='{E(n)}' value='{E(form.get(n, ''))}'>"
                   for n in ("source", "relation", "target", "value", "memo", "pick") if form.get(n))
    back = f"/input/{iid}/item/{k}"
    body = (f"<h1>저장하지 않았습니다: 그사이 다른 사람이 판정했습니다</h1>"
            f"<p>항목 {k} ‘{E(name)}’{particle(name, '을/를')} 내가 화면을 연 뒤에 <b>{E(other.get('by', ''))}</b>{particle(other.get('by', ''), '이/가')} "
            "판정했습니다. 내 판정으로 덮어쓰지 않았습니다.</p>"
            "<div class='kv'>"
            f"<div>{E(other.get('by', ''))}의 판정</div><div><b>{E(theirs)}</b> <span class='small muted'>{E(other.get('t', '')[:16].replace('T', ' '))}</span>"
            + (f"<br><span class='small'>메모: {E(other['memo'])}</span>" if other.get("memo") else "") + "</div>"
            f"<div>내가 누른 판정</div><div><b>{E(mine)}</b>" + (f"<br><span class='small'>메모: {E(form.get('memo', ''))}</span>" if form.get("memo") else "")
            + "</div></div>"
            f"<form method='post' action='{U(back + '/judge')}' class='btns'><input type='hidden' name='csrf' value='{E(s.csrf)}'>"
            f"<input type='hidden' name='seen' value='{int(other.get('n') or 0)}'>{keep}"
            "<button type='submit' class='btn'>그래도 내 판정으로 저장</button> "
            f"<a class='btn ghost' href='{U(back)}'>저장하지 않고 항목으로 돌아가기</a></form>"
            "<p class='muted small'>두 판정 모두 기록에 남고, 나중에 저장한 것이 그래프에 반영됩니다.</p>")
    return page("판정 겹침", body)


def view_item(iid: str, k: int) -> bytes | None:
    c = load_cut(iid)
    if c is None or not c["nodes"] or not is_current(c):
        return None
    items = depicts_items(c)
    if not 1 <= k <= len(items):
        return None
    e = items[k - 1]
    reg = c["reg"]
    sc = reg_scene(reg)
    t = c["nodes"].get(e["target"], {})
    kind = reviews.judged_kind(t.get("subclass", ""))
    ev = c["s4"].get(e["target"], {})
    imgs = {im["id"]: im for im in reg.get("images", [])}
    els = [x for x in (c["s3"] or {}).get("elements", []) if x.get("node_id") == e["target"]]
    n = len(items)
    jn, jm = judge_progress(c)
    name, subn = t.get("name", e["target"]), sub_name(t.get("subclass", ""))
    here = f"/input/{iid}/item/{k}"
    hidden = "<span class='btn ghost' style='visibility:hidden'>앞</span>"
    prev = f"<a class='btn ghost' href='{U(f'/input/{iid}/item/{k - 1}')}'>← 앞</a>" if k > 1 else hidden
    nxt = f"<a class='btn ghost' href='{U(f'/input/{iid}/item/{k + 1}')}'>다음 →</a>" if k < n else hidden
    b = [f"<p class='small'><a href='{U('/review')}'>검수</a> › <a href='{U('/input/' + iid)}'>{E(iid)} {E(reg.get('title', ''))}</a> › 항목 {k}</p>",
         progress_bar(iid, c, items, k), LEGEND,
         f"<div class='inav'>{prev}<b>항목 {k} / {n}</b>{nxt}<span class='muted small'>이 장면의 판정 {jn} / {jm}</span>"
         f"<span class='sp'></span>{claim_form(iid, _req.app.claims.who(iid), here)}</div>"]
    # 물음 한 줄
    nm = f"<b>‘{E(name)}’</b>" + (f" {E(t['hanja'])}" if t.get("hanja") else "") + f" <span class='muted'>({E(subn)})</span>"
    if kind == "정체 확인":
        b.append(f"<h1 class='ask'>이 장면에 나온 대상은 {nm}입니까?</h1>")
    elif kind:
        linked = XUI.linked_exemplars(iid)
        b.append(f"<h1 class='ask'>이 장면에 나온 것은 {nm}입니까? 그렇다면 아래 "
                 + ("사료 기준과 근거에" if linked else "근거에") + " 맞습니까?</h1>")
    else:
        b.append(f"<h1 class='ask'>분석이 이 장면에서 찾은 것: {nm}</h1><p class='def'>{E(josa(subn, '은/는'))} 판정하지 않는 종류입니다.</p>")
    b.append(RUI.item_note(iid, e, c, items))  # v0.6.0: 맞는 노드로 바꿨다 · 바꿔 고른 항목이다
    eff = t.get("aks_url", "") or ""
    cand = next((x for x in node_candidates(e["target"], ev) if x.get("url") == eff), None) if eff else None
    notes = []
    since = evidence_since(iid, e, ev) if kind else None
    if since:
        b.append(f"<p class='note'><b>근거가 생겼습니다.</b> 이 항목을 근거 없음으로 판정한 뒤에 {E(since['what'])}"
                 f"({E(since['t'][5:16].replace('T', ' '))}). 아래 근거를 열어 보고 다시 판정하세요. "
                 "그래도 비교할 근거가 못 되면 근거 없음을 다시 누르세요. 그러면 이 표시가 없어집니다.</p>")
    gloss = clean_excerpt((cand.get("excerpt") or dump_gloss(cand.get("headword", ""), eff)) if cand else "", 160)
    if gloss:
        notes.append(f"사전의 뜻({E(cand.get('db', ''))}): {E(gloss)}")
    if t.get("상태") == "제안":
        notes.append("<span class='badge b-prop'>제안</span> 사전에서 맞는 항목을 찾지 못해 분석이 새로 제안한 이름입니다"
                     + (f"(까닭: {E(t['제안_까닭'])})" if t.get("제안_까닭") else "")
                     + f". <a href='{U('/proposals/' + e['target'])}'>이 제안 처리하기</a>")
    if notes:
        b.append("<p class='def'>" + "<br>".join(notes) + "</p>")
    # 재료를 나란히: 왼쪽 장면의 프레임(과 유물 사진), 오른쪽 LLM이 본 것과 근거
    shown = [imgs[x] for x in filter(None, (e.get("근거_이미지") or "").split(";")) if x in imgs]
    from_human = e.get("검증") == "입력 메타" or base_verify(c["s3"]).get((e["source"], e["relation"], e["target"])) == "입력 메타"
    left = ["<div><h2>장면의 프레임</h2>"]
    if shown:
        left.append(f"<p class='small muted'>분석이 이 요소를 찾은 프레임 {len(shown)}장</p>")
    else:
        shown = list(imgs.values())
        left.append("<p class='small muted'>" + ("사람이 자료를 올릴 때 적은 정보라 가리킨 프레임이 없습니다. " if from_human else "")
                    + f"이 장면의 프레임 {len(shown)}장</p>")
    left.append(f"<div class='imgs big{' one' if len(shown) == 1 else ''}'>")
    for im in shown:
        left.append(f"<figure><a href='{img_url(iid, im['file'])}' target='_blank'><img src='{img_url(iid, im['file'])}'></a>"
                    f"<figcaption>{E(im['id'].split('-')[-1])} · {E(im['timecode'])}</figcaption></figure>")
    left.append("</div>")
    photos = IUI.item_photos(e["target"], name)  # v0.6.0: 이 노드에 이은 그림이 먼저, 이름이 같은 유물 사진이 뒤에
    if photos:
        left.append("<h2>비교할 그림</h2><p class='small muted'>사람이 올린 근거 자료의 그림입니다.</p><div class='imgs big photos'>")
        for x in photos:
            src = x.get("page") or x.get("url")
            cap = (f"<a href='{U('/input/' + x['input'])}'>{E(x['input'])}</a> ‘{E(x['title'])}’"
                   + (f" · <a href='{H(src)}' target='_blank' rel='noopener noreferrer'>출처</a>" if src else "")
                   + (" <span class='small muted'>(이름이 같은 사진)</span>" if x.get("by_name") else " <span class='small muted'>(이 노드에 연결한 그림)</span>"))
            u_ = img_url(x['input'], 'input/' + x['file'])
            left.append(f"<figure><a href='{u_}' target='_blank'><img src='{u_}' loading='lazy'></a><figcaption>{cap}</figcaption></figure>")
        left.append("</div>")
    left.append("</div>")
    obs = ["<div class='pane'><h3>" + ("사람이 적은 정보" if from_human else "LLM이 본 것") + "</h3>"]
    if from_human:
        obs.append("<p>자료를 올린 사람이 ‘사람이 아는 정보’에 적은 내용입니다. LLM이 화면에서 찾은 것이 아닙니다.</p>")
    if e.get("관찰"):
        obs.append(f"<p class='obs'>{E(e['관찰'])}</p>")
    extra = [("LLM의 확신도", conf_badge(e.get("확신도", ""))), ("색", E((e.get("색") or "").replace(";", " · "))),
             ("입은 · 쓴 사람", ids_to_names(e.get("입은_사람", ""), c["nodes"])), ("속한 것", ids_to_names(e.get("속한_것", ""), c["nodes"])),
             ("그림 주제", E(e.get("그림_주제", ""))),
             ("있어야 하는데 보이지 않는 것", E((e.get("누락") or "").replace(";", " · ")))]
    obs.append("".join(f"<p class='small'><span class='muted'>{a}:</span> {v}</p>" for a, v in extra if v))
    for x in els:
        if x.get("note"):
            obs.append(f"<p class='small'><span class='muted'>LLM의 메모:</span> {E(x['note'])}</p>")
    obs.append("</div>")
    right = ("<div><h2>비교할 것</h2>" + "".join(obs) + (XUI.item_exemplar_pane(iid, e, t) if kind else "")
             + XUI.period_line(iid, e) + evidence_pane(e, t, ev, bool(kind)) + "</div>")
    b.append("<div class='cmp'>" + "".join(left) + right + "</div>")
    if kind:
        b.append(judge_panel(iid, k, e, t, kind, c, items))
        b.append(RUI.item_fold(iid, k, e, t, kind))  # v0.6.0: 맞는 노드로 바꾸기
    # 자세히: 이력과 분석 기록
    st = review_state()
    jh = st.judges.get(review_key(iid, e), []) if st else []
    eh = st.evidence.get(e["target"], []) if st else []
    if jh or eh:
        pk = st.pick(e["target"]) if st else None
        reset = (f"<form method='post' action='{U(here + '/evidence')}' class='btns'>{csrf_field()}"
                 f"<input type='hidden' name='target' value='{E(e['target'])}'>"
                 "<button type='submit' name='reset' value='1' class='quiet'>고른 근거 지우기(자동으로 고른 것으로 되돌림)</button></form>"
                 if pk is not None else "")
        b.append(f"<details class='fold'><summary>자세히: 이 항목의 판정 · 근거 이력 ({len(jh) + len(eh)})</summary>"
                 f"{judge_history(jh, kind, '판정')}{judge_history(eh, None, '근거 고르기')}{reset}</details>")
    d = ["<details class='fold'><summary>자세히: 분석 기록</summary>"]
    rows = [("관계", f"씬 {E(sc.get('id', ''))} · ekc:depicts → {node_link(e['target'], c['nodes'])} ({E(subn)})"),
            ("선택", E(e.get("선택", "")) + (" <span class='muted small'>(닫힌 선택지에서 고름)</span>" if e.get("선택") == "선택지" else "")),
            ("판정", E(reviews.label(kind, e.get("판정", ""))) if e.get("판정") else "<span class=muted>미판정</span>"),
            ("검증", E(e.get("검증", ""))), ("근거", aks_link(e["근거"]) if (e.get("근거") or "").startswith("http") else E(e.get("근거", ""))),
            ("근거 상태", E(e.get("근거_상태", ""))), ("층", E(e.get("층", ""))), ("출처(자료)", E(e.get("출처", "")))]
    if t.get("상태") == "제안":
        rows += [("노드 상태", "<span class='badge b-prop'>제안</span> 선택지에 맞는 것이 없어 제안한 노드(점선, 수에서 뺌)"),
                 ("제안 까닭", E(t.get("제안_까닭", ""))), ("새 범주", E(t.get("제안_범주", ""))), ("다시 찾은 낱말", E(t.get("찾은_낱말", "")))]
    d.append("<h3>그래프에 들어가는 값</h3><div class='kv'>" + "".join(f"<div>{a}</div><div>{v}</div>" for a, v in rows if v) + "</div>")
    if els:
        d.append("<h3>요소 식별에서 받은 것</h3><table><tr><th>LLM이 적은 이름</th><th>다른 후보 명칭</th><th>누가 입거나 씀</th>"
                 "<th>매칭</th><th>선택</th><th>LLM 메모</th></tr>")
        for x in els:
            d.append(f"<tr><td>{E(x['name'])}{' ' + E(x['hanja']) if x.get('hanja') else ''}</td><td>{E(', '.join(x.get('alternatives', [])))}</td>"
                     f"<td>{E(x.get('wearer_or_user', ''))}</td><td>{E(x.get('match', ''))}</td><td>{E(x.get('choice', ''))}</td>"
                     f"<td class='small'>{E(x.get('note', ''))}</td></tr>")
        d.append("</table>")
        for x in els:
            for rnd, cands in round_candidates(c["s3"], x.get("index")):
                d.append(f"<h3>개념 매칭 {rnd}차에 보인 닫힌 선택지 ({len(cands)}) · 요소 ‘{E(x['name'])}’</h3>"
                         "<table><tr><th>출처</th><th>이름</th><th>범주</th><th>정의 한 줄</th></tr>")
                for cd in cands:
                    nmh = E(cd.get("name", "")) + (f"({E(cd['hanja'])})" if cd.get("hanja") else "")
                    nmh = checked_link(cd.get("url", ""), nmh)
                    d.append(f"<tr><td class='small'>{E(cd.get('db_label', cd.get('db', '')))}</td><td>{nmh}</td>"
                             f"<td class='small'>{E(cd.get('category', ''))}</td><td class='small'>{E(cd.get('gloss', ''))}</td></tr>")
                d.append("</table>")
    cands = node_candidates(e["target"], ev)
    if cands:
        d.append("<h3>근거 후보 단계에서 찾은 것과 사람이 붙인 것</h3><p class='muted small'>주소가 열리고 표제어가 이름과 같은 항목만 보여 줍니다. "
                 "사람이 붙인 것은 표제어가 달라도 보여 줍니다.</p>"
                 "<table><tr><th>DB</th><th>표제어</th><th>정의 · 앞부분</th><th>열림</th><th>찾은 길</th></tr>")
        for x in cands:
            d.append(f"<tr><td>{E(x.get('db', ''))}</td><td><a href='{H(x['url'])}' target='_blank' rel='noopener noreferrer'>{E(x.get('headword', ''))}"
                     f"{'(' + E(x['hanja']) + ')' if x.get('hanja') else ''}</a>{' <span class=badge>한자 다름</span>' if x.get('hanja_differs') else ''}</td>"
                     f"<td class='small'>{E(x.get('excerpt', ''))}</td><td>{x.get('http_status', '')}</td><td class='small'>{source_badge(x.get('via', ''))}</td></tr>")
        d.append("</table>")
    if (DATA / iid / "llm").is_dir():
        d.append(f"<p><a href='{U(f'/input/{iid}/llm')}'>이 장면에서 LLM에 실제로 보낸 것과 받은 답 보기</a> "
                 f"<span class='muted small'>(지시문의 틀은 <a href='{U('/help/steps')}'>안내 &gt; 세부 절차</a>에 있습니다)</span></p>")
    d.append("</details>")
    b.append("".join(d))
    return page(f"{iid} 항목 {k}: {name}", "".join(b))


# ---------- 노드 하나 · 제안 모음 · 검색 · 스키마 ----------

def scene_index() -> dict[str, str]:
    """씬 id -> 입력 id."""
    out = {}
    for iid in scene_ids():
        r = read_json(DATA / iid / "01_register.json") or {}
        out[reg_scene(r).get("id", "")] = iid
    return out


def item_number(iid: str, target: str) -> int | None:
    c = load_cut(iid)
    if not c or not c["nodes"] or not is_current(c):
        return None
    for k, e in enumerate(depicts_items(c), 1):
        if e["target"] == target:
            return k
    return None


def view_node(nid: str) -> bytes | None:
    nodes, edges = all_nodes(), all_edges()
    n = nodes.get(nid)
    if n is None and re.fullmatch(r"W\d{2,}", nid):  # 저작: 출력에 없으면 등록에서(아직 돌리지 않은 씬의 저작)
        for j in scene_ids():
            w = reg_work(read_json(DATA / j / "01_register.json") or {})
            if w.get("id") == nid:
                n = {"id": nid, "class": SCHEMA.subclass_table()["work"][0], "subclass": "work", "name": w.get("title", ""), "aks_url": "",
                     "상태": "정식", "note": " · ".join(x for x in (w.get("nature", ""), w.get("url", "")) if x)}
                break
    if n is None:
        cons = registry().get("concepts", {})
        if nid not in cons:
            return None
        cn = cons[nid]
        n = {"id": nid, "class": cn.get("class", ""), "subclass": cn.get("subclass", ""), "name": cn.get("name", ""),
             "hanja": cn.get("hanja", ""), "aks_url": "", "상태": cn.get("status", ""),
             # 사람이 만든 노드는 쓰이지 않아도 그래프에 든다(v0.7.0). 방금 만들어 판정 반영 작업이 아직 넣지 않은 때만 여기에 온다
             "note": ("그래프에 아직 반영되지 않음(곧 자동으로 반영되니 새로 고침해 보세요)" if cn.get("made")
                      else "지금 그래프의 어느 장면에도 쓰이지 않음")}
    scenes = scene_index()
    if n["subclass"] in ("scene", "컷") and nid in scenes:
        return None  # 씬은 씬 화면으로(라우터가 돌린다)
    rdf_uri = f"{rdf.ID}{nid}"
    b = [f"<p class='small'><a href='{U('/graph')}'>지식그래프</a> › 노드 {E(nid)} · <a href='{U('/graph/view?node=' + nid)}'>시각화에서 보기</a></p>"
         f"<h1>{E(n['name'])}{status_badge_node(n)}</h1><div class='kv'>"
         f"<div>id</div><div>{E(nid)} <span class='muted small'>RDF 주소 {E(rdf_uri)}</span></div>"
         f"<div>클래스</div><div>{E(CLASS_KO.get(n['class'], n['class']))} › {E(sub_name(n['subclass']))}</div>"]
    for k, lab in (("hanja", "한자"), ("period", "시기"), ("timecode", "타임코드"), ("상태", "상태"), ("근거_상태", "근거 상태"),
                   ("다른_이름", "다른 이름"), ("제안_까닭", "제안 까닭"), ("제안_범주", "새 범주"), ("찾은_낱말", "다시 찾은 낱말"),
                   ("note", "비고")):
        if n.get(k):
            b.append(f"<div>{lab}</div><div>{E(n[k])}</div>")
    if not is_media(n["subclass"]):
        b.append(f"<div>AKS 근거 후보</div><div>{aks_link(n.get('aks_url', ''))}</div>")
        cn = registry().get("concepts", {}).get(nid) or {}
        src, made = cn.get("source") or {}, cn.get("made") or {}
        if made or (cn.get("handled") or {}).get("basis"):  # 사람이 만든 노드 · 근거를 가리켜 정식으로 올린 노드: 가리킨 근거와 사람
            lab = E(NM.source_label(src.get("db_label") or src.get("db") or ""))  # 화면 이름(D-0011 · B-0042)
            if src.get("db") == "근거 입력" and src.get("db_id"):  # 근거 자료 화면으로, 그 자료의 출처 주소는 곁에
                lab = f"<a href='{U('/input/' + src['db_id'])}'>{lab}</a>" + (
                    f" · {checked_link(src['url'], '출처')}" if src.get("url") else "")
            elif src.get("db") == "모범 예시" and src.get("db_id"):
                lab = f"<a href='{U('/exemplar/' + src['db_id'])}'>{lab}</a>"
            elif src.get("url"):
                lab = checked_link(src["url"], lab or E(src["url"]))
            b.append(f"<div>가리킨 근거</div><div>{lab or '<span class=muted>없음</span>'}</div>")
            h = cn.get("handled") or {}
            who = (f"{E(josa(made.get('by', '') or '?', '이/가'))} {E((made.get('at') or '')[:16].replace('T', ' '))}에 만듦"
                   + (f"({E(made['how'])})" if made.get("how") else "")) if made else \
                  f"{E(josa(h.get('by', '') or '?', '이/가'))} {E((h.get('at') or '')[:16].replace('T', ' '))}에 근거를 골라 정식 노드로 올림"
            b.append(f"<div>사람</div><div>{who}</div>")
    b.append("</div>")
    if not is_media(n["subclass"]):
        b.append(IUI.node_section(nid))  # v0.6.0: 노드에 이은 근거 그림
    if n["subclass"] in ("frame", "이미지"):
        sid = "-".join(nid.split("-")[:2])
        iid = scenes.get(sid)
        reg = read_json(DATA / iid / "01_register.json") if iid else None
        im = next((x for x in (reg or {}).get("images", []) if x["id"] == nid), None)
        if im:
            b.append(f"<div class='imgs big'><figure><img src='{img_url(iid, im['file'])}'><figcaption>"
                     f"<a href='{U('/input/' + iid)}'>{E(sid)}</a> · {E(im['timecode'])}</figcaption></figure></div>")
    dep = [e for e in edges if e["relation"] == "ekc:depicts" and e["target"] == nid]
    if dep:
        b.append(f"<h2>이 노드를 묘사한 씬 ({len(dep)})</h2><table><tr><th>씬</th><th>관찰</th><th>확신도</th><th>선택</th><th>판정</th><th>검증</th></tr>")
        for e in dep:
            iid = scenes.get(e["source"], "")
            k = item_number(iid, nid) if iid else None
            where = (f"<a href='{U(f'/input/{iid}/item/{k}')}'>{E(e['source'])}</a>" if k else E(e["source"])) + f" <span class='muted small'>{E(iid)}</span>"
            b.append(f"<tr><td>{where}</td><td class='small'>{E(e.get('관찰', ''))}</td><td>{conf_badge(e.get('확신도', ''))}</td>"
                     f"<td class='small'>{E(e.get('선택', ''))}</td><td>{judge_badge(e, n)}</td><td class='small'>{E(e.get('검증', ''))}</td></tr>")
        b.append("</table>")
    other = [e for e in edges if (e["source"] == nid or e["target"] == nid) and e["relation"] != "ekc:depicts"]
    if other:
        b.append(f"<h2>그 밖의 관계 ({len(other)})</h2><table><tr><th>시작</th><th>관계</th><th>끝</th><th>층</th><th>검증</th></tr>")
        for e in other[:300]:
            b.append(f"<tr><td>{node_link(e['source'], nodes, False)}</td><td>{E(e['relation'])}</td><td>{node_link(e['target'], nodes, False)}</td>"
                     f"<td class='small'>{E(e.get('층', ''))}</td><td class='small'>{E(e.get('검증', ''))}</td></tr>")
        b.append("</table>" + ("<p class='muted small'>300행까지만 보입니다.</p>" if len(other) > 300 else ""))
    b.append(XUI.node_extra(nid, n))
    b.append(f"<p class='small'><a href='{U('/sparql')}?node={E(urllib.parse.quote(nid))}'>이 노드를 SPARQL로</a></p>")
    return page(f"{nid} {n['name']}", "".join(b))


def node_uses(nid: str, edges: list[dict] | None = None) -> list[tuple[str, str, int | None, dict]]:
    """그 노드를 묘사한 장면: (씬 id, 자료 id, 검수 항목 번호, 관계 행)."""
    scenes = scene_index()
    out = []
    for e in (edges if edges is not None else all_edges()):
        if e["relation"] == "ekc:depicts" and e["target"] == nid and e["source"] in scenes:
            iid = scenes[e["source"]]
            out.append((e["source"], iid, item_number(iid, nid), e))
    return out


def use_links(uses: list[tuple]) -> str:
    return " ".join(f"<a href='{U(f'/input/{iid}/item/{k}')}'>{E(sid)}</a>" if k else E(sid) for sid, iid, k, _ in uses)


def registry_blocked() -> str:
    """등록부를 지금 고칠 수 없으면 그 까닭(분석이 등록부를 쓰는 중일 수 있다)."""
    if any(j["state"] == "도는 중" for j in _req.app.jobs.all()):
        return "지금 진행 중인 작업이 있습니다. 끝난 뒤에 다시 하세요(보통 몇 초에서 몇 분)."
    return ""


LLM_FILES = [("02_identify", "요소 식별", "프레임을 보고 요소를 찾습니다"), ("02_ocr", "글 읽기(문헌 쪽 이미지)", "문헌 쪽 이미지의 글을 옮깁니다"),
             ("03_match", "개념 매칭(1차)", "요소마다 닫힌 선택지에서 같은 대상을 고릅니다"),
             ("03_match_2", "개념 매칭(한 번 더)", "1차에서 못 찾은 요소를 다시 찾은 선택지로 한 번 더 묻습니다"),
             ("06_norm", "규범 관계", "근거 글에서 일반 규칙을 읽습니다")]


def view_llm(iid: str) -> bytes | None:
    """이 자료에서 LLM에 실제로 보낸 것과 받은 답(결정 43). data/<id>/llm/의 기록을 읽기 좋게 보인다. 서버 경로 · 키는 싣지 않는다."""
    d = DATA / iid / "llm"
    if not d.is_dir():
        return None
    reg = read_json(DATA / iid / "01_register.json") or {}
    b = [f"<p class='small'><a href='{U('/input/' + iid)}'>{E(iid)} {E(reg.get('title', ''))}</a> › LLM에 보낸 것과 받은 답</p>"
         f"<h1>{E(iid)}: LLM에 실제로 보낸 것과 받은 답</h1><p class='muted'>이 자료를 분석할 때 LLM을 부른 기록입니다. 지시문의 틀과 단계마다 하는 일은 "
         f"<a href='{U('/help/steps')}'>안내 &gt; 세부 절차</a>에 있습니다. 사람이 적은 씬 설명과 사람이 아는 정보는 LLM에 보내지 않습니다.</p>"]
    shown = 0
    for stem, title, what in LLM_FILES:
        r = read_json(d / f"{stem}.json")
        if not isinstance(r, dict):
            continue
        shown += 1
        us = r.get("usage") or {}
        imgs = [Path(str(x)).name for x in r.get("images") or []]
        pre = lambda v: f"<pre class='llm'>{E(v if isinstance(v, str) else json.dumps(v, ensure_ascii=False, indent=2))}</pre>"  # noqa: E731
        b.append(f"<h2>{E(title)}</h2><p class='small muted'>{E(what)}.</p><div class='kv'>"
                 f"<div>때</div><div>{E(str(r.get('at', ''))[:16].replace('T', ' '))}</div>"
                 f"<div>모델</div><div><code>{E(str(r.get('model_used', '')))}</code>"
                 + (f" · 추론 수준 {E(str(r['effort']))}" if r.get("effort") else "") + "</div>"
                 f"<div>크기 · 비용</div><div>입력 {us.get('input_tokens', '?')} · 출력 {us.get('output_tokens', '?')} 토큰 · "
                 f"{usd_text(r.get('cost_usd'), 4)} · {r.get('seconds', '?')}초</div></div>"
                 f"<details class='fold'><summary>보낸 것 1: 시스템 지시문</summary>{pre(r.get('system', ''))}</details>"
                 f"<details class='fold' open><summary>보낸 것 2: 요청 글</summary>{pre(r.get('prompt', ''))}</details>"
                 + (f"<details class='fold'><summary>보낸 것 3: 이미지 {len(imgs)}장</summary><p class='small'>{E(' · '.join(imgs))}</p>"
                    + "<div class='imgs'>" + "".join(f"<figure><img src='{img_url(iid, 'input/images/' + x)}' loading='lazy'><figcaption>{k}번</figcaption></figure>"
                                                     for k, x in enumerate(imgs, 1)) + "</div></details>" if imgs else "")
                 + f"<details class='fold'><summary>보낸 것 {4 if imgs else 3}: 응답 형식(JSON 스키마)</summary>{pre(r.get('schema', {}))}</details>"
                 f"<details class='fold' open><summary>받은 답</summary>{pre(r.get('result', {}))}</details>")
    if not shown:
        b.append("<p class='muted'>이 자료에는 LLM을 부른 기록이 없습니다.</p>")
    return page(f"{iid} LLM 기록", "".join(b))


# ---------- 제안 모음: 제안 노드를 사람이 처리한다(결정 42) ----------

HANDLED_TEXT = {accept.MERGED: "다른 노드에 합침", accept.PROMOTED: "정식 노드로 올림", accept.DROPPED: "버림"}


def proposal_rows() -> list[dict]:
    """지금 그래프에 있는 제안 노드와, 장면마다 LLM이 따로 그 이름을 제안한 기록. 따로 제안한 장면이 많은 것이 앞."""
    nodes, edges = all_nodes(), all_edges()
    said = accept.scene_uses()
    rows = []
    for n in nodes.values():
        if n.get("상태") != "제안" or is_media(n["subclass"]):
            continue
        asked = said.get(n["id"], [])
        rows.append({"n": n, "asked": asked, "count": len({x["input"] for x in asked}), "uses": node_uses(n["id"], edges)})
    rows.sort(key=lambda r: (-r["count"], -len(r["uses"]), r["n"]["subclass"], r["n"]["name"]))
    return rows


def asked_table(asked: list[dict]) -> str:
    """장면마다 LLM이 적은 것: 요소 이름 · 제안한 이름 · 까닭 · 다시 찾은 낱말."""
    b = ["<table><tr><th>장면</th><th>LLM이 화면에서 적은 이름</th><th>새로 만든다면 쓸 이름</th><th>맞는 선택지가 없다고 한 까닭</th><th>다시 찾아본 낱말(찾은 수)</th></tr>"]
    for x in asked:
        b.append(f"<tr><td><a href='{U('/input/' + x['input'])}'>{E(x['input'])}</a> <span class='muted small'>{E(x['scene'])}</span></td>"
                 f"<td>{E(x['element'])}</td><td>{E(x['name'])}</td><td class='small'>{E(x['reason'])}</td>"
                 f"<td class='small'>{E(search_log_text(x['search']))}</td></tr>")
    return "".join(b) + "</table>"


def view_proposals() -> bytes:
    rows = proposal_rows()
    top = max((r["count"] for r in rows), default=0)
    b = [f"<h1>제안 모음 ({len(rows)})</h1><p class='muted'>LLM이 닫힌 선택지에서 맞는 것을 찾지 못해 새로 제안한 요소입니다. "
         "그래프에서 점선으로 보이고 노드 수에서 뺍니다. "
         "하나씩 열어 기존 노드에 합치거나, 사전 항목을 붙이거나 근거를 골라 정식 노드로 올리거나, 버리세요.</p>"
         "<p class='note small'><b>따로 제안한 장면</b>은 여러 장면에서 같은 이름이 따로 제안된 수로, "
         "많을수록 받아들일 만합니다. 이름이 조금 다르면 따로 셉니다(교명 전달, 교명 전달례). "
         "정식으로 올리면 뒤 장면에서 이름이 같은 요소는 LLM 없이 그 노드에 연결됩니다.</p>"]
    if rows:
        b.append("<table><tr><th>제안 노드</th><th>종류</th><th>따로 제안한 장면</th><th>나온 씬(검수 항목)</th><th>LLM이 적은 까닭</th><th></th></tr>")
        for r in rows:
            n = r["n"]
            w = int(100 * r["count"] / top) if top else 0
            first = r["asked"][0]["reason"] if r["asked"] else n.get("제안_까닭", "")
            own = n.get("제안_까닭", "")
            own = (f"<p class='small muted'>노드에 적힌 까닭(처음 제안될 때): {E(own)}</p>" if own and own not in [x["reason"] for x in r["asked"]] else "")
            why = (f"<details><summary class='small'>{E(first[:60])}{'…' if len(first) > 60 else ''}"
                   + (f" <b>외 {len(r['asked']) - 1}장면</b>" if len(r["asked"]) > 1 else "") + f"</summary>{asked_table(r['asked'])}{own}</details>"
                   if r["asked"] else f"<span class='small'>{E(first)}</span>")
            b.append(f"<tr class='prop'><td><a href='{U('/proposals/' + n['id'])}'><b>{E(n['name'])}</b></a> <span class='muted small'>{E(n['id'])}</span></td>"
                     f"<td>{E(sub_name(n['subclass']))}</td>"
                     f"<td><b>{r['count']}</b> <span class='cbar'><i style='width:{w}%'></i></span></td>"
                     f"<td class='small'>{use_links(r['uses'])}</td><td>{why}</td>"
                     f"<td><a class='btn ghost' href='{U('/proposals/' + n['id'])}'>처리</a></td></tr>")
        b.append("</table>")
    else:
        b.append("<p class='muted'>처리할 제안 노드 없음</p>")
    cons = registry().get("concepts", {})
    done = sorted((c for c in cons.values() if c.get("handled")), key=lambda c: c["handled"].get("at", ""), reverse=True)
    if done:
        b.append(f"<h2>사람이 처리한 제안 ({len(done)})</h2><p class='muted small'>되돌리면 처리하기 전의 제안 노드로 돌아갑니다.</p>"
                 "<table><tr><th>노드</th><th>종류</th><th>처리</th><th>누가</th><th>때</th><th></th></tr>")
        for c in done:
            h = c["handled"]
            what = HANDLED_TEXT.get(h.get("action"), h.get("action", ""))
            if h.get("action") == accept.MERGED:
                t = cons.get(h.get("into"), {})
                what += f": <a href='{U('/id/' + h.get('into', ''))}'>{E(t.get('name', ''))}</a> <span class='muted small'>{E(h.get('into', ''))}</span>"
            elif h.get("action") == accept.PROMOTED:
                what += f"({E(h.get('how', ''))})"
            b.append(f"<tr><td><a href='{U('/id/' + c['id'])}'>{E(c['name'])}</a> <span class='muted small'>{E(c['id'])}</span></td>"
                     f"<td>{E(sub_name(c['subclass']))}</td><td>{what}</td><td>{E(h.get('by', ''))}</td>"
                     f"<td class='small'>{E((h.get('at') or '')[:16].replace('T', ' '))}</td>"
                     f"<td><form method='post' action='{U('/proposals/' + c['id'] + '/revert')}' class='inline'>{csrf_field()}"
                     "<button type='submit' class='quiet'>되돌리기</button></form></td></tr>")
        b.append("</table>")
    return page("제안 모음", "".join(b))


def similar_nodes(n: dict, cons: dict) -> tuple[list[dict], list[dict]]:
    """합칠 곳의 후보: 종류가 같은 정식 · 제안 노드. (이름이 비슷한 것, 그 밖의 것)."""
    me = norm_name(n["name"])
    near, rest = [], []
    for c in cons.values():
        if c["id"] == n["id"] or c.get("subclass") != n["subclass"] or c.get("status") not in ("정식", "제안"):
            continue
        names = [norm_name(c["name"])] + [norm_name(a) for a in c.get("aliases") or []]
        (near if any(x and (x in me or me in x) for x in names) else rest).append(c)
    key = lambda c: (c.get("status") != "정식", c["name"])  # noqa: E731
    return sorted(near, key=key), sorted(rest, key=key)


def view_proposal(nid: str) -> bytes | None:
    nodes = all_nodes()
    cons = registry().get("concepts", {})
    c = cons.get(nid)
    if c is None or (c.get("status") != "제안" and not c.get("handled")):
        return None
    n = nodes.get(nid) or {"id": nid, "name": c.get("name", ""), "subclass": c.get("subclass", ""), "상태": c.get("status", "")}
    asked = accept.scene_uses(nid).get(nid, [])
    uses = node_uses(nid)
    count = len({x["input"] for x in asked})
    b = [f"<p class='small'><a href='{U('/proposals')}'>제안 모음</a> › {E(n['name'])}</p>"
         f"<h1>제안 ‘{E(n['name'])}’ <span class='muted' style='font-size:16px'>{E(sub_name(n['subclass']))} · {E(nid)}</span></h1>"]
    h = c.get("handled")
    if h:
        t = cons.get(h.get("into") or "", {})
        b.append(f"<p class='note'>이미 처리했습니다: <b>{E(HANDLED_TEXT.get(h.get('action'), ''))}</b>"
                 + (f" → {E(t.get('name', ''))}({E(h.get('into', ''))})" if h.get("action") == accept.MERGED else "")
                 + (f"({E(h.get('how', ''))})" if h.get("how") else "")
                 + f" · {E(h.get('by', ''))} · {E((h.get('at') or '')[:16].replace('T', ' '))}</p>"
                 f"<form method='post' action='{U('/proposals/' + nid + '/revert')}' class='btns'>{csrf_field()}"
                 "<button type='submit' class='btn ghost'>되돌리기(처리하기 전의 제안으로)</button></form>")
        return page(f"제안 {n['name']}", "".join(b))
    b.append(f"<p><b>{count}장면</b>이 따로 이 이름을 제안했습니다. 지금 그래프에서 이 노드를 가리키는 씬: {use_links(uses) or '없음'}</p>")
    if asked:
        b.append("<h2>장면마다 LLM이 적은 것</h2>" + asked_table(asked))
    near, rest = similar_nodes(n, cons)
    opt = lambda x: (f"<option value='{E(x['id'])}'>{E(x['name'])} ({E(x['id'])}"  # noqa: E731
                     + ("" if x.get("status") == "정식" else " · 제안") + ")</option>")
    opts = ((f"<optgroup label='이름이 비슷한 것'>{''.join(opt(x) for x in near)}</optgroup>" if near else "")
            + f"<optgroup label='종류가 같은 다른 노드'>{''.join(opt(x) for x in rest)}</optgroup>")
    busy = registry_blocked()
    act = lambda what: U(f"/proposals/{nid}/{what}")  # noqa: E731
    b.append("<h2>처리</h2><p class='muted small'>누가 했는지 바뀐 기록에 남고, 제안 모음에서 되돌릴 수 있습니다. "
             "처리하면 그래프를 다시 만들며, 돈은 들지 않습니다.</p>")
    if busy:
        b.append(f"<p class='warnline'>{E(busy)}</p>")
    b.append("<div class='acts'>")
    b.append(f"<form method='post' action='{act('merge')}' class='act'>{csrf_field()}<h3>① 기존 노드에 합치기</h3>"
             "<p class='small'>같은 대상을 가리키는 노드가 이미 있을 때 씁니다. 이 이름은 합친 곳의 ‘다른 이름’이 되고, 이 노드를 가리키던 "
             "검수 항목은 합친 곳을 가리킵니다. 종류가 같은 노드에만 합칠 수 있습니다.</p>"
             + (f"<p><select name='into' required><option value=''>합칠 곳 고르기…</option>{opts}</select></p>"
                "<button type='submit' class='btn'>합치기</button>" if near or rest
                else "<p class='muted small'>종류가 같은 다른 노드 없음</p>") + "</form>")
    b.append(f"<div class='act'><h3>② 사전 항목을 붙여 정식 노드로 올리기</h3><p class='small'>AKS 사전에 이 대상의 항목이 있을 때 씁니다. "
             "레코드 주소를 붙이면 표제어와 정의를 보여 주고, 확인하면 근거가 붙으면서 정식 노드가 됩니다.</p>"
             f"<a class='btn' href='{U('/review/evidence/' + nid)}?promote=1'>사전 항목 찾아 붙이기</a></div>")
    if n["subclass"] != "미분류":
        b.append(XUI.proposal_basis_box(nid, n["name"]))
    b.append(f"<form method='post' action='{act('discard')}' class='act'>{csrf_field()}<h3>④ 버리기</h3>"
             "<p class='small'>LLM이 잘못 봤거나 이름이 너무 막연해 노드로 둘 것이 아닐 때 씁니다. 이 노드와 이 노드를 가리키는 검수 항목이 "
             "그래프에서 빠집니다. 같은 이름이 뒤 장면에서 다시 제안되어도 새 노드를 만들지 않습니다.</p>"
             "<button type='submit' class='btn ghost'>버리기</button></form>")
    b.append("</div>")
    return page(f"제안 {n['name']}", "".join(b))


# ---------- 근거 찾기: 근거 없는 요소에 근거를 채운다(결정 41) ----------

EV_STATE = {"redo": "근거가 생김: 다시 판정", "todo": "찾기 전", "closed": "찾아봤으나 없음", "filled": "근거 붙임"}


def evidence_rows() -> list[dict]:
    """근거 찾기 목록(결정 41의 1). 단위는 요소(노드). 올라오는 것: 분석이 근거를 못 찾은 요소 · 사람이 '맞는 것이 없다'를
    고른 요소 · 근거 없음으로 판정된 요소 · 사람이 근거를 붙인 요소."""
    nodes, edges = all_nodes(), all_edges()
    st = review_state() or reviews.State([])
    evn = evidence_nodes()
    rows = []
    for nid, n in nodes.items():
        if is_media(n["subclass"]) or n.get("상태") == "그만 씀" or not reviews.judged_kind(n["subclass"]):
            continue
        uses = node_uses(nid, edges)
        if not uses:
            continue
        ev = evn.get(nid, {})
        marks, redo = [], []
        for sid, iid, k, e in uses:
            j = st.judgment((iid, sid, e["relation"], nid))
            if j and j["value"] == "근거 없음":
                marks.append({"what": "근거 없음으로 판정", "by": j.get("by", ""), "t": j.get("t", ""), "memo": j.get("memo", ""), "scene": sid})
                if evidence_since(iid, e, ev):
                    redo.append((sid, iid, k))
        pick = st.pick(nid)
        if pick is not None and pick["value"] == "":
            marks.append({"what": "후보 가운데 맞는 것이 없다고 봄", "by": pick.get("by", ""), "t": pick.get("t", ""),
                          "memo": pick.get("memo", ""), "scene": ""})
        att = st.attachments(nid)
        closed = st.closed_now(nid)
        has = bool(n.get("aks_url"))
        if redo:
            state = "redo"
        elif closed and not has:
            state = "closed"
        elif att and has:
            state = "filled"
        elif not has or marks:
            state = "todo"
        else:
            continue
        rows.append({"id": nid, "n": n, "uses": uses, "marks": marks, "redo": redo, "state": state, "closed": closed, "att": att,
                     "machine": ev.get("status", "") or ("후보 있음" if ev.get("aks_url") else "근거 후보 없음"),
                     "n_cands": len(ev.get("candidates", [])), "texts": len(ev.get("texts", []))})
    order = {"redo": 0, "todo": 1, "filled": 2, "closed": 3}
    rows.sort(key=lambda r: (order[r["state"]], not r["marks"], r["n"].get("상태") == "제안", -len(r["uses"]), r["n"]["name"]))
    return rows


def view_evidence_list() -> bytes:
    rows = evidence_rows()
    cnt = {k: sum(1 for r in rows if r["state"] == k) for k in EV_STATE}
    b = ["<h1>근거 찾기</h1><p class='muted'>비교할 근거가 아직 없는 요소입니다. "
         "요소 하나에 붙인 근거는 그 요소가 나오는 모든 장면에 쓰입니다.</p>"
         "<p class='note small'>근거가 붙으면 그 요소의 ‘근거 없음’ 판정은 "
         "<b>다시 판정</b>으로 표시되고, ‘이어서 검수’가 그 항목을 먼저 엽니다. 찾아봤는데 없으면 ‘찾아봤으나 없음’으로 닫으세요.</p>"
         f"<p><b>찾을 것 {cnt['todo']}</b> · 근거를 붙였고 다시 판정할 것 {cnt['redo']} · 근거를 붙인 것 {cnt['filled']} · 찾아봤으나 없음 {cnt['closed']}</p>"]

    def table(title: str, states: tuple, note: str = "", fold: bool = False) -> None:
        part = [r for r in rows if r["state"] in states]
        if not part:
            return
        t = [f"<table><tr><th>요소</th><th>종류</th><th>나오는 장면</th><th>누가 언제 표시했나 · 메모</th><th>분석이 찾은 것</th><th>상태</th><th></th></tr>"]
        for r in part:
            n = r["n"]
            marks = "<br>".join(f"{E(m['what'])}{' (' + E(m['scene']) + ')' if m['scene'] else ''} · {E(m['by'])} · "
                                f"{E(m['t'][5:16].replace('T', ' '))}" + (f"<br><span class='muted'>메모: {E(m['memo'])}</span>" if m["memo"] else "")
                                for m in r["marks"]) or "<span class='muted'>분석이 근거를 찾지 못함</span>"
            mach = E(r["machine"]) + (f" · 후보 {r['n_cands']}개" if r["n_cands"] else "") + (f" · 글 근거 {r['texts']}곳" if r["texts"] else "")
            state = EV_STATE[r["state"]]
            if r["state"] == "redo":
                sid, iid, k = r["redo"][0]
                state = f"<a class='badge b-추정' href='{U(f'/input/{iid}/item/{k}')}'>다시 판정 {len(r['redo'])}</a>"
            elif r["state"] == "closed":
                state = (f"<span class='badge b-old'>찾아봤으나 없음</span><br><span class='small muted'>{E(r['closed'].get('by', ''))} · "
                         f"{E(r['closed'].get('t', '')[5:16].replace('T', ' '))}</span>")
            elif r["state"] == "filled":
                state = f"<span class='badge b-확실'>근거 붙임</span> <span class='small'>{aks_link(n.get('aks_url', ''))}</span>"
            else:
                state = "<span class='badge'>찾기 전</span>"
            t.append(f"<tr{' class=prop' if n.get('상태') == '제안' else ''}><td><a href='{U('/review/evidence/' + r['id'])}'><b>{E(n['name'])}</b></a>"
                     f"{' ' + E(n['hanja']) if n.get('hanja') else ''} <span class='muted small'>{E(r['id'])}</span>{status_badge_node(n)}</td>"
                     f"<td>{E(sub_name(n['subclass']))}</td><td class='small'>{use_links(r['uses'])} <span class='muted'>({len(r['uses'])})</span></td>"
                     f"<td class='small'>{marks}</td><td class='small'>{mach}</td><td>{state}</td>"
                     f"<td><a class='btn ghost' href='{U('/review/evidence/' + r['id'])}'>{'보기' if r['state'] in ('filled', 'closed') else '근거 찾기'}</a></td></tr>")
        t.append("</table>")
        head = f"{title} ({len(part)})"
        if fold:
            b.append(f"<details class='fold'><summary>{head}</summary>{note}{''.join(t)}</details>")
        else:
            b.append(f"<h2>{head}</h2>{note}{''.join(t)}")

    table("근거를 붙임: 다시 판정할 것", ("redo",),
          "<p class='muted small'>근거 없음으로 판정한 뒤에 근거가 생긴 요소입니다. ‘다시 판정’을 눌러 다시 판정하세요.</p>")
    table("찾을 것", ("todo",), "<p class='muted small'>사람이 표시한 것과 여러 장면에 나오는 것을 앞에 두었습니다. "
                              "점선 줄은 제안 노드입니다.</p>")
    table("근거를 붙인 것", ("filled",), fold=True)
    table("찾아봤으나 없음", ("closed",), "<p class='muted small'>목록에서 뺀 요소입니다. 그래프의 판정은 근거 없음 그대로이고, 요소 화면에서 다시 열 수 있습니다.</p>", fold=True)
    if not rows:
        b.append("<p class='muted'>근거를 찾을 요소 없음</p>")
    return page("근거 찾기", "".join(b))


def record_card(rec: dict, name: str) -> str:
    """서버가 열어 본 AKS 레코드: 표제어 · 한자 · DB · 정의의 앞부분."""
    same = norm_name(rec.get("headword", "")) == norm_name(name)
    return ("<div class='pane'>"
            f"<p><b style='font-size:17px'>{E(rec.get('headword', ''))}</b>{' ' + E(rec['hanja']) if rec.get('hanja') else ''} "
            f"<span class='badge'>{E(rec.get('db', ''))}</span>"
            + ("" if same else " <span class='badge b-none' title='레코드의 표제어가 요소 이름과 다릅니다'>표제어 다름</span>")
            + f"</p><p class='small'>{E(rec.get('excerpt', '')) or '<span class=muted>정의를 읽지 못했습니다. 링크를 열어 내용을 확인하세요.</span>'}</p>"
            f"<p class='small'><a href='{H(rec.get('url', ''))}' target='_blank' rel='noopener noreferrer'>원문 열어 보기</a> "
            f"<span class='muted'>{E(rec.get('url', ''))}</span></p></div>")


def view_evidence_node(nid: str, rec: dict | None = None, err: str = "") -> bytes | None:
    """요소 하나의 근거 찾기(결정 41의 2 · 3): 주소로 붙이기 · 받아 둔 사전에서 찾기 · 바깥에서 찾기 · 근거 자료 올리기 · 닫기.
    rec을 주면 그 레코드의 확인 화면(서버가 방금 열어 본 것)."""
    from pipeline.s4_evidence import OUTSIDE_SEARCH, attach_db
    nodes = all_nodes()
    n = nodes.get(nid)
    if n is None or is_media(n["subclass"]):
        return None
    st = review_state() or reviews.State([])
    ev = evidence_nodes().get(nid, {})
    uses = node_uses(nid)
    promote = _req.query.get("promote") == "1" and n.get("상태") == "제안"
    here = f"/review/evidence/{nid}"
    b = [f"<p class='small'><a href='{U('/review/evidence')}'>근거 찾기</a> › {E(n['name'])}</p>"
         f"<h1>‘{E(n['name'])}’{' ' + E(n['hanja']) if n.get('hanja') else ''}의 근거 찾기 "
         f"<span class='muted' style='font-size:16px'>{E(sub_name(n['subclass']))} · {E(nid)}</span>{status_badge_node(n)}</h1>"
         f"<p>이 요소가 나오는 장면({len(uses)}): {use_links(uses) or '없음'} "
         f"<span class='muted small'>여기서 붙인 근거는 이 장면 모두에 함께 쓰입니다.</span></p>"]
    if n.get("상태") == "제안":
        b.append(f"<p class='note small'>이 요소는 분석이 새로 제안한 <b>제안 노드</b>입니다. "
                 f"사전 항목을 찾아 붙이면서 정식 노드로 올릴 수 있습니다. 다른 처리는 <a href='{U('/proposals/' + nid)}'>제안 처리</a>에서 하세요.</p>")
    if err:
        b.append(f"<p class='err'>{E(err)}</p>")
    # 확인 화면: 서버가 방금 열어 본 레코드
    if rec:
        same = norm_name(rec.get("headword", "")) == norm_name(n["name"])
        b.append("<h2>이 레코드를 근거로 붙입니까?</h2><p class='muted small'>방금 이 주소를 열어 읽은 내용입니다. 이 요소와 "
                 "같은 대상인지 확인하세요.</p>" + record_card(rec, n["name"]))
        if not same:
            b.append(f"<p class='warnline small'>표제어 ‘{E(rec.get('headword', ''))}’가 요소 이름 ‘{E(n['name'])}’와 다릅니다. 같은 대상을 달리 부르는 "
                     "이름이면 붙여도 됩니다(‘표제어 다름’ 표지가 남음). 소리만 같은 다른 낱말이면 붙이지 마세요.</p>")
        b.append(f"<form method='post' action='{U(here + '/attach')}' class='btns'>{csrf_field()}"
                 f"<input type='hidden' name='url' value='{E(rec['url'])}'>"
                 + (f"<p><label><input type='checkbox' name='promote' value='1'{' checked' if promote else ''}> "
                    "이 제안 노드를 정식 노드로 올리기</label></p>" if n.get("상태") == "제안" else "")
                 + "<p><input name='memo' size='60' maxlength='300' placeholder='메모(선택): 왜 이 레코드인지'></p>"
                 "<button type='submit' class='btn'>이 레코드를 근거로 붙이기</button> "
                 f"<a class='btn ghost' href='{U(here)}'>붙이지 않고 돌아가기</a></form>")
        return page(f"근거 확인: {n['name']}", "".join(b))
    # 지금 상태
    att = st.attachments(nid)
    closed = st.closed_now(nid)
    cands = ev.get("candidates", [])
    state = []
    if n.get("aks_url"):
        state.append(f"지금 근거: {aks_link(n['aks_url'])} <span class='muted small'>({E(n.get('근거_상태', ''))})</span>")
    else:
        pk = st.pick(nid)
        state.append("지금 근거: <span class='badge b-none'>없음</span>"
                     + (f" <span class='small'>{E(josa(pk.get('by', ''), '이/가'))} 후보 가운데 맞는 것이 없다고 봄</span>" if pk is not None and pk["value"] == "" else ""))
    if cands:
        heads = " · ".join(dict.fromkeys(f"{x.get('headword', '')}{'(' + x['hanja'] + ')' if x.get('hanja') else ''}" for x in cands))
        state.append(f"분석이 찾은 후보 {len(cands)}개: <span class='small'>{E(heads)}</span>")
    if ev.get("texts"):
        state.append(f"근거 자료의 글에 이름이 나온 곳 {len(ev['texts'])}곳")
    b.append("<div class='kv'>" + "".join(f"<div>{'상태' if i == 0 else ''}</div><div>{x}</div>" for i, x in enumerate(state)) + "</div>")
    redo = [(sid, iid, k) for sid, iid, k, e in uses if k and evidence_since(iid, e, ev)]
    if redo:
        b.append("<p class='note'><b>근거가 생겼습니다.</b> 근거 없음으로 판정했던 항목을 다시 판정하세요. "
                 + " ".join(f"<a class='btn' href='{U(f'/input/{iid}/item/{k}')}'>{E(sid)} 다시 판정</a>" for sid, iid, k in redo) + "</p>")
    if att:
        b.append(f"<h2>사람이 붙인 레코드 ({len(att)})</h2>")
        for a in att:
            b.append(record_card(a, n["name"]))
            b.append(f"<form method='post' action='{U(here + '/detach')}' class='inline'>{csrf_field()}<input type='hidden' name='url' value='{E(a['url'])}'>"
                     f"<span class='small muted'>{E(a.get('by', ''))} · {E(a.get('t', '')[:16].replace('T', ' '))}"
                     + (f" · 메모: {E(a['memo'])}" if a.get("memo") else "") + "</span> <button type='submit' class='quiet'>떼기</button></form>")
    if closed:
        b.append(f"<p class='note'><span class='badge b-old'>찾아봤으나 없음</span> {E(closed.get('by', ''))} · {E(closed.get('t', '')[:16].replace('T', ' '))}"
                 + (f" · {E(closed['memo'])}" if closed.get("memo") else "")
                 + f"</p><form method='post' action='{U(here + '/close')}' class='btns'>{csrf_field()}<input type='hidden' name='value' value='0'>"
                 "<button type='submit' class='btn ghost'>다시 열기(찾을 것으로 되돌림)</button></form>")
    # 1) 주소로 붙이기
    q_pro = "?promote=1" if promote else ""
    b.append("<h2>① AKS 레코드 주소로 붙이기</h2><p class='muted small'>AKS에서 찾은 레코드(사전 항목)의 주소를 붙여 넣으세요. 그 주소를 "
             "열어 표제어와 정의를 보여 주고, 확인하면 저장됩니다. LLM은 쓰지 않습니다. 붙일 수 있는 사이트는 "
             "한국민족문화대백과사전, 조선왕조실록사전, 디지털장서각, 한국학자료센터, 장서각기록유산DB, 향토문화전자대전, 한국학자료통합플랫폼입니다.</p>"
             f"<form method='post' action='{U(here + '/check')}{q_pro}'>{csrf_field()}"
             "<input name='url' size='70' required placeholder='https://encykorea.aks.ac.kr/Article/E00…' style='font:inherit;padding:5px 8px'> "
             "<button type='submit' class='btn'>열어 보기</button></form>")
    # 2) 받아 둔 사전(덤프)에서 찾기
    q = re.sub(r"[\x00-\x1f\x7f]", "", _req.query.get("q") or n["name"]).strip()[:100]
    alts = [x for x in dict.fromkeys([n["name"], n.get("hanja", "")] + [a for a in (n.get("다른_이름") or "").split(";")]) if x]
    chips = " ".join(f"<b>{E(x)}</b>" if x == q else f"<a href='{U(here)}?{urllib.parse.urlencode({'q': x, **({'promote': '1'} if promote else {})})}#dump'>{E(x)}</a>"
                     for x in alts)
    b.append("<h2 id='dump'>② 받아 둔 사전에서 찾기</h2><p class='muted small'>한국민족문화대백과사전, 반차도 복식, 주제어 사전, 관직명의 "
             "표제어를 이름, 한자, 다른 이름으로 찾습니다. 상위어나 옛 이름으로 바꿔 찾으면 분석이 놓친 항목이 나오기도 합니다."
             "</p>"
             f"<form method='get' action='{U(here)}#dump'>" + ("<input type='hidden' name='promote' value='1'>" if promote else "")
             + f"<input name='q' value='{E(q)}' style='font:inherit;padding:5px 8px;width:260px'> <button>찾기</button> "
             f"<span class='small'>이 요소의 이름들: {chips}</span></form>")
    try:
        from pipeline.candidates import DUMP_DBS
        from pipeline.search import INDEX_FILE, search
        found = search(q, db=DUMP_DBS, limit=20) if q and Path(INDEX_FILE).exists() else []
    except Exception as ex:  # noqa: BLE001 - 색인이 없어도 화면은 열리게
        sys.stderr.write(f"근거 찾기 검색 오류: {type(ex).__name__}: {ex}\n")
        found = []
    if found:
        b.append("<table><tr><th>DB</th><th>표제어</th><th>범주</th><th>정의 한 줄</th><th></th></tr>")
        for r in found:
            u_ = r.get("url") or ""
            go = (f"<form method='post' action='{U(here + '/check')}{q_pro}' class='inline'>{csrf_field()}<input type='hidden' name='url' value='{E(u_)}'>"
                  "<button type='submit' class='quiet'>이것을 근거로</button></form>" if attach_db(u_)
                  else "<span class='muted small'>레코드 주소 없음</span>")
            b.append(f"<tr><td class='small'>{E(r.get('db_label', r.get('db', '')))}</td>"
                     f"<td><b>{E(r.get('name', ''))}</b>{'(' + E(r['hanja']) + ')' if r.get('hanja') else ''}</td>"
                     f"<td class='small'>{E(r.get('category', ''))}</td><td class='small'>{E((r.get('gloss') or '')[:200])}</td><td>{go}</td></tr>")
        b.append("</table>")
    else:
        b.append(f"<p class='muted'>받아 둔 사전에서 {E(josa('‘' + q + '’', '으로/로'))} 찾은 항목 없음</p>")
    # 3) 바깥에서 찾기
    links = " · ".join(f"<a href='{H(t.format(q=urllib.parse.quote(q or n['name'])))}' target='_blank' rel='noopener noreferrer'>{E(lab)}에서 ‘{E(q or n['name'])}’ 찾기</a>"
                       for lab, t in OUTSIDE_SEARCH)
    b.append(f"<h2>③ AKS 사이트에서 직접 찾기</h2><p>{links}</p><p class='muted small'>맞는 항목을 찾으면 그 주소를 "
             "복사해 ①에 붙여 넣으세요.</p>")
    # 4) 근거 자료 올리기
    up = "/upload?" + urllib.parse.urlencode({"grp": "evidence", "related": n["name"]})
    b.append(f"<h2>④ AKS에 없으면: 글 · 사진을 근거 자료로 올리기</h2><p>AKS 레코드가 없고 다른 곳의 글, 유물 사진, 문헌 쪽이 근거라면 "
             f"<a class='btn ghost' href='{U(up)}'>이 요소의 근거 자료 올리기</a></p><p class='muted small'>올리기 화면의 ‘다루는 요소’ 칸이 "
             "미리 채워져 있습니다. 올린 자료를 등록하면 이 요소가 나온 장면에도 근거가 함께 붙습니다. "
             "근거를 다시 붙이는 데는 돈이 들지 않습니다.</p>")
    # 5) 닫기
    if not closed:
        b.append(f"<h2>⑤ 찾아봤는데 없으면</h2><form method='post' action='{U(here + '/close')}'>{csrf_field()}<input type='hidden' name='value' value='1'>"
                 "<input name='memo' size='60' maxlength='300' placeholder='어디를 찾아봤는지(선택)' style='font:inherit;padding:5px 8px'> "
                 "<button type='submit' class='btn ghost'>찾아봤으나 없음으로 닫기</button></form>"
                 "<p class='muted small'>근거 찾기 목록에서 뺍니다. 그래프의 판정은 근거 없음 그대로이고, 언제든 다시 열 수 있습니다.</p>")
    return page(f"근거 찾기: {n['name']}", "".join(b))


SEARCH_DBS = [("", "모두"), ("민백", "한국민족문화대백과사전"), ("반차도", "반차도 복식"), ("주제어", "주제어 사전"),
              ("관직", "관직명"), ("향토", "향토문화전자대전"), ("인명", "인명정보"), ("registry", "지식그래프 노드")]


def view_search(qs: dict) -> bytes:
    q = re.sub(r"[\x00-\x1f\x7f]", "", qs.get("q") or "").strip()[:100]  # 제어 글자(NUL 등)는 뺀다
    db = qs.get("db", "")
    every = qs.get("all") == "1"
    if db not in {k for k, _ in SEARCH_DBS}:
        db = ""
    opts = "".join(f"<option value='{E(k)}'{' selected' if k == db else ''}>{E(v)}</option>" for k, v in SEARCH_DBS)
    b = ["<h1>검색</h1><p class='muted small'>내려받아 둔 AKS 사전의 표제어와 "
         "지식그래프 노드에서 찾습니다. 이름, 한자, 다른 이름이 맞는 것을 먼저 보여 줍니다.</p>"
         f"<form method='get' action='{U('/search')}'><input name='q' value='{E(q)}' placeholder='예: 활옷, 교배례, 翟衣' "
         f"style='font:inherit;padding:5px 8px;width:300px' autofocus> <select name='db'>{opts}</select> <button>찾기</button></form>"]
    if q:
        try:
            from pipeline.search import INDEX_FILE, search
            if not Path(INDEX_FILE).exists():
                raise FileNotFoundError("검색 색인이 이 서버에 아직 없습니다")
            rows = search(q, db=db or None, limit=50, **({"per_name": 0} if every else {}))
        except FileNotFoundError as ex:
            b.append(f"<p class='err'>검색할 수 없습니다: {E(str(ex))}</p>")
            return page(f"검색 {q}", "".join(b))
        except Exception as ex:  # noqa: BLE001 - 예외 글(서버 경로가 들 수 있음)은 로그에만
            sys.stderr.write(f"검색 오류: {type(ex).__name__}: {ex}\n")
            b.append(f"<p class='err'>검색할 수 없습니다({E(type(ex).__name__)}). 되풀이되면 건의에 적어 주세요.</p>")
            return page(f"검색 {q}", "".join(b))
        skipped = sum(r.get("same_name_skipped", 0) for r in rows)
        more = ""
        if skipped and not every:
            more = (f" · 같은 DB의 같은 이름은 3건까지만 보임(약 {skipped}건 더 있음) "
                    f"<a href='{U('/search?' + urllib.parse.urlencode({'q': q, 'db': db, 'all': '1'}))}'>모두 보기</a>")
        cut = " · 50건까지만 보임(낱말을 더 좁혀 보세요)" if len(rows) >= 50 else ""
        b.append(f"<p class='small'>{len(rows)}건{more}{cut}</p><table><tr><th>DB</th><th>이름</th><th>범주</th><th>정의 한 줄</th><th>일치 방식</th></tr>")
        cons = registry().get("concepts", {})
        for r in rows:
            name = E(r.get("name", "")) + (f"({E(r['hanja'])})" if r.get("hanja") else "")
            if r.get("db") == "registry":
                stt = (cons.get(r.get("db_id", "")) or {}).get("status", "")
                name = (f"<a href='{U('/id/' + r.get('db_id', ''))}'>{name}</a> <span class='muted small'>{E(r.get('db_id', ''))}</span>"
                        + (f" <span class='badge{' b-prop' if stt == '제안' else ' b-old'}'>{E(stt)}</span>" if stt and stt != "정식" else ""))
            else:
                if r.get("url"):
                    name = checked_link(r["url"], name)
                name += f" <span class='muted small'>{E(r.get('db_id', ''))}{' · ' + E(r['note'][:60]) if r.get('note') else ''}</span>"
            b.append(f"<tr><td class='small'>{E(r.get('db_label', r.get('db', '')))}</td><td>{name}</td>"
                     f"<td class='small'>{E(r.get('category', ''))}</td><td class='small'>{E((r.get('gloss') or '')[:160])}</td>"
                     f"<td class='small muted'>{E(r.get('rule_ko', ''))}</td></tr>")
        b.append("</table>")
    return page(f"검색 {q}" if q else "검색", "".join(b))


def _pair_text(v) -> str:
    return v if isinstance(v, str) else " · ".join(sub_name(x) for x in v)


def view_schema(sc: dict | None = None) -> bytes:
    sc = sc or SCHEMA.load()
    b = [f"<h1>스키마 판 {sc['schema_version']}</h1>"
         "<p class='small note' id='schema-voice'>아래 설명은 스키마 파일의 글을 그대로 보여 줍니다. 분석 지시문도 겸해 다른 화면과 문체가 다릅니다.</p>"
         f"<p class='muted'>{E(sc.get('about', ''))}</p>"
         f"<p class='small'>기계가 읽는 정본은 <a href='{U('/files/out/schema.json')}'>schema.json</a>입니다. "
         "고정 칸은 화면에서 바꿀 수 없고, 확장 칸은 더하거나 그만 쓰거나 막을 수 있습니다.</p>"]
    ekc = sc.get("fixed", {}).get("ekc") or {}
    if ekc:
        doi = ekc.get("doi", "")
        b.append(f"<h2>바탕 어휘: {E(ekc.get('release', ''))}</h2><div class='kv'>"
                 f"<div>이름공간</div><div><code>ekc:</code> = {E(ekc.get('namespace', ''))}</div>"
                 f"<div>판 IRI</div><div>{E(ekc.get('version_iri', ''))}</div>"
                 + (f"<div>DOI</div><div><a href='https://doi.org/{E(doi)}' target='_blank' rel='noopener'>{E(doi)}</a></div>" if doi else "")
                 + f"</div><p class='small muted'>{E(ekc.get('note', ''))}</p>")
        iri = sc["fixed"].get("upper_iri") or {}
        b.append("<table><tr><th>상위 클래스</th><th>주소</th><th>하위 클래스</th></tr>"
                 + "".join(f"<tr><td style='border-left:5px solid {CLASS_COLOR.get(u, '#999')}'>{E(lab)}</td><td>{E(iri.get(u, ''))}</td>"
                           f"<td class='small'>{E(' · '.join(sub_name(k) for k, v in sc.get('subclasses', {}).items() if v.get('upper') == u and v.get('status', 'active') == 'active'))}</td></tr>"
                           for u, lab in sc["fixed"]["upper_classes"].items()) + "</table>")
    tl = sc.get("three_layers")
    if tl:
        b.append(f"<h2>세 층: 의례 유형 · 실제 있었던 일 · 기록</h2><p class='small'>{E(tl.get('about', ''))}</p>"
                 "<table><tr><th>층</th><th>상위 클래스</th><th>하위 클래스</th><th>예</th><th>잇는 관계</th></tr>"
                 + "".join(f"<tr><td>{E(r['layer'])}</td><td>{E(r['upper'])}</td><td>{E(r['ours'])}</td><td class='small'>{E(r['example'])}</td>"
                           f"<td class='small'>{E(r['links'])}</td></tr>" for r in tl.get("rows", []))
                 + f"</table><p class='small muted'>{E(tl.get('scene', ''))}</p>")
    ax = sc.get("tric_axes")
    if ax:
        b.append(f"<h2>TRIC 고유 모형: 고증에 필요한 네 축</h2><p class='small muted'>{E(ax.get('about', ''))}</p>"
                 "<table><tr><th>축</th><th>TRIC 고유</th><th>EKC · dcterms로 안 되는 까닭</th><th>쓰는 곳</th></tr>"
                 + "".join(f"<tr><td>{E(r['axis'])}</td><td>{E(r['ours'])}</td><td class='small'>{E(r['why'])}</td><td class='small'>{E(r['where'])}</td></tr>"
                           for r in ax.get("rows", [])) + "</table>")
    b.append("<h2>바뀐 기록</h2><table><tr><th>판</th><th>때</th><th>누가</th><th>왜</th><th>무엇</th></tr>")
    for ch in sc.get("changes", []):
        b.append(f"<tr><td>{ch.get('version')}</td><td>{E(ch.get('at', ''))}</td><td>{E(ch.get('by', ''))}</td><td class='small'>{E(ch.get('why', ''))}</td>"
                 "<td class='small'><ul>" + "".join(f"<li>{E(w)}</li>" for w in ch.get("what", [])) + "</ul></td></tr>")
    b.append("</table><h2>하위 클래스</h2><table><tr><th>코드</th><th>이름</th><th>상위</th><th>EKC 2025</th><th>접두어</th><th>LLM이 고름</th>"
             "<th>사람 판단</th><th>채우는 것</th><th>정의</th><th>예</th></tr>")
    for k, v in sc.get("subclasses", {}).items():
        st = "" if v.get("status", "active") == "active" else f" <span class='badge b-old'>{E(v['status'])}</span>"
        b.append(f"<tr><td>{E(k)}{' <span class=badge>고정</span>' if v.get('fixed') else ''}{st}</td><td>{E(v.get('name', ''))}</td><td>{E(v.get('upper', ''))}</td>"
                 f"<td class='small'>{E(v.get('ekc_class', ''))}{' (갈래 ' + E(v['ekc_genre']) + '일 때)' if v.get('ekc_genre') else ''}</td>"
                 f"<td>{E(SCHEMA.prefix_text(v.get('prefix', '')))}</td><td>{E(v.get('llm_pick', ''))}</td><td>{E(v.get('judged') or '')}</td>"
                 f"<td class='small'>{E(v.get('filled_by', ''))}</td><td class='small'>{E(v.get('desc', ''))}"
                 + (f"<br><span class='muted'>이웃: {E(v['neighbors'])}</span>" if v.get("neighbors") else "")
                 + (f"<br><span class='muted'>이름 짓기: {E(v['name_rule'])}</span>" if v.get("name_rule") else "")
                 + f"</td><td class='small'>{E(', '.join(v.get('examples', [])))}</td></tr>")
    b.append("</table><h2>관계</h2><table><tr><th>관계</th><th>시작 → 끝</th><th>채우는 것</th><th>상태</th><th>뜻</th></tr>")
    for rel, v in sc.get("relations", {}).items():
        pairs = v.get("pairs", [])
        for i, p in enumerate(pairs):
            st = p.get("status", "active")
            b.append("<tr>" + (f"<td rowspan='{len(pairs)}'>{E(rel)}{' <span class=badge>고정</span>' if v.get('fixed') else ''}</td>" if i == 0 else "")
                     + f"<td>{E(_pair_text(p['from']))} → {E(_pair_text(p['to']))}"
                     + (f" <span class='muted small'>({E(p['layer'])})</span>" if p.get("layer") else "") + "</td>"
                     f"<td class='small'>{E(', '.join(p.get('filled_by', [])))}</td>"
                     f"<td>{'<span class=err>막음</span>' if st == 'blocked' else E(st)}</td>"
                     + (f"<td rowspan='{len(pairs)}' class='small'>{E(v.get('desc', ''))}</td>" if i == 0 else "")
                     + "</tr>")
    b.append("</table><h2>추가 칸</h2><table><tr><th>칸</th><th>붙는 곳</th><th>채우는 것</th><th>뜻</th></tr>")
    for k, v in sc.get("extra_fields", {}).items():
        b.append(f"<tr><td>{E(k)}</td><td class='small'>{E(_pair_text(v.get('applies_to', [])))}</td>"
                 f"<td class='small'>{E(', '.join(v.get('filled_by', [])))}</td><td class='small'>{E(v.get('desc', ''))}</td></tr>")
    b.append("</table><h2>고정 값</h2><table><tr><th>칸</th><th>값</th></tr>")
    for k, v in sc["fixed"]["values"].items():
        b.append(f"<tr><td>{E(k)}</td><td>{E(' · '.join(v))}</td></tr>")
    b.append(f"</table><p class='small'>주제: {E(' · '.join(k for k, v in sc.get('topics', {}).items() if v.get('status', 'active') == 'active'))}</p>")
    return page(f"스키마 판 {sc['schema_version']}", "".join(b))


# ---------- 입력 · 올리기 · 작업 · 바뀐 기록 · 비용(결정 8 · 17 · 40 · 43) ----------

def usd_text(v, nd: int = 3, unit: str = "달러") -> str:
    return "" if v is None else f"{float(v):.{nd}f}{unit}"


def is_admin(alias: str) -> bool:
    return alias in _req.app.admins()


def can_make(alias: str) -> bool:
    """새로 짓는 쓰기(노드 만들기 · 사료 기준 쓰기와 고치기 · 재현 잇기 · 나무 고치기 · 제안을 정식으로 · 노드에 그림 잇기, 물음 13)를
    하는 사람: 관리자, 그리고 열린 사이트(견본, v0.8.4, D-0014)의 손님. 사이트 관리(백업 · 초기화 · 되살리기 · 골라 지우기 ·
    작업 승인 · 건의 상태)와 사료 기준의 승인은 그대로 관리자 · 승인자만."""
    s = session()
    return is_admin(alias) or bool(s and s.guest and s.alias == alias)


def sees_admin(s) -> bool:
    """관리 메뉴와 관리 탭이 보이는 사람: 관리자, 그리고 열린 사이트(견본)의 손님(v0.9.2, D-0018: 화면만 보고 단추는 관리자만)."""
    return bool(s) and (is_admin(s.alias) or (s.guest and bool(_req.app.open_as)))


def locked_ids() -> set[str]:
    """견본에서 보기만 하게 잠근 자료 · 사료 기준의 id(v0.9.2, D-0018): config.toml [server] locked. 요청마다 읽는다."""
    v = config()["server"].get("locked", [])
    return {str(x) for x in v} if isinstance(v, list) else set()


_LOCK_DIRECT_RE = re.compile(r"/(?:input|exemplar)/([A-Za-z0-9-]+)(?:/|$)")
_LOCK_NODE_RE = re.compile(r"/(?:id|review/evidence|proposals)/([A-Za-z0-9-]+)/")


def lock_target(path: str) -> str:
    """이 주소가 가리키는 잠근 것의 id(없으면 ""): 잠근 자료 · 사료 기준, 또는 잠근 자료에만 드는 노드(드는 장면이 모두 잠김)."""
    lk = locked_ids()
    if not lk:
        return ""
    m = _LOCK_DIRECT_RE.match(path)
    if m:
        return m.group(1) if m.group(1) in lk else ""
    m = _LOCK_NODE_RE.match(path)
    if m:
        uses = node_uses(m.group(1))
        if uses and all(iid in lk for _, iid, _, _ in uses):
            return m.group(1)
    return ""


def lock_why(path: str, s) -> str:
    """잠근 것을 바꾸는 POST이면 받지 않는 까닭(관리자는 늘 "")."""
    if s is None or is_admin(s.alias):
        return ""
    k = lock_target(path)
    return (f"{josa(k, '은/는')} 견본에서 보기만 하게 잠가 두었습니다. 판정이나 고치기는 홈의 안내에 적은, 잠기지 않은 장면에서 "
            "해 보세요. 견본은 매일 새벽 처음 상태로 돌아갑니다." if k else "")


def lock_band(path: str) -> str:
    """잠근 자료 · 사료 기준 · 노드 화면 위의 띠(관리자에게는 없음)."""
    s = session()
    if s is None or is_admin(s.alias) or not locked_ids():
        return ""
    k = lock_target(path if path.endswith("/") else path + "/")
    return (f"<div class='lockband'>보기만: {E(josa(k, '은/는'))} 견본에서 잠가 둔 끝난 예시입니다. "
            "판정이나 고치기를 눌러도 저장되지 않습니다. 직접 해 보려면 홈의 안내에 적은 장면을 여세요.</div>" if k else "")


def can_start_llm(alias: str) -> bool:
    return config()["server"].get("run_by", "admins") == "all" or is_admin(alias)


def csrf_field() -> str:
    return f"<input type='hidden' name='csrf' value='{E(session().csrf)}'>"


def roles_badges(roles) -> str:
    return "".join(f"<span class='badge{' b-meta' if r == '대상' else ''}'>{'분석 대상' if r == '대상' else E(r)}</span>" for r in roles or [])


def input_target(meta: dict) -> bool:
    from pipeline.s1_register import is_target
    return is_target(meta)


def rel_path(p: Path) -> str:
    """tric 명령에 넘길 입력 폴더(저장소 안이면 상대 경로)."""
    try:
        return str(p.resolve().relative_to(ROOT.resolve()))
    except ValueError:
        return str(p.resolve())


def cost_text(est: dict) -> str:
    """예상 비용 한 줄(v0.8.2: LLM을 부르지 않으면 '0~0회 · 0.00~0.00달러' 대신)."""
    if not est.get("calls_max"):
        return "LLM 부르지 않음(돈 들지 않음)"
    return f"LLM {est['calls_min']}~{est['calls_max']}회 · {est['usd_min']:.2f}~{est['usd_max']:.2f}달러"


def unit_text(est: dict, k: str) -> str:
    """어림 상자의 회당 값 한 단계. v0.12.2부터 평균 ~ 가장 비쌌던 호출(작업에 남은 그 전 어림은 평균만)."""
    lo, hi = est["unit_usd"][k], (est.get("unit_high_usd") or {}).get(k)
    return f"{E(NM.stage(k))} {lo:.3f}" + (f"~{hi:.3f}" if hi is not None and hi != lo else "")


def estimate_box(est: dict) -> str:
    rows = "".join(f"<tr><td>{E(x['input'])}</td><td>{x['calls_min']}~{x['calls_max']}회</td>"
                   f"<td>{x['usd_min']:.2f}~{x['usd_max']:.2f}달러</td>"
                   f"<td class='small'>{E(', '.join(f'{NM.stage(k)} {v[0]}~{v[1]}' for k, v in x['detail'].items()) or '부르지 않음(캐시)')}</td></tr>"
                   for x in est["inputs"])
    warn = f"<p class='err'>분석하지 않습니다: {E(est['why'])}</p>" if not est["allowed"] else ""
    return (f"<div class='kv'><div>호출 방식 · 모델</div><div>{E(est['route'])} · {E(est['model'])}</div>"
            f"<div>예상 비용</div><div>{E(cost_text(est))}"
            + ((" <span class='muted small'>(회당: " + " · ".join(unit_text(est, k) for k in est["unit_usd"])
                + (", 지난 기록의 평균 ~ 가장 비쌌던 호출)" if est.get("unit_high_usd") else ", 지난 기록의 평균)") + "</span>")
               if est.get("calls_max") else "") + "</div>"
            f"<div>남은 돈</div><div>{E(est['remaining_text'])}"
            + (f" · 남음 {est['remaining_usd']:.2f}달러" if est["remaining_usd"] is not None else "") + "</div></div>"
            + (f"<table><tr><th>자료</th><th>호출</th><th>예상 비용</th><th>단계</th></tr>{rows}</table>" if len(est["inputs"]) > 1 else "")
            + warn)


def reserved_usd(exclude: int | None = None) -> float:
    """줄 선 돈 드는 작업(승인 대기 · 기다림 · 도는 중)의 예상 비용 상한 합. 남은 돈 규칙이 둘 이상의 작업을 합쳐 보게(결정 43)."""
    return sum(((j.get("estimate") or {}).get("usd_max") or 0) for j in _req.app.jobs.all()
               if j["state"] in ("승인 대기", "기다림", "도는 중") and not j.get("no_llm") and j["id"] != exclude)


def input_estimate(x: dict, exclude: int | None = None) -> dict:
    from pipeline import estimate as est
    m = x["meta"]
    return est.estimate([(x["id"], input_target(m), m.get("kind", ""))], reserved_usd(exclude))


def last_failed(iid: str) -> dict | None:
    """그 입력이 든 마지막 작업이 실패했으면 그 작업(화면이 옛 결과를 '끝'으로 보이지 않게 알린다)."""
    js = [j for j in _req.app.jobs.all() if iid in (j.get("inputs") or []) and len(j.get("inputs") or []) == 1]
    j = max(js, key=lambda j: j["id"]) if js else None
    return j if j and j.get("state") == "실패" else None


def failed_badge(iid: str, link: bool = True) -> str:
    j = last_failed(iid)
    if not j:
        return ""
    txt = f"마지막 작업 {j['id']} 실패: 지금 보이는 것은 그 전 결과"
    if not link:  # 카드는 통째로 링크라 안에 링크를 두지 않는다
        return f"<div><span class='badge b-차이' title='{E(j.get('note', ''))}'>{E(txt)}</span></div>"
    return f" <a class='badge b-차이' href='{U(f'/job/{j['id']}')}' title='{E(j.get('note', ''))}'>{E(txt)}</a>"


def stage_marks(st: dict, graph: bool, kind: str) -> str:
    names = {1: "등록", 2: "요소" if graph else ("OCR" if kind == "E3" else "-"), 3: "매칭" if graph else "-",
             4: "근거" if graph else "확인", 5: "출력" if graph else "-"}
    return " ".join(f"<span class='badge{' b-확실' if st.get(k) else ''}' title='{k}단계'>{E(v)}</span>"
                    for k, v in names.items() if v != "-")


def scene_card(iid: str, st: dict, work: str = "") -> str:
    """자료 화면의 장면 카드(분석 전이면 올린 원본에서, 분석했으면 결과에서 읽는다)."""
    c, m = st["cut"], st["x"]["meta"]
    if c is None:  # 막 올려 아직 등록(1단계) 전
        files = m.get("files") or []
        img = f"<img src='{U(f'/src/{iid}/' + files[0]['file'])}' style='width:100%;max-height:150px;object-fit:cover'>" if files else ""
        return (f"<div class='card'><a href='{U('/input/' + iid)}'>{img}<div><b>{E(iid)}</b> "
                + "".join(f"<span class='badge'>{E(t)}</span>" for t in m.get("topic") or [])
                + f"</div><div class='small'>{E(m.get('title', ''))}</div>{work}"
                f"<div class='small muted'>프레임 {len(files)} · {E(span_text(m))}</div>"
                f"<div>{phase_badge(st)}</div></a></div>")
    reg = c["reg"]
    sc = reg_scene(reg)
    dep = [e for e in c["edges"] if e["relation"] == "ekc:depicts"] if st["analyzed"] else []
    n_prop = sum(1 for e in dep if c["nodes"].get(e["target"], {}).get("상태") == "제안")
    thumb = reg["images"][0]["file"] if reg.get("images") else ""
    seq = reg.get("sequence") or {}
    return (f"<div class='card'><a href='{U('/input/' + iid)}'>"
            + (f"<img src='{img_url(iid, thumb)}' style='width:100%;max-height:150px;object-fit:cover'>" if thumb else "")
            + f"<div><b>{E(iid)}</b> · {E(sc.get('id', ''))} {topic_badges(reg)}</div>{failed_badge(iid, link=False)}"
            f"<div class='small'>{E(reg.get('title', ''))}</div>{work}"
            + (f"<div class='small muted'>시퀀스 {E(str(seq.get('order', '')))}번째 · {E(span_text(reg))}</div>" if seq else "")
            + f"<div class='small muted'>프레임 {len(reg.get('images', []))}"
            + (f" · 요소 {len(dep) - n_prop}" + (f" + 제안 {n_prop}" if n_prop else "") if st["analyzed"] else "") + "</div>"
            f"<div>{phase_badge(st)}" + (f"<span class='badge' title='이 장면의 검수를 맡은 사람'>{E(claim_text(st))}</span>" if st.get("claim") else "")
            + "</div></a></div>")


def view_inputs() -> bytes:
    """자료 > 분석 대상: 분석 대상인 자료(지금은 영상 장면)를 저작마다 카드로."""
    sts = input_states()
    scenes = {iid: st for iid, st in sts.items() if st["target"]}
    tj, tm = sum(st["judged"] for st in scenes.values()), sum(st["to_judge"] for st in scenes.values())
    b = [f"<h1>장면 목록 ({len(scenes)})</h1><p class='muted'>등록된 장면을 하나씩 작업합니다. "
         f"검수 판정 <b>{tj} / {tm}</b>. "
         + cross_note("reg", "새 장면 가져오기") + "</p>"]
    by_work: dict[tuple, list[str]] = {}
    for iid, st in scenes.items():
        w = reg_work(st["cut"]["reg"]) if st["cut"] else {}
        mw = st["x"]["meta"].get("work") or {}
        by_work.setdefault((w.get("id") or "", w.get("title") or mw.get("title", ""), w.get("nature") or mw.get("nature", "")), []).append(iid)

    def order(i: str):
        reg = scenes[i]["cut"]["reg"] if scenes[i]["cut"] else {}
        return ((reg.get("sequence") or {}).get("order", 0), reg_scene(reg).get("start", ""), i)
    # 저작(영상)마다 이어서 한 격자에 놓는다. 저작 이름은 카드 안에 적는다(저작 하나에 장면이 하나뿐인 것이 많다)
    b.append("<div class='cards'>")
    for (wid, title, nature), iids in sorted(by_work.items(), key=lambda kv: (kv[0][0] == "", kv[0])):
        work = f"<div class='small muted work' title='{E(title)} · {E(nature)}'>{E(wid + ' · ' if wid else '')}{E(title)}</div>"
        b.extend(scene_card(i, scenes[i], work + scene_todo(i, scenes[i])) for i in sorted(iids, key=order))
    b.append("</div>")
    if not scenes:
        b.append("<p class='muted'>아직 장면이 없습니다. 장면은 등록 > 장면 가져오기에서 가져옵니다.</p>")
    return page("장면 작업: 장면 목록", "".join(b))


def scene_todo(iid: str, st: dict) -> str:
    """장면 카드의 지금 단계 · 다음 할 일 한 줄."""
    marks = scene_marks(iid, st)
    now = scene_now(marks)
    if all(marks):
        nxt = "모두 끝남"
    elif now == 1:
        nxt = {"분석 중": "분석하는 중", "승인 대기": "분석 시작 승인을 기다림", "분석 실패": "분석 실패, 다시 분석 필요"}.get(
            st["phase"], "사람이 아는 정보를 적고 분석 시작")
    elif now == 2:
        nxt = f"검수에서 판정 {st['judged']} / {st['to_judge']}"
    else:
        nxt = "사료 기준과 연결해 비교"
    return f"<div class='small scene-step'><b>{now} {E(SCENE_STEPS[now - 1])}</b> · {E(nxt)}</div>"


def evidence_result(iid: str, reg: dict) -> tuple[str, str]:
    """근거 자료 하나의 (출처 링크, 등록 · 확인 결과)."""
    d = DATA / iid
    res = ""
    if reg["kind"] == "E3":
        o = read_json(d / "02_ocr.json")
        if o:
            cmpr = o.get("compare_pdftotext", {})
            res = (f"<a href='{U('/files/data/' + iid + '/02_ocr.json')}'>OCR 결과</a> · {len(o.get('text', ''))}자"
                   + (f" · PDF에서 뽑은 글과 일치율 {cmpr.get('ratio')}" if cmpr else ""))
    elif reg["kind"] == "E4":
        res = f"글 {sum(len(t['body']) for t in reg.get('texts', []))}자 · 관련 요소 {E(', '.join(reg.get('related_elements', [])))}"
    elif reg["kind"] == "E5":
        res = f"주소 {len(reg.get('urls', []))}개"
    else:
        res = f"이미지 {len(reg.get('files', []))}장" + IUI.ship_summary(iid)
    ver = {r["url"]: r for r in (read_json(d / "04_verify.json") or {}).get("urls", [])}
    src = (reg.get("source") or {}).get("url", "")
    src_html = ""
    if src:
        v = ver.get(src)
        src_html = (f"<a href='{H(src)}' target='_blank' rel='noopener noreferrer'>출처</a>" if v and v["opened"]
                    else f"출처 주소 <span class='badge b-none'>{'열리지 않음' if v else '확인 전'}</span>")
    if reg["kind"] == "E5":
        ok = [r for r in ver.values() if r.get("role") == "주소 목록"]
        res += (f" · 열림 {sum(r['opened'] for r in ok)} · 표제어 맞음 {sum(1 for r in ok if r.get('headword_ok'))}"
                if ok else " · 주소 확인 전")
    return src_html, res


def evidence_content(iid: str, reg: dict) -> str:
    """근거 자료에 올린 내용(v0.8.2): 글(E4)의 본문(앞 몇 줄, 나머지는 접음) · 주소 목록(E5, 열어 본 것은 링크와 표제어 맞음 표지).
    등록 전이면 빈 글(올린 원본은 설정 > 원본과 중간 파일)."""
    out = []
    for t in reg.get("texts") or []:
        body = (t.get("body") or "").strip()
        if not body:
            continue
        lines = body.splitlines()
        head, rest = "\n".join(lines[:4]), "\n".join(lines[4:])
        if len(head) > 400:
            head, rest = head[:400], head[400:] + ("\n" + rest if rest else "")
        out.append(f"<div>올린 글</div><div><p class='small' style='white-space:pre-wrap;margin:0'>{E(head)}</p>"
                   + (f"<details class='fold'><summary>나머지 {len(rest):,}자</summary><p class='small' style='white-space:pre-wrap'>{E(rest)}</p></details>"
                      if rest.strip() else "") + "</div>")
    urls = reg.get("urls") or []
    if urls:
        ver = {_url_key(r["url"]): r for r in (read_json(DATA / iid / "04_verify.json") or {}).get("urls", []) if r.get("url")}
        rows = []
        for r in urls:
            v = ver.get(_url_key(r.get("url", "")))
            mark = ("<span class='badge b-none'>확인 전</span>" if v is None else
                    "<span class='badge b-none'>열리지 않음</span>" if not v.get("opened") else
                    "<span class='badge b-확실'>표제어 맞음</span>" if v.get("headword_ok") else
                    "<span class='badge b-불확실'>표제어 다름</span>" if v.get("headword_ok") is False else "")
            link = (f"<a href='{H(r['url'])}' target='_blank' rel='noopener noreferrer'>{E(r['url'])}</a>" if v and v.get("opened")
                    else E(r.get("url", "")))
            rows.append(f"<tr><td>{E(r.get('name', ''))}</td><td class='small'>{E(sub_name(r['subclass']) if r.get('subclass') else '')}</td>"
                        f"<td class='small'>{link}</td><td>{mark}</td><td class='small'>{E(r.get('note', ''))}</td></tr>")
        out.append("<div>올린 주소</div><div><table><tr><th>이름</th><th>하위 클래스</th><th>주소</th><th>확인</th><th>비고</th></tr>"
                   + "".join(rows) + "</table></div>")
    return "".join(out)


def evidence_note(kind: str, note: str) -> str:
    """근거 자료 목록의 비고. 등록 기록에 적힌 글은 그때의 글이라(v0.6.0 전의 '등록만 한다', v0.9.4 전의 해라체), 종류마다 지금 글로 보인다."""
    from pipeline.s1_register import REGISTER_NOTES
    return REGISTER_NOTES.get(kind, note) if note else note


def evidence_usage() -> dict[str, set[str]]:
    """사람이 올린 근거 자료가 어느 요소(노드)의 근거로 걸렸나: 자료 id -> 노드 id들. 4단계 결과에서 센다
    (글 근거는 texts의 input, 주소 목록은 후보의 찾은 길 '근거 입력 <id>')."""
    use: dict[str, set[str]] = {}
    for p in sorted(DATA.glob("*/04_evidence.json")):
        d = read_json(p) or {}
        for nid, nd in (d.get("nodes") or {}).items():
            for t in nd.get("texts") or []:
                if t.get("input"):
                    use.setdefault(t["input"], set()).add(nid)
            for cd in nd.get("candidates") or []:
                m = re.match(r"근거 입력 (\S+)", cd.get("via") or "")
                if m:
                    use.setdefault(m.group(1), set()).add(nid)
    return use


def used_text(iid: str, kind: str, reg: dict | None, use: dict[str, set[str]], nodes: dict[str, dict]) -> str:
    """근거 자료 목록의 '쓰인 곳' 칸."""
    if not reg:
        return "<span class='muted'>등록 전</span>"
    parts = []
    if kind in ("E4", "E5"):
        n = len(use.get(iid, ()))
        if n:
            parts.append(f"요소 {n}개의 근거 후보")
        norm = read_json(DATA / iid / "06_norm.json") or {}
        if norm.get("relations"):
            parts.append(f"규범 관계 {len(norm['relations'])}개")
    elif kind == "E2":
        names = {reg.get("title", "")} | set(reg.get("related_elements") or [])
        n = sum(1 for x in nodes.values() if x.get("name") in names and not is_media(x.get("subclass", "")))
        if n:
            parts.append(f"요소 {n}개의 검수 화면에 사진으로")
    if kind in ("E1", "E2", "E3"):
        n = IUI.linked_count(iid)  # v0.6.0: 노드에 이은 그림
        if n:
            parts.append(f"노드 {n}개에 그림으로")
    if parts:
        return " · ".join(parts)
    return "<span class='muted'>아직 쓰이지 않음</span>"


def view_inputs_evidence() -> bytes:
    """자료 > 근거 자료: 사람이 올린 그림 · 유물 사진 · 문헌 쪽 · 글 · AKS 주소."""
    sts = input_states()
    ev = {iid: st for iid, st in sts.items() if not st["target"]}
    nodes = all_nodes()
    know = [n for n in nodes.values() if not is_media(n.get("subclass", ""))]
    n_auto = sum(1 for n in know if n.get("aks_url") and n.get("근거_상태") != "사람 확인")
    n_human = sum(1 for n in know if n.get("근거_상태") == "사람 확인")
    use = evidence_usage()
    b = [f"<h1>근거 자료 ({len(ev)})</h1>"
         "<p class='muted'>요소의 근거는 두 가지로 붙습니다.</p>"
         "<ul class='muted'><li><b>자동으로</b>: 분석이 AKS 사전(한국민족문화대백과사전, 반차도 복식, 주제어 사전, 관직명, 조선왕조실록사전)에서 "
         "요소 이름으로 찾은 항목을 요소마다 붙입니다. 사람이 올리지 않아도 됩니다.</li>"
         "<li><b>사람이 올려서</b>: 아래 목록입니다. 분석할 때 이름으로 찾아 근거로 씁니다.</li></ul>"
         f"<p>지금 자동으로 붙은 AKS 근거: <a href='{U('/graph')}'>요소(노드) <b>{n_auto}</b>개</a>"
         + (f" · 사람이 검수에서 근거를 확인한 요소 {n_human}개" if n_human else "")
         + f" · 사람이 올린 근거 자료 <b>{len(ev)}</b>개 <a class='btn' href='{U('/upload')}'>자료 올리기</a></p>"
         "<table><tr><th>자료</th><th>종류</th><th>제목</th><th>상태</th><th>쓰인 곳</th><th>등록 · 확인 결과</th><th>비고</th></tr>"]
    for iid, st in ev.items():
        m = st["x"]["meta"]
        reg = read_json(DATA / iid / "01_register.json")
        src_html, res = evidence_result(iid, reg) if reg and reg.get("kind") else ("", "")
        b.append(f"<tr><td><a href='{U('/input/' + iid)}'>{E(iid)}</a></td>"
                 f"<td class='small'>{E(inputs.KINDS.get(m.get('kind', ''), {}).get('name', m.get('kind', '')))}</td>"
                 f"<td>{E(m.get('title', ''))}" + (f" · {src_html}" if src_html else "") + f"</td><td>{phase_badge(st)}{failed_badge(iid)}</td>"
                 f"<td class='small'>{used_text(iid, m.get('kind', ''), reg, use, nodes)}</td><td class='small'>{res}</td>"
                 f"<td class='small'>{E(evidence_note(m.get('kind', ''), (reg or {}).get('note', '') or m.get('note', '')))}</td></tr>")
    b.append("</table><p class='muted small'>글과 주소는 분석이 근거 후보로 쓰고, "
             "유물 사진은 이름이 같은 요소의 검수 화면에 나옵니다. 그림, 유물 사진, 문헌 쪽 이미지는 분석하지 않으며, 관리자가 노드 화면에서 "
             "그림을 노드에 연결할 수 있습니다.</p>")
    return page("자료: 근거 자료", "".join(b))


def view_inputs_all() -> bytes:
    """자료 > 모두(표): 모든 자료의 쓰임과 단계."""
    sts = input_states()
    pick = [iid for iid, st in sts.items() if can_delete(st["x"])]
    btn = (f"<p class='btns'><button type='submit' class='bad'>고른 것 지우기</button> <span class='muted small'>체크한 자료를 보관으로 옮깁니다"
           f"(다음 화면에서 한 번 더 확인). 관리자는 모든 자료를, 그 밖의 사람은 자기가 올린 자료만 지울 수 있습니다.</span></p>")
    b = [f"<h1>모든 자료 ({len(sts)})</h1><p class='muted small'>쓰임은 자료 화면의 설정에서 바꿉니다.</p>"
         + (f"<form method='get' action='{U('/inputs/delete')}' class='pickform'>{btn}" if pick else "")
         + "<table><tr><th>" + ("<input type='checkbox' data-check-all title='모두 고르기'>" if pick else "") + "</th>"
         "<th>자료</th><th>종류</th><th>제목</th><th>쓰임</th><th>상태</th><th>단계</th><th>저장 위치</th><th>올린 사람</th></tr>"]
    for iid, st in sts.items():
        x = st["x"]
        m = x["meta"]
        kn = inputs.KINDS.get(m.get("kind", ""), {}).get("name", m.get("kind_name", ""))
        box = f"<input type='checkbox' name='id' value='{E(iid)}'>" if iid in pick else ""
        b.append(f"<tr><td>{box}</td><td><a href='{U('/input/' + iid)}'>{E(iid)}</a></td><td class='small'>{E(kn)}</td>"
                 f"<td>{E(m.get('title', ''))}</td><td>{roles_badges(m.get('roles') or [])}</td><td>{phase_badge(st)}</td>"
                 f"<td class='small'>{stage_marks(x['stages'], st['target'], m.get('kind', ''))}{failed_badge(iid)}</td>"
                 f"<td class='small'>{E(x['where'])}</td><td class='small'>{E(m.get('added_by', ''))}</td></tr>")
    b.append("</table>" + (f"{btn}</form>" if pick else ""))
    if not sts:
        b.append(f"<p class='muted'>아직 자료 없음. <a href='{U('/upload')}'>올리기</a></p>")
    return page("자료: 모두", "".join(b))


def human_form(iid: str, meta: dict, label: str = "저장하고 그래프에 반영", disabled: bool = False) -> str:
    sc = meta.get("scene") or {}
    kn = sc.get("known") or {}
    w = meta.get("work") or {}
    v = lambda k: E((", " if k == "events" else " · ").join(kn.get(k) or []))  # noqa: E731  사건은 이름에 ‘ · ’가 있어 쉼표로
    return (f"<form method='post' action='{U('/input/' + iid + '/human')}' class='kv' id='human'>{csrf_field()}"
            "<div>인물</div><div><input name='people' value='" + v("people") + "' size=50 placeholder='예: 고종 · 명성후'></div>"
            "<div>단체</div><div><input name='groups' value='" + v("groups") + "' size=50></div>"
            "<div>사건</div><div><input name='events' value='" + v("events") + "' size=50 placeholder='예: 1866년 고종 가례'></div>"
            "<div>고유 장소</div><div><input name='places' value='" + v("places") + "' size=50 placeholder='예: 창경궁 · 문정전'> "
            f"<span class='muted small'><a href='{U('/graph/places')}'>장소 계층</a>에 있는 이름만 받습니다</span></div>"
            f"<div>절차</div><div><input name='procedure' value='{E(sc.get('procedure', ''))}' size=24 placeholder='예: 교배례'> "
            f"근거 <input name='procedure_basis' value='{E(sc.get('procedure_basis', ''))}' size=24 placeholder='예: 화면 자막 · 추정'></div>"
            + (f"<div>저작이 기록한 행사</div><div><input name='work_event' value='{E(w.get('event', ''))}' size=50 placeholder='예: 2025 운현궁 가례 재현'></div>"
               if records_event(w.get("nature", "")) else "") +
            f"<div></div><div><button type='submit' class='{'btn' if label != '저장하고 그래프에 반영' else ''}'{' disabled' if disabled else ''}>{E(label)}</button> "
            "<span class='muted small'>모두 선택 사항이니 아는 만큼 적으세요. "
            "여럿이면 ‘ · ’나 쉼표로 나누세요. 사건은 이름에 ‘ · ’가 들어갈 수 있어 쉼표로만 나눕니다. LLM에는 가지 않고 그래프에 바로 반영됩니다. "
            "이미 분석한 자료면 화면에서 찾은 요소는 그대로 두고 사람이 아는 정보만 다시 반영합니다(돈이 들지 않음). "
            "아직 분석하지 않은 자료면 분석을 처음부터 합니다(돈이 듭니다).</span></div></form>")


def add_target_note(iid: str, kind: str, target: bool) -> str:
    """분석 대상이 아닌 영상 장면 · 캡처 묶음이면, 대상을 더했을 때의 예상 비용을 누르기 전에 보인다(결정 17)."""
    if target or kind not in ("S1", "S2", "E1"):
        return ""
    from pipeline import estimate as est_mod
    est = est_mod.estimate([(iid, True, kind)], reserved_usd())
    who = "관리자라 누르면 바로 분석합니다" if can_start_llm(session().alias if session() else "") else "누르면 관리자의 승인을 기다립니다"
    return (f"<p class='small warnline'>대상을 더하면 예상 비용: {E(cost_text(est))}({E(est['route'])} · {E(est['model'])}). {who}.</p>")


def est_line(est: dict) -> str:
    return (f"예상 비용: {cost_text(est)}"
            + (f" · 남은 돈 {est['remaining_usd']:.2f}달러" if est.get("remaining_usd") is not None else ""))


def run_form(iid: str, est: dict, label: str, primary: bool = True) -> str:
    s = session()
    who = "" if can_start_llm(s.alias) or est["calls_max"] == 0 else " <span class='muted small'>관리자가 아니어서 누르면 관리자의 승인을 기다립니다.</span>"
    return (f"<p>{E(est_line(est))}</p>" + ("" if est["allowed"] else f"<p class='err'>지금은 분석할 수 없습니다: {E(est['why'])}</p>")
            + f"<form method='post' action='{U('/input/' + iid + '/run')}'>{csrf_field()}"
            f"<button type='submit' class='{'btn' if primary else ''}'{'' if est['allowed'] else ' disabled'}>{E(label)}</button>{who}</form>"
            f"<details class='small'><summary>예상 비용 자세히</summary>{estimate_box(est)}</details>")


def progress_band(iid: str, st: dict) -> str:
    """자료 화면 맨 위의 진행 띠(결정 85): 올림 → 분석 → 검수. 지금 걸음의 단추 하나만 크게 보인다."""
    s = session()
    x, j = st["x"], st["job"]
    m = x["meta"]
    who = " · ".join(v for v in (m.get("added_by", ""), (m.get("added_at") or "")[:10]) if v) or x["where"]
    target, done2 = st["target"], (st["analyzed"] if st["target"] else bool(x["stages"].get(1)))
    done3 = bool(st["to_judge"]) and st["judged"] >= st["to_judge"]
    cls2 = "done" if done2 and not j else "now"
    steps = [f"<div class='s done'>1 올림<small>{E(who)}</small></div>",
             f"<div class='s {cls2}'>2 {'분석' if target else '등록 · 주소 확인'}<small>"
             + (E(st["phase"]) if j or not done2 else "끝") + "</small></div>"]
    if target:
        cls3 = "done" if done3 else ("now" if done2 and not j else "")
        steps.append(f"<div class='s {cls3}'>3 검수<small>" + (f"판정 {st['judged']} / {st['to_judge']}" if st["analyzed"] else "분석이 끝나면") + "</small></div>")
    nx = []
    if st["failed"]:
        fj = st["failed"]
        nx.append(f"<p class='err'>마지막 작업 <a href='{U(f'/job/{fj['id']}')}'>{fj['id']}</a>이 실패했습니다"
                  + (": " + E(scrub(fj.get("note", ""))) if fj.get("note") else "") + ". 아래는 그 전의 결과입니다.</p>")
    if j:
        jid = j["id"]
        nx.append(f"<p><b>작업 {jid}({E(NM.job_title(j['title']))})</b>: {job_state_badge(j['state'])} "
                  + ("관리자의 승인을 기다립니다. " if j["state"] == "승인 대기" else
                     "장면 하나에 몇 분쯤 걸립니다. " if target else "근거 자료 하나는 보통 1분 안에 끝납니다. ")
                  + f"<a href='{U(f'/job/{jid}')}'>작업 기록</a></p><p class='muted small'>{REFRESH_NOTE} 끝나면 결과가 여기에 나옵니다.</p>")
        if j["state"] == "승인 대기" and can_start_llm(s.alias):
            nx.append(f"<form method='post' action='{U(f'/job/{jid}/approve')}' class='inline'>{csrf_field()}"
                      f"<input type='hidden' name='back' value='/input/{E(iid)}'><button type='submit' class='btn'>시작(승인)</button></form>")
    elif not done2:
        est = input_estimate(x)
        if target:
            nx.append("<p><b>다음: 분석.</b> LLM이 프레임에서 요소를 찾고 개념을 고르면, 검색으로 AKS 근거 후보를 붙입니다.</p>"
                      + run_form(iid, est, "분석 시작"))
        else:
            nx.append("<p><b>다음: 등록.</b> 근거 자료로 등록하고 주소가 열리는지 확인합니다.</p>" + run_form(iid, est, "등록 시작"))
    elif not target:
        nx.append("<p>근거 자료로 등록되어 있습니다. 장면을 분석할 때 이름으로 찾아 근거로 씁니다.</p>")
    elif st["next"]:
        k = st["next"]
        nx.append(f"<p><b>다음: 검수.</b> 검수 항목 {st['items']}개 가운데 판정할 것은 {st['to_judge']}개이고, {st['judged']}개를 판정했습니다.</p>"
                  f"<p><a class='btn' href='{U(f'/input/{iid}/item/{k}')}'>{'이어서 검수' if st['judged'] else '검수 시작'}</a> "
                  f"<a href='#items'>검수 항목 목록</a></p><p>{claim_form(iid, st.get('claim') or '', '/input/' + iid)}</p>")
    elif st["to_judge"]:
        nx.append(f"<p><b>검수를 마쳤습니다</b>(판정 {st['judged']} / {st['to_judge']}). 판정은 그래프와 "
                  f"<a href='{U('/download')}'>내려받기 꾸러미</a>에 반영되며, 언제든 고칠 수 있습니다. <a href='#items'>검수 항목 목록</a></p>")
    else:
        nx.append("<p>분석이 끝났습니다. 판정할 항목은 없습니다.</p>")
    return f"<div class='band'>{''.join(steps)}</div><div class='next'>{''.join(nx)}</div>"


def input_body(iid: str, x: dict) -> str:
    """아직 그래프에 들지 않은 자료(막 올린 장면 · 근거 자료)의 본문: 올린 정보와 이미지."""
    m = x["meta"]
    b = ["<div class='kv'>"]
    w, sc, src, it = m.get("work") or {}, m.get("scene") or {}, m.get("source") or {}, m.get("item") or {}
    if w:
        b.append(f"<div>저작</div><div>{E(w.get('title', ''))} · {E(w.get('nature', ''))}"
                 + (f" · <a href='{H(w['url'])}' target='_blank' rel='noopener noreferrer'>{E(w['url'])}</a>" if w.get("url") else "") + "</div>")
    if sc:
        b.append(f"<div>씬</div><div>{E(span_text(m))} · {E(sc.get('desc', ''))}</div>")
    if src.get("url") or src.get("org"):
        b.append(f"<div>출처</div><div>{E(src.get('org', ''))} "
                 + (f"<a href='{H(src['url'])}' target='_blank' rel='noopener noreferrer'>{E(src['url'])}</a>" if src.get("url") else "") + "</div>")
    if it.get("caption"):
        b.append(f"<div>설명</div><div>{E(it['caption'])}</div>")
    if m.get("related_elements"):
        b.append(f"<div>다루는 요소</div><div>{E(' · '.join(m['related_elements']))}</div>")
    if m.get("topic"):
        b.append(f"<div>주제</div><div>{E(' · '.join(m.get('topic') or []))}</div>")
    reg = read_json(DATA / iid / "01_register.json")
    if reg and reg.get("kind") and not reg.get("graph"):
        src_html, res = evidence_result(iid, reg)
        b.append(f"<div>등록 · 확인 결과</div><div>{res}" + (f" · {src_html}" if src_html else "") + "</div>")
    b.append(evidence_content(iid, reg or {}))
    if m.get("note"):
        b.append(f"<div>비고</div><div class='small'>{E(m['note'])}</div>")
    b.append("</div>")
    files = m.get("files") or []
    if files:
        b.append(f"<h2>이미지 ({len(files)})</h2><div class='imgs'>")
        for k, f in enumerate(files, 1):
            src_url = U(f"/src/{iid}/{f['file']}")
            b.append(f"<figure><a href='{src_url}' target='_blank'><img src='{src_url}' loading='lazy'></a>"
                     f"<figcaption>{k} · {E(f.get('timecode', ''))} {f.get('width', '')}x{f.get('height', '')}</figcaption></figure>")
        b.append("</div>")
    return "".join(b)


def settings_fold(iid: str, st: dict) -> str:
    """자료 화면 아래의 설정 접이: 다시 분석 · 쓰임 바꾸기 · 사람이 아는 정보 고치기 · 원본과 중간 파일."""
    x = st["x"]
    m = x["meta"]
    kind, target, busy = m.get("kind", ""), input_target(m), bool(st["job"])
    roles = m.get("roles") or []
    names = "다시 분석 · 쓰임 바꾸기" + (" · 사람이 아는 정보 고치기" if kind in ("S1", "S2") and not target else "") + " · 원본과 중간 파일 · 지우기"
    b = [f"<details class='fold' id='settings'><summary>설정: {names}</summary>"]
    if busy:
        b.append("<p class='muted'>이 자료의 작업이 대기 중이거나 진행 중이라 지금은 바꿀 수 없습니다.</p>")
    done2 = st["analyzed"] if st["target"] else bool(x["stages"].get(1))
    if done2 and not busy:
        b.append("<h3>다시 분석</h3><p class='muted small'>요청이 같으면 저장해 둔 LLM 응답을 다시 써서 돈이 들지 않습니다. 그사이 노드가 늘어 요청이 달라졌으면 LLM을 다시 부릅니다.</p>"
                 + run_form(iid, input_estimate(x), "이 예상 비용으로 다시 분석", primary=False))
    b.append("<h3 id='roles'>쓰임 바꾸기</h3>"
             f"<p>지금: {roles_badges(roles)}"
             + (" <span class='muted small'>(영상 씬, 캡처 묶음, 회화 · 도설 이미지만 분석 대상으로 그래프에 반영됩니다)</span>" if "대상" in roles and not target else "")
             + f"</p><form method='post' action='{U('/input/' + iid + '/roles')}'>{csrf_field()}"
             + "".join(f"<label><input type='checkbox' name='role' value='{r}'{' checked' if r in roles else ''}> "
                       f"{'분석 대상' if r == '대상' else '근거'}</label> " for r in inputs.ROLES)
             + f"<button type='submit'{' disabled' if busy else ''}>바꾸기</button></form>"
             + add_target_note(iid, kind, target) +
             "<p class='muted small'>‘바꾸기’를 누르면 바로 작업이 시작됩니다. 분석 대상을 더하면 그 자료를 분석해 그래프에 넣으며, 돈이 드는 작업이라 "
             "관리자가 아니면 관리자의 승인을 기다립니다. 대상을 빼면 그래프에서 그 자료의 결과만 빠집니다(돈이 들지 않음). "
             "앞서 분석한 자료를 다시 대상으로 되돌리면 그때 찾은 요소를 그대로 씁니다(돈이 들지 않음).</p>")
    if kind in ("S1", "S2") and not target:
        b.append("<h3>사람이 아는 정보</h3>" + human_form(iid, m))
    b.append("<h3>원본과 중간 파일</h3><ul class='small'>"
             f"<li>원본: {E(rel_path(x['path']))}/meta.json ({E(x['where'])})</li>"
             + (f"<li>단계별 중간 파일: <a href='{U('/files/data/' + iid + '/')}'>data/{E(iid)}/</a> "
                "(요소 식별 · 개념 매칭 · 근거 후보 · 이 자료의 nodes · edges)</li>" if (DATA / iid).exists() else "")
             + f"<li>단계: {stage_marks(x['stages'], st['target'], kind)}</li></ul>")
    b.append("<h3 id='delete'>자료 지우기</h3>"
             + (f"<p><a href='{U('/input/' + iid + '/delete')}'>이 자료 지우기</a> <span class='muted small'>"
                "보관으로 옮기므로 관리자가 되살릴 수 있습니다.</span></p>" if can_delete(x)
                else "<p class='muted small'>자료는 관리자와 올린 사람만 지울 수 있습니다.</p>") + "</details>")
    return "".join(b)


def can_delete(x: dict) -> bool:
    """자료를 지울 수 있는 사람: 관리자와 올린 사람(결정 40의 3)."""
    s = session()
    by = x["meta"].get("added_by") or ""
    return bool(s) and (is_admin(s.alias) or (bool(by) and by == s.alias))


def delete_blocked(x: dict) -> str:
    """지금 지울 수 없으면 그 까닭, 지울 수 있으면 빈 글."""
    if not can_delete(x):
        return "자료는 관리자와 올린 사람만 지울 수 있습니다."
    js = _req.app.jobs.all()
    if any(j["state"] in ACTIVE and x["id"] in (j.get("inputs") or []) for j in js):
        return "이 자료의 작업이 대기 중이거나 진행 중입니다. 끝난 뒤에 지우세요."
    if any(j["state"] == "도는 중" for j in js):
        return "지금 진행 중인 작업이 있습니다. 그 작업이 끝난 뒤에 지우세요(보통 몇 초에서 몇 분)."
    return ""


def view_delete(iid: str) -> bytes | None:
    """자료 지우기의 확인 화면: 제목과 지워지는 것을 보이고 한 번 확인한다."""
    st = input_states().get(iid)
    if st is None:
        return None
    x = st["x"]
    m = x["meta"]
    kn = inputs.KINDS.get(m.get("kind", ""), {}).get("name", m.get("kind", ""))
    title = m.get("title", "")
    why = delete_blocked(x)
    rs = review_state()
    n_judge = sum(1 for j in rs.current() if j.get("input") == iid) if rs else 0
    b = [f"<p class='small'><a href='{U('/inputs')}'>자료</a> › <a href='{U('/input/' + iid)}'>{E(iid)}</a> › 지우기</p>"
         f"<h1>자료 지우기: {E(iid)} ‘{E(title)}’</h1><div class='kv'>"
         f"<div>종류 · 쓰임</div><div>{E(kn)} {roles_badges(m.get('roles') or [])}</div>"
         f"<div>올린 사람</div><div>{E(m.get('added_by', '') or x['where'])} {E((m.get('added_at') or '')[:16].replace('T', ' '))}</div>"
         f"<div>담긴 것</div><div>이미지 {len(m.get('files') or [])}장"
         + (f" · 검수 항목 {st['items']}개 · 판정 {st['judged']}건" if st["analyzed"] else "") + "</div></div>"]
    if why:
        b.append(f"<p class='err'>{E(why)}</p><p><a href='{U('/input/' + iid)}'>자료로 돌아가기</a></p>")
        return page(f"{iid} 지우기", "".join(b))
    li = ["지우지 않고 <b>보관으로 옮깁니다</b>. 화면과 그래프에서 사라지지만 관리자가 되살릴 수 있습니다.",
          "이 자료에서 나온 씬, 프레임, 관계는 그래프에서 빠집니다. 다른 자료에도 나오는 요소는 남습니다. "
          "그래프는 바로 다시 만들며 돈이 들지 않습니다.",
          f"판정 기록{f' {n_judge}건' if n_judge else ''}과 LLM 비용 기록은 지우지 않습니다. 판정은 검수 > 판정 모음에 ‘지금 그래프에 없는 항목’으로 남습니다.",
          f"번호 {E(josa(iid, '은/는'))} 다시 쓰지 않습니다. 누가 언제 지웠는지 바뀐 기록에 남습니다."]
    if not st["target"]:
        li.append("이미 분석한 장면에 붙은 이 자료의 근거(글과 주소)는 그 장면을 다시 분석할 때까지 남습니다.")
    b.append("<div class='danger'><ul>" + "".join(f"<li>{x_}</li>" for x_ in li) + "</ul>"
             f"<form method='post' action='{U('/input/' + iid + '/delete')}' class='btns'>{csrf_field()}"
             f"<input type='hidden' name='confirm' value='{E(iid)}'>"
             f"<button type='submit' class='bad'>{E(iid)} 지우기(보관으로 옮김)</button> "
             f"<a class='btn ghost' href='{U('/input/' + iid)}'>그만두기</a></form></div>")
    return page(f"{iid} 지우기", "".join(b))


SCENE_STEPS = ("사람이 아는 정보 · 분석", "검수 기다림", "사료 기준과 비교")


def scene_marks(iid: str, st: dict) -> list[bool]:
    """장면 작업의 단계마다 끝났나(D-0012: 「작업」을 따로 두지 않고 지금 있는 자료에서 센다)."""
    d1 = st["analyzed"] and not st["job"]
    d2 = d1 and (st["phase"] == "검수 끝" or not st["to_judge"])
    d3 = bool(XUI.linked_exemplars(iid))
    return [d1, d2, d3]


def scene_now(marks: list[bool]) -> int:
    return next((k for k, d in enumerate(marks, 1) if not d), len(marks))


def step_bar(iid: str, view: int, marks: list[bool]) -> str:
    """단계 막대(끝남 · 지금 · 아직). 잠그지 않는다: 어느 단계든 누르면 연다."""
    now = scene_now(marks)
    out = []
    for k, name in enumerate(SCENE_STEPS, 1):
        cls = " ".join(c for c in ("done" if marks[k - 1] else "", "now" if k == view else "") if c)
        tag = "끝남" if marks[k - 1] else ("지금 할 일" if k == now else "아직")
        out.append(f"<a href='{U(f'/input/{iid}?step={k}')}' class='{cls}'><span class='no'>{k}</span>{E(name)} "
                   f"<span class='small muted'>({tag})</span></a>")
    return "<nav class='stepbar'>" + "".join(out) + "</nav>"


def step_nav(iid: str, view: int) -> str:
    prev = f"<a class='btn ghost' href='{U(f'/input/{iid}?step={view - 1}')}'>← {E(SCENE_STEPS[view - 2])}</a>" if view > 1 else "<span></span>"
    nxt = f"<a class='btn ghost' href='{U(f'/input/{iid}?step={view + 1}')}'>{E(SCENE_STEPS[view])} →</a>" if view < len(SCENE_STEPS) else "<span></span>"
    return f"<div class='stepnav'>{prev}{nxt}</div>"


def scene_step1(iid: str, st: dict) -> str:
    """1 사람이 아는 정보 · 분석: 지금 할 일(분석 시작 · 작업 상태 · 실패) · 사람이 아는 정보 · 프레임."""
    s = session()
    x, j, c = st["x"], st["job"], st["cut"]
    m = x["meta"]
    b = []
    if st["failed"]:
        fj = st["failed"]
        b.append(f"<p class='err'>마지막 작업 <a href='{U(f'/job/{fj['id']}')}'>{fj['id']}</a>이 실패했습니다"
                 + (": " + E(scrub(fj.get("note", ""))) if fj.get("note") else "") + ". 아래는 그 전의 결과입니다.</p>")
    if j:
        jid = j["id"]
        b.append(f"<div class='next'><p><b>작업 {jid}({E(NM.job_title(j['title']))})</b>: {job_state_badge(j['state'])} "
                 + ("관리자의 승인을 기다립니다. " if j["state"] == "승인 대기" else "장면 하나에 몇 분쯤 걸립니다. ")
                 + f"<a href='{U(f'/job/{jid}')}'>작업 기록</a></p><p class='muted small'>{REFRESH_NOTE} "
                 "끝나면 ‘검수 기다림’ 단계로 넘어갑니다.</p>")
        if j["state"] == "승인 대기" and can_start_llm(s.alias):
            b.append(f"<form method='post' action='{U(f'/job/{jid}/approve')}' class='inline'>{csrf_field()}"
                     f"<input type='hidden' name='back' value='/input/{E(iid)}'><button type='submit' class='btn'>시작(승인)</button></form>")
        b.append("</div>")
    elif not st["analyzed"] and m.get("kind") in ("S1", "S2"):
        est = input_estimate(x)
        who = "" if can_start_llm(s.alias) or est["calls_max"] == 0 else " 관리자가 아니어서 누르면 관리자의 승인을 기다립니다."
        b.append("<div class='next'><p><b>지금 할 일: 사람이 아는 정보를 적고 분석.</b> 아래 칸에 아는 만큼 적고 "
                 "‘적은 것으로 분석 시작’을 누르세요. LLM이 프레임에서 요소를 찾고 개념을 고르면, 검색으로 AKS 근거 후보를 붙입니다."
                 f"{E(who)}</p><p>{E(est_line(est))}</p>" + ("" if est["allowed"] else f"<p class='err'>지금은 분석할 수 없습니다: {E(est['why'])}</p>")
                 + f"<details class='small'><summary>예상 비용 자세히</summary>{estimate_box(est)}</details></div>"
                 "<h2>사람이 아는 정보</h2>" + human_form(iid, m, "적은 것으로 분석 시작", not est["allowed"]))
    elif not st["analyzed"]:
        b.append("<div class='next'><p><b>지금 할 일: 분석.</b> LLM이 프레임에서 요소를 찾고 개념을 고르면, 검색으로 AKS 근거 후보를 붙입니다.</p>"
                 + run_form(iid, input_estimate(x), "분석 시작") + "</div>")
    else:
        b.append(f"<div class='next'><p><b>분석이 끝났습니다.</b> 검수 항목 {st['items']}개(판정할 것 {st['to_judge']}개). "
                 "사람이 아는 정보를 고치면 그 정보만 다시 반영합니다(돈이 들지 않음).</p></div>")
        if m.get("kind") in ("S1", "S2"):
            b.append("<h2>사람이 아는 정보</h2>" + human_form(iid, m))
    b.append(scene_body(iid, c, ("info", "frames")) if c is not None else input_body(iid, x))
    return "".join(b)


def scene_step2(iid: str, st: dict) -> str:
    """2 검수 기다림: 판정이 얼마나 됐나(판정은 검수 쪽에서) · 분석이 찾은 것."""
    c = st["cut"]
    if not st["analyzed"] or c is None:
        return "<p class='muted'>분석이 끝나면 검수 항목과 분석이 찾은 노드가 여기에 보입니다. ‘사람이 아는 정보 · 분석’ 단계에서 시작하세요.</p>"
    left = st["to_judge"] - st["judged"]
    if not st["to_judge"]:
        head = "<p><b>판정할 항목이 없습니다.</b> ‘사료 기준과 비교’로 넘어가세요.</p>"
    elif left or st["redo"]:
        head = (f"<p><b>판정 {st['judged']} / {st['to_judge']}.</b> 남은 판정 {left}개"
                + (f" · 근거가 새로 붙어 다시 판정할 것 {len(st['redo'])}개" if st["redo"] else "") + ". "
                + cross_note("qa", "판정") + "</p>"
                + (f"<p class='small muted'>{E(claim_text(st))}.</p>" if st.get("claim") else ""))
    else:
        head = f"<p><b>검수를 마쳤습니다</b>(판정 {st['judged']} / {st['to_judge']}). 판정은 그래프에 자동으로 반영됩니다. ‘사료 기준과 비교’로 넘어가세요.</p>"
    return f"<div class='next'>{head}</div>" + scene_body(iid, c, ("results",))


def scene_step3(iid: str, st: dict) -> str:
    """3 사료 기준과 비교: 사료 기준에 잇고 비교 화면에서 판정 · 극 중 시기 · 신분과 역할."""
    m = st["x"]["meta"]
    sec = XUI.input_section(iid, m)
    return sec or "<p class='muted'>이 자료는 사료 기준과 연결할 수 없는 종류입니다.</p>"


def view_input(iid: str) -> bytes | None:
    """자료 하나의 화면. 장면(분석 대상)은 장면 작업 쪽의 단계 화면(v0.8.0, D-0012), 근거 자료는 등록 쪽의 화면."""
    st = input_states().get(iid)
    if st is None:
        return None
    x, c = st["x"], st["cut"]
    m = x["meta"]
    title = m.get("title") or (c["reg"].get("title", "") if c else "")
    kn = inputs.KINDS.get(m.get("kind", ""), {}).get("name", m.get("kind", ""))
    head = f"<h1>{E(title)} <span class='badge'>{E(iid)}</span><span class='badge'>{E(kn)}</span>{roles_badges(m.get('roles') or [])}</h1>"
    if not st["target"]:
        b = [f"<p class='small'><a href='{U('/inputs/evidence')}'>근거 자료</a> › {E(iid)}</p>", head,
             progress_band(iid, st), scene_body(iid, c) if c is not None else input_body(iid, x), XUI.input_section(iid, m),
             settings_fold(iid, st)]
    else:
        marks = scene_marks(iid, st)
        try:
            view = int(_req.query.get("step", "0"))
        except ValueError:
            view = 0
        view = view if 1 <= view <= len(SCENE_STEPS) else scene_now(marks)
        body = (scene_step1, scene_step2, scene_step3)[view - 1](iid, st)
        _req.help_suffix = f"-{view}"
        b = [f"<p class='small'><a href='{U('/inputs')}'>장면 목록</a> › {E(iid)}</p>", head, step_bar(iid, view, marks),
             f"<div id='step-{view}'>{body}</div>", step_nav(iid, view), settings_fold(iid, st)]
    b.append(auto_refresh(st["job"]))
    return page(f"{iid} - {title}", "".join(b))


def reattach_inputs(x: dict) -> list[str]:
    """근거 자료 x가 걸리는 요소가 나온 장면(자료 id)들: 그 장면의 근거를 다시 붙이면(4단계) 이 자료가 후보로 든다(결정 41의 3).
    걸리는 요소 = '다루는 요소'에 적은 이름, 주소 목록(E5)의 이름, 글(E4)의 본문에 이름이 나오는 요소."""
    m = x["meta"]
    names = {norm_name(v) for v in m.get("related_elements") or [] if v}
    body = ""
    src = _req.app.inputs.source(x["id"])
    for t in m.get("texts") or []:
        f = (src / t.get("file", "")) if src and t.get("file") else None
        if f is None or not f.is_file() or f.stat().st_size > 2_000_000:
            continue
        text = f.read_text(encoding="utf-8", errors="replace")
        if f.suffix == ".csv":
            names |= {norm_name(ln.split(",")[0]) for ln in text.splitlines()[1:] if ln.strip()}
        else:
            body += text
    nodes = all_nodes()
    hit = set()
    for nid, n in nodes.items():
        if is_media(n["subclass"]):
            continue
        own = [n["name"]] + [a for a in (n.get("다른_이름") or "").split(";") if a]
        if any(norm_name(v) in names for v in own) or (body and any(len(v) >= 2 and v in body for v in own)):
            hit.add(nid)
    scenes = scene_index()
    out = sorted({scenes[e["source"]] for e in all_edges() if e["relation"] == "ekc:depicts" and e["target"] in hit and e["source"] in scenes})
    busy = _req.app.jobs.busy_inputs()
    return [i for i in out if i not in busy]


KIND_HINT = {"S1": "영상에서 뽑은 프레임 여러 장", "S2": "직접 캡처한 화면 몇 장", "E1": "의궤 그림 · 기록화 등",
             "E2": "박물관 소장품 사진 등", "E3": "책 · 문헌의 한 쪽을 찍은 것", "E4": "사전 항목 · 해설 글을 붙여 넣음",
             "E5": "AKS 레코드의 주소 목록"}


def view_upload() -> bytes:
    topics = SCHEMA.topics()
    # E1(회화 · 도설 이미지)은 두 갈래 모두에 보인다. 고른 갈래가 쓰임의 기본값을 정한다(결정 40의 7)
    grp = lambda k, v: "scene" if v.get("scene") else ("scene evidence" if k == "E1" else "evidence")  # noqa: E731
    kinds = "".join(f"<option value='{k}' data-grp='{grp(k, v)}'>{E(v['name'])}: {E(KIND_HINT.get(k, ''))} ({k})</option>"
                    for k, v in inputs.KINDS.items())
    spec = json.dumps({k: {"images": bool(v.get("images")), "timecode": bool(v.get("timecode")), "scene": bool(v.get("scene")),
                           "text": bool(v.get("text")), "urls": bool(v.get("urls")), "roles": v["roles"]}
                       for k, v in inputs.KINDS.items()}, ensure_ascii=False)
    natures = "".join(f"<option>{E(n)}</option>" for n in inputs.NATURES)
    # 근거 찾기에서 넘어왔으면(결정 41의 3) 갈래와 '다루는 요소'를 미리 채운다
    pre = json.dumps({"grp": "evidence" if _req.query.get("grp") == "evidence" else "",
                      "related": re.sub(r"[\x00-\x1f\x7f<>]", "", _req.query.get("related") or "")[:100]},
                     ensure_ascii=False).replace("</", "<\\/")
    done = _req.query.get("done", "")
    st_done = input_states().get(done) if re.fullmatch(r"[A-Z]\d-\d{2}(-\d+)?", done) else None
    done_html = (f"<p class='flash'>{E(done)} ‘{E(st_done['x']['meta'].get('title', ''))}’를 올렸습니다. 분석은 "
                 + cross_note("work", f"장면 목록의 {E(done)}") + ".</p>") if st_done else ""
    body = f"""{done_html}<h1>자료 올리기</h1>
<p class="muted">장면(분석 대상)은 올리면 장면 작업 > 장면 목록에 나타나고,
분석은 거기서 예상 비용을 보고 시작합니다. * 표시는 꼭 적는 칸입니다.</p>
<p class="note small">유튜브 영상이면 캡처를 직접 하지 않아도 됩니다. <a href="{U('/scout')}">영상에서 씬 찾기</a>에 주소를 넣으면
씬과 프레임을 제안해 주고, 확인한 뒤 바로 올릴 수 있습니다.</p>
<form id="up" onsubmit="return false">
<h2>1. 무엇을 올리나</h2>
<p>둘 중 하나를 고르세요. <b>분석 대상</b>은 LLM이 요소를 찾아 그래프에 넣는 자료이고, <b>근거 자료</b>는 그 요소를 뒷받침하는 자료입니다.</p>
<div class="bigpick">
<label><input type="radio" name="grp" value="scene" checked> <b>분석 대상</b><small>영상의 한 장면에서 뽑은 프레임 이미지와 영상 주소, 타임코드
(영상 파일은 받지 않음). 또는 회화 · 도설 이미지.</small></label>
<label><input type="radio" name="grp" value="evidence"> <b>근거 자료</b><small>그림, 유물 사진, 문헌 쪽, 글, AKS 레코드 주소.</small></label>
</div>
<div class="kv">
<div>종류 *</div><div><select id="kind">{kinds}</select>
 <div id="kindnote" class="small warnline" style="display:none;margin-top:6px">분석 대상으로 올린 회화 · 도설 이미지는 영상 씬처럼 분석할 수 있고, 근거로도 쓰입니다.</div></div>
</div>
<h2>2. 꼭 적는 것</h2>
<div class="kv">
<div>제목 *</div><div><input id="title" size=60 required placeholder="예: 「해치」 16화: 정전 장면"></div>
<div class="g-scene">영상 제목 *</div><div class="g-scene"><input id="w_title" size=50 placeholder="영상(저작)의 제목"></div>
<div class="g-scene">영상 주소</div><div class="g-scene"><input id="w_url" size=60 placeholder="https://www.youtube.com/watch?v=..."></div>
<div class="g-scene">장면의 시작 · 끝</div><div class="g-scene"><input id="s_start" size=8 placeholder="01:27"> ~ <input id="s_end" size=8 placeholder="01:36">
 <span class="muted small">영상 안의 시각(분:초)</span></div>
<div class="g-text">글(본문) *</div><div class="g-text"><textarea id="body" style="min-height:200px;font:inherit"></textarea></div>
<div class="g-urls">AKS 레코드 주소 *</div><div class="g-urls"><textarea id="urls" style="min-height:120px" placeholder="한 줄에 하나. ‘이름, 주소’ 형식도 됩니다"></textarea></div>
<div class="g-img">이미지 *</div><div class="g-img"><input type="file" id="files" multiple accept="image/jpeg,image/png,image/webp">
 <div class="muted small">jpg · png · webp, 한 장에 {inputs.MAX_FILE // 1024 // 1024} MiB · 4,000만 화소, 모두 {inputs.MAX_FILES}장까지.
 <span class="g-scene">이미지마다 타임코드(분:초)를 꼭 적으세요. 파일 이름에 시각 숫자가 있으면(I01_0128.jpg) 짐작해 채웁니다.</span></div>
 <div id="tclist" class="small"></div></div>
<div class="g-src">출처 기관 · DB</div><div class="g-src"><input id="r_org" size=24 placeholder="한국민족문화대백과사전"> <input id="r_db" size=10 placeholder="민백"></div>
<div class="g-src">출처 주소</div><div class="g-src"><input id="r_url" size=60></div>
<div class="g-src">다루는 요소</div><div class="g-src"><input id="related" size=60 placeholder="화관 · 활옷 (쉼표로)">
 <span class="muted small">이 자료가 설명하는 요소의 이름입니다. 장면을 분석할 때 이 이름으로 찾아 근거로 씁니다.</span></div>
</div>
<details class="fold"><summary>3. 더 적기(선택): 주제 · 작품 성격 · 사람이 아는 정보 · 쓰임 등</summary>
<div class="kv" style="border:0;padding:8px 0">
<div>주제</div><div>{''.join(f"<label><input type='checkbox' name='topic' value='{E(t)}'> {E(t)}</label> " for t in topics)}
 <input id="topic_more" size=16 placeholder="그 밖에(쉼표로)"></div>
<div class="g-scene">작품 성격</div><div class="g-scene"><select id="w_nature">{natures}</select> <input id="w_nature_more" size=20 placeholder="덧붙임(예: 하이라이트 편집본)"></div>
<div class="g-scene">채널 · 날짜 · 회차</div><div class="g-scene"><input id="w_channel" size=16 placeholder="채널"> <input id="w_date" size=10 placeholder="20250601"> <input id="w_episode" size=10 placeholder="회차"></div>
<div class="g-scene">장면 설명</div><div class="g-scene"><textarea id="s_desc" style="min-height:60px;font:inherit"></textarea>
 <span class="muted small">사람이 보는 설명입니다. LLM에는 가지 않습니다.</span></div>
<div class="g-scene">시퀀스</div><div class="g-scene"><input id="q_name" size=40 placeholder="이어진 장면 묶음의 이름"> 차례 <input id="q_order" size=3></div>
<div class="g-scene">사람이 아는 정보</div><div class="g-scene small">
 인물 <input id="h_people" size=24 placeholder="고종 · 명성후"> 단체 <input id="h_groups" size=16><br>
 사건 <input id="h_events" size=24 placeholder="1866년 고종 가례"> 고유 장소 <input id="h_places" size=16 placeholder="서울 운현궁"><br>
 절차 <input id="h_procedure" size=12 placeholder="교배례"> 근거 <input id="h_procedure_basis" size=16 placeholder="화면 자막 · 추정"><br>
 <span id="h_work_event_row">저작이 기록한 행사 <input id="h_work_event" size=30 placeholder="2025 운현궁 가례 재현"> <span class="muted">작품 성격이 재현 행사 · 시연일 때만</span><br></span>
 <span class="muted">아는 만큼만 적으세요. LLM에는 가지 않고 그래프에 바로 반영됩니다.</span></div>
<div class="g-item">설명 · 소장처 · 시기</div><div class="g-item"><input id="i_caption" size=40 placeholder="그림 · 사진 설명"> <input id="i_holder" size=14 placeholder="소장처"> <input id="i_period" size=10 placeholder="시기"></div>
<div class="g-item">서지</div><div class="g-item"><input id="i_biblio" size=60></div>
<div>쓰임</div><div><label><input type="checkbox" name="role" value="대상"> 분석 대상</label> <label><input type="checkbox" name="role" value="근거"> 근거</label>
 <span class="muted small">위에서 고른 갈래와 종류에 맞게 미리 골라 둡니다. 분석해 그래프에 넣는 것은 영상 씬과 캡처 묶음뿐입니다.</span></div>
<div>이용 조건</div><div><input id="license" size=60 placeholder="비우면 종류의 기본값"></div>
<div>비고</div><div><input id="note" size=60></div>
</div></details>
<div id="dup" class="small"></div>
<p><button id="go" type="button" class="btn">올리기</button> <span id="st" class="small"></span></p>
</form>
<script>const KINDS={spec},API={json.dumps(url('/api/upload'))},INPUT={json.dumps(url('/input/'))},PRE={pre};</script>
<script src="{U('/static/upload.js')}"></script>"""
    return page("자료 올리기", body)


# ---------- 영상에서 씬 찾기(결정 45) ----------

SCOUT_BADGE = {"끝": "b-확실", "실패": "b-불확실", "도는 중": "b-추정", "승인 대기": "b-prop", "기다림": "b-추정"}


def scout_phase(st: dict) -> tuple[str, dict | None]:
    """찾기 하나가 지금 어디에 있나: 살펴봄 · 승인 대기 · 기다림 · 도는 중 · 끝 · 실패 · 취소. 줄 선 뒤로는 작업의 상태를 따른다."""
    j = _req.app.jobs.get(st["job"]) if st.get("job") else None
    if st.get("state") in ("줄 섬", "도는 중") and j:
        if j["state"] in ("승인 대기", "기다림", "도는 중", "취소"):
            return j["state"], j
        return ("실패" if j["state"] == "실패" else st["state"]), j
    return st.get("state", "살펴봄"), j


def scout_badge(phase: str) -> str:
    return f"<span class='badge {SCOUT_BADGE.get(phase, '')}'>{E(NM.scout_state(phase))}</span>"


def scout_inputs(vid: str) -> list[str]:
    """이 영상에서 이미 올린 자료(같은 유튜브 영상)."""
    key = "yt:" + vid
    return [x["id"] for x in _req.app.inputs.all()
            if inputs.video_key(((x["meta"].get("work") or x["meta"].get("video") or {}).get("url")) or "") == key]


def split_nature(v: str) -> tuple[str, str]:
    """올린 자료의 작품 성격 글을 (고르는 값, 덧붙임)으로. '드라마(사극)(하이라이트 편집본)' -> ('드라마(사극)', '하이라이트 편집본')."""
    v = (v or "").strip()
    for x in sorted(inputs.NATURES, key=len, reverse=True):
        if v.startswith(x):
            rest = v[len(x):].strip()
            return x, rest[1:-1] if rest.startswith("(") and rest.endswith(")") else rest
    return "", v


def scout_defaults(st: dict) -> dict:
    """씬 올리기 칸의 기본값(v0.8.2): 이 찾기에서 앞서 올린 씬의 작품 성격 · 주제를 따른다. 없으면 같은 영상에서 올린 자료의 것.
    둘 다 없으면 찾기에 적은 주제만."""
    for u in reversed(st.get("uploaded") or []):
        if u.get("nature") is not None:
            return {"nature": u.get("nature", ""), "nature_more": u.get("nature_more", ""), "topic": list(u.get("topic") or [])}
    metas = [x["meta"] for x in _req.app.inputs.all() if x["id"] in set(scout_inputs(st["video"]))]
    metas.sort(key=lambda mm: mm.get("added_at") or "")
    for mm in reversed(metas):
        nat = (mm.get("work") or {}).get("nature") or ""
        if nat:
            a, b = split_nature(nat)
            return {"nature": a, "nature_more": b, "topic": list(mm.get("topic") or [])}
    return {"nature": "", "nature_more": "", "topic": list(st.get("topic") or [])}


def scout_links(items: list[tuple[str, str]]) -> str:
    return " ".join(f"<a href='{U(h)}'>{E(t)}</a>" for h, t in items)


def scout_img(n: int, file: str) -> str:
    return U(f"/scout/{n}/img/{file}")


def view_scout() -> bytes:
    app = _req.app
    app.scout.sweep()
    b = ["<h1>영상에서 씬 찾기</h1>"
         "<p class='lead'>유튜브 주소를 넣으면 분석할 만한 씬과 프레임을 찾아 줍니다.</p>"
         "<ol><li><b>살펴보기</b>: 주소를 넣으면 제목, 길이, 챕터를 읽어 옵니다. 돈이 들지 않습니다.</li>"
         "<li><b>찾기</b>: 주제와 볼 구간을 적고 시작하면 LLM이 씬과 프레임을 제안합니다"
         f"(LLM 1~{1 + scout.MAX_SPANS}번, 1~5분쯤).</li>"
         "<li><b>확인하고 올리기</b>: 제안을 보고 프레임을 빼거나 앞뒤로 옮긴 뒤 씬마다 올립니다. 올린 것은 직접 올린 자료와 똑같이 분석합니다.</li></ol>"
         f"<form method='post' action='{U('/scout/look')}' class='pane'>{csrf_field()}"
         "<label>유튜브 주소 <input name='url' size='60' required placeholder='https://www.youtube.com/watch?v=...'></label> "
         "<button type='submit' class='btn'>살펴보기</button> <span class='muted small'>몇 초 걸립니다.</span></form>"
         "<p class='muted small'>받은 영상은 서버에만 두고 하루 뒤 지웁니다. 자료로 남는 것은 프레임 이미지, 영상 주소, 타임코드뿐입니다. "
         f"유튜브 영상만 쓸 수 있고, 한 번에 보는 범위는 {scout.MAX_SPAN // 60}분까지입니다.</p>" + upload_way()]
    rows = app.scout.all()
    b.append("<h2>지금까지 찾은 것</h2>")
    if not rows:
        b.append("<p class='muted'>아직 없음</p>")
        return page("영상에서 씬 찾기", "".join(b))
    b.append("<table><tr><th>번호</th><th>영상</th><th>볼 구간 · 주제</th><th>상태</th><th>씬</th><th>올린 자료</th><th>누가 · 언제</th></tr>")
    for st in rows[:200]:
        n, m = st["id"], st.get("meta") or {}
        phase, _ = scout_phase(st)
        span = st.get("span")
        ups = sorted({u["input"] for u in st.get("uploaded") or []})
        b.append(f"<tr><td><a href='{U(f'/scout/{n}')}'>{E(scout.tag(n))}</a></td>"
                 f"<td><a href='{U(f'/scout/{n}')}'>{E(m.get('title', ''))}</a><div class='small muted'>{E(m.get('channel', ''))} · {E(scout.tc(m.get('duration', 0)))}</div></td>"
                 f"<td class='small'>{E(scout.tc(span[0]) + '~' + scout.tc(span[1])) if span else '-'}"
                 + (f"<br>{E(' · '.join(st.get('topic') or []))}" if st.get("topic") else "") + "</td>"
                 f"<td>{scout_badge(phase)}</td><td>{len(st.get('scenes') or []) if phase == '끝' else ''}</td>"
                 f"<td class='small'>{scout_links([('/input/' + i, i) for i in ups])}</td>"
                 f"<td class='small'>{E(st.get('by', ''))} · {E(str(st.get('at', ''))[:16].replace('T', ' '))}</td></tr>")
    b.append("</table>")
    return page("영상에서 씬 찾기", "".join(b))


def scout_start_form(st: dict, again: bool = False) -> str:
    n, m = st["id"], st["meta"]
    s = session()
    est = scout.estimate(reserved_usd())
    long_ = m["duration"] > scout.MAX_SPAN
    span = st.get("span") or []
    tsel = set(st.get("topic") or [])
    known = SCHEMA.topics()
    more = " · ".join(t for t in st.get("topic") or [] if t not in known)
    ch = m.get("chapters") or []
    chap = ("<details class='fold'" + (" open" if long_ else "") + f"><summary>이 영상의 챕터 {len(ch)}개</summary><table>"
            + "".join(f"<tr><td>{E(scout.tc(c['start']))} ~ {E(scout.tc(c['end']))}</td><td>{E(c['title'])}</td></tr>" for c in ch)
            + "</table></details>") if ch else ""
    who = "" if can_start_llm(s.alias) else " <span class='muted small'>관리자가 아니어서 누르면 관리자의 승인을 기다립니다.</span>"
    return (f"<form method='post' action='{U(f'/scout/{n}/start')}'>{csrf_field()}<div class='kv'>"
            "<div>주제</div><div>"
            + "".join(f"<label><input type='checkbox' name='topic' value='{E(t)}'{' checked' if t in tsel else ''}> {E(t)}</label> " for t in known)
            + f"<input name='topic_more' size='16' placeholder='그 밖에(쉼표로)' value='{E(more)}'>"
            "<div class='muted small'>찾을 장면의 주제. LLM이 이 주제에 맞는 씬을 먼저 고릅니다.</div></div>"
            f"<div>볼 구간{' *' if long_ else ''}</div><div><input name='start' size='8' placeholder='00:00' value='{E(scout.tc(span[0])) if span else ''}'> ~ "
            f"<input name='end' size='8' placeholder='{E(scout.tc(min(m['duration'], scout.MAX_SPAN) if long_ else m['duration']))}' value='{E(scout.tc(span[1])) if span else ''}'> "
            + (f"<span class='warnline small'>영상이 {E(scout.tc(m['duration']))}로 깁니다. 볼 구간을 {scout.MAX_SPAN // 60}분 안으로 꼭 적으세요.</span>" if long_
               else f"<span class='muted small'>비우면 영상 전체({E(scout.tc(m['duration']))})를 봅니다.</span>")
            + timeline_bar(m["duration"], ch, scout.MAX_SPAN) + f"{chap}</div>"
            f"<div>짚을 지점 · 메모</div><div><input name='hint' size='60' maxlength='300' value='{E(st.get('hint') or '')}' "
            "placeholder='예: 3:35쯤 왕과 신하들이 마주 앉은 장면'>"
            "<div class='muted small'>적으면 그 지점을 포함하는 씬을 맨 앞에 둡니다. 주제, 메모, 영상의 제목과 설명, 챕터는 LLM에 갑니다.</div></div>"
            f"</div><p>{E(est_line(est))}</p>" + ("" if est["allowed"] else f"<p class='err'>지금은 찾을 수 없습니다: {E(est['why'])}</p>")
            + f"<button type='submit' class='btn'{'' if est['allowed'] else ' disabled'}>{'다시 찾기' if again else '찾기 시작'}</button>{who}"
            f"<details class='small'><summary>예상 비용 자세히</summary>{estimate_box(est)}</details></form>")


def timeline_bar(dur: float, chapters: list[dict], max_span: int) -> str:
    """볼 구간을 영상 길이 막대에서 고른다(건의 #7, v0.8.0): 두 점을 끌거나 챕터를 누르면 위의 글 칸이 채워진다. 글 칸은 그대로 쓸 수 있다.
    바깥 라이브러리 없이 app.js가 움직인다. 스크립트가 없으면 막대는 보이기만 한다."""
    if not dur or dur <= 0:
        return ""
    chs = "".join(f"<button type='button' class='tl-ch' style='left:{100 * c['start'] / dur:.3f}%;width:{max(0.4, 100 * (c['end'] - c['start']) / dur):.3f}%' "
                  f"data-s='{int(c['start'])}' data-e='{int(c['end'])}' title='{E(scout.tc(c['start']))}~{E(scout.tc(c['end']))} {E(c['title'])}'>"
                  f"<span>{E(c['title'])}</span></button>" for c in chapters if c.get("end", 0) > c.get("start", 0))
    ticks = "".join(f"<span style='left:{100 * t / dur:.3f}%'>{E(scout.tc(t))}</span>" for t in [dur * k / 4 for k in range(5)])
    return (f"<div class='tl' id='tl' data-dur='{int(dur)}' data-max='{int(max_span)}'>"
            f"<div class='tl-bar'>{chs}<div class='tl-sel'></div><span class='tl-h' data-h='start' tabindex='0' aria-label='시작'></span>"
            f"<span class='tl-h' data-h='end' tabindex='0' aria-label='끝'></span></div><div class='tl-ticks'>{ticks}</div>"
            "<div class='muted small'>막대의 두 점을 끌어 볼 구간을 고르세요" + ("" if not chs else ". 챕터(막대 위의 칸)를 누르면 그 챕터가 구간이 됩니다")
            + (f"(한 번에 {max_span // 60}분까지)" if dur > max_span else "") + ".</div></div>")


def scout_scene_card(st: dict, sc: dict, has_video: bool) -> str:
    n, m, k = st["id"], st["meta"], sc["k"]
    vid = st["video"]
    frames = sc.get("frames") or []
    base = f"/scout/{n}/scene/{k}"
    ups = [u for u in st.get("uploaded") or [] if u.get("k") == k]
    known = SCHEMA.topics()
    dft = scout_defaults(st)
    tsel = set(dft["topic"])
    more = " · ".join(t for t in dft["topic"] if t not in known)
    title = sc.get("title") or m.get("title", "")[:60]   # 영상 제목은 저작 칸에 따로 든다(v0.8.2)
    span = st.get("span") or [0, m.get("duration", 0)]
    seq_name = f"{m.get('title', '')[:60]} {scout.tc(span[0])}~{scout.tc(span[1])}"
    figs = []
    for i, f in enumerate(frames, 1):
        moved = " <span class='badge'>사람이 옮김</span>" if f.get("by") == "사람" else ""
        nud = (f"<div><button type='submit' class='quiet' formnovalidate formaction='{U(base + '/nudge')}' name='mv' value='{i}:-1' title='1초 앞의 프레임으로 바꾸기'>◀ 1초</button> "
               f"<button type='submit' class='quiet' formnovalidate formaction='{U(base + '/nudge')}' name='mv' value='{i}:1' title='1초 뒤의 프레임으로 바꾸기'>1초 ▶</button></div>"
               if has_video else "")
        figs.append(f"<figure><a href='{scout_img(n, f['file'])}' target='_blank'><img src='{scout_img(n, f['file'])}' loading='lazy' alt='{E(scout.tc(f['t']))}'></a>"
                    f"<figcaption><label><input type='checkbox' name='f' value='{i}'{'' if f.get('off') else ' checked'}> <b>{E(scout.tc(f['t']))}</b></label>{moved} "
                    f"<a href='{H(scout.watch_url(vid, f['t']))}' target='_blank' rel='noopener noreferrer'>영상에서 보기</a>"
                    f"<div>{E(f.get('shows', ''))}</div>{nud}</figcaption></figure>")
    proc = (f"<p class='small'>LLM이 짐작한 절차 이름: <b>{E(sc['procedure'])}</b>"
            + (f"({E(sc.get('procedure_basis', ''))})" if sc.get("procedure_basis") else "")
            + ". 올릴 때 채워지지 않으니, 맞으면 올린 뒤 자료 화면의 ‘사람이 아는 정보’에 적으세요.</p>") if sc.get("procedure") else ""
    add = (f"<p class='small'><input name='add_tc' size='7' placeholder='{E(scout.tc(sc['start']))}'> "
           f"<button type='submit' class='quiet' formnovalidate formaction='{U(base + '/add')}'>이 시각의 프레임 더하기</button> "
           f"<span class='muted'>영상 안의 시각(분:초). 씬 하나에 {scout.MAX_FRAMES}장까지.</span></p>") if has_video else ""
    body = (f"<div class='pane' id='K{k:02d}'><h2 style='margin-top:4px'>씬 {k}: {E(scout.tc(sc['start']))} ~ {E(scout.tc(sc['end']))} · {E(sc.get('title', ''))} "
            f"<a class='small' href='{H(scout.watch_url(vid, sc['start']))}' target='_blank' rel='noopener noreferrer'>영상에서 보기</a></h2>"
            f"<p>{E(sc.get('what', ''))}</p><p class='small muted'>이 씬이 포함된 구간을 고른 까닭: {E(sc.get('why', ''))}</p>{proc}"
            + ("".join(f"<p class='note small'>이 씬에서 올린 자료: <b>{E(u['input'])}</b> "
                       f"({E(u.get('by', ''))} · {E(str(u.get('at', ''))[:16].replace('T', ' '))}). 분석은 "
                       + cross_note("work", f"장면 목록의 {E(u['input'])}") + "</p>" for u in ups)))
    if not frames:
        return body + "<p class='muted'>이 씬에서는 프레임을 고르지 못했습니다.</p></div>"
    return (body + f"<form method='post' action='{U(base + '/upload')}'>{csrf_field()}"
            f"<div class='imgs sframes'>{''.join(figs)}</div>{add}"
            "<details class='fold'><summary>올릴 때 적는 것(미리 채워 둠)</summary><div class='kv' style='border:0;padding:8px 0'>"
            f"<div>제목 *</div><div><input name='title' size='60' required maxlength='200' value='{E(title)}'></div>"
            "<div>주제</div><div>"
            + "".join(f"<label><input type='checkbox' name='topic' value='{E(t)}'{' checked' if t in tsel else ''}> {E(t)}</label> " for t in known)
            + f"<input name='topic_more' size='16' placeholder='그 밖에(쉼표로)' value='{E(more)}'></div>"
            "<div>작품 성격</div><div><select name='nature'>"
            + "".join(f"<option{' selected' if x == dft['nature'] else ''}>{E(x)}</option>" for x in inputs.NATURES)
            + f"</select> <input name='nature_more' size='20' placeholder='덧붙임(예: 하이라이트 편집본)' value='{E(dft['nature_more'])}'>"
            + ("<span class='muted small'> 앞서 올린 씬을 따름</span>" if dft["nature"] else "") + "</div>"
            f"<div>씬의 시작 · 끝</div><div><input name='s_start' size='8' value='{E(scout.tc(sc['start']))}'> ~ "
            f"<input name='s_end' size='8' value='{E(scout.tc(sc['end']))}'></div>"
            f"<div>씬 설명</div><div><textarea name='desc' style='min-height:60px;font:inherit' maxlength='2000'>{E(sc.get('what', ''))}</textarea>"
            "<span class='muted small'>LLM이 쓴 글이니 필요하면 고쳐 쓰세요. 사람이 보는 설명이고, 분석하는 LLM에는 가지 않습니다.</span></div>"
            f"<div>시퀀스</div><div><input name='q_name' size='44' maxlength='200' value='{E(seq_name)}'> 차례 <input name='q_order' size='3' value='{k}'>"
            "<div class='muted small'>같은 영상에서 올린 씬을 앞뒤로 이어 보이게 하는 묶음의 이름입니다. 필요 없으면 지우세요.</div></div>"
            "</div></details>"
            "<p><button type='submit' class='btn'>체크한 프레임으로 이 씬 올리기</button> "
            "<span class='muted small'>올린 장면은 장면 작업 > 장면 목록에 나타나고, 분석은 거기서 시작합니다. "
            "영상 제목, 주소, 채널, 날짜, 타임코드는 자동으로 채웁니다.</span></p></form></div>")


def view_scout_one(n: int) -> bytes | None:
    app = _req.app
    st = app.scout.get(n)
    if st is None:
        return None
    m, vid = st["meta"], st["video"]
    phase, j = scout_phase(st)
    has_video = app.scout.video(n) is not None
    span = st.get("span")
    others = [x for x in app.scout.all() if x.get("video") == vid and x["id"] != n]
    have = scout_inputs(vid)
    b = [f"<p class='small'><a href='{U('/scout')}'>장면 가져오기</a> › {E(scout.tag(n))}</p>"
         f"<h1>{E(scout.tag(n))}: {E(m.get('title', ''))}</h1><div class='kv'>"
         f"<div>영상</div><div><a href='{H(st['url'])}' target='_blank' rel='noopener noreferrer'>{E(st['url'])}</a></div>"
         f"<div>채널 · 올린 날 · 길이</div><div>{E(m.get('channel', ''))} · {E(scout.ymd(m.get('upload_date', '')))} · {E(scout.tc(m.get('duration', 0)))}</div>"
         f"<div>상태</div><div>{scout_badge(phase)} {E(st.get('stage', '') if phase == '도는 중' else '')}"
         + (f" <a href='{U('/job/' + str(j['id']))}'>작업 {j['id']}</a>" if j else "") + "</div>"
         + (f"<div>볼 구간 · 주제</div><div>{E(scout.tc(span[0]))} ~ {E(scout.tc(span[1]))} · {E(' · '.join(st.get('topic') or []) or '주제 적지 않음')}"
            + (f"<br><span class='small'>메모: {E(st['hint'])}</span>" if st.get("hint") else "") + "</div>" if span else "")
         + f"<div>누가 · 언제</div><div>{E(st.get('by', ''))} · {E(str(st.get('at', ''))[:16].replace('T', ' '))}</div>"
         + (f"<div>받은 영상</div><div>{'서버에 있습니다(받고 하루 뒤 지움). 그동안 프레임을 옮기거나 더할 수 있습니다' if has_video else '지웠습니다. 프레임을 옮기거나 더하려면 같은 주소로 다시 찾으세요'}</div>"
            if phase == "끝" else "")
         + (f"<div>이 영상의 자료</div><div>{scout_links([('/input/' + i, i) for i in have])} "
            "<span class='muted small'>이미 올린 씬과 겹치지 않는지 보세요</span></div>" if have else "")
         + (f"<div>이 영상의 다른 찾기</div><div>{scout_links([('/scout/' + str(x['id']), scout.tag(x['id'])) for x in others[:12]])}</div>"
            if others else "")
         + "</div>"]
    if phase in ("살펴봄", "실패", "취소"):
        _req.help_suffix = "-start"  # 도움말: 찾기 시작 전(볼 구간 막대)
        if phase == "실패":
            b.append(f"<p class='err'>찾지 못했습니다: {E(st.get('error') or (j or {}).get('note') or '작업이 끝까지 가지 못했습니다')}</p>")
        if phase == "취소":
            b.append("<p class='warnline'>작업을 취소했습니다. 다시 시작할 수 있습니다.</p>")
        if m.get("description"):
            b.append(f"<details class='fold'><summary>유튜브에 적힌 설명(앞부분)</summary><p class='small' style='white-space:pre-wrap'>{E(m['description'])}</p></details>")
        b.append(f"<h2>{'다시 찾기' if phase != '살펴봄' else '찾기'}</h2>" + scout_start_form(st, again=phase != "살펴봄"))
    elif phase in ("승인 대기", "기다림", "도는 중"):
        text = {"승인 대기": "관리자의 승인을 기다립니다.", "기다림": "앞선 작업이 끝나기를 기다립니다.",
                "도는 중": "찾는 중입니다. 영상 길이에 따라 1~5분쯤 걸립니다."}[phase]
        b.append(f"<p class='note'>{E(text)} {REFRESH_NOTE}</p>" + auto_refresh(j))
    else:
        scenes, spans = st.get("scenes") or [], st.get("spans") or []
        sp_rows = "".join(
            f"<tr><td>{c}</td><td>{E(scout.tc(sp['start']))} ~ {E(scout.tc(sp['end']))}</td><td><b>{E(sp.get('title', ''))}</b><div class='small'>{E(sp.get('what', ''))}</div>"
            f"<div class='small muted'>고른 까닭: {E(sp.get('why', ''))}</div></td>"
            f"<td class='small'>{scout_links([(f'/scout/{n}#K' + format(x['k'], '02d'), '씬 ' + str(x['k'])) for x in scenes if x.get('span') == c]) or '씬 없음'}</td>"
            f"<td class='small'>{E(sp.get('note', ''))}</td></tr>" for c, sp in enumerate(spans, 1))
        b.append(f"<h2>LLM이 본 영상</h2><p>{E(st.get('overview', ''))}</p>"
                 + (f"<p class='small warnline'>알아 둘 것: {E(st['note'])}</p>" if st.get("note") else "")
                 + (f"<details class='fold'><summary>LLM이 먼저 고른 구간 {len(spans)}개와 확인하지 못한 것</summary>"
                    f"<table><tr><th>구간</th><th>범위</th><th>무엇</th><th>나눈 씬</th><th>확인하지 못한 것</th></tr>{sp_rows}</table></details>" if spans else "")
                 + f"<p class='small'><a href='{U(f'/scout/{n}/llm')}'>LLM에 실제로 보낸 것(묶음 그림 · 요청 글)과 받은 답 보기</a></p>")
        b.append(f"<h2>씬 후보 {len(scenes)}개</h2><p class='muted'>LLM의 제안이라 사람이 확인해야 합니다. 씬 하나가 자료 하나가 됩니다. "
                 "쓰지 않을 프레임은 체크를 푸세요. 설명과 절차 이름에는 추정이 섞여 있습니다.</p>"
                 "<p class='small'>" + " · ".join(
                     f"<a href='#K{x['k']:02d}'>씬 {x['k']}</a> {E(scout.tc(x['start']))} {E(x.get('title', ''))}"
                     + ("".join(f" <span class='badge b-확실'>{E(u['input'])}</span>" for u in st.get("uploaded") or [] if u.get("k") == x["k"]))
                     for x in scenes) + "</p>" if scenes else
                 "<h2>씬 후보 없음</h2><p class='warnline'>LLM이 이 범위에서 주제에 맞는 씬을 고르지 못했습니다. 볼 구간이나 주제를 바꿔 다시 찾으세요.</p>")
        b += [scout_scene_card(st, sc, has_video) for sc in scenes]
        b.append(f"<h2>다른 조건으로 다시 찾기</h2><form method='post' action='{U('/scout/look')}'>{csrf_field()}"
                 f"<input type='hidden' name='url' value='{E(st['url'])}'><button type='submit'>같은 영상을 새로 살펴보기</button> "
                 "<span class='muted small'>볼 구간, 주제, 메모를 바꿔 새로 찾습니다. 이 결과는 그대로 남습니다.</span></form>")
    return page(f"{scout.tag(n)} 씬 찾기", "".join(b))


def view_scout_llm(n: int) -> bytes | None:
    """이 찾기에서 LLM에 실제로 보낸 것과 받은 답(결정 43과 같은 꼴)."""
    app = _req.app
    st = app.scout.get(n)
    d = app.scout.dir(n) / "llm"
    if st is None or not d.is_dir():
        return None
    b = [f"<p class='small'><a href='{U('/scout')}'>장면 가져오기</a> › <a href='{U(f'/scout/{n}')}'>{E(scout.tag(n))}</a> › LLM에 보낸 것과 받은 답</p>"
         f"<h1>{E(scout.tag(n))}: LLM에 실제로 보낸 것과 받은 답</h1><p class='muted'>훑기와 고르기에서 LLM을 부른 기록입니다. "
         f"단계마다 하는 일은 <a href='{U('/help/steps')}'>안내 &gt; 세부 절차</a>에 있습니다.</p>"]
    files = [("coarse", "훑기: 구간 고르기", "coarse")] + [
        (p.stem, f"고르기: {josa(f'구간 {int(p.stem[-2:])}', '을/를')} 씬으로 나누고 프레임 고르기", f"fine/{p.stem[-3:]}")
        for p in sorted(d.glob("fine_C[0-9][0-9].json"))]
    pre = lambda v: f"<pre class='llm'>{E(v if isinstance(v, str) else json.dumps(v, ensure_ascii=False, indent=2))}</pre>"  # noqa: E731
    for stem, title, folder in files:
        r = read_json(d / f"{stem}.json")
        if not isinstance(r, dict):
            continue
        us = r.get("usage") or {}
        sheets = sorted(p.name for p in (app.scout.dir(n) / folder).glob("sheet_*.jpg"))
        b.append(f"<h2>{E(title)}</h2><div class='kv'>"
                 f"<div>때</div><div>{E(str(r.get('at', ''))[:16].replace('T', ' '))}</div>"
                 f"<div>모델</div><div><code>{E(str(r.get('model_used', '')))}</code>"
                 + (f" · 추론 수준 {E(str(r['effort']))}" if r.get("effort") else "") + "</div>"
                 f"<div>크기 · 비용</div><div>입력 {us.get('input_tokens', '?')} · 출력 {us.get('output_tokens', '?')} 토큰 · "
                 f"{usd_text(r.get('cost_usd'), 4)} · {r.get('seconds', '?')}초</div></div>"
                 f"<details class='fold'><summary>보낸 것 1: 시스템 지시문</summary>{pre(r.get('system', ''))}</details>"
                 f"<details class='fold' open><summary>보낸 것 2: 요청 글</summary>{pre(r.get('prompt', ''))}</details>"
                 f"<details class='fold'><summary>보낸 것 3: 묶음 그림 {len(sheets)}장</summary><div class='sheets'>"
                 + "".join(f"<a href='{scout_img(n, folder + '/' + x)}' target='_blank'><img src='{scout_img(n, folder + '/' + x)}' loading='lazy' alt='묶음 그림 {i}'></a>"
                           for i, x in enumerate(sheets, 1)) + "</div></details>"
                 f"<details class='fold'><summary>보낸 것 4: 응답 형식(JSON 스키마)</summary>{pre(r.get('schema', {}))}</details>"
                 f"<details class='fold' open><summary>받은 답</summary>{pre(r.get('result', {}))}</details>")
    return page(f"{scout.tag(n)} LLM 기록", "".join(b))


def job_state_badge(st: str) -> str:
    cls = {"끝": "b-확실", "실패": "b-불확실", "도는 중": "b-추정", "승인 대기": "b-prop"}.get(st, "")
    return f"<span class='badge {cls}'>{E(NM.job_state(st))}</span>"


def view_jobs() -> bytes:
    app = _req.app
    s = session()
    js = app.jobs.all()
    b = ["<h1>작업</h1><p class='muted small'>자료를 분석하거나 그래프를 다시 만드는 작업입니다. 작업은 하나씩 차례로 진행됩니다. "
         "돈이 드는 작업은 관리자가 시작하며, 관리자가 아닌 사람이 넣으면 승인 대기가 됩니다.</p>"]
    if is_admin(s.alias):
        from pipeline import estimate as est
        from pipeline.s1_register import is_target
        items = [(x["id"], is_target(x["meta"]), x["meta"].get("kind", "")) for x in app.inputs.all()]
        e = est.estimate(items)
        b.append("<h2>모두 다시 분석(관리자)</h2>" + estimate_box(e)
                 + f"<form method='post' action='{U('/jobs/all')}' class='inline'>{csrf_field()}<button type='submit'"
                 + ("" if e["allowed"] else " disabled") + ">모든 자료 다시 분석</button></form> "
                 f"<form method='post' action='{U('/jobs/rebuild')}' class='inline'>{csrf_field()}<button type='submit'>"
                 "그래프만 다시 만들기(돈 들지 않음)</button></form>")
    b.append("<h2>작업 목록</h2>")
    if not js:
        b.append("<p class='muted'>작업 없음</p>")
        return page("작업", "".join(b))
    b.append("<table><tr><th>#</th><th>상태</th><th>무엇</th><th>자료</th><th>누가 · 언제</th><th>예상 비용</th><th>실제</th><th></th></tr>")
    for j in js:
        jid = j["id"]
        est = j.get("estimate") or {}
        est_t = (f"{est.get('calls_min', 0)}~{est.get('calls_max', 0)}회 · {est.get('usd_min', 0):.2f}~{est.get('usd_max', 0):.2f}달러"
                 if est else ("돈 들지 않음" if j.get("no_llm") else ""))
        act = j.get("actual_usd")
        btn = ""
        if j["state"] == "승인 대기" and can_start_llm(s.alias):
            btn += (f"<form method='post' action='{U(f'/job/{jid}/approve')}' class='inline'>{csrf_field()}"
                    "<button type='submit'>시작</button></form> ")
        if j["state"] in ("승인 대기", "기다림") and (j["by"] == s.alias or is_admin(s.alias)):
            btn += (f"<form method='post' action='{U(f'/job/{jid}/cancel')}' class='inline'>{csrf_field()}"
                    "<button type='submit'>취소</button></form>")
        ins = j.get("inputs", [])
        ilinks = " ".join(f"<a href='{U('/input/' + i)}'>{E(i)}</a>" for i in ins[:8]) + (" …" if len(ins) > 8 else "")
        b.append(f"<tr><td><a href='{U(f'/job/{jid}')}'>{jid}</a></td><td>{job_state_badge(j['state'])}</td>"
                 f"<td>{E(NM.job_title(j['title']))}</td><td class='small'>{ilinks}</td>"
                 f"<td class='small'>{E(j['by'])} · {E(j['at'][5:16].replace('T', ' '))}</td><td class='small'>{E(est_t)}</td>"
                 f"<td class='small'>{usd_text(act, 3)}</td><td>{btn}</td></tr>")
    b.append("</table>")
    return page("작업", "".join(b))


def scrub(text: str) -> str:
    """화면에 내는 작업 기록에서 서버의 절대 경로를 줄인다(<루트>/… · ~/…)."""
    text = (text or "").replace(str(ROOT.resolve()), "<루트>").replace(str(ROOT), "<루트>")
    return text.replace(str(Path.home()), "~")


def job_sig(n: int) -> str:
    """작업 하나의 지금 모습(상태 · 기록 길이). 화면의 스스로 새로 고치기가 이것이 바뀌었을 때만 새로 고친다(v0.8.2)."""
    j = _req.app.jobs.get(n)
    if j is None:
        return "없음"
    p = _req.app.jobs.dir / f"{n}.log"
    return f"{j['state']}|{p.stat().st_size if p.exists() else 0}"


def auto_refresh(j: dict | None) -> str:
    """작업이 기다리거나 도는 동안 작업 상태를 묻다가 바뀌면 화면을 새로 고친다(app.js). 상자가 열려 있거나 적던 글이
    있으면 새로 고치지 않고 띠로만 알린다. 승인 대기는 몇 시간이고 이어지므로 묻는 간격이 길다. v0.8.1까지는
    meta refresh(5초)라 적던 건의 · 사람이 아는 정보가 사라졌다."""
    if not j or j.get("state") not in ("승인 대기", "기다림", "도는 중"):
        return ""
    every = 30 if j["state"] == "승인 대기" else 5
    return (f"<div id='auto-refresh' hidden data-poll='{U(f'/api/job/{j['id']}')}' data-sig='{E(job_sig(j['id']))}' "
            f"data-every='{every}'></div>")


REFRESH_NOTE = "작업 상태가 바뀌면 화면을 자동으로 새로 고칩니다. 적던 글이 있으면 새로 고치지 않고 위쪽에 알림만 보여 줍니다."


def view_job(n: int) -> bytes | None:
    j = _req.app.jobs.get(n)
    if j is None:
        return None
    est = j.get("estimate")
    b = [f"<p class='small'><a href='{U('/jobs')}'>작업</a> › {n}</p><h1>작업 {n}: {E(NM.job_title(j['title']))}</h1><div class='kv'>"
         f"<div>상태</div><div>{job_state_badge(j['state'])} {E(scrub(j.get('note', '')))}</div>"
         f"<div>누가</div><div>{E(j['by'])} · 시작 승인 {E(j.get('approved_by', '') or '-')}</div>"
         f"<div>때</div><div>넣음 {E(j['at'])} · 시작 {E(j.get('started', '') or '-')} · 끝 {E(j.get('ended', '') or '-')}</div>"
         f"<div>명령</div><div class='small'>{'<br>'.join(E('tric ' + ' '.join(c)) for c in j['commands'])}"
         + "".join(f" · <a href='{U('/scout/' + c[1])}'>찾기 화면 보기</a>" for c in j["commands"][:1]
                   if c[0] == "scout" and len(c) > 1 and c[1].isdigit()) + "</div>"
         f"<div>LLM</div><div>{'막음(캐시에 있는 것만)' if j.get('no_llm') else '부를 수 있음'}</div>"
         f"<div>실제 비용</div><div>{usd_text(j.get('actual_usd'), 4)}</div></div>"]
    if est:
        b.append("<h2>예상 비용</h2>" + estimate_box(est))
    log = scrub(_req.app.jobs.log(n))
    b.append(f"<h2>기록</h2><pre>{E(log) or '(아직 없음)'}</pre>")
    b.append(auto_refresh(j))
    return page(f"작업 {n}", "".join(b))


def view_reviews() -> bytes:
    """판정 모음(결정 80 · 17): 지금 판정 · 판정했으나 지금 그래프에 없는 항목 · 사람이 고른 근거."""
    st = review_state() or reviews.State([])
    b = ["<h1>판정 모음</h1><p class='muted small'>사람이 검수 항목에 단 판정과 노드마다 고른 AKS 근거입니다. "
         "같은 항목을 여럿이 판정하면 마지막 판정이 그래프에 반영되고 앞의 것은 이력으로 남습니다.</p>"]
    cur = sorted(st.current(), key=lambda x: -x.get("n", 0))
    where: dict[tuple, tuple] = {}
    for iid in sorted({x["input"] for x in cur}):
        c = load_cut(iid)
        if c and c["nodes"] and is_current(c):
            for k, e in enumerate(depicts_items(c), 1):
                where[review_key(iid, e)] = (k, c["nodes"].get(e["target"], {}))
    present = [x for x in cur if reviews.key_of(x) in where]
    gone = [x for x in cur if reviews.key_of(x) not in where]
    cnt = {v: sum(1 for x in present if x["value"] == v) for v in reviews.VALUES}
    both = {"일치": "일치(맞는 대상)", "차이": "차이(다른 대상)"}  # 인물 · 단체 · 사건은 같은 값을 다른 이름으로 보인다
    b.append(f"<p>지금 판정 <b>{len(present)}</b> · " + " · ".join(f"{E(both.get(v, v))} {n}" for v, n in cnt.items())
             + (f" · 지금 그래프에 없는 항목의 판정 {len(gone)}" if gone else "") + f" · 판정 기록 {len(st.events)}줄(지운 것 · 이력 포함)</p>")
    if present:
        b.append("<h2>지금 판정</h2><table><tr><th>때</th><th>누가</th><th>자료 · 씬</th><th>검수 항목</th><th>판정</th><th>메모</th><th>이력</th></tr>")
        for x in present:
            k, t = where[reviews.key_of(x)]
            kind = reviews.judged_kind(t.get("subclass", ""))
            nh = len(st.judges.get(reviews.key_of(x), []))
            item_url = U(f"/input/{x['input']}/item/{k}")
            b.append(f"<tr><td class='small'>{E(x['t'][:16].replace('T', ' '))}</td><td>{E(x['by'])}</td>"
                     f"<td><a href='{U('/input/' + x['input'])}'>{E(x['input'])}</a> <span class='muted small'>{E(x['source'])}</span></td>"
                     f"<td><a href='{item_url}'>{k}. {E(t.get('name', x['target']))}</a> "
                     f"<span class='muted small'>{E(sub_name(t.get('subclass', '')))}</span></td>"
                     f"<td><span class='badge b-{E(x['value'].replace(' ', ''))}'>{E(reviews.label(kind, x['value']))}</span></td>"
                     f"<td class='small'>{E(x.get('memo', ''))}</td><td class='small'>{nh}건</td></tr>")
        b.append("</table>")
    else:
        b.append("<p class='muted'>아직 판정이 없습니다. 판정은 검수 > 할 일에서 합니다.</p>")
    if gone:
        cons = registry().get("concepts", {})
        b.append(f"<h2>판정했으나 지금 그래프에 없는 항목 ({len(gone)})</h2><p class='muted small'>분석 대상에서 뺐거나 다시 분석해서 그 검수 항목이 "
                 "없어진 판정입니다. 기록은 남아 있고, 같은 항목이 다시 생기면 자동으로 다시 붙습니다.</p>"
                 "<table><tr><th>때</th><th>누가</th><th>자료</th><th>시작 → 끝</th><th>판정</th><th>메모</th></tr>")
        for x in gone:
            cx = cons.get(x["target"]) or {}
            nm, kind = cx.get("name", ""), reviews.judged_kind(cx.get("subclass", ""))
            b.append(f"<tr><td class='small'>{E(x['t'][:16].replace('T', ' '))}</td><td>{E(x['by'])}</td><td>{E(x['input'])}</td>"
                     f"<td>{E(x['source'])} → {E(x['target'])} {E(nm)}</td><td>{E(reviews.label(kind, x['value']))}</td>"
                     f"<td class='small'>{E(x.get('memo', ''))}</td></tr>")
        b.append("</table>")
    picks = [(nid, st.pick(nid)) for nid in st.evidence]
    picks = sorted([(nid, pk) for nid, pk in picks if pk is not None], key=lambda x: -x[1].get("n", 0))
    if picks:
        nodes, mach = all_nodes(), machine_evidence()
        b.append(f"<h2>사람이 고른 근거 ({len(picks)})</h2><p class='muted small'>근거는 노드마다 고르며, 그 노드가 나오는 모든 씬에 함께 반영됩니다.</p>"
                 "<table><tr><th>때</th><th>누가</th><th>노드</th><th>고른 것</th><th>자동으로 고른 것</th></tr>")
        for nid, pk in picks:
            m_ = mach.get(nid, "")
            b.append(f"<tr><td class='small'>{E(pk['t'][:16].replace('T', ' '))}</td><td>{E(pk['by'])}</td><td>{node_link(nid, nodes)}</td>"
                     f"<td>{'맞는 것 없음' if pk['value'] == '' else aks_link(pk['value'])}</td>"
                     f"<td class='small'>{'같음' if pk['value'] == m_ else (aks_link(m_) if m_ else '없음')}</td></tr>")
        b.append("</table>")
    return page("판정 모음", "".join(b))


def view_cost() -> bytes:
    from pipeline import estimate as est
    from pipeline import llm
    rows = est.history()
    calls = [r for r in rows if not r.get("cached")]
    sp = est.spent(rows)
    rem, rem_text = est.remaining()
    route, model = llm.route_and_model()
    b = ["<h1>비용</h1><p class='muted small'>LLM 호출 기록입니다. 구독으로 부른 호출의 달러는 실제로 낸 돈이 아니라 정가로 환산한 값이고, "
         "API 키로 부른 호출의 달러는 정가표로 계산한 실제 비용입니다. 캐시(저장해 둔 응답)를 다시 쓴 호출은 돈이 들지 않습니다.</p><div class='kv'>"
         f"<div>지금 호출 방식</div><div>{E(route)} · {E(model)}</div>"
         f"<div>API 키</div><div>누적 {sp['key_usd']:.2f} / {float((config()['llm'].get('budget') or {}).get('key_limit_usd', 40)):.0f}달러</div>"
         f"<div>구독</div><div>정가 환산 누적 {sp['subscription_usd']:.2f}달러"
         + (f" · 주간 사용률 {float(sp['weekly_utilization']) * 100:.0f}%(최근 호출에서 받은 값 "
            f"{sp['weekly_utilization']})" if sp["weekly_utilization"] is not None else "")
         + f"</div><div>남은 돈(지금 호출 방식)</div><div>{E(rem_text)}" + (f" · {rem:.2f}달러" if rem is not None else "") + "</div>"
         f"<div>호출</div><div>실제 호출 {len(calls)}회 · 캐시 {len(rows) - len(calls)}회</div></div>"]

    def table(title: str, head: str, keyf) -> None:
        g: dict = {}
        for r in calls:
            k = keyf(r)
            x = g.setdefault(k, {"n": 0, "usd": 0.0, "in": 0, "out": 0})
            x["n"] += 1
            x["usd"] += r.get("cost_usd") or 0
            x["in"] += r.get("input_tokens") or 0
            x["out"] += r.get("output_tokens") or 0
        b.append(f"<h2>{title}</h2><table><tr><th>{head}</th><th>호출</th><th>달러</th><th>입력 토큰</th><th>출력 토큰</th></tr>")
        for k, x in sorted(g.items(), key=lambda kv: -kv[1]["usd"]):
            b.append(f"<tr><td>{E(str(k))}</td><td>{x['n']}</td><td>{x['usd']:.3f}</td><td>{x['in'] or ''}</td><td>{x['out'] or ''}</td></tr>")
        b.append("</table>")

    table("호출 방식 · 모델별", "호출 방식 · 모델", lambda r: f"{r.get('route', '')} · {r.get('model', '')}")
    table("단계별", "단계", lambda r: NM.stage(est.stage_of(r.get("label", ""))))
    # 비용 장부는 전체 초기화에도 남고 자료 번호는 1부터 다시 쓰므로(D-0007), 마지막 초기화 전의 줄은 표지를 달아 새 자료와 섞지 않는다
    from pipeline import backup as _bk
    cut = _bk.last_reset_at(_req.app.root)
    table("자료별", "자료", lambda r: (r.get("input") or (r.get("label", "").split()[-1:] or [""])[0])
          + (" (초기화 전)" if cut and str(r.get("at", "")) < cut else ""))
    table("별칭별", "별칭", lambda r: r.get("alias") or "(명령줄에서 부름)")
    js = [j for j in _req.app.jobs.all() if j.get("estimate")]
    b.append("<h2>예상 비용 대비 실제(작업별)</h2>")
    if js:
        b.append("<table><tr><th>작업</th><th>상태</th><th>예상 비용</th><th>실제</th></tr>")
        for j in js:
            e, jid = j["estimate"], j["id"]
            b.append(f"<tr><td><a href='{U(f'/job/{jid}')}'>{jid}</a> {E(NM.job_title(j['title']))}</td><td>{job_state_badge(j['state'])}</td>"
                     f"<td>{e.get('usd_min', 0):.2f}~{e.get('usd_max', 0):.2f}달러</td><td>{usd_text(j.get('actual_usd'), 3)}</td></tr>")
        b.append("</table>")
    else:
        b.append("<p class='muted small'>예상 비용이 붙은 작업 없음</p>")
    b.append("<h2>최근 호출 30</h2><table><tr><th>때</th><th>별칭</th><th>작업</th><th>무엇</th><th>모델</th><th>달러</th><th>초</th></tr>")
    for r in list(reversed(calls))[:30]:
        b.append(f"<tr><td class='small'>{E(r.get('at', '')[:16].replace('T', ' '))}</td><td>{E(r.get('alias', ''))}</td>"
                 f"<td>{E(str(r.get('job', '')))}</td><td>{E(NM.stage(r.get('label', '')))}</td><td class='small'>{E(r.get('model', ''))}</td>"
                 f"<td>{usd_text(r.get('cost_usd'), 4, '')}</td><td>{E(str(r.get('seconds', '')))}</td></tr>")
    b.append("</table>")
    return page("비용", "".join(b))


# ---------- SPARQL ----------

def sparql_slots() -> dict[str, list[tuple[str, int]]]:
    """물음의 대상 칸에 넣을 값(결정 44): 그래프에 실제로 있는 신분 · 의례 · 요소의 이름과, 결과가 걸리는 수(많은 것이 앞)."""
    from collections import Counter
    nodes, edges = all_nodes(), all_edges()
    per_scene = Counter(e["source"] for e in edges if e["relation"] == "ekc:depicts")
    wearer, ritual, elem = Counter(), Counter(), Counter()
    for e in edges:
        if e["relation"] == "ekc:depicts":
            t = nodes.get(e["target"])
            if not t or is_media(t["subclass"]):
                continue
            elem[t["name"]] += 1
            if t["subclass"] == "개념(의례)":
                ritual[t["name"]] += per_scene[e["source"]] - 1
            for w in filter(None, (e.get("입은_사람") or "").split(";")):
                if w in nodes:
                    wearer[nodes[w]["name"]] += 1
        elif e["relation"] == "ekc:wears" and e["source"] in nodes:
            wearer[nodes[e["source"]]["name"]] += 1
    # 모범 예시는 이어진 재현이 많은 것부터, 곳은 그 안(아래 단계 포함)에서 있었던 모범 예시가 많은 것부터(결정 44: 첫 값에 결과가 많게)
    exs = Counter({n["name"]: 0 for n in nodes.values() if n["subclass"] == "모범 예시"})
    parent = {e["source"]: e["target"] for e in edges if e["relation"] == SCHEMA.WITHIN}
    places = Counter({n["name"]: 0 for n in nodes.values() if n["subclass"] in ("지역", "시설", "전각", "구획")})
    for e in edges:
        if e["relation"] == "tric:reenacts" and e["target"] in nodes:
            exs[nodes[e["target"]]["name"]] += 1
        elif e["relation"] == "edm:happenedAt" and (nodes.get(e["source"]) or {}).get("subclass") == "모범 예시":
            x, seen = e["target"], set()
            while x in nodes and x not in seen:
                seen.add(x)
                if nodes[x]["subclass"] in ("지역", "시설", "전각", "구획"):
                    places[nodes[x]["name"]] += 1
                x = parent.get(x, "")
    # 장면(v0.8.3): 값은 씬 id, 셋째 칸은 보이는 이름. 관계가 많은 장면부터
    scenes = sorted(([p["id"], len(p["edges"]), p["name"]] for p in scene_parts(nodes, edges)),
                    key=lambda x: (-x[1], x[0]))
    # 의례 유형(v0.10.2 세 층 물음): 장면에 나오지 않은 나무의 유형(가례 · 왕실 혼례)도. 걸린 관계가 많은 것부터
    rtype = Counter({n["name"]: 0 for n in nodes.values() if n["subclass"] == "개념(의례)"})
    for e in edges:
        for end in (e["source"], e["target"]):
            if (nodes.get(end) or {}).get("subclass") == "개념(의례)":
                rtype[nodes[end]["name"]] += 1
    return {"신분": wearer.most_common(), "의례": ritual.most_common(), "요소": elem.most_common(),
            "사료 기준": exs.most_common(), "장소": places.most_common(), "장면": scenes, "의례 유형": rtype.most_common()}


def frame_images() -> dict[str, str]:
    """프레임 id -> 이미지 주소(SPARQL 결과에 작은 그림으로 보인다)."""
    out = {}
    for iid in scene_ids():
        reg = read_json(DATA / iid / "01_register.json") or {}
        for im in reg.get("images", []):
            out[im["id"]] = url(f"/img/{iid}/{im['file']}")
    return out


REL_KO = {"depicts": "묘사", "wears": "입음", "participatesIn": "참여", "isNextInSequenceTo": "다음 차례", "goesWith": "함께 놓임",
          "hasPart": "부분", "reenacts": "재현", "isLocatedIn": "안에 있음", "happenedAt": "일어난 곳", "type": "유형",
          "isKindOf": "상위 유형", "documents": "기록", "isHeldAt": "열린 곳", "isWornIn": "입는 의례"}
NORM_RELS = [("ekc:wears", "입음"), (SCHEMA.WORN_IN, "입는 의례"), ("ekc:participatesIn", "참여"), (SCHEMA.NEXT, "다음 차례"), ("ekc:goesWith", "함께 놓임")]


def view_sparql(node: str = "") -> bytes:
    from pipeline.s4_evidence import DB_NAMES
    js = lambda v: json.dumps(v, ensure_ascii=False).replace("</", "<\\/")  # noqa: E731
    first = None
    if re.fullmatch(r"[A-Za-z0-9-]{1,40}", node or ""):
        first = {"ask": f"노드 {node}의 속성과, 이 노드를 시작이나 끝으로 하는 관계",
                 "query": (f"# 노드 {node}의 속성과, 이 노드를 시작이나 끝으로 하는 관계(Statement)\n"
                           f"SELECT ?p ?o ?st ?rel ?other WHERE {{\n  {{ id:{node} ?p ?o . }}\n  UNION\n"
                           f"  {{ ?st tric:subject id:{node} ; tric:predicate ?rel ; tric:object ?other . }}\n  UNION\n"
                           f"  {{ ?st tric:object id:{node} ; tric:predicate ?rel ; tric:subject ?other . }}\n}}")}
    nodes, edges = all_nodes(), all_edges()
    if first and (nodes.get(node) or {}).get("subclass") == "scene":  # 장면 노드(v0.8.3): 그 장면을 고른 '이 장면의 그래프'
        first = {"pick": next(i for i, q in enumerate(sparql.QUESTIONS) if q["id"] == "scene-graph"), "value": node}
    slots = sparql_slots()
    groups = []
    for gid, gname in sparql.GROUPS:
        btns = []
        for i, q in enumerate(sparql.QUESTIONS):
            if q["group"] != gid:
                continue
            rels = " → ".join(f"<i class='rel' title='EKC의 관계 {E(sparql.REL_LABEL[r])}'>{E(REL_KO[r])}</i>" for r in q["rels"])
            extra = "".join(f"<i class='rel x' title='TRIC이 관계에 덧붙인 속성'>{E(x)}</i>" for x in q.get("extra") or [])
            hop = "<i class='rel hop' title='관계를 두 번 넘게 거치는 물음'>여러 관계를 거침</i>" if q["id"] in ("ritual-wear", "three-layers") else ""
            btns.append(f"<button type='button' class='qb' data-i='{i}'><b>{E(q['title'])}</b><span class='rels'>{hop}{rels}{extra}</span></button>")
        groups.append(f"<div class='qgroup'><h3>{E(gname)}</h3><div class='qbtns'>{''.join(btns)}</div></div>")
    n_rel = {r: sum(1 for e in edges if e["relation"] == r) for r, _ in NORM_RELS}
    norm = " · ".join(f"{ko} {n_rel[r]}" for r, ko in NORM_RELS)
    n_dep = sum(1 for e in edges if e["relation"] == "ekc:depicts")
    datalist = "".join(f"<option value='{E(nm)}'>" for nm, _ in slots["요소"])
    cfg = config()["server"]
    body = f"""<h1>지식그래프에 묻기 (SPARQL)</h1>
<p class="lead">대상(신분 · 의례 · 요소)이 있는 물음은 문장 안의 칸에서
대상을 바꾸면 질의문의 그 줄만 바뀌어 다시 실행됩니다. 장면, 요소, 근거 레코드가 EKC의 관계(묘사 {n_dep}개 등)로 이어져 있어,
여러 관계를 거치는 물음도 한 번에 할 수 있습니다.</p>
<div class="qgroups">{''.join(groups)}</div>
<p class="small"><button type="button" id="free" class="quiet">질의문을 직접 쓰기</button>
<span class="muted">단추의 표지: <i class='rel'>묘사</i> 같은 실선은 EKC의 관계, <i class='rel x'>색</i> 같은 점선은 TRIC이 관계에 덧붙인 속성입니다.</span></p>
<div class="askline" id="ask"></div>
<p class="small muted" id="qnote"></p>
<p class="small warnline" id="normnote" hidden>규범 관계(근거 자료가 말하는 일반 규칙)는 아직 적습니다({E(norm)}).
규범 관계는 근거 자료에서만 만들어지므로, 근거 자료를 더 올리면 늘어납니다.</p>
<div class="qcols">
<div class="qleft"><h3>질의문 <button type="button" id="edit" class="quiet">질의문 고치기</button> <button type="button" id="run" class="quiet">실행</button></h3>
<pre id="qv" class="qv"></pre><textarea id="q" spellcheck="false" hidden></textarea>
<details><summary class="small">질의문을 직접 쓸 때 알아 둘 것</summary><p class="small muted">지식그래프(nodes.csv · edges.csv를 RDF로 옮긴
<a href="{U('/files/out/kg.ttl')}">kg.ttl</a>)에는 조회(SELECT · ASK · CONSTRUCT · DESCRIBE)만 할 수 있습니다. 데이터를 고치는 질의와 외부를 부르는 질의(SERVICE · FROM)는 막습니다.
시간 한도 {cfg.get('sparql_timeout_sec', 10)}초, 결과 {cfg.get('sparql_max_rows', 2000)}행까지.
관계의 속성(관찰 · 확신도 · 근거 이미지 · 판정 · 검증 · 층 · 선택 · 색 · 입은 신분 · 그림 주제)은 관계마다 만든 <code>tric:Statement</code>(묘사의 것은 <code>tric:ReviewItem</code>)에 붙어 있습니다.
그 관계가 포함된 장면은 <code>tric:inScene</code>(씬 노드, 여러 장면이면 여럿)입니다.
노드 주소는 <code>id:&lt;노드 id&gt;</code>, 하위 클래스는 코드(<code>tric:subclass</code>)와 이름(<code>tric:subclassName</code>)이 따로 있습니다.
이름(<code>rdfs:label</code> · <code>skos:altLabel</code> · <code>tric:topic</code>)에는 언어 태그 @ko가 붙어 있어 <code>"활옷"@ko</code>로 쓰거나 <code>STR(?x) = "활옷"</code>으로 비교합니다.
Ctrl+Enter로 실행합니다.</p><pre>{E(sparql.PREFIX_TEXT)}</pre></details></div>
<div class="qright"><h3>결과 <span id="st" class="muted small"></span></h3><div id="res"></div></div>
</div>
<datalist id="slotlist">{datalist}</datalist>
<script>
const API={json.dumps(url('/api/sparql'))},CSRF=(document.querySelector('meta[name=csrf]')||{{}}).content||'';
const QS={js([{k: q[k] for k in ('id', 'ask', 'slot', 'sample', 'note', 'query')} | {'norm': bool(q.get('norm'))} for q in sparql.QUESTIONS])};
const SLOTS={js(slots)},NODES={js({k: [n['name'], n['subclass']] for k, n in nodes.items()})},FRAMES={js(frame_images())};
const IDBASE={js(url('/id/'))},SITE={js(rdf.BASE + '/')},HERE={js(prefix() + '/')},INPUT=null,PFX={js([[str(v), k] for k, v in rdf.PREFIXES.items()])},DBS={js(list(DB_NAMES.items()))},FIRST={js(first)};
</script>
<script src="{U('/static/sparql.js')}"></script>"""
    return page("SPARQL 질의", body)


# ---------- 근거 입력 ----------

# ---------- 파일 ----------

BIG_FILE = 2_000_000


def size_text(n: int) -> str:
    return f"{n / 1e6:.1f} MB" if n >= 1_000_000 else f"{n / 1e3:.0f} KB" if n >= 1000 else f"{n} B"


def safe_path(rel: str) -> Path | None:
    # rel은 이미 한 번 푼 경로(_req.path)다. 다시 풀지 않는다(%2500이 NUL이 되어 검사를 비켜 가지 않게)
    if rel.startswith("data/"):
        base = DATA
        rest = rel[5:]
    elif rel.startswith("out/") or rel == "out":
        base = OUT
        rest = rel[4:]
    elif rel == "data":
        base, rest = DATA, ""
    else:
        return None
    p = (base / rest).resolve()
    if not p.is_relative_to(base.resolve()) or any(part.startswith(".") for part in p.relative_to(base.resolve()).parts):
        return None
    if p.name == "key":
        return None
    return p


def view_files(rel: str):
    p = safe_path(rel)
    if p is None or not p.exists():
        return None
    if p.is_dir():
        items = []
        for x in sorted(p.iterdir()):
            if x.name.startswith("."):
                continue
            if x.is_dir() or x.suffix in SAFE_EXT or x.suffix.lower() in IMG_EXT:
                href = f"/files/{rel.rstrip('/')}/{x.name}" + ("/" if x.is_dir() else "")
                items.append(f"<li><a href='{U(href)}'>{E(x.name)}{'/' if x.is_dir() else ''}</a>"
                             f"<span class='muted small'> {'' if x.is_dir() else size_text(x.stat().st_size)}</span></li>")
        note = ""
        if rel.rstrip("/") == "out":
            note = (f"<p class='small'>모든 자료를 모은 결과입니다. 자료마다의 중간 파일은 "
                    f"<a href='{U('/files/data/')}'>data/</a>의 자료 폴더에 있습니다.</p>")
        return "html", page(rel, f"<h1>{E(rel)}</h1><p class='small'><a href='{U('/download')}'>내려받기</a></p>{note}<ul>{''.join(items)}</ul>")
    if p.suffix.lower() in IMG_EXT:
        return "file", p
    if p.suffix not in SAFE_EXT:
        return None
    if p.stat().st_size > BIG_FILE:  # 큰 파일은 화면에 그리지 않는다(브라우저가 멈추지 않게)
        return "html", page(p.name, f"<p class='small'><a href='{U('/files/' + str(Path(rel).parent) + '/')}'>{E(str(Path(rel).parent))}/</a></p>"
                                    f"<h1>{E(p.name)}</h1><p>{size_text(p.stat().st_size)}라 화면에 펼치지 않습니다. "
                                    f"<a href='{U('/raw/' + rel)}' download>내려받기(원문 그대로)</a></p>")
    text = p.read_text(encoding="utf-8-sig", errors="replace")
    if p.suffix == ".json":
        try:
            text = json.dumps(json.loads(text), ensure_ascii=False, indent=2)
        except json.JSONDecodeError:
            pass
    return "html", page(p.name, f"<p class='small'><a href='{U('/files/' + str(Path(rel).parent) + '/')}'>{E(str(Path(rel).parent))}/</a></p>"
                                f"<h1>{E(p.name)}</h1><p class='small'><a href='{U('/raw/' + rel)}'>원문 그대로</a></p><pre>{E(text)}</pre>")


# ---------- 검수 할 일 · 현황 · 내려받기 · 사용법(결정 85) ----------

def view_review() -> bytes:
    """검수 > 할 일: 장면마다 남은 검수 항목 · 맡은 사람 · 이어서 하기."""
    sts = input_states()
    s = session()
    mine_only = _req.query.get("mine") == "1"
    rows = [(iid, st) for iid, st in sts.items() if st["analyzed"] and st["to_judge"]]
    tj, tm = sum(st["judged"] for _, st in rows), sum(st["to_judge"] for _, st in rows)
    n_redo = sum(len(st["redo"]) for _, st in rows)
    todo = first_todo()
    here = "/review?mine=1" if mine_only else "/review"
    b = ["<h1>검수</h1><p class='muted'>분석이 장면에서 찾은 요소 하나하나가 검수 항목입니다. "
         "근거 링크를 직접 열어 확인한 뒤 판정하세요. "
         "판정은 누가 했는지 남고, 언제든 고칠 수 있습니다.</p>",
         "<p class='note small'><b>여럿이 나눠 할 때</b>: 장면을 맡으세요. ‘이어서 검수’는 내가 맡은 장면을 먼저, 그다음 아무도 맡지 않은 장면을 엽니다. "
         "맡지 않은 장면을 판정하기 시작하면 내가 맡은 것이 됩니다. 맡기는 잠금이 아니어서 남이 맡은 장면도 "
         "판정할 수 있고, 그사이 남이 판정한 항목은 덮어쓰기 전에 알려 줍니다.</p>",
         f"<p><b>판정 {tj} / {tm}</b> · 남은 것 {tm - tj} "
         + (f"· <b>근거가 생겨 다시 판정할 것 {n_redo}</b> " if n_redo else "")
         + (f"<a class='btn' href='{U(f'/input/{todo[0]}/item/{todo[1]}')}'>이어서 검수</a>" if todo
            else ("<span class='muted'>남은 것은 모두 다른 사람이 맡은 장면에 있습니다.</span>" if tm - tj else ""))
         + f" <a href='{U('/review/evidence')}'>근거 없는 요소에 근거 찾기</a></p>",
         (f"<ul class='tight'>{XUI.home_todo()}</ul>" if XUI.home_todo() else ""),
         "<p class='small'>보기: " + (f"<a href='{U('/review')}'>모두</a> · <b>내가 맡은 것만</b>" if mine_only
                                    else f"<b>모두</b> · <a href='{U('/review')}?mine=1'>내가 맡은 것만</a>") + "</p>"]
    if mine_only:
        rows = [r for r in rows if r[1]["claim"] == s.alias]
    if not rows:
        b.append("<p class='muted'>" + ("내가 맡은 장면이 없습니다. ‘모두’에서 장면을 맡으세요." if mine_only
                                       else "아직 검수할 것 없음") + "</p>")
    else:
        def order(r):
            st = r[1]
            who = 0 if st["claim"] == s.alias else (1 if not st["claim"] else 2)
            return (st["next"] is None and not st["redo"], who, r[0])
        b.append("<table><tr><th>장면</th><th>제목</th><th>맡은 사람</th><th>판정</th><th>남은 것</th><th></th><th>맡기</th></tr>")
        for iid, st in sorted(rows, key=order):
            left = st["to_judge"] - st["judged"]
            go = (f"<a href='{U(f'/input/{iid}/item/' + str(st['next']))}'>{'이어서' if st['judged'] else '시작'}</a>" if st["next"]
                  else "<span class='muted'>마침</span>")
            if st["redo"]:
                go = f"<a href='{U(f'/input/{iid}/item/' + str(st['redo'][0]))}'><b>다시 판정 {len(st['redo'])}</b></a>" + (" · " + go if st["next"] else "")
            who = st["claim"]
            who_html = ("<b>나</b>" if who == s.alias else E(who)) if who else "<span class='muted'>없음</span>"
            take, label = ("0", "놓기") if who == s.alias else ("1", "넘겨받기" if who else "맡기")
            btn = (f"<form method='post' action='{U('/input/' + iid + '/claim')}' class='inline'>{csrf_field()}"
                   f"<input type='hidden' name='take' value='{take}'><input type='hidden' name='back' value='{E(here)}'>"
                   f"<button type='submit' class='quiet'>{label}</button></form>") if st["next"] or st["redo"] or who == s.alias else ""
            b.append(f"<tr><td><a href='{U('/input/' + iid)}'>{E(iid)}</a></td><td>{E(st['x']['meta'].get('title', ''))}</td>"
                     f"<td>{who_html}</td><td>{st['judged']} / {st['to_judge']}</td><td>{left or ''}</td><td>{go}</td><td>{btn}</td></tr>")
        b.append("</table>")
    wait = sum(1 for st in sts.values() if st["target"] and not st["analyzed"])
    if wait:
        b.append(f"<p class='muted small'>아직 분석하지 않은 분석 대상 {wait}개는 분석이 끝나야 검수할 수 있습니다. <a href='{U('/inputs')}'>자료 보기</a></p>")
    return page("검수", "".join(b))


CHANGE_KIND = {"올림": "자료", "씬 찾기 넣음": "자료", "갈래 바꿈": "자료", "쓰임 바꿈": "자료", "사람 칸 고침": "자료", "사람이 아는 정보 고침": "자료",
               "자료 지움": "자료", "판정": "검수", "근거 고름": "검수", "검수 맡음": "검수", "검수 놓음": "검수",
               "근거 붙임": "검수", "근거 뗌": "검수", "근거 찾기 닫음": "검수", "근거 찾기 다시 엶": "검수",
               "제안 합침": "검수", "제안 정식으로": "검수", "제안 버림": "검수", "제안 되돌림": "검수",
               "모범 예시 지움": "자료", "사료 기준 지움": "자료", "백업함": "데이터", "전체 초기화": "데이터", "백업 되살림": "데이터",
               # 사료 기준 · 노드 · 나무 · 그림을 쓰고 고친 것은 자료, 사료 기준의 승인 · 거부는 검수(v0.10.1: 그 전에는 '작업'으로 보였다)
               "모범 예시 씀": "자료", "모범 예시 고침": "자료", "모범 예시 승인": "검수", "모범 예시 거부": "검수",
               # v0.10.2부터 새로 쓰는 갈래(B-0042). 옛 갈래는 위의 이름으로 남아 있다
               "사료 기준 씀": "자료", "사료 기준 고침": "자료", "사료 기준 승인": "검수", "사료 기준 거부": "검수",
               "재현 이음": "자료", "재현 뗌": "자료", "극 중 시기 · 신분과 역할": "자료", "노드 만듦": "자료", "사용 시기": "자료",
               "나무 고침": "자료", "잇기 고침": "자료", "그림 이음": "자료", "그림 뗌": "자료"}
KINDS_OF_CHANGE = ("자료", "작업", "검수", "데이터", "스키마", "건의")


def timeline() -> list[dict]:
    """바뀐 기록(자료 · 작업 · 검수)에 스키마가 바뀐 기록과 건의를 합친 한 시간줄. 최근 것이 앞."""
    app = _req.app
    rows = []
    for r in app.changes.all():
        rows.append({"at": r["at"], "by": r["by"], "kind": CHANGE_KIND.get(r["what"], "작업"), "what": r["what"],
                     "input": r.get("input") or "", "detail": r.get("detail", ""), "job": r.get("job"), "link": ""})
    for ch in SCHEMA.load().get("changes", []):
        rows.append({"at": str(ch.get("at", "")), "by": ch.get("by", ""), "kind": "스키마", "what": f"스키마 판 {ch.get('version')}",
                     "input": "", "detail": ch.get("why", ""), "job": None, "link": "/schema"})
    for it in app.feedback.items().values():
        fid = it["id"]
        text = it["versions"][0]["text"] if it.get("versions") else it["text"]
        rows.append({"at": it["created_at"], "by": it["by"], "kind": "건의", "what": f"건의 #{fid}", "input": "",
                     "detail": text[:100] + ("…" if len(text) > 100 else ""), "job": None, "link": f"/feedback/{fid}"})
        for x in it.get("status_log") or []:
            rows.append({"at": x["at"], "by": x["by"], "kind": "건의", "what": f"건의 #{fid} 상태", "input": "",
                         "detail": f"{x['from']} → {x['to']}", "job": None, "link": f"/feedback/{fid}"})
    rows.sort(key=lambda r: r["at"], reverse=True)
    return rows


def timeline_table(rows: list[dict]) -> str:
    b = ["<table><tr><th>때</th><th>누가</th><th>갈래</th><th>무엇</th><th>자료</th><th>내용</th><th>작업</th></tr>"]
    have = set(input_states())
    for r in rows:
        job = f"<a href='{U(f'/job/{r['job']}')}'>{r['job']}</a>" if r.get("job") else ""
        inp = "" if not r.get("input") else (f"<a href='{U('/input/' + r['input'])}'>{E(r['input'])}</a>" if r["input"] in have
                                             else f"{E(r['input'])} <span class='muted small'>(지금 없음)</span>")
        wtxt = NM.change_what(r["what"])  # 기록 값은 옛 이름 그대로, 화면만 새 이름(v0.8.0 · B-0038 2번)
        what = f"<a href='{U(r['link'])}'>{E(wtxt)}</a>" if r.get("link") else E(wtxt)
        b.append(f"<tr><td class='small'>{E(r['at'][:16].replace('T', ' '))}</td><td>{E(r['by'])}</td><td><span class='badge'>{E(r['kind'])}</span></td>"
                 f"<td>{what}</td><td>{inp}</td><td class='small'>{E(NM.change_detail(r['detail']))}</td><td>{job}</td></tr>")
    b.append("</table>")
    return "".join(b)


def view_changes() -> bytes:
    kind = _req.query.get("kind", "")
    rows = timeline()
    n_all = len(rows)
    if kind in KINDS_OF_CHANGE:
        rows = [r for r in rows if r["kind"] == kind]
    chips = " ".join((f"<b>{E(k or '모두')}</b>" if k == kind else f"<a href='{U('/changes' + ('?kind=' + urllib.parse.quote(k) if k else ''))}'>{E(k or '모두')}</a>")
                     for k in ("",) + KINDS_OF_CHANGE)
    b = ["<h1>바뀐 기록</h1><p class='muted small'>자료를 올리고 고친 것, 분석 작업, "
         "검수 판정, 스키마 변경, 건의를 누가 언제 했는지 한 줄씩 남깁니다.</p>"
         f"<p class='small'>갈래: {chips} · 모두 {n_all}줄</p>"]
    if not rows:
        b.append("<p class='muted'>아직 없음</p>")
        return page("바뀐 기록", "".join(b))
    if len(rows) > 500:
        b.append(f"<p class='small'>최근 500줄만 보입니다(모두 {len(rows)}줄).</p>")
    b.append(timeline_table(rows[:500]))
    return page("바뀐 기록", "".join(b))


def view_status() -> bytes:
    """현황 > 요약: 흩어져 있던 현황(자료 · 검수 · 비용 · 작업 · 점검 · 건의)을 한 쪽에."""
    from pipeline import estimate as est
    app = _req.app
    sts = input_states()
    scenes = [st for st in sts.values() if st["target"]]
    tj, tm = sum(st["judged"] for st in scenes), sum(st["to_judge"] for st in scenes)
    js = app.jobs.all()
    n_appr = sum(1 for j in js if j["state"] == "승인 대기")
    n_run = sum(1 for j in js if j["state"] in ("기다림", "도는 중"))
    n_fail = sum(1 for st in sts.values() if st["failed"])
    sp = est.spent(est.history())
    limit = float((config()["llm"].get("budget") or {}).get("key_limit_usd", 40))
    chk = read_json(OUT / "check.json") or {}
    bad = [c for c in chk.get("checks", []) if not c["ok"] and c.get("blocking", True)]
    warn = [c for c in chk.get("checks", []) if not c["ok"] and not c.get("blocking", True)]
    fb = list(app.feedback.items().values())
    fb_new = sum(1 for x in fb if x["status"] == feedback.STATUSES[0])
    g = graph_counts()

    def tile(href: str, big: str, small: str, bad_: bool = False) -> str:
        return f"<a class='tile{' bad' if bad_ else ''}' href='{U(href)}'><b>{big}</b><span>{small}</span></a>"
    b = ["<h1>현황</h1>",
         "<div class='tiles'>",
         tile("/inputs", f"{len(scenes)}", f"분석 대상 · 근거 자료 {len(sts) - len(scenes)}"),
         tile("/review", f"{tj} / {tm}", "검수 판정"),
         tile("/graph", f"{g['nodes']} · {g['edges']}", f"노드 · 관계({josa(f'제안 {g["props"]}', '은/는')} 따로)"),
         tile("/cost", f"{sp['key_usd']:.2f} / {limit:.0f}달러", "LLM 비용(API 키 누적 / 상한)"),
         tile("/jobs", f"{n_appr} · {n_run} · {n_fail}", "작업: 승인 대기 · 대기와 진행 중 · 실패한 자료", bool(n_fail or n_appr)),
         tile("/checks", ("오류 " + str(len(bad))) if bad else ("통과" if chk else "없음"),
              "점검" + (f" · 알림 {len(warn)}건" if warn else "") + (f" · {E(chk['at'][5:16].replace('T', ' '))}" if chk.get("at") else ""), bool(bad)),
         tile("/feedback", f"{fb_new} / {len(fb)}", f"건의: {E(feedback.STATUSES[0])} / 모두"),
         "</div>"]
    live = [j for j in js if j["state"] in ACTIVE]
    if live:
        b.append("<h2>대기 중이거나 진행 중인 작업</h2><table><tr><th>#</th><th>상태</th><th>무엇</th><th>누가 · 언제</th></tr>")
        for j in live:
            b.append(f"<tr><td><a href='{U(f'/job/{j['id']}')}'>{j['id']}</a></td><td>{job_state_badge(j['state'])}</td><td>{E(NM.job_title(j['title']))}</td>"
                     f"<td class='small'>{E(j['by'])} · {E(j['at'][5:16].replace('T', ' '))}</td></tr>")
        b.append("</table>")
    rows = timeline()
    b.append(f"<h2>최근 바뀐 것</h2>" + (timeline_table(rows[:12]) if rows else "<p class='muted'>아직 없음</p>")
             + f"<p class='small'><a href='{U('/changes')}'>바뀐 기록 모두 보기({len(rows)}줄)</a></p>")
    return page("현황", "".join(b))


def package_file() -> Path | None:
    """최종 꾸러미(out/tric-kg.zip). 아직 없으면(옛 판에서 올라온 뒤 첫 요청) 지금 그래프로 짓는다."""
    from pipeline import package
    p = OUT / package.NAME
    if not p.exists():
        try:
            return package.build(_req.app.reviews.events())
        except OSError:
            return None
    return p


def package_name(p: Path) -> str:
    return "tric-kg_" + time.strftime("%y%m%d-%H%M", time.localtime(p.stat().st_mtime)) + ".zip"


def view_download() -> bytes:
    from pipeline import package
    p = package_file()
    b = ["<h1>최종 지식그래프 내려받기</h1><p class='muted'>지금까지 분석하고 검수한 것을 모두 모은 지식그래프를 압축 파일 하나로 받습니다. "
         "분석이 끝나거나 판정을 저장할 때마다 새로 묶습니다. 해석법(읽어보기.md)이 함께 들어 있습니다.</p>"]
    if p is None:
        b.append("<p class='muted'>아직 그래프가 없습니다. 장면을 하나 분석하면 생깁니다.</p>")
        return page("내려받기", "".join(b))
    g = graph_counts()
    sts = input_states()
    tj, tm = sum(st["judged"] for st in sts.values()), sum(st["to_judge"] for st in sts.values())
    name = package_name(p)
    b.append(f"<p><a class='btn' href='{U('/download/' + name)}' download>{E(name)} 받기</a> <span class='muted small'>{size_text(p.stat().st_size)}</span></p>"
             "<div class='kv'>"
             f"<div>만든 때</div><div>{E(g['at'][:16].replace('T', ' '))} · 스키마 판 {SCHEMA.version()}</div>"
             f"<div>담긴 것</div><div>지식 노드 {g['nodes']}({josa(f'제안 {g["props"]}', '은/는')} 따로 표시) · 관계 {g['edges']}</div>"
             f"<div>검수</div><div>판정 {tj} / {tm}. <b>초안입니다</b>. 사람이 아직 판정하지 않은 관계가 섞여 있으니 상태, 검증, 판정 칸으로 가려 쓰세요. "
             "가리는 법은 읽어보기에 있습니다.</div>"
             "<div>그림</div><div>노드에 연결한 근거 그림 가운데 재배포가 허락된 것(공공누리)만 images/에 넣었습니다. 그 밖의 그림은 주소만 둡니다"
             "(그림목록.csv). 프레임 이미지는 저작권 때문에 넣지 않았으니, 장면은 자료목록.csv의 영상 주소와 타임코드로 찾으세요.</div></div>"
             "<h2>꾸러미에 담긴 것</h2><table><tr><th>파일</th><th>무엇</th><th>크기</th></tr>")
    pics, scs = [], []
    for fname, size in package.contents():
        if fname.startswith("images/"):
            pics.append(size)
            continue
        if fname.startswith("장면별/"):
            scs.append((fname.split("/")[1], size))
            continue
        b.append(f"<tr><td>{E(fname)}</td><td>{E(package.DESCRIBE.get(fname, ''))}</td><td class='small'>{size_text(size)}</td></tr>")
    if pics:  # 그림은 한 줄로 모아 보인다(파일마다는 그림목록.csv)
        b.append(f"<tr><td>images/ ({len(pics)}장)</td><td>{E(package.DESCRIBE['images/'])}</td><td class='small'>{size_text(sum(pics))}</td></tr>")
    if scs:  # 장면 덩어리(v0.8.3): 한 줄로. 장면 하나만은 한눈에의 장면별 그래프 · 장면 화면에서 받는다
        b.append(f"<tr><td>장면별/ ({len({x for x, _ in scs})}개 장면)</td><td>{E(package.DESCRIBE['장면별/'])}. "
                 f"장면 하나만 받으려면 <a href='{U('/graph#scenes')}'>한눈에 › 장면별 그래프</a>에서 받으세요</td>"
                 f"<td class='small'>{size_text(sum(x for _, x in scs))}</td></tr>")
    b.append("</table>")
    b.append("<details class='fold'><summary>낱개 파일로 보기 · 받기</summary><ul>"
             + "".join(f"<li><a href='{U('/files/out/' + f)}'>{f}</a> <span class='muted small'>{E(d)}</span> · "
                       f"<a href='{U('/raw/out/' + f)}' download>받기</a></li>"
                       for f, d in (("nodes.csv", "노드"), ("edges.csv", "관계"), ("kg.ttl", "RDF"), ("check.txt", "점검 결과"), ("schema.json", "스키마"))
                       if (OUT / f).exists())
             + "</ul>"
             + (f"<p class='small'>관리자용: <a href='{U('/files/out/')}'>out/ 폴더의 모든 파일</a>(AKS 캐시 · 등록부 · LLM 호출 기록 같은 내부 작업 파일 포함), "
                f"자료마다의 중간 파일은 <a href='{U('/files/data/')}'>data/</a>.</p>" if is_admin(session().alias) else "")
             + "</details>")
    return page("내려받기", "".join(b))


HELP_DOCS = {"/help": ("사용법", "사용법.md"), "/help/steps": ("세부 절차", "세부절차.md"), "/help/terms": ("용어", "용어.md"),
             "/help/gojong": ("고종 즉위 따라 하기", "고종즉위따라하기.md"),   # v0.12.0: 빈 웹에서 AKS 자료만으로 장면 하나를(D-0027). 세종 따라 하기(v0.7.0)를 갈음
             "/help/wedding": ("왕실 혼례 따라 하기", "혼례따라하기.md"),   # v0.10.4: 빈 웹에서 세 층과 재현 장면을(D-0024)
             "/help/history": ("판 기록", "판기록.md")}   # v0.12.3: 날짜별로 웹 · 스키마 · 일하는 법이 바뀐 것(D-0032). 새 판마다 맨 위에 한 줄


def help_values() -> dict[str, str]:
    """안내 글의 {{설정:이름}} 자리에 넣을 값. 설정으로 정하는 값은 글에 적지 않고 화면을 그릴 때 설정에서 읽는다(결정 40의 2)."""
    from pipeline import llm
    cfg = config()
    try:
        route, model = llm.route_and_model()
    except Exception:  # noqa: BLE001 - 설정이 덜 됐어도 안내는 열리게
        route, model = "", ""
    limit = (cfg.get("llm", {}).get("budget") or {}).get("key_limit_usd", 40)
    run_by = cfg.get("server", {}).get("run_by", "admins")
    return {"모델": model or "(설정되지 않음)", "길": route or "(설정되지 않음)", "상한": f"{float(limit):g}달러",
            "시작하는 사람": "로그인한 누구나" if run_by == "all" else "관리자",
            "관리자": " · ".join(_req.app.admins()) or "(정해지지 않음)", "판": VERSION, "스키마 판": str(SCHEMA.version()),
            "승인자": " · ".join(_req.app.approvers()) or "(정해지지 않음)"}


def help_code() -> dict[str, str]:
    """안내 글의 {{코드:이름}} 자리에 넣을 것(결정 43): 지시문 · 답의 꼴 · 목록을 화면을 그릴 때 코드에서 읽어 온다.
    그래서 코드를 고치면 안내도 함께 바뀐다. 코드에서 그 자리가 없어지면 자리 글자가 그대로 남고, 화면 시험이 그것을 잡는다."""
    out: dict[str, str] = {}

    def put(name: str, fn) -> None:
        try:
            out[name] = str(fn())
        except Exception as ex:  # noqa: BLE001 - 하나를 못 읽어도 안내는 열리게(그 자리는 그대로 남는다)
            sys.stderr.write(f"안내의 코드 자리 '{name}'을 읽지 못함: {type(ex).__name__}: {ex}\n")

    pretty = lambda v: json.dumps(v, ensure_ascii=False, indent=1)  # noqa: E731
    from pipeline import candidates, checks, estimate, s2_identify, s3_match, s4_evidence, s6_norm
    from pipeline import search as dsearch
    put("2단계 맡은 일", lambda: s2_identify.SYSTEM)
    put("2단계 요청 글", lambda: s2_identify.build_prompt({"images": [{"index": 1, "width": "가로", "height": "세로"},
                                                                    {"index": 2, "width": "가로", "height": "세로"}]}))
    put("2단계 답의 꼴", lambda: pretty(s2_identify.RESP_SCHEMA))
    put("고를 수 있는 종류", lambda: " · ".join(SCHEMA.subclasses()[k]["name"] for k in SCHEMA.llm_pickable()))
    put("3단계 맡은 일", lambda: s3_match.SYSTEM)
    put("3단계 요청 글", lambda: s3_match.build_prompt("(씬 id)", [(1, {
        "subclass": "(종류)", "name": "(2단계가 적은 이름)", "hanja": "(한자)", "alternatives": ["(다른 후보 이름)"],
        "confidence": "(확신도)", "observation": "(2단계의 관찰)"},
        [{"db_label": "(출처: 기존 노드 · 덤프 · 근거 자료의 글 · 실록사전)", "name": "(선택지 이름)", "hanja": "(한자)",
          "category": "(범주)", "gloss": "(정의 한 줄)"},
         {"db_label": "(출처)", "name": "(선택지 이름)", "hanja": "", "category": "", "gloss": "…"}])]))
    put("3단계 답의 꼴", lambda: pretty(s3_match.RESP))
    put("선택지 수", lambda: s3_match.MAX_CANDS)
    put("덤프 DB", lambda: " · ".join(dict(SEARCH_DBS).get(k, k) for k in candidates.DUMP_DBS.split(",")))
    put("검색 순위", lambda: " → ".join(v[0] for v in dsearch.RULES.values()))
    put("6단계 맡은 일", lambda: s6_norm.SYSTEM)
    put("6단계 답의 꼴", lambda: pretty(s6_norm.RESP))
    put("점검 항목", lambda: "\n".join(f"{'[막음]' if c['blocking'] else '[알림]'} {c['name']}" for c in checks.run([], [], {})["checks"]))
    put("받는 AKS 사이트", lambda: "\n".join(f"{k}  ({v})" for k, v in s4_evidence.DB_NAMES.items()))
    put("회당 기본값", lambda: " · ".join(f"{k} {v:g}달러" for k, v in estimate.DEFAULT_USD.items()))
    put("판정 값", lambda: " · ".join(reviews.VALUES))
    # 영상에서 씬 찾기(결정 45)
    put("씬 훑기 맡은 일", lambda: scout.COARSE_SYSTEM)
    put("씬 훑기 요청 글", lambda: scout.coarse_prompt(
        {"meta": {"title": "(영상 제목)", "channel": "(채널)", "upload_date": "(올린 날)", "duration": 156,
                  "description": "(유튜브에 적힌 설명의 앞부분)", "chapters": [{"start": 0, "title": "(챕터 이름)"}]},
         "topic": ["(사람이 고른 주제)"], "hint": "(사람이 적은 메모)"}, 0, 156, 3, 52, 5))
    put("씬 훑기 답의 꼴", lambda: pretty(scout.COARSE_SCHEMA))
    put("씬 고르기 맡은 일", lambda: scout.FINE_SYSTEM)
    put("씬 고르기 요청 글", lambda: scout.fine_prompt({"start": 66, "end": 105, "title": "(구간의 이름)", "what": "(훑기가 적은 설명)"},
                                                 63.0, 108.0, 1.0, 46, 8, [69.5, 94.1], ["(사람이 고른 주제)"]))
    put("씬 고르기 답의 꼴", lambda: pretty(scout.FINE_SCHEMA))
    put("씬 찾기 한도", lambda: "\n".join([
        f"한 번에 보는 범위: {scout.MAX_SPAN // 60}분까지",
        f"훑기: 프레임 {scout.COARSE_MAX}장까지 · 간격 {scout.COARSE_MIN_STEP}초 이상 · 묶음 그림 하나에 {scout.COARSE_SHEET[0] * scout.COARSE_SHEET[1]}장",
        f"구간 후보: {scout.MAX_SPANS}개까지 · 하나에 {scout.MAX_SPAN_LEN}초까지",
        f"좁히기: 구간의 앞뒤 {scout.FINE_MARGIN}초를 더 봄 · 프레임 {scout.FINE_MAX}장까지 · 묶음 그림 하나에 {scout.FINE_SHEET[0] * scout.FINE_SHEET[1]}장",
        f"씬: 구간 하나에 {scout.MAX_SPLIT}개까지 · 찾기 하나에 {scout.MAX_SCENES}개까지 · 씬 하나에 프레임 {scout.MAX_FRAMES}장까지",
        f"받는 영상: {scout.MAX_HEIGHT}p 이하 · {scout.MAX_VIDEO_BYTES // (1024 * 1024)}MB까지 · 받은 뒤 {scout.VIDEO_TTL // 3600}시간 두고 지움",
        f"뽑는 프레임: 긴 변 {scout.FRAME_EDGE}px 이하"]))
    put("씬 찾기 회당 기본값", lambda: " · ".join(f"{k} {v:g}달러" for k, v in scout.UNIT_USD.items()))
    return out


def help_hidden() -> set[str]:
    """이 서버에서 감추는 안내(설정 [server] help_hidden, v0.11.0). v0.11.0의 견본은 AKS 밖 사료로 짠 '세종 따라 하기'를 감췄다(D-0025).
    v0.12.0에서 따라 하기를 AKS 자료만으로 다시 짜(D-0027) 견본도 비운다. 자리는 남겨 둔다."""
    try:
        return {str(x) for x in (config().get("server", {}).get("help_hidden") or [])}
    except Exception:  # noqa: BLE001 - 설정이 덜 됐어도 안내는 열리게
        return set()


def view_help(path: str = "/help") -> bytes:
    from . import md
    title, fname = HELP_DOCS.get(path, HELP_DOCS["/help"])
    if path in help_hidden():
        return page(title, f"<h1>{E(title)}</h1><p class='note'>이 사이트에서는 이 안내를 보이지 않습니다.</p>"
                    f"<p><a href='{U('/help')}'>사용법으로</a></p>")
    src = Path(__file__).resolve().parent / fname
    text = src.read_text(encoding="utf-8") if src.exists() else f"# {title}\n\n글이 없습니다."
    vals = help_values()
    text = re.sub(r"\{\{설정:([^}]+)\}\}", lambda m: vals.get(m.group(1).strip(), m.group(0)), text)
    body = md.render(text, url)
    if "{{코드:" in body:  # 코드에서 읽어 오는 자리(결정 43). 옮긴 뒤에 채운다(값의 글자가 마크다운으로 읽히지 않게)
        codes = help_code()
        body = re.sub(r"\{\{코드:([^}]+)\}\}", lambda m: E(codes[m.group(1).strip()]) if m.group(1).strip() in codes else m.group(0), body)
    return page(f"안내: {title}", f"<div class='doc'>{body}</div>")


# ---------- 안내 > 따라 하기 영상(v0.12.1, D-0030) ----------
# 예시 하나 = server/따라하기/목록.json의 줄 하나(영상 · 표지 그림 · 자료 폴더 · 이은 안내 글). 예시를 바꾸거나 더하려면 이 파일과 폴더만.
# 영상 · 표지는 /media/<파일>(구간 요청을 받음), 자료는 폴더의 글 파일을 받을 때 zip으로 묶어 /media/tric-walkthrough-<id>.zip.

WALK_DIR = Path(__file__).resolve().parent / "따라하기"
_WALK_FILE_RE = re.compile(r"[a-z0-9][a-z0-9-]*\.(mp4|jpg|webp)")
_WALK_ZIP_RE = re.compile(r"tric-walkthrough-([a-z0-9][a-z0-9-]*)\.zip")


def _ver(v) -> tuple[int, ...]:
    """'0.12.0' · 'v0.12.0' → (0, 12, 0). 읽지 못하면 빈 것(어느 판보다 앞)."""
    try:
        return tuple(int(x) for x in str(v).strip().lstrip("v").split("."))
    except ValueError:
        return ()


def walkthroughs() -> list[dict]:
    try:
        got = json.loads((WALK_DIR / "목록.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [w for w in got if isinstance(w, dict) and re.fullmatch(r"[a-z0-9][a-z0-9-]*", str(w.get("id", "")))]


def walkthrough_files(w: dict) -> list[Path]:
    d = WALK_DIR / w["id"]
    return sorted(p for p in d.glob("*.txt") if p.is_file()) if d.is_dir() else []


def walkthrough_zip(w: dict) -> bytes:
    """자료 폴더의 글 파일을 zip 하나로(폴더 이름은 'tric-따라하기-<id>'). 같은 글이면 같은 바이트가 되게 때를 고정한다."""
    import io
    import zipfile
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for p in walkthrough_files(w):
            info = zipfile.ZipInfo(f"tric-따라하기-{w['id']}/{p.name}", date_time=(2026, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            z.writestr(info, p.read_bytes())
    return buf.getvalue()


def view_walkthrough() -> bytes:
    from pipeline import llm
    import os
    no_llm = llm.off() or os.environ.get("TRIC_NO_LLM") == "1"
    b = ["<h1>따라 하기 영상</h1>",
         "<p>안내의 따라 하기를 실제로 처음부터 끝까지 해 본 영상입니다. 영상 아래에서 같은 값을 담은 자료를 받아 그대로 따라 할 수 있습니다.</p>"]
    ws = walkthroughs()
    if not ws:
        b.append("<p class='note'>아직 실린 영상이 없습니다.</p>")
    for w in ws:
        vid, poster = str(w.get("video", "")), str(w.get("poster", ""))
        b.append(f"<h2>지금 예시: {E(w.get('title', w['id']))}</h2>")
        if _WALK_FILE_RE.fullmatch(vid) and (WALK_DIR / vid).is_file():
            pa = f" poster='{U('/media/' + poster)}'" if _WALK_FILE_RE.fullmatch(poster) and (WALK_DIR / poster).is_file() else ""
            b.append(f"<video class='walk' controls preload='metadata' playsinline{pa} src='{U('/media/' + vid)}'>"
                     "이 브라우저는 영상을 재생하지 못합니다.</video>")
        else:
            b.append("<p class='note'>영상 파일이 없습니다.</p>")
        ver, fver = str(w.get("version") or ""), str(w.get("files_version") or "")
        meta = " · ".join(E(str(x)) for x in (w.get("length"), None if ver else w.get("made")) if x)
        if meta:
            b.append(f"<p class='small muted'>{meta}</p>")
        if ver:  # 찍은 판 · 자료를 맞춘 판 · 지금 판(v0.12.3, D-0032)
            made = f"({E(str(w['made']))})" if w.get("made") else ""
            row = [f"영상을 찍은 판: <b>웹 v{E(ver)}</b>{made}"]
            if fver and fver != ver:
                row.append(f"따라 하기 자료를 맞춘 판: <b>v{E(fver)}</b>")
            row.append(f"지금 이 웹: <b>v{VERSION}</b>")
            b.append("<p>" + " · ".join(row) + "</p>")
        if w.get("lead"):
            b.append(f"<p>{E(w['lead'])}</p>")
        if w.get("notes"):
            b.append("<ul>" + "".join(f"<li>{E(str(x))}</li>" for x in w["notes"]) + "</ul>")
        if ver and _ver(ver) < _ver(VERSION):
            later = [c for c in (w.get("changes") or []) if isinstance(c, dict) and c.get("text")
                     and _ver(ver) < _ver(c.get("version", "")) <= _ver(VERSION)]
            b.append("<h3>찍은 뒤 달라진 것</h3>"
                     + ("<ul>" + "".join(f"<li><b>v{E(str(c['version']))}</b> {E(str(c['text']))}</li>" for c in later) + "</ul>"
                        if later else "<p>따라 하는 데 달라진 것은 없습니다.</p>")
                     + f"<p class='small'>판마다 바뀐 것은 모두 <a href='{U('/help/history')}'>판 기록</a>에 있습니다.</p>")
        elif ver:
            b.append("<p class='small muted'>지금 웹과 같은 판에서 찍었습니다.</p>")
        if w.get("guide") in HELP_DOCS and w["guide"] not in help_hidden():
            b.append(f"<p>글로 보기: <a href='{U(w['guide'])}'>{E(w.get('guide_title') or HELP_DOCS[w['guide']][0])}</a>"
                     "(차례 · 판단할 곳 · 리허설에서 나온 것)</p>")
        files = walkthrough_files(w)
        b.append("<h3>따라 하기 자료 받기</h3>")
        if files:
            name = f"tric-walkthrough-{w['id']}.zip"
            size = len(walkthrough_zip(w))
            b.append(f"<p><a class='btn' href='{U('/media/' + name)}' download>{E(name)} 받기</a> "
                     f"<span class='small muted'>글 파일 {len(files)}개 · {max(1, round(size / 1024))}KB</span></p>"
                     "<p>안내 글의 차례대로 칸마다 붙여 넣을 값입니다.</p><ul>")
            for p in files:
                first = next((x.strip() for x in p.read_text(encoding="utf-8").splitlines() if x.strip()), "")
                b.append(f"<li><code>{E(p.name)}</code> {E(first[:48] + ('…' if len(first) > 48 else ''))}</li>")
            b.append("</ul><p class='small muted'>재현 영상 파일은 넣지 않았습니다. 장면 가져오기가 자료에 적힌 주소에서 직접 받습니다.</p>")
        else:
            b.append("<p class='note'>받을 자료가 없습니다.</p>")
        b.append("<p class='note'>" + ("이 사이트는 LLM을 부르지 않아 영상에서 씬 찾기와 분석은 할 수 없습니다. 끝까지 따라 하려면 LLM을 부르는 사이트에서 관리자 키로 하세요."
                                      if no_llm else
                                      "돈이 드는 것은 영상에서 씬 찾기와 분석입니다. 누르기 전에 예상 비용이 보입니다. 노드 만들기, 돈이 드는 일의 시작, 사료 기준 쓰기는 관리자만 할 수 있습니다.")
                 + "</p>")
    return page("안내: 따라 하기 영상", "<div class='doc'>" + "".join(b) + "</div>")


# ---------- 로그인 ----------

def view_login(msg: str, nxt: str, lt: str) -> bytes:
    """크롬이 "저장할까요"를 띄우도록 값이 고정된 이름 칸(숨김)과 키 칸(password)을 둔다(결정 5). 사람이 적는 ID는 없다."""
    body = ("<div class='login'><h1>TRIC 지식그래프</h1>"
            "<p class='muted small'>받은 접근 키를 넣으세요. 세션은 로그인한 때부터 3시간이며, 지나면 다시 로그인해야 합니다.</p>"
            + (f"<p class='err'>{E(msg)}</p>" if msg else "")
            + f"<form method='post' action='{U('/login')}'>"
            f"<input type='hidden' name='lt' value='{E(lt)}'><input type='hidden' name='next' value='{E(nxt)}'>"
            "<input type='text' name='username' value='tric-kg' autocomplete='username' style='display:none' "
            "tabindex='-1' aria-hidden='true'>"
            "<label for='key'>접근 키</label>"
            "<input type='password' id='key' name='key' autocomplete='current-password' required autofocus>"
            "<button type='submit'>로그인</button></form></div>")
    return bare_page("로그인 - TRIC 지식그래프", body)


# ---------- 건의함 ----------

def status_badge(st: str) -> str:
    k = feedback.STATUSES.index(st) if st in feedback.STATUSES else 0
    return f"<span class='badge st-{k}'>{E(st)}</span>"


def page_link(p: str) -> str:
    if not p:
        return "<span class='muted'>없음</span>"
    return f"<a href='{U(p)}'>{E(urllib.parse.unquote(p))}</a>"


def view_feedback_list(qs: dict) -> bytes:
    app = _req.app
    items = sorted(app.feedback.items().values(), key=lambda x: -x["id"])
    st, by = qs.get("status", ""), qs.get("by", "")
    shown = [x for x in items if (not st or x["status"] == st) and (not by or x["by"] == by)]
    authors = sorted({x["by"] for x in items} | {session().alias})
    admins = app.admins()
    sel = lambda v, cur: " selected" if v == cur else ""  # noqa: E731
    qstr = urllib.parse.urlencode({k: v for k, v in (("status", st), ("by", by)) if v})
    mine_q = urllib.parse.urlencode({"by": session().alias})
    b = ["<h1>건의 목록</h1><p class='muted small'>로그인한 사람 누구나 적고 볼 수 있습니다. 고치는 것은 쓴 사람만 할 수 있고, "
         "고치면 옛 판이 남습니다. 상태는 관리자" + (f"({E(', '.join(admins))})" if admins else "") + "만 바꿉니다. "
         f"건의는 지우지 않으며 전체 초기화에도 남습니다. 처리한 것({E(' · '.join(feedback.DONE))})은 회색입니다.</p>",
         f"<form method='get' action='{U('/feedback')}' class='small'>상태 <select name='status'><option value=''>모두</option>"
         + "".join(f"<option{sel(k, st)}>{E(k)}</option>" for k in feedback.STATUSES)
         + "</select> 쓴 사람 <select name='by'><option value=''>모두</option>"
         + "".join(f"<option{sel(a, by)}>{E(a)}</option>" for a in authors)
         + f"</select> <button type='submit'>거르기</button> · <a href='{U('/feedback?' + mine_q)}'>"
         f"내 건의</a> · <a href='{U('/feedback.csv' + ('?' + qstr if qstr else ''))}'>CSV로 받기</a></form>",
         "<p class='small'>" + " ".join(f"{status_badge(k)}{sum(1 for x in items if x['status'] == k)}" for k in feedback.STATUSES)
         + f" · 모두 {len(items)}건" + (f" · 거른 것 {len(shown)}건" if (st or by) else "") + "</p>"]
    if not shown:
        b.append("<p class='muted'>건의 없음</p>")
    else:
        b.append("<table><tr><th>#</th><th>상태</th><th>쓴 사람</th><th>때</th><th>글</th><th>화면</th></tr>")
        for x in shown:
            fid = x["id"]
            text = x["text"] if len(x["text"]) <= 160 else x["text"][:160] + "…"
            when = x["created_at"].replace("T", " ")[:16]
            if len(x["versions"]) > 1:
                when += f"<br><span class='muted small'>고침 {len(x['versions']) - 1}번</span>"
            done = " class='done'" if x["status"] in feedback.DONE else ""   # 처리한 건의는 회색으로(D-0007의 2)
            b.append(f"<tr{done}><td><a href='{U(f'/feedback/{fid}')}'>{fid}</a></td><td>{status_badge(x['status'])}</td>"
                     f"<td>{E(x['by'])}</td><td class='small'>{when}</td>"
                     f"<td style='white-space:pre-wrap'><a href='{U(f'/feedback/{fid}')}' style='color:inherit'>{E(text)}</a></td>"
                     f"<td class='small'>{page_link(x['page'])}</td></tr>")
        b.append("</table>")
    return page("건의 목록", "".join(b))


def view_feedback_item(n: int) -> bytes | None:
    app = _req.app
    it = app.feedback.get(n)
    if it is None:
        return None
    s = session()
    mine, admin = it["by"] == s.alias, s.alias in app.admins()
    b = [f"<p class='small'><a href='{U('/feedback')}'>건의 목록</a> › #{n}</p><h1>건의 #{n} {status_badge(it['status'])}</h1>",
         "<div class='kv'>"
         f"<div>쓴 사람</div><div>{E(it['by'])}</div><div>만든 때</div><div>{E(when_text(it['created_at']))}</div>"
         f"<div>마지막으로 고친 때</div><div>{E(when_text(it['updated_at']))} (판 {len(it['versions'])})</div>"
         f"<div>화면</div><div>{page_link(it['page'])}</div></div>",
         f"<h2>지금 글</h2><div class='fbtext'>{E(it['text'])}</div>"]
    if mine:
        b.append(f"<h2>고치기</h2><form method='post' action='{U(f'/feedback/{n}/edit')}'>"
                 f"<input type='hidden' name='csrf' value='{E(s.csrf)}'>"
                 f"<textarea class='fbedit' name='text' maxlength='{feedback.MAX_TEXT}' required>{E(it['text'])}</textarea>"
                 "<p><button type='submit'>고치기</button> <span class='muted small'>옛 판은 아래에 남습니다</span></p></form>")
    if admin:
        b.append(f"<h2>상태 바꾸기</h2><form method='post' action='{U(f'/feedback/{n}/status')}'>"
                 f"<input type='hidden' name='csrf' value='{E(s.csrf)}'><select name='status'>"
                 + "".join(f"<option{' selected' if k == it['status'] else ''}>{E(k)}</option>" for k in feedback.STATUSES)
                 + "</select> <button type='submit'>바꾸기</button></form>")
    b.append(f"<h2>판 ({len(it['versions'])})</h2><table><tr><th>판</th><th>때</th><th>글</th></tr>")
    for k, v in reversed(list(enumerate(it["versions"], 1))):
        b.append(f"<tr><td>{k}</td><td class='small'>{E(when_text(v['at']))}</td>"
                 f"<td style='white-space:pre-wrap'>{E(v['text'])}</td></tr>")
    b.append("</table>")
    b.append(f"<h2>상태 기록 ({len(it['status_log'])})</h2>")
    if it["status_log"]:
        b.append("<table><tr><th>때</th><th>누가</th><th>바꾼 것</th></tr>")
        for x in reversed(it["status_log"]):
            b.append(f"<tr><td class='small'>{E(when_text(x['at']))}</td><td>{E(x['by'])}</td>"
                     f"<td>{status_badge(x['from'])} → {status_badge(x['to'])}</td></tr>")
        b.append("</table>")
    else:
        b.append(f"<p class='muted small'>처음 상태({E(feedback.STATUSES[0])}) 그대로입니다.</p>")
    return page(f"건의 #{n}", "".join(b))


def when_text(iso_: str) -> str:
    """기록의 때(2026-11-25T18:20:31+09:00)를 화면 꼴로(2026-11-25 18:20:31). 시간대는 늘 한국 시각이라 뺀다(v0.8.2)."""
    return re.sub(r"[+-]\d\d:\d\d$|Z$", "", (iso_ or "").replace("T", " "))


def view_message(title: str, msg: str, back: str = "/", more: str = "") -> bytes:
    """more: 알림 아래에 붙이는 HTML(다른 길로 가는 링크 등)."""
    return page(title, f"<h1>{E(title)}</h1><p class='err'>{E(msg)}</p>{more}<p><a href='{U(back)}'>돌아가기</a></p>")


def upload_way() -> str:
    """영상에서 씬 찾기가 되지 않는 영상을 손으로 올리는 길(v0.8.2)."""
    return (f"<p>유튜브가 아니거나 받을 수 없는 영상은 직접 캡처해 <a class='btn' href='{U('/upload')}'>올리기</a>로 올리세요. "
            "영상에서 찾아 올린 씬과 똑같이 분석합니다.</p>")


# ---------- HTTP ----------

DATA_WIPE_RE = re.compile(r"/data/(backup|reset|restore/[0-9-]{13,16}\.tar\.gz)")


class Gate:
    """읽기 · 쓰기 문(쓰는 쪽 먼저). 모든 POST가 shared, 전체 백업 · 초기화 · 되살리기가 alone으로 쥔다(v0.7.0)."""

    def __init__(self):
        self._c = threading.Condition()
        self._n = 0
        self._alone = False
        self._waiting = 0

    @contextlib.contextmanager
    def shared(self):
        with self._c:
            while self._alone or self._waiting:
                self._c.wait()
            self._n += 1
        try:
            yield
        finally:
            with self._c:
                self._n -= 1
                self._c.notify_all()

    @contextlib.contextmanager
    def alone(self):
        with self._c:
            self._waiting += 1
            while self._alone or self._n:
                self._c.wait()
            self._waiting -= 1
            self._alone = True
        try:
            yield
        finally:
            with self._c:
                self._alone = False
                self._c.notify_all()


class AppState:
    """서버 하나의 상태: 키 저장소 · 세션 · 건의함. 시험은 var_dir · admins · clock · fail_delay를 바꿔 끼운다."""

    def __init__(self, var_dir: Path | str | None = None, admins: list[str] | None = None,
                 clock=time.time, fail_delay: float = auth.FAIL_DELAY, inputs_roots: dict | None = None,
                 jobs_runner=None, jobs_autostart: bool = True, approvers: list[str] | None = None,
                 data_root: Path | str | None = None, open_as: str | None = None):
        self.var = Path(var_dir) if var_dir else auth.var_dir()
        # 열린 사이트(견본, v0.8.4, D-0014): config [server] open_as가 있으면 키 없이 들어온 사람마다 그 이름의 손님 세션.
        # 손님은 키로 로그인한 보통 사람과 같다(관리자 · 사료 기준 승인자는 config가 정함). 뜰 때 한 번 읽는다
        oa = config()["server"].get("open_as", "") if open_as is None else open_as
        self.open_as = auth.check_alias(str(oa)) if str(oa or "").strip() else ""
        self.root = Path(data_root) if data_root else ROOT   # 백업 · 초기화가 다루는 자리(v0.7.0). 시험은 임시 폴더
        self.clock = clock
        self.keys = auth.KeyStore(auth.keys_file(self.var))
        self.auth = auth.Auth(self.keys, clock=clock, fail_delay=fail_delay)
        self.feedback = feedback.Store(self.var / "feedback" / "events.jsonl", clock=clock)
        self._admins = admins
        self.inputs = inputs.Inputs(self.var, clock=clock, **(inputs_roots or {}))
        self.changes = changes.Changes(self.var, clock=clock)
        self.reviews = reviews.Reviews(self.var / "reviews" / "events.jsonl", clock=clock)
        self.claims = claims.Claims(self.var, clock=clock)
        self.rebuild_lock = threading.Lock()
        self.gate = Gate()   # v0.7.0: POST의 문(전체 백업 · 초기화 · 되살리기는 혼자)
        self.fetched: dict[str, tuple[float, dict]] = {}  # 사람이 붙이려고 서버가 방금 열어 본 AKS 레코드(잠깐 기억)
        self.scout = scout.Store(self.var, clock=clock)   # 영상에서 씬 찾기(결정 45)
        self.scout_lock = threading.Lock()                # 살펴보기(유튜브에 묻기)는 한 번에 하나
        self.jobs = jobs.Jobs(self.var, clock=clock, runner=jobs_runner, autostart=jobs_autostart,
                              on_done=self._job_done)
        self.exemplars = exemplar.Store(self.inputs.uploads, self.var, clock=clock)   # 모범 예시(v0.5.0)
        self._approvers = approvers

    # ----- 전체 초기화 · 되살리기(v0.7.0, D-0007): 작업 일꾼 · 올리기 · 모범 예시 · 판정 반영을 잠근 채 -----

    def _locked(self, fn, wipe: bool = True):
        """작업이 돌지 않을 때만 fn(backup 모듈)을 부른다. 부르는 쪽(POST)은 문(gate)을 혼자 쥐고 있다(그 밖의 POST가 기다림).
        작업 일꾼은 jobs.lock을 잠깐 쥐어 멈춤 깃발만 세운다(압축하는 동안 화면이 멈추지 않게). 판정 반영 · 사료 기준 · 올리기 ·
        바뀐 기록의 잠금도 쥔다(문 밖에서 도는 일꾼의 작업 끝 기록 등). wipe면 끝난 뒤(실패해도) 서버가 들고 있는 것을 다시 읽고
        모든 세션의 CSRF 토큰을 새로 짓는다(번호를 1부터 다시 쓰므로, 열어 둔 옛 화면의 폼이 새 것을 지우거나 승인하지 않게)."""
        from pipeline import backup
        with self.jobs.lock:
            if any(j["state"] == "도는 중" for j in self.jobs._jobs.values()):
                raise backup.BackupError("지금 진행 중인 작업이 있습니다. 그 작업이 끝난 뒤에 하세요(보통 몇 초에서 몇 분).", 409)
            self.jobs.paused = True
        try:
            with self.rebuild_lock, self.exemplars.lock, self.inputs.lock, self.changes.lock:
                try:
                    return fn(backup)
                finally:
                    if wipe:
                        with self.jobs.lock:
                            self.jobs.reload()
                        self.fetched.clear()
                        self.inputs._sha.clear()
                        self.reviews._cache = None
                        self.claims._cache = None
                        self.auth.new_csrf()
        finally:
            self.jobs.paused = False
            self.jobs.wake.set()

    def snapshot(self, by: str, why: str = "") -> dict:
        """전체 백업 하나(도는 작업이 없을 때, 쓰는 중인 파일이 섞이지 않게 잠근 채)."""
        return self._locked(lambda B: B.make(by, why, self.root, self.var, VERSION, self.clock), wipe=False)

    def reset(self, by: str) -> tuple[dict, int]:
        """전체 초기화: 백업 → 비우기 → 빈 그래프 만들기(5단계). 돌려주는 것은 (백업 줄, 작업 번호)."""
        row = self._locked(lambda B: B.reset(by, self.root, self.var, VERSION, self.clock))
        n = self.jobs.submit("초기화 뒤 빈 그래프 만들기", [["stage", "5"]], by, [], None, True, True)
        self.changes.add(by, "전체 초기화", "", f"백업 {row['file']} · " + " · ".join(f"{k} {v}" for k, v in row["counts"].items()),
                         job=n)
        return row, n

    def restore(self, name: str, by: str) -> tuple[dict, dict, int]:
        """백업 되살리기: 지금 것을 백업 → 비우기 → 풀기 → 그래프 다시 짓기. 돌려주는 것은 (되살린 줄, 그 전 백업 줄, 작업 번호)."""
        src, before = self._locked(lambda B: B.restore(name, by, self.root, self.var, VERSION, self.clock))
        n = self.jobs.submit(f"백업 {name} 되살린 뒤 그래프 다시 만들기", [["stage", "5"]], by, [], None, True, True)
        self.changes.add(by, "백업 되살림", "", f"{name}({src.get('at', '')[:16].replace('T', ' ')} 백업) · 그 전 것은 백업 {before['file']}",
                         job=n)
        return src, before, n

    def _job_done(self, j: dict | None) -> None:
        # 판정 반영 작업이 잘 끝난 것은 바뀐 기록에 남기지 않는다(판정마다 줄이 둘씩 쌓이지 않게. 판정 줄은 따로 있다)
        if j and not (j.get("title") in Handler.REBUILD_TITLES and j.get("state") == "끝"):
            usd = j.get("actual_usd")
            self.changes.add(j["by"], f"작업 {j['state']}", ",".join(j.get("inputs", [])[:3]) if len(j.get("inputs", [])) == 1 else "",
                             f"{j['title']}" + (f" · 실제 {usd:.3f}달러" if usd else "") + (f" · {j['note']}" if j.get("note") else ""),
                             job=j["id"])

    def approvers(self) -> list[str]:
        """사료 기준을 승인 · 거부하는 사람: config.toml [server] exemplar_approvers(기본 빈 목록 = 아무도 못 함). 요청마다 읽는다."""
        if self._approvers is not None:
            return list(self._approvers)
        a = config()["server"].get("exemplar_approvers", [])
        return [str(x) for x in a] if isinstance(a, list) else []

    def admins(self) -> list[str]:
        """건의의 상태를 바꾸는 사람: config.toml [server] admins(기본 빈 목록). 요청마다 읽는다."""
        if self._admins is not None:
            return list(self._admins)
        a = config()["server"].get("admins", [])
        return [str(x) for x in a] if isinstance(a, list) else []


class Handler(BaseHTTPRequestHandler):
    server_version = "tric-kg"
    timeout = 60  # 본문을 덜 보내고 멈춘 연결이 스레드를 붙잡지 않게(받기 한 번에 60초)

    def log_message(self, fmt, *args):
        # 키는 본문(POST)으로만 받지만, 누가 주소에 붙여 와도 로그에는 남기지 않는다
        # 요청줄의 제어 글자는 표준 라이브러리처럼 \x.. 꼴로 바꾸고, 주소에 실린 CSRF 토큰(올리기)도 가린다
        table = getattr(self, "_control_char_table", None)
        msg = (fmt % args).translate(table) if table else (fmt % args)
        msg = re.sub(r"(csrf=)[^&\s\"]+", r"\1***", auth.KEY_RE.sub("tric_***", msg))
        sys.stderr.write("%s %s\n" % (self.log_date_time_string(), msg))

    def _note(self, msg: str) -> None:
        sys.stderr.write(f"{self.log_date_time_string()} {msg}\n")

    # ----- 요청 하나의 자리 -----

    def _begin(self) -> None:
        app: AppState = self.server.app
        ip = self.client_address[0]
        u = urllib.parse.urlsplit(self.path)
        _req.app = app
        _req.prefix = request_prefix(self.headers.get("X-Forwarded-Prefix"), ip)
        _req.https = ip in LOOPBACK and (self.headers.get("X-Forwarded-Proto") or "").strip().lower() == "https"
        _req.cookies = parse_cookies(self.headers.get("Cookie"))
        sid = _req.cookies.get(SID_COOKIE, "")
        _req.session = app.auth.get(sid)
        _req.stale = bool(sid) and _req.session is None  # 쿠키는 있는데 세션이 끝났다(3시간 · 서버 재시작 · 키 폐기)
        path = urllib.parse.unquote(u.path)
        m = SIDE_RE.match(path)  # 쪽 앞머리(/reg · /work · /qa · /kg)를 떼어 둔다. 없으면(옛 주소) 그 화면의 주인 쪽으로 연다
        _req.side_root = False
        if m:
            _req.side, path = m.group(1), path[m.end():] or "/"
            _req.side_root = path in ("/", "/index.html")
        _req.path = path
        if not m:
            o = owner(path)
            # RDF 이름(http://<바탕>/id/<id>)을 열고 들어온 노드 화면은 함께 쓰는 화면이지만 결과 쪽의 메뉴로 연다(v0.9.1, 메뉴 없는 막다른 쪽 대신)
            _req.side = o or ("kg" if o == "" and path.startswith("/id/") else None)
        _req.query = {k: v[0] for k, v in urllib.parse.parse_qs(u.query, keep_blank_values=True).items()}
        _req.page = (u.path + (f"?{u.query}" if u.query else "")) if self.command == "GET" else ""
        _req.new_cookie = None
        if _req.session is None and app.open_as and not path.startswith("/static/") and path != "/favicon.ico":
            # 열린 사이트(v0.8.4): 키 없이 들어온 사람에게 손님 세션. 쿠키는 이 답에 싣는다(넘겨 보내지 않음: 쿠키를 들지 않는
            # 손님이 넘김을 돌지 않게). 끝났거나 서버가 다시 뜬 세션도 조용히 새로 받는다
            _req.session = app.auth.guest(app.open_as)
            _req.stale = False
            _req.new_cookie = self._cookie(SID_COOKIE, _req.session.sid)

    @staticmethod
    def _end() -> None:
        _req.__dict__.clear()

    # ----- 답 -----

    def _send(self, code: int, body: bytes, ctype: str = "text/html; charset=utf-8", cookie: str | None = None,
              location: str | None = None, cache: str = "no-store", extra: dict[str, str] | None = None):
        """프록시가 아래로 돌려주는 머리는 상태 · Content-Type · Set-Cookie · Location · Cache-Control뿐이다.
        Set-Cookie는 답 하나에 하나만 낸다(래퍼가 여럿을 하나로 합치거나 버려도 깨지지 않게). 따로 준 쿠키가 없으면 이 요청에서
        새로 준 손님 세션의 쿠키(열린 사이트, v0.8.4)."""
        if cookie is None:
            cookie = getattr(_req, "new_cookie", None)
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache)
        if cookie:
            self.send_header("Set-Cookie", cookie)
        if location:
            self.send_header("Location", location)
        for k, v in (extra or {}).items():   # v0.12.1: 구간 요청의 Accept-Ranges · Content-Range(래퍼가 이 둘도 넘긴다)
            self.send_header(k, v)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, code: int, obj) -> None:
        self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

    def _redirect(self, path: str, cookie: str | None = None) -> None:
        self._send(303, b"", "text/plain; charset=utf-8", cookie=cookie, location=loc(path))

    def _cookie(self, name: str, value: str, delete: bool = False) -> str:
        """세션 쿠키(Max-Age · Expires 없음). 지울 때만 Max-Age=0."""
        parts = [f"{name}={value}", f"Path={prefix() or '/'}", "HttpOnly", "SameSite=Strict"]
        if _req.https:
            parts.append("Secure")
        if delete:
            parts.append("Max-Age=0")
        return "; ".join(parts)

    def _file(self, p: Path, cache: str = "private, max-age=600"):
        ctype = mimetypes.guess_type(p.name)[0] or "application/octet-stream"
        if p.suffix.lower() == ".webp":
            ctype = "image/webp"
        if p.suffix.lower() == ".ttl":   # 한국어 이름(ekc:의례 등)이 깨지지 않게 글자 꼴을 밝힌다(v0.10.0)
            ctype = "text/turtle; charset=utf-8"
        self._send(200, p.read_bytes(), ctype, cache=cache)

    def _ranged(self, p: Path, ctype: str, cache: str = "private, max-age=600"):
        """영상 · 그림을 구간 요청(Range: bytes=a-b 하나)대로 206으로, 없으면 통째 200으로. 사파리 · 아이폰은 206이 없으면 영상을
        재생하지 않고, 다른 브라우저도 넘기기에 쓴다(v0.12.1). 여러 구간은 받지 않고 통째로 준다."""
        size = p.stat().st_size
        m = re.fullmatch(r"bytes=(\d*)-(\d*)", (self.headers.get("Range") or "").strip())
        if not m or (m.group(1) == "" and m.group(2) == ""):
            return self._send(200, p.read_bytes(), ctype, cache=cache, extra={"Accept-Ranges": "bytes"})
        if m.group(1) == "":   # 끝에서 n바이트
            start, end = max(0, size - int(m.group(2))), size - 1
        else:
            start = int(m.group(1))
            end = min(int(m.group(2)), size - 1) if m.group(2) else size - 1
        if start >= size or start > end:
            return self._send(416, b"", "text/plain; charset=utf-8", cache="no-store",
                              extra={"Accept-Ranges": "bytes", "Content-Range": f"bytes */{size}"})
        with p.open("rb") as f:
            f.seek(start)
            body = f.read(end - start + 1)
        return self._send(206, body, ctype, cache=cache,
                          extra={"Accept-Ranges": "bytes", "Content-Range": f"bytes {start}-{end}/{size}"})

    def _media(self, name: str):
        """안내 > 따라 하기 영상의 파일(v0.12.1): 영상 · 표지(server/따라하기/)와 자료 zip(받을 때 묶음)."""
        m = _WALK_ZIP_RE.fullmatch(name)
        if m:
            w = next((x for x in walkthroughs() if x["id"] == m.group(1)), None)
            if w is None or not walkthrough_files(w):
                return self._notfound()
            return self._send(200, walkthrough_zip(w), "application/zip", cache="private, max-age=600")
        p = WALK_DIR / name
        if not _WALK_FILE_RE.fullmatch(name) or not p.is_file():
            return self._notfound()
        ctype = {"mp4": "video/mp4", "jpg": "image/jpeg", "webp": "image/webp"}[name.rsplit(".", 1)[1]]
        return self._ranged(p, ctype)

    def _notfound(self):
        self._send(404, page("없음", f"<h1>찾는 화면이 없습니다</h1><p><a href='{U('/')}'>홈으로</a></p>"))

    def _need_login(self):
        if _req.path.startswith("/api/") or _req.query.get("ajax"):  # 건의 상자 · 연장의 fetch(주소에 ajax=1)도 JSON으로
            return self._json(401, {"error": "로그인이 필요합니다(세션은 로그인한 때부터 3시간)", "login": url("/login")})
        q = {}
        if self.command == "GET" and _req.page != "/":
            q["next"] = _req.page
        if _req.stale:
            q["end"] = "1"
        return self._redirect("/login" + ("?" + urllib.parse.urlencode(q) if q else ""))

    def _error(self, e: Exception):
        import traceback
        traceback.print_exc()  # 예외 글(서버 안의 경로가 들 수 있음)은 로그에만
        when = time.strftime("%Y-%m-%d %H:%M:%S")
        return self._send(500, page("오류", f"<h1>서버 오류</h1><p>처리하지 못했습니다({E(when)}, {E(type(e).__name__)}). "
                                           "되풀이되면 이 시각과 화면 주소를 건의에 적어 주세요.</p>"))

    @staticmethod
    def _bad_path(path: str) -> bool:
        """NUL이 있거나 조각 하나가 너무 긴 경로(파일 이름 한도를 넘어 OSError가 나기 전에 404로)."""
        return "\x00" in path or any(len(x.encode("utf-8")) > 200 for x in path.split("/"))

    # ----- GET -----

    def do_GET(self):
        self._begin()
        try:
            return self._get()
        except Exception as e:  # noqa: BLE001
            return self._error(e)
        finally:
            self._end()

    def _get(self):
        path = _req.path
        if self._bad_path(path):
            return self._notfound()
        if path == "/login":
            return self._login_page()
        if path.startswith("/static/"):
            name = path[len("/static/"):]
            p = STATIC / name
            if re.fullmatch(r"[A-Za-z0-9_-]+\.(js|css|png|svg|ico|webp)", name) and p.is_file():
                return self._file(p, cache="no-cache")
            return self._send(404, b"", "text/plain; charset=utf-8")
        if path == "/favicon.ico":
            return self._send(404, b"", "text/plain; charset=utf-8", cache="max-age=86400")
        if session() is None:
            return self._need_login()
        if path.startswith("/media/"):   # v0.12.1: 따라 하기 영상의 파일(로그인한 사람만, 견본은 손님 세션)
            return self._media(path[len("/media/"):])
        if _req.side_root:  # 쪽의 첫 화면은 그 쪽의 첫 탭
            return self._redirect(TABS[_req.side][0][0])
        o = owner(path)
        if o and _req.side and o != _req.side:  # 다른 쪽 주인 화면을 이 쪽 앞머리로 열었다: 주인 쪽 주소로(화면 안의 링크는 없음)
            q = urllib.parse.urlsplit(self.path).query
            return self._redirect(path + ("?" + q if q else ""))
        u = urllib.parse.urlsplit(self.path)
        r = XUI.get(self, path)   # v0.5.0: 모범 예시 · 승인 · 비교 · 장소 · 의례 · 노드 만들기
        if r is not None:
            return r
        for mod in (IUI, RUI, DUI, GUI):    # v0.6.0: 노드에 그림 · 맞는 노드로 바꾸기, v0.7.0: 데이터(백업 · 초기화 · 골라 지우기), v0.7.3: 시각화
            r = mod.get(self, path)
            if r is not None:
                return r
        if path in ("/", "/index.html"):
            return self._send(200, view_home())
        if path == "/graph":
            return self._send(200, view_graph())
        if path == "/review":
            return self._send(200, view_review())
        if path == "/status":
            return self._send(200, view_status())
        if path == "/checks":
            return self._send(200, view_checks())
        if path == "/help/video":
            return self._send(200, view_walkthrough())
        if path in HELP_DOCS:
            return self._send(200, view_help(path))
        if path == "/download":
            return self._send(200, view_download())
        if re.fullmatch(r"/download/tric-kg_[0-9-]{6,20}\.zip", path):  # 파일 이름은 주소의 끝 조각에서 나온다(프록시가 Content-Disposition을 넘기지 않음)
            p = package_file()
            return self._send(200, p.read_bytes(), "application/zip") if p else self._notfound()
        m = re.fullmatch(r"/download/tric-kg_([A-Z]\d-\d{2}(?:-\d{1,2})?)\.zip", path)   # 장면 하나의 덩어리(v0.8.3)
        if m:
            from pipeline import package
            got = package.scene_zip(m.group(1))
            return self._send(200, got[1], "application/zip") if got else self._notfound()
        if path == "/inputs/evidence":
            return self._send(200, view_inputs_evidence())
        if path == "/inputs/all":
            return self._send(200, view_inputs_all())
        if path == "/sparql":
            return self._send(200, view_sparql(_req.query.get("node", "")))
        if path == "/proposals":
            return self._send(200, view_proposals())
        m = re.fullmatch(r"/proposals/([A-Za-z0-9-]+)", path)
        if m:
            r = view_proposal(m.group(1))
            return self._send(200, r) if r else self._notfound()
        if path == "/review/evidence":
            return self._send(200, view_evidence_list())
        m = re.fullmatch(r"/review/evidence/([A-Za-z0-9-]+)", path)
        if m:
            r = view_evidence_node(m.group(1))
            return self._send(200, r) if r else self._notfound()
        if path == "/inputs":
            return self._send(200, view_inputs())
        if path == "/upload":
            return self._send(200, view_upload())
        if path == "/scout":
            return self._send(200, view_scout())
        m = re.fullmatch(r"/scout/(\d{1,6})", path)
        if m:
            r = view_scout_one(int(m.group(1)))
            return self._send(200, r) if r else self._notfound()
        m = re.fullmatch(r"/scout/(\d{1,6})/llm", path)
        if m:
            r = view_scout_llm(int(m.group(1)))
            return self._send(200, r) if r else self._notfound()
        m = re.fullmatch(r"/scout/(\d{1,6})/img/((?:frames|coarse|fine/C\d\d)/[A-Za-z0-9_]+\.jpg)", path)
        if m:  # 찾기의 프레임 · 묶음 그림
            base = _req.app.scout.dir(int(m.group(1))).resolve()
            p = (base / m.group(2)).resolve()
            return self._file(p) if p.is_relative_to(base) and p.is_file() else self._notfound()
        if path == "/jobs":
            return self._send(200, view_jobs())
        if path == "/changes":
            return self._send(200, view_changes())
        if path == "/reviews":
            return self._send(200, view_reviews())
        if path == "/cost":
            return self._send(200, view_cost())
        m = re.fullmatch(r"/input/(M1-\d{2,4})(?:/.*)?", path)
        if m:  # 모범 예시는 자료가 아니다(옛 주소는 모범 예시 화면으로)
            return self._redirect("/exemplar/" + m.group(1))
        m = re.fullmatch(r"/input/([A-Za-z0-9-]+)", path)
        if m:
            r = view_input(m.group(1))
            return self._send(200, r) if r else self._notfound()
        m = re.fullmatch(r"/input/([A-Za-z0-9-]+)/delete", path)
        if m:
            r = view_delete(m.group(1))
            return self._send(200, r) if r else self._notfound()
        m = re.fullmatch(r"/input/([A-Za-z0-9-]+)/llm", path)
        if m:
            r = view_llm(m.group(1))
            return self._send(200, r) if r else self._notfound()
        m = re.fullmatch(r"/job/(\d{1,6})", path)
        if m:
            r = view_job(int(m.group(1)))
            return self._send(200, r) if r else self._notfound()
        m = re.fullmatch(r"/src/([A-Za-z0-9-]+)/(images/[A-Za-z0-9_.-]+)", path)
        if m:  # 원본 입력 폴더의 이미지(입력 화면)
            src = _req.app.inputs.source(m.group(1))
            p = (src / m.group(2)).resolve() if src else None
            if p and p.is_relative_to(src.resolve()) and p.is_file() and p.suffix.lower() in IMG_EXT:
                return self._file(p)
            return self._notfound()
        if path == "/search":
            return self._send(200, view_search(_req.query))
        if path == "/schema":
            return self._send(200, view_schema())
        if path in ("/vocab", "/id", "/id/"):
            return self._redirect("/schema")
        m = re.fullmatch(r"/schema/(\d{1,4})", path)
        if m:
            n = int(m.group(1))
            sc = SCHEMA.load() if n == SCHEMA.version() else read_json(SCHEMA.VERSIONS / f"{n}.json")
            return self._send(200, view_schema(sc)) if sc else self._notfound()
        if path == "/feedback":
            return self._send(200, view_feedback_list(_req.query))
        if path == "/feedback.csv":
            st, by = _req.query.get("status", ""), _req.query.get("by", "")
            items = sorted(_req.app.feedback.items().values(), key=lambda x: x["id"])
            items = [x for x in items if (not st or x["status"] == st) and (not by or x["by"] == by)]
            return self._send(200, feedback.to_csv(items, url), "text/csv; charset=utf-8")
        m = re.fullmatch(r"/feedback/(\d{1,6})", path)
        if m:
            r = view_feedback_item(int(m.group(1)))
            return self._send(200, r) if r else self._notfound()
        if path == "/api/sparql":
            q = urllib.parse.parse_qs(u.query).get("query", [""])[0]
            return self._json(200, sparql.run(q))
        if path == "/api/nodes":
            return self._json(200, list(all_nodes().values()))
        m = re.fullmatch(r"/api/job/(\d{1,7})", path)
        if m:  # 화면의 스스로 새로 고치기가 묻는 작업 상태(v0.8.2)
            return self._json(200, {"sig": job_sig(int(m.group(1)))})
        if path == "/api/edges":
            return self._json(200, all_edges())
        m = re.fullmatch(r"/input/([A-Za-z0-9-]+)/item/(\d{1,5})", path)
        if m:
            r = view_item(m.group(1), int(m.group(2)))
            return self._send(200, r) if r else self._notfound()
        m = re.fullmatch(r"/id/st/([A-Za-z0-9-]+)/([A-Za-z]+_[A-Za-z]+)/([A-Za-z0-9-]+)(?:/[A-Za-z0-9-]{1,80}){0,2}", path)
        if m:  # 관계 하나(tric:Statement)의 주소: depicts면 그 검수 단위, 아니면 시작 노드의 화면(모범 예시 줄의 꼬리는 출처 · 신분 · 역할)
            src, rel, tgt = m.groups()
            iid = scene_index().get(src)
            k = item_number(iid, tgt) if iid and rel == "ekc_depicts" else None
            return self._redirect(f"/input/{iid}/item/{k}" if k else ("/input/" + iid if iid else "/id/" + src))
        m = re.fullmatch(r"/id/([A-Za-z0-9-]+)", path)
        if m:
            nid = m.group(1)
            iid = scene_index().get(nid)
            if iid and _req.side not in (None, "work"):
                return self._send(200, page(nid, f"<h1>장면 {E(nid)}</h1><p>이 장면({E(iid)})의 화면은 장면 작업 메뉴에 있습니다. "
                                               + cross_note("work", f"장면 목록의 {E(iid)}") + "</p>"))
            if iid:
                return self._redirect("/input/" + iid)
            r = view_node(nid)
            return self._send(200, r) if r else self._notfound()
        m = re.fullmatch(r"/img/([A-Za-z0-9-]+)/(input/images/[^/]+)", path)
        if m:
            p = (DATA / m.group(1) / m.group(2)).resolve()
            if p.is_relative_to(DATA.resolve()) and p.exists() and p.suffix.lower() in IMG_EXT:
                return self._file(p)
            return self._notfound()
        if path.startswith("/files/"):
            r = view_files(path[len("/files/"):])
            if r is None:
                return self._notfound()
            kind, val = r
            return self._file(val) if kind == "file" else self._send(200, val)
        if path.startswith("/raw/"):
            p = safe_path(path[len("/raw/"):])
            if p is None or not p.is_file() or p.suffix not in SAFE_EXT:
                return self._notfound()
            ctype = {".json": "application/json", ".csv": "text/csv"}.get(p.suffix, "text/plain")
            return self._send(200, p.read_bytes(), ctype + "; charset=utf-8")
        return self._notfound()

    def _login_page(self):
        nxt = safe_next(_req.query.get("next", "/"))
        if session() is not None and not session().guest:   # 손님(열린 사이트)은 키로 로그인할 수 있다
            return self._redirect(nxt)
        lt, cookie = _req.cookies.get(LOGIN_COOKIE, ""), None
        if not re.fullmatch(r"[A-Za-z0-9_-]{20,100}", lt):
            lt = secrets.token_urlsafe(24)
            cookie = self._cookie(LOGIN_COOKIE, lt)
        msg = "세션이 끝났습니다. 다시 로그인하세요." if _req.query.get("end") else ""
        return self._send(200, view_login(msg, nxt, lt), cookie=cookie)

    # ----- POST -----

    def do_POST(self):
        self._begin()
        try:
            # 전체 백업 · 초기화 · 되살리기는 혼자, 그 밖의 POST는 함께(v0.7.0 감사 1): 기다린 POST가 비운 뒤의 세계에 옛 확인으로 쓰지 않게
            alone = bool(DATA_WIPE_RE.fullmatch(_req.path))
            with (_req.app.gate.alone() if alone else _req.app.gate.shared()):
                return self._post()
        except Exception as e:  # noqa: BLE001
            return self._error(e)
        finally:
            self._end()

    def _post(self):
        path = _req.path
        if self._bad_path(path):
            return self._notfound()
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = -1
        up = re.fullmatch(r"/api/upload/([A-Za-z0-9_-]{16,40})/file", path)
        # 마침(finish)은 E4 글 본문(9만 자까지)이 URL 인코딩되어 오므로(한글 한 자 9바이트쯤) 더 받는다
        fin = re.fullmatch(r"/api/upload/([A-Za-z0-9_-]{16,40})/finish", path)
        # 모범 예시 쓰기 · 고치기는 사료 인용이 길다(한글 한 자가 URL 인코딩으로 9바이트쯤): 글 본문과 같게 받는다
        long_form = re.fullmatch(r"/exemplars/new|/exemplar/M1-\d{2,4}/edit", path)
        limit = inputs.MAX_FILE if up else (1_000_000 if fin or long_form else MAX_BODY)
        if n < 0 or n > limit:
            if up or fin or path.startswith("/api/"):
                return self._json(413, {"error": f"본문은 {limit // 1000}KB까지"})
            # 화면의 폼: 뒤로 가기로 돌아가면 적은 글이 브라우저에 남는다고 알린다(JSON 한 줄로 글을 잃은 듯 보이지 않게)
            return self._send(413, view_message("저장하지 않음", f"보낸 글이 너무 깁니다({limit // 1000}KB까지). 브라우저의 뒤로 가기로 "
                                                "돌아가면 적은 글이 남아 있습니다. 긴 인용을 줄이거나 나눠 적으세요.", "/"))
        if path != "/login" and session() is None:  # 로그인하지 않은 요청의 본문은 읽지 않는다(올리기는 8 MiB까지라)
            return self._need_login()
        if up:
            if not _req.app.auth.csrf_ok(session(), _req.query.get("csrf", "")):
                return self._json(403, {"error": "화면이 오래됐습니다. 새로 고친 뒤 다시 하세요."})
            return self._upload_file(up.group(1), self.rfile.read(n) if n else b"")
        raw = self.rfile.read(n).decode("utf-8", errors="replace") if n else ""
        _req.raw_body = raw
        form = parse_body(raw, self.headers.get("Content-Type") or "")
        if path == "/login":
            return self._login(form)
        s = session()
        if s is None:
            return self._need_login()
        if not _req.app.auth.csrf_ok(s, form.get("csrf", "")):
            msg = "화면이 오래됐습니다. 새로 고친 뒤 다시 하세요."
            if path.startswith("/api/") or form.get("ajax") or _req.query.get("ajax"):
                return self._json(403, {"error": msg})
            return self._send(403, view_message("거절", msg))
        if any(auth.KEY_RE.search(v or "") for k, v in form.items() if k != "csrf"):
            # 실수로 붙여 넣은 접근 키가 건의 · 메모 · 칸에 들어가 모두에게 보이고 기록에 영영 남지 않게
            msg = "접근 키로 보이는 글(tric_…)이 들어 있어 받지 않았습니다. 그 글을 지우고 다시 보내세요. 키를 남에게 보였으면 관리자에게 새 키를 받으세요."
            if path.startswith("/api/") or form.get("ajax") or _req.query.get("ajax"):
                return self._json(400, {"error": msg})
            return self._send(400, view_message("받지 않음", msg))
        if path == "/logout":
            _req.app.auth.logout(s.sid)
            if not s.guest:
                self._note(f"로그아웃: {s.alias}")
            # 열린 사이트(v0.8.4)는 첫 화면으로(다음 요청에 손님 세션을 받는다)
            return self._redirect("/" if _req.app.open_as else "/login", cookie=self._cookie(SID_COOKIE, "", delete=True))
        if path == "/api/sparql":
            q = form.get("query", "")
            if len(q) > 50_000:
                return self._json(413, {"error": "질의가 너무 깁니다"})
            return self._json(200, sparql.run(q))
        why = lock_why(path, s)   # v0.9.2(D-0018): 견본에서 잠근 끝난 예시는 손님이 바꾸지 않는다
        if why:
            if path.startswith("/api/") or form.get("ajax") or _req.query.get("ajax"):
                return self._json(403, {"error": why})
            # 돌아갈 곳: 폼이 준 back, 없으면 그 동작의 화면(…/item/3/judge -> …/item/3)
            back = form.get("back") or re.sub(r"/[a-z-]+$", "", path)
            return self._send(403, view_message("잠김", why, safe_next(back)))
        r = self._post_work(path, form, s)
        if r is not False:
            return r
        if path == "/session/extend":  # 세션 연장(D-0012): 지금부터 3시간
            left = _req.app.auth.extend(s)
            self._note(f"세션 연장: {s.alias}")
            if form.get("ajax"):
                return self._json(200, {"left": left, "end": auth.iso(s.expires)[11:16]})
            s.flash = ("세션을 늘렸습니다(지금부터 3시간)", None)
            return self._redirect(safe_next(form.get("back", "/")))
        store = _req.app.feedback
        if path == "/feedback":
            back = feedback.clean_page(form.get("page", ""))
            try:
                k = store.create(s.alias, form.get("text", ""), back)
            except feedback.FeedbackError as e:
                if form.get("ajax"):
                    return self._json(e.code, {"error": e.msg})
                return self._send(e.code, view_message("건의", e.msg, back or "/feedback"))
            if form.get("ajax"):  # 건의 상자(fetch): 화면을 떠나지 않는다
                return self._json(200, {"id": k, "url": url(f"/feedback/{k}")})
            s.flash = (f"건의를 받았습니다(#{k})", f"/feedback/{k}")
            return self._redirect(back or f"/feedback/{k}")
        m = re.fullmatch(r"/feedback/(\d{1,6})/(edit|status)", path)
        if m:
            k, what = int(m.group(1)), m.group(2)
            try:
                if what == "edit":
                    v = store.edit(k, s.alias, form.get("text", ""))
                    s.flash = (f"고쳤습니다(판 {v})", None)
                else:
                    store.set_status(k, s.alias, form.get("status", ""), _req.app.admins())
                    s.flash = (f"상태를 바꿨습니다: {form.get('status', '')}", None)
            except feedback.FeedbackError as e:
                return self._send(e.code, view_message(f"건의 #{k}", e.msg, f"/feedback/{k}" if e.code != 404 else "/feedback"))
            return self._redirect(f"/feedback/{k}")
        return self._notfound()

    # ----- 올리기 · 입력 · 작업 -----

    def _upload_file(self, token: str, data: bytes):
        s = session()
        if s is None:
            return self._need_login()
        if not _req.app.auth.csrf_ok(s, _req.query.get("csrf", "")):
            return self._json(403, {"error": "화면이 오래됐습니다. 새로 고친 뒤 다시 하세요."})
        try:
            r = _req.app.inputs.add_file(token, s.alias, _req.query.get("name", ""), data)
        except inputs.InputError as e:
            return self._json(e.code, {"error": e.msg})
        return self._json(200, r)

    def _submit_run(self, s, x: dict, title: str, commands: list[list[str]], no_llm: bool, est: dict | None):
        app = _req.app
        approved = no_llm or can_start_llm(s.alias) or (est is not None and est["calls_max"] == 0)
        n = app.jobs.submit(title, commands, s.alias, [x["id"]] if x else [], est, no_llm, approved)
        s.flash = (f"{josa(f'작업 {n}', '을/를')} 넣었습니다" + ("" if approved else "(관리자가 시작합니다)")
                   + (f" · 예상 비용 {cost_text(est)}" if est and not no_llm else ""), f"/job/{n}")
        return n

    REBUILD_TITLE = "판정 반영"
    REBUILD_TITLES = (REBUILD_TITLE, NM.OLD_REBUILD_TITLE)   # 옛 이름으로 들어간 작업도 같은 작업으로 알아본다(B-0038 2번)

    def _queue_rebuild(self, s) -> int:
        """판정을 그래프 파일에 넣는 돈 없는 작업. 아직 시작하지 않은 같은 작업이 있으면 그것을 쓴다(연달아 판정해도 하나로 모임)."""
        app = _req.app
        with app.rebuild_lock:
            for j in app.jobs.all():
                if j["title"] in self.REBUILD_TITLES and j["state"] == "기다림":
                    return j["id"]
            return app.jobs.submit(self.REBUILD_TITLE, [["stage", "5"]], s.alias, [], None, True, True)

    def _post_review(self, iid: str, k: int, what: str, form: dict, s):
        """검수 판정(judge: 판정 값 + 함께 고른 근거) · 근거만 고르기/지우기(evidence). 로그인한 누구나.
        번호보다 끝 노드(target)를 믿는다(화면을 연 뒤 다시 돌려 번호가 바뀌었을 수 있다)."""
        app = _req.app
        c = load_cut(iid)
        if c is None or not c["nodes"] or not is_current(c):
            return self._notfound()
        items = depicts_items(c)
        tgt = form.get("target", "")
        k = next((i for i, x in enumerate(items, 1) if x["target"] == tgt), 0)
        if not k:
            return self._send(409, view_message("저장하지 않음", "이 검수 항목이 지금 그래프에 없습니다(다시 분석해 바뀌었을 수 있습니다). "
                                                "자료 화면에서 다시 여세요.", f"/input/{iid}"))
        e, back = items[k - 1], f"/input/{iid}/item/{k}"
        t = c["nodes"].get(tgt, {})
        name = t.get("name", tgt)
        st = review_state()
        memo = (form.get("memo") or "").strip()
        ev = c["s4"].get(tgt, {})
        ok_urls = {x["url"] for x in node_candidates(tgt, ev) if x.get("opened") is True and x.get("url")}
        find_link = None
        machine = ev.get("aks_url", "") or machine_evidence().get(tgt, "") or ""   # 화면(evidence_pane)과 같은 기본값
        msgs: list[str] = []
        go = back
        try:
            if what == "judge":
                kind = reviews.judged_kind(t.get("subclass", ""))
                if kind is None:
                    return self._send(400, view_message("저장하지 않음", "이 종류는 판정하지 않습니다.", back))
                if form.get("source", e["source"]) != e["source"] or form.get("relation", e["relation"]) != e["relation"]:
                    return self._send(409, view_message("저장하지 않음", "화면이 오래됐습니다. 새로 고친 뒤 다시 판정하세요.", back))
                raw = (form.get("value") or "").strip()
                if not raw:  # 판정 지우기는 단추(value=지우기)로만. 값이 빠진 요청이 판정을 지우지 않게
                    return self._send(400, view_message("저장하지 않음", "판정 값이 없습니다. 단추를 눌러 판정하세요.", back))
                value = "" if raw == "지우기" else raw
                if value and value not in reviews.values_for(kind):
                    return self._send(400, view_message("저장하지 않음", f"{'정체 확인' if kind == '정체 확인' else '판정'} 값은 "
                                                        f"{' · '.join(reviews.label(kind, v) for v in reviews.values_for(kind))} 가운데 하나입니다.", back))
                if value in reviews.NEED_MEMO and not memo:
                    return self._send(400, view_message("저장하지 않음", f"{reviews.label(kind, value)} 판정에는 "
                                                        f"{'누구(무엇)인지' if kind == '정체 확인' and value == '차이' else MEMO_HINT[value]} 메모를 꼭 적어 주세요.", back + "#judge"))
                key = review_key(iid, e)
                hist = st.judges.get(key, [])
                seen = form.get("seen", "")
                # 화면을 연 뒤 남이 같은 항목을 판정했으면 덮지 않고 그 판정을 보이며 다시 묻는다(결정 40의 5)
                if seen.isdigit() and hist and int(hist[-1].get("n") or 0) != int(seen) and hist[-1].get("by") != s.alias:
                    return self._send(409, view_conflict(iid, k, name, kind, hist[-1], form))
                before = st.judgment(key)
                # 함께 고른 근거(위의 라디오). 판정을 지울 때는 근거를 건드리지 않는다
                pick, cur_pick = form.get("pick", ""), st.pick(tgt)
                ev_value: str | None = None  # None = 근거는 그대로
                if value and pick:
                    if pick != "none" and pick not in ok_urls:
                        return self._send(400, view_message("저장하지 않음", "근거는 열어 본 후보 가운데서 고르거나 ‘이 가운데 맞는 것 없음’을 고르세요.", back))
                    sel = "" if pick == "none" else pick
                    if cur_pick is not None:
                        ev_value = sel if sel != cur_pick["value"] else None
                    elif pick == "none" or sel != machine or value in ("일치", "차이"):
                        # 바꿔 고른 것은 늘 남긴다. 자동으로 고른 것을 그대로 둔 채 일치 · 차이로 판정하면 그 근거를 사람이 확인한 것으로 남긴다
                        ev_value = sel
                # 맞는 노드로 바꾼 항목을 같은 값으로 다시 판정하면(남이 확인 · 메모만 고침) 바꾸기를 이어 둔다(v0.6.0).
                # 다른 값으로 고치거나 지우면 바꾸기가 없어진다
                carry = (before.get("to") or "") if before is not None and value and value == before["value"] else ""
                same = before is not None and value == before["value"] and memo == (before.get("memo") or "") and before.get("by") == s.alias
                if value == "" and before is None:
                    s.flash = ("지울 판정이 없습니다", None)
                    return self._redirect(back)
                if same and ev_value is None:
                    s.flash = ("지금 판정과 같습니다(다시 저장하지 않음)", None)  # 두 번 누름
                    return self._redirect(back)
                judged_txt = ""
                if not same:
                    row = app.reviews.judge(s.alias, iid, e["source"], e["relation"], tgt, value, memo, to=carry)
                    txt = f"판정 {reviews.label(kind, value)}" if value else "판정 지움"
                    if carry:
                        cn = cons_name(carry) or carry
                        txt += f"(맞는 노드 {cn}({carry}){particle(cn, '으로/로')} 바꾼 것은 그대로)"
                    app.changes.add(s.alias, "판정", iid, f"{e['source']} → {name}({tgt}): {txt}" + (f" · 메모 {memo[:80]}" if memo else ""),
                                    before=before, after=row)
                    judged_txt = txt
                    if value == "근거 없음" and not st.closed_now(tgt):
                        find_link = (f"/review/evidence/{tgt}", "이 요소의 근거 찾기")
                if ev_value is not None:
                    row = app.reviews.pick_evidence(s.alias, tgt, ev_value, "")
                    txt = "근거: 맞는 것 없음" if ev_value == "" else ("근거 확인" if ev_value == machine else "근거 바꿔 고름")
                    app.changes.add(s.alias, "근거 고름", iid, f"노드 {name}({tgt}): {'맞는 것 없음' if ev_value == '' else '근거 고름 ' + ev_value}",
                                    before=cur_pick, after=row)
                    msgs.append(txt)
                # 방금 저장한 판정을 겹친 것. 맞는 노드로 바꾼 새 항목이 생기거나 없어지면 뒤 항목의 번호가 밀리므로 끝 노드로 다시 찾는다
                c2 = load_cut(iid)
                it2 = depicts_items(c2) if c2 else items
                k2 = next((i for i, x in enumerate(it2, 1) if x["target"] == tgt), 0) or k
                if judged_txt:
                    msgs.insert(0, f"항목 {k2} {name}: {judged_txt}")
                go = f"/input/{iid}/item/{k2}"
                if value:
                    if not app.claims.who(iid):  # 아무도 맡지 않은 장면을 판정하기 시작하면 맡은 것으로 한다(남들의 "이어서 검수"가 건너뛰게)
                        if app.claims.set(s.alias, iid, True):
                            app.changes.add(s.alias, "검수 맡음", iid, "판정을 시작해 맡은 것으로 함")
                            msgs.append("이 장면을 맡았습니다")
                    nx = next_item(c2 or c, it2, k2)
                    if nx:
                        go = f"/input/{iid}/item/{nx}"
                    else:
                        go = "/review"  # 검수 쪽에 머문다(장면 화면은 장면 작업 쪽, v0.8.0)
                        msgs.append(f"{iid}의 검수를 마쳤습니다. ‘사료 기준과 비교’는 홈 > 장면 작업에서 합니다")
            else:
                if form.get("reset"):
                    value = None
                else:
                    pick = form.get("pick", "")
                    if not pick:
                        s.flash = ("고른 것이 없습니다. 후보 하나나 ‘이 가운데 맞는 것 없음’을 고른 뒤 저장하세요", None)
                        return self._redirect(back + "#evidence")
                    if pick == "none":
                        value = ""
                    elif pick in ok_urls:
                        value = pick
                    else:
                        return self._send(400, view_message("저장하지 않음", "근거는 열어 본 후보 가운데서 고르거나 ‘이 가운데 맞는 것 없음’을 고르세요.", back))
                before = st.pick(tgt)
                if value is None and before is None:
                    s.flash = ("지울 고른 근거가 없습니다", None)
                    return self._redirect(back)
                if before is not None and value is not None and before["value"] == value:
                    s.flash = ("지금과 같습니다(바꾸지 않음)", None)
                    return self._redirect(back + "#evidence")
                row = app.reviews.pick_evidence(s.alias, tgt, value, memo)
                txt = ("고른 것 지움(자동으로 고른 것으로)" if value is None else "맞는 것 없음" if value == "" else f"근거 고름 {value}")
                app.changes.add(s.alias, "근거 고름", iid, f"노드 {name}({tgt}): {txt}", before=before, after=row)
                msgs.append(f"{name}: {txt}")
                go = back + "#evidence"
        except reviews.ReviewError as er:
            return self._send(er.code, view_message("저장하지 않음", er.msg, back))
        n = self._queue_rebuild(s)
        self._note(f"판정: {s.alias} {iid} {tgt} {what}")
        if find_link:  # 근거 없음: 넘어가되, 근거를 찾아 붙이는 길을 알림에 둔다(결정 41의 1)
            s.flash = (" · ".join(msgs) + " · 근거 찾기 목록에 올랐습니다", *find_link)
        else:
            s.flash = (" · ".join(msgs) + f" · {josa(f'작업 {n}', '이/가')} 그래프 파일에 반영합니다", f"/job/{n}")
        return self._redirect(go)

    def _fetch(self, url_: str) -> dict:
        """AKS 레코드 주소를 서버가 연다(결정 41). 방금 연 것은 잠깐 기억해, 확인 화면 뒤의 붙이기가 같은 것을 쓰게 한다."""
        from pipeline.s4_evidence import Web, fetch_record
        app = _req.app
        got = app.fetched.get(url_)
        if got and time.time() - got[0] < 600:
            return dict(got[1])
        rec = fetch_record(Web.fresh(), url_)
        if rec.get("opened"):
            if len(app.fetched) > 200:
                app.fetched.clear()
            app.fetched[url_] = (time.time(), dict(rec))
        return rec

    def _post_evidence(self, nid: str, what: str, form: dict, s):
        """근거 찾기(결정 41): 주소 열어 보기(check) · 붙이기(attach) · 떼기(detach) · 찾아봤으나 없음/다시 열기(close). 로그인한 누구나."""
        app = _req.app
        n = all_nodes().get(nid)
        if n is None or is_media(n["subclass"]):
            return self._notfound()
        back, name = f"/review/evidence/{nid}", n["name"]
        st = review_state()
        try:
            if what in ("check", "attach"):
                u_ = re.sub(r"\s", "", form.get("url") or "")[:500]
                if not u_:
                    return self._send(400, view_evidence_node(nid, err="주소를 붙여 넣으세요."))
                rec = self._fetch(u_)
                if not rec.get("opened"):
                    self._note(f"근거 열기 실패: {s.alias} {nid} {rec.get('http_status', '')}")
                    return self._send(400, view_evidence_node(nid, err=f"붙이지 않았습니다: {rec.get('error', '주소를 열지 못했습니다')} ({u_[:120]})"))
                if not rec.get("hanja") or not rec.get("excerpt"):  # 화면에서 못 읽은 한자 · 정의는 받아 둔 사전에서 채운다
                    try:
                        from pipeline.candidates import DUMP_DBS
                        from pipeline.search import search
                        hit = next((r for r in search(rec["headword"], db=DUMP_DBS, limit=10)
                                    if _url_key(r.get("url", "")) == _url_key(u_)), None)
                    except Exception:  # noqa: BLE001
                        hit = None
                    if hit:
                        rec["hanja"] = rec.get("hanja") or hit.get("hanja", "")
                        rec["excerpt"] = rec.get("excerpt") or (hit.get("gloss") or "")[:400]
                if what == "check":
                    return self._send(200, view_evidence_node(nid, rec=rec))
                names = {norm_name(name)} | {norm_name(a) for a in (n.get("다른_이름") or "").split(";") if a}
                rec["headword_same"] = norm_name(rec.get("headword", "")) in names
                before = st.pick(nid)
                row = app.reviews.attach(s.alias, nid, rec, form.get("memo", ""))
                if before is None or before["value"] != rec["url"]:
                    app.reviews.pick_evidence(s.alias, nid, rec["url"], "사람이 붙인 레코드")
                app.changes.add(s.alias, "근거 붙임", "", f"노드 {name}({nid}): {rec.get('db', '')} 「{rec.get('headword', '')}」 {rec['url']}"
                                + ("" if rec["headword_same"] else " · 표제어 다름"), before=before, after=row)
                msgs = [f"‘{name}’에 근거를 붙였습니다: {rec.get('db', '')} ‘{rec.get('headword', '')}’"]
                if form.get("promote") == "1" and n.get("상태") == "제안":
                    why = registry_blocked()
                    if why:
                        msgs.append("정식으로 올리지는 못했습니다(지금 진행 중인 작업이 있으니, 끝난 뒤 제안 모음에서 올리세요)")
                    else:
                        try:
                            b4, af = accept.promote(nid, s.alias, "사전 항목")
                            app.changes.add(s.alias, "제안 정식으로", "", f"노드 {name}({nid}): 사전 항목을 붙여 정식 노드로", before=b4, after=af)
                            msgs.append("정식 노드로 올렸습니다")
                        except accept.AcceptError as er:
                            msgs.append(f"정식으로 올리지는 못했습니다({er})")
                job = self._queue_rebuild(s)
                self._note(f"근거 붙임: {s.alias} {nid}")
                ev = evidence_nodes().get(nid, {})
                redo = [(sid, iid, k) for sid, iid, k, e in node_uses(nid) if k and evidence_since(iid, e, ev)]
                if redo:
                    sid, iid, k = redo[0]
                    more = f" 같은 요소의 다른 장면 {len(redo) - 1}개도 ‘이어서 검수’가 먼저 엽니다." if len(redo) > 1 else ""
                    s.flash = (" · ".join(msgs) + f". 근거 없음으로 판정했던 이 항목을 다시 판정하세요.{more}", back, "근거 찾기로 돌아가기")
                    return self._redirect(f"/input/{iid}/item/{k}")
                s.flash = (" · ".join(msgs) + f" · {josa(f'작업 {job}', '이/가')} 그래프 파일에 반영합니다", f"/job/{job}")
                return self._redirect(back)
            if what == "detach":
                u_ = form.get("url") or ""
                if not any(a["url"] == u_ for a in st.attachments(nid)):
                    s.flash = ("뗄 레코드가 없습니다", None)
                    return self._redirect(back)
                row = app.reviews.detach(s.alias, nid, u_)
                pk = st.pick(nid)
                if pk is not None and pk["value"] == u_:
                    app.reviews.pick_evidence(s.alias, nid, None, "붙인 레코드를 떼어 고른 것도 지움")
                app.changes.add(s.alias, "근거 뗌", "", f"노드 {name}({nid}): {u_}", after=row)
                job = self._queue_rebuild(s)
                s.flash = (f"‘{name}’에 붙인 레코드를 뗐습니다 · {josa(f'작업 {job}', '이/가')} 그래프 파일에 반영합니다", f"/job/{job}")
                return self._redirect(back)
            value = form.get("value") == "1"
            if bool(st.closed_now(nid)) == value:
                s.flash = ("바뀐 것이 없습니다", None)
                return self._redirect(back)
            row = app.reviews.close(s.alias, nid, value, form.get("memo", ""))
            app.changes.add(s.alias, "근거 찾기 닫음" if value else "근거 찾기 다시 엶", "",
                            f"노드 {name}({nid})" + (f" · {row['memo'][:80]}" if row.get("memo") else ""), after=row)
            s.flash = (f"‘{name}’: " + ("찾아봤으나 없음으로 닫았습니다(목록에서 뺌)" if value else "다시 열었습니다"), None)
            return self._redirect("/review/evidence" if value else back)
        except reviews.ReviewError as er:
            return self._send(er.code, view_message("저장하지 않음", er.msg, back))

    def _post_proposal(self, nid: str, what: str, form: dict, s):
        """제안 노드 처리(결정 42): 합치기 · 버리기 · 되돌리기. 로그인한 누구나, 바뀐 기록에 남는다.
        근거를 가리켜 정식으로(v0.5.0 물음 14)는 관리자만이라 exemplar_ui.post_promote가 받는다."""
        app = _req.app
        back = f"/proposals/{nid}"
        why = registry_blocked()
        if why:
            return self._send(409, view_message("처리하지 않음", why, back))
        cons = registry().get("concepts", {})
        name = (cons.get(nid) or {}).get("name", nid)
        try:
            if what == "merge":
                into = form.get("into", "")
                b4, af = accept.merge(nid, into, s.alias)
                kind, detail = "제안 합침", f"노드 {name}({nid}) → {(cons.get(into) or {}).get('name', '')}({into})"
                msg = f"‘{name}’{particle(name, '을/를')} ‘{(cons.get(into) or {}).get('name', into)}’에 합쳤습니다"
            elif what == "discard":
                b4, af = accept.discard(nid, s.alias)
                kind, detail, msg = "제안 버림", f"노드 {name}({nid})", f"‘{name}’{particle(name, '을/를')} 버렸습니다(그래프에서 뺌)"
            else:
                b4, af = accept.revert(nid, s.alias)
                kind, detail, msg = "제안 되돌림", f"노드 {name}({nid}): {HANDLED_TEXT.get((b4.get('handled') or {}).get('action'), '')} 되돌림", \
                    f"‘{name}’{particle(name, '을/를')} 처리하기 전의 제안으로 되돌렸습니다"
        except accept.AcceptError as er:
            return self._send(400, view_message("처리하지 않음", str(er), back))
        job = app.jobs.submit(f"{nid} 제안 처리 뒤 그래프 다시 만들기", [["stage", "5"]], s.alias, [], None, True, True)
        app.changes.add(s.alias, kind, "", detail, before=b4, after=af, job=job)
        self._note(f"{kind}: {s.alias} {nid}")
        s.flash = (msg + f" · {josa(f'작업 {job}', '이/가')} 그래프를 다시 만듭니다(끝나면 화면에 보입니다)", f"/job/{job}")
        return self._redirect("/proposals")

    # ----- 영상에서 씬 찾기(결정 45) -----

    def _scout_look(self, form: dict, s):
        """살펴보기: 유튜브 주소에서 제목 · 길이 · 챕터를 읽어 찾기 하나를 만든다(돈 안 듦). 로그인한 누구나."""
        app = _req.app
        vid = scout.video_id(form.get("url", ""))
        if not vid:
            return self._send(400, view_message("살펴보지 않음", "유튜브 영상 주소를 넣으세요(youtube.com/watch?v=… 또는 youtu.be/… 형식).",
                                                "/scout", upload_way()))
        if not app.scout_lock.acquire(blocking=False):
            return self._send(429, view_message("잠깐 뒤에", "다른 사람이 지금 영상을 살펴보는 중입니다. 몇 초 뒤에 다시 하세요.", "/scout"))
        try:
            app.scout.sweep()
            meta = scout.fetch_meta(vid)
        except scout.ScoutError as e:
            return self._send(502, view_message("살펴보지 못함", str(e), "/scout", upload_way()))
        finally:
            app.scout_lock.release()
        n = app.scout.create(s.alias, vid, meta)
        return self._redirect(f"/scout/{n}")

    def _scout_start(self, n: int, form: dict, s):
        """찾기 시작: 볼 구간 · 주제 · 메모를 적어 작업으로 넣는다. 돈이 드는 작업의 규칙(예상 비용 · 승인)을 그대로 따른다."""
        app = _req.app
        st = app.scout.get(n)
        if st is None:
            return self._notfound()
        back = f"/scout/{n}"
        phase, _ = scout_phase(st)
        if phase not in ("살펴봄", "실패", "취소"):
            return self._send(409, view_message("시작하지 않음", f"이 찾기는 지금 ‘{NM.scout_state(phase)}’ 상태입니다.", back))
        pairs = urllib.parse.parse_qsl(getattr(_req, "raw_body", ""), keep_blank_values=True)
        clean = lambda v, k: re.sub(r"[\x00-\x1f\x7f]", " ", v or "").strip()[:k]  # noqa: E731
        topic = [clean(v, 40) for k, v in pairs if k == "topic"]
        topic += [clean(x, 40) for x in re.split(r"[,·]", form.get("topic_more", ""))]
        topic = list(dict.fromkeys(t for t in topic if t))[:10]
        hint = clean(form.get("hint", ""), 300)
        try:
            span = list(scout.check_span(int(st["meta"]["duration"]), form.get("start", ""), form.get("end", "")))
        except scout.ScoutError as e:
            return self._send(400, view_message("시작하지 않음", str(e), back))
        same = app.scout.same(st["video"], span, topic, hint)
        if same and same["id"] != n:
            s.flash = ("같은 영상, 같은 범위, 같은 주제로 이미 찾은 것이 있어 그 결과를 엽니다", None)
            return self._redirect(f"/scout/{same['id']}")
        est = scout.estimate(reserved_usd())
        if not est["allowed"]:
            return self._send(402, view_message("시작하지 않음", est["why"], back))
        app.scout.update(n, lambda x: x.update({"span": span, "topic": topic, "hint": hint, "state": "줄 섬", "stage": "",
                                                "error": "", "started_by": s.alias}))
        approved = can_start_llm(s.alias)
        title = f"영상에서 씬 찾기 {scout.tag(n)}: {st['meta'].get('title', '')[:30]}"
        job = app.jobs.submit(title, [["scout", str(n)]], s.alias, [], est, False, approved)
        app.scout.update(n, lambda x: x.update({"job": job}))
        app.changes.add(s.alias, "씬 찾기 넣음", "", f"{scout.tag(n)} 「{st['meta'].get('title', '')}」 {scout.tc(span[0])}~{scout.tc(span[1])}"
                        f" · 예상 비용 {est['usd_min']:.2f}~{est['usd_max']:.2f}달러", job=job)
        s.flash = (f"{josa(f'작업 {job}', '을/를')} 넣었습니다" + ("" if approved else "(관리자가 시작합니다)")
                   + f" · 예상 비용 {cost_text(est)}", f"/job/{job}")
        return self._redirect(back)

    def _scout_scene(self, n: int, k: int, what: str, form: dict, s):
        """씬 후보 하나를 고치거나(프레임을 1초 옮김 · 더함) 자료로 올린다. 로그인한 누구나."""
        app = _req.app
        st = app.scout.get(n)
        sc = next((x for x in (st or {}).get("scenes") or [] if x.get("k") == k), None)
        if st is None or sc is None or scout_phase(st)[0] != "끝":
            return self._notfound()
        back = f"/scout/{n}"
        pairs = urllib.parse.parse_qsl(getattr(_req, "raw_body", ""), keep_blank_values=True)
        picked = {int(v) for kk, v in pairs if kk == "f" and v.isdigit()}
        if what in ("nudge", "add"):
            try:
                if what == "nudge":
                    m = re.fullmatch(r"(\d{1,2}):(-?1)", form.get("mv", ""))
                    if not m:
                        return self._send(400, view_message("옮기지 않음", "옮길 프레임을 알 수 없습니다.", back))
                    scout.nudge(app.scout, n, k, int(m.group(1)), float(m.group(2)), keep=picked)
                    s.flash = (f"씬 {k}의 프레임을 1초 {'앞으로' if m.group(2) == '-1' else '뒤로'} 옮겼습니다", None)
                else:
                    scout.add_frame(app.scout, n, k, form.get("add_tc", ""), keep=picked)
                    s.flash = (f"씬 {k}에 프레임을 더했습니다", None)
            except scout.ScoutError as e:
                return self._send(400, view_message("고치지 않음", str(e), back))
            return self._redirect(back + f"#K{k:02d}")
        # 올리기: 손으로 올릴 때와 같은 길(시작 -> 이미지 -> 마침)을 서버 안에서 밟는다
        frames = [f for i, f in enumerate(sc.get("frames") or [], 1) if i in picked]
        if not frames:
            return self._send(400, view_message("올리지 않음", "올릴 프레임을 한 장 이상 체크하세요.", back))
        if len(frames) > inputs.MAX_FILES:
            return self._send(400, view_message("올리지 않음", f"이미지는 {inputs.MAX_FILES}장까지입니다. 체크를 줄이세요.", back))
        topic = [v.strip() for kk, v in pairs if kk == "topic" and v.strip()]
        topic += [x.strip() for x in re.split(r"[,·]", form.get("topic_more", "")) if x.strip()]
        nature = form.get("nature", "") + (f"({form['nature_more'].strip()})" if form.get("nature_more", "").strip() else "")
        m = st["meta"]
        moved = [scout.tc(f["t"]) for f in frames if f.get("by") == "사람"]
        data = {
            "title": form.get("title", ""), "topic": list(dict.fromkeys(topic)), "roles": [],
            "work": {"title": m.get("title", ""), "url": st["url"], "nature": nature, "channel": m.get("channel", ""),
                     "date": scout.ymd(m.get("upload_date", "")), "episode": "", "platform": "유튜브"},
            "scene": {"start": form.get("s_start", ""), "end": form.get("s_end", ""), "desc": form.get("desc", "")},
            "sequence": {"name": form.get("q_name", "").strip(), "order": form.get("q_order", "")},
            "timecodes": [scout.tc(f["t"]) for f in frames], "force": form.get("force") == "1",
            "note": f"영상에서 씬 찾기 {scout.tag(n)} 씬 {k}의 제안을 사람이 확인해 올렸습니다. 씬의 범위와 프레임 시각은 LLM의 제안입니다"
                    + (f"(사람이 옮기거나 더한 프레임: {', '.join(moved)})" if moved else "") + ".",
        }
        try:
            token = app.inputs.start(s.alias, "S1")
            for f in frames:
                app.inputs.add_file(token, s.alias, f"{scout.tag(n)}_K{k:02d}_{scout.tc(f['t']).replace(':', '')}.jpg",
                                    (app.scout.dir(n) / f["file"]).read_bytes())
            iid = app.inputs.finish(token, s.alias, data, auth.iso(time.time())[:10], auth.iso(time.time()))
        except inputs.InputError as e:
            if e.extra.get("warn"):  # 일부가 겹친다: 알리고 "그래도 올리기"를 받는다(올리기 화면과 같은 규칙)
                hidden = "".join(f"<input type='hidden' name='{E(kk)}' value='{E(v)}'>" for kk, v in pairs if kk not in ("csrf", "force"))
                same = " ".join(f"<a href='{U('/input/' + x['id'])}' target='_blank'>{E(x['id'])} 보기</a>" for x in e.extra.get("same") or [])
                return self._send(409, page("겹치는 자료", f"<h1>겹치는 자료가 있습니다</h1><p class='warnline'>{E(e.msg)}</p><p>{same}</p>"
                                            f"<form method='post' action='{U(f'/scout/{n}/scene/{k}/upload')}'>{csrf_field()}{hidden}"
                                            "<input type='hidden' name='force' value='1'><button type='submit' class='btn'>그래도 올리기</button> "
                                            f"<a href='{U(back)}'>돌아가기</a></form>"))
            return self._send(e.code, view_message("올리지 않음", e.msg, back))
        except OSError:
            return self._send(500, view_message("올리지 않음", "프레임 파일을 읽지 못했습니다. 같은 주소로 다시 찾으세요.", back))
        meta = read_json(app.inputs.source(iid) / "meta.json") or {}
        row = {"k": k, "input": iid, "by": s.alias, "at": auth.iso(time.time()), "nature": form.get("nature", ""),
               "nature_more": form.get("nature_more", "").strip(), "topic": list(dict.fromkeys(topic))}

        def done(x):
            x.setdefault("uploaded", []).append(row)
            scout._mark(scout._scene(x, k), picked)   # 올린 뒤에도 체크를 푼 것은 그대로 보인다
        app.scout.update(n, done)
        app.changes.add(s.alias, "올림", iid, f"{meta.get('kind_name', '')} 「{meta.get('title', '')}」 · 이미지 {len(meta.get('files', []))}장"
                        f" · 씬 찾기 {scout.tag(n)} 씬 {k}에서", after=meta)
        s.flash = (f"{iid}로 올렸습니다. 분석은 홈 > 장면 작업의 장면 목록에서 {iid}를 열어 시작하세요", None)
        return self._redirect(back + f"#K{k:02d}")

    def _post_work(self, path: str, form: dict, s):
        """올리기 · 입력 · 작업 · 판정의 POST. 해당 없으면 False."""
        app = _req.app
        r = XUI.post(self, path, form, s)
        if r is not None:
            return r
        for mod in (IUI, RUI, DUI):
            r = mod.post(self, path, form, s)
            if r is not None:
                return r
        m = re.fullmatch(r"/input/([A-Za-z0-9-]+)/item/(\d{1,5})/(judge|evidence)", path)
        if m:
            return self._post_review(m.group(1), int(m.group(2)), m.group(3), form, s)
        m = re.fullmatch(r"/review/evidence/([A-Za-z0-9-]+)/(check|attach|detach|close)", path)
        if m:
            return self._post_evidence(m.group(1), m.group(2), form, s)
        m = re.fullmatch(r"/proposals/([A-Za-z0-9-]+)/(merge|discard|revert)", path)
        if m:
            return self._post_proposal(m.group(1), m.group(2), form, s)
        if path == "/scout/look":
            return self._scout_look(form, s)
        m = re.fullmatch(r"/scout/(\d{1,6})/start", path)
        if m:
            return self._scout_start(int(m.group(1)), form, s)
        m = re.fullmatch(r"/scout/(\d{1,6})/scene/(\d{1,2})/(upload|nudge|add)", path)
        if m:
            return self._scout_scene(int(m.group(1)), int(m.group(2)), m.group(3), form, s)
        if path == "/api/upload/start":
            try:
                return self._json(200, {"token": app.inputs.start(s.alias, form.get("kind", ""))})
            except inputs.InputError as e:
                return self._json(e.code, {"error": e.msg})
        m = re.fullmatch(r"/api/upload/([A-Za-z0-9_-]{16,40})/finish", path)
        if m:
            try:
                data = json.loads(form.get("data") or "{}")
                if not isinstance(data, dict):
                    raise ValueError
            except ValueError:
                return self._json(400, {"error": "칸을 읽지 못했습니다"})
            try:
                iid = app.inputs.finish(m.group(1), s.alias, data, auth.iso(time.time())[:10], auth.iso(time.time()))
            except inputs.InputError as e:
                return self._json(e.code, {"error": e.msg, **e.extra})
            except (AttributeError, TypeError, ValueError, KeyError):  # 칸의 자료형이 틀림(화면 JS는 늘 맞게 보냄)
                return self._json(400, {"error": "칸의 형식이 맞지 않습니다. 화면을 새로 고친 뒤 다시 하세요."})
            meta = read_json(app.inputs.source(iid) / "meta.json") or {}
            app.changes.add(s.alias, "올림", iid, f"{meta.get('kind_name', '')} 「{meta.get('title', '')}」 · 이미지 "
                            f"{len(meta.get('files', []))}장", after=meta)
            self._note(f"올림: {s.alias} {iid}")
            # 근거 자료는 등록 쪽의 그 자료 화면으로, 장면은 장면 작업 쪽의 것이라 올리기 화면에 머문다(쪽을 건너지 않게)
            stay = owner("/input/" + iid) != "work"  # 올리기는 등록 쪽 화면이다(API 주소에는 쪽 앞머리가 없다)
            return self._json(200, {"id": iid, "url": url("/input/" + iid if stay else "/upload?done=" + iid)})
        m = re.fullmatch(r"/input/([A-Za-z0-9-]+)/claim", path)
        if m:  # 장면 검수 맡기 · 놓기(결정 40의 5). 로그인한 누구나. 잠금이 아니라 표시다
            iid = m.group(1)
            st = input_states().get(iid)
            if st is None or not st["target"]:
                return self._notfound()
            take = form.get("take") == "1"
            before = app.claims.who(iid)
            row = app.claims.set(s.alias, iid, take)
            if row:
                app.changes.add(s.alias, "검수 맡음" if take else "검수 놓음", iid,
                                (f"{before}에게서 가져옴" if take and before else ""))
                s.flash = (f"{iid}의 검수를 " + ("맡았습니다" if take else "놓았습니다") + (f"({before}에게서 가져옴)" if take and before else ""), None)
            back = safe_next(form.get("back", ""))
            return self._redirect(back if re.fullmatch(r"/(review(\?mine=1)?|input/[A-Za-z0-9-]+/item/\d{1,5})", back) else "/review")
        m = re.fullmatch(r"/input/([A-Za-z0-9-]+)/delete", path)
        if m:  # 자료 지우기(결정 40의 3): 관리자와 올린 사람. 보관으로 옮기고 5단계를 다시 짓는다(돈 들지 않음)
            iid = m.group(1)
            x = next((y for y in app.inputs.all() if y["id"] == iid), None)
            if x is None:
                return self._notfound()
            why = delete_blocked(x)
            if why:
                return self._send(403 if "관리자" in why else 409, view_message("지우지 않음", why, "/input/" + iid))
            if form.get("confirm") != iid:
                return self._send(400, view_message("지우지 않음", "확인 화면에서 ‘지우기’를 누르세요.", f"/input/{iid}/delete"))
            meta = x["meta"]
            try:
                row = app.inputs.remove(iid, s.alias)
            except inputs.InputError as e:
                return self._send(e.code, view_message("지우지 않음", e.msg, "/inputs"))
            if app.claims.who(iid):
                app.claims.set(app.claims.who(iid), iid, False)
            n = app.jobs.submit(f"{iid} 지운 뒤 그래프 다시 만들기", [["stage", "5"]], s.alias, [], None, True, True)
            app.changes.add(s.alias, "자료 지움", iid, f"{meta.get('kind_name', '')} 「{meta.get('title', '')}」 · 보관 {row['to']}",
                            before=meta, job=n)
            self._note(f"지움: {s.alias} {iid}")
            s.flash = (f"{josa(iid, '을/를')} 지웠습니다(보관으로 옮김). {josa(f'작업 {n}', '이/가')} 그래프를 다시 만듭니다", f"/job/{n}")
            return self._redirect("/inputs" if x["graph"] or input_target(meta) else "/inputs/evidence")
        m = re.fullmatch(r"/input/([A-Za-z0-9-]+)/(run|roles|human)", path)
        if m:
            iid, what = m.groups()
            x = next((y for y in app.inputs.all() if y["id"] == iid), None)
            if x is None:
                return self._notfound()
            if iid in app.jobs.busy_inputs():
                return self._send(409, view_message("작업 중", "이 자료의 작업이 대기 중이거나 진행 중입니다. 끝난 뒤에 하세요.", "/jobs"))
            rel = rel_path(x["path"])
            if what == "run":
                est = input_estimate(x)
                if not est["allowed"]:
                    return self._send(402, view_message("분석하지 않음", est["why"], "/input/" + iid))
                tgt = input_target(x["meta"])
                cmds, title = [["run", rel]], f"{iid} 분석(1~5단계)" if tgt else f"{iid} 등록 · 주소 확인"
                more = [] if tgt else reattach_inputs(x)
                if more:  # 근거 자료: 이 자료가 걸리는 요소가 나온 장면의 근거를 다시 붙인다(결정 41의 3. 그 부분은 LLM을 쓰지 않는다)
                    cmds += [["stage", "4", i] for i in more] + [["stage", "5"]]
                    title = f"{iid} 등록 + 장면 {len(more)}개의 근거 다시 붙이기"
                n = self._submit_run(s, x, title, cmds, False, est)
                app.changes.add(s.alias, "분석 넣음" if tgt else "등록 넣음", iid, f"예상 비용 {est['usd_min']:.2f}~{est['usd_max']:.2f}달러"
                                + (f" · 근거를 다시 붙일 장면 {', '.join(more)}" if more else ""), job=n)
                return self._redirect("/input/" + iid + ("?step=1" if input_target(x["meta"]) else ""))
            try:
                if what == "roles":
                    roles = [v for k, v in urllib.parse.parse_qsl(_req.raw_body) if k == "role"] if hasattr(_req, "raw_body") else []
                    old, new = app.inputs.set_roles(iid, roles)
                else:
                    old, new = app.inputs.set_human(iid, form)
            except inputs.InputError as e:
                return self._send(e.code, view_message("고치지 않음", e.msg, "/input/" + iid))
            x = next(y for y in app.inputs.all() if y["id"] == iid)
            from pipeline.s3_match import can_keep
            # 앞서 식별한 요소가 있으면 사람 칸 · 쓰임만 다시(결정 59: 사람 칸은 2단계에 들지 않음, D-0003).
            # 1단계 전에 묻으므로 새 meta로 본다(대상에서 뺐다 되돌릴 때 01_register.json은 뺄 때의 것)
            keep = can_keep(iid, x["meta"])
            keep_cmd = [["run", rel, "--keep"]]
            if what == "roles":
                was, now_t = input_target(old), input_target(new)
                detail = f"쓰임 {'·'.join(old.get('roles') or [])} -> {'·'.join(new.get('roles') or [])}"
                if old.get("roles") == new.get("roles"):
                    s.flash = ("바뀐 것이 없습니다", None)
                    return self._redirect("/input/" + iid)
                if now_t and not was and keep:  # 대상으로 되돌림: 앞서 식별한 요소가 있다(돈 들지 않음)
                    n = self._submit_run(s, x, f"{iid} 대상으로 더함(앞서 식별한 요소 그대로)", keep_cmd, True, None)
                elif now_t and not was:  # 대상을 더함: LLM이 들 수 있다
                    est = input_estimate(x)
                    if not est["allowed"]:
                        app.inputs.update_meta(iid, lambda m_: m_.update({"roles": old.get("roles") or []}))
                        return self._send(402, view_message("분석하지 않음", est["why"] + " 쓰임은 되돌렸습니다.", "/input/" + iid))
                    n = self._submit_run(s, x, f"{iid} 대상으로 더함", [["run", rel]], False, est)
                elif was and not now_t:  # 대상을 뺌: 대상 산출물만 빼고 5단계
                    n = self._submit_run(s, x, f"{iid} 대상에서 뺌", [["run", rel], ["stage", "5"]], True, None)
                else:
                    n = self._submit_run(s, x, f"{iid} 쓰임 고침", keep_cmd, True, None)
                app.changes.add(s.alias, "쓰임 바꿈", iid, detail, before=old, after=new, job=n)
            elif keep or not input_target(new):  # 앞서 식별한 요소 그대로 사람 칸만 다시(돈 들지 않음)
                n = self._submit_run(s, x, f"{iid} 사람이 아는 정보 고침(요소는 그대로)", keep_cmd, True, None)
                app.changes.add(s.alias, "사람이 아는 정보 고침", iid, "인물 · 단체 · 사건 · 고유 장소 · 절차 · 행사", before=old, after=new, job=n)
            else:  # 아직 분석하지 않은 대상 자료: 처음 분석과 같다
                est = input_estimate(x)
                if not est["allowed"]:  # 돈 막기(결정 43): 사람 칸도 돌리기와 같게. 고친 칸은 되돌린다
                    app.inputs.update_meta(iid, lambda m_: m_.clear() or m_.update(old))
                    return self._send(402, view_message("분석하지 않음", est["why"] + " 고친 것은 되돌렸습니다.", "/input/" + iid))
                n = self._submit_run(s, x, f"{iid} 분석(사람이 아는 정보와 함께)", [["run", rel]], False, est)
                app.changes.add(s.alias, "사람이 아는 정보 고침", iid, "인물 · 단체 · 사건 · 고유 장소 · 절차 · 행사", before=old, after=new, job=n)
            return self._redirect("/input/" + iid + ("?step=1" if what == "human" else ""))
        m = re.fullmatch(r"/job/(\d{1,6})/(approve|cancel)", path)
        if m:
            n, what = int(m.group(1)), m.group(2)
            j = app.jobs.get(n)
            if j is None:
                return self._notfound()
            try:
                if what == "approve":
                    if not can_start_llm(s.alias):
                        return self._send(403, view_message("거절", "돈이 드는 작업은 관리자만 시작할 수 있습니다.", "/jobs"))
                    if not j.get("no_llm"):  # 기다리는 사이 남은 돈이 줄었을 수 있다: 지금 남은 돈 · 줄 선 작업으로 다시 잰다
                        from pipeline import estimate as est_mod
                        xs = {y["id"]: y for y in app.inputs.all()}
                        items = [(i, input_target(xs[i]["meta"]), xs[i]["meta"].get("kind", "")) for i in j.get("inputs", []) if i in xs]
                        now_est = est_mod.estimate(items, reserved_usd(exclude=n)) if items else None
                        if now_est and not now_est["allowed"]:
                            return self._send(402, view_message("시작하지 않음", now_est["why"], f"/job/{n}"))
                    app.jobs.approve(n, s.alias)
                    app.changes.add(s.alias, "작업 시작(승인)", "", j["title"], job=n)
                    s.flash = (f"작업 {n}({NM.job_title(j['title'])})을 승인했습니다. 차례가 오면 진행됩니다.", f"/job/{n}", "작업 기록")
                else:
                    if j["title"] in self.REBUILD_TITLES and not is_admin(s.alias):  # 여러 사람의 판정을 모은 작업
                        return self._send(403, view_message("거절", "판정 반영은 여러 사람의 판정을 모은 작업이라 관리자만 취소할 수 있습니다.", "/jobs"))
                    if j["by"] != s.alias and not is_admin(s.alias):
                        return self._send(403, view_message("거절", "넣은 사람이나 관리자만 취소할 수 있습니다.", "/jobs"))
                    app.jobs.cancel(n, s.alias)
                    app.changes.add(s.alias, "작업 취소", "", j["title"], job=n)
                    s.flash = (f"작업 {n}({NM.job_title(j['title'])})을 취소했습니다.", f"/job/{n}", "작업 기록")   # v0.8.2
            except ValueError as e:
                return self._send(409, view_message("작업", str(e), "/jobs"))
            back = safe_next(form.get("back", ""))
            return self._redirect(back if re.fullmatch(r"/input/[A-Za-z0-9-]+", back) else "/jobs")
        if path in ("/jobs/all", "/jobs/rebuild"):
            if not is_admin(s.alias):
                return self._send(403, view_message("거절", "관리자만 할 수 있습니다.", "/jobs"))
            if path == "/jobs/rebuild":
                n = self._submit_run(s, None, "그래프만 다시 만들기", [["stage", "5"]], True, None)
            else:
                from pipeline import estimate as est_mod
                xs = app.inputs.all()
                est = est_mod.estimate([(y["id"], input_target(y["meta"]), y["meta"].get("kind", "")) for y in xs], reserved_usd())
                if not est["allowed"]:
                    return self._send(402, view_message("분석하지 않음", est["why"], "/jobs"))
                n = app.jobs.submit("모든 자료 다시 분석", [["all"]], s.alias, [y["id"] for y in xs], est, False, True)
                s.flash = (f"{josa(f'작업 {n}', '을/를')} 넣었습니다", f"/job/{n}")
            app.changes.add(s.alias, "작업 넣음", "", app.jobs.get(n)["title"], job=n)
            return self._redirect(f"/job/{n}")
        return False

    def _login(self, form: dict):
        nxt = safe_next(form.get("next", "/"))
        lt = _req.cookies.get(LOGIN_COOKIE, "")
        if not lt or not auth.same(lt, form.get("lt", "")):  # 로그인 화면에서 온 요청인지(로그인 CSRF 막기)
            lt = secrets.token_urlsafe(24)
            return self._send(400, view_login("로그인 화면이 오래됐습니다. 키를 다시 넣으세요.", nxt, lt),
                              cookie=self._cookie(LOGIN_COOKIE, lt))
        s = _req.app.auth.login(form.get("key", ""))  # 틀리면 1초쯤 늦춘다
        if s is None:
            self._note("로그인 실패")  # 별칭 · 키는 남기지 않는다
            return self._send(401, view_login("키가 맞지 않습니다.", nxt, lt))
        self._note(f"로그인: {s.alias}")
        return self._redirect(nxt, cookie=self._cookie(SID_COOKIE, s.sid))


class _Server(ThreadingHTTPServer):
    request_queue_size = 64  # 여럿이 한꺼번에 열 때 연결이 밀려 끊기지 않게(기본 5)


def make_server(host: str | None = None, port: int | None = None, **kw) -> ThreadingHTTPServer:
    """서버 객체만 짓는다(띄우지는 않음). 시험은 port=0과 var_dir · admins · clock · fail_delay를 준다."""
    c = config()["server"]
    host = host or c.get("host", "127.0.0.1")
    if host not in ("127.0.0.1", "localhost", "::1"):
        raise SystemExit("서버는 127.0.0.1에만 묶는다(바깥에서는 프록시로만 닿는다)")
    port = rdf.site_port() if port is None else port  # TRIC_PORT · 설정 · 8760(RDF 바탕과 같은 차례)
    httpd = _Server((host, port), Handler)
    httpd.daemon_threads = True
    httpd.app = AppState(**kw)
    return httpd


def queue_format_rebuild(app: AppState) -> int | None:
    """그래프 파일이 옛 꼴이면(out/check.json의 graph_format이 지금보다 낮으면) 돈 없는 5단계를 한 번 넣는다. 새 판을 올린 뒤
    처음 뜰 때 그래프 파일 · 꾸러미가 새 꼴이 되게(v0.8.3: 장면 덩어리). 이미 기다리거나 도는 판정 반영이 있으면 그것을 쓴다."""
    from pipeline.s5_output import GRAPH_FORMAT
    chk = read_json(OUT / "check.json")
    if not chk or not (OUT / "nodes.csv").exists() or int(chk.get("graph_format") or 1) >= GRAPH_FORMAT:
        return None
    with app.rebuild_lock:
        for j in app.jobs.all():
            if j["title"] in Handler.REBUILD_TITLES and j["state"] in ("기다림", "도는 중"):
                return j["id"]
        return app.jobs.submit(Handler.REBUILD_TITLE, [["stage", "5"]], "서버", [], None, True, True)


def serve(port: int | None = None) -> None:
    httpd = make_server(port=port)
    app: AppState = httpd.app
    n_job = queue_format_rebuild(app)
    if n_job:
        print(f"그래프 파일이 옛 꼴이라 판정 반영 작업을 넣었다: 작업 {n_job}")
    host, port = httpd.server_address[:2]
    n = len(app.keys.keys())
    print(f"tric-kg 서버: http://{host}:{port}/ (끝내려면 Ctrl+C)")
    print(f"키 {n}개 · 관리자 {', '.join(app.admins()) or '없음(config.toml [server] admins)'} · 저장 자리 {app.var}")
    if n == 0:
        print("키가 하나도 없다. 터미널에서 uv run tric key <이름>으로 발급한다.")
    if not app.keys.mode_ok():
        print(f"경고: {app.keys.path}의 권한이 600이 아니다(chmod 600)")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()


if __name__ == "__main__":
    serve(int(sys.argv[1]) if len(sys.argv) > 1 else None)
