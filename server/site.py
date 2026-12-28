"""새 웹의 서버와 화면. 127.0.0.1에만 묶는다."""
from __future__ import annotations

import csv
import hashlib
import html
import json
import re
import sys
import threading
import time
import urllib.parse
from collections import Counter
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from pipeline import acts, golden
from pipeline import clash as CLASH
from pipeline import criteria as CRIT
from pipeline import goldset as GS
from pipeline import parts as P
from pipeline import rights as RIGHTS
from pipeline import schema as SCHEMA
from pipeline import second as SECOND
from pipeline import sources as SRC
from pipeline import textnorm as TN
from pipeline import weave as WEAVE
from pipeline.common import OUT, ROOT, config, josa
from pipeline.export import Exporter
from pipeline.store import Store, get, loads
from pipeline.store import is_human as ST_is_human
from pipeline.store import is_second as ST_is_second
from pipeline.view import build, edges_of_stmt, ev_suggest, scene_unmet

from . import auth, hanja as HJ, md, sparql

E = html.escape
VERSION = "0.17.4"
LOOPBACK = {"127.0.0.1", "::1"}
PREFIX_RE = re.compile(r"(/(?!\.\.?(?:/|$))[A-Za-z0-9._~-]+)+")
SID_COOKIE = "tric_kg2_sid"
MAX_BODY = 200_000
_req = threading.local()

RN = CRIT.name
ROWS = {r: (RN(r), code) for r, code in (
    ("D1", "D1"), ("B3", "B3"), ("B1", "B1"), ("B4", "B4"), ("C1", "C1"), ("D2", "D2"), ("D4", "D4"), ("장면칸", "E1"), ("E1", "E1"),
    ("A1", "A1"), ("의심", ""), ("빠짐", ""),
    ("A2", "A2, C3"),
    ("B5", "B5"),
    ("B2", "B2"),
    ("줄", "B4, C2"),
    ("2차", ""))}
CUSTOM_Q = {
    "장면칸": ("장면칸의 빈 칸을 어떻게 닫나", "", "사람"),
    "의심": ("이 의심을 어떻게 풀었나", "", "누구나"),
    "빠짐": ("새 자료에 없는 이 진술을 남길까", "", "사람"),
    "2차": ("2차 판정에서 나온 수정 제안을 보고 이 값을 다시 정하면 무엇인가", "", "1차 판정한 사람(제안한 사람은 뺌)"),
}
STAGES = ["자료", "대상", "기준", "빈 칸", "기준 승인", "판정", "받아들임"]
ROW_ORDER = ["A1", "B1", "B2", "B3", "A2", "줄", "C1", "빠짐", "D2", "장면칸", "B4", "D1", "D4", "B5", "E1", "의심", "2차"]
SECOND_STAGE = "2차 판정 뒤"
ROW_GROUP = {"A1": "자료", "B1": "대상", "B2": "대상", "B3": "대상", "A2": "기준", "줄": "기준", "C1": "기준", "빠짐": "기준",
             "장면칸": "빈 칸", "B4": "기준 승인", "D1": "판정", "D2": "기준", "D4": "판정", "B5": "받아들임", "E1": "받아들임",
             "의심": "언제든", "2차": SECOND_STAGE}
ROW_GUIDE = {
    "A1": ("이 DB의 자료를 어떤 조건으로 쓸지 정합니다.", "", ""),
    "B1": ("노드 하나가 어떤 범주에 드는지 정합니다.", "", ""),
    "B2": ("두 노드를 하나로 합칠지 따로 둘지 정합니다.", "", ""),
    "B3": ("제안 상태의 노드를 정식으로 받을지, 합칠지, 버릴지 정합니다.", "", ""),
    "A2": ("진술의 근거로 쓴 자료 한 건의 종류와 시기를 정합니다.", "", ""),
    "줄": ("사료 기준의 줄마다 원문이 그 말을 하는지 확인합니다.", "", ""),
    "C1": ("진술 하나의 관계와 층, 근거를 확인합니다.", "", ""),
    "빠짐": ("새로 올린 묶음에 없는 옛 진술을 남길지 정합니다.", "", ""),
    "장면칸": ("씬의 장면칸 가운데 비어 있는 칸을 채우거나 닫습니다.", "", ""),
    "B4": ("사료 기준을 비교의 기준으로 쓸지 정합니다. 서로 다른 두 사람이 승인해야 끝납니다.", "", ""),
    "D1": ("글 씬이 그린 요소 하나를 근거와 비교해 판정합니다.", "", ""),
    "D2": ("두 진술의 근거가 서로 다른 말을 하는지 정합니다.", "", ""),
    "D4": ("씬의 묘사에 빠진 요소가 있는지 정합니다.", "", ""),
    "B5": ("글 씬의 묘사가 어디에서 왔는지 정합니다.", "", ""),
    "E1": ("글 씬을 골든 셋으로 받을지 정합니다. 서로 다른 두 사람이 승인해야 끝납니다.", "", ""),
    "의심": ("누군가 달아 둔 의심 하나를 풉니다.", "", ""),
    "2차": ("2차 판정에서 나온 수정 제안을 보고 값을 다시 정합니다.", "", ""),
}
SCENE_ROWS = {"D1", "D4", "B5", "E1", "장면칸", "줄", "B4"}


def stage_label(g: str) -> str:
    return f"{STAGES.index(g) + 1}단계 {g}" if g in STAGES else g


CELL_CLASS = {"있음": "c-ok", "추정": "c-est", "닫음": "c-closed", "해당 없음": "c-na", "비어 있음": "c-empty",
              "근거 없음": "c-empty"}
CLASS_KO = {"Actor": "인물", "Place": "장소", "Architecture": "건축", "Object": "물건", "Clothing": "복식", "Record": "기록물",
            "Event": "사건", "Concept": "개념", "Work": "저작", "Scene": "씬"}
REL_KO = {"ekc:depicts": "묘사", "tric:reenacts": "재현", "ekc:participatesIn": "참여", "ekc:wears": "입음",
          "ekc:isUsedIn": "쓰임", "edm:happenedAt": "장소", "dcterms:hasPart": "부분", "dcterms:type": "유형",
          "ekc:documents": "기록함", "edm:isNextInSequenceTo": "다음 차례", "ekc:isKindOf": "종류", "ekc:isLocatedIn": "자리",
          "dcterms:isReplacedBy": "대신함", "edm:isRelatedTo": "관련 있음", "owl:sameAs": "같은 대상"}
AKS_CLS = {"person": "인물", "office": "관직", "area": "지역", "building": "건물", "time": "때", "book": "책", "nation": "나라",
           "노드": "노드"}


def url(path: str) -> str:
    return getattr(_req, "prefix", "") + path


def U(path: str) -> str:
    return E(url(path))


def H(u: str) -> str:
    return E(u) if re.match(r"(?i)https?://", u or "") else "#"


def q(name: str, default: str = "") -> str:
    return _req.query.get(name, default)


def num(x) -> int | None:
    x = str(x or "")
    return int(x) if re.fullmatch(r"[0-9]{1,15}", x) else None


def bad_target(t: str) -> bool:
    kind, _, tid = (t or "").partition(":")
    return ((kind in ("stmt", "doubt", "clash") and num(tid) is None)
            or (kind == "pair" and any(num(x) is None for x in (tid.split("-") if tid.count("-") == 1 else [""]))))


def year0(period: str | None) -> int | None:
    from pipeline import edtf
    return edtf.parse(period).lo


def me() -> str:
    s = getattr(_req, "session", None)
    return s.alias if s else ""


def csrf() -> str:
    s = getattr(_req, "session", None)
    return s.csrf if s else ""


def app() -> App:
    return _req.app


def request_prefix(header: str | None, ip: str) -> str:
    if ip not in LOOPBACK or not header:
        return ""
    p = header.strip().rstrip("/")
    return p if len(p) <= 100 and PREFIX_RE.fullmatch(p) else ""


class Rules:

    def __init__(self):
        self.rows: dict[str, dict] = CRIT.rows()

    def get(self, row: str) -> dict:
        return self.rows.get(row, {})


class KeptAuth(auth.Auth):

    def __init__(self, keys: auth.KeyStore, st: Store, **kw):
        super().__init__(keys, **kw)
        self.st = st

    @staticmethod
    def _h(sid: str) -> str:
        return hashlib.sha256(sid.encode()).hexdigest()

    def login(self, key: str):
        s = super().login(key)
        if s is not None:
            with self.st.tx(bump=False) as c:
                c.execute("DELETE FROM session WHERE expires <= ?", (self.clock(),))
                c.execute("INSERT OR REPLACE INTO session(sid_hash, alias, key_hash, started, expires, csrf) VALUES(?,?,?,?,?,?)",
                          (self._h(s.sid), s.alias, s.key_hash, s.started, s.expires, s.csrf))
        return s

    def get(self, sid: str):
        s = super().get(sid)
        if s is not None or not sid or len(sid) > 200:
            return s
        r = self.st.one("SELECT * FROM session WHERE sid_hash = ?", self._h(sid))
        if r is None:
            return None
        if self.clock() >= r["expires"] or not self.store.has(r["alias"], r["key_hash"]):
            with self.st.tx(bump=False) as c:
                c.execute("DELETE FROM session WHERE sid_hash = ?", (self._h(sid),))
            return None
        s = auth.Session(sid=sid, alias=r["alias"], key_hash=r["key_hash"], started=r["started"], expires=r["expires"],
                         csrf=r["csrf"])
        with self._lock:
            self._sessions[sid] = s
        return s

    def logout(self, sid: str) -> None:
        super().logout(sid)
        with self.st.tx(bump=False) as c:
            c.execute("DELETE FROM session WHERE sid_hash = ?", (self._h(sid),))

    def extend(self, s) -> int:
        n = super().extend(s)
        with self.st.tx(bump=False) as c:
            c.execute("UPDATE session SET expires = ? WHERE sid_hash = ?", (s.expires, self._h(s.sid)))
        return n


class App:
    def __init__(self, st: Store | None = None, keys_file: Path | None = None, export: bool = True):
        cfg = config()
        site = cfg.get("site") or {}
        self.st = st or get()
        kf = keys_file or Path(site.get("keys_file") or (auth.var_dir() / "auth" / "keys.json"))
        self.auth = KeptAuth(auth.KeyStore(kf), self.st)
        self.rules = Rules()
        self.exporter = Exporter(self.st) if export else None
        self.title = site.get("title") or "TRIC 작업실"


CSS = """
:root{--ink:#1d232b;--sub:#5b6573;--line:#d9dee5;--bg:#f6f7f9;--card:#fff;--acc:#2756a8;--warn:#a33;--ok:#2d7a46}
*{box-sizing:border-box}body{margin:0;font:15px/1.6 -apple-system,"Apple SD Gothic Neo","Noto Sans KR",sans-serif;color:var(--ink);background:var(--bg)}
a{color:var(--acc);text-decoration:none}a:hover{text-decoration:underline}
header.top{display:flex;gap:18px;align-items:center;padding:8px 18px;background:#1f2d44;color:#fff;flex-wrap:wrap}
header.top a{color:#dfe7f5}header.top a.on{color:#fff;font-weight:700;border-bottom:2px solid #fff}
header.top .brand{font-weight:700;color:#fff;margin-right:8px;text-decoration:none}.nowbox{display:flex;align-items:center;gap:12px;border-left:4px solid var(--acc);margin:12px 0}.nowbox .btn{margin-left:auto}table.flow tr.now td{background:#fff8e1}header.top .sp{flex:1}
main{max-width:1280px;margin:0 auto;padding:18px}
h1{font-size:22px;margin:4px 0 6px}h2{font-size:18px;margin:22px 0 8px}h3{font-size:16px;margin:16px 0 6px}
.lead{color:var(--sub);margin:0 0 14px}
.card{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:14px 16px;margin:12px 0}
table{border-collapse:collapse;width:100%;background:#fff}th,td{border:1px solid var(--line);padding:5px 8px;vertical-align:top;text-align:left}
th{background:#eef1f5;font-weight:600}
.badge{display:inline-block;padding:0 7px;border-radius:10px;font-size:12px;background:#e8ecf2;color:#333;white-space:nowrap}
.b-ok{background:#d8f0df;color:#1d5c32}.b-wait{background:#fff1cc;color:#6b4e00}.b-no{background:#f9d6d6;color:#7a1f1f}.b-var{background:#ece4f7;color:#4b2a7a}.b-off{background:#e6e6e6;color:#4a4a4a}.gm{margin:2px 0 4px;font-size:13px}.gm .badge{margin-left:0}
.b-draft{background:#e6e0f7;color:#46307a}.b-prop{background:#dff3f1;color:#0d5b55;border:1px dashed #5aa9a1}.b-doubt{background:#ffd9e2;color:#8a1538}
.cells{display:grid;grid-template-columns:repeat(9,1fr);gap:3px}.cell{padding:4px 5px;border-radius:5px;font-size:12px;text-align:center;border:1px solid transparent}
.cell b{display:block;font-size:12px}.c-ok{background:#d8f0df}.c-est{background:#fff1cc}.c-closed{background:#dcdfe4}.c-na{background:#eef0f3;color:#666}
.c-empty{background:#fff;border:1px dashed var(--warn);color:var(--warn)}
.csub{display:block;font-size:11px;color:var(--sub);white-space:nowrap}
.tr{margin-top:8px;border:1px dashed #c9b98f;border-radius:6px;padding:6px 10px;background:#fbfaf5}
.tr summary{cursor:pointer;color:#6b4e00}.tr .warn{background:#fff1cc;color:#6b4e00;padding:4px 8px;border-radius:4px}
.tr .pre{white-space:pre-wrap;line-height:1.8}
.ev-row{margin:10px 0 14px;padding-bottom:10px;border-bottom:1px solid #eee}.ev-box{max-height:400px;overflow:auto}
.dj{align-items:start}.dj>.card{margin:10px 0}.dcol{border-left:4px solid #6a9fd8}.ecol{border-left:4px solid #f0a030}.dj h4{margin:12px 0 4px;font-size:15px}.dq>li{margin:6px 0}.cmpx{margin:4px 0 10px}.cmpx ul{margin:2px 0 0 18px;padding:0}.dsc{background:#d6e8fb;border-radius:2px}.evq{box-shadow:inset 0 -3px 0 #f0a030}.b-same{background:#d6e8fb;color:#24507a}details.dpg>summary{font-size:15px}.story{max-height:340px;overflow:auto;background:#fafbfc;border:1px solid #e3e7ec;border-radius:4px;padding:6px 10px;font-size:14px;line-height:1.7}.mrow{border:1px solid #dde2e8;border-radius:6px;padding:8px 10px;margin:8px 0}.mrow.m-in{background:#f5f9fe}.mtop{display:flex;gap:8px;align-items:center}.mtop input{flex:1}.mno{font-weight:bold;color:#666;min-width:1.6em}.mch{margin:6px 0 2px}.mch label{display:inline-block;margin:0 16px 0 0;color:inherit;font-size:14px;cursor:pointer}.mnote{font-size:13px;color:#7a5a00;margin:2px 0}.mev{display:grid;grid-template-columns:1fr 1fr;gap:8px;margin-top:4px}.mev label{margin:2px 0}.mrow.m-need{border-color:#e0c27a}.mrow.madd{border-style:dashed}.mrow.m-bad{border-color:#c62828;box-shadow:0 0 0 2px #f6c9c9}.keep-note{margin-top:2px;font-weight:400}
.tr-side{background:#f6f6f2;border:1px solid #e3e1d8;border-radius:6px;padding:8px 12px;color:#444;font-size:14px;line-height:1.75}
.tr-side .pre{white-space:pre-wrap}.tr-none{color:#888}
.txt{white-space:pre-wrap;font-family:"Noto Serif CJK KR","Songti SC",serif;font-size:16px;line-height:1.9;background:#fffdf7;border:1px solid #eee3c8;padding:10px 12px;border-radius:6px}
mark{background:#ffe58a;padding:0 1px}mark.hl{background:#ffb347}mark.nm{background:#cfe3ff}mark.trq{background:none;border-bottom:1px dotted #6b7480;padding:0}.m{border-bottom:2px solid #9ab}.m-person{border-color:#c0504d}.m-office{border-color:#4f81bd}
.m-area,.m-building{border-color:#9bbb59}.m-time{border-color:#8064a2}.m-book{border-color:#8d6e63;border-bottom-style:dashed}.m-node{background:#e3f0ff;border-color:#2756a8}
.btns{display:flex;gap:8px;flex-wrap:wrap;margin:10px 0}button,.btn{font:inherit;padding:6px 14px;border-radius:6px;border:1px solid #9aa6b8;background:#fff;cursor:pointer}
button.pri,a.btn.pri{background:var(--acc);color:#fff;border-color:var(--acc)}button.pri .small,a.btn.pri .small{color:#dbe6f7}button:disabled,button:disabled:hover{opacity:.4;cursor:not-allowed}a.btn{text-decoration:none;color:inherit;display:inline-block}a.btn.pri{color:#fff}button.warn{border-color:var(--warn);color:var(--warn)}
input[type=text],textarea,select{font:inherit;padding:5px 8px;border:1px solid #b8c0cc;border-radius:5px;width:100%}textarea{min-height:70px}
label{display:block;margin:6px 0 2px;color:var(--sub);font-size:13px}
.flash{padding:8px 12px;border-radius:6px;margin:8px 0}.f-ok{background:#d8f0df}.f-err{background:#f9d6d6}.f-warn{background:#fff1cc}
tr.grp th{background:#f6f3ea;color:var(--sub);font-weight:600}
.xprog{background:#eef4fb;border:1px solid #cfdcec;border-radius:6px;padding:8px 12px;margin:8px 0}table.xtab tr.grp th{text-align:left;font-size:15px;color:#333}table.xtab tr.x-ok td{background:#f3faf5}table.xtab tr.x-no td{background:#fbf1f1;color:#777}.xcol form.xck{display:inline}.xcol details.xno{display:inline-block;margin-left:4px}.xcol details.xno summary{display:inline-block;cursor:pointer;padding:2px 10px;border:1px solid var(--warn);color:var(--warn);border-radius:6px;font-size:14px}.xcol details.xno[open]{display:block;margin:6px 0}.xcol details.xno form{margin-top:6px}.xcol details.xno input{margin-bottom:4px}button.sm{padding:2px 10px;font-size:14px}
.guide{background:#f3f8f4;border-left:4px solid #5a9a72;padding:6px 14px;margin:10px 0;border-radius:4px}.guide summary{font-weight:600;cursor:pointer;color:#2f6b45}.guide ol,.guide ul{margin:6px 0 6px 20px;padding:0}.guide li{margin:2px 0}.guide .gl{font-size:15px;font-weight:600;color:#1f3a2a;margin:6px 0 8px;line-height:1.55}
.vals{background:#f7f7fa;border:1px solid var(--line);padding:6px 14px;margin:8px 0;border-radius:6px;font-size:14px}.vals ul{margin:4px 0 4px 18px;padding:0}.vals li{margin:2px 0}.vals b{color:#333}
.cmp{display:grid;grid-template-columns:1fr 1fr;gap:12px}.cmp ul{margin:4px 0 4px 18px;padding:0}.gone{color:#7a3f06;font-weight:600}
.small{font-size:13px;color:var(--sub)}.mono{font-family:ui-monospace,Menlo,monospace;font-size:13px}
.stick{position:sticky;top:0;z-index:20}.subtabs{display:flex;flex-wrap:wrap;gap:2px;padding:5px 18px 0;background:#e9eef6;border-bottom:1px solid #c9d3e3}.subtabs .tab{padding:5px 11px;font-size:14px;color:#1f2d44;text-decoration:none;border:1px solid transparent;border-radius:6px 6px 0 0;margin-bottom:-1px}.subtabs .tab:hover{background:#f4f7fb}.subtabs .tab.on{background:#fff;font-weight:700;border-color:#c9d3e3;border-bottom-color:#fff}.subtabs .cnt{font-size:12px;color:#5a6b85;font-weight:400}.subtabs .tabg{padding:6px 2px 0 10px;font-size:12px;color:#5a6b85;font-weight:700}.rowguide{margin:6px 0 0}.rowguide>div{margin:2px 0;padding-left:7.5em;text-indent:-7.5em}.rowguide b{display:inline-block;width:7.5em;text-indent:0;color:#33475f}.crumb{background:#fff;border-bottom:1px solid #c9d3e3;padding:5px 18px;font-size:14px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}.crumb a{color:#2b59a8}tr.busy td{background:#fafafa;color:var(--sub)}.shut{opacity:.5}details.trfind{font-size:12px;margin-top:3px;color:var(--sub)}details.trfind summary{cursor:pointer;color:#2b59a8}details.trfind>div{margin:2px 0 0 12px}table.todol tr[id]{scroll-margin-top:60px}table.todol tr:target td{background:#fff8e1}.flash.toast{position:fixed;top:10px;left:50%;transform:translateX(-50%);z-index:50;box-shadow:0 2px 10px rgba(0,0,0,.25);animation:toastfade 7s forwards}@keyframes toastfade{0%,80%{opacity:1}100%{opacity:0;visibility:hidden}}table.todol a.rowk{color:#33475f}table.todol tr.done td{background:#f2f2f2;color:#777}table.todol tr.done a{color:#5a6b85}table.todol tr.done:target td{background:#fff8e1}p.donel{margin:6px 0}
.ncmp{display:grid;grid-template-columns:repeat(auto-fit,minmax(230px,1fr));gap:12px}.ncmp .card{margin:0}.snip{font-size:15px;background:#fffdf5;border:1px solid var(--line);border-radius:6px;padding:6px 8px;margin-top:4px;line-height:1.6}.snip.tr-snip{background:#f7f9fc;font-size:14px}.trl{font-size:13px;color:#2b3f55;background:#f7f9fc;border-left:3px solid #b8c7dc;padding:2px 6px;margin:3px 0;line-height:1.55}.trk{font-size:11px;color:var(--sub);margin-right:6px}.tro{background:#ffe0bd;border-radius:2px}.trg{background:#fff1cc;color:#6b4e00;border-left:3px solid #e0a030;border-radius:3px;padding:3px 8px;margin:3px 0;font-size:13px;line-height:1.55}.trgb{display:inline-block;padding:0 6px;border-radius:9px;font-size:11px;font-weight:bold;background:#fff1cc;color:#6b4e00;border:1px solid #e0b860;margin-right:6px}.qtr{margin:4px 0 8px}.qtr li{margin:4px 0}label.inl{display:inline-block;margin:2px 14px 2px 0;color:inherit;font-size:14px}
textarea.memo-ml{min-height:6em;line-height:1.45;resize:vertical}.b1-big{font-size:18px;margin:4px 0}.b1-sel{font-size:15px;padding:6px 8px;min-width:240px}.b1-desc{background:#f7f7fa;border-radius:6px;padding:6px 10px;margin:6px 0 10px}
.two{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:16px}@media(max-width:900px){.two{grid-template-columns:minmax(0,1fr)}.cells{grid-template-columns:repeat(3,1fr)}}@media(max-width:600px){table{display:block;overflow-x:auto;max-width:100%}.mono{overflow-wrap:anywhere}}
details>summary{cursor:pointer;color:var(--sub)}.q{font-size:18px;font-weight:700}.ask{background:#f3f6fb;border-left:4px solid var(--acc);padding:10px 14px;margin:10px 0}
.doubt{background:#fff0f3;border-left:4px solid #c2185b;padding:8px 12px;margin:8px 0}.draft{background:#f4f0ff;border-left:4px solid #6a4fbf;padding:8px 12px;margin:8px 0}
ul.tight{margin:4px 0;padding-left:20px}.right{float:right}
.fb{position:fixed;right:14px;bottom:14px}
.nd{background:#e3f0ff;border:1px solid #c5daf5;border-radius:5px;padding:0 5px;color:#163d7a;-webkit-box-decoration-break:clone;box-decoration-break:clone}a.nd:hover{background:#d2e6ff;text-decoration:none}.nd b{font-weight:700}.hj{font-weight:400;font-size:.84em;color:#4b5f7d;margin-left:2px;font-family:"Noto Serif CJK KR","Songti SC",serif}
details.hint{border:1px solid #d6d6d6;border-radius:6px;padding:2px 12px;margin:8px 0;background:#fafafa;color:#555}details.hint>summary{font-size:13px;color:#888;line-height:1.7;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}details.hint[open]{padding-bottom:8px}details.hint[open]>summary{white-space:normal}.hint .hans{margin:8px 0 4px}.hint h4{margin:10px 0 2px;font-size:14px;color:#555}.hint .hwhy{white-space:pre-wrap;line-height:1.75;margin:2px 0}.hint ul{margin:2px 0 4px}
ul.hpaps{margin:8px 0 4px;padding-left:20px}li.hpap{margin:6px 0 10px;line-height:1.65}.hint .hk{display:inline-block;min-width:7em;font-size:13px;color:#777}.hint .hdiff{margin:8px 0 4px;background:#f3f3f3;border-radius:4px;padding:4px 8px}
.paper{border:1px solid var(--line);border-radius:6px;padding:8px 14px;margin:10px 0;background:#fff}.paper h3{margin:2px 0 4px;font-size:16px}.paper .gist{line-height:1.75;margin:6px 0}.paper:target{background:#fff8e1}
"""


KEEP_JS = ("<script>(function(){var S;try{S=window.sessionStorage;S.getItem('x');}catch(e){return;}"
           "var K='tric-keep:'+decodeURIComponent(location.pathname),P=/csrf|passw|secret|token/i,H={csrf:1,next:1,cur:1,auto_row:1,seen:1,at:1,page:1};"
           "function acts(){var c={},o=[];Array.prototype.forEach.call(document.forms,function(f){var a=(f.getAttribute('action')||'');"
           "if(f.method.toLowerCase()!=='post'||(a.slice(-4)!=='/act'&&a.slice(-9)!=='/feedback'))return;var h=f.querySelector('input[name=act]');var n=h?h.value:'';"
           "c[n]=(c[n]||0);o.push({f:f,a:n,i:c[n]++});});return o;}"
           "function sig(f){var s=[];Array.prototype.forEach.call(f.elements,function(e){if(e.type==='hidden'&&e.name&&!H[e.name])s.push(e.name+'='+e.value);});return s.join('&');}"
           "function ok(e){var t=(e.type||'').toLowerCase();return e.name&&!P.test(e.name)&&!e.hasAttribute('data-nokeep')&&['hidden','file','password','submit','button','reset','image'].indexOf(t)<0"
           "&&/^(INPUT|TEXTAREA|SELECT)$/.test(e.tagName);}"
           "var Z=/[?&]stale=1/.test(location.search),W=/^(memo|reason|why|searched|src|passage|quote|basis_key|basis_title|a[uq]?\\d+)$/;"
           "function id(s){return s.split('&').filter(function(p){return /^(stmt|node|scene|cell|key|db|xid|a|b|clash|doubt|target)=/.test(p);}).join('&');}"
           "var L=acts();L.forEach(function(x){x.s=sig(x.f);});"
           "document.addEventListener('submit',function(ev){if(ev.defaultPrevented)return;var x=L.filter(function(y){return y.f===ev.target;})[0];if(!x)return;"
           "var v=[];Array.prototype.forEach.call(x.f.elements,function(e){if(!ok(e))return;var t=e.type;"
           "if(t==='radio'||t==='checkbox')v.push([e.name,'c',e.value,e.checked]);"
           "else if(e.tagName==='SELECT'&&e.multiple)v.push([e.name,'m',Array.prototype.filter.call(e.options,function(o){return o.selected;}).map(function(o){return o.value;})]);"
           "else v.push([e.name,'v',e.value]);});"
           "try{S.setItem(K,JSON.stringify({t:Date.now(),a:x.a,i:x.i,s:x.s,v:v}));}catch(e){}});"
           "var d=null;try{d=JSON.parse(S.getItem(K)||'null');S.removeItem(K);}catch(e){}"
           "if(!d||!/[?&]err=/.test(location.search)||Date.now()-d.t>1800000)return;"
           "var x=L.filter(function(y){return y.a===d.a&&y.i===d.i&&y.s===d.s;})[0]||(Z&&L.filter(function(y){return y.a===d.a&&id(y.s)===id(d.s)"
           "&&d.v.every(function(r){return !W.test(r[0])||y.f.elements[r[0]];});})[0]);if(!x)return;"
           "var q={},c={},n=0;d.v.forEach(function(r){if(r[1]==='c')c[r[0]+'\\u0000'+r[2]]=r[3];else (q[r[0]]=q[r[0]]||[]).push(r);});"
           "Array.prototype.forEach.call(x.f.elements,function(e){if(!ok(e)||(Z&&(x.f.id!=='sf'&&!W.test(e.name)&&!(x.s===d.s&&/^[uq]\\d+$/.test(e.name)))))return;var t=e.type,ch=false;"
           "if(t==='radio'||t==='checkbox'){var k=e.name+'\\u0000'+e.value;if(k in c&&e.checked!==c[k]){e.checked=c[k];ch=true;}}"
           "else{var r=(q[e.name]||[]).shift();if(!r)return;"
           "if(r[1]==='m'){Array.prototype.forEach.call(e.options,function(o){o.selected=r[2].indexOf(o.value)>=0;});ch=true;}"
           "else if(e.value!==r[2]){e.value=r[2];ch=true;}}"
           "if(ch){n++;['input','change'].forEach(function(z){e.dispatchEvent(new Event(z,{bubbles:true}));});}});"
           "if(n){for(var w=x.f.parentNode;w;w=w.parentNode)if(w.tagName==='DETAILS')w.open=true;"
           "var fl=document.querySelector('main>.flash.f-err');if(fl){var p=document.createElement('div');p.className='small keep-note';"
           "p.textContent=Z?'적던 글만 되살렸습니다. 고르는 값은 지금 값입니다.':'적던 값을 되살렸습니다. 고친 뒤 다시 저장합니다.';fl.appendChild(p);}}"
           "})();</script>")


def page(title: str, body: str, active: str = "", sub: str = "") -> bytes:
    sub = sub or getattr(_req, "sub", "")
    try:
        body = gloss().html(body)
    except Exception:
        pass
    menu = [("/todo", "할 일", "todo", "사람이 정할 일의 목록"),
            ("/second", "2차 판정", "second", "1차 판정한 것을 다른 사람이 다시 보는 곳: 내가 볼 것, 오간 제안, 전체 표(모두 볼 수 있음)"), ("/board", "사건판", "home", "사건마다 절차와 글 씬의 장면칸"),
            ("/u", "의궤", "u", "의궤 원문을 면마다"), ("/n", "노드", "n", "원문 속 사람, 물건, 장소, 의례의 목록"),
            ("/sources", "근거목록", "sources", "근거로 쓸 수 있는 자료(사전 항목, 의궤 기사, 해제)의 목록과 찾기"),
            ("/papers", "참고 논문", "papers", "판정에 참고할 논문의 색인(근거가 아닌 참고)"),
            ("/kg", "결과", "kg", "골든 셋 보기와 내려받기"), ("/admin", "관리", "admin", "올림 묶음, 결정 기록, 건의"),
            ("/help", "도움말", "help", "쓰는 법"), ("/help/terms", "낱말 풀이", "terms", "이 작업실에서 쓰는 낱말의 뜻")]
    nav = "".join(f"<a href='{U(p)}' class='{'on' if k == active else ''}' title='{E(tip)}'>{E(t)}</a>" for p, t, k, tip in menu)
    n_todo = ""
    try:
        its_ = todo_items()
        cnt = sum(need_n(its_, k) for k in its_ if k != "2차") + sum(map(second_ui().may_rejudge, its_["2차"]))
        n_second = second_ui().my_n()
        if n_second:
            nav = nav.replace(">2차 판정<", f">2차 판정 <span class='badge' data-sc-left='all' title='내가 볼 것, 내게 온 제안, 답이 온 내 제안의 수'>{n_second}</span><", 1)
        n_todo = f" <span class='badge'>{cnt}</span>" if cnt else ""
    except Exception:
        pass
    flash = ""
    if q("ok"):
        flash += f"<div class='flash f-ok{' toast' if _req.path == '/todo' else ''}'>{E(q('ok'))}</div>"
    if q("err"):
        flash += f"<div class='flash f-err'>{E(q('err'))}</div>"
    if getattr(_req, "warn", ""):
        flash += f"<div class='flash f-warn'>{E(_req.warn)}</div>"
    flash += _req.__dict__.pop("donebox", "")
    who = me()
    user = (f"<span>{E(who)}</span><form method='post' action='{U('/logout')}' style='display:inline'>"
            f"<input type='hidden' name='csrf' value='{E(csrf())}'><button style='padding:2px 8px'>나가기</button></form>") if who else ""
    exp = app().exporter
    dirty = " <span class='badge b-wait' title='그래프 파일을 다시 뽑는 중입니다'>그래프 갱신 중</span>" if exp and exp.dirty() else ""
    fb = (f"<details class='fb card' style='padding:6px 10px;margin:0'><summary>건의</summary>"
          f"<form method='post' action='{U('/feedback')}'><input type='hidden' name='csrf' value='{E(csrf())}'>"
          f"<input type='hidden' name='page' value='{E(_req.page)}'><textarea name='text' placeholder='이 화면에 대한 건의' required></textarea>"
          f"<button>보내기</button></form></details>") if who else ""
    html_ = (f"<!doctype html><html lang='ko'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
             f"<meta name='referrer' content='no-referrer'><title>{E(title)} · {E(app().title)}</title><style>{CSS}</style></head><body>"
             + ("<div class='stick'>" if sub else "")
             + f"<header class='top'><a class='brand' href='{U('/')}' title='첫 화면: 일의 흐름과 지금 차례'>{E(app().title)}</a>{nav.replace('>할 일<', '>할 일' + n_todo + '<', 1)}"
             f"<span class='sp'></span>{dirty}<span class='small' style='color:#cbd5e4'>v{VERSION}</span>{user}</header>"
             + (f"{sub}</div>" if sub else "") +
             f"<main>{flash}{body}</main>{fb}{KEEP_JS}</body></html>")
    return html_.encode("utf-8")


def badge(text: str, cls: str = "") -> str:
    return f"<span class='badge {cls}'>{E(text)}</span>"


GM_IN, GM_LATER, GM_NO = "골든 셋에 들어감", "골든 셋에 들면 함께 들어감", "골든 셋에 들어가지 않음"
GM_NOUN = {"stmt": "줄", "node": "노드", "exemplar": "사료 기준", "scene": "씬"}
GM_OLD = "값을 바꾸면 앞서 그 값에 적은 메모는 골든 셋에서 빠집니다."


def gold_memo(target: str = "", drop: str = "", merge: bool = False, pre: str = "") -> str:
    noun = GM_NOUN.get(target.partition(":")[0], "")
    if merge:
        b, note = badge(GM_LATER, "b-wait"), "합쳐 받는 노드가 골든 셋에 있으면 그 노드의 메모로 들어갑니다"
    elif not noun:
        b, note = badge(GM_NO, "b-off"), "웹의 기록에만 남습니다"
    else:
        try:
            on = target in GS.held(app().st, build(app().st))
        except Exception:
            on = False
        b = badge(GM_IN, "b-ok") if on else badge(GM_LATER, "b-wait")
        note = "사람_메모 칸에 이름 없이 글 그대로" if on else f"이 {josa(noun, '은/는')} 지금 골든 셋에 없습니다. 들게 되면 메모도 사람_메모 칸에 글 그대로 들어갑니다"
        if drop:
            note += f". {drop} 빠지므로 들어가지 않습니다"
    return f"<div class='gm'>{pre}{b} <span class='small'>{note}</span></div>"


def appr_badge(v: str) -> str:
    return badge(v or "승인 대기", {"승인": "b-ok", "거부": "b-no"}.get(v or "", "b-wait"))


def dbl_state(tab: str, oid: str) -> dict:
    st = app().st
    r = st.one(f"SELECT approval, extra FROM {tab} WHERE id = ?", oid)
    ex = (loads(r["extra"], {}) or {}) if r else {}
    dg = acts.exemplar_digest(st.q, oid) if tab == "exemplar" else acts.scene_digest(st.q, oid)
    c1 = acts.first_check(ex, dg)
    old = ex.get("check1") if ex.get("check1") and c1 is None else None
    return {"approval": (r["approval"] if r else "") or "승인 대기", "c1": c1, "stale": old, "checks": ex.get("checks") or []}


def _when(at: str) -> str:
    return (at or "")[:16].replace("T", " ")


def dbl_badge(tab: str, oid: str) -> str:
    d = dbl_state(tab, oid)
    if d["approval"] == "승인" and d["checks"]:
        return appr_badge("승인") + f" <span class='small'>따로 확인한 두 사람: {E(', '.join(c.get('by', '') for c in d['checks']))}</span>"
    if d["c1"]:
        return appr_badge(d["approval"]) + " " + badge(f"첫 확인 1/2: {d['c1'].get('by', '')}", "b-wait")
    return appr_badge(d["approval"])


def dbl_controls(tab: str, oid: str, first_label: str, second_label: str, disabled: bool = False) -> tuple[str, str]:
    d = dbl_state(tab, oid)
    dis = " disabled" if disabled else ""
    if d["approval"] == "승인":
        who = ", ".join(c.get("by", "") for c in d["checks"]) or "기록 없음"
        return (f"<p class='xprog'>승인되었습니다(따로 확인한 두 사람: {E(who)}). 다시 볼 까닭이 있으면 사유를 적고 거부합니다.</p>", "")
    if d["c1"] and d["c1"].get("by") == me():
        return (f"<p class='flash f-warn'>내가 첫 확인(1/2)을 했습니다({E(_when(d['c1'].get('at', '')))}). "
                f"두 번째 확인은 다른 사람이 따로 보고 합니다(두 사람 확인).</p>",
                "<button class='pri' disabled>두 번째 확인은 다른 사람이</button>")
    if d["c1"]:
        return (f"<p class='xprog'>{E(d['c1'].get('by', ''))}님이 첫 확인(1/2)을 했습니다({E(_when(d['c1'].get('at', '')))}). "
                f"따로 보고 맞으면 두 번째 확인을 누릅니다. 이것으로 승인됩니다.</p>",
                f"<button class='pri' name='ok' value='1'{dis}>{E(second_label)}</button>")
    stale = (f" {E(d['stale'].get('by', ''))}님의 첫 확인({E(_when(d['stale'].get('at', '')))}) 뒤 내용이 바뀌어, 첫 확인부터 다시 합니다."
             if d["stale"] else "")
    return (f"<p class='xprog'>승인은 서로 다른 두 사람이 따로 확인해야 끝납니다(두 사람 확인). 지금 누르면 첫 확인(1/2)으로 적히고, "
            f"다른 사람이 한 번 더 확인하면 승인됩니다.{stale}</p>",
            f"<button class='pri' name='ok' value='1'{dis}>{E(first_label)}</button>")


def state_badge(s: str) -> str:
    return badge(s, {"정식": "b-ok", "초안": "b-draft", "제안": "b-prop", "합쳐짐": "", "버림": "b-no", "확인": "b-ok",
                     "거부": "b-no"}.get(s, ""))


def gloss() -> HJ.Gloss:
    g = getattr(_req, "gloss", None)
    if g is None:
        rows = app().st.q("SELECT name, hanja, extra FROM node WHERE state NOT IN ('합쳐짐', '버림')")
        g = HJ.Gloss([(r["name"], HJ.node_hanja(r["name"], r["hanja"] or "", (loads(r["extra"], {}) or {}).get("orig") or []))
                      for r in rows])
        _req.gloss = g
    return g


def node_nh(nid: str) -> tuple[str, str]:
    r = app().st.one("SELECT name, hanja, extra FROM node WHERE id = ?", nid)
    if r is None:
        s = app().st.one("SELECT title FROM scene WHERE id = ?", nid)
        return (s["title"] if s else nid), ""
    return r["name"], HJ.node_hanja(r["name"], r["hanja"] or "", (loads(r["extra"], {}) or {}).get("orig") or [])


def node_name(nid: str) -> str:
    n, h = node_nh(nid)
    return n + (f"({h})" if h else "")


def nchip(nid: str, href: str | None = None) -> str:
    n, h = node_nh(nid)
    if h:
        inner = f"<b>{E(n)}</b><span class='hj'>{E(h)}</span>"
    else:
        try:
            parts = gloss().inline(n)
        except Exception:
            parts = [(n, "")]
        inner = "<b>" + "".join(E(a) + (f"<span class='hj'>{E(b)}</span>" if b else "") for a, b in parts) + "</b>"
    if href is None:
        return f"<span class='nd' title='{E(nid)}'>{inner}</span>"
    return f"<a class='nd' href='{href}' title='{E(nid)}'>{inner}</a>"


def nlink(nid: str, show_id: bool = True) -> str:
    if app().st.one("SELECT 1 FROM scene WHERE id = ?", nid):
        x = app().st.one("SELECT exemplar FROM scene WHERE id = ?", nid)
        xs = loads(x["exemplar"], []) or []
        return nchip(nid, U('/x/' + xs[0]) if xs else '#')
    ex = app().st.one("SELECT id FROM exemplar WHERE node = ?", nid)
    if ex:
        return nchip(nid, U('/x/' + ex['id']))
    return f"{nchip(nid, U('/n/' + urllib.parse.quote(nid)))}" + (f" <span class='small mono'>{E(nid)}</span>" if show_id else "")


def doubts_of(*targets: str) -> list:
    if not targets:
        return []
    ph = ",".join("?" * len(targets))
    return app().st.q(f"SELECT * FROM doubt WHERE target IN ({ph}) AND state = '열림' ORDER BY id", *targets)


EXPERT_LAB = SECOND.REVIEW


def expert_html(*targets: str) -> str:
    marks = acts.expert_marks(app().st.q)
    if not marks:
        return ""
    ts = list(targets)
    for t in targets:
        if t.startswith("exemplar:"):
            ts.append(f"node:{app().st.val('SELECT node FROM exemplar WHERE id = ?', t[9:], default='')}")
    got = {m["id"]: m for t in ts for m in marks.get(t, [])}

    def tail(k: int, m: dict) -> str:
        if m["second"]:
            return f"<a class='small' href='{U(second_ui().href(m['target']))}'>2차 판정 보기</a>"
        return (f"<a class='small' href='{U('/d/의심/doubt:' + str(k))}'>남긴 의심 보기</a>"
                f"<details><summary class='small'>무엇이 의심스러웠나</summary><p class='small' style='margin:2px 0'>{E(m['text'])}</p></details>")
    return "".join(
        f"<div class='doubt expert'>{badge(EXPERT_LAB, 'b-doubt')} <span style='white-space:pre-wrap'>{E(m['why'])}</span> "
        f"<span class='small'>({E(m['by'])})</span> {tail(k, m)}</div>"
        for k, m in sorted(got.items()))


def expert_badge(marks: dict, sid: int) -> str:
    return "".join(f" <a class='badge b-doubt' href='{U('/d/의심/doubt:' + str(m['id']))}' title='{E(m['why'])}'>{EXPERT_LAB}</a>"
                   for m in marks.get(f"stmt:{sid}", []))


def expert_held(target: str) -> bool:
    return badge(GM_IN, "b-ok") in expert_memo(target)


def expert_memo(target: str) -> str:
    st = app().st
    if target.startswith("clash:"):
        r_ = st.one("SELECT a, b FROM clash WHERE id = ?", num(target[6:]))
        two = [f"stmt:{x}" for x in ((r_["a"], r_["b"]) if r_ else ()) if x]
        try:
            n = len(GS.held(st, build(st)) & set(two))
        except Exception:
            n = 0
        return (f"<div class='gm'>{badge(GM_IN, 'b-ok') if n else badge(GM_LATER, 'b-wait')} <span class='small'>"
                + (f"이 짝의 진술 {n}개의 전문가_검수 칸에 이름 없이 글 그대로" if n else
                   "이 짝의 진술은 지금 골든 셋에 없습니다. 들게 되면 이 글도 그 줄의 전문가_검수 칸에 그대로 들어갑니다") + "</span></div>")
    t = f"scene:{target[5:].partition('/')[0]}" if target.startswith("cell:") else target
    for _ in range(9):
        to = st.val("SELECT replaced_by FROM node WHERE id = ? AND state = '합쳐짐'", t[5:], default="") if t.startswith("node:") else ""
        if not to:
            break
        t = f"node:{to}"
    noun = {**GM_NOUN, "source": "근거 자료"}.get(t.partition(":")[0], "")
    if not noun:
        return f"<div class='gm'>{badge(GM_NO, 'b-off')} <span class='small'>골든 셋에 줄이 없는 대상이라 웹의 화면에만 남습니다</span></div>"
    try:
        on = t in GS.held(st, build(st))
    except Exception:
        on = False
    return (f"<div class='gm'>{badge(GM_IN, 'b-ok') if on else badge(GM_LATER, 'b-wait')} <span class='small'>"
            + ("전문가_검수 칸에 이름 없이 글 그대로" if on else
               f"이 {josa(noun, '은/는')} 지금 골든 셋에 없습니다. 들게 되면 이 글도 전문가_검수 칸에 그대로 들어갑니다") + "</span></div>")


def doubts_html(*targets: str, form: bool = True) -> str:
    rows = doubts_of(*targets)
    out = expert_html(*targets)
    for d in rows:
        out += (f"<div class='doubt'><b>의심</b> <span class='small'>({E(d['by'])})</span> {E(d['text'])} "
                f"<a href='{U('/d/의심/doubt:' + str(d['id']))}'>풀기</a>{quotes_tr(d['text'])}</div>")
    if form and targets:
        out += (f"<details><summary>의심 달기</summary><form method='post' action='{U('/act')}'>{hidden('doubt_add')}"
                f"<input type='hidden' name='target' value='{E(targets[0])}'>{gold_memo()}<textarea name='text' placeholder='무엇이 의심스러운지'></textarea>"
                f"<button>달기</button></form></details>")
    return out


HINT_SUMMARY = "힌트 보기 (정 모르겠을 때 참고하는 LLM의 답)"


def hint_of(target: str, *rows: str) -> dict | None:
    for r_ in dict.fromkeys(x for x in rows if x):
        h = app().st.one("SELECT * FROM hint WHERE target = ? AND row = ? AND kind = '답'", target, r_)
        if h is not None:
            ev = loads(h["evidence"], []) or []
            return {"answer": h["answer"] or "", "why": h["why"] or "", "evidence": ev if isinstance(ev, list) else [ev],
                    "by": h["by"] or ""}
    return None


def hint_ev(x) -> str:
    if not isinstance(x, dict):
        return f"<li>{E(str(x))}</li>"
    pid, quote, src, u_ = (str(x.get(k) or "") for k in ("passage", "quote", "src", "url"))
    parts = ([page_link(pid)] if pid else []) + ([f"<span class='mono small'>{E(src)}</span>"] if src and not pid else [])
    if quote:
        parts.append(f"「{E(quote)}」")
    if u_:
        parts.append(f"<a href='{H(u_)}' target='_blank' rel='noopener'>열기</a>")
    if x.get("note"):
        parts.append(f"<span class='small'>{E(str(x['note']))}</span>")
    return "<li>" + " ".join(parts) + (tr_line(pid, quote) if pid and quote else "") + "</li>"


def hint_box(target: str, rows, draft: dict | None = None, more: str = "") -> str:
    h = hint_of(target, *rows)
    if h is None and draft and any(draft.get(k) for k in ("answer", "why", "evidence")):
        h = draft
    if h is None and not more:
        inner = "<p class='small'>이 항목에는 아직 힌트가 없습니다.</p>"
    else:
        h = h or {}
        ans, why, evs = h.get("answer") or "", (h.get("why") or "").strip(), h.get("evidence") or []
        inner = (f"<p class='hans'>LLM의 답: <b>{E(ans) if ans else '따로 적지 않았습니다'}</b></p><h4>선택 까닭</h4>"
                 + (f"<p class='hwhy'>{E(why)}</p>{quotes_tr(why)}" if why else "<p class='small'>적힌 까닭이 없습니다.</p>")
                 + "<h4>근거 자리</h4>"
                 + (f"<ul class='tight'>{''.join(hint_ev(x) for x in evs)}</ul>" if evs else
                    ("" if more else "<p class='small'>적힌 근거 자리가 없습니다.</p>"))
                 + more
                 + (f"<p class='small' style='margin-bottom:0'>낸 이: {E(h['by'])}</p>" if h.get("by") else ""))
    return f"<details class='hint'><summary>{HINT_SUMMARY}</summary>{inner}</details>" + paper_box(target, rows)


PAPER_SUMMARY = "힌트 2 보기 (이 판정에 도움이 될 논문, 근거가 아닌 참고)"


def paper_hint_of(target: str, *rows: str) -> dict | None:
    for r_ in dict.fromkeys(x for x in rows if x):
        h = app().st.one("SELECT * FROM hint WHERE target = ? AND row = ? AND kind = '논문'", target, r_)
        if h is not None:
            ps = loads(h["evidence"], []) or []
            return {"papers": [x for x in (ps if isinstance(ps, list) else []) if isinstance(x, dict)],
                    "diff": h["why"] or "", "by": h["by"] or ""}
    return None


def paper_anchor(pid: str) -> str:
    return "pp-" + pid


def paper_cite(pid: str, r=None) -> str:
    r = r if r is not None else app().st.one("SELECT * FROM paper WHERE id = ?", pid)
    if r is None:
        return f"<span class='mono small'>{E(pid)}</span> <span class='small'>(논문 색인에 없음)</span>"
    who = " ".join(x for x in (r["author"] or "", r["year"] or "") if x)
    return (f"<a href='{U('/papers')}#{E(urllib.parse.quote(paper_anchor(pid)))}'>{E(who)}{' ' if who else ''}"
            f"「{E(r['title'] or pid)}」</a>")


def paper_aks(a: dict) -> str:
    pid = str(a.get("passage") or "")
    art = re.sub(r"^K\d+_", "", pid.split(":")[0])
    li = hint_ev({"passage": pid, "quote": str(a.get("quote") or "")})
    return li.replace("<li>", f"<li><span class='mono small'>{E(art)}</span> ", 1) if art and art != pid.split(":")[0] else li


def paper_box(target: str, rows) -> str:
    h = paper_hint_of(target, *rows)
    if h is None or not h["papers"]:
        return ""
    lis = ""
    for x in h["papers"]:
        pid = str(x.get("paper") or "")
        aks = [a for a in (x.get("aks") or []) if isinstance(a, dict) and a.get("passage")]
        lis += (f"<li class='hpap'><div>{paper_cite(pid)}"
                + (f" <span class='small'>{E(str(x['page']))}</span>" if x.get("page") else "") + "</div>"
                + (f"<div><span class='hk'>다루는 것</span> {E(str(x['about']))}</div>" if x.get("about") else "")
                + (f"<div><span class='hk'>닿는 판정 항목</span> {E(str(x['question']))}</div>" if x.get("question") else "")
                + (f"<div><span class='hk'>가리키는 원문 면</span><ul class='tight'>"
                   f"{''.join(paper_aks(a) for a in aks)}</ul></div>" if aks else "")
                + "</li>")
    inner = ((f"<p class='hdiff'><b>힌트 1과 다른 점</b>: {E(h['diff'])}</p>" if h["diff"] else "")
             + f"<ul class='hpaps'>{lis}</ul>"
             + f"<p class='small'>논문은 연구자의 해석이라 근거가 아닙니다. 값은 원문 면을 직접 보고 정합니다. "
               f"<a href='{U('/papers')}'>논문 색인 보기</a></p>"
             + (f"<p class='small' style='margin-bottom:0'>낸 이: {E(h['by'])}</p>" if h["by"] else ""))
    return f"<details class='hint hint2'><summary>{PAPER_SUMMARY}</summary>{inner}</details>"


def draft_ev(dr: dict) -> list:
    src = dr.get("src")
    if not src:
        return []
    return [x if isinstance(x, dict) else {"src": str(x)} for x in (src if isinstance(src, list) else [src])]


def hidden(act: str, nxt: str | None = None, *of: str) -> str:
    of = of or ((_req.of,) if getattr(_req, "of", "") else ())
    seen = SECOND.stamp(app().st, act, *of) if of else ""
    cur = getattr(_req, "cur", "")
    auto = cur and nxt is not None and nxt == getattr(_req, "nxt_auto", None)
    return (f"<input type='hidden' name='csrf' value='{E(csrf())}'><input type='hidden' name='act' value='{E(act)}'>"
            f"<input type='hidden' name='next' value='{E(nxt if nxt is not None else _req.page)}'>"
            + (f"<input type='hidden' name='cur' value='{E(cur)}'>" if cur else "")
            + (f"<input type='hidden' name='auto_row' value='{E(_req.row)}'>" if auto else "")
            + (f"<input type='hidden' name='seen' value='{E(seen)}'><input type='hidden' name='at' value='{E(_req.page)}'>" if seen else ""))


def ex_banner() -> str:
    if "장서각센터" in RIGHTS.excluded(app().st):
        return "<p class='flash f-warn'>장서각센터의 이용 조건이 제외라, 이 원문은 근거로 쓰지 않습니다(읽기만).</p>"
    return ""


def ex_note(n: int) -> str:
    return f"<div class='small'>이용 조건이 제외인 DB의 근거 {n}개는 쓰지 않습니다.</div>" if n else ""


NOQ_BADGE = ("<span class='badge b-wait' title='근거에는 원문 구절(인용)을 적습니다. 같은 키와 면으로 인용을 적어 다시 더하면 채워집니다'>"
             "원문 인용 없음</span>")


def ev_list(sid: int, hl: bool = True, compact: bool = False, same: set | None = None) -> str:
    rows = app().st.q("SELECT * FROM stmt_ev WHERE stmt = ? ORDER BY kind, src", sid)
    exd = RIGHTS.excluded(app().st)
    hid = sum(1 for r in rows if RIGHTS.src_db(r["src"]) in exd)
    rows = [r for r in rows if RIGHTS.src_db(r["src"]) not in exd]
    out = []
    for r in rows:
        so = app().st.one("SELECT title, db, url FROM source WHERE key = ?", r["src"])
        title = (so["title"] if so else "") or r["src"]
        where = ""
        if r["passage"]:
            p = app().st.one("SELECT record, article, page FROM passage WHERE id = ?", r["passage"])
            if p:
                rec = p["record"].replace("JSK_WA_", "")
                art = p["article"].replace("JSK_WA_", "")
                where = (f" <a href='{U(f'/u/{rec}/{art}')}?hl={sid}#p-{E(p['page'])}'>{E(p['page'])}면</a>")
                if same and r["passage"] in same:
                    where += " " + badge("묘사와 같은 면", "b-same")
        q_ = f"<div class='small'>「{E((r['quote'] or '')[:80])}{'…' if len(r['quote'] or '') > 80 else ''}」</div>" if r["quote"] else ""
        if r["quote"] and r["passage"]:
            q_ += tr_line(r["passage"], r["quote"])
        if r["kind"] == "근거" and not (r["quote"] or "").strip():
            q_ = " " + NOQ_BADGE
        if compact:
            short = re.sub(r"\s*\([^()]*\)", "", title).strip() or title
            kind_ = (badge(r["kind"]) + " ") if r["kind"] != "근거" else ""
            nopage = (" <span class=small>(책 전체, 면을 짚지 않음)</span>" if so is None or so["db"] == "장서각센터"
                      else (f" <a href='{H(so['url'])}' target='_blank' rel='noopener'>열기</a>" if so["url"] else ""))
            out.append(f"<li>{kind_}{E(short)}{where or nopage}{q_}</li>")
            continue
        out.append(f"<li>{badge(r['kind'])} <span class='mono'>{E(r['src'])}</span> {E(title)}{where}{q_}</li>")
    return ("<ul class='tight'>" + "".join(out) + "</ul>" if out else "<span class='small'>근거 없음</span>") + ex_note(hid)


def mark_text(text: str, spans: list[tuple[int, int, str, str]]) -> str:
    out, pos = [], 0
    for a, b, cls, title in sorted(spans):
        if a < pos or a >= b:
            continue
        out.append(E(text[pos:a]))
        tag = "mark" if cls in ("hl", "nm", "trq") else "span"
        out.append(f"<{tag} class='{E(cls)}' title='{E(title)}'>{E(text[a:b])}</{tag}>")
        pos = b
    out.append(E(text[pos:]))
    return "".join(out)


def quote_spans(text: str, quote: str) -> list[tuple[int, int]]:
    parts = [x for x in re.split(r"…|\.\.\.", quote or "") if TN.key(x)]
    if len(parts) > 1:
        return sorted({sp for x in parts for sp in quote_spans(text, x)})
    f, idx = TN.flat(text)
    qq = TN.key(quote or "")
    if not qq:
        return []
    for n in (len(qq), 40, 24, 12, 6):
        if n > len(qq):
            continue
        k = f.find(qq[:n])
        if k >= 0:
            m = n
            while k + m < len(f) and m < len(qq) and f[k + m] == qq[m]:
                m += 1
            return [(idx[k], idx[k + m - 1] + 1)]
        k = f.find(qq[-n:])
        if k >= 0:
            return [(idx[k], idx[k + n - 1] + 1)]
    return []


def find_all(text: str, term: str) -> list[tuple[int, int]]:
    f, idx = TN.flat(text)
    out, k = [], f.find(term) if term else -1
    while k >= 0:
        out.append((idx[k], idx[k + len(term) - 1] + 1))
        k = f.find(term, k + len(term))
    return out


CELLS_NOTE = ("칸 색은 기계가 센 값입니다. 에이전트 초안 진술도 셉니다. 칸 안의 \"확인 a/b\"는 그 칸의 진술 b개 가운데 "
              "사람이 맞음으로 확인했거나 판정한 것이 a개라는 뜻입니다(틀림, 거부한 진술은 b에 들지 않음). "
              "\"근거 n\"은 진술 수나 면 수가 아니라 서로 다른 근거목록 항목의 수입니다(이 웹의 의궤는 기사 하나가 한 항목).")
CELL_Q: dict[str, str] = {}
CELL_STATE_MEAN: dict[str, str] = {}


def cells_html(v: dict, sid: str, link: bool = True) -> str:
    r = v["report"]["scenes"].get(sid)
    if not r:
        return ""
    ids = sorted({i for c in golden.CELLS for i in r.get("칸_진술", {}).get(c, [])})
    seen_ = {x["id"]: x["state"] for x in app().st.q(f"SELECT id, state FROM stmt WHERE id IN ({','.join('?' * len(ids)) or 'NULL'})", *ids)}
    out = []
    for c in golden.CELLS:
        st = r["칸_자세히"][c]["상태"]
        lab = r["칸"][c]
        cids = r.get("칸_진술", {}).get(c, [])
        n_ok = sum(1 for i in cids if seen_.get(i) == "확인")
        if st in golden.HUMAN_STATES:
            sub, tip = "사람이 닫음", f"{lab}: 사람이 정한 값"
        elif cids:
            sub, tip = f"확인 {n_ok}/{len(cids)}", f"{lab}: 진술 {len(cids)}개 가운데 사람이 확인한 것 {n_ok}개(나머지는 에이전트 초안)"
        elif st in ("있음", "추정"):
            sub, tip = "진술 없음", lab
        else:
            sub, tip = "", lab
        inner = f"<b>{E(c)}</b>{E(lab)}" + (f"<span class='csub'>{E(sub)}</span>" if sub else "")
        if link and st in ("비어 있음", "근거 없음"):
            inner = f"<a href='{U(f'/d/장면칸/cell:{sid}/{c}')}'>{inner}</a>"
        out.append(f"<div class='cell {CELL_CLASS.get(st, '')}' title='{E(tip)}'>{inner}</div>")
    return "<div class='cells'>" + "".join(out) + "</div>"


def source_use(st) -> dict[str, dict]:
    used: dict[str, dict] = {}
    for r in st.q("SELECT e.src, COUNT(DISTINCT e.stmt) n FROM stmt_ev e JOIN stmt s ON s.id = e.stmt "
                  "WHERE e.kind = '근거' AND s.state != '거부' GROUP BY e.src"):
        used.setdefault(r["src"], {"n": 0, "xs": []})["n"] = r["n"]
    for x in st.q("SELECT id, sources FROM exemplar ORDER BY id"):
        for s_ in loads(x["sources"], []) or []:
            if s_.get("key"):
                used.setdefault(s_["key"], {"n": 0, "xs": []})["xs"].append((x["id"], s_.get("no"), s_.get("level") or ""))
    for k_ in P.parents(st.q):
        used.setdefault(k_, {"n": 0, "xs": []})
    out: dict[str, dict] = {}
    for k in sorted(used):
        r = st.one("SELECT key, db, title, level, period, extra FROM source WHERE key = ?", k)
        if r is not None:
            out[k] = {"title": r["title"], "db": r["db"], "level": r["level"] or "", "period": r["period"] or "",
                      "human": (loads(r["extra"], {}) or {}).get("사람"), **used[k]}
    return out


def todo_items() -> dict[str, list[dict]]:
    a = app()
    st = a.st
    cache = getattr(_req, "todo", None)
    if cache is not None:
        return cache
    v = build(st)
    items: dict[str, list[dict]] = {k: [] for k in ROW_ORDER}
    code_scene = {s["code"]: sid for sid, s in v["scenes"].items()}
    open_d = {}
    for d in st.q("SELECT target, COUNT(*) n FROM doubt WHERE state = '열림' GROUP BY target"):
        open_d[d["target"]] = d["n"]
    exd = sorted(RIGHTS.excluded(st))
    exq = f" AND substr(e.src, 1, instr(e.src || ':', ':') - 1) NOT IN ({','.join('?' * len(exd))})" if exd else ""
    for r in st.q("SELECT s.id, s.s, s.o, s.owner, s.draft, s.extra, (SELECT n.state FROM node n WHERE n.id = s.o) ostate "
                  "FROM stmt s WHERE s.rel = 'ekc:depicts' AND "
                  f"(s.judge IS NULL OR s.judge = '') AND s.state != '거부' AND EXISTS(SELECT 1 FROM stmt_ev e WHERE e.stmt = s.id{exq}) "
                  "ORDER BY s.owner, s.id", *exd):
        sid = code_scene.get(r["owner"], "")
        obs_ = str((loads(r["extra"], {}) or {}).get("obs") or "")
        what_ = obs_.rsplit(" / ", 1)[-1].strip() if " / " in obs_ else ""
        what_ = what_.rsplit("의 ", 1)[-1] if "의 " in what_ else ("" if TN.key(what_) == TN.key(node_name(r["o"])) else what_)
        items["D1"].append({"t": f"stmt:{r['id']}", "title": f"{node_name(r['o'])}" + (f" ({what_})" if what_ else ""), "scene": sid,
                            "html": f"{nchip(r['o'])}" + (f" <span class='small'>{E(what_)}</span>" if what_ else ""),
                            "doubt": open_d.get(f"stmt:{r['id']}", 0),
                            "prop": r["ostate"] == "제안"})
    for r in st.q("SELECT id, name, sub, state FROM node WHERE state IN ('제안', '초안') ORDER BY id"):
        row = "B3" if r["state"] == "제안" else "B1"
        items[row].append({"t": f"node:{r['id']}", "title": f"{r['name']} ({r['sub']})", "scene": "",
                           "html": f"{nchip(r['id'])} <span class='small'>({E(r['sub'])})</span>",
                           "doubt": open_d.get(f"node:{r['id']}", 0)})
    x_scenes: dict[str, list[str]] = {}
    for sid_, s_ in sorted(v["scenes"].items()):
        for x in (loads(s_["exemplar"], []) or []):
            x_scenes.setdefault(x, []).append(sid_)
    linked = set(x_scenes)
    left = x_left(st)
    for r in st.q("SELECT id, title, approval, extra FROM exemplar ORDER BY id"):
        xid = r["id"]
        it = {"t": f"exemplar:{xid}", "title": r["title"], "scene": (x_scenes.get(xid) or [""])[0],
              "scenes": x_scenes.get(xid, []), "doubt": open_d.get(f"exemplar:{xid}", 0)}
        opt = "" if xid in linked else "씬 없음, 골든 셋에 필요 없음"
        if opt:
            it["opt"] = True
        c1 = acts.first_check(r["extra"], acts.exemplar_digest(st.q, xid))
        it["c1by"] = (c1 or {}).get("by", "")
        if left.get(xid):
            items["줄"].append({**it, "note": f"안 본 줄 {left[xid]}" + (f", {opt}" if opt else "")})
        elif r["approval"] != "승인":
            items["B4"].append({**it, **({"note": opt} if opt else {})})
    for k_ in ("줄", "B4"):
        items[k_].sort(key=lambda i: bool(i.get("opt")))
    for r in st.q("SELECT s.id, s.s, s.rel, s.o, s.owner, s.aspect FROM stmt s WHERE s.state = '초안' AND ((s.owner IS NULL OR s.owner = '') "
                  "OR (s.rel = 'tric:reenacts' AND s.owner IN (SELECT code FROM scene) "
                  f"AND EXISTS(SELECT 1 FROM stmt_ev e WHERE e.stmt = s.id AND e.kind = '근거'{exq}))) ORDER BY s.id", *exd):
        asp_ = f" ({r['aspect']})" if r["owner"] and r["aspect"] else ""
        items["C1"].append({"t": f"stmt:{r['id']}", "title": f"{node_name(r['s'])} {REL_KO.get(r['rel'], r['rel'])} {node_name(r['o'])}{asp_}",
                            "html": f"{nchip(r['s'])} {E(REL_KO.get(r['rel'], r['rel']))} {nchip(r['o'])}"
                                    + (f" <span class='small'>{E(asp_.strip())}</span>" if asp_ else ""),
                            "scene": code_scene.get(r["owner"] or "", ""), "doubt": open_d.get(f"stmt:{r['id']}", 0)})
    for sid, s in sorted(v["scenes"].items()):
        if not (loads(s["extra"], {}) or {}).get("desc_check"):
            items["B5"].append({"t": f"scene:{sid}", "title": s["title"], "scene": sid})
        if s["missing_state"] != "확인" or WEAVE.missing_left(v, sid):
            items["D4"].append({"t": f"scene:{sid}", "title": s["title"], "scene": sid})
        rep = v["report"]["scenes"].get(sid)
        if rep:
            for c in golden.CELLS:
                if rep["칸_자세히"][c]["상태"] in ("비어 있음", "근거 없음"):
                    items["장면칸"].append({"t": f"cell:{sid}/{c}", "title": f"{s['title']}: {c} 칸", "scene": sid})
        if (s["approval"] or "") != "승인":
            c1 = acts.first_check(st.val("SELECT extra FROM scene WHERE id = ?", sid), acts.scene_digest(st.q, sid))
            items["E1"].append({"t": f"scene:{sid}", "title": s["title"], "scene": sid,
                                "mach": "조건 채움" if not scene_unmet(v, sid) else f"못 채운 조건 {len(scene_unmet(v, sid))}",
                                "c1by": (c1 or {}).get("by", "")})
    for r in st.q("SELECT db, title FROM dbinfo WHERE rights IS NULL OR rights = '' ORDER BY db"):
        items["A1"].append({"t": f"db:{r['db']}", "title": r["title"] or r["db"], "scene": ""})
    for k_, r in source_use(st).items():
        if r["db"] in exd or r["human"]:
            continue
        items["A2"].append({"t": f"source:{k_}", "title": r["title"] or k_, "scene": "",
                            "mach": f"기계 값: {r['level'] or '종류 없음'}, 시기 {r['period'] or '빈칸'}",
                            "note": f"진술 {r['n']}" + (", 사료 기준의 사료" if r["xs"] else ""), "doubt": open_d.get(f"source:{k_}", 0)})
    for r in st.q("SELECT id, target, text FROM doubt WHERE state = '열림' ORDER BY id"):
        ids_ = doubt_nodes(r)
        g_ = doubt_stage(st, r["target"])
        items["B2" if len(ids_) >= 2 else "의심"].append(
            {"t": f"doubt:{r['id']}", "title": short_text(r["text"], 80), "scene": "", "target": r["target"], "stage": g_,
             **({"note": "비교: " + ", ".join(node_nh(x)[0] for x in ids_)} if len(ids_) >= 2 else {"note": stage_label(g_)} if g_ else {})})
    for a_, b_ in CLASH.candidates(st):
        ra, rb = st.one("SELECT s, rel, o FROM stmt WHERE id = ?", a_), st.one("SELECT o FROM stmt WHERE id = ?", b_)
        items["D2"].append({"t": f"pair:{a_}-{b_}", "title": f"{node_name(ra['s'])} {REL_KO.get(ra['rel'], ra['rel'])}: "
                            f"{node_name(ra['o'])} / {node_name(rb['o'])}", "scene": "", "note": "기계가 찾음",
                            "html": f"{nchip(ra['s'])} {E(REL_KO.get(ra['rel'], ra['rel']))}: {nchip(ra['o'])} / {nchip(rb['o'])}"})
    for r in CLASH.raised(st):
        ra = st.one("SELECT s, rel, o, owner FROM stmt WHERE id = ?", r["a"])
        if ra is None:
            continue
        items["D2"].append({"t": f"clash:{r['id']}", "title": f"{node_name(ra['s'])} {REL_KO.get(ra['rel'], ra['rel'])} {node_name(ra['o'])}",
                            "html": f"{nchip(ra['s'])} {E(REL_KO.get(ra['rel'], ra['rel']))} {nchip(ra['o'])}",
                            "scene": code_scene.get(ra["owner"] or "", ""), "note": "사람이 알림"})
    for r in st.q("SELECT id, s, rel, o, extra FROM stmt WHERE extra LIKE '%\"orphan\": 1%'"):
        items["빠짐"].append({"t": f"stmt:{r['id']}", "title": f"{node_name(r['s'])} {REL_KO.get(r['rel'], r['rel'])} {node_name(r['o'])}", "scene": "",
                             "html": f"{nchip(r['s'])} {E(REL_KO.get(r['rel'], r['rel']))} {nchip(r['o'])}"})
    for i_ in SECOND.suggestions(st, v):
        items["2차"].append(second_ui().todo_item(i_))
    weave_ui().drop_retired(items, v)
    _req.todo = items
    return items


def second_ui():
    from . import second_ui as U2
    return U2


def weave_ui():
    from . import weave_ui as UW
    return UW


def x_left(st) -> dict[str, int]:
    return {r["owner"]: r["n"] for r in st.q("SELECT owner, COUNT(*) n FROM stmt WHERE state = '초안' AND owner IN "
                                             "(SELECT id FROM exemplar) GROUP BY owner")}


def x_row(st, xid: str) -> str:
    return "줄" if x_left(st).get(xid) else "B4"


def doubt_stage(st, target: str) -> str:
    kind, _, tid = target.partition(":")
    if kind == "stmt" and num(tid) is not None:
        r = st.one("SELECT owner, rel FROM stmt WHERE id = ?", int(tid))
        owner = (r["owner"] if r else "") or ""
        return "판정" if owner and r["rel"] != "tric:reenacts" and st.val("SELECT 1 FROM scene WHERE code = ?", owner, default=None) else "기준"
    return {"node": "대상", "source": "기준", "exemplar": "기준", "cell": "빈 칸", "scene": "판정", "db": "자료"}.get(kind, "")


def short_text(s: str, n: int) -> str:
    s = s or ""
    if len(s) <= n:
        return s
    cut = max(s.rfind(ch, 0, n) for ch in (". ", ", ", " "))
    return (s[:cut + 1] if cut > n // 2 else s[:n]).rstrip(" ,") + "…"


def need_n(items: dict, k: str) -> int:
    return sum(1 for i in items.get(k, []) if not i.get("opt"))


SEEN_MIN = 20


def mark_seen(target: str) -> None:
    who = me()
    if not who:
        return
    from pipeline.common import now
    with app().st.tx(bump=False) as c:
        c.execute("INSERT INTO seen(target, by, at) VALUES(?,?,?) ON CONFLICT(target, by) DO UPDATE SET at = excluded.at",
                  (target, who, now()))


def unmark_seen(target: str) -> None:
    who = me()
    if not who or not target:
        return
    with app().st.tx(bump=False) as c:
        c.execute("DELETE FROM seen WHERE target = ? AND by = ?", (target, who))


def seen_all() -> dict[str, list[tuple[str, int]]]:
    import datetime as dt
    from pipeline.common import KST
    t0 = dt.datetime.now(KST)
    out: dict[str, list[tuple[str, int]]] = {}
    for r in app().st.q("SELECT target, by, at FROM seen ORDER BY at DESC"):
        try:
            mins = int((t0 - dt.datetime.fromisoformat(r["at"])).total_seconds() // 60)
        except (TypeError, ValueError):
            continue
        if mins < SEEN_MIN:
            out.setdefault(r["target"], []).append((r["by"], max(mins, 0)))
    return out


def others_seen() -> dict[str, tuple[str, int]]:
    who = me() or ""
    return {t: next(x for x in xs if x[0] != who) for t, xs in seen_all().items() if any(x[0] != who for x in xs)}


def seen_badges(xs: list[tuple[str, int]]) -> str:
    who = me() or ""
    return " ".join(badge(f"{b}{'(나)' if b == who else ''} 보는 중({str(m) + '분 전' if m else '방금'})", "b-ok" if b == who else "b-wait")
                    for b, m in xs)


def next_item(row: str, after: str) -> str:
    busy = others_seen()
    who = me()
    items = [i for i in todo_items().get(row, []) if i["t"] == after or (i["t"] not in busy and i.get("c1by") != who)]
    ts = [i["t"] for i in items]
    if after in ts:
        k = ts.index(after)
        scene = items[k].get("scene", "")
        order = items[k + 1:] + items[:k]
    else:
        scene, order = "", items
    same = [i for i in order if scene and i.get("scene") == scene]
    pick = (same or order or [None])[0]
    return f"/d/{row}/{pick['t']}" if pick else f"/todo?row={urllib.parse.quote(row)}"


QUEUE_ORDER = ["A1", "B2", "B1", "B3", "A2", "줄", "C1", "빠짐", "D2", "장면칸", "B4", "D1", "D4", "B5", "E1", "2차"]
QSTAGE = ROW_GROUP
WHY_B2 = josa(RN("B2"), "이/가") + " 먼저"
LINE_ROWS = ("D1", "C1", "빠짐")


def _stage_i(g: str) -> int:
    return STAGES.index(g) if g in STAGES else len(STAGES)


def queue_all() -> list[tuple[str, dict, str]]:
    c = getattr(_req, "queue", None)
    if c is not None:
        return c
    st = app().st
    items = todo_items()
    who = me()
    busy = others_seen()
    un = unsettled()
    use: dict[str, int] = {}
    for r in st.q("SELECT s, o FROM stmt WHERE state != '거부'"):
        for x in (r["s"], r["o"]):
            use[x] = use.get(x, 0) + 1
    keyed: list[tuple[tuple, str, dict]] = []
    at: dict[str, tuple] = {}
    for k, row in enumerate(QUEUE_ORDER):
        its = list(items.get(row, []))
        if row in ("B1", "B3"):
            its.sort(key=lambda i: -use.get(i["t"].partition(":")[2], 0))
        elif row == "A2":
            its.sort(key=lambda i: -int((re.search(r"진술 (\d+)", i.get("note", "")) or [0, 0])[1]))
        for j, i in enumerate(its):
            key = (_stage_i(QSTAGE.get(row, "")), k, 1 if i.get("opt") else 0, j, 0)
            keyed.append((key, row, i))
            at.setdefault(i["t"], key)
    for i in items.get("의심", []):
        tk = (i.get("target") or "").partition(":")[0]
        did = int(i["t"].partition(":")[2] or 0)
        if tk == "scene":
            key = (_stage_i("판정"), -1, 0, did, 0)
        elif i.get("target") in at:
            key = at[i["target"]][:4] + (-1,)
        else:
            key = (_stage_i(i.get("stage") or ""), 99, 0, did, 0)
        keyed.append((key, "의심", i))
    keyed.sort(key=lambda x: x[0])
    b2n = {x for x, why in un.items() if why == acts.UNSETTLED_WHY["B2"]}
    out, stg = [], {}
    _req.qkey = {(row, i["t"]): key for key, row, i in keyed}
    for key, row, i in keyed:
        t = i["t"]
        kind, _, tid = t.partition(":")
        why = ""
        if i.get("c1by") and i["c1by"] == who:
            why = "두 번째 확인은 다른 사람"
        elif row in LINE_ROWS and kind == "stmt" and num(tid) is not None and line_blocks(int(tid)):
            why = "잠김(먼저 정할 노드)"
        elif row == "줄" and kind == "exemplar":
            left = [r["id"] for r in st.q("SELECT id FROM stmt WHERE owner = ? AND state = '초안'", tid)]
            if left and all(line_blocks(x) for x in left):
                why = "잠김(줄마다 먼저 정할 노드)"
        elif row == "B4" and kind == "exemplar" and acts.exemplar_blocks(st, tid):
            why = "아직 승인할 수 없음"
        elif row == "E1" and i.get("mach") and i["mach"] != "조건 채움":
            why = "아직 받을 수 없음(" + i["mach"] + ")"
        elif row in ("B1", "B3") and tid in b2n:
            why = WHY_B2
        elif row == "2차" and i["about"] != SECOND.APPROVE and not second_ui().may_rejudge(i):
            why = "재판정은 1차 판정한 사람"
        if not why and t in busy:
            why = f"{busy[t][0]}님이 보는 중"
        out.append((row, i, why))
        stg[(row, t)] = STAGES[key[0]] if 0 <= key[0] < len(STAGES) else SECOND_STAGE if row == "2차" else ""
    _req.queue, _req.qstage = out, stg
    return out


def is_open(why: str) -> bool:
    return not why or why.endswith("보는 중")


def q_stage(row: str, t: str) -> str:
    queue_all()
    return _req.qstage.get((row, t), "")


def item_anchor(row: str, t: str) -> str:
    import hashlib
    return "i" + hashlib.md5(f"{row}/{t}".encode("utf-8")).hexdigest()[:10]


def list_back(row: str, after: str, before: list[str] | None = None) -> str:
    items = todo_items()
    ks = [f"{r}/{i['t']}" for r in ROW_ORDER for i in items.get(r, [])]
    k = f"{row}/{after}"
    if not row:
        k = next((x for x in ks if x.split("/", 1)[1] == after), k)
    pick = k if k in ks else None
    if pick is None and before and k in before:
        pick = next((x for x in before[before.index(k) + 1:] if x in ks), None)
    if pick is None:
        dk = [f"{r}/{i['t']}" for r, i in done_all()]
        if not row:
            k = next((x for x in dk if x.split("/", 1)[1] == after), k)
        pick = k if k in dk else None
    return "/todo" + (f"#{item_anchor(*pick.split('/', 1))}" if pick else "")


def lock_html(i: dict, why: str) -> str:
    st = app().st
    kind, _, tid = i["t"].partition(":")
    if why == "잠김(먼저 정할 노드)":
        return blocks_html(line_blocks(int(tid)))
    if why.startswith("잠김(줄마다"):
        bl: dict[str, str] = {}
        for r in st.q("SELECT id FROM stmt WHERE owner = ? AND state = '초안'", tid):
            for x, w in line_blocks(r["id"]):
                bl.setdefault(x, w)
        return blocks_html(list(bl.items()))
    if why == WHY_B2:
        d = b2_doubt_of(tid)
        return (f"{badge('잠김', 'b-wait')} <span class='small'>먼저:</span> "
                + (f"<a href='{U(f'/d/B2/doubt:{d}')}'>{E(RN('B2'))}</a>" if d else E(RN("B2"))))
    if why == "아직 승인할 수 없음":
        return f"{badge(why, 'b-wait')} <span class='small'>{E(' / '.join(acts.exemplar_blocks(st, tid)))}</span>"
    if why == "두 번째 확인은 다른 사람" or is_open(why):
        return ""
    return badge(why, "b-wait")


def goal() -> dict:
    st = app().st
    items = todo_items()
    cur = {(r, i["t"]) for r in ROW_ORDER if r != "2차" for i in items.get(r, []) if not i.get("opt")}
    g = loads(st.meta("goal"), None)
    if not g:
        from pipeline.common import now
        g = {"at": now(), "base": sorted([r, t] for r, t in cur)}
        with st.tx(bump=False) as c:
            c.execute("INSERT OR REPLACE INTO meta(k, v) VALUES('goal', ?)", (json.dumps(g, ensure_ascii=False),))
    base = {(r, t) for r, t in g.get("base", [])}
    return {"base": len(base), "done": len(base - cur), "new": len(cur - base), "at": g.get("at", "")}


def is_human(r) -> bool:
    return ST_is_human(r)


def dec_item(st, r, base_rows: dict[str, set]) -> tuple[str, str] | None:
    row, t = r["row"] or "", r["target"] or ""
    kind, _, tid = t.partition(":")
    if row == "C3":
        if kind != "source":
            return None
        row = "A2"
    elif row == "의심" and kind == "doubt" and num(tid) is not None:
        if "B2" in base_rows.get(t, set()):
            row = "B2"
        else:
            af_ = (loads(r["after"], {}) or {}) if r["after"] else {}
            left_ = af_.get("상태") == acts.DOUBT_LEFT
            if af_.get("노드") if left_ else str(af_.get("답", "")).startswith(("합침", "따로 둠")):
                row = "B2"
    elif row == "C1" and kind == "stmt" and num(tid) is not None:
        try:
            orphan = (loads(r["before"], {}) or {}).get("빠짐") == 1 if r["before"] else False
        except (KeyError, IndexError):
            orphan = False
        if orphan or "빠짐" in base_rows.get(t, set()):
            return "빠짐", t
        so_ = st.one("SELECT owner, rel FROM stmt WHERE id = ?", int(tid))
        owner = (so_["owner"] if so_ else "") or ""
        if owner:
            if st.val("SELECT 1 FROM exemplar WHERE id = ?", owner, default=None):
                return "줄", f"exemplar:{owner}"
            if so_["rel"] == "tric:reenacts" and st.val("SELECT 1 FROM scene WHERE code = ?", owner, default=None):
                return "C1", t
            return None
    return (row, t) if row in ROWS else None


def _hm(at: str) -> str:
    from pipeline.common import now
    at = at or ""
    return at[11:16] if at[:10] == now()[:10] else at[5:16].replace("T", " ")


def done_text(info: dict) -> str:
    d = info.get("dec")
    if d is None:
        return "다른 결정에 딸려 빠짐(이 항목에 남긴 사람 결정 없음)"
    head = "끝냄" if not info.get("other") else f"다른 일로 끝남({info['other']})"
    what = CRIT.said(d["what"], d["target"] or "")
    try:
        ans = str((loads(d["after"], {}) or {}).get("답", "")) if d["what"] in ("의심 풂", acts.DOUBT_LEFT) and d["after"] else ""
    except (KeyError, IndexError, TypeError):
        ans = ""
    if ans:
        what = ("풂" if what == "의심 풂" else what) + ", " + short_text(ans, 40)
    return f"{head}: {d['by']} {_hm(d['at'])}, {what}"


def done_all() -> list[tuple[str, dict]]:
    c = getattr(_req, "done", None)
    if c is not None:
        return c
    st = app().st
    items = todo_items()
    cur = {(r, i["t"]) for r in ROW_ORDER for i in items.get(r, [])}
    goal()
    base = [(r, t) for r, t in (loads(st.meta("goal"), {}) or {}).get("base", [])]
    base_rows: dict[str, set] = {}
    for r, t in base:
        base_rows.setdefault(t, set()).add(r)
    last: dict[str, object] = {}
    own: dict[tuple[str, str], object] = {}
    for r in st.q("SELECT id, at, by, row, target, what, memo, batch, before, after FROM decision ORDER BY id"):
        if not is_human(r) or ST_is_second(r):
            continue
        last[r["target"]] = r
        k = dec_item(st, r, base_rows)
        if k:
            own[k] = r
    out: list[tuple[str, dict]] = []
    for row, t in dict.fromkeys(base + list(own)):
        if (row, t) in cur or row not in ROWS:
            continue
        if row == "B4" and st.val("SELECT approval FROM exemplar WHERE id = ?", t.partition(":")[2], default="") != "승인":
            continue
        if row == "E1" and st.val("SELECT approval FROM scene WHERE id = ?", t.partition(":")[2], default="") != "승인":
            continue
        d, other = own.get((row, t)), ""
        kind_, _, tid_ = t.partition(":")
        if d is None and last.get(t) is None and kind_ == "stmt" and num(tid_) is not None:
            so_ = st.one("SELECT s, o FROM stmt WHERE id = ?", int(tid_))
            nd_ = [last[f"node:{x}"] for x in ((so_["s"], so_["o"]) if so_ else ()) if last.get(f"node:{x}") is not None
                   and ("버림" in str(last[f"node:{x}"]["what"]) or "합침" in str(last[f"node:{x}"]["what"]))]
            if nd_:
                d = max(nd_, key=lambda x: x["id"])
                other = "노드 " + node_name(d["target"].partition(":")[2])
        if d is None and last.get(t) is not None:
            d = last[t]
            if not (row in ("B1", "B3") and d["row"] == "노드" and str(d["what"]).startswith("합침")):
                other = ROWS[d["row"]][0] if d["row"] in ROWS else {"노드": "노드 화면", "C3": RN("A2") if kind_ == "source" else "때 고치기"}.get(d["row"], d["row"])
        out.append((row, {**done_item(row, t), "dec": d, "other": other}))
    _req.done = out
    return out


def done_item(row: str, t: str) -> dict:
    st = app().st
    kind, _, tid = t.partition(":")
    scene, scenes, alive, title = "", [], True, target_title(t)
    if kind == "stmt" and num(tid) is not None:
        r = st.one("SELECT s, rel, o, owner FROM stmt WHERE id = ?", int(tid))
        alive = r is not None
        if r is not None and r["owner"]:
            scene = st.val("SELECT id FROM scene WHERE code = ?", r["owner"], default="") or ""
            if scene and r["rel"] == "ekc:depicts":
                title = node_name(r["o"])
    elif kind == "scene":
        scene, alive = tid, st.val("SELECT 1 FROM scene WHERE id = ?", tid, default=None) is not None
    elif kind == "cell":
        scene = tid.partition("/")[0]
        alive = st.val("SELECT 1 FROM scene WHERE id = ?", scene, default=None) is not None
    elif kind == "exemplar":
        alive = st.val("SELECT 1 FROM exemplar WHERE id = ?", tid, default=None) is not None
        scenes = [r["id"] for r in st.q("SELECT id, exemplar FROM scene ORDER BY id") if tid in (loads(r["exemplar"], []) or [])]
    elif kind in ("node", "doubt", "source", "db", "clash"):
        tab, col = {"node": ("node", "id"), "doubt": ("doubt", "id"), "source": ("source", "key"), "db": ("dbinfo", "db"),
                    "clash": ("clash", "id")}[kind]
        alive = st.val(f"SELECT 1 FROM {tab} WHERE {col} = ?", int(tid) if kind in ("doubt", "clash") and num(tid) is not None else tid,
                       default=None) is not None
    elif kind == "pair":
        a_, _, b_ = tid.partition("-")
        alive = num(a_) is not None and num(b_) is not None and st.val("SELECT COUNT(*) FROM stmt WHERE id IN (?, ?)", int(a_), int(b_), default=0) == 2
    return {"t": t, "title": title, "scene": scene or (scenes[0] if scenes else ""), "scenes": scenes, "alive": alive}


def done_stage(row: str, t: str) -> str:
    if row == "의심":
        tid = t.partition(":")[2]
        tg = app().st.val("SELECT target FROM doubt WHERE id = ?", int(tid), default="") if num(tid) is not None else ""
        return doubt_stage(app().st, tg or "") or ""
    return QSTAGE.get(row, "")


def done_of(row: str, target: str) -> dict | None:
    return next((i for r, i in done_all() if (r, i["t"]) == (row, target)), None)


def done_line() -> str:
    g = goal()
    return (f"<p class='donel'>끝낸 일 <b>{g['done']}</b> / {g['base']}"
            + (f", 그 뒤 새로 생긴 일 {g['new']}" if g["new"] else "")
            + f" <span class='small' title='{E(g['at'][:16].replace('T', ' '))}에 센 할 일 {g['base']}개 가운데 끝낸 것'>(?)</span></p>")


_FRONT: dict = {"m": None, "d": {}}


def front_text() -> dict[str, str]:
    p = ROOT / "server" / "첫화면.md"
    m = p.stat().st_mtime if p.is_file() else 0
    if _FRONT["m"] != m:
        d: dict[str, list[str]] = {}
        cur = None
        text = re.sub(r"<!--.*?-->", "", p.read_text(encoding="utf-8"), flags=re.S) if m else ""
        for line in text.splitlines():
            if line.startswith("## "):
                cur = line[3:].strip()
                d[cur] = []
            elif cur:
                d[cur].append(line)
        _FRONT.update(m=m, d={k: "\n".join(v).strip() for k, v in d.items()})
    return _FRONT["d"]


def view_main() -> bytes:
    a = app()
    st = a.st
    ft = front_text()
    items = todo_items()
    qs = dict(ln.split(":", 1) for ln in ft.get("단계", "").splitlines() if ":" in ln)
    layers = [(g, [r for r in QUEUE_ORDER if ROW_GROUP.get(r) == g]) for g in STAGES]
    scnt: dict[str, list[int]] = {}
    dstage: dict[str, int] = {}
    for r_, i_, w_ in queue_all():
        g_ = q_stage(r_, i_["t"])
        c_ = scnt.setdefault(g_, [0, 0, 0])
        if i_.get("opt"):
            c_[2] += 1
            continue
        if r_ == "2차":
            continue
        c_[0] += 1
        c_[1] += is_open(w_)
        if r_ == "의심":
            dstage[g_] = dstage.get(g_, 0) + 1
    dcnt: dict[str, int] = {}
    for r_, i_ in done_all():
        g_ = done_stage(r_, i_["t"])
        dcnt[g_] = dcnt.get(g_, 0) + 1
    now = next((g for g, _ in layers if scnt.get(g, [0])[0]), "")
    trs = []
    k_now = [g for g, _ in layers].index(now) if now else len(layers)
    for k_, (g, rs) in enumerate(layers):
        state = ("<span class='badge b-ok'>✓ 끝남</span>" if k_ < k_now else
                 "<span class='badge b-wait'>◀ 지금</span>" if k_ == k_now else "<span class='small'>대기</span>")

        def one(r):
            n_, o_ = need_n(items, r), len(items[r]) - need_n(items, r)
            tip = ROW_GUIDE.get(r, ("",))[0]
            return (f"<a href='{U('/todo?row=' + urllib.parse.quote(r))}' title='{E(tip)}'>{E(ROWS[r][0])}</a> {n_}"
                    + (f" <span class='small'>(씬 없는 것 {o_} 더)</span>" if o_ else ""))
        rows_ = ", ".join(one(r) for r in rs)
        if dstage.get(g):
            rows_ += f", <a href='{U('/todo?row=' + urllib.parse.quote('의심'))}' title='{E(ROW_GUIDE['의심'][0])}'>의심 풀기</a> {dstage[g]}"
        n_, o_, x_ = scnt.get(g, [0, 0, 0])
        trs.append(f"<tr{' class=now' if g == now else ''}><td style='white-space:nowrap'><b>{E(stage_label(g))}</b></td><td>{E(qs.get(g, '').strip())}</td>"
                   f"<td>{rows_}</td><td style='white-space:nowrap'><b>{n_}</b>"
                   + (f" <span class='small'>({', '.join(x for x in ((f'열림 {o_}' if n_ else ''), (f'끝냄 {dcnt[g]}' if dcnt.get(g) else '')) if x)})</span>"
                      if n_ or dcnt.get(g) else "")
                   + (f"<div class='small'>씬 없는 것 {x_} 더</div>" if x_ else "") + f"</td><td style='white-space:nowrap'>{state}</td></tr>")
    tn, to = sum(c[0] for c in scnt.values()), sum(c[1] for c in scnt.values())
    nd = sum(dstage.values())
    trs.append(f"<tr><td><b>모두</b></td><td class='small'>의심(분홍 상자)은 걸린 항목의 단계에 넣어 셉니다</td>"
               f"<td><a href='{U('/todo')}'>할 일 표 전체</a>"
               + (f", 그 가운데 <a href='{U('/todo?row=' + urllib.parse.quote('의심'))}'>의심 풀기</a> {nd}" if nd else "")
               + f"</td><td style='white-space:nowrap'><b>{tn}</b> <span class='small'>(열림 {to}"
               + (f", 끝냄 {sum(dcnt.values())}" if dcnt else "") + ")</span></td><td></td></tr>")
    trs.append(second_ui().flow_row(build(st), len(items["2차"])))
    why = E(ft.get("차례 까닭", ""))
    n_prop = sum(1 for i in items.get("D1", []) if i.get("prop"))
    if n_prop and now and STAGES.index(now) < STAGES.index("판정"):
        why += f" 예를 들어 지금 판정 {len(items['D1'])}개 가운데 {n_prop}개는 대상이 아직 제안 노드라, 제안 노드를 먼저 정해야 판정이 흔들리지 않습니다."
    targets = [x for x in (st.meta("targets") or "").split(",") if x]
    books = []
    for rec in targets:
        s_ = st.one("SELECT title, period FROM source WHERE key = ?", "장서각센터:" + rec)
        npg = st.val("SELECT COUNT(*) FROM passage WHERE record = ? AND length(text) > 0", rec, default=0)
        ntr = st.val("SELECT COUNT(*) FROM trans t JOIN passage p ON p.id = t.passage WHERE p.record = ? AND t.kind = '기존 국역'", rec, default=0)
        short = rec.replace("JSK_WA_", "")
        books.append(f"<div class='card'><div><a href='{U('/u/' + short)}'><b>{E(s_['title'] if s_ else short)}</b></a> "
                     f"<span class='small'>{E((s_['period'] if s_ else '') or '')}</span></div>"
                     f"<p style='margin:6px 0'>{E(ft.get('책 ' + rec, ''))}</p>"
                     f"<div class='small'>글이 있는 면 {npg}, 국역이 있는 면 {ntr}</div></div>")
    ph = ",".join("?" * len(targets)) or "''"
    other = st.one(f"SELECT COUNT(DISTINCT record) n, COUNT(*) p FROM passage WHERE length(text) > 0 AND record NOT IN ({ph})", *targets)
    v = build(st)
    scenes = list(v["scenes"].values())
    n_ok = sum(1 for s_ in scenes if s_["approval"] == "승인" and s_["id"] not in v["seats"])
    words = "".join(f"<li><b>{E(w.split(':', 1)[0])}</b>: {E(w.split(':', 1)[1].strip())}</li>"
                    for w in ft.get("낱말", "").splitlines() if ":" in w)
    words = (f"<details class='guide' id='words' open><summary>처음 오셨으면: 이 작업실의 낱말</summary><ul>{words}</ul></details>"
             if words else "")
    body = (f"<h1>{E(a.title)}</h1><p class='lead' style='font-size:16px;color:var(--ink,#1f2a37)'>{E(ft.get('한 줄', ''))}</p>"
            + words +
            f"<h2>일의 흐름</h2>{done_line()}<p class='small'>1단계부터 차례로 합니다. 앞 단계에서 고친 것이 뒤 단계를 바꾸기 때문입니다. "
            f"숫자는 남은 일이고(괄호의 끝냄은 끝낸 항목 수, 할 일 표에 회색 줄로 남아 다시 고칠 수 있음), 일 이름을 누르면 할 일 표를 그 일만 걸러 엽니다(이름에 마우스를 올리면 하는 일). "
            f"할 일 표에는 모든 항목이 이 차례대로 한 줄씩 있고, 지금 열 수 있는 것만 누를 수 있습니다. "
            f"줄이 쓰는 노드처럼 먼저 정할 것이 남은 항목은 열리지 않습니다. "
            f"어느 씬에도 이어지지 않은 사료 기준은 골든 셋에 필요 없어 남은 일로 세지 않고 \"씬 없는 것\"으로 따로 적습니다.</p>"
            f"<table class='flow'><tr><th style='width:13%'>단계</th><th style='width:27%'>묻는 것</th><th>할 일</th>"
            f"<th style='width:11%'>남은 수</th><th style='width:9%'></th></tr>"
            f"{''.join(trs)}</table><details><summary class='small'>왜 이 차례인가</summary><p class='small'>{why}</p></details>"
            f"<h2>무엇을 근거로 보나</h2><p>{E(ft.get('의궤', ''))}</p>"
            f"<div class='two'>{''.join(books)}</div>"
            f"<p class='small'>그 밖의 의궤 {other['n'] if other else 0}책({(other['p'] if other else 0):,}면): {E(ft.get('그 밖의 책', ''))} "
            f"<a href='{U('/u')}'>의궤 목록</a></p>"
            f"<h2>무엇을 내나</h2><p>골든 셋: 글 씬 {len(scenes)}개 가운데 받은 것 {n_ok}개. 사료 기준과 씬은 서로 다른 두 사람이 따로 확인해야(더블체크) 받습니다. "
            f"<a href='{U('/board')}'>사건판</a>에서 씬마다 장면칸을 보고, <a href='{U('/kg')}'>결과</a>에서 내려받습니다. "
            f"자세한 쓰는 법은 <a href='{U('/help')}'>도움말</a>.</p>")
    return page("첫 화면", body, "main")


def view_home() -> bytes:
    a = app()
    v = build(a.st)
    events: dict[str, list] = {}
    for x in sorted(v["exemplars"].values(), key=lambda x: x["id"]):
        events.setdefault(x["event"] or "", []).append(x)
    scenes_by_x: dict[str, list] = {}
    for sid, s in v["scenes"].items():
        for x in loads(s["exemplar"], []) or []:
            scenes_by_x.setdefault(x, []).append(sid)
    items = todo_items()
    todo = " ".join(f"<a href='{U('/todo?row=' + urllib.parse.quote(k))}'>{E(ROWS[k][0])} {len(items[k])}</a> ·"
                    for k in ROW_ORDER if items[k]).rstrip("·")
    cards = []
    order = sorted(events.items(), key=lambda kv: -max(year0(x["period"]) or 0 for x in kv[1]))
    for ev, xs in order:
        rows = []
        for x in xs:
            sids = scenes_by_x.get(x["id"], [])
            if sids:
                for sid in sids:
                    unmet = scene_unmet(v, sid)
                    rows.append(f"<tr><td><a href='{U('/x/' + x['id'])}'>{E(x['title'])}</a><div class='small'>{E(x['id'])} "
                                f"사료 기준 {dbl_badge('exemplar', x['id'])}</div></td><td>{cells_html(v, sid)}</td>"
                                f"<td>씬 {dbl_badge('scene', sid)}<div class='small'>"
                                f"{'받아들임 조건 채움' if not unmet else '못 채운 조건 ' + str(len(unmet))}</div></td></tr>")
            else:
                rows.append(f"<tr><td><a href='{U('/x/' + x['id'])}'>{E(x['title'])}</a><div class='small'>{E(x['id'])} "
                            f"사료 기준 {dbl_badge('exemplar', x['id'])}</div></td><td class='small'>씬 없음</td>"
                            f"<td></td></tr>")
        docs = a.st.q("SELECT s FROM stmt WHERE rel = 'ekc:documents' AND o = ? AND state != '거부'", ev)
        doc = ", ".join(nlink(d["s"]) for d in docs) or "<span class='small'>없음</span>"
        cards.append(f"<div class='card'><h2 style='margin-top:0'>{nchip(ev, U('/e/' + ev))} "
                     f"<span class='small mono'>{E(ev)}</span></h2><div class='small'>기록: {doc}</div>"
                     f"<table style='margin-top:8px'><tr><th style='width:26%'>절차(사료 기준)</th><th>장면칸</th>"
                     f"<th style='width:15%'>골든 셋</th></tr>{''.join(rows)}</table></div>")
    body = (f"<h1>사건판</h1><p class='lead'>의궤가 적은 일마다 절차(사료 기준)와 그것을 재현한 글 씬의 장면칸입니다. "
            f"칸 색: <span class='badge c-ok'>있음</span> <span class='badge c-est'>추정</span> "
            f"<span class='badge c-closed'>닫음</span> <span class='badge c-na'>해당 없음</span> "
            f"<span class='badge c-empty'>비어 있음</span>. 빈 칸을 누르면 그 칸의 결정 화면이 열립니다.</p>"
            f"<p class='small'>{E(CELLS_NOTE)}</p>"
            f"<div class='card'><b>남은 할 일</b> {todo or '없음'} <a class='right btn' href='{U('/todo')}'>할 일로</a></div>"
            + "".join(cards))
    return page("사건판", body, "home")


def view_event(ev: str) -> bytes:
    a = app()
    if not a.st.one("SELECT 1 FROM node WHERE id = ?", ev):
        return None
    xs = a.st.q("SELECT * FROM exemplar WHERE event = ? ORDER BY id", ev)
    rows = "".join(f"<tr><td><a href='{U('/x/' + x['id'])}'>{E(x['title'])}</a></td><td>{E(x['orig_date'] or x['period'] or '')}</td>"
                   f"<td>{appr_badge(x['approval'])}</td></tr>" for x in xs)
    stm = a.st.q("SELECT * FROM stmt WHERE (s = ? OR o = ?) AND state != '거부' AND (owner IS NULL OR owner = '')", ev, ev)
    marks = acts.expert_marks(a.st.q)
    srows = "".join(f"<tr><td>{nlink(r['s'])}</td><td style='white-space:nowrap'>{E(REL_KO.get(r['rel'], r['rel']))}</td><td>{nlink(r['o'])}{expert_badge(marks, r['id'])}</td>"
                    f"<td>{ev_list(r['id'])}</td><td>{state_badge(r['state'])} <a href='{U(f'/d/C1/stmt:{r[chr(105)+chr(100)]}')}'>확인</a>"
                    f"{(' ' + paired_html(r['id'])) if r['id'] in paired_of() else ''}</td></tr>"
                    for r in stm)
    body = (f"<h1>{E(node_name(ev))}</h1><p class='lead'>사건 <span class='mono'>{E(ev)}</span> · "
            f"<a href='{U('/n/' + ev)}'>노드 화면</a></p>{doubts_html('node:' + ev)}"
            f"<h2>절차(사료 기준)</h2><table><tr><th>절차</th><th>때</th><th>승인</th></tr>{rows}</table>"
            f"<h2>이 사건의 진술</h2><table><tr><th>주어</th><th>관계</th><th>목적어</th><th>근거</th><th>상태</th></tr>{srows}</table>")
    return page(node_name(ev), body, "home")


def stmt_rows(v: dict, rows: list, scene_view: bool = False) -> str:
    em = edges_of_stmt(v)
    marks = acts.expert_marks(app().st.q)
    out = []
    for r in rows:
        e = em.get(r["id"], {})
        g = e.get("근거_등급", "")
        lab = (" " + badge(golden_label(g), "b-wait")) if golden_label(g) else ""
        j = r["judge"] or ""
        vm = paired_html(r["id"])
        if r["rel"] != "ekc:depicts":
            jtxt = state_badge(r["state"]) + (" " + vm if vm else "")
        elif vm and (not j or j == CLASH.DIFF):
            jtxt = vm
        elif j == CLASH.DIFF and r["id"] in apart_of():
            jtxt = badge("판정 전", "b-wait")
        else:
            jtxt = (badge(j, "b-ok") if j else badge("판정 전", "b-wait")) + (" " + vm if vm else "")
        act = (f"<a href='{U(f'/d/D1/stmt:{r[0]}')}'>판정</a>" if r["rel"] == "ekc:depicts" else "")
        nd = sum(1 for _ in doubts_of(f"stmt:{r['id']}"))
        dmark = (badge(f"의심 {nd}", "b-doubt") if nd else "") + expert_badge(marks, r["id"])
        other = r["o"] if r["s"] in (v["scenes"].keys() | {x["node"] for x in v["exemplars"].values()}) else r["s"]
        extra = loads(r["extra"], {}) or {}
        who = ""
        if extra.get("name"):
            who = f"<div class='small'>{E(extra['name'])}</div>"
        out.append(f"<tr><td style='white-space:nowrap'>{E(REL_KO.get(r['rel'], r['rel']))}{(' · ' + E(r['aspect'])) if r['aspect'] else ''}</td>"
                   f"<td>{nlink(other) if r['rel'] != 'ekc:wears' else nlink(r['s']) + ' → ' + nlink(r['o'])}{who}</td>"
                   f"<td>{ev_list(r['id'])}</td><td style='white-space:nowrap'><span class='mono'>{E(g)}</span>{lab}"
                   f"{('<div>' + vm + '</div>') if vm and not scene_view else ''}</td>"
                   + (f"<td style='white-space:nowrap'>{jtxt} {act} {dmark}</td>" if scene_view else "") + "</tr>")
    return "".join(out)


C1_SENT = {"dcterms:hasPart": "{s}의 한 부분이 {o}", "dcterms:type": "{s}의 의례 유형은 {o}",
            "edm:isNextInSequenceTo": "{s}은(는) {o} 다음 절차", "ekc:isKindOf": "{s}은(는) {o}의 한 종류",
            "ekc:isLocatedIn": "{s}은(는) {o} 안에 있음", "ekc:documents": "{s}이(가) {o}을(를) 기록함",
            "ekc:participatesIn": "{s}이(가) {o}에 참여함", "ekc:wears": "{s}이(가) {o}을(를) 입음",
            "ekc:isUsedIn": "{s}을(를) {o}에 씀", "edm:happenedAt": "{s}이(가) {o}에서 있었음",
            "ekc:depicts": "{s}이(가) {o}을(를) 묘사함", "tric:reenacts": "{s}이(가) {o}을(를) 재현함",
            "dcterms:isReplacedBy": "{s}을(를) {o}이(가) 대신함", "edm:isRelatedTo": "{s}은(는) {o}와(과) 관련 있음",
            "owl:sameAs": "{s}와(과) {o}은(는) 같은 대상"}
REL_NAME = REL_KO
LAYER_NOTE: dict[str, str] = {}
STATE_NOTE = {"초안": "아직 사람이 확인하지 않았습니다", "확인": "사람이 확인했습니다", "거부": "사람이 거부했습니다"}


def is_ritual_pair(subs) -> bool:
    return list(subs) == [acts.RITUAL] * 2


def rel_order(rels: list[str], pair: bool) -> list[str]:
    return rels


def rel_order_html() -> str:
    return ""


def rel_sentence(rel: str, s: str, o: str) -> str:
    f = C1_SENT.get(rel)
    if not f:
        return f"{s} <b title='{E(rel)}'>{E(REL_NAME.get(rel, rel))}</b> {o}"
    return f"<span title='{E(rel)}'>" + f.replace("{s}", s).replace("{o}", o) + "</span>"


X_GROUPS = [("무슨 일인가", ("dcterms:hasPart", "dcterms:type", "edm:happenedAt"), "어느 행사의 대목이고 어떤 의례인지"),
            ("누가 있었나", ("ekc:participatesIn",), "이 일에 나온 사람과 소임"),
            ("누가 무엇을 입었나", ("ekc:wears",), "사람(소임)과 그 옷"),
            ("무엇을 썼나", ("ekc:isUsedIn",), "이 일에 쓴 물건")]


def x_stmt_text(v: dict, r) -> str:
    xnodes = v["scenes"].keys() | {x["node"] for x in v["exemplars"].values()}
    other = r["o"] if r["s"] in xnodes else r["s"]
    extra = loads(r["extra"], {}) or {}
    who = f"<div class='small'>{E(extra['name'])}</div>" if extra.get("name") else ""
    asp = f" <span class='small'>({E(r['aspect'])})</span>" if r["aspect"] else ""
    rel = r["rel"]

    def nl(n_):
        return nlink(n_, show_id=False)
    if rel == "ekc:wears":
        return f"{nl(r['s'])} → {nl(r['o'])}{asp}{who}"
    if rel == "dcterms:hasPart":
        return f"행사: {nl(other)}{asp}{who}"
    if rel == "dcterms:type":
        return f"의례 유형: {nl(other)}{asp}{who}"
    if rel == "edm:happenedAt":
        return f"곳: {nl(other)}{asp}{who}"
    if rel in ("ekc:participatesIn", "ekc:isUsedIn"):
        return f"{nl(other)}{asp}{who}"
    return f"{E(REL_KO.get(rel, rel))}: {nl(other)}{asp}{who}"


def x_check_cell(r, here: str) -> str:
    sid = r["id"]
    nx = f"{here}#st-{sid}"
    more = (f"<a class='small' style='white-space:nowrap' href='{U(f'/d/C1/stmt:{sid}')}' "
            f"title='원문 면 전체를 번역과 나란히 보고, 근거를 더하거나 빼는 화면으로 갑니다'>자세히</a>")
    if r["state"] in ("확인", "거부"):
        last = app().st.one("SELECT by, memo FROM decision WHERE target = ? AND row = 'C1' ORDER BY id DESC LIMIT 1", f"stmt:{sid}")
        by_ = f" <span class='small'>{E(last['by'])}</span>" if last and last["by"] else ""
        memo = f"<div class='small'>까닭: {E(last['memo'])}</div>" if last and last["memo"] and r["state"] == "거부" else ""
        lab = badge("맞음", "b-ok") if r["state"] == "확인" else badge("틀림", "b-no")
        w_ = SECOND.waiting(app().st, f"stmt:{sid}")
        if w_ is not None and not w_[1]:
            if SECOND.sug_to_judge(app().st, f"stmt:{sid}", w_[0]["by"]):
                return f"{lab}{by_}{memo} <a class='small' href='{U(second_ui().href(f'stmt:{sid}'))}'>2차 판정의 수정 제안: {E(second_ui().judge_as('이/가'))} 정함 →</a>"
            return f"{lab}{by_}{memo} <a class='small' href='{U('/d/2차/stmt:' + str(sid))}'>2차 판정의 수정 제안: 재판정 →</a>"
        return (f"{lab}{by_}{memo}<form method='post' action='{U('/act')}' class='xck'>{hidden('reopen', nx, f'stmt:{sid}')}"
                f"<input type='hidden' name='stmt' value='{sid}'><button class='sm' title='이 줄을 아직 보지 않은 것으로 되돌립니다'>"
                f"{'맞음 취소' if r['state'] == '확인' else '틀림 취소'}</button></form> {more}")
    blk = line_blocks(sid)
    if blk:
        return blocks_html(blk)
    yes = (f"<form method='post' action='{U('/act')}' class='xck'>{hidden('confirm', nx, f'stmt:{sid}')}<input type='hidden' name='stmt' value='{sid}'>"
           f"<button class='pri sm' name='ok' value='1'>맞음</button></form>")
    if r["rel"] == acts.LAST_REL and not acts.rel_reason(app().st, sid):
        yes = f"<a class='small' href='{U(f'/d/C1/stmt:{sid}')}'>까닭을 적고 확인하기 →</a>"
    return (yes +
            f"<details class='xno'><summary>틀림</summary><form method='post' action='{U('/act')}'>{hidden('confirm', nx, f'stmt:{sid}')}"
            f"<input type='hidden' name='stmt' value='{sid}'>{gold_memo()}<input type='text' name='memo' required placeholder='까닭(꼭)'>"
            f"<button class='warn sm' name='ok' value='0'>틀림으로 저장</button>"
            f"<div class='small'>이 줄은 사료 기준에서 빠집니다. 사료는 그렇게 말하는데 근거 면만 틀렸으면 \"자세히\"에서 근거를 고칩니다.</div>"
            f"</form></details> {more}")


GRADE_NOTE: dict[str, str] = {}


def grade_html(g: str) -> str:
    lab = (" " + badge(golden_label(g), "b-wait")) if golden_label(g) else ""
    note = GRADE_NOTE.get(g or "", "")
    return (f"<span class='mono'>{E(g)}</span>{lab}"
            + (f"<div class='small' style='white-space:normal'>{E(note)}</div>" if note else ""))


def paired_of() -> dict[int, int]:
    c = getattr(_req, "paired_of", None)
    if c is None:
        c = CLASH.paired(app().st)
        _req.paired_of = c
    return c


def apart_of() -> dict[int, int]:
    c = getattr(_req, "apart_of", None)
    if c is None:
        st_ = app().st
        fl_ = CLASH.flagged(st_)
        c = {k: x for k, x in CLASH.apart(st_).items() if k not in fl_}
        _req.apart_of = c
    return c


def paired_html(sid: int) -> str:
    pair = paired_of().get(sid)
    if not pair:
        return ""
    link = f"<a href='{U(f'/d/C1/stmt:{pair}')}'>진술 {pair}</a>"
    return f"<span class='badge b-var vari'>{E(CLASH.PAIRED)}</span> <span class='small'>짝: {link}</span>"


def paired_box(sid: int) -> str:
    vm = paired_html(sid)
    if vm:
        return f"<p class='vari-box'>{vm}</p>"
    pair = apart_of().get(sid)
    if not pair:
        return ""
    return (f"<p class='small apart-box'>이 줄과 <a href='{U(f'/d/C1/stmt:{pair}')}'>진술 {pair}</a>{E(josa(pair, '은/는')[len(str(pair)):])} '{CLASH.DIFF}'으로 정한 짝입니다.</p>")


def x_check_table(v: dict, rows: list, here: str) -> str:
    em = edges_of_stmt(v)
    marks = acts.expert_marks(app().st.q)
    known = {k for _, ks, _ in X_GROUPS for k in ks}
    groups = X_GROUPS + [("그 밖", tuple(sorted({r["rel"] for r in rows} - known)), "")]
    out = []
    for title, rels, what in groups:
        gr = [r for r in rows if r["rel"] in rels]
        if not gr:
            continue
        left = sum(1 for r in gr if r["state"] not in ("확인", "거부"))
        out.append(f"<tr class='grp'><th colspan='4'>{E(title)} <span class='small'>{len(gr)}줄{', 아직 ' + str(left) if left else ', 모두 봄'}"
                   f"{(' · ' + E(what)) if what else ''}</span></th></tr>")
        for r in gr:
            g = em.get(r["id"], {}).get("근거_등급", "")
            nd = sum(1 for _ in doubts_of(f"stmt:{r['id']}"))
            dmark = ((" " + badge(f"의심 {nd}", "b-doubt")) if nd else "") + expert_badge(marks, r["id"])
            cl_ = open_clash_of().get(r["id"])
            if cl_:
                dmark += f" <a class='badge b-doubt' href='{U('/d/D2/' + cl_)}' title='할 일의 {E(RN('D2'))}에서 먼저 정합니다'>{E(RN('D2'))}</a>"
            vm = paired_html(r["id"])
            if vm:
                dmark += f"<div>{vm}</div>"
            cls = " class='x-no'" if r["state"] == "거부" else (" class='x-ok'" if r["state"] == "확인" else "")
            out.append(f"<tr id='st-{r['id']}'{cls}><td>{x_stmt_text(v, r)}{dmark}</td><td>{ev_list(r['id'], compact=True)}</td>"
                       f"<td style='white-space:nowrap;max-width:150px'>{grade_html(g)}</td>"
                       f"<td class='xcol'>{x_check_cell(r, here)}</td></tr>")
    return ("<table class='xtab'><tr><th style='width:22%'>진술(그날 있었다고 적은 것)</th><th>근거(의궤 면의 원문과 국역)</th>"
            "<th>근거 등급</th><th style='width:200px'>원문이 그 말을 하나</th></tr>" + "".join(out) + "</table>")


def open_clash_of() -> dict[int, str]:
    c = getattr(_req, "clash_of", None)
    if c is None:
        st = app().st
        c = {}
        for r in CLASH.raised(st):
            c.setdefault(r["a"], f"clash:{r['id']}")
            if r["b"]:
                c.setdefault(r["b"], f"clash:{r['id']}")
        for a_, b_ in CLASH.candidates(st):
            c.setdefault(a_, f"pair:{a_}-{b_}")
            c.setdefault(b_, f"pair:{a_}-{b_}")
        _req.clash_of = c
    return c


def x_view_table(v: dict, rows: list) -> str:
    em = edges_of_stmt(v)
    marks = acts.expert_marks(app().st.q)
    known = {k for _, ks, _ in X_GROUPS for k in ks}
    out = []
    for title, rels, what in X_GROUPS + [("그 밖", tuple(sorted({r["rel"] for r in rows} - known)), "")]:
        gr = [r for r in rows if r["rel"] in rels]
        if not gr:
            continue
        out.append(f"<tr class='grp'><th colspan='4'>{E(title)} <span class='small'>{len(gr)}줄{(', ' + E(what)) if what else ''}</span></th></tr>")
        for r in gr:
            vm = paired_html(r["id"])
            out.append(f"<tr><td>{x_stmt_text(v, r)}{expert_badge(marks, r['id'])}{('<div>' + vm + '</div>') if vm else ''}</td><td>{ev_list(r['id'], compact=True)}</td>"
                       f"<td style='white-space:nowrap;max-width:150px'>{grade_html(em.get(r['id'], {}).get('근거_등급', ''))}</td>"
                       f"<td>{badge('맞음', 'b-ok') if r['state'] == '확인' else badge('아직', 'b-wait')}</td></tr>")
    return ("<table class='xtab'><tr><th style='width:26%'>진술</th><th>근거(의궤 면의 원문과 국역)</th><th>근거 등급</th>"
            "<th>사람 확인</th></tr>" + "".join(out) + "</table>")


def golden_label(g: str) -> str:
    from pipeline import grade
    return grade.label(g)


def pages_trans(pids: list[str]) -> str:
    parts, ts = [], []
    for pid in pids:
        t = trans_of(pid)
        pg = pid.split(":")[-1]
        ok_ = t and (t["text"] or "").strip()
        if ok_:
            ts.append(t)
        parts.append(f"<div class='small' style='margin-top:4px'><b>{E(pg)}면</b></div>"
                     + (f"<div class='pre'>{E(t['text'])}</div>" if ok_ else f"<div class='small tr-none' data-p='{E(pid)}'>{NO_TR}{itkc_find(pid)}</div>"))
    if not parts:
        return ""
    srcs = list(dict.fromkeys(tr_src(t) for t in ts))
    head = (f"<div class='small'>국역 · {E('; '.join(srcs))} · 근거 아님</div>{tr_guess()}" if srcs else "<div class='small'>국역</div>")
    return head + f"<div class='tr-side ev-box'>{''.join(parts)}</div>"


def x_of_node(nid: str):
    return app().st.one("SELECT * FROM exemplar WHERE event = ? OR node = ? ORDER BY id LIMIT 1", nid, nid)


def when_fix(x, nxt: str) -> str:
    from pipeline import edtf
    st = app().st
    xid, old, orig = x["id"], x["period"] or "", x["orig_date"] or ""
    old_n = edtf.normalize(old)
    n_ln = sum(1 for r in st.q("SELECT period FROM stmt WHERE owner = ?", xid) if edtf.normalize(r["period"] or "") == old_n)
    nds = []
    for nid in dict.fromkeys(y for y in (x["event"], x["node"]) if y):
        n = st.one("SELECT period FROM node WHERE id = ?", nid)
        if n is not None and (not n["period"] or edtf.normalize(n["period"]) == old_n):
            nds.append(f"{node_name(nid)}({nid})")
    also = ", ".join(([f"노드 {', '.join(nds)}"] if nds else []) + ([f"이 사료 기준의 줄 가운데 같은 때를 단 {n_ln}줄"] if n_ln else []))
    return (f"<details id='when-fix' style='margin:6px 0;scroll-margin-top:70px'{' open' if q('fix') == 'when' else ''}><summary>때 고치기</summary>"
            f"<form method='post' action='{U('/act')}'>{hidden('set_period', nxt, f'exemplar:{xid}')}<input type='hidden' name='xid' value='{E(xid)}'>"
            f"<p class='small' style='margin:4px 0'>지금 값: 때 <b>{E(old or '미상')}</b>, 원문 날짜 <b>{E(orig or '없음')}</b>. "
            + (f"저장하면 {E(also)}도 함께 바뀝니다. " if also else "")
            + "승인되었거나 첫 확인을 받은 사료 기준과 그것을 쓰는 씬은 승인 대기로 돌아갑니다.</p>"
            "<p class='small' style='margin:4px 0'>날짜는 서기(그레고리력)로 적습니다.</p>"
            f"<label>서기 날짜 <span class='small'>(1701 한 해, 1701-02-03 그날, 1701-02 그달, 1701/1702 그 사이, 1701? 확실하지 않음, "
            f"[1701,1702] 둘 가운데 하나)</span></label><input type='text' name='period' value='{E(old)}' placeholder='예: 1701-02-03'>"
            f"<label>원문 날짜 <span class='small'>(사료의 글 그대로)</span></label><input type='text' name='orig_date' value='{E(orig)}'>"
            f"<label>메모 <span class='small'>(월일을 적으면 무엇으로 확인했는지 꼭 적습니다)</span></label>"
            f"{gold_memo('exemplar:' + x['id'])}<input type='text' name='memo'><div class='btns'><button class='pri'>때 저장</button></div></form></details>"
            "<script>(function(){var d=document.getElementById('when-fix');function o(){if(d&&location.hash==='#when-fix')d.open=true;}"
            "o();window.addEventListener('hashchange',o);})();</script>")


PERIOD_FORMS = "1701 한 해, 1701-02-03 그날, 1701-02 그달, 1701/1702 그 사이, 1701? 확실하지 않음, [1701,1702] 둘 가운데 하나"


def period_fix(n, nxt: str | None = None, open_: bool = False) -> str:
    nid = n["id"]
    old, orig = n["period"] or "", n["orig_date"] or ""
    xw = x_of_node(nid)
    if xw is not None:
        href = f"/x/{xw['id']}?fix=when" + (f"&back={urllib.parse.quote(nxt)}" if nxt else "") + "#when-fix"
        return (f"<p class='small' style='margin:4px 0'>이 노드는 사료 기준 {E(xw['title'] or xw['id'])}의 "
                f"{'사건이' if xw['event'] == nid else '사료 기준 노드'}라, 때는 그 사료 기준에서 고칩니다(사료 기준, 노드, 줄을 함께 고침). "
                f"<a href='{U(href)}'>사료 기준에서 때 고치기 →</a></p>")
    if n["state"] in ("합쳐짐", "버림"):
        return ""
    op = open_ or q("fix") == "period"
    return (f"<details id='period-fix' style='margin:6px 0;scroll-margin-top:70px'{' open' if op else ''}><summary>시기 고치기</summary>"
            f"<form method='post' action='{U('/act')}'>{hidden('node_period', nxt, f'node:{nid}')}<input type='hidden' name='node' value='{E(nid)}'>"
            f"<p class='small' style='margin:4px 0'>지금 값: 시기 <b>{E(old or '빈칸')}</b>, 원문 날짜 <b>{E(orig or '없음')}</b>.</p>"
            "<p class='small' style='margin:4px 0'>날짜는 서기(그레고리력)로 적습니다. 모르면 비웁니다(지금 값을 비울 때는 까닭을 메모에 적습니다).</p>"
            f"<label>시기 <span class='small'>({E(PERIOD_FORMS)})</span></label>"
            f"<input type='text' name='period' value='{E(old)}' placeholder='예: 1801/1850'>"
            f"<label>원문 날짜 <span class='small'>(사료의 글 그대로)</span></label><input type='text' name='orig_date' value='{E(orig)}'>"
            f"<label>메모 <span class='small'>(월일을 적으면 무엇으로 확인했는지 꼭 적습니다)</span></label>"
            f"{gold_memo('node:' + n['id'])}<input type='text' name='memo'><div class='btns'><button class='pri'>시기 저장</button></div></form></details>"
            "<script>(function(){var d=document.getElementById('period-fix');function o(){if(d&&location.hash==='#period-fix')d.open=true;}"
            "o();window.addEventListener('hashchange',o);})();</script>")


def claim_part(sid: str) -> str:
    claim = app().st.one("SELECT by FROM claim WHERE scene = ?", sid)
    return ((f"맡은 이: {E(claim['by'])}" if claim else "맡은 이 없음")
            + f" <form method='post' action='{U('/act')}' style='display:inline'>{hidden('claim')}<input type='hidden' name='scene' value='{E(sid)}'>"
            + ("<input type='hidden' name='release' value='1'><button>맡기 풀기</button>" if claim and claim["by"] == me()
               else "<button>이 씬 맡기</button>") + "</form>")


def view_exemplar(xid: str) -> bytes | None:
    a = app()
    v = build(a.st)
    x = v["exemplars"].get(xid)
    if x is None:
        return None
    _req.donebox = second_ui().rejudge_box(f"exemplar:{xid}", f"/d/2차/exemplar:{xid}")
    ex = loads(x["extra"], {}) or {}
    srcs = loads(x["sources"], []) or []
    src_rows = []
    for s in srcs:
        pl = ""
        if s.get("passages"):
            p0 = s["passages"][0]
            rec, art = p0.split(":")[0].split("_")[0], p0.split(":")[0]
            pl = (f"<a href='{U(f'/u/{rec}/{art}')}#p-{E(p0.split(':')[1])}'>{E(', '.join(p.split(':')[1] for p in s['passages']))}면</a>")
        so_ = a.st.one("SELECT level, extra FROM source WHERE key = ?", s["key"]) if s.get("key") else None
        lvc = ((f"<a href='{U('/d/A2/source:' + s['key'])}'>{E(level_text(so_['level'], so_['extra']) or '없음')}</a>"
                + ("" if (loads(so_["extra"], {}) or {}).get("사람") else " <span class='small'>(기계 기본값)</span>"))
               if so_ else f"{E(s.get('level', ''))} <span class='small'>(올릴 때 적힌 값)</span>")
        src_rows.append(f"<tr><td>사료 {s['no']}</td><td>{E(s.get('title', ''))}</td><td>{lvc}</td>"
                        f"<td>{pl or ('<a href=' + chr(39) + H(s.get('url', '')) + chr(39) + '>원문 주소</a>' if s.get('url') else '')}</td></tr>")
    xrows = a.st.q("SELECT * FROM stmt WHERE owner = ? AND state != '거부' ORDER BY rel, id", xid)
    scenes = [sid for sid, s in v["scenes"].items() if xid in (loads(s["exemplar"], []) or [])]
    sc_html = []
    for sid in scenes:
        s = v["scenes"][sid]
        code = s["code"]
        if sid in v["weaves"]:
            sc_html.append(weave_ui().card(v, sid, claim_part(sid)))
            continue
        texts = loads(s["texts"], []) or []
        tx = []
        nodes_here = {r["o"] for r in a.st.q("SELECT o FROM stmt WHERE owner = ? AND rel = 'ekc:depicts'", code)}
        for t in texts:
            body = t.get("text", "")
            spans = []
            for nid in nodes_here:
                n = a.st.one("SELECT name, hanja, extra FROM node WHERE id = ?", nid)
                if not n:
                    continue
                terms = [n["hanja"] or ""] + [o.get("hanja", "") for o in (loads(n["extra"], {}) or {}).get("orig", [])]
                for term in {TN.key(t2) for t2 in terms if t2}:
                    for s0, s1 in find_all(body, term):
                        spans.append((s0, s1, "m m-node", f"{n['name']} {nid}"))
            pages = ", ".join(p.split(":")[1] for p in t.get("passages") or [])
            tx.append(f"<h3>{E(t.get('label', ''))} <span class='small'>{E(pages)}면</span></h3>"
                      f"<div class='two'><div><div class='small'>원문</div><div class='txt ev-box'>{mark_text(body, spans)}</div></div>"
                      f"<div>{pages_trans(t.get('passages') or [])}</div></div>")
        crow = a.st.q("SELECT * FROM stmt WHERE owner = ? AND state != '거부' ORDER BY rel DESC, id", code)
        unmet = scene_unmet(v, sid)
        rep = v["report"]["scenes"].get(sid) or {}
        conds = "".join(f"<li>{'✓' if c['채움'] else '✗'} {E(c['이름'])}{(': ' + E(c['까닭'])) if c['까닭'] else ''}</li>"
                        for c in rep.get("조건", []))
        miss = loads(s["missing"], []) or []
        mev_ = (loads(s["extra"], {}) or {}).get("missing_ev") or {}
        sc_html.append(
            f"<div class='card'><h2 style='margin-top:0'>글 씬: {E(s['title'])} <span class='small mono'>{E(sid)} · {E(code)}</span>{weave_ui().seat_badge(v, sid)}</h2>"
            f"<p class='small'>{E(s['summary'] or '')}</p><p>{E(RN('E1'))} {dbl_badge('scene', sid)} · {claim_part(sid)} · "
            f"<a href='{U('/d/E1/scene:' + sid)}'>{E(RN('E1'))} 결정 화면</a></p>"
            f"{cells_html(v, sid)}<p class='small'>{E(CELLS_NOTE)}</p><details style='margin-top:8px' {'open' if unmet else ''}><summary>받아들임 조건</summary>"
            f"<ul class='tight'>{conds}</ul></details>{doubts_html('scene:' + sid)}"
            f"<div>{''.join(tx)}</div><div><h3>씬이 그리는 것(판정할 진술)</h3>"
            f"<table><tr><th>관계</th><th>노드</th><th>근거</th><th>등급</th><th>판정</th></tr>{stmt_rows(v, crow, True)}</table>"
            f"<h3>누락(있어야 하는데 씬에 없는 것) {badge('확인' if s['missing_state'] == '확인' else '초안', 'b-ok' if s['missing_state'] == '확인' else 'b-draft')}</h3>"
            f"<ul class='tight'>{''.join('<li>' + E(m) + miss_ev_html(mev_.get(m)) + quotes_tr(m, '') + '</li>' for m in miss) or '<li class=small>없음</li>'}</ul>"
            f"<a href='{U('/d/D4/scene:' + sid)}'>{E(RN('D4'))} 화면</a></div></div>")
    lay, actn = ex.get("layout") or {}, ex.get("action") or {}
    xr_ = x_row(a.st, xid)
    when_ = f"때: {E(x['period'] or '미상')}" + (f" (원문 날짜: {E(x['orig_date'])})" if x["orig_date"] else "")
    body = (f"<h1>{E(x['title'])}</h1><p class='lead'>에이전트가 의궤에서 그날 있었던 사람, 옷, 물건을 한 줄씩 적은 정답지(사료 기준)입니다. "
            f"행사: {nlink(x['event'], show_id=False) if x['event'] else '없음'}, "
            f"의례 유형: {nlink(x['ritual'], show_id=False) if x['ritual'] else '없음'}, {when_}.<br>지금 상태: {dbl_badge('exemplar', xid)} "
            f"<a class='btn' href='{U('/d/' + xr_ + '/exemplar:' + xid)}'>{'줄 확인하러 가기' if xr_ == '줄' else '승인하러 가기'}</a> "
            f"<span class='small mono' title='사료 기준 번호(추적용)'>{E(xid)}</span></p>"
            f"{when_fix(x, safe_next(q('back')) if q('back').startswith('/d/') else '/x/' + xid)}{doubts_html('exemplar:' + xid)}"
            + "".join(sc_html) +
            f"<div class='card'><h2 style='margin-top:0'>사료 기준의 진술(그날 실제로 무엇이 있었나)</h2>"
            f"<p class='small'>맞음, 틀림은 위의 '{'줄 확인하러 가기' if xr_ == '줄' else '승인하러 가기'}'에서 누릅니다. 틀림으로 뺀 줄은 여기 보이지 않습니다.</p>"
            f"{x_view_table(v, xrows)}"
            f"<h3>배치 · 인원</h3><p>{E(lay.get('text') or '사료가 말하지 않음')}</p>"
            f"<h3>동작 · 자세</h3><p>{E(actn.get('text') or '사료가 말하지 않음')}</p>"
            + (f"<h3>장소 메모</h3><p>{E(ex.get('place_note'))}</p>" if ex.get("place_note") else "")
            + f"<h3>사료</h3><table><tr><th>번호</th><th>사료</th><th>자료 종류</th><th>원문</th></tr>{''.join(src_rows)}</table></div>")
    return page(x["title"], body, "home")


def view_uigwe_list() -> bytes:
    st = app().st
    targets = set(st.meta("targets").split(",")) - {""}
    rows = st.q("SELECT p.record, COUNT(*) n, COUNT(DISTINCT p.article) a, s.title, s.period FROM passage p "
                "LEFT JOIN source s ON s.key = '장서각센터:' || p.record GROUP BY p.record ORDER BY s.period, p.record")
    trs = []
    for r in sorted(rows, key=lambda r: (r["record"] not in targets, year0(r["period"]) or 9999, r["period"] or "", r["record"])):
        rec = r["record"].replace("JSK_WA_", "")
        t = badge("골든 셋 대상", "b-ok") if r["record"] in targets else ""
        trs.append(f"<tr><td><a href='{U('/u/' + rec)}'>{E(r['title'] or rec)}</a> {t}</td><td>{E(r['period'] or '')}</td>"
                   f"<td>{r['a']}</td><td>{r['n']}</td></tr>")
    body = (f"<h1>의궤</h1><p class='lead'>장서각한국학자료센터의 의궤 {len(rows)}책 원문입니다. \"골든 셋 대상\" 표지가 붙은 책이 "
            f"지금 확인하는 책이고, 나머지는 비교해 볼 때 엽니다. 책을 누르면 조목 목차가, 조목을 누르면 면마다의 원문이 열립니다. "
            f"진술의 근거는 이 면을 가리킵니다.</p><table><tr><th>의궤</th><th>엮은 해</th><th>조목 수</th><th>면 수</th></tr>{''.join(trs)}</table>")
    return page("의궤", body, "u")


def uigwe_toc(rec: str) -> list[dict]:
    st = app().st
    arts = st.q("SELECT article, section, MIN(ord) o, GROUP_CONCAT(page, ' ') pages, COUNT(*) n FROM passage WHERE record = ? "
                "GROUP BY article ORDER BY article", "JSK_WA_" + rec)
    out: list[dict] = []
    grp_, no = None, 0
    for r in arts:
        art_ = r["article"].replace("JSK_WA_", "")
        pg_ = [x for x in (r["pages"] or "").split() if x != "0"]
        g_ = art_.split("_")[1] if art_.count("_") >= 2 else ""
        if grp_ is not None and g_ != grp_ and pg_ and re.fullmatch(r"1[ab]", pg_[0]):
            out.append({"grp": True})
        grp_ = g_
        no += 1
        out.append({"no": no, "art": art_, "tail": art_.split("_", 1)[1] if "_" in art_ else art_, "section": r["section"] or "",
                    "rng": (pg_[0] if len(pg_) == 1 else f"{pg_[0]}~{pg_[-1]}") if pg_ else "면 표시 없음", "n": r["n"]})
    return out


def uigwe_toc_entry(rec: str, art: str) -> dict | None:
    return next((x for x in uigwe_toc(rec) if x.get("art") == art), None)


def view_uigwe(rec: str) -> bytes | None:
    st = app().st
    full = "JSK_WA_" + rec
    s = st.one("SELECT * FROM source WHERE key = ?", "장서각센터:" + full)
    toc = uigwe_toc(rec)
    if not toc:
        return None
    trs = []
    for r in toc:
        if r.get("grp"):
            trs.append("<tr class='grp'><th colspan='4'>여기부터 장 번호를 1a부터 다시 셉니다</th></tr>")
            continue
        pic = " " + badge("그림은 장서각센터에서") if is_picture(r["section"]) else ""
        trs.append(f"<tr id='a-{r['no']}'><td class='small'>{r['no']}</td><td><a href='{U('/u/' + rec + '/' + r['art'])}'>{E(r['section'])}</a>{pic}"
                   f"<br><span class='mono small'>{E(r['tail'])}</span></td>"
                   f"<td class='small'>{E(r['rng'])}</td><td>{r['n']}</td></tr>")
    trs = "".join(trs)
    ext = loads(s["extra"], {}) if s else {}
    hj = []
    for h in st.q("SELECT key, url, extra FROM source WHERE db = '자료포털' AND record = ? ORDER BY key", "장서각센터:" + full):
        hx = loads(h["extra"], {}) or {}
        if not hx.get("해제"):
            continue
        paras = "".join(f"<p>{E(x)}</p>" for x in hx["해제"].split("\n") if x.strip())
        hj.append(f"<div class='card'><h2 style='margin-top:0'>해제</h2>{paras}"
                  f"<p class='small'>이 해제는 한국학자료포털이 쓴 설명입니다. "
                  f"진술의 근거 칸에 넣을 때는 이 키를 씁니다: <span class='mono'>{E(h['key'])}</span> "
                  f"<a href='{H(h['url'] or '')}' target='_blank' rel='noopener'>한국학자료포털에서 보기</a></p></div>")
    body = (f"<h1>{E(s['title'] if s else rec)}</h1><p class='lead'>{E((ext or {}).get('definition', ''))} "
            f"<a href='{H(s['url'] if s else '')}' target='_blank' rel='noopener'>장서각센터에서 보기</a></p>"
            + "".join(hj) +
            f"<p class='small'>조목을 누르면 면마다의 원문과 국역(있는 조목만)이 열립니다. 번호는 이 표의 차례이고, 조목 이름 아래 작은 글씨는 "
            f"키 끝(예: 005_001)이라 키로도 이 화면에서 찾을 수 있습니다.</p>"
            f"<table><tr><th>번호</th><th>조목</th><th>면</th><th>면 수</th></tr>{trs}</table>")
    return page(s["title"] if s else rec, ex_banner() + body, "u")


def trans_side_page(t, blue: list | None = None, orange: list | None = None) -> str:
    doubts = loads(t["doubts"], []) or []
    edge = (f" <span class='badge' title='면 경계에서 문장이 끊김: 앞뒤 면을 함께 보십시오'>"
            f"{E({'둘 다': '앞뒤 면과 이어짐'}.get(t['edge'], t['edge']))}</span>" if t["edge"] and t["edge"] != "없음" else "")
    blue, orange = blue or [], orange or []
    what = ", ".join(x for x in (
        f"<span class='m m-node'>파랑</span>은 원문에 칠한 노드의 한글 이름({len(blue)}곳)" if blue else "",
        "<span class='tro'>엷은 주황</span>은 원문의 주황 근거 구절에 맞는 문장" if orange else "") if x)
    return (tr_head(t, edge) + tr_guess(what)
            + f"<div class='tr-side'><div class='pre'>{tr_paint(t['text'] or '', blue, orange, '이 진술의 근거 구절에 맞는 문장(어림)')}</div>"
            + (f"<div class='small' style='margin-top:6px'><b>번역이 확실하지 않은 곳 {len(doubts)}</b></div><ul class='tight small'>"
               + "".join(f"<li>{E(x)}</li>" for x in doubts) + "</ul>" if doubts else "")
            + "</div>")


def trans_block(t) -> str:
    if not t:
        return ""
    notes = loads(t["notes"], []) or []
    li = lambda xs: "<ul class='tight'>" + "".join(f"<li>{E(x)}</li>" for x in xs) + "</ul>"
    return (f"<details class='tr'><summary class='small'>국역 더 보기: "
            + (f"국역의 주 {len(notes)}개, " if notes else "") + "출처</summary>"
            f"<p class='small warn'>연구진의 작업을 돕도록 둔 학자 번역입니다. 판정은 원문으로 하고, 이 국역은 근거나 인용으로 옮기지 않습니다. "
            f"골든 셋과 내보내기에는 들지 않습니다.</p>"
            + (f"<div class='small'>주</div>{li(notes)}" if notes else "")
            + f"<p class='small'>출처: {E(t['src'] or t['model'] or '')}</p></details>")


def view_help_terms() -> bytes:
    p = ROOT / "server" / "낱말-새웹.md"
    text = p.read_text(encoding="utf-8") if p.is_file() else "# 낱말 풀이\n\n준비 중입니다."
    return page("낱말 풀이", md.render(text, link=lambda x: url(x) if x.startswith("/") else x), "terms")


def is_picture(section: str | None) -> bool:
    sec = section or ""
    return "圖說" in sec or "圖式" in sec or sec.endswith("圖")


def owner_short(o: str) -> str:
    if not o:
        return ""
    st = app().st
    x = st.one("SELECT title FROM exemplar WHERE id = ?", o)
    if x and x["title"]:
        return f"<span class='small' title='{E(o)}'>사료 기준: {E(x['title'])}</span>"
    sc = st.one("SELECT title FROM scene WHERE code = ? OR id = ?", o, o)
    if sc and sc["title"]:
        return f"<span class='small' title='{E(o)}'>씬: {E(sc['title'])}</span>"
    return f"<span class='small'>{E(o)}</span>"


def u_jump(x: str, art: str = ""):
    st = app().st
    x = x.replace("JSK_WA_", "")
    art = art.replace("JSK_WA_", "")
    if art:
        return ("redirect", f"/u/{x}/{art}") if st.val("SELECT 1 FROM passage WHERE article = ? LIMIT 1", "JSK_WA_" + art) else None
    a_, _, pg = x.partition(":")
    if st.val("SELECT 1 FROM passage WHERE record = ? LIMIT 1", "JSK_WA_" + a_):
        return ("redirect", f"/u/{a_}")
    r = st.one("SELECT record FROM passage WHERE article = ? LIMIT 1", "JSK_WA_" + a_)
    if r:
        return ("redirect", f"/u/{r['record'].replace('JSK_WA_', '')}/{a_}" + (f"#p-{pg}" if pg else ""))
    return None


def view_help_trans() -> bytes:
    p = ROOT / "server" / "국역-안내.md"
    text = p.read_text(encoding="utf-8") if p.is_file() else "# 국역 안내\n\n준비 중입니다."
    return page("국역 안내", md.render(text, link=lambda x: url(x) if x.startswith("/") else x) + itkc_table(), "help")


def itkc_table() -> str:
    return ""


def passage_card(p, rec: str, art: str, t=None, show_aks: bool = True, hl_quotes: list | None = None,
                 tr_hl: list | None = None) -> str:
    st = app().st
    text = p["text"] or ""
    spans, nms = [], []
    for m in st.q("SELECT * FROM mention WHERE passage = ?", p["id"]):
        if m["origin"] == "AKS 표지" and not show_aks:
            continue
        cls = "m m-node" if m["node"] else f"m m-{m['cls']}"
        title = (node_name(m["node"]) + " " + m["node"]) if m["node"] else f"장서각센터 표지: {AKS_CLS.get(m['cls'], m['cls'])}"
        spans.append((m["start"], min(m["end"], len(text)), cls, title))
        if m["node"]:
            nms.append((m["start"], m["node"], m["text"] or text[m["start"]:m["end"]]))
    for qt in hl_quotes or []:
        for s0, s1 in quote_spans(text, qt):
            spans.insert(0, (s0, s1, "hl", "이 진술의 근거"))
    hl_spans = [(s0, s1) for s0, s1, c, _ in spans if c == "hl"]
    spans = [(s0, s1, c, t_) for s0, s1, c, t_ in spans if c == "hl" or not any(h0 <= s0 < h1 for h0, h1 in hl_spans)]
    nms = [(nid, src) for s0, nid, src in nms if not any(h0 <= s0 < h1 for h0, h1 in hl_spans)]
    body = mark_text(text, spans)
    used = st.q("SELECT DISTINCT s.id, s.s, s.rel, s.o, s.owner FROM stmt_ev e JOIN stmt s ON s.id = e.stmt "
                "WHERE e.passage = ? AND s.state != '거부' ORDER BY s.owner, s.id", p["id"])
    ul = "".join(f"<li><a href='{U(f'/u/{rec}/{art}')}?hl={u_['id']}#p-{E(p['page'])}'>{nchip(u_['s'])} "
                 f"{E(REL_KO.get(u_['rel'], u_['rel']))} {nchip(u_['o'])}</a> {owner_short(u_['owner'] or '')}</li>"
                 for u_ in used[:40])
    if not text.strip():
        right = "<div class='small'>글이 없는 면입니다.</div>"
    elif t and (t["text"] or "").strip():
        right = trans_side_page(t, tr_node_spans(t["text"], [(node_nh(nid)[0], src) for nid, src in nms]), tr_hl)
    else:
        right = tr_none(p["id"], box=True)
    head_ = (f"<b>{E(p['page'])}면</b>" if p["page"] != "0" else
             "<b>면 표시 없음</b> <span class='small'>(원문 자료에 면 표시가 없는 글입니다. 면 그림에서 앞뒤 면을 보십시오)</span>")
    return (f"<div class='card' id='p-{E(p['page'])}'>{head_} <span class='small'>근거로 쓸 때의 면 번호: <span class='mono'>{E(p['id'])}</span></span>"
            f"<div class='two'><div><div class='small'>원문</div><div class='txt'>{body or '<span class=small>(글 없음)</span>'}</div></div>"
            f"<div>{right}</div></div>"
            + (f"<details><summary class='small'>이 면을 근거로 쓴 진술 {len(used)}개(진술을 누르면 그 근거 구절을 주황으로 칠합니다)</summary>"
               f"<ul class='tight' style='max-height:320px;overflow:auto'>{ul}</ul></details>" if used else "")
            + f"{trans_block(t)}</div>")


def view_article(rec: str, art: str) -> bytes | None:
    a = app()
    st = a.st
    full = "JSK_WA_" + art
    pas = st.q("SELECT * FROM passage WHERE article = ? ORDER BY ord", full)
    if not pas:
        return None
    rtitle = st.val("SELECT title FROM source WHERE key = ?", "장서각센터:JSK_WA_" + rec, default=rec)
    aurl = st.val("SELECT url FROM source WHERE key = ?", "장서각센터:" + full, default="")
    hl = q("hl")
    hl_quotes = {}
    if num(hl) is not None:
        for r in st.q("SELECT passage, quote FROM stmt_ev WHERE stmt = ?", int(hl)):
            hl_quotes.setdefault(r["passage"], []).append(r["quote"])
    show_aks = q("aks", "1") == "1"
    trs = {r["passage"]: r for r in st.q("SELECT t.* FROM trans t JOIN passage p ON p.id = t.passage WHERE p.article = ? AND t.kind = ?",
                                         full, TR_KIND)}
    tr_hl: dict[str, list] = {}
    for p in pas:
        for qt in hl_quotes.get(p["id"], []):
            qs = quote_spans(p["text"] or "", qt)
            if qs:
                fc = tr_find_ctx(p["id"], p["text"] or "", trs.get(p["id"]), qs[0][0],
                                 qs[-1][1] if qs[-1][1] - qs[0][0] < 200 else qs[0][1])
                if fc:
                    tr_hl.setdefault(fc[4] or p["id"], []).append((fc[1], fc[2]))
    out = [passage_card(p, rec, art, trs.get(p["id"]), show_aks, hl_quotes.get(p["id"], []), tr_hl.get(p["id"])) for p in pas]
    legend = " ".join(f"<span class='m m-{k}'>{E(v)}</span>" for k, v in AKS_CLS.items() if k != "노드")
    tog = f"<a href='{U(f'/u/{rec}/{art}')}?aks={'0' if show_aks else '1'}{('&hl=' + hl) if num(hl) is not None else ''}'>장서각센터 밑줄 {'감추기' if show_aks else '보이기'}</a>"
    nfull = sum(1 for p in pas if (p["text"] or "").strip())
    if trs:
        srcs = "; ".join(dict.fromkeys(tr_src(t) for t in trs.values()))
        tog += (f" · 국역: 글이 있는 {nfull}면 가운데 {len(trs)}면에 있습니다(원문 오른쪽, {E(srcs)}. "
                f"학자 번역을 연구진의 작업 보조로 둔 것이라 근거 아님, <a href='{U('/help/trans')}'>국역 안내</a>)")
    else:
        tog += f" · 국역: 이 조목에는 국역이 없습니다(<a href='{U('/help/trans#find')}'>국역 안내와 찾을 곳</a>)"
    legend_box = (f"<div class='card' style='padding:8px 14px'><b>색 읽는 법</b>: <span class='m m-node'>파란 바탕</span>은 노드(그래프에 넣은 대상)의 "
                  f"원문 이름입니다. <mark class='hl'>주황 형광펜</mark>은 진술 하나의 근거로 짚은 구절만 뜻하며, 면 아래 \"이 면을 근거로 쓴 진술\"을 열어 "
                  f"진술을 누르면 나타납니다. 색 밑줄은 장서각센터가 원문에 붙인 표지입니다: {legend}. "
                  f"오른쪽 국역 칸의 <span class='m m-node'>파랑</span>과 <span class='tro'>엷은 주황</span>은 원문의 칠을 따라 국역에서 찾아 칠한 "
                  f"어림이라 다른 곳일 수 있습니다. "
                  f"<a href='{U('/help')}'>도움말</a>의 색과 꼴 읽는 법에 더 있습니다.</div>")
    hl_box = ""
    if num(hl) is not None:
        hs = st.one("SELECT s, rel, o FROM stmt WHERE id = ?", int(hl))
        if hs:
            hl_box = (f"<p class='card' style='padding:8px 14px'><mark class='hl'>주황 바탕</mark>은 진술 「{nchip(hs['s'])} "
                      f"{E(REL_KO.get(hs['rel'], hs['rel']))} {nchip(hs['o'])}」의 근거로 짚은 구절입니다. "
                      f"<a href='{U(f'/u/{rec}/{art}')}'>주황 지우기</a></p>")
    pic_box = ""
    if is_picture(pas[0]["section"]):
        pic_box = (f"<p class='flash f-warn'>이 조목은 그림이 본체인 도설(圖說)입니다. 이 웹에는 그림 곁의 글만 있고 그림은 없습니다. "
                   f"그림은 <a href='{H(aurl)}' target='_blank' rel='noopener'>장서각센터 원문(면 그림)</a>에서 같은 면 번호를 찾아 함께 보십시오.</p>")
    body = (f"<h1>{E(rtitle)} · {E(pas[0]['section'] or '')}</h1><p class='lead'><a href='{U('/u/' + rec)}'>목차로</a> · "
            f"<a href='{H(aurl)}' target='_blank' rel='noopener'>장서각센터 원문(면 그림)</a> · {tog}</p>"
            + pic_box + hl_box + legend_box + "".join(out))
    return page(rtitle, ex_banner() + body, "u")


def row_han(r) -> str:
    h = HJ.node_hanja(r["name"], r["hanja"] or "", (loads(r["extra"], {}) or {}).get("orig") or [])
    return f" <span class='hj'>{E(h)}</span>" if h else ""


NODE_STATE_KO = {"제안": "제안 노드", "초안": "새 노드", "정식": "정식", "합쳐짐": "합쳐진 노드", "버림": "버린 노드"}


def view_nodes() -> bytes:
    st = app().st
    flt = q("state")
    sq = q("q").strip()
    where = "WHERE state = ?" if flt else "WHERE state NOT IN ('합쳐짐', '버림')"
    args: list = [flt] if flt else []
    if sq:
        where += " AND (name LIKE ? OR hanja LIKE ? OR id LIKE ? OR alt LIKE ?)"
        args += [f"%{sq}%"] * 4
    rows = st.q(f"SELECT n.*, (SELECT COUNT(*) FROM stmt s WHERE (s.s = n.id OR s.o = n.id) AND s.state != '거부') used, "
                f"(SELECT COUNT(*) FROM mention m WHERE m.node = n.id) men FROM node n {where} ORDER BY cls, sub, name", *args)
    groups: dict[str, list] = {}
    for r in rows:
        groups.setdefault(class_path(r["cls"], r["sub"]) if r["state"] != "초안" else "새 노드(범주 확인 전)", []).append(r)
    out = []
    for g, rs in groups.items():
        out.append(f"<h3>{E(g)} <span class='small'>{len(rs)}</span></h3><div>" + " ".join(
            f"<a class='badge {'b-prop' if r['state'] == '제안' else 'b-draft' if r['state'] == '초안' else ''}' "
            f"href='{U('/n/' + urllib.parse.quote(r['id']))}' title='진술 {r['used']}개, 의궤에 이름이 나온 곳 {r['men']}곳'>"
            f"<b>{E(r['name'])}</b>{row_han(r)} <span class='mono small'>{E(r['id'])}</span></a>" for r in rs) + "</div>")
    cnt = {r["state"]: r["n"] for r in st.q("SELECT state, COUNT(*) n FROM node GROUP BY state")}
    f_links = " / ".join((f"<b>{E(NODE_STATE_KO[s_])} {cnt.get(s_, 0)}</b>" if s_ == flt else
                          f"<a href='{U('/n?state=' + urllib.parse.quote(s_))}'>{E(NODE_STATE_KO[s_])} {cnt.get(s_, 0)}</a>")
                         for s_ in ("제안", "초안", "정식", "합쳐짐", "버림"))
    f_links += " / " + ("<b>모두</b>" if not flt else f"<a href='{U('/n')}'>모두</a>")
    find = (f"<form method='get' action='{U('/n')}' style='margin:8px 0'>"
            + (f"<input type='hidden' name='state' value='{E(flt)}'>" if flt else "")
            + f"<label>이름, 한자, 번호로 찾기</label><div style='display:flex;gap:6px'><input type='text' name='q' value='{E(sq)}' placeholder='예: 촛대, 燭臺, M03'>"
            f"<button style='flex:none;white-space:nowrap'>찾기</button></div></form>")
    empty = ("<p class='small'>찾는 말에 맞는 노드가 없습니다. 한자나 다른 이름으로도 찾아보세요.</p>"
             f"<p class='small'><a href='{U('/sources?q=' + urllib.parse.quote(sq))}'>근거목록에서 같은 말로 찾기</a> "
             f"(의궤 기사나 사전 항목은 노드가 아니라 근거목록에 있습니다)</p>" if sq
             else "<p class='small'>이 상태의 노드가 없습니다.</p>")
    body = (f"<h1>노드</h1><p class='lead'>노드는 그래프에 넣는 대상 하나(사람, 물건, 옷, 의례, 곳)입니다. 이름을 누르면 그 노드 화면에서 "
            f"이름 바꾸기, 다른 노드에 합치기, 합치기 되돌리기, 사전 잇기를 합니다. 이름 곁의 번호(예: M18)는 합칠 노드를 적을 때 씁니다.</p>"
            f"<p class='small'>색: 주황은 제안 노드(받을지 아직 정하지 않음), 보라는 새 노드(범주를 아직 확인하지 않음), 회색은 정식(사람이 확인함)입니다.</p>"
            f"<p class='small'>상태로 거르기: {f_links}</p>{find}" + ("".join(out) or empty))
    return page("노드", body, "n")


DICT_DBS = "('KDP', '민백', '실록사전', '반차도')"
RE_HAN = re.compile(r"[㐀-鿿豈-﫿\U00020000-\U0003134f]")


def _ex(r) -> dict:
    x = loads(r["extra"], {})
    return x if isinstance(x, dict) else {}


def node_han(n) -> set[str]:
    ex = loads(n["extra"], {}) or {}
    terms = [n["hanja"] or ""] + [o.get("hanja") or "" for o in ex.get("orig") or [] if isinstance(o, dict)]
    return set(RE_HAN.findall(TN.key("".join(terms))))


def dict_find(sq: str, han: set[str], limit: int) -> list:
    exd = sorted(RIGHTS.excluded(app().st))
    exq = f" AND db NOT IN ({','.join('?' * len(exd))})" if exd else ""
    sq = (sq or "").strip()
    if len(sq) == 1:
        hs = sorted(han | ({sq} if re.match(r"[\u3400-\u9fff\uf900-\ufaff]", sq) else set()))
        hq = "".join(" OR extra LIKE ?" for _ in hs)
        rows = app().st.q(f"SELECT key, db, title, url, extra FROM source WHERE (title = ? OR title LIKE ?{hq}) AND db IN {DICT_DBS}{exq} "
                          "ORDER BY db, LENGTH(title) LIMIT 2000", sq, sq + "(%", *[f"%{h}%" for h in hs], *exd)

        def hz(r):
            return str(_ex(r).get("hanja") or "")
        rows = [r for r in rows if r["title"] == sq or r["title"].startswith(sq + "(") or any(h in hz(r) for h in hs)]
        return sorted(rows, key=lambda r: (0 if hz(r) in hs else 1, 0 if r["title"].startswith(sq) else 1, len(hz(r)) or 99))[:limit]
    rows = app().st.q(f"SELECT key, db, title, url, extra FROM source WHERE title LIKE ? AND db IN {DICT_DBS}{exq} "
                      "ORDER BY db, LENGTH(title) LIMIT ?", f"%{sq}%", *exd, 2000 if han else limit)
    if han:
        rows = sorted(rows, key=lambda r: -len(han & set(TN.key(str(_ex(r).get("hanja") or "")))))
    return rows[:limit]


def class_name(sub: str) -> str:
    return SCHEMA.display_name(sub or "") or (sub or "")


def class_group(sub: str, upper: str) -> str:
    return "미분류" if sub == "미분류" else CLASS_KO.get(upper, upper or "")


def class_path(cls: str, sub: str) -> str:
    up, low = CLASS_KO.get(cls, cls or ""), class_name(sub)
    if not low:
        return up
    return low if (not up or sub == "미분류" or low.startswith(up)) else f"{up} > {low}"


CLASS_WEB_DESC: dict[str, str] = {}


def class_bound() -> str:
    return ""


def class_desc(sub: str) -> str:
    web = CLASS_WEB_DESC.get(sub) or CLASS_WEB_DESC.get(class_name(sub))
    if web:
        return f"<div class='small'>{E(web)}</div>"
    v = SCHEMA.subclasses(True).get(sub) or {}
    ex = ", ".join(v.get("examples") or [])
    return (f"<div class='small'>{E(v.get('desc') or '')}</div>"
            + (f"<div class='small'><b>보기</b> {E(ex)}</div>" if ex else "")
            + (f"<div class='small'><b>헷갈리는 이웃</b> {E(v['neighbors'])}</div>" if v.get("neighbors") else ""))


def prop_words(words: str) -> str:
    ws = [w.strip() for w in re.split(r"[;；]", words or "") if w.strip()]
    if not ws:
        return ""
    parts = []
    for w in ws:
        m = re.fullmatch(r"(.+?)\((\d+)\)", w)
        parts.append(f"{m.group(1)}({'맞는 항목 없음' if m.group(2) == '0' else m.group(2) + '건'})" if m else w)
    return f"<br><span class='small'>에이전트가 사전에서 찾아본 말: {E(', '.join(parts))}</span>"


def note_text(note: str) -> str:
    t = (note or "").strip()
    m = re.fullmatch(r"사람이 만듦: (.*)\(에이전트\)", t, re.S)
    if m:
        t = f"에이전트가 만듦: {m.group(1)}"
    m = re.fullmatch(r"에이전트가 만듦: 사료 기준 (M\d+-\d+)의 사료 (\d+) (.*)", t, re.S)
    if m:
        try:
            xt = app().st.val("SELECT title FROM exemplar WHERE id = ?", m.group(1), default="") or m.group(1)
        except Exception:
            xt = m.group(1)
        return f"에이전트가 사료 기준 「{xt}」의 {m.group(2)}번째 사료 {m.group(3).strip()}에서 이 이름을 뽑았습니다."
    m = re.fullmatch(r"후보 (.+?) (\S+)에서 고름", t)
    if m:
        return f"옛 분석이 {m.group(1)}의 항목({m.group(2)})을 골라 세운 노드입니다."
    if re.fullmatch(r"선택지 없음\(\d단계\)", t):
        return "옛 분석이 사전에서 맞는 항목을 찾지 못해 세운 노드입니다."
    return t


def name_terms(n) -> list[str]:
    ex = loads(n["extra"], {}) or {}
    out: list[str] = []
    for h in [n["hanja"] or ""] + [o.get("hanja") or "" for o in ex.get("orig") or [] if isinstance(o, dict)]:
        k = TN.key(h)
        if len(k) >= 2 and k not in out:
            out.append(k)
        if n["cls"] == "Actor" and len(k) == 3 and k[1:] not in out:
            out.append(k[1:])
    return out


def _node_pages(n) -> list[tuple]:
    st = app().st
    nid = n["id"]
    exd = RIGHTS.excluded(st)
    pids: list[str] = []
    men: dict[str, set] = {}
    if "장서각센터" not in exd:
        for m in st.q('SELECT passage, start, "end" AS e FROM mention WHERE node = ? ORDER BY passage, start', nid):
            if m["passage"] not in pids:
                pids.append(m["passage"])
            men.setdefault(m["passage"], set()).add((m["start"], m["e"]))
    quotes: dict[str, list] = {}
    for r in st.q("SELECT e.passage, e.src, e.quote FROM stmt_ev e JOIN stmt s ON s.id = e.stmt "
                  "WHERE (s.s = ? OR s.o = ?) AND s.state != '거부' AND e.passage != '' ORDER BY e.passage", nid, nid):
        if RIGHTS.src_db(r["src"]) in exd:
            continue
        if r["passage"] not in pids:
            pids.append(r["passage"])
        quotes.setdefault(r["passage"], []).append(r["quote"] or "")
    terms = name_terms(n)
    rows = []
    for pid in pids:
        p = st.one("SELECT * FROM passage WHERE id = ?", pid)
        if not p:
            continue
        text = p["text"] or ""
        sp = {(a, min(b, len(text))) for a, b in men.get(pid, set()) if a < len(text)}
        for t in terms:
            sp |= set(find_all(text, t))
        qs = sorted({x for qt in quotes.get(pid, []) for x in quote_spans(text, qt)})
        rows.append((p, sorted(sp), qs))
    rows.sort(key=lambda r: not r[2])
    return rows


def node_snippet(n, width: int = 28) -> str:
    rows = _node_pages(n)
    pick = next(((p, sp, "이 노드") for p, sp, _ in rows if sp), None) or next(((p, qs, "근거") for p, _, qs in rows if qs), None)
    if not pick:
        return "<span class='small'>원문 면 없음</span>"
    p, sp, lab = pick
    text = p["text"] or ""
    a, b = sp[0]
    lo, hi = max(0, a - width), min(len(text), b + width)
    body = mark_text(text[lo:hi], [(x - lo, y - lo, "nm" if lab == "이 노드" else "hl", lab) for x, y in sp if x >= lo and y <= hi])
    rec, art = p["record"].replace("JSK_WA_", ""), p["article"].replace("JSK_WA_", "")
    return (f"<div class='small'><a href='{U(f'/u/{rec}/{art}')}#p-{E(p['page'])}'>{E(rec)} {E(p['page'])}면</a>"
            f"{' (이름이 그대로 없어 근거 인용)' if lab == '근거' else ''}</div>"
            f"<div class='snip'>{'…' if lo else ''}{body}{'…' if hi < len(text) else ''}</div>"
            + snippet_trans(p, text, a, b, n["name"] or "", lab == "이 노드"))


TR_KIND = "기존 국역"
NO_TR = "이 면에는 국역이 없습니다."
_RE_PAREN_HAN = re.compile(r"\(([\u3400-\u9fff\uf900-\ufaff]+)\)")
_RE_TR_CITE = re.compile(r"\s*-?\s*《")
_RE_TR_END = re.compile(r"\n|다\.|[.?!。](?=\s)")


def _tr_split(tx: str) -> list[tuple[int, int]]:
    out, lo = [], 0
    for m in _RE_TR_END.finditer(tx + "\n"):
        hi = m.start() if m.group() == "\n" else m.end()
        while lo < hi and tx[lo] in " \t":
            lo += 1
        if hi > lo:
            out.append((lo, min(hi, len(tx))))
        lo = m.end()
    return out


def _sent_around(tx: str, i: int, j: int, room: int = 110) -> tuple[int, int]:
    for lo, hi in _tr_split(tx):
        if lo <= i < hi or (i < lo and j > lo):
            return max(lo, i - room), min(hi, j + room)
    return max(0, i - room), min(len(tx), j + room)


_READ: dict = {"n": -1, "m": {}}
_RE_KO_HAN = re.compile(r"([가-힣]+)\(([\u3400-\u9fff\uf900-\ufaff]+)\)")


def _readings() -> dict[str, str]:
    st = app().st
    n = st.val("SELECT COUNT(*) FROM trans WHERE kind = ?", TR_KIND, default=0)
    if _READ["n"] != n:
        votes: dict[str, dict[str, int]] = {}
        for r in st.q("SELECT text FROM trans WHERE kind = ?", TR_KIND):
            for m in _RE_KO_HAN.finditer(r["text"] or ""):
                ko, hj = m.group(1), TN.key(m.group(2))
                if len(ko) == len(hj):
                    for h, k in zip(hj, ko):
                        votes.setdefault(h, {}).setdefault(k, 0)
                        votes[h][k] += 1
        _READ.update(n=n, m={h: max(v, key=v.get) for h, v in votes.items()})
    return _READ["m"]


def _sent_by_hanja(tx: str, src: str, pos: float | None = None) -> tuple[int, int, list] | None:
    key = TN.key(src)
    rd = _readings() if getattr(_req, "app", None) else {}
    ko = [rd.get(ch, "") for ch in key]
    bis = {ko[i] + ko[i + 1] for i in range(len(ko) - 1) if ko[i] and ko[i + 1]}
    best = None
    n = max(len(tx), 1)
    for lo, hi in _tr_split(tx):
        seg = tx[lo:hi]
        if _RE_TR_CITE.match(seg):
            continue
        toks = [(x.start(), x.end()) for x in _RE_PAREN_HAN.finditer(tx, lo, hi)
                if len(TN.key(x.group(1))) >= 2 and TN.key(x.group(1)) in key]
        flat = re.sub(r"\s|\([^)]*\)", "", seg)
        score = 1.5 * sum(len(TN.key(tx[x + 1:y - 1])) for x, y in toks) + sum(1 for b2 in bis if b2 in flat)
        if not score:
            continue
        score -= 8 * abs((lo + hi) / 2 / n - pos) if pos is not None else 0
        if best is None or score > best[0]:
            best = (score, lo, hi, toks)
    return (best[1], best[2], best[3]) if best else None


def trans_of(pid: str):
    return app().st.one("SELECT * FROM trans WHERE passage = ? AND kind = ?", pid, TR_KIND) if pid else None


def tr_src(t) -> str:
    s = (t["src"] or t["model"] or "") if t else ""
    return re.sub(r"^국역\s+", "", re.split(r",\s*(?:한국고전종합DB|https?://)", s)[0].strip())


def tr_head(t, more: str = "") -> str:
    return f"<div class='small'>국역 · {E(tr_src(t))} · 근거 아님{more}</div>"


TR_GUESS = "국역의 칠은 원문 표시에 맞춘 어림입니다. 국역은 면 단위라 원문과 문장 짝이 없어, 다른 곳일 수 있습니다."
TRK = ("<span class='trk'>국역</span><span class='trgb' title='원문 조각에 맞춰 고른 문장입니다(어림). 다른 문장일 수 있습니다.'>어림</span>")


def tr_guess(what: str = "") -> str:
    return f"<div class='trg'><b>어림</b> {TR_GUESS}{(' 칠한 것: ' + what + '.') if what else ''}</div>"


def tr_node_spans(tx: str, pairs) -> list[tuple[int, int, str]]:
    rd = _readings()
    found = []
    for name, src in dict.fromkeys(pairs):
        hj = TN.key(src or "")
        ko = "".join(rd.get(ch, "") for ch in hj)
        for term in (TN.key(name or ""), ko if len(ko) == len(hj) else ""):
            if len(term) < 2 or term in HJ.NODE_STOP:
                continue
            occ = find_all(tx, term)
            if occ:
                found += [(a, b, name or term) for a, b in occ]
                break
    out: list[tuple[int, int, str]] = []
    for a, b, nm in sorted(found, key=lambda x: (x[0] - x[1], x[0])):
        if not any(a < y and x < b for x, y, _ in out):
            out.append((a, b, nm))
    return sorted(out)


def tr_paint(tx: str, blue: list, orange: list, otitle: str) -> str:
    def seg(lo: int, hi: int) -> str:
        return mark_text(tx[lo:hi], [(max(a, lo) - lo, min(b, hi) - lo, "m m-node", f"노드 이름(어림): {nm}")
                                     for a, b, nm in blue if a < hi and b > lo])
    merged: list[list[int]] = []
    for a, b in sorted(orange):
        if merged and a <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    out, pos = [], 0
    for a, b in merged:
        out.append(seg(pos, a))
        out.append(f"<span class='tro' title='{E(otitle)}'>{seg(a, b)}</span>")
        pos = b
    out.append(seg(pos, len(tx)))
    return "".join(out)


def itkc_find(pid: str) -> str:
    return ""


def tr_none(pid: str = "", box: bool = False) -> str:
    dp = f" data-p='{E(pid)}'" if pid else ""
    fd = itkc_find(pid)
    if box:
        return f"<div class='small'>국역</div><div class='tr-side tr-none'{dp}>{NO_TR}{fd}</div>"
    return f"<div class='trl tr-none'{dp}><span class='trk'>국역</span>{NO_TR}{fd}</div>"


def tr_find(tx: str, text: str, a: int, b: int, name: str = "", widen: bool = True) -> tuple[int, int, list] | None:
    term = TN.key(text[a:b])
    if 2 <= len(term) <= 8:
        occ = find_all(tx, term)
        if occ:
            k = len(find_all(text[:a], term))
            i, j = occ[k] if k < len(occ) else occ[0]
            return (*_sent_around(tx, i, j), [(i, j)])
    pos = (a + b) / 2 / max(len(text), 1)
    if name and len(TN.key(name)) >= 2:
        occ = find_all(tx, TN.key(name))
        if occ:
            i, j = min(occ, key=lambda o: abs(o[0] / max(len(tx), 1) - pos))
            return (*_sent_around(tx, i, j), [(i, j)])
    for src in (text[a:b], text[max(0, a - 20):b + 20]) if widen else (text[a:b],):
        f = _sent_by_hanja(tx, src, pos)
        if f:
            return f
    return None


def tr_find_ctx(pid: str, text: str, t, a: int, b: int, name: str = "") -> tuple[str, int, int, list, str] | None:
    tx = (t["text"] if t else "") or ""
    if not tx.strip():
        return None
    f = tr_find(tx, text, a, b, name=name)
    if f and f[2]:
        return (tx, *f, "")
    if pid:
        st = app().st
        p = st.one("SELECT article, ord FROM passage WHERE id = ?", pid)
        pr = st.one("SELECT id, text FROM passage WHERE article = ? AND ord < ? ORDER BY ord DESC LIMIT 1",
                    p["article"], p["ord"]) if p else None
        pt = trans_of(pr["id"]) if pr else None
        if pt and (pt["text"] or "").strip():
            ptext, ptx = pr["text"] or "", pt["text"]
            ot, ox = len(ptext) + 1, len(ptx) + 1
            g = tr_find(ptx + "\n" + tx, ptext + "\n" + text, a + ot, b + ot, name=name, widen=bool(f))
            if g and g[1] <= ox and (f or g[2]):
                return ptx, g[0], g[1], [(x, y) for x, y in g[2] if y <= ox], pr["id"]
    return (tx, *f, "") if f else None


def _prev_note(prev: str) -> str:
    return f"<span class='small'>(앞 면 {E(prev.split(':')[-1])}의 국역: 국역은 기사가 시작한 면에 실림)</span> " if prev else ""


def _tr_cut(tx: str, lo: int, hi: int, marks: list, title: str) -> str:
    seg = mark_text(tx[lo:hi], [(x - lo, y - lo, "trq", title) for x, y in marks if lo <= x and y <= hi])
    head = "…" if lo > 0 and tx[lo - 1] not in "\n .。" else ""
    tail = "…" if hi < len(tx) and tx[hi - 1] not in ".。" and tx[hi] != "\n" else ""
    return head + seg.strip() + tail


def tr_line(pid: str, quote: str = "", span: tuple[int, int] | None = None, name: str = "", title: str = "인용") -> str:
    t = trans_of(pid)
    if not t or not (t["text"] or "").strip():
        return tr_none(pid)
    p = app().st.one("SELECT text, record, article, page FROM passage WHERE id = ?", pid)
    text = (p["text"] if p else "") or ""
    tx = t["text"]
    if span is None:
        qs = quote_spans(text, quote) if quote else []
        span = (qs[0][0], qs[-1][1] if qs[-1][1] - qs[0][0] < 200 else qs[0][1]) if qs else None
    if span:
        fc = tr_find_ctx(pid, text, t, *span, name=name)
    else:
        f0 = _sent_by_hanja(tx, quote) if quote else None
        fc = (tx, *f0, "") if f0 else None
    if not fc:
        go = (f"<a href='{U('/u/' + p['record'].replace('JSK_WA_', '') + '/' + p['article'].replace('JSK_WA_', ''))}#p-{E(p['page'])}'"
              f" target='_blank'>그 면의 국역 전체</a>") if p else ""
        return f"<div class='trl'><span class='trk'>국역</span>국역에서 이 조각에 맞는 문장을 찾지 못했습니다. {go}</div>"
    tx, lo, hi, marks, prev = fc
    return f"<div class='trl'>{TRK}{_prev_note(prev)}{_tr_cut(tx, lo, hi, marks, title)}</div>"


def quotes_tr(text: str, head: str = "인용의 국역") -> str:
    from pipeline.view import quote_refs_wide
    refs, miss = quote_refs_wide(app().st, text or "")
    if not refs and not miss:
        return ""
    li = "".join(f"<li><span class='small'>{E(r['passage'].split(':')[-1])}면 「{E(r['quote'][:50])}{'…' if len(r['quote']) > 50 else ''}」</span>"
                 f"{tr_line(r['passage'], r['quote'])}</li>" for r in refs)
    if miss:
        li += ("<li class='small tr-miss'>면을 짚지 못해 국역을 붙이지 못한 인용: "
               + ", ".join(f"「{E(q[:30])}{'…' if len(q) > 30 else ''}」" for q in miss) + "</li>")
    return f"<div class='qtr'>{f'<span class=small><b>{E(head)}</b></span>' if head else ''}<ul class='tight'>{li}</ul></div>"


def snippet_trans(p, text: str, a: int, b: int, name: str, named: bool) -> str:
    t = trans_of(p["id"])
    if not t or not (t["text"] or "").strip():
        return tr_none(p["id"])
    tx = t["text"]
    full = (f"<details><summary class='small'>이 면의 국역 전체</summary>"
            f"<div class='pre small' style='max-height:260px;overflow:auto'>{E(tx)}</div></details>")
    fc = tr_find_ctx(p["id"], text, t, a, b, name=name if named else "")
    if not fc:
        return ("<div class='trl'><span class='trk'>국역</span>국역에서 이 조각에 맞는 문장을 찾지 못했습니다. 아래 면 전체에서 봅니다.</div>"
                + full)
    tx2, lo, hi, marks, prev = fc
    by_name = any(TN.key(tx2[x:y]) in (TN.key(text[a:b]), TN.key(name)) for x, y in marks)
    note = "" if by_name else "<div class='small'>국역에 이 이름이 없어, 위 원문 조각의 한자가 괄호로 가장 많이 붙은 문장을 보입니다.</div>"
    return (f"<div style='margin-top:4px'>{tr_head(t)}</div>"
            f"<div class='snip tr-snip'>{TRK}{_prev_note(prev)}{_tr_cut(tx2, lo, hi, marks, '이 노드')}</div>{note}{full}")


def node_card(nid: str) -> str:
    st = app().st
    n = st.one("SELECT * FROM node WHERE id = ?", nid)
    if n is None:
        return ""
    dl = loads(n["dict"], []) or []
    ns = st.val("SELECT COUNT(*) FROM stmt WHERE (s = ? OR o = ?) AND state != '거부'", nid, nid, default=0)
    nm = st.val("SELECT COUNT(*) FROM mention WHERE node = ?", nid, default=0)
    alt = ", ".join(loads(n["alt"], []) or [])
    dicts = "".join(f"<li><a href='{H(d.get('url', ''))}' target='_blank' rel='noopener'>{E(d.get('db', ''))} {E(d.get('title', ''))}</a></li>" for d in dl)
    return (f"<div class='card'><div><b>{nlink(nid)}</b></div>"
            f"<div class='small'>{E(class_path(n['cls'], n['sub']))} · {state_badge(n['state'])}</div>"
            + (f"<div class='small'>다른 이름: {E(alt)}</div>" if alt else "")
            + f"<div class='small'>이 노드를 쓰는 진술 {ns}개, 의궤에서 이 이름이 나온 곳 {nm}곳</div>"
            + (f"<div class='small'>이은 사전</div><ul class='tight small'>{dicts}</ul>" if dicts else "<div class='small'>이은 사전 없음</div>")
            + f"{node_snippet(n)}</div>")


def doubt_nodes(d) -> list[str]:
    return acts.doubt_node_ids(app().st.q, d["target"], d["text"])


def unsettled() -> dict[str, str]:
    c = getattr(_req, "unsettled", None)
    if c is None:
        c = acts.unsettled_nodes(app().st.q)
        _req.unsettled = c
    return c


def b2_doubt_of(nid: str) -> int | None:
    for r in app().st.q("SELECT id, target, text FROM doubt WHERE state = '열림' AND target LIKE 'node:%' ORDER BY id"):
        ids = doubt_nodes(r)
        if len(ids) >= 2 and nid in ids:
            return r["id"]
    return None


def b2_first(nid: str) -> tuple[int, str] | None:
    d = b2_doubt_of(nid)
    if not d:
        return None
    others = [x for x in doubt_nodes(app().st.one("SELECT target, text FROM doubt WHERE id = ?", d)) if x != nid]
    return d, (f"<p class='flash f-warn'>{badge('잠김', 'b-wait')} 이 노드는 열린 <a href='{U(f'/d/B2/doubt:{d}')}'>{E(RN('B2'))}</a> 항목"
               f"(함께 놓인 노드: {', '.join(E(node_name(x)) for x in others)})에 들어 있습니다. 합치면 이 노드의 일이 없어지므로, "
               f"그 항목을 먼저 정해야 이 화면이 열립니다.</p>")


def settle_href(nid: str, why: str) -> str:
    if why == acts.UNSETTLED_WHY["B2"]:
        d = b2_doubt_of(nid)
        return f"/d/B2/doubt:{d}" if d else f"/n/{nid}"
    return f"/d/B1/node:{nid}" if why == acts.UNSETTLED_WHY["초안"] else f"/d/B3/node:{nid}"


def line_blocks(sid: int) -> list[tuple[str, str]]:
    return acts.line_blocks(app().st.q, sid, unsettled())


def blocks_html(blocks: list[tuple[str, str]], full: bool = False) -> str:
    links = ", ".join(f"<a href='{U(settle_href(x, why))}'>{E(node_name(x))}</a> <span class='small'>({E(why)})</span>"
                      for x, why in blocks)
    if not full:
        return f"{badge('잠김', 'b-wait')} <span class='small'>먼저 정할 노드:</span> {links}"
    return (f"<p class='flash f-warn'>{badge('잠김', 'b-wait')} 이 줄이 쓰는 노드가 아직 정해지지 않아 판정 단추가 잠겨 있습니다. "
            f"먼저 정할 노드: {links}. 노드를 합치거나 버리면 줄이 묶이거나 거부되어 앞서 한 판정이 비기 때문입니다. "
            f"노드를 정하면 풀립니다.</p>")


def passages_of_node(n, limit: int = 3) -> str:
    nid = n["id"]
    rows = [(p, sp, "이 노드", qs) for p, sp, qs in _node_pages(n)]
    named = [(p, sp, lab) for p, sp, lab, _ in rows if sp]
    if named:
        show, lead = named, f"이름이 나오는 면 {len(named)}개" + (f" 가운데 앞 {limit}개" if len(named) > limit else "") + ". 이름을 강조했습니다."
    else:
        show = [(p, qs, "근거") for p, _, _, qs in rows]
        lead = "이름이 원문 글자 그대로 나오는 면이 없어, 이 노드를 쓰는 진술의 근거 면을 보입니다(근거 인용 강조)."
    if not show:
        return "<p class='small'>이 노드가 나오는 원문 면이 없습니다. 위의 만든 까닭과 이은 사전으로 판단합니다.</p>"
    out = [f"<p class='small'>{E(lead)}</p>"]
    for p, sp, lab in show[:limit]:
        text = p["text"] or ""
        rec, art = p["record"].replace("JSK_WA_", ""), p["article"].replace("JSK_WA_", "")
        out.append(f"<div class='ev-row two'><div><div class='small'>{E(rec)} · <a href='{U(f'/u/{rec}/{art}')}#p-{E(p['page'])}'>"
                   f"{E(p['section'] or '')} {E(p['page'])}면</a> · 원문</div>"
                   f"<div class='txt ev-box'>{mark_text(text, [(a, b, 'nm' if lab == '이 노드' else 'hl', lab) for a, b in sp])}</div></div>"
                   f"<div>{trans_side(trans_of(p['id']), text, sp, (n['name'] or '') if lab == '이 노드' else '', label=lab, pid=p['id'])}</div></div>")
    if len(show) > limit:
        out.append(f"<p class='small'>나머지 {len(show) - limit}개 면은 <a href='{U('/n/' + nid)}'>노드 화면</a>에서 봅니다.</p>")
    return "".join(out)


def dict_hint(r) -> str:
    x = _ex(r)
    h, d = str(x.get("hanja") or ""), str(x.get("def") or x.get("definition") or "")
    parts = [h if h not in r["title"] else "", str(x.get("type") or x.get("template") or ""),
             d[:50] + ("…" if len(d) > 50 else "")]
    s = " · ".join(E(p) for p in parts if p)
    return f" <span class='small'>{s}</span>" if s else ""


def owner_label(owner: str) -> str:
    if not owner:
        return ""
    st = app().st
    x = st.one("SELECT id, title FROM exemplar WHERE id = ?", owner)
    if x is not None:
        return (f"사료 기준 <a href='{U('/x/' + urllib.parse.quote(x['id']))}'>「{E(x['title'] or owner)}」</a>"
                f" <span class='mono small'>{E(owner)}</span>")
    sc = st.one("SELECT id, title FROM scene WHERE code = ?", owner)
    if sc is not None:
        return f"씬 「{E(sc['title'] or owner)}」 <span class='mono small'>{E(owner)}</span>"
    return f"<span class='mono small'>{E(owner)}</span>"


def db_title(db: str) -> str:
    try:
        return app().st.val("SELECT title FROM dbinfo WHERE db = ?", db, default="") or db
    except Exception:
        return db


def merge_candidates(n, limit: int = 12) -> list:
    st = app().st
    nid = n["id"]
    linked: set[str] = set()
    for d in st.q("SELECT target, text FROM doubt WHERE state = '열림' AND target LIKE 'node:%'"):
        ids = doubt_nodes(d)
        if nid in ids:
            linked |= set(ids)
    han = node_han(n)
    out = []
    for r in st.q("SELECT * FROM node WHERE id != ? AND state NOT IN ('합쳐짐', '버림')", nid):
        sc = (100 if r["id"] in linked else 0) + (10 if r["sub"] == n["sub"] and n["state"] != "초안" else 0) + 5 * len(han & node_han(r))
        if sc:
            out.append((-sc, r["name"] or "", r))
    return [r for _, _, r in sorted(out, key=lambda x: (x[0], x[1]))[:limit]]


def node_article_keys(n, prop: dict) -> list[tuple[str, str, list[str], list[tuple[str, str]]]]:
    from pipeline.view import quote_refs
    st = app().st
    exd = RIGHTS.excluded(st)
    hz = {TN.key(str(o.get("hanja") or "")) for o in ((loads(n["extra"], {}) or {}).get("orig") or [])} | {TN.key(n["hanja"] or "")}
    hz = {h for h in hz if h}
    out: dict[str, list[str]] = {}
    refs: dict[str, list[tuple[str, str]]] = {}

    def add(key, pid, quote):
        if not key or RIGHTS.src_db(key) in exd or st.one("SELECT 1 FROM source WHERE key = ?", key) is None:
            return
        lab = f"{pid.split(':')[-1]} 「{quote[:20]}{'…' if len(quote) > 20 else ''}」" if quote else pid.split(":")[-1]
        if lab not in out.setdefault(key, []):
            out[key].append(lab)
            refs.setdefault(key, []).append((pid, quote))
    for r in quote_refs(st, prop.get("why", "")):
        a_ = st.val("SELECT article FROM passage WHERE id = ?", r["passage"], default="")
        if a_:
            add("장서각센터:" + a_, r["passage"], r["quote"])
    for r in st.q("SELECT DISTINCT e.src, e.passage, e.quote FROM stmt_ev e JOIN stmt s ON s.id = e.stmt "
                  "WHERE (s.s = ? OR s.o = ?) AND s.state != '거부' AND e.kind = '근거' AND e.passage != ''", n["id"], n["id"]):
        tx = TN.key(st.val("SELECT text FROM passage WHERE id = ?", r["passage"], default="") or "")
        if hz and any(h in tx for h in hz):
            add(r["src"], r["passage"], next((h for h in sorted(hz, key=len, reverse=True) if h in tx), ""))
    return [(k_, st.val("SELECT title FROM source WHERE key = ?", k_, default=k_), v_, refs.get(k_, [])) for k_, v_ in out.items()]


def merge_picker(n) -> str:
    st = app().st
    cs = merge_candidates(n)
    radios = "".join(f"<label class='inl'><input type='radio' name='into' value='{E(r['id'])}'> {nchip(r['id'])} "
                     f"<span class='mono small'>{E(r['id'])}</span></label>" for r in cs)
    opts = "".join(f"<option value='{E(r['id'])}'>{E(r['name'] or '')} {E(r['hanja'] or '')}</option>"
                   for r in st.q("SELECT id, name, hanja FROM node WHERE id != ? AND state NOT IN ('합쳐짐', '버림') ORDER BY name", n["id"]))
    dl_ = "nodes-" + re.sub(r"[^A-Za-z0-9_-]", "", n["id"])
    head = ("<p class='small' style='margin:4px 0'>같은 의심에 함께 나온 노드, 같은 범주이거나 한자가 겹치는 노드입니다. 같은 대상인 것을 고릅니다.</p>"
            f"<div>{radios}</div>") if cs else "<p class='small' style='margin:4px 0'>비슷한 노드를 찾지 못했습니다. 아래에 번호를 적습니다.</p>"
    return (head + f"<label>목록에 없으면 노드 번호를 적습니다(이름을 치면 번호가 뜹니다)</label>"
            f"<input type='text' name='into_t' list='{dl_}' placeholder='예: M18' autocomplete='off'><datalist id='{dl_}'>{opts}</datalist>")


def node_datalist(dl_id: str, skip: str = "") -> str:
    opts = "".join(f"<option value='{E(r['id'])}'>{E(r['name'] or '')} {E(r['hanja'] or '')}</option>"
                   for r in app().st.q("SELECT id, name, hanja FROM node WHERE id != ? AND state NOT IN ('합쳐짐', '버림') ORDER BY name", skip))
    return f"<datalist id='{E(dl_id)}'>{opts}</datalist>"


def merged_into(nid: str) -> list:
    return app().st.q("SELECT id, name, hanja FROM node WHERE state = '합쳐짐' AND replaced_by = ? ORDER BY id", nid)


def view_node(nid: str) -> bytes | None:
    _req.of = f"node:{nid}"
    _req.donebox = second_ui().rejudge_box(f"node:{nid}", f"/d/2차/node:{nid}")
    a = app()
    st = a.st
    n = st.one("SELECT * FROM node WHERE id = ?", nid)
    if n is None:
        return None
    alt = loads(n["alt"], []) or []
    dl = loads(n["dict"], []) or []
    ex = loads(n["extra"], {}) or {}
    stm = st.q("SELECT * FROM stmt WHERE (s = ? OR o = ?) AND state != '거부' ORDER BY owner, rel, id", nid, nid)
    marks = acts.expert_marks(st.q)
    srows = "".join(f"<tr><td>{nlink(r['s'])}</td><td style='white-space:nowrap'>{E(REL_KO.get(r['rel'], r['rel']))}</td><td>{nlink(r['o'])}{expert_badge(marks, r['id'])}</td>"
                    f"<td class='small'>{owner_label(r['owner'] or '')}</td><td>{ev_list(r['id'])}</td><td>{state_badge(r['state'])}"
                    f"{(' ' + paired_html(r['id'])) if r['id'] in paired_of() else ''}</td></tr>"
                    for r in stm)
    men = st.q("SELECT m.passage, m.text, p.record, p.article, p.page, p.section FROM mention m JOIN passage p ON p.id = m.passage "
               "WHERE m.node = ? ORDER BY p.article, p.ord LIMIT 80", nid)
    mlist = "".join(f"<a class='badge' title='{E(r['passage'])}' href='{U('/u/' + r['record'].replace('JSK_WA_', '') + '/' + r['article'].replace('JSK_WA_', ''))}#p-{E(r['page'])}'>"
                    f"{E(r['record'].replace('JSK_WA_', ''))} {E(r['section'] or '')} {E(r['page'])}면</a> " for r in men)
    dlist = "".join(f"<li>{E(d.get('db', ''))} <a href='{H(d.get('url', ''))}' target='_blank' rel='noopener'>{E(d.get('title', ''))}</a> "
                    f"<span class='mono small'>{E(d.get('key', ''))}</span> <form method='post' action='{U('/act')}' style='display:inline'>"
                    f"{hidden('node_dict')}<input type='hidden' name='node' value='{E(nid)}'><input type='hidden' name='key' value='{E(d.get('key', ''))}'>"
                    f"<input type='hidden' name='remove' value='1'><button style='padding:0 6px' "
                    f"onclick=\"return confirm('이 사전 연결을 뺍니다. 다시 찾아 이을 수 있습니다.')\">연결 빼기</button></form></li>" for d in dl)
    orig = ", ".join(f"{o.get('name', '')}({o.get('hanja', '')})" for o in ex.get("orig", []))
    srch = ""
    if q("sq"):
        res = dict_find(q("sq"), node_han(n), 40)
        srch = "<ul class='tight'>" + "".join(
            f"<li><span class='small'>{E(db_title(r['db']))}</span> <a href='{H(r['url'] or '')}' target='_blank' rel='noopener'>{E(r['title'])}</a>{dict_hint(r)} <span class='mono small'>{E(r['key'])}</span> "
            f"<form method='post' action='{U('/act')}' style='display:inline'>{hidden('node_dict')}<input type='hidden' name='node' value='{E(nid)}'>"
            f"<input type='hidden' name='key' value='{E(r['key'])}'><button style='padding:0 6px'>이 노드에 잇기</button></form></li>" for r in res) + "</ul>"
        if not res:
            srch = "<p class='small'>찾은 사전 항목이 없습니다. 한자나 다른 이름으로도 찾아보세요.</p>"
    merged = ""
    if n["state"] == "합쳐짐":
        merged = (f"<div class='card'>이 노드는 {nlink(n['replaced_by'])}에 합쳐졌습니다. 되돌리면 옮겨 간 진술과 원문 언급이 이 노드로 돌아옵니다. "
                  f"<form method='post' action='{U('/act')}' style='display:inline'>"
                  f"{hidden('unmerge')}<input type='hidden' name='node' value='{E(nid)}'><button>합치기 되돌리기(나누기)</button></form></div>")
    got = merged_into(nid)
    if got:
        merged += ("<div class='card'><b>이 노드에 합쳐 받은 노드</b> <span class='small'>잘못 합쳤으면 되돌리기를 누릅니다. "
                   "옮겨 온 진술과 원문 언급이 그 노드로 돌아갑니다.</span><ul class='tight'>" + "".join(
                       f"<li>{nchip(g['id'], U('/n/' + urllib.parse.quote(g['id'])))} <span class='mono small'>{E(g['id'])}</span> "
                       f"<form method='post' action='{U('/act')}' style='display:inline'>{hidden('unmerge', None, 'node:' + g['id'])}"
                       f"<input type='hidden' name='node' value='{E(g['id'])}'><button style='padding:0 6px'>되돌리기</button></form></li>" for g in got)
                   + "</ul></div>")
    todo_link = ""
    if n["state"] in ("제안", "초안"):
        row = "B3" if n["state"] == "제안" else "B1"
        todo_link = f" <a class='btn' href='{U(f'/d/{row}/node:{nid}')}'>{E(RN(row))} 화면</a>"
    prop = ex.get("proposal") or {}
    xw = x_of_node(nid)
    when_n = (f"<br>때: {E(n['period'] or '미상')}" + (f" (원문 날짜: {E(n['orig_date'])})" if n["orig_date"] else "")
              + f" (<a href='{U('/x/' + xw['id'] + '?fix=when#when-fix')}'>사료 기준 {E(xw['title'] or xw['id'])}에서 고칩니다 →</a>)") if xw else ""
    body = (f"<h1>{E(n['name'])}{('(' + E(n['hanja']) + ')') if n['hanja'] else ''} <span class='small mono'>{E(nid)}</span></h1>"
            f"<p class='lead'>{E(class_path(n['cls'], n['sub']) if n['state'] != '초안' else '범주 확인 전')} · {state_badge(n['state'])}{todo_link}{when_n}</p>{merged}"
            f"{doubts_html('node:' + nid)}"
            + (f"<div class='draft'><b>제안 까닭</b> {E(prop.get('why', ''))}{prop_words(prop.get('words', ''))}{quotes_tr(prop.get('why', ''))}</div>" if prop.get("why") else "")
            + f"<div class='two'><div class='card'><h3 style='margin-top:0'>이름</h3>"
            f"<p>다른 이름: {E(', '.join(alt)) or '없음'}<br>원문에 나온 이름: {E(orig) or '없음'}<br>"
            + ("" if xw else f"시기: {E(n['period'] or '빈칸')}, 원문 날짜: {E(n['orig_date'] or '없음')}<br>")
            + f"<span class='small'>{E(note_text(n['note']))}</span></p>{quotes_tr(n['note'] or '')}"
            f"<details><summary>이름 고치기</summary><form method='post' action='{U('/act')}'>{hidden('node_edit')}"
            f"<input type='hidden' name='node' value='{E(nid)}'><label>이름(원문 이름)</label><input type='text' name='name' value='{E(n['name'])}'>"
            f"<label>한자</label><input type='text' name='hanja' value='{E(n['hanja'] or '')}'>"
            f"<label>다른 이름(쉼표로)</label><input type='text' name='alt' value='{E(', '.join(alt))}'>"
            f"<label>바꾸는 까닭</label>{gold_memo('node:' + nid)}<input type='text' name='memo'><button class='pri'>저장</button></form></details>"
            + ("" if xw else period_fix(n))
            + (f"<details><summary>다른 노드에 합치기(같은 대상일 때)</summary><form method='post' action='{U('/act')}'>{hidden('merge')}"
               f"<input type='hidden' name='node' value='{E(nid)}'>{merge_picker(n)}"
               f"<label>까닭(무엇이 같은지)</label>{gold_memo(merge=True)}<input type='text' name='memo'><button class='warn'>이 노드를 고른 노드에 합침</button></form>"
               f"<p class='small'>이 노드를 쓰는 진술과 원문 언급이 고른 노드로 옮겨 가고, 이 노드는 목록에서 빠집니다(상태: 합쳐짐). "
               f"되돌리려면 고른 노드의 화면에서 '이 노드에 합쳐 받은 노드'의 되돌리기를 누릅니다.</p></details>" if n["state"] not in ("합쳐짐", "버림") else "")
            + f"</div><div class='card'><h3 style='margin-top:0'>사전 연결</h3>"
            f"<p class='small'>이 노드가 무엇인지 보여 주는 사전 항목을 잇습니다.</p><ul class='tight'>{dlist or '<li class=small>이은 사전이 없습니다</li>'}</ul>"
            f"<form method='get' action='{U('/n/' + urllib.parse.quote(nid))}'><label>사전에서 찾기(한국학자료통합플랫폼 용어사전의 의궤도설사전과 관직명사전, "
            f"한국민족문화대백과사전, 조선왕조실록사전, 반차도의 직책과 복식)</label>"
            f"<input type='text' name='sq' value='{E(q('sq'))}'><button>찾기</button></form>{srch}</div></div>"
            f"<h2>이 노드를 쓰는 진술 {len(stm)}</h2><table><tr><th>주어</th><th>관계</th><th>목적어</th><th>어디의 진술</th><th>근거</th><th>상태</th></tr>{srows}</table>"
            f"<h2>의궤에서 이 이름이 나온 곳 {len(men)}</h2><div>{mlist or '<span class=small>대상 의궤에서 원문 이름(두 글자 이상)을 찾지 못했습니다</span>'}</div>")
    return page(n["name"], body, "n")


def view_todo() -> bytes:
    items = todo_items()
    row = q("row") if q("row") in items else ""
    mine, free, hide = q("mine") == "1", q("free") == "1", q("done") == "0"
    claims = {r["scene"]: r["by"] for r in app().st.q("SELECT scene, by FROM claim")}
    busy = others_seen()
    seen = seen_all()
    qa = queue_all()
    pos = {(r_, i["t"]): k + 1 for k, (r_, i, _) in enumerate(qa)}
    qkey = getattr(_req, "qkey", {})

    def link(r_: str, m_: bool, f_: bool, h_: bool = hide) -> str:
        qq = [(k, v) for k, v in (("row", r_), ("mine", "1" if m_ else ""), ("free", "1" if f_ else ""), ("done", "0" if h_ else "")) if v]
        return U("/todo" + ("?" + urllib.parse.urlencode(qq) if qq else ""))

    def keep(r_: str, i: dict) -> bool:
        return ((not row or r_ == row)
                and (not mine or any(claims.get(x) == me() for x in (i.get("scenes") or [i.get("scene")])))
                and (not free or i["t"] not in busy))
    shown = [(r_, i, w) for r_, i, w in qa if keep(r_, i)]
    dall = done_all()
    dshown = [] if hide else [(r_, i) for r_, i in dall if keep(r_, i)]
    cnt: dict[str, list[int]] = {}
    for r_, i, w in shown:
        c_ = cnt.setdefault(q_stage(r_, i["t"]), [0, 0, 0, 0])
        if i.get("opt"):
            c_[2] += 1
        else:
            c_[0] += 1
            c_[1] += is_open(w)
    rows_all: list[tuple[tuple, str, str, dict, object]] = []
    for r_, i, w in shown:
        rows_all.append((qkey.get((r_, i["t"]), (99, 99, 0, 0, 0)), q_stage(r_, i["t"]), r_, i, w))
    for n_, (r_, i) in enumerate(dshown):
        g_ = done_stage(r_, i["t"])
        cnt.setdefault(g_, [0, 0, 0, 0])[3] += 1
        rk = QUEUE_ORDER.index(r_) if r_ in QUEUE_ORDER else 99
        rows_all.append(((_stage_i(g_), rk, 2, n_, 0), g_, r_, i, None))
    rows_all.sort(key=lambda x: x[0])
    trs, grp = [], None
    for _k, g_, r_, i, w in rows_all:
        if g_ != grp:
            grp = g_
            n_, o_, x_, d_ = cnt[g_]
            trs.append(f"<tr class='grp'><th colspan='6'>{E(stage_label(g_) or '그 밖')} <span class='small' style='font-weight:400'>"
                       f"남은 {n_}, 지금 열 수 있는 것 {o_}{f', 씬 없는 것 {x_} 더' if x_ else ''}{f', 끝낸 것 {d_}' if d_ else ''}</span></th></tr>")
        tip = ROW_GUIDE.get(r_, ("",))[0]
        rowk = (f"<td><a class='rowk' href='{link(r_, mine, free)}' title='{E(tip)} 누르면 이 일만 봅니다.'>{E(ROWS[r_][0])}</a></td>")
        if w is None:
            name = E(i["title"])
            cell = (f"<a href='{U('/d/' + r_ + '/' + i['t'])}' title='끝낸 항목입니다. 눌러서 다시 고치거나 되돌립니다'>{name}</a>"
                    if i.get("alive") else f"<span title='지금은 없는 항목입니다(합치거나 지움)'>{name}</span>")
            d_ = i.get("dec")
            trs.append(f"<tr id='{item_anchor(r_, i['t'])}' class='done'><td class='small'>✓</td>{rowk}<td>{cell}</td>"
                       f"<td>{scene_cell(i, claims)}</td><td class='small'{(' title=' + chr(39) + E(d_['memo']) + chr(39)) if d_ is not None and d_['memo'] else ''}>"
                       f"{E(done_text(i))}</td><td>{seen_badges(seen.get(i['t'], []))}</td></tr>")
            continue
        op = is_open(w)
        name = i.get("html") or E(i["title"])
        cell = (f"<a href='{U(i.get('href') or '/d/' + r_ + '/' + i['t'])}'>{name}</a>" if op
                else f"<span class='shut' title='먼저 할 것이 남아 아직 열리지 않습니다'>{name}</span>")
        lk = "" if op else lock_html(i, w)
        marks = " ".join(x_ for x_ in (
            badge(i["mach"]) if i.get("mach") and not (r_ == "E1" and not op) else "",
            badge("의심 " + str(i["doubt"]), "b-doubt") if i.get("doubt") else "",
            badge("대상 미정(제안 노드)", "b-prop") if i.get("prop") and op else "",
            badge(i["note"]) if i.get("note") and not (r_ == "의심" and i["note"] == stage_label(g_)) else "",
            badge("첫 확인 1/2: " + i["c1by"] + (" (나, 다른 사람 차례)" if i["c1by"] == me() else ""), "b-wait") if i.get("c1by") else "",
            lk) if x_)
        trs.append(f"<tr id='{item_anchor(r_, i['t'])}'{' class=busy' if i['t'] in busy else ''}><td class='small'>{pos[(r_, i['t'])]}</td>"
                   f"{rowk}<td>{cell}</td><td>{scene_cell(i, claims)}</td><td>{marks}</td><td>{seen_badges(seen.get(i['t'], []))}</td></tr>")
    rc = ""
    if row:
        g_ = ROW_GUIDE.get(row, ("", "", ""))
        rr = row_rule(row)
        rc = (f"<div class='ask'><div class='small'>{E(stage_label(ROW_GROUP.get(row, '')) if row != '의심' else '의심은 걸린 항목의 단계에')} › {E(ROWS[row][0])}</div>"
              f"<div class='rowguide'><div><b>여기서 할 일</b>{E(g_[0])}</div></div>"
              f"<details><summary class='small'>판정 항목</summary><p class='small'>{E(rr.get('판정 항목', ROWS[row][0]))}"
              f" / 누가: {E(rr.get('누가', ''))}</p></details></div>")
    filt = ("<p class='small'>거르기: "
            + (f"<b>{E(ROWS[row][0])}</b>만 (<a href='{link('', mine, free)}'>모든 일 보기</a>) / " if row else "")
            + (f"<a href='{link(row, not mine, free)}'>{'✓ ' if mine else ''}내가 맡은 씬만</a>"
               f" <span title='씬은 사료 기준 화면의 \"이 씬 맡기\"로 맡습니다'>(?)</span> / " if not row or row in SCENE_ROWS or mine else "")
            + f"<a href='{link(row, mine, not free)}'>{'✓ ' if free else ''}다른 사람이 보는 항목 빼기</a>"
            + f" / <a href='{link(row, mine, free, not hide)}'>{'✓ ' if hide else ''}끝낸 것 감추기</a>"
            + (f" / <a href='{link('', False, False, False)}'>모두 보기</a>" if row or mine or free or hide else "") + "</p>")
    if shown or dshown:
        table = (f"<table class='todol' style='table-layout:fixed;width:100%'><tr><th style='width:4%'>#</th><th style='width:13%'>일</th>"
                 f"<th style='width:33%'>항목</th><th style='width:14%'>씬</th><th style='width:22%'>표지</th>"
                 f"<th style='width:14%'>지금 보는 사람 <span class='small' style='font-weight:400' "
                 f"title='{SEEN_MIN}분 안에 이 항목을 연 사람입니다(초록은 나). 겹치지 않게 다른 항목을 고르세요. "
                 f"저장하거나 목록으로 돌아오면 바로 풀리고, 창을 닫으면 {SEEN_MIN}분 뒤에 풀립니다.'>(?)</span></th></tr>{''.join(trs)}</table>")
    elif not qa and not dall:
        table = "<p>남은 일이 없습니다. 새 올림 묶음이 들어오면 여기에 다시 뜹니다.</p>"
    elif mine or free or hide:
        table = f"<p class='small'>거르기에 맞는 항목이 없습니다. <a href='{link('', False, False, False)}'>모두 보기</a></p>"
    elif row == "B4" and items.get("줄"):
        table = (f"<p>지금 승인할 사료 기준이 없습니다. 사료 기준은 줄을 모두 확인하면 여기로 옵니다. "
                 f"줄 확인이 남은 사료 기준 {len(items['줄'])}개는 <a href='{link('줄', False, False)}'>사료 기준 줄 확인</a>에 있습니다.</p>")
    else:
        table = (f"<p class='small'>이 일에 남은 항목이 없습니다. 앞 단계에서 일이 넘어오면 여기에 다시 뜹니다. "
                 f"<a href='{link('', False, False)}'>할 일 표 전체</a></p>")
    if row == "B4" and not shown and dshown and items.get("줄"):
        table = (f"<p class='small'>지금 승인할 사료 기준이 없습니다. 줄 확인이 남은 사료 기준 {len(items['줄'])}개는 "
                 f"<a href='{link('줄', False, False)}'>사료 기준 줄 확인</a>에 있습니다.</p>") + table
    body = (f"<h1>할 일{(': ' + E(ROWS[row][0])) if row else ''}</h1>{second_ui().todo_note(items, row)}{weave_ui().todo_note(build(app().st))}{done_line()}{rc}"
            f"<p class='lead'>사람이 정할 일을 모두 일하는 차례대로 한 줄씩 적었습니다. 위에 있을수록 먼저 할 일이고"
            f"(앞 단계에서 고친 것이 뒤 단계를 바꿈), 같은 단계 안에서는 어느 것을 먼저 해도 됩니다. "
            f"이름을 누를 수 있는 항목은 지금 누구든 열어 정하면 되고, 흐린 항목은 먼저 정할 것이 남아 아직 열리지 않습니다"
            f"(표지 칸의 고리가 먼저 할 것). 다른 사람이 연 항목에는 \"보는 중\"이 붙습니다. 하나를 저장하면 이 표로 돌아옵니다. "
            f"끝낸 항목은 회색 줄(✓)로 그 일 묶음 끝에 남고, 눌러서 언제든 다시 고치거나 할 일로 되돌릴 수 있습니다.</p>"
            + filt + table)
    return page(f"할 일: {ROWS[row][0]}" if row else "할 일", body, "todo")


def target_title(target: str) -> str:
    kind, _, tid = target.partition(":")
    st = app().st
    if kind == "exemplar":
        x = st.one("SELECT title FROM exemplar WHERE id = ?", tid)
        return x["title"] if x else target
    if kind == "stmt" and num(tid) is not None:
        r = st.one("SELECT s, rel, o, aspect FROM stmt WHERE id = ?", int(tid))
        asp_ = f" ({r['aspect']})" if r and r["rel"] == "tric:reenacts" and r["aspect"] else ""
        return f"{node_name(r['s'])} {REL_NAME.get(r['rel'], r['rel'])} {node_name(r['o'])}{asp_}" if r else target
    if kind == "node":
        r = st.one("SELECT name, sub FROM node WHERE id = ?", tid)
        return f"{r['name']} ({r['sub']})" if r else target
    if kind == "doubt" and num(tid) is not None:
        r = st.one("SELECT text FROM doubt WHERE id = ?", int(tid))
        return short_text(r["text"], 80) if r else target
    if kind == "source":
        return st.val("SELECT title FROM source WHERE key = ?", tid, default="") or target
    if kind == "scene":
        return st.val("SELECT title FROM scene WHERE id = ?", tid, default="") or target
    if kind == "cell":
        sid, _, c = tid.partition("/")
        s_ = st.val("SELECT title FROM scene WHERE id = ?", sid, default="")
        return f"{s_}: {c} 칸" if s_ else target
    if kind == "db":
        return db_title(tid)
    if kind == "clash" and num(tid) is not None:
        r = st.one("SELECT a FROM clash WHERE id = ?", int(tid))
        return target_title(f"stmt:{r['a']}") if r else target
    if kind == "pair":
        a_, _, b_ = tid.partition("-")
        ra = st.one("SELECT s, rel, o FROM stmt WHERE id = ?", int(a_)) if num(a_) is not None else None
        rb = st.one("SELECT o FROM stmt WHERE id = ?", int(b_)) if num(b_) is not None else None
        return (f"{node_name(ra['s'])} {REL_KO.get(ra['rel'], ra['rel'])}: {node_name(ra['o'])} / {node_name(rb['o'])}"
                if ra and rb else target)
    return target


def source_text_href(key: str) -> str:
    st = app().st
    m_ = re.fullmatch(r"장서각센터:JSK_WA_(K[\w]+)", P.whole_key(key or ""))
    if not m_:
        return ""
    art = m_.group(1)
    rec = art.split("_")[0]
    if art != rec and st.val("SELECT 1 FROM passage WHERE article = ? LIMIT 1", "JSK_WA_" + art):
        return f"/u/{rec}/{art}"
    return f"/u/{rec}" if st.val("SELECT 1 FROM passage WHERE record = ? LIMIT 1", "JSK_WA_" + rec) else ""


def human_memos(*targets: str, n: int = 4) -> str:
    st = app().st
    rows, seen = [], set()
    for r in st.q(f"SELECT at, by, batch, row, target, what, memo FROM decision WHERE target IN ({','.join('?' * len(targets))}) "
                  "AND memo IS NOT NULL AND memo != '' ORDER BY id DESC LIMIT 60", *targets):
        if is_human(r) and not ST_is_second(r) and (r["by"], r["memo"].strip()) not in seen and len(rows) < n:
            seen.add((r["by"], r["memo"].strip()))
            rows.append(r)
    if not rows:
        return ""
    return ("<li><b>사람 메모</b> <span class='small'>(결정 기록, 새것부터)</span><ul class='tight'>"
            + "".join(f"<li>{E(r['by'] or '')} {E(_when(r['at'] or '')[:10])}, {E(CRIT.said(r['what'], r['target'] or ''))}: "
                      f"<span style='white-space:pre-wrap'>{E(r['memo'])}</span></li>" for r in rows) + "</ul></li>")


def _fact(label: str, value: str) -> str:
    return f"<li><b>{E(label)}</b> {value}</li>"


def target_facts(target: str, v: dict, text: str = "") -> str:
    st = app().st
    tk, _, tv = (target or "").partition(":")
    here = getattr(_req, "page", "")
    li: list[str] = []
    tail = ""
    if tk == "node":
        n = st.one("SELECT * FROM node WHERE id = ?", tv)
        if n is None:
            return ""
        alt = ", ".join(loads(n["alt"], []) or [])
        orig = ", ".join(f"{o.get('name', '')}({o.get('hanja', '')})" for o in (loads(n["extra"], {}) or {}).get("orig", []))
        dl = loads(n["dict"], []) or []
        ns = st.val("SELECT COUNT(*) FROM stmt WHERE (s = ? OR o = ?) AND state != '거부'", tv, tv, default=0)
        li += [_fact("이름", f"{nchip(tv, U('/n/' + urllib.parse.quote(tv)))} <span class='mono small'>{E(tv)}</span>"),
               _fact("한자", E(n["hanja"] or "없음")),
               _fact("다른 이름", E(alt or "없음")),
               _fact("원문에 나온 이름", E(orig or "없음")),
               _fact("범주", f"{E(class_path(n['cls'], n['sub']) if n['state'] != '초안' else '범주 확인 전')} {state_badge(n['state'])}"
                     + (f" ({nlink(n['replaced_by'])}에 합쳐짐)" if n["state"] == "합쳐짐" and n["replaced_by"] else "")),
               _fact("시기", f"{E(n['period'] or '빈칸')}, 원문 날짜 {E(n['orig_date'] or '없음')}"),
               _fact("사전 고리", ", ".join(f"<a href='{H(d.get('url', ''))}' target='_blank' rel='noopener'>{E(d.get('db', ''))} {E(d.get('title', ''))}</a>"
                                          for d in dl) or "없음"),
               _fact("노드 메모", f"<span style='white-space:pre-wrap'>{E(note_text(n['note']))}</span>" if (n["note"] or "").strip() else "없음"),
               _fact("이 노드를 쓰는 진술", f"{ns}개")]
        xw = x_of_node(tv)
        li.append(human_memos(f"node:{tv}", *([f"exemplar:{xw['id']}"] if xw else [])))
        tail = period_fix(n, here, open_=bool(re.search(r"시기|날짜|월일|음양력", text or "")))
    elif tk == "source":
        r = st.one("SELECT * FROM source WHERE key = ?", tv)
        if r is None:
            return ""
        ex = loads(r["extra"], {}) or {}
        hum, mach = ex.get("사람"), ex.get("기계")
        part_of = P.parent_of(ex)
        n_st = st.val("SELECT COUNT(DISTINCT e.stmt) FROM stmt_ev e JOIN stmt s ON s.id = e.stmt "
                      "WHERE e.src = ? AND e.kind = '근거' AND s.state != '거부'", tv, default=0)
        who = (badge(f"사람이 정함: {hum.get('by', '')}, {_when(hum.get('at', ''))}", "b-ok")
               + (f" <span class='small'>메모: {E(hum['memo'])}</span>" if hum.get("memo") else "")) if hum else badge("기계 기본값(사람 확인 전)", "b-draft")
        li += [_fact("자료", f"{badge('구절', 'b-same') + ' ' if part_of else ''}{E(r['title'] or tv)} <span class='mono small'>{E(tv)}</span>"),
               _fact("자료의 종류(자료 종류)", f"{E(level_text(r['level'], ex) or '없음')}, 시기 {E(r['period'] or '빈칸')}"
                     + (f", 원문_날짜 {E(ex.get(P.ORIG) or '빈칸')}" if part_of else "") + f" {who}")]
        if hum and mach:
            li.append(_fact("처음 기계가 넣은 값", f"자료 종류 {E(mach.get('자료_종류', '') or '없음')}, 시기 {E(mach.get('시기', '') or '빈칸')}"))
        if (ex.get("definition") or "").strip():
            li.append(_fact("정의", E(ex["definition"])))
        if (ex.get("해제") or "").strip():
            li.append(f"<li><details><summary><b>DB가 붙인 해제</b> <span class='small'>(앞 600자)</span></summary>"
                      f"<p class='small pre'>{E(ex['해제'].strip()[:600])}</p></details></li>")
        li.append(_fact("이 자료를 근거로 든 진술", f"{n_st}개"))
        links = [f"<a href='{U(f'/d/A2/{target}')}'>근거 자료 화면 →</a>"]
        if source_text_href(tv):
            links.append(f"<a href='{U(source_text_href(tv))}'>원문 보기 →</a>")
        if r["url"]:
            links.append(f"<a href='{H(r['url'])}' target='_blank' rel='noopener'>AKS DB에서 열기</a>")
        li.append(_fact("고리", " ".join(links)))
        li.append(human_memos(target))
    elif tk == "exemplar":
        x = st.one("SELECT * FROM exemplar WHERE id = ?", tv)
        if x is None:
            return ""
        n_ln = st.val("SELECT COUNT(*) FROM stmt WHERE owner = ? AND state != '거부'", tv, default=0)
        n_left = st.val("SELECT COUNT(*) FROM stmt WHERE owner = ? AND state = '초안'", tv, default=0)
        scs = [(sid, sc) for sid, sc in v["scenes"].items() if tv in (loads(sc["exemplar"], []) or [])]
        li += [_fact("사료 기준", f"<a href='{U('/x/' + urllib.parse.quote(tv))}'>{E(x['title'] or tv)}</a> <span class='mono small'>{E(tv)}</span>"),
               _fact("때", f"{E(x['period'] or '미상')}, 원문 날짜 {E(x['orig_date'] or '없음')} "
                     f"<a href='{U(f'/x/{tv}?fix=when&back=' + urllib.parse.quote(here) + '#when-fix')}'>때 고치기 →</a>"),
               _fact("사건, 사료 기준 노드", " / ".join(nlink(y) for y in (x["event"], x["node"]) if y) or "없음"),
               _fact("승인", dbl_badge("exemplar", tv)),
               _fact("줄", f"{n_ln}개, 그 가운데 맞음이나 틀림을 누르지 않은 줄 {n_left}개"),
               _fact("이 사료 기준을 쓰는 씬", ", ".join(f"<a href='{U(f'/d/E1/scene:{sid}')}'>{E(sc['title'] or sid)}</a>" for sid, sc in scs) or "없음"),
               human_memos(target)]
    elif tk == "stmt" and num(tv) is not None:
        r = st.one("SELECT * FROM stmt WHERE id = ?", int(tv))
        if r is None:
            return ""
        li += [_fact("진술", f"{nlink(r['s'])} {E(REL_KO.get(r['rel'], r['rel']))} {nlink(r['o'])}"
                     + (f" <span class='small'>(반영 요소 {E(r['aspect'])})</span>" if r["aspect"] else "")),
               _fact("어디의 진술", owner_label(r["owner"] or "") or "없음"),
               _fact("층", E(r["layer"] or "없음")),
               _fact("상태", state_badge(r["state"] or "")),
               _fact("판정", E(r["judge"] or "없음") + (f", 일부만 {E(r['broader'])}" if r["broader"] else "")),
               _fact("때", f"{E(r['period'] or '빈칸')}" + (f", 원문 날짜 {E(r['orig_date'])}" if r["orig_date"] else "")),
               _fact("근거", ev_list(int(tv), compact=True)),
               human_memos(target)]
    elif tk in ("scene", "cell"):
        sid = tv.partition("/")[0]
        s_ = v["scenes"].get(sid)
        if s_ is None:
            return ""
        dc = (loads(s_["extra"], {}) or {}).get("desc_check")
        texts = loads(s_["texts"], []) or []
        tl = []
        for t in texts:
            ps_ = t.get("passages") or []
            tl.append(E(t.get("label") or "글") + (f" {page_link(ps_[0])}" + (f"~{E(ps_[-1].split(':')[-1])}" if len(ps_) > 1 else "") if ps_ else ""))
        li += [_fact("씬", f"<a href='{U(f'/d/E1/scene:{sid}')}'>{E(s_['title'] or sid)}</a> <span class='mono small'>{E(sid)}</span>"),
               _fact("묘사 출처", (f"{E(s_['desc_source'] or '적지 않음')} " + badge(f"사람이 정함: {dc.get('by', '')}", "b-ok"))
                     if dc else badge("사람 확인 전", "b-wait")),
               _fact("씬의 글", ", ".join(tl) or "없음"),
               _fact("사료 기준", ", ".join(f"<a href='{U('/x/' + urllib.parse.quote(x_))}'>{E(node_name_of('exemplar:' + x_))}</a>"
                                        for x_ in (loads(s_["exemplar"], []) or [])) or "없음"),
               _fact("승인", dbl_badge("scene", sid)),
               f"<li><b>장면칸</b>{cells_html(v, sid)}</li>",
               human_memos(f"scene:{sid}", *[f"cell:{sid}/{c_}" for c_ in golden.CELLS])]
    else:
        return ""
    return (f"<div class='card' id='target-facts'><h3 style='margin-top:0'>걸린 것</h3>"
            f"<p class='small' style='margin:2px 0'>이 의심이 걸린 것에 지금 적힌 값과 사람이 남긴 메모입니다.</p>"
            f"<ul class='tight'>{''.join(li)}</ul>{tail}</div>")


DATE_DOUBT = re.compile(r"날짜|월일|음양력")


def doubt_target(target: str, v: dict, text: str = "") -> tuple[str, str, str, list[tuple[str, str]]]:
    st = app().st
    tk, _, tv = (target or "").partition(":")
    ko = {"node": "노드", "scene": "씬", "exemplar": "사료 기준", "stmt": "진술", "cell": "장면칸", "source": "근거 자료",
          "db": "DB", "clash": RN("D2"), "pair": RN("D2")}.get(tk, "대상")
    name, href, more = target, "", []
    xw = None
    if tk == "node":
        name, href = node_name(tv), "/n/" + urllib.parse.quote(tv)
        xw = x_of_node(tv)
    elif tk == "source":
        r = st.one("SELECT title FROM source WHERE key = ?", tv)
        name, href = ((r["title"] if r else "") or tv), f"/d/A2/{target}"
        if source_text_href(tv):
            more.append((source_text_href(tv), "원문 보기 →"))
    elif tk == "scene":
        s = v["scenes"].get(tv)
        name, href = ((s["title"] if s else "") or tv), f"/d/E1/{target}"
    elif tk == "exemplar":
        xw = st.one("SELECT * FROM exemplar WHERE id = ?", tv)
        name, href = ((xw["title"] if xw else "") or tv), f"/d/{x_row(st, tv)}/{target}"
    elif tk == "stmt" and num(tv) is not None:
        r = st.one("SELECT rel, extra FROM stmt WHERE id = ?", int(tv))
        row_ = "D1" if r and r["rel"] == "ekc:depicts" else ("빠짐" if r and (loads(r["extra"], {}) or {}).get("orphan") else "C1")
        name, href = target_title(target), f"/d/{row_}/{target}"
    elif tk == "cell":
        sid_, _, cell_ = tv.partition("/")
        s = v["scenes"].get(sid_)
        name, href = f"{(s['title'] if s else '') or sid_}: {cell_} 칸", f"/d/장면칸/{target}"
    elif tk == "db":
        name, href = db_title(tv), f"/d/A1/{target}"
    elif tk in ("clash", "pair"):
        href = f"/d/D2/{target}"
    if xw is not None and DATE_DOUBT.search(text or ""):
        more.append((f"/x/{xw['id']}?fix=when&back=" + urllib.parse.quote(getattr(_req, "page", "") or "") + "#when-fix", "때 고치기 →"))
    return ko, name, href, more


def decision_crumb(items: dict, row: str, target: str) -> str:
    qa = queue_all()
    k = next((n for n, (r_, i, _) in enumerate(qa) if (r_, i["t"]) == (row, target)), None)
    dn = done_of(row, target) if k is None else None
    if k is None and dn is None:
        k = next((n for n, (_, i, _) in enumerate(qa) if i["t"] == target), None)
    if k is not None:
        r0, i0, _ = qa[k]
        title = i0["title"]
        g_ = q_stage(r0, target)
        if r0 == row:
            pos = E(f"할 일 표의 {k + 1}번째 / 남은 {len(qa)}개")
        else:
            pos = (f"할 일 표에서는 지금 <a href='{U('/todo?row=' + urllib.parse.quote(r0))}'>{E(ROWS[r0][0])}</a>에 있습니다"
                   f"({k + 1}번째{(', ' + E(i0['note'])) if i0.get('note') else ''})")
    elif dn is not None:
        title, g_ = dn["title"], done_stage(row, target)
        pos = "끝낸 항목(할 일 표의 회색 줄)"
    else:
        title, g_ = target_title(target), QSTAGE.get(row, "")
        pos = "할 일 표에 없는 항목입니다(아직 이 일로 오지 않았습니다)"
    return (f"<a href='{U(_with(list_back(row, target), 'from', target))}'>할 일</a> › {E(stage_label(g_) or '의심 풀기')} › "
            f"<a href='{U('/todo?row=' + urllib.parse.quote(row))}'>{E(ROWS[row][0])}</a> › "
            f"<b>{E(title)}</b> <span class='small'>{pos}</span>")


def scene_cell(i: dict, claims: dict) -> str:
    return ", ".join(f"{E(node_name(x))}{(' · 맡음: ' + E(claims[x])) if claims.get(x) else ''}"
                     for x in (i.get("scenes") or ([i["scene"]] if i.get("scene") else [])))


def row_rule(row: str) -> dict:
    if row in CUSTOM_Q:
        qq, rule, who = CUSTOM_Q[row]
        return {"판정 항목": qq, "규칙": rule, "누가": who, "값": ""}
    ks = [k.strip() for k in (ROWS.get(row, ("", row))[1] or row).split(",")]
    if len(ks) == 1:
        return app().rules.get(ks[0])
    rs = [(k, app().rules.get(k)) for k in ks]
    return {f: " / ".join((f"{k}: " if f != "판정 항목" else "") + r.get(f, "") for k, r in rs if r) for f in ("판정 항목", "값", "규칙", "누가")}


_GUIDE: dict = {"m": None, "d": {}}


def guide(row: str) -> dict:
    p = ROOT / "server" / "할일-안내.md"
    m = p.stat().st_mtime if p.is_file() else 0
    if _GUIDE["m"] != m:
        d: dict[str, dict[str, list[str]]] = {}
        cur = part = None
        text = re.sub(r"<!--.*?-->", "", p.read_text(encoding="utf-8"), flags=re.S) if m else ""
        for line in text.splitlines():
            if line.startswith("## "):
                cur, part = line[3:].split()[0], None
                d[cur] = {}
            elif line.startswith("### ") and cur:
                part = line[4:].strip()
                d[cur][part] = []
            elif cur and part:
                d[cur][part].append(line)
        _GUIDE.update(m=m, d={k: {pp: "\n".join(v).strip() for pp, v in parts.items()} for k, parts in d.items()})
    return _GUIDE["d"].get(row, {})


def guide_box(row: str) -> str:
    g = guide(row)
    if not g.get("할 일"):
        return ""
    after = f"<p class='small'><b>저장하면</b> {E(g['저장하면'])}</p>" if g.get("저장하면") else ""
    lead = f"<p class='gl'>{E(g['무엇을 하나'])}</p>" if g.get("무엇을 하나") else ""
    k = "tric2:guide:" + row
    return (f"<details class='guide' open data-k='{E(k)}'><summary>이 화면에서 할 일</summary>{lead}{md.render(g['할 일'])}{after}</details>"
            "<script>(function(){var d=document.currentScript.previousElementSibling;try{if(localStorage.getItem(d.dataset.k)==='0')"
            "d.removeAttribute('open');d.addEventListener('toggle',function(){localStorage.setItem(d.dataset.k,d.open?'1':'0');});}catch(e){}})();</script>")


def guide_values(row: str) -> str:
    g = guide(row).get("값 고르는 법", "")
    return f"<div class='vals'><b>값 고르는 법</b>{md.render(g)}</div>" if g else ""


SCREEN_Q = {"줄": "줄마다 붙은 의궤 원문이 그 줄의 말을 하나"}


def ask_box(row: str, subject: str, g: str = "") -> str:
    r = row_rule(row)
    vals_ = f"값: {E(r.get('값', ''))} / " if r and r.get("값") else ""
    rule = (f"<details><summary>규칙 보기</summary><p>{E(r.get('규칙', ''))}</p>"
            f"<p class='small'>{vals_}누가: {E(r.get('누가', ''))}</p></details>") if r and r.get("규칙") else ""
    title, nm = (SCREEN_Q.get(row) or r.get("판정 항목", RN(row))).replace(" / ", ", ").replace(" · ", ", "), RN(row)
    return (f"<div class='ask'><div class='small'>할 일{': ' + E(nm) if title != nm else ''}</div>"
            f"<div class='q'>{E(title)}</div><div style='margin-top:6px'>{subject}</div>{rule}</div>"
            + guide_box(g or row))


def trans_side(t, text: str, spans: list[tuple[int, int]], name: str = "", label: str = "근거", pid: str = "") -> str:
    if not t or not (t["text"] or "").strip():
        return tr_none(pid or (t["passage"] if t else ""), box=True)
    doubts = loads(t["doubts"], []) or []
    tx = t["text"] or ""
    marks, what, prev_ = [], "", ""
    if spans and name:
        marks = [(a, b, "nm", "이 노드 이름(어림)") for a, b, _ in tr_node_spans(tx, [(name, text[spans[0][0]:spans[0][1]])])]
        what = "<mark class='nm'>엷은 파랑</mark>은 이 노드 이름" if marks else ""
    elif spans:
        a0, b0 = spans[0][0], (spans[-1][1] if spans[-1][1] - spans[0][0] < 200 else spans[0][1])
        fc = tr_find_ctx(t["passage"], text, t, a0, b0)
        if fc and fc[4]:
            prev_ = f"<div class='trl'>{TRK}{_prev_note(fc[4])}{_tr_cut(fc[0], fc[1], fc[2], fc[3], label)}</div>"
        elif fc:
            marks = [(fc[1], fc[2], "tro", f"원문의 {label}에 맞는 문장(어림)")]
            what = f"<span class='tro'>엷은 주황</span>은 원문의 {E(label)}에 맞는 문장"
    return (tr_head(t) + tr_guess(what) + prev_ +
            f"<div class='tr-side ev-box'><div class='pre'>{mark_text(tx, marks)}</div>"
            + (f"<div class='small' style='margin-top:6px'><b>확실하지 않은 곳 {len(doubts)}</b></div><ul class='tight small'>"
               + "".join(f"<li>{E(x)}</li>" for x in doubts) + "</ul>" if doubts else "")
            + "</div><p class='small' style='margin:2px 0'>판정은 원문으로 합니다. 국역의 인명, 날짜, 숫자, 물건 이름은 원문 글자로 확인합니다.</p>")


def passages_of_stmt(sid: int) -> str:
    st = app().st
    out = []
    exd = RIGHTS.excluded(st)
    for r in st.q("SELECT * FROM stmt_ev WHERE stmt = ? AND passage != ''", sid):
        if RIGHTS.src_db(r["src"]) in exd:
            continue
        p = st.one("SELECT * FROM passage WHERE id = ?", r["passage"])
        if not p:
            continue
        text = p["text"] or ""
        qs = quote_spans(text, r["quote"] or "")
        body = mark_text(text, [(a, b, "hl", "근거") for a, b in qs])
        rec, art = p["record"].replace("JSK_WA_", ""), p["article"].replace("JSK_WA_", "")
        out.append(f"<div class='ev-row two'><div><div class='small'>{E(r['src'])} · <a href='{U(f'/u/{rec}/{art}')}?hl={sid}#p-{E(p['page'])}'>"
                   f"{E(p['section'] or '')} {E(p['page'])}면</a> · 원문</div><div class='txt ev-box'>{body}</div></div>"
                   f"<div>{trans_side(trans_of(p['id']), text, qs, pid=p['id'])}</div></div>")
    return "".join(out) or "<p class='small'>이 근거는 자료 전체를 가리키고 어느 면인지는 짚지 않았습니다. 면 원문은 여기 보이지 않습니다.</p>"


def ev_suggest_box(sid: int) -> str:
    sg = [x for x in ev_suggest(app().st, sid) if RIGHTS.usable(app().st, x["src"])]
    if not sg:
        return ""
    items = "".join(
        f"<li><form method='post' action='{U('/act')}' style='display:inline'>{hidden('ev_add', None, f'stmt:{sid}')}<input type='hidden' name='stmt' value='{sid}'>"
        f"<input type='hidden' name='passage' value='{E(x['passage'])}'><input type='hidden' name='quote' value='{E(x['quote'])}'>"
        f"<button class='small'>더하기</button></form> {E(x['passage'].split(':')[-1])}면 「{E(x['quote'][:60])}」"
        f"{tr_line(x['passage'], x['quote'])}</li>" for x in sg)
    many = json.dumps([[x["passage"], x["quote"]] for x in sg], ensure_ascii=False)
    return (f"<div class='hsug'><b>초안이 짚은 근거</b> <span class='small'>(인용이 그 면에 있는 것만. 누르면 이 진술의 근거로 더합니다)</span>"
            f"<ul class='tight'>{items}</ul><form method='post' action='{U('/act')}'>{hidden('ev_add_many', None, f'stmt:{sid}')}"
            f"<input type='hidden' name='stmt' value='{sid}'><input type='hidden' name='many' value='{E(many)}'>"
            f"<button>모두 더하기({len(sg)})</button></form></div>")


def ev_form(sid: int) -> str:
    return (f"<details><summary>근거 더하기 · 빼기</summary><form method='post' action='{U('/act')}'>{hidden('ev_add', None, f'stmt:{sid}')}"
            f"<input type='hidden' name='stmt' value='{sid}'><label>근거 자료의 키(근거목록 찾기에서 복사합니다. 예: 장서각센터:JSK_WA_K00000_005_001, 민백:E0000155)</label>"
            f"<input type='text' name='src' placeholder='면을 적었으면 비워도 됩니다'><label>면(의궤 면이면 적습니다. 예: K00000_005_001:8a. 의궤가 아니면 비웁니다)</label><input type='text' name='passage'>"
            f"<label>인용(꼭 적습니다. 그 면이나 항목의 글자 그대로)</label><input type='text' name='quote' required>"
            f"<label>표제어(근거목록에 없는 한국학중앙연구원 자료의 주소를 키 칸에 적었을 때만)</label><input type='text' name='src_title'><button>근거 더하기</button></form>"
            f"<p class='small'>키는 <a href='{U('/sources')}' target='_blank'>근거목록 찾기</a>에서 찾습니다. 빼려면 위 근거 목록에서 빼려는 줄의 키(장서각센터: 처럼 시작하는 글)와 면을 그대로 옮겨 적고 '근거 빼기'를 누릅니다.</p>"
            f"<form method='post' action='{U('/act')}'>{hidden('ev_del', None, f'stmt:{sid}')}<input type='hidden' name='stmt' value='{sid}'>"
            f"<input type='text' name='src' placeholder='키'><input type='text' name='passage' placeholder='면'><button>근거 빼기</button></form></details>")


DESC_NOTE: dict[str, str] = {}


def obs_quotes(obs: str) -> list[str]:
    head = (obs or "").split(" / ")[0]
    out = []
    for x in re.split(r"[;；]|…|\.\.\.", head):
        x = re.sub(r"\(구절\s*\d+\)", "", x).strip().strip("「」'\"‘’“” ")
        if len(TN.key(x)) >= 2 and x not in out:
            out.append(x)
    return out


def scene_pages(srow) -> list[str]:
    texts = (loads(srow["texts"], []) or []) if srow else []
    return list(dict.fromkeys(p for t in texts for p in (t.get("passages") or [])))


def desc_quotes(sid: int, srow) -> tuple[list[dict], list[str]]:
    st = app().st
    pages = scene_pages(srow)
    ptext = {pid: (st.val("SELECT text FROM passage WHERE id = ?", pid, default="") or "") for pid in pages}
    cands = [(e["passage"], e["quote"]) for e in st.q("SELECT passage, quote FROM stmt_ev WHERE stmt = ? AND quote != ''", sid)
             if e["passage"] in ptext]
    r = st.one("SELECT extra FROM stmt WHERE id = ?", sid)
    cands += [("", x) for x in obs_quotes((loads(r["extra"], {}) or {}).get("obs", "") if r else "")]
    flat = {pid: TN.flat(ptext[pid]) for pid in pages}
    nxt = dict(zip(pages, pages[1:]))

    def locate(q: str, where: list, partial: bool):
        k = TN.key(q)
        for p in where:
            f, idx = flat[p]
            j = f.find(k) if k else -1
            if j >= 0:
                return p, [(idx[j], idx[j + len(k) - 1] + 1)], {}
        for p1 in where:
            p2 = nxt.get(p1)
            if not p2 or not k:
                continue
            (f1, i1), (f2, i2) = flat[p1], flat[p2]
            j = (f1 + f2).find(k)
            if f1 and f2 and 0 <= j < len(f1) < j + len(k):
                return p1, [(i1[j], i1[-1] + 1)], {p2: [(i2[0], i2[j + len(k) - len(f1) - 1] + 1)]}
        if partial:
            for p in where:
                sp = quote_spans(ptext[p], q)
                if sp:
                    return p, sp, {}
        return None
    found, miss = [], []
    for pid, q in cands:
        hit = locate(q, [pid], True) if pid else locate(q, pages, len(TN.key(q)) > 12)
        if hit is None:
            if not pid and q not in miss:
                miss.append(q)
            continue
        p, sp, more = hit
        if any(x["pid"] == p and x["spans"][0][0] <= sp[0][0] and sp[-1][1] <= x["spans"][-1][1] for x in found):
            continue
        found.append({"pid": p, "quote": q, "spans": sp, "more": more})
    found.sort(key=lambda x: (pages.index(x["pid"]), x["spans"][0][0]))
    return found, miss


def mark_two(text: str, desc: list, ev: list, names: tuple[str, str] = ("씬의 묘사", "근거")) -> str:
    fl = [0] * len(text)
    for spans, bit in ((desc, 1), (ev, 2)):
        for a, b in spans:
            for i in range(max(0, a), min(b, len(text))):
                fl[i] |= bit
    cls = {1: ("dsc", names[0]), 2: ("evq", names[1]), 3: ("dsc evq", f"{names[0]}이자 {names[1]}")}
    out, i = [], 0
    while i < len(text):
        j = i
        while j < len(text) and fl[j] == fl[i]:
            j += 1
        seg = E(text[i:j])
        out.append(f"<span class='{cls[fl[i]][0]}' title='{cls[fl[i]][1]}'>{seg}</span>" if fl[i] else seg)
        i = j
    return "".join(out)


def page_link(pid: str, sid: int = 0) -> str:
    p = app().st.one("SELECT record, article, page FROM passage WHERE id = ?", pid)
    if not p:
        return E(pid.split(":")[-1]) + "면"
    rec, art = p["record"].replace("JSK_WA_", ""), p["article"].replace("JSK_WA_", "")
    return f"<a href='{U(f'/u/{rec}/{art}')}{f'?hl={sid}' if sid else ''}#p-{E(p['page'])}'>{E(p['page'])}면</a>"


def desc_col(sid: int, srow, desc: list, miss: list, obs: str) -> str:
    head = "<div class='card dcol'><h3 style='margin-top:0'>씬의 묘사 <span class='small'>판정할 것: 에이전트가 씬의 글에서 이 요소를 읽은 곳</span></h3>"
    if not srow:
        return head + "<p class='small'>이 진술은 씬에 딸리지 않았습니다.</p></div>"
    ds = srow["desc_source"] or ""
    items = "".join(f"<li>{page_link(x['pid'], sid)}{''.join(' ~ ' + page_link(p2, sid) for p2 in x.get('more') or {})} <span class='dsc'>「{E(x['quote'][:60])}{'…' if len(x['quote']) > 60 else ''}」</span>"
                    f"{tr_line(x['pid'], x['quote'])}</li>" for x in desc)
    plain = ""
    if not desc:
        plain = "".join(f"<div class='small pre'>{E((t.get('text') or '')[:600])}</div>"
                        for t in (loads(srow["texts"], []) or []) if not t.get("passages") and t.get("text"))
    return (head + f"<p style='margin:0'><b>{nlink(srow['id'])}</b></p>"
            f"<p class='small' style='margin:2px 0'>묘사의 출처: {E(ds or '적지 않음')}{(' (' + E(DESC_NOTE[ds]) + ')') if ds in DESC_NOTE else ''}</p>"
            + (f"<p class='small' style='margin:2px 0'>요약: {E(srow['summary'])}</p>" if srow["summary"] else "")
            + "<p style='margin:10px 0 2px'><b>이 요소가 나오는 구절</b></p>"
            + (f"<ul class='tight dq'>{items}</ul>" if items else plain or
               "<p class='small'>씬의 글에서 이 요소가 나오는 구절을 찾지 못했습니다. 아래 '원문 면 펼치기'에서 씬의 글을 봅니다.</p>")
            + (f"<p class='small'>씬의 글에서 자리를 찾지 못한 관찰 구절: {E(', '.join(miss))}</p>" if miss else "")
            + (f"<details><summary class='small'>에이전트가 적은 관찰(이 구절에서 읽은 것)</summary><p class='small'>{E(obs)}</p></details>" if obs else "")
            + "</div>")


JUDGE_MEAN: dict[str, str] = {}
GRADE_MEAN: dict[str, str] = {}
REL_SENT = {"dcterms:type": "{s}의 갈래는 {o}입니다", "dcterms:hasPart": "{o}은(는) {s}의 한 부분(절차)입니다",
            "edm:isNextInSequenceTo": "{s}은(는) {o} 다음 차례입니다", "ekc:isUsedIn": "{s}을(를) {o}에 씁니다",
            "ekc:participatesIn": "{s}이(가) {o}에 참여합니다", "ekc:wears": "{s}이(가) {o}을(를) 입습니다",
            "edm:happenedAt": "{s}은(는) {o}에서 열립니다", "ekc:documents": "{s}이(가) {o}을(를) 기록합니다"}


def cmp_html(v: dict, rows: list, same: set) -> str:
    em = edges_of_stmt(v)
    own = v["scenes"].keys() | {x["node"] for x in v["exemplars"].values()}
    out = []
    for r in rows:
        g = em.get(r["id"], {}).get("근거_등급", "")
        lab = (" " + badge(golden_label(g), "b-wait")) if golden_label(g) else ""
        if r["rel"] in REL_SENT:
            nm = lambda n_: "이 일" if n_ in own else nlink(n_)
            node = REL_SENT[r["rel"]].format(s=nm(r["s"]), o=nm(r["o"]))
        else:
            node = (f"<b>{E(REL_KO.get(r['rel'], r['rel']))}</b> " + ((nlink(r["s"]) + " → " + nlink(r["o"])) if r["rel"] == "ekc:wears"
                                                                   else nlink(r["o"] if r["s"] in own else r["s"])))
        gm = f" title='{E(GRADE_MEAN[g])}'" if g in GRADE_MEAN else ""
        out.append(f"<div class='cmpx'><div>{node}{(' · ' + E(r['aspect'])) if r['aspect'] else ''} "
                   f"<span class='mono small'{gm}>{E(g)}</span>{(' <span class=small>(' + E(GRADE_MEAN[g]) + ')</span>') if g in GRADE_MEAN else ''}{lab}</div>"
                   f"{ev_list(r['id'], compact=True, same=same)}</div>")
    return "".join(out)


def d1_pages(sid: int, desc: list, evq: list, spages: list) -> str:
    st = app().st
    dsp, evp = {}, {}
    for x in desc:
        dsp.setdefault(x["pid"], []).extend(x["spans"])
        for p2, sp2 in (x.get("more") or {}).items():
            dsp.setdefault(p2, []).extend(sp2)
    for pid, q in evq:
        evp.setdefault(pid, []).append(q)
    main = [p for p in spages if p in dsp or p in evp] + [p for p in evp if p not in spages]
    rest = [p for p in spages if p not in main]

    def row(pid: str) -> str:
        p = st.one("SELECT * FROM passage WHERE id = ?", pid)
        if not p:
            return ""
        text = p["text"] or ""
        ds = dsp.get(pid, [])
        es = [sp for q in evp.get(pid, []) for sp in quote_spans(text, q)]
        return (f"<div class='ev-row two'><div><div class='small'>{E(p['section'] or '')} {page_link(pid, sid)} · 원문"
                f"{' · 씬의 글' if pid in spages else ''}</div><div class='txt ev-box'>{mark_two(text, ds, es)}</div></div>"
                f"<div>{trans_side(trans_of(pid), text, sorted(ds + es), label='묘사와 근거', pid=pid)}</div></div>")
    if not main and not rest:
        return ""
    names = ", ".join(p.split(":")[-1] for p in main)
    more = (f"<details><summary class='small'>씬의 글의 나머지 면 {len(rest)}개(이 요소가 나오지 않음)</summary>{''.join(row(p) for p in rest)}</details>"
            if rest else "")
    return (f"<details class='card dpg'><summary><b>원문 면 펼치기</b> <span class='small'>({E(names) + '면. ' if names else ''}"
            f"묘사 구절은 <span class='dsc'>파란 바탕</span>, 근거 구절은 <span class='evq'>주황 밑줄</span>, 왼쪽 원문, 오른쪽 국역)</span></summary>"
            f"{''.join(row(p) for p in main)}{more}</details>")


_CJK = re.compile(r"[㐀-鿿豈-﫿]{2,12}")
_ART_PG = re.compile(r"(K\d{1,6}(?:_\d{3})+):(\d{1,3}[ab])(?:\s*[~～]\s*(\d{1,3}[ab]))?")
_REC_PG = re.compile(r"K\d{1,6}\s+\d{1,3}[ab](?:\s*[~～]\s*\d{1,3}[ab])?")
_PG_LIST = re.compile(r"(?:\d{1,3}[ab](?:\s*[~～]\s*\d{1,3}[ab])?\s*[,，、]\s*)*")
_SHORT_ART = re.compile(r"(?<![0-9A-Za-z_])(\d{3}_\d{3})\s*[:：]?\s*(?=\d{1,3}[ab])")
_BARE_PG = re.compile(r"(?<![0-9A-Za-z_:])(\d{1,3}[ab])(?:\s*[~～]\s*(\d{1,3}[ab]))?(?![0-9A-Za-z])")
_QUOTE = re.compile(r"['‘「]([^'’」\n]{2,200})['’」]")
_PREC_RE = re.compile(r"(?!)")
_YEAR = re.compile(r"(?<!\d)(1[3-9]\d\d)(?!\d)")
PREC_NOTE = "오른쪽의 다른 사료 기준에서 봅니다."


def ex_story(xid: str, text: str) -> str:
    x = app().st.one("SELECT sources FROM exemplar WHERE id = ?", xid)
    srcs = {s.get("no"): s.get("passages") or [] for s in (loads(x["sources"], []) or [] if x else [])}

    def refs(m) -> str:
        out = []
        for n in re.findall(r"\d+", m.group(2)):
            ps = srcs.get(int(n)) or []
            out.append(f"{m.group(1)} {n}" + ((", " + page_link(ps[0]) + (f"~{E(ps[-1].split(':')[-1])}" if len(ps) > 1 else "")) if ps else ""))
        return "<span class='small'>(" + "; ".join(out) + ")</span>"
    parts, i = [], 0
    for m in re.finditer(r"\((구절|사료)\s*(\d[\d,\s]*)\)", text or ""):
        parts += [E(text[i:m.start()]), refs(m)]
        i = m.end()
    return "".join(parts) + E((text or "")[i:])


def ex_block(xid: str, head: str) -> str:
    x = app().st.one("SELECT * FROM exemplar WHERE id = ?", xid)
    if not x:
        return ""
    ex = loads(x["extra"], {}) or {}
    act_, lay = (ex.get("action") or {}).get("text") or "", (ex.get("layout") or {}).get("text") or ""
    return (f"<p style='margin:10px 0 2px'><b>{head}</b> <span class='small'><a href='{U('/x/' + xid)}'>{E(x['title'])} {E(xid)}</a> "
            f"{dbl_badge('exemplar', xid)}</span></p>"
            + (f"<div class='story'>{ex_story(xid, act_)}</div>" if act_ else "<p class='small'>이 사료 기준에는 그날의 일이 적혀 있지 않습니다.</p>")
            + (f"<details><summary class='small'>배치와 인원</summary><div class='story'>{ex_story(xid, lay)}</div></details>" if lay else ""))


def miss_desc_col(srow, xs: list[str]) -> str:
    ds = srow["desc_source"] or ""
    texts = loads(srow["texts"], []) or []
    tl = "".join(f"<li>{E(t.get('label') or '')} {page_link(t['passages'][0])}"
                 + (f"~{E(t['passages'][-1].split(':')[-1])}" if len(t["passages"]) > 1 else "") + "</li>"
                 for t in texts if t.get("passages"))
    plain = "".join(f"<div class='small pre'>{E((t.get('text') or '')[:1200])}</div>" for t in texts if not t.get("passages") and t.get("text"))
    return ("<div class='card dcol'><h3 style='margin-top:0'>씬의 묘사</h3>"
            f"<p style='margin:0'><b>{nlink(srow['id'])}</b></p>"
            f"<p class='small' style='margin:2px 0'>묘사의 출처: {E(ds or '적지 않음')}{(' (' + E(DESC_NOTE[ds]) + ')') if ds in DESC_NOTE else ''}</p>"
            + (f"<p class='small' style='margin:2px 0'>요약: {E(srow['summary'])}</p>" if srow["summary"] else "")
            + "".join(ex_block(x, "그날의 일") for x in xs[:2])
            + (f"<p class='small' style='margin:4px 0'>사료 기준이 씬의 글을 한글로 읽은 것입니다. 원문은 아래 '원문 면 펼치기'에서 봅니다.</p>" if xs else "")
            + (f"<p style='margin:10px 0 2px'><b>씬의 글</b></p><ul class='tight small'>{tl}</ul>" if tl else plain)
            + "</div>")


def miss_cmp_col(srow, xs: list[str]) -> str:
    st = app().st
    own = st.q(f"SELECT id, ritual, event FROM exemplar WHERE id IN ({','.join('?' * len(xs)) or 'NULL'})", *xs)
    rituals = sorted({r["ritual"] for r in own if r["ritual"]})
    events = {r["event"] for r in own if r["event"]}
    prec = [r for r in st.q(f"SELECT id, event FROM exemplar WHERE ritual IN ({','.join('?' * len(rituals)) or 'NULL'}) "
                            f"AND approval != '거부' ORDER BY period, id", *rituals)
            if r["id"] not in xs and (not r["event"] or r["event"] not in events)]
    norm = st.q(f"SELECT s, rel, o FROM stmt WHERE layer = '층2' AND state != '거부' AND (s IN ({','.join('?' * len(rituals)) or 'NULL'}) "
                f"OR o IN ({','.join('?' * len(rituals)) or 'NULL'})) ORDER BY rel, id", *rituals, *rituals)
    nl = "".join(f"<li>{REL_SENT[r['rel']].format(s=nlink(r['s']), o=nlink(r['o']))}</li>" if r["rel"] in REL_SENT
                 else f"<li>{nlink(r['s'])} {E(REL_KO.get(r['rel'], r['rel']))} {nlink(r['o'])}</li>" for r in norm)
    return ("<div class='card ecol'><h3 style='margin-top:0'>비교할 것</h3>"
            + (f"<p class='small' style='margin:0'>같은 의례({', '.join(nlink(r) for r in rituals)})의 다른 사료 기준입니다.</p>"
               + "".join(ex_block(r["id"], "그날의 일") for r in prec[:3])
               if prec else "<p class='small'>같은 의례의 다른 사료 기준이 없습니다.</p>")
            + "<h4>층2</h4>"
            + (f"<p class='small' style='margin:2px 0'>이 의례의 층2 진술</p><ul class='tight small'>{nl}</ul>" if nl else "")
            + "</div>")


def _find_in(text: str, q: str, partial: bool) -> list[tuple[int, int]]:
    ps = [x for x in re.split(r"…|\.\.\.", q) if TN.key(x)]
    if len(ps) > 1:
        sp = [_find_in(text, x, partial) for x in ps]
        return sorted({y for x in sp for y in x}) if all(sp) else []
    f, idx = TN.flat(text)
    k = TN.key(q)
    j = f.find(k) if k else -1
    if j >= 0:
        return [(idx[j], idx[j + len(k) - 1] + 1)]
    return quote_spans(text, q) if partial and len(k) > 6 else []


def prec_info(xs: list[str]) -> tuple[set, set]:
    st = app().st
    own = st.q(f"SELECT id, ritual, event, period FROM exemplar WHERE id IN ({','.join('?' * len(xs)) or 'NULL'})", *xs)
    rituals = sorted({r["ritual"] for r in own if r["ritual"]})
    own_years = {m for r in own for m in _YEAR.findall(r["period"] or "")}
    years, arts = set(), set()
    for r in st.q(f"SELECT id, period FROM exemplar WHERE ritual IN ({','.join('?' * len(rituals)) or 'NULL'}) AND approval != '거부'", *rituals):
        if r["id"] in xs:
            continue
        years |= {y for y in _YEAR.findall(r["period"] or "") if y not in own_years}
        for e_ in st.q("SELECT DISTINCT e.passage FROM stmt_ev e JOIN stmt s ON s.id = e.stmt WHERE s.owner = ? AND e.passage != ''", r["id"]):
            arts.add(e_["passage"].split(":")[0])
    return years, arts


def miss_refs(item: str, spages: list[str], prec: tuple[set, set] | None = None) -> tuple[list[dict], list[str], list[str]]:
    st = app().st
    txt: dict[str, str | None] = {}

    def ptext(pid: str) -> str | None:
        if pid not in txt:
            txt[pid] = st.val("SELECT text FROM passage WHERE id = ?", pid, default=None)
        return txt[pid]

    def pg_range(art: str, a: str, b: str | None) -> list[str]:
        ids = [f"{art}:{a}"]
        if b:
            o0 = st.val("SELECT ord FROM passage WHERE id = ?", f"{art}:{a}", default=None)
            o1 = st.val("SELECT ord FROM passage WHERE id = ?", f"{art}:{b}", default=None)
            if o0 is not None and o1 is not None and o0 <= o1:
                ids = [r["id"] for r in st.q("SELECT id FROM passage WHERE article = ? AND ord BETWEEN ? AND ? ORDER BY ord LIMIT 6",
                                             "JSK_WA_" + art, o0, o1)]
        return [p for p in ids if ptext(p) is not None]
    sarts = list(dict.fromkeys(p.split(":")[0] for p in spages))
    cited, taken = [], []
    arts = list(_ART_PG.finditer(item))
    for m in arts:
        cited += pg_range(m.group(1), m.group(2), m.group(3))
        taken.append(m.span())
    taken += [m.span() for m in _REC_PG.finditer(item)]
    rec_ = (sarts[0].split("_")[0] if sarts else "") or ("K" + (st.meta("targets") or "").replace("JSK_WA_K", "").split(",")[0].strip()
                                                         if st.meta("targets") else "")
    shorts = [x for x in _SHORT_ART.finditer(item) if rec_]
    for m in _BARE_PG.finditer(item):
        if any(a <= m.start() < b for a, b in taken):
            continue
        same = [p for p in spages if p.split(":")[-1] == m.group(1)]
        before = [x for x in arts if x.end() <= m.start()]
        near = [x for x in shorts if x.end() <= m.start() and _PG_LIST.fullmatch(item[x.end():m.start()])]
        art = (rec_ + "_" + near[-1].group(1) if near else
               same[0].split(":")[0] if same else (before[-1].group(1) if before else (sarts[0] if sarts else "")))
        if art:
            cited += pg_range(art, m.group(1), m.group(2))
    cited = list(dict.fromkeys(cited))
    quotes = [q.strip() for q in _QUOTE.findall(item) if len(TN.key(q)) >= 2]
    terms = [t for t in _CJK.findall(_QUOTE.sub(" ", item)) if t not in quotes]
    where = cited + [p for p in spages if p not in cited and ptext(p) is not None]
    found: list[dict] = []

    def look(q: str, partial: bool) -> bool:
        for p in where:
            sp = _find_in(ptext(p) or "", q, partial and (p in cited or len(TN.key(q)) > 12))
            if sp:
                if not any(x["pid"] == p and x["spans"][0][0] <= sp[0][0] and sp[-1][1] <= x["spans"][-1][1] for x in found):
                    found.append({"pid": p, "quote": q, "spans": sp, "in_desc": p in spages})
                return True
        return False
    for q, partial in [(x, True) for x in quotes] + [(x, False) for x in terms]:
        if not look(q, partial):
            for part in [x for x in re.split(r"…|\.\.\.", q) if len(TN.key(x)) >= 2] if "…" in q or "..." in q else []:
                look(part, False)
    ponly = [p for p in cited if not any(x["pid"] == p for x in found)]
    notes = []
    p_years, p_arts = prec or (set(), set())
    if (_PREC_RE.search(item) or any(y in p_years for y in _YEAR.findall(item))
            or any(p.split(":")[0] in p_arts for p in cited if p not in spages)):
        notes.append(PREC_NOTE)
    if not found and not ponly and not notes:
        notes.append("근거 자리를 적지 않았습니다. 씬의 묘사를 읽고 고릅니다.")
    return found, ponly, notes


def miss_ev_html(ev: dict | None) -> str:
    if not ev:
        return ""
    who = f" <span class='small'>({E(ev.get('by', ''))}, {E(_when(ev.get('at', '')))})</span>" if ev.get("by") else ""
    if re.match(r"https?://", ev.get("src", "")):
        host = re.sub(r"^https?://([^/]+).*$", r"\1", ev["src"])
        lab = "찾은 근거" if acts.ev_kind(ev["src"]) == "근거" else "참고(AKS 밖이라 근거 아님)"
        return (f"<div class='small'>{lab}: <a href='{E(ev['src'])}' target='_blank' rel='noopener'>{E(host)}</a> "
                f"<span class='evq'>「{E(ev.get('quote', ''))}」</span>{who}</div>")
    return (f"<div class='small'>찾은 근거: {page_link(ev['src'])} <span class='evq'>「{E(ev.get('quote', ''))}」</span>{who}</div>"
            + tr_line(ev["src"], ev.get("quote", "")))


def ev_inputs(name_u: str, name_q: str, ev: dict | None, need: bool) -> str:
    ev = ev or {}
    return (f"<div class='mev'><div><label>찾은 곳{' <b>(누락 맞음이면 꼭)</b>' if need else '(있으면)'}: 이 웹의 면 번호나 AKS DB의 웹 주소"
            f" <span class='small'>(면 번호는 의궤 화면에서 면 제목 곁의 번호. 다른 기관의 주소는 참고로만 남음)</span></label>"
            f"<input type='text' name='{name_u}' value='{E(ev.get('src', ''))}' placeholder='K00000_003_002:6b 또는 https://…aks.ac.kr/…'></div>"
            f"<div><label>구절: 그곳에 있는 원문 글자를 그대로 <span class='small'>(찾은 곳과 함께 적습니다. 하나만 적으면 저장되지 않습니다)</span></label><input type='text' name='{name_q}' value='{E(ev.get('quote', ''))}'></div></div>")


def miss_row(k: int, item: str, choice: str, spages: list[str], refs, ev: dict | None = None, orig: str = "") -> str:
    found, ponly, notes = refs
    need = not found and not ponly
    li = "".join(
        f"<li>{page_link(x['pid'])} <span class='{'dsc' if x['in_desc'] else 'evq'}'>「{E(x['quote'][:60])}{'…' if len(x['quote']) > 60 else ''}」</span> "
        + (badge("씬의 글에 있음", "b-same") if x["in_desc"] else badge("다른 기록"))
        + tr_line(x["pid"], x["quote"], (x["spans"][0][0], x["spans"][-1][1]) if x["spans"][-1][1] - x["spans"][0][0] < 200 else x["spans"][0])
        + "</li>" for x in found)
    li += "".join(f"<li>{page_link(p)} {badge('씬의 글', 'b-same') if p in spages else badge('다른 기록')} "
                  f"<span class='small'>면만 짚고 찾을 구절은 적지 않았습니다. 아래 '원문 면 펼치기'에서 봅니다.</span></li>" for p in ponly)
    opts = "".join(f"<label><input type='radio' name='c{k}' value='{v_}' required{' checked' if choice == v_ else ''}> {E(lab)}</label>"
                   for v_, lab in acts.MISS_CHOICE.items())
    nts = "".join(f"<p class='mnote'>{E(n_)}" + "" + "</p>"
                  for n_ in notes if not (ev and n_.startswith("근거 자리를")))
    if need and (not ev or acts.ev_kind(ev.get("src", "")) != "근거"):
        nts += ("<p class='mnote'><b>근거를 직접 찾아야 함.</b> 이 웹에는 이 후보의 근거가 없습니다. AKS의 DB에서 직접 찾아 아래에 찾은 곳과 구절을 적어야 "
                "누락 맞음으로 고를 수 있습니다" + (". 지금 적힌 곳은 AKS 밖이라 참고입니다." if ev else ".") + "</p>")
    return (f"<div class='mrow{' m-in' if any(x['in_desc'] for x in found) else ''}{' m-need' if need else ''}' id='m-{k}'>"
            f"<div class='mtop'><span class='mno'>{k + 1}</span><input type='hidden' name='o{k}' value='{E(orig or item)}'>"
            f"<input type='text' name='m{k}' value='{E(item)}' aria-label='누락 후보 {k + 1}'></div><div class='mch'>{opts}</div>"
            + (f"<ul class='tight dq'>{li}</ul>" if li else "") + nts + miss_ev_html(ev) + ev_inputs(f"u{k}", f"q{k}", ev, need) + "</div>")


def miss_add_rows(n: int = 2) -> str:
    return "".join(f"<div class='mrow madd'><div class='mtop'><span class='mno'>+{j + 1}</span>"
                   f"<input type='text' name='a{j}' placeholder='더할 누락 이름(원문에서 쓰는 말)' aria-label='더할 누락 {j + 1}'></div>"
                   + ev_inputs(f"au{j}", f"aq{j}", None, True).replace("(누락 맞음이면 꼭)", "(꼭)") + "</div>" for j in range(n))


D4_CHECK_JS = (
    "<script>(function(){var f=document.getElementById('d4f'),m=document.getElementById('d4msg');if(!f||!m)return;"
    "function v(n){var e=f.elements[n];return e&&typeof e.value==='string'?e.value.trim():'';}"
    "f.addEventListener('submit',function(ev){var bad=[],no=[],first=null;"
    "Array.prototype.forEach.call(f.querySelectorAll('.mrow.m-bad'),function(r){r.classList.remove('m-bad');});"
    "Array.prototype.forEach.call(f.querySelectorAll('.m-badmsg'),function(p){p.parentNode.removeChild(p);});"
    "function mark(e,t){bad.push(t);var r=e&&e.closest&&e.closest('.mrow');if(!r)return;r.classList.add('m-bad');if(!first)first=r;"
    "var p=document.createElement('p');p.className='mnote m-badmsg';p.style.color='#b71c1c';p.textContent=t;r.insertBefore(p,r.children[1]||null);}"
    "var n=parseInt(v('n'),10)||0,na=parseInt(v('na'),10)||0,k,j;"
    "for(k=0;k<n;k++){var r=f.elements['m'+k];if(!v('m'+k)){mark(r,(k+1)+'번 후보의 이름이 비었습니다. 누락이 아니면 이름을 두고 아님을 고릅니다');continue;}var c=f.querySelector('input[name=c'+k+']:checked'),u=v('u'+k),q=v('q'+k);"
    "if(!c){no.push(k+1);r.closest('.mrow').classList.add('m-bad');if(!first)first=r.closest('.mrow');}"
    "if(!u!==!q)mark(r,(k+1)+'번 후보: 찾은 곳과 구절을 함께 적습니다(둘 다 비워도 됩니다)');"
    "else if(c&&c.value==='miss'&&!u&&r.closest('.mrow').classList.contains('m-need'))"
    "mark(r,(k+1)+'번 후보는 이 사이트에 근거가 없습니다. 찾은 곳의 주소와 구절을 적어야 누락 맞음으로 고를 수 있습니다');}"
    "for(j=0;j<na;j++){var a=f.elements['a'+j],au=v('au'+j),aq=v('aq'+j);"
    "if(!au!==!aq)mark(a,'더할 누락 '+(j+1)+': 찾은 곳과 구절을 함께 적습니다');"
    "else if(v('a'+j)&&!au)mark(a,'더할 누락 '+(j+1)+': 찾은 곳의 주소와 구절을 함께 적습니다');"
    "else if(!v('a'+j)&&au)mark(a,'더할 누락 '+(j+1)+': 이름을 적습니다');}"
    "if(no.length)bad.unshift('고르지 않은 후보가 있습니다: '+no.map(function(x){return x+'번';}).join(', '));"
    "m.textContent='';if(!bad.length){m.hidden=true;return;}ev.preventDefault();"
    "bad.forEach(function(t){var d=document.createElement('div');d.textContent=t;m.appendChild(d);});m.hidden=false;"
    "(first||m).scrollIntoView({block:'center'});});})();</script>")


def d4_pages(spages: list[str], refs_all: list) -> str:
    st = app().st
    dsp: dict[str, list] = {}
    evp: dict[str, list] = {}
    cited: list[str] = []
    for found, ponly, _ in refs_all:
        for x in found:
            (dsp if x["in_desc"] else evp).setdefault(x["pid"], []).extend(x["spans"])
            cited.append(x["pid"])
        cited += ponly
    main = [p for p in spages if p in cited] + [p for p in dict.fromkeys(cited) if p not in spages]
    rest = [p for p in spages if p not in main]

    def row(pid: str) -> str:
        p = st.one("SELECT * FROM passage WHERE id = ?", pid)
        if not p:
            return ""
        text = p["text"] or ""
        ds, es = dsp.get(pid, []), evp.get(pid, [])
        return (f"<div class='ev-row two'><div><div class='small'>{E(p['section'] or '')} {page_link(pid)} · 원문 · "
                f"{'씬의 글' if pid in spages else '다른 기록'}</div><div class='txt ev-box'>"
                f"{mark_two(text, ds, es, ('씬의 글에서 초안이 짚은 곳', '다른 기록에서 초안이 짚은 곳'))}</div></div>"
                f"<div>{trans_side(trans_of(pid), text, sorted(ds + es), label='초안이 짚은 곳', pid=pid)}</div></div>")
    if not main and not rest:
        return ""
    names = ", ".join(p.split(":")[-1] for p in main)
    more = (f"<details><summary class='small'>씬의 글의 나머지 면 {len(rest)}개(후보가 짚지 않음)</summary>{''.join(row(p) for p in rest)}</details>"
            if rest else "")
    return (f"<details class='card dpg'><summary><b>원문 면 펼치기</b> <span class='small'>({E(names) + '면. ' if names else ''}"
            f"씬의 글에서 짚은 곳은 <span class='dsc'>파란 바탕</span>, 다른 기록에서 짚은 곳은 <span class='evq'>주황 밑줄</span>, "
            f"왼쪽 원문, 오른쪽 국역)</span></summary>{''.join(row(p) for p in main)}{more}</details>")


def done_banner(row: str, target: str) -> str:
    i = done_of(row, target) if row in ROWS else None
    if i is None:
        return ""
    tail = ("줄의 '맞음 취소', '틀림 취소'를 누르면 그 줄이 할 일로 돌아갑니다" if row == "줄"
            else "되돌리기를 누르면 할 일로 돌아갑니다")
    if dead_nodes(target):
        return f"<div class='flash f-done' style='background:#eef1f5;border-left:4px solid #8792a6'>끝낸 항목입니다: {E(done_text(i))}.</div>"
    gm = f" {GM_OLD}" if target.partition(":")[0] in (*GM_NOUN, "cell") else ""
    return (f"<div class='flash f-done' style='background:#eef1f5;border-left:4px solid #8792a6'>끝낸 항목입니다: {E(done_text(i))}. "
            f"값을 다시 고르면 그 값으로 바뀌고(끝난 채로 남음), {tail}.{gm}</div>")


def cell_memo(sid: str) -> str:
    on = f"scene:{sid}" in GS.held(app().st, build(app().st))
    return (f"<div class='gm'>{badge(GM_IN, 'b-ok') if on else badge(GM_LATER, 'b-wait')} <span class='small'>해당 없음의 까닭만 씬.csv의 그 칸에 글 그대로 들어갑니다"
            + ("" if on else "(이 씬은 지금 골든 셋에 없습니다)") + "</span></div>")


def undo_box(act: str, fields: dict, label: str, why: str, nxt: str) -> str:
    if getattr(_req, "no_undo", False) and act != "part_remove":
        return ""
    hid = "".join(f"<input type='hidden' name='{E(k)}' value='{E(str(v))}'>" for k, v in fields.items())
    return (f"<div class='card'><h3 style='margin-top:0'>되돌리기</h3><form method='post' action='{U('/act')}'>{hidden(act, nxt)}{hid}"
            f"<p class='small' style='margin:2px 0'>{why}</p><label>메모(되돌리는 까닭)</label>{gold_memo()}<input type='text' name='memo'>"
            f"<div class='btns'><button class='warn'>{E(label)}</button></div></form></div>")


PART_WHY = "조목에서 한 대목을 구절로 나누면 구절도 근거 자료 한 건이 되어 종류와 시기를 따로 정합니다. 조목(위 자료)의 지금 값은 그대로 둡니다."
PART_PERIOD = "구절의 시기는 서기(EDTF)로, 날짜 글은 원문_날짜에 원문 그대로 적습니다."
def level_text(level: str | None, extra) -> str:
    sc = SRC.scope_of(level or "", loads(extra, {}) if isinstance(extra, str) else extra)
    return f"{level}({sc})" if sc else (level or "")


def scope_box(name: str, cur: str) -> str:
    return ""


def part_list(st, parent: str) -> list:
    return [r for r in st.q("SELECT key, title, level, period, extra FROM source WHERE extra LIKE ? ORDER BY key", '%"위_자료"%')
            if P.parent_of(r["extra"]) == parent]


def part_lines_html(lines: list[dict], name: str = "ln", note: str = "") -> str:
    if not lines:
        return "<p class='small'>이 자료를 가리키는 근거 줄이 없습니다.</p>"
    trs = "".join(
        f"<tr><td><input type='checkbox' name='{E(name)}' value='{E(str(x['stmt']) + '|' + x['passage'] + '|' + x['kind'])}'"
        f"{' checked' if x['pick'] else ''}></td><td><a href='{U('/d/C1/stmt:' + str(x['stmt']))}' target='_blank'>진술 {x['stmt']}</a></td>"
        f"<td>{E(x['state'])}</td><td>{E(x['page'] or '면 없음')}</td><td>「{E(x['quote'][:90])}{'…' if len(x['quote']) > 90 else ''}」"
        f"{'' if x['pick'] else ' <span class=small>(범위 밖이거나 범위 앞뒤에 걸침)</span>'}</td></tr>" for x in lines)
    return (f"<p class='small' style='margin:4px 0'>{note or '인용의 모든 토막이 범위 안에 있는 줄은 미리 골라 두었습니다. 고른 줄만 구절로 옮깁니다(면과 인용은 그대로, 진술의 상태와 판정도 그대로).'}</p>"
            f"<table><tr><th></th><th>진술</th><th>상태</th><th>면</th><th>인용</th></tr>{trs}</table>")


def part_preview(res: dict) -> str:
    return "".join(f"<p class='small' style='margin:6px 0 2px'><b>{E(sg['page'])}면</b></p>"
                   f"<div class='snip' style='white-space:pre-wrap'>{E(sg['text'])}</div>" for sg in res["segs"])


def part_make_box(st, tid: str, r, lv: str, pr: str) -> str:
    pgs = P.pages(st, tid)
    if not pgs:
        return ""
    made = part_list(st, tid)
    made_html = ("<p class='small' style='margin:4px 0'>이 자료에서 나눈 구절:</p><ul class='tight small'>" + "".join(
        f"<li><a href='{U('/d/A2/source:' + x['key'])}'>{E(x['key'].rpartition(P.SEP)[2])}</a> {E(P.range_label((loads(x['extra'], {}) or {}).get(P.RANGE)))}, "
        f"{E(level_text(x['level'], x['extra']) or '종류 없음')}, 시기 {E(x['period'] or '빈칸')}, 근거 줄 {st.val('SELECT COUNT(*) FROM stmt_ev WHERE src = ?', x['key'], default=0)}</li>"
        for x in made) + "</ul>") if made else ""
    ps, pf, pe, pl = q("ps"), q("pf"), q("pe"), q("pl")
    asked = any((ps, pf, pe, pl))

    def opts(cur: str) -> str:
        return "<option value=''>면</option>" + "".join(f"<option{' selected' if x['page'] == cur else ''}>{E(x['page'])}</option>" for x in pgs)
    heads = P.year_heads(st, tid)
    heads_html = ("<details style='margin:6px 0'><summary class='small'>본문에서 찾은 해 머리 " + str(len(heads)) + "곳(시작과 끝의 후보, 고르는 것은 사람)</summary>"
                  "<table class='small'><tr><th>시작 면</th><th>해 머리(첫 글자 후보)</th><th>그 항목의 끝 면</th><th>끝 글자 후보</th><th></th></tr>"
                  + "".join(f"<tr><td>{E(h['page'])}</td><td>{E(h['head'])}</td><td>{E(h['end_page'])}</td><td>{E(h['end'])}</td>"
                            f"<td><button type='button' class='sm' data-ph='{E(json.dumps([h['page'], h['head'], h['end_page'], h['end']], ensure_ascii=False))}'>칸에 넣기</button></td></tr>"
                            for h in heads)
                  + "</table><p class='small'>코드가 '해(元年, 二年 …) + 간지'로 찾은 자리입니다. 맞는지는 원문을 보고 정합니다. "
                  "'칸에 넣기'를 누르면 아래 칸에 옮겨 적을 뿐이고, 고쳐 적어도 됩니다.</p></details>") if heads else ""
    get_form = (f"<form method='get' action='{U('/d/A2/source:' + tid)}#part' id='pgf'>"
                f"<div class='two'><div><label>시작 면</label><select name='ps'>{opts(ps)}</select>"
                f"<label>시작 면에서 구절의 첫 글자들(그 면에 한 번만 나오게)</label><input type='text' name='pf' value='{E(pf)}'></div>"
                f"<div><label>끝 면</label><select name='pe'>{opts(pe)}</select>"
                f"<label>끝 면에서 구절의 끝 글자들(그 면에 한 번만 나오게)</label><input type='text' name='pl' value='{E(pl)}'></div></div>"
                f"<div class='btns'><button>범위 보기</button></div></form>"
                "<script>(function(){var f=document.getElementById('pgf');if(!f)return;document.querySelectorAll('button[data-ph]').forEach(function(b){"
                "b.addEventListener('click',function(){var v=JSON.parse(b.dataset.ph);f.ps.value=v[0];f.pf.value=v[1];f.pe.value=v[2];f.pl.value=v[3];f.pf.focus();});});})();</script>")
    res_html = ""
    if asked:
        try:
            res = P.resolve(st, tid, ps, pf, pe, pl)
        except P.PartError as e_:
            res_html = f"<p class='flash f-err' id='part-err'>범위를 정하지 못했습니다: {E(str(e_))}</p>"
        else:
            lines = acts.part_lines(st, tid, res)
            radios = "".join(f"<label class='inl'><input type='radio' name='level' value='{x}' required> {x}</label>" for x in acts.SOURCE_LEVELS)
            hid = "".join(f"<input type='hidden' name='{k}' value='{E(v_)}'>" for k, v_ in (("key", tid), ("ps", ps), ("pf", pf), ("pe", pe), ("pl", pl)))
            res_html = (f"<h4 style='margin:10px 0 2px'>범위 {E(P.range_label(res['range']))}의 글</h4>{part_preview(res)}"
                        f"<form method='post' action='{U('/act')}'>{hidden('part_make')}{hid}"
                        f"<h4 style='margin:10px 0 2px'>구절로 옮길 근거 줄</h4>{part_lines_html(lines)}"
                        f"<h4 style='margin:10px 0 2px'>구절의 종류(자료 종류)와 시기</h4>"
                        f"<p class='small' style='margin:2px 0'>참고: 조목(위 자료)의 지금 값은 {E(lv or '종류 없음')}, 시기 {E(pr or '빈칸')}입니다. "
                        f"구절의 값은 미리 고르지 않았습니다.</p><label>구절의 종류</label><div>{radios}</div>{scope_box('scope', '')}"
                        f"<label>구절의 시기(서기, EDTF. 모르면 비웁니다)</label><p class='small' style='margin:0 0 4px'>{E(PART_PERIOD)}</p>"
                        f"<input type='text' name='period'><label>원문_날짜(구절의 날짜 글 그대로)</label><input type='text' name='orig_date'>"
                        f"<label>메모(까닭)</label>{gold_memo()}<input type='text' name='memo'>"
                        f"<div class='btns'><button class='pri'>구절 만들기</button></div></form>")
    return (f"<div class='card' id='part'><details{' open' if asked else ''}><summary><b>구절 만들기</b> "
            f"<span class='small'>(조목에서 한 대목을 근거 자료로 나눔)</span></summary>"
            f"<p class='small'>{E(PART_WHY)}</p>{made_html}{heads_html}{get_form}{res_html}</details></div>")


def part_screen_boxes(st, tid: str, ex: dict, nxt: str) -> tuple[str, str]:
    parent = P.parent_of(ex)
    pr_ = st.one("SELECT title, level, period, extra FROM source WHERE key = ?", parent)
    rng = ex.get(P.RANGE) or {}
    try:
        res = P.resolve(st, parent, rng.get("시작_면", ""), rng.get("시작_글", ""), rng.get("끝_면", ""), rng.get("끝_글", ""))
        text_ = part_preview(res)
    except P.PartError as e_:
        res, text_ = None, f"<p class='flash f-warn'>범위 글을 지금 원문에서 찾지 못했습니다: {E(str(e_))}</p>"
    top = (f"<div class='card'><h3 style='margin-top:0'>이 구절</h3>"
           f"<p style='margin:4px 0'>위 자료: <a href='{U('/d/A2/source:' + parent)}'>{E((pr_['title'] if pr_ else '') or parent)}</a> "
           f"<span class='mono small'>{E(parent)}</span></p>"
           f"<p class='small' style='margin:2px 0'>위 자료의 지금 값(참고): {E((level_text(pr_['level'], pr_['extra']) if pr_ else '') or '종류 없음')}, "
           f"시기 {E((pr_['period'] if pr_ else '') or '빈칸')}. 구절을 만들거나 고쳐도 위 자료의 값은 그대로입니다.</p>"
           f"<p style='margin:4px 0'>범위: <b>{E(P.range_label(rng))}</b>, 원문_날짜: <b>{E(ex.get(P.ORIG) or '빈칸')}</b></p>"
           f"<details><summary class='small'>범위의 글 보기</summary>{text_}</details></div>")
    rest = acts.part_lines(st, parent, res)
    move = (f"<div class='card'><h3 style='margin-top:0'>위 자료의 다른 근거 줄을 이 구절로 옮기기</h3>"
            + (f"<form method='post' action='{U('/act')}'>{hidden('part_move', nxt)}<input type='hidden' name='key' value='{E(tid)}'>"
               f"{part_lines_html(rest)}<div class='btns'><button>고른 줄을 이 구절로 옮김</button></div></form>"
               if rest else "<p class='small'>위 자료를 가리키는 근거 줄이 더 없습니다.</p>") + "</div>")
    n_ = st.val("SELECT COUNT(*) FROM stmt_ev WHERE src = ?", tid, default=0)
    rm = undo_box("part_remove", {"key": tid}, "구절 거두기",
                  f"이 구절을 가리키는 근거 줄 {n_}개(손으로 더한 것 포함)를 위 자료로 옮기고 구절을 근거목록에서 지웁니다. "
                  f"진술의 상태와 판정은 그대로이고, 그 진술들의 등급은 위 자료의 값으로 다시 셉니다.", f"/d/A2/source:{parent}")
    return top, move + rm.replace("<h3 style='margin-top:0'>되돌리기</h3>", "<h3 style='margin-top:0'>구절 거두기</h3>", 1)


PICK_MSG = "Enter로는 저장하지 않습니다. 정할 값의 단추를 누르세요"
PICK_BTN = "<button name='pick' value='none' class='pick0' tabindex='-1' aria-hidden='true' style='position:absolute;left:-9999px'>저장 안 함</button>"
PICK_JS = ("<script>document.querySelectorAll('button.pick0').forEach(function(b){b.addEventListener('click',function(e){e.preventDefault();"
           "var f=b.form,p=f.querySelector('.pick-msg');if(!p){p=document.createElement('p');p.className='flash f-err pick-msg';"
           "p.textContent=" + json.dumps(PICK_MSG, ensure_ascii=False) + ";var g=f.querySelector('.btns');if(g)g.parentNode.insertBefore(p,g);else f.appendChild(p);}});});</script>")
PICK_OF = {"confirm": "ok", "approve_x": "ok", "approve_s": "ok", "judge": "value", "rights": "rights", "clash_decide": "state"}
RE_POST_FORM = re.compile(r"(<form method='post'[^>]*>)(.*?)(?=</form>)", re.S)


def enter_guard(h: str) -> str:
    n = 0

    def one(m):
        nonlocal n
        if len(re.findall(r"<button(?![^>]* type='button')", m.group(2))) < 2:
            return m.group(0)
        n += 1
        return m.group(1) + PICK_BTN + m.group(2)
    h = RE_POST_FORM.sub(one, h)
    return h.replace("</main>", PICK_JS + "</main>", 1) if n else h


def approve_seen(tab: str, oid: str) -> str:
    d = dbl_state(tab, oid)
    dg = acts.exemplar_digest(app().st.q, oid) if tab == "exemplar" else acts.scene_digest(app().st.q, oid)
    return acts._digest([(dg, d["approval"], (d["c1"] or {}).get("by", ""), (d["c1"] or {}).get("at", ""))])


def form_check(f: dict) -> None:
    act = f.get("act", "")
    k = PICK_OF.get(act)
    if f.get("pick") or (k and (f.get(k) not in ("0", "1") if k == "ok" else not (f.get(k) or "").strip())):
        raise acts.ActError(PICK_MSG)
    if act in ("approve_x", "approve_s") and f.get("seen"):
        tab, oid = ("exemplar", f.get("xid", "")) if act == "approve_x" else ("scene", f.get("sid", ""))
        if f["seen"] != approve_seen(tab, oid):
            raise acts.ActError("그 사이 내용이 바뀌었습니다. 다시 보고 누르세요")


def dead_nodes(target: str) -> list[str]:
    r = app().st.one("SELECT s, o FROM stmt WHERE id = ?", int(target[5:])) if target.startswith("stmt:") else None
    return [x for x in dict.fromkeys((r["s"], r["o"]) if r else ()) if app().st.val("SELECT state FROM node WHERE id = ?", x) == "버림"]


def dead_html(nids: list[str]) -> str:
    if not nids:
        return ""
    st = app().st
    links = ", ".join(f"<a href='{U('/d/' + ((acts.node_reopen_info(st.q, x) or {}).get('행') or 'B3') + '/node:' + x)}'>{E(node_name(x))}</a>" for x in nids)
    return (f"<p class='flash f-warn'>{badge('잠김', 'b-wait')} 이 줄이 쓰는 노드를 버려 판정하거나 확인할 수 없습니다: {links}. "
            f"다시 쓰려면 그 노드의 화면에서 되돌립니다.</p>")


def class_groups() -> tuple[dict[str, list[str]], list[str]]:
    groups: dict[str, list[str]] = {}
    for k_, v_ in acts.class_choices().items():
        groups.setdefault(class_group(k_, v_["upper"]), []).append(k_)
    return groups, sorted(groups, key=lambda g: g == "미분류")


def decision_seen(row: str, target: str) -> bytes | None:
    kind, _, tid = target.partition(":")
    if kind in ("stmt", "doubt", "clash", "pair") and not re.fullmatch(r"[0-9]{1,15}(-[0-9]{1,15})?", tid):
        return None
    ln = re.fullmatch(r"([^/]+)/([0-9]{1,15})", q("line"))
    if ln:
        if q("err"):
            back_ = {k: q(k) for k in ("err", "force", "stale") if q(k)}
            return "redirect", f"/d/{urllib.parse.quote(ln.group(1))}/stmt:{ln.group(2)}?{urllib.parse.urlencode(back_)}"
        u_ = urllib.parse.urlsplit(_req.page)
        rest_ = [(k, x) for k, x in urllib.parse.parse_qsl(u_.query) if k != "line"]
        _req.page = u_.path + (("?" + urllib.parse.urlencode(rest_)) if rest_ else "")
    if row == "2차":
        to, msg = second_ui().rejudge_href(target), {k: q(k) for k in ("err", "ok") if q(k)}
        for k, x in msg.items():
            to = _with(to, k, x, force=q("force"), stale=q("stale"))
        return "redirect", to
    out = decision(row, target)
    if out is None:
        _req.__dict__.pop("donebox", None)
    if out is not None and row in ROWS and not getattr(_req, "shut", False):
        mark_seen(target)
    return enter_guard(out.decode("utf-8")).encode("utf-8") if isinstance(out, bytes) else out


def decision(row: str, target: str) -> bytes | None:
    a = app()
    st = a.st
    v = build(st)
    kind, _, tid = target.partition(":")
    nxt_after = "/todo" if row in ROWS else next_item(row, target)
    _req.cur = target if row in ROWS else ""
    _req.nxt_auto, _req.row = nxt_after, row
    _req.of = target
    if row in ROWS:
        _req.sub = f"<div class='crumb'>{decision_crumb(todo_items(), row, target)}</div>"
    w_ = others_seen().get(target)
    if w_:
        _req.warn = (f"{w_[0]}님이 {str(w_[1]) + '분 전에' if w_[1] else '방금'} 이 항목을 열었습니다. "
                     f"같은 항목을 함께 고치지 않도록, 그분이 하고 있으면 아래 '할 일 표로'를 눌러 다른 항목을 고르세요.")
    _req.donebox = second_ui().rejudge_box(target, nxt_after) or done_banner(row, target)
    to_list = _with(list_back(row, target), "from", target)
    back = (f"<p class='small'><a href='{U(to_list)}' title='저장하지 않고 할 일 표의 이 항목 자리로 돌아갑니다'>할 일 표로</a></p>")
    if kind == "stmt" and num(tid) is not None:
        r = st.one("SELECT * FROM stmt WHERE id = ?", int(tid))
        if r is None:
            return None
        sid = r["id"]
        blk0 = line_blocks(sid) if r["state"] == "초안" and not r["judge"] else []
        if blk0:
            body = (f"<h1>아직 열리지 않은 줄입니다</h1><p class='lead'>{nlink(r['s'])} {E(REL_NAME.get(r['rel'], r['rel']))} {nlink(r['o'])}</p>"
                    + blocks_html(blk0, full=True).replace("판정 단추가 잠겨 있습니다", "이 줄은 아직 열리지 않습니다")
                    + f"<p><a class='btn pri' href='{U(settle_href(*blk0[0]))}'>{E(node_name(blk0[0][0]))} 먼저 정하기 →</a> "
                    f"<a class='btn' href='{U(to_list)}'>할 일 표로</a></p>")
            _req.shut = True
            return page("아직 열리지 않은 줄", body, "todo")
        e = edges_of_stmt(v).get(sid, {})
        ex = loads(r["extra"], {}) or {}
        dr = loads(r["draft"], {}) or {}
        owner = r["owner"] or ""
        scene = next((k for k, s in v["scenes"].items() if s["code"] == owner), "")
        subj = (f"{nlink(r['s'])} <b>{E(REL_KO.get(r['rel'], r['rel']))}</b> {nlink(r['o'])}"
                f"{(' · ' + E(r['aspect'])) if r['aspect'] else ''} <span class='small'>({E(r['rel'])}, 층 {E(r['layer'] or '')}, "
                f"등급 {E(e.get('근거_등급', ''))} {E(golden_label(e.get('근거_등급', '')))})</span>")
        srow = v["scenes"].get(scene) if scene else None
        rows_, norm, dli = [], [], ""
        if srow is not None and r["rel"] == "ekc:depicts":
            xs = loads(srow["exemplar"], []) or []
            rows_ = st.q(f"SELECT * FROM stmt WHERE owner IN ({','.join('?' * len(xs)) or 'NULL'}) AND (s = ? OR o = ?) AND state != '거부'",
                         *xs, r["o"], r["o"])
            norm = st.q("SELECT * FROM stmt WHERE layer = '층2' AND (s = ? OR o = ?) AND state != '거부' ORDER BY rel, id", r["o"], r["o"])
            exd = RIGHTS.excluded(st)
            dl = [x for x in (loads(st.val("SELECT dict FROM node WHERE id = ?", r["o"], default="[]"), []) or [])
                  if RIGHTS.src_db(x.get("key", "")) not in exd]
            dli = "".join(f"<li>{E(x.get('db', ''))} {E(x.get('title', ''))} <span class='mono small'>{E(x.get('key', ''))}</span>"
                          f"{(' <a href=' + chr(39) + H(x['url']) + chr(39) + ' target=_blank rel=noopener>열기</a>') if x.get('url') else ''}</li>" for x in dl)
        bro_ = bool(dr.get("broader") or (r["broader"] and not r["judge"]))
        hdraft = {"answer": ((dr.get("judge") or "") + (" (일부만)" if bro_ else "")) if dr.get("judge")
                  else ("일부만 말함" if bro_ else ""),
                  "why": dr.get("why") or "", "evidence": draft_ev(dr)}
        raise_box = (f"<details><summary>근거끼리 말이 다르면(판정 대신 알리기)</summary><form method='post' action='{U('/act')}'>{hidden('clash_raise', nxt_after)}"
                     f"<input type='hidden' name='stmt' value='{sid}'><label>어느 근거가 무엇을 다르게 말하는지</label>{gold_memo()}<input type='text' name='memo'>"
                     f"<button>{E(RN('D2'))}에 올림</button></form><p class='small'>'판정에 쓴 근거'에 근거가 둘 이상 붙어 있어야 보낼 수 있습니다.</p></details>")
        if row == "D1" or (row != "빠짐" and r["rel"] == "ekc:depicts"):
            vals = [x for x in SCHEMA.values("judgement") if x != CLASH.DIFF]
            cur = r["judge"] or ""
            if cur == CLASH.DIFF and sid in apart_of():
                cur = ""

            n_jev = acts.judge_ev_count(st.q, sid)
            blk = line_blocks(sid)
            dead = dead_nodes(target)
            prop = dead_html(dead) or (blocks_html(blk, full=True) if blk and not cur else "")

            def need(x):
                return x in acts.MEMO_NEEDED

            def lock(x):
                return x in acts.EV_NEEDED and not n_jev
            btns = "".join(f"<button name='value' value='{E(x)}' class='{'pri' if x == cur else ''}'"
                           + (" disabled title='먼저 정할 노드가 있습니다(위의 잠김 알림)'" if prop else
                              " disabled title='판정에 쓴 근거를 먼저 붙입니다'" if lock(x) else "")
                           + f"{(' data-memo=' + chr(39) + E(acts.MEMO_NEEDED[x]) + chr(39)) if need(x) else ''}>{i + 1}. {E(x)}"
                           + (f"<br><span class='small'>{E(JUDGE_MEAN[x])}</span>" if x in JUDGE_MEAN else "") + "</button>"
                           for i, x in enumerate(vals))
            form = (f"<form method='post' action='{U('/act')}' id='df'>{hidden('judge', nxt_after)}<input type='hidden' name='stmt' value='{sid}'>"
                    f"<label><input type='checkbox' name='broader' value='1' {'checked' if (cur and r['broader']) else ''}> "
                    f"근거가 일부만 말함</label><label>메모</label>"
                    f"{gold_memo(f'stmt:{sid}')}<input type='text' name='memo' id='dmemo'><p class='flash f-err' id='dneed' style='display:none'></p>"
                    f"<div class='btns'>{btns}</div></form>"
                    "<script>(function(){var f=document.getElementById('df'),m=document.getElementById('dmemo'),n=document.getElementById('dneed');"
                    "f.querySelectorAll('button[name=value]').forEach(function(b){b.addEventListener('click',function(e){var w=b.getAttribute('data-memo');"
                    "if(w&&!m.value.trim()){e.preventDefault();n.textContent=b.value+' 판정에는 '+w+' 메모를 적고 다시 누르세요(Enter로 저장).';"
                    "n.style.display='block';m.dataset.v=b.value;m.focus();}});});"
                    "m.addEventListener('keydown',function(e){if(e.key!=='Enter')return;e.preventDefault();"
                    "if(!m.dataset.v){n.textContent='메모를 적은 뒤 판정 단추를 누르세요.';n.style.display='block';return;}"
                    "var b=f.querySelector('button[value=\"'+m.dataset.v+'\"]');if(b&&m.value.trim())b.click();});"
                    "document.addEventListener('keydown',function(e){if(e.ctrlKey||e.metaKey||e.altKey||e.repeat||e.isComposing"
                    "||(e.target.closest&&e.target.closest('input,textarea,select,[contenteditable]')))return;"
                    "var b=f.querySelectorAll('button[name=value]');var k=parseInt(e.key,10);if(k>=1&&k<=b.length){e.preventDefault();b[k-1].click();}});})();</script>")
            vm_ = paired_html(sid)
            now_ = (f"<p>지금 판정: {vm_}</p>" if vm_ and (not cur or cur == CLASH.DIFF) else
                    f"<p>지금 판정: {badge(cur, 'b-ok') if cur else badge('판정 전', 'b-wait')}</p>")
            order_ = "<p class='small'>숫자 1~5를 누르면 그 값으로 바로 저장되고 할 일 표로 돌아갑니다.</p>"
            desc, miss = desc_quotes(sid, srow)
            dpg = {x["pid"] for x in desc}
            spages = scene_pages(srow)
            evs_same = [x_["passage"] for y in rows_ for x_ in st.q("SELECT passage FROM stmt_ev WHERE stmt = ? AND passage != ''", y["id"])]
            all_same = bool(evs_same) and all(p_ in dpg for p_ in evs_same)
            ecol = ("<div class='card ecol'><h3 style='margin-top:0'>근거 <span class='small'>씬의 묘사와 비교할 원문</span></h3>"
                    + ("<p class='small'>비교할 근거가 하나도 없습니다.</p>"
                       if not (rows_ or norm or dli) else "")
                    + ("<p class='small'>이 근거는 씬의 글과 같은 면입니다.</p>" if all_same else "")
                    + "<h4>이 일의 기록 정리(사료 기준: 의궤 원문으로 정리한 그 일의 기록)</h4>"
                    + (cmp_html(v, rows_, dpg) if rows_ else "<p class='small'>이 일의 기록 정리에는 이 요소가 없습니다.</p>")
                    + "<h4>층2</h4>" + (cmp_html(v, norm, dpg) if norm else "<p class='small'>이 요소를 말하는 층2가 없습니다.</p>")
                    + "<h4>사전 항목</h4>" + (f"<ul class='tight'>{dli}</ul>" if dli else "<p class='small'>이 요소에 이은 사전 항목이 없습니다.</p>")
                    + "</div>")
            exd = RIGHTS.excluded(st)
            evq = [(x_["passage"], x_["quote"]) for y in [*rows_, *norm]
                   for x_ in st.q("SELECT src, passage, quote FROM stmt_ev WHERE stmt = ? AND passage != ''", y["id"]) if RIGHTS.src_db(x_["src"]) not in exd]
            evq += [(x_["passage"], x_["quote"]) for x_ in st.q("SELECT src, passage, quote FROM stmt_ev WHERE stmt = ? AND passage != ''", sid)
                    if x_["passage"] not in spages and RIGHTS.src_db(x_["src"]) not in exd]
            g_ = e.get('근거_등급', '')
            subj_d = subj if r["rel"] != "ekc:depicts" else (
                f"<b>판정할 것</b>: 씬 {nlink(r['s'])}에 {nlink(r['o'])}{(' · ' + E(r['aspect'])) if r['aspect'] else ''}이(가) 있다고 근거가 뒷받침합니까?"
                f"<div class='small' style='margin-top:4px'>에이전트가 씬의 글에서 이 요소를 읽어 냈습니다(이 씬은 이 요소를 <b>묘사</b>함). "
                f"지금 근거 등급: {E(g_ or '아직 없음')}{(' (' + E(GRADE_MEAN[g_]) + ')') if g_ in GRADE_MEAN else ''}"
                f"{(' ' + E(golden_label(g_))) if golden_label(g_) else ''} <span class='mono' style='color:#999'>{E(r['rel'])}</span></div>")
            used = (f"<div class='card'><h3 style='margin-top:0'>판정에 쓴 근거 <span class='small'>여기 붙은 면이 이 판정의 근거로 남습니다</span></h3>"
                    +
                    f"{ev_list(sid, same=dpg)}{ev_form(sid)}</div>")
            legend_ = ("<p class='small' style='margin:6px 0'><b>색 읽기</b>: <span class='dsc'>파란 바탕</span>은 씬의 글에서 이 요소가 나온 곳, "
                       "주황(근거 칸 왼쪽 띠, <span class='evq'>밑줄</span>)은 근거로 짚은 원문, 국역 속 <span class='tro'>엷은 주황</span>은 원문 근거에 맞는 문장, <mark class='trq'>점선 밑줄</mark>은 원문에서 짚은 글자에 맞는 말이며 모두 어림입니다.</p>")
            undo_ = undo_box("judge_undo", {"stmt": sid}, "판정 되돌리기(판정 전으로)",
                             f"지금 판정 {E(cur)}을(를) 지우고 이 줄을 할 일의 {E(RN('D1'))}로 돌립니다. 붙인 근거는 그대로 남습니다.", nxt_after) if cur and not dead else ""
            body = (ask_box("D1", subj_d) + paired_box(sid) + prop + legend_ + f"<div class='two dj'>{desc_col(sid, srow, desc, miss, ex.get('obs', ''))}{ecol}</div>"
                    + used + doubts_html(f"stmt:{sid}") + now_ + hint_box(f"stmt:{sid}", ("D1", row), hdraft, ev_suggest_box(sid))
                    + order_ + form + undo_ + guide_values("D1") + raise_box
                    + d1_pages(sid, desc, evq, spages) + back)
            return page(RN("D1"), body, "todo")
        gone = row == "빠짐"
        dead = dead_nodes(target)
        blk = line_blocks(sid) if r["state"] not in ("확인", "거부") and not dead else []
        dis = " disabled title='먼저 정할 노드가 있습니다(위의 잠김 알림)'" if blk or dead else ""
        ren = acts.is_scene_reenacts(st.q, r)
        last_ = acts.last_reenacts(st.q, r)
        dis_no = dis or (f" disabled title='{E(acts.last_reenacts_msg(st.q, r))}'" if last_ else "")
        btns = (((f"<button name='ok' value='1' class='pri'{dis}>그대로 남김(확인)</button>"
                  f"<button name='ok' value='0' class='warn'{dis_no}>거둠(거부)</button>") if gone else
                 (f"<button name='ok' value='1' class='pri'{dis}>"
                  f"{'확인: 근거가 이 재현을 말함' if ren else '확인: 고른 관계와 층이 맞고 근거가 그 말을 함'}</button>"
                  f"<button name='ok' value='0' class='warn'{dis_no}>거부</button>")))
        orphan = ("<div class='doubt'>에이전트가 자료를 새로 만들어 올렸는데(새 묶음), 사람이 전에 정한 이 진술이 새 자료에는 없습니다. "
                  "사람이 정한 것이라 지우지 않고 여기 남겨 두었습니다. 근거를 보고 그대로 남길지 거둘지 정합니다.</div>") if ex.get("orphan") else ""
        if owner in v["exemplars"]:
            nxt_after = f"/d/{x_row(st, owner)}/exemplar:{owner}?line={urllib.parse.quote(row)}/{sid}#st-{sid}"
            orphan += (f"<p class='flash f-warn'>이 진술은 사료 기준 <a href='{U(re.sub(r'[?]line=[^#]*', '', nxt_after))}'>{E(v['exemplars'][owner]['title'])}</a>의 한 줄입니다. "
                       f"확인이나 거부를 저장하면 그 사료 기준 화면으로 돌아갑니다. 저장하지 않고 돌아가려면 사료 기준 이름을 누릅니다.</p>")
        g_c = e.get("근거_등급", "")
        n_s, n_o = nlink(r["s"], show_id=False), nlink(r["o"], show_id=False)
        subj_c = (rel_sentence(r["rel"], n_s, n_o) + (f" <span class='small'>({E(r['aspect'])})</span>" if r["aspect"] else "")
                  + f"<br><span class='small'>층: {E(r['layer'] or '적지 않음')}"
                  + (f" ({E(LAYER_NOTE[r['layer']])})" if r["layer"] in LAYER_NOTE else "")
                  + (f" / 근거 등급: {E(g_c)} {E(golden_label(g_c))}" + (f" ({E(GRADE_NOTE[g_c])})" if g_c in GRADE_NOTE else "") if g_c else "")
                  + "</span>")
        subs = {x["id"]: x["sub"] for x in st.q("SELECT id, sub FROM node WHERE id IN (?, ?)", r["s"], r["o"])}
        rels = [k for k in SCHEMA.relations() if SCHEMA.relation_allowed(k, subs.get(r["s"], ""), subs.get(r["o"], ""))
                and k not in acts.C1_NOT_CHOSEN]
        ritual_ = not ren and is_ritual_pair((subs.get(r["s"]), subs.get(r["o"])))
        rels = rel_order(rels, ritual_)
        if r["rel"] not in rels:
            rels.insert(0, r["rel"])
        why_rel = acts.rel_reason(st, sid) if r["rel"] == acts.LAST_REL else ""
        rel_need = "" if ren else (
            f"<p class='small' style='margin:2px 0'>'{E(REL_NAME[acts.LAST_REL])}'(isRelatedTo)으로 확인할 때는 까닭을 꼭 적습니다."
            + (f" 지금 관계에 이미 적은 까닭: <span style='white-space:pre-wrap'>{E(why_rel)}</span>. 그대로 확인하면 다시 적지 않아도 됩니다." if why_rel else "") + "</p>")
        s_nm, o_nm = node_name(r["s"]), node_name(r["o"])
        ropts = "".join(f"<option value='{E(k)}' title='{E(k)}' {'selected' if k == r['rel'] else ''}>{E(REL_NAME.get(k, k))}: "
                        f"{E(C1_SENT.get(k, '{s} ' + REL_NAME.get(k, k) + ' {o}').replace('{s}', s_nm).replace('{o}', o_nm))}"
                        f"{'' if SCHEMA.relation_allowed(k, subs.get(r['s'], ''), subs.get(r['o'], '')) else ' (이 두 노드의 범주에는 맞지 않는 관계)'}</option>"
                        for k in rels)
        lopts = "".join(f"<option value='{E(x)}' {'selected' if x == (r['layer'] or '') else ''}>{E(x)}: {E(LAYER_NOTE.get(x, ''))}</option>"
                        for x in acts.LAYERS)
        broad = "<p class='small'>일부만 든 진술입니다.</p>" if r["broader"] else ""
        if ren:
            broad += (f"<p class='flash f-warn'>이 줄은 씬이 사료 기준의 {E(josa(r['aspect'] or '한 요소', '을/를'))} 재현한다는 줄로, 씬의 장면칸 "
                      f"{E(r['aspect'] or '')} 칸을 채웁니다. 근거가 이 재현을 말하는지만 보고 확인합니다. 관계와 층은 바꾸지 않습니다."
                      + (" 이 씬에서 이 사료 기준으로 가는 마지막 재현 줄이라 거부할 수 없습니다." if last_ else "") + "</p>")
        elif last_:
            broad += f"<p class='flash f-warn'>{E(acts.last_reenacts_msg(st.q, r))}.</p>"
        undo_ = ""
        if dead:
            pass
        elif gone and not ex.get("orphan") and st.val("SELECT 1 FROM decision WHERE row = 'C1' AND target = ? AND before LIKE ?",
                                                    f"stmt:{sid}", '%"빠짐": 1%', default=None):
            undo_ = undo_box("orphan_reopen", {"stmt": sid}, "되돌리기(묶음에서 빠짐으로)",
                             f"지금 {E(r['state'])}인 이 줄에 빠짐 표시를 다시 달고 정하기 전 상태로 돌려, 할 일의 묶음에서 빠짐에 다시 둡니다.", nxt_after)
        elif not gone and r["state"] in ("확인", "거부"):
            undo_ = undo_box("reopen", {"stmt": sid}, "되돌리기(확인 전으로)",
                             f"지금 {E(r['state'])}인 이 줄을 확인 전(초안)으로 돌려 할 일에 다시 둡니다. 관계, 층, 근거는 그대로 남습니다.", nxt_after)
        body = (ask_box("빠짐" if gone else "C1", subj_c, g="-") + paired_box(sid) + orphan + broad + (dead_html(dead) or (blocks_html(blk, full=True) if blk else ""))
                + guide_box("빠짐" if gone else "C1") + doubts_html(f"stmt:{sid}")
                + f"<p>지금 상태: {state_badge(r['state'])} <span class='small'>{E(STATE_NOTE.get(r['state'], ''))}</span></p>"
                + hint_box(f"stmt:{sid}", (row, "C1"), hdraft, ev_suggest_box(sid))
                + f"<form method='post' action='{U('/act')}'>{hidden('confirm', nxt_after)}"
                f"<input type='hidden' name='stmt' value='{sid}'>"
                + ((f"<div class='two'><div><label>관계 (바꾸지 않음)</label><p title='{E(r['rel'])}'>{E(REL_NAME.get(r['rel'], r['rel']))}: "
                    f"{E(C1_SENT.get(r['rel'], '{s} ' + REL_NAME.get(r['rel'], r['rel']) + ' {o}').replace('{s}', s_nm).replace('{o}', o_nm))}"
                    f"{(' (' + E(r['aspect']) + ')') if r['aspect'] else ''}</p></div>"
                    f"<div><label>층 (바꾸지 않음)</label><p>{E(r['layer'] or '적지 않음')}"
                    f"{(': ' + E(LAYER_NOTE[r['layer']])) if r['layer'] in LAYER_NOTE else ''}</p></div></div>") if ren else
                   (f"<div class='two'><div><label>관계 (앞: {E(s_nm)}, 뒤: {E(o_nm)})</label>"
                    f"<select name='rel'>{ropts}</select></div><div><label>층</label><select name='layer'>{lopts}</select></div></div>"))
                + (rel_order_html() if ritual_ else "") + rel_need
                + f"<label>메모({'거두면' if gone else '거부하면'} 까닭을 꼭 적습니다)</label>{gold_memo(f'stmt:{sid}', drop=('거두면' if gone else '거부하면') + ' 이 줄이')}<input type='text' name='memo'><div class='btns'>{btns}</div></form>"
                + undo_ + guide_values("빠짐" if gone else "C1") + raise_box
                + f"<h3>근거</h3>{ev_list(sid)}{passages_of_stmt(sid)}{ev_form(sid)}" + back)
        return page(RN(row if row in ("C1", "빠짐") else "C1"), body, "todo")
    if kind == "node":
        n = st.one("SELECT * FROM node WHERE id = ?", tid)
        if n is None:
            return None
        b2_ = b2_first(tid) if row in ("B1", "B3") and n["state"] in ("초안", "제안") else None
        if b2_:
            body = (f"<h1>아직 열리지 않은 노드입니다</h1><p class='lead'>{nlink(tid)}</p>" + b2_[1]
                    + f"<p><a class='btn pri' href='{U(f'/d/B2/doubt:{b2_[0]}')}'>{E(RN('B2'))} 먼저 정하기 →</a> "
                    f"<a class='btn' href='{U(to_list)}'>할 일 표로</a></p>")
            _req.shut = True
            return page("아직 열리지 않은 노드", body, "todo")
        ex = loads(n["extra"], {}) or {}
        prop = ex.get("proposal") or {}
        used = st.q("SELECT * FROM stmt WHERE (s = ? OR o = ?) AND state != '거부' ORDER BY owner", tid, tid)
        ulist = "".join(f"<li>{nlink(u['s'])} {E(REL_KO.get(u['rel'], u['rel']))} {nlink(u['o'])} <span class='small'>({owner_label(u['owner'] or '')})</span></li>"
                        for u in used[:30])
        dl = loads(n["dict"], []) or []
        subj = f"{nlink(tid)} · {E(class_path(n['cls'], n['sub']))} · {state_badge(n['state'])}"
        nr_ = None if (row, n["state"]) in (("B1", "초안"), ("B3", "제안")) or n["state"] == "합쳐짐" else acts.node_reopen_info(st.q, tid)
        if n["state"] == "합쳐짐":
            undo_ = undo_box("unmerge", {"node": tid}, "합치기 되돌리기(나누기)",
                             f"이 노드는 {nlink(n['replaced_by'] or '')}에 합쳐졌습니다. 되돌리면 옮겨 간 진술과 원문 언급이 이 노드로 돌아오고, "
                             f"합치기 전의 상태로 돌아갑니다.", nxt_after)
        elif nr_:
            undo_ = undo_box("node_reopen", {"node": tid}, f"되돌리기({n['state']} → {nr_['상태']})",
                             f"이 노드를 {E(nr_['상태'])}(으)로 돌려 할 일의 {E(ROWS['B1' if nr_['상태'] == '초안' else 'B3'][0])}에 다시 둡니다"
                             + (f". 범주도 정하기 전의 값({E(class_name(nr_['갈래']))})으로 돌아갑니다" if nr_.get("갈래") and nr_["갈래"] != n["sub"] else "")
                             + (". 버릴 때 거부로 바뀐 진술은 되살립니다" if n["state"] == "버림" else "") + ".", nxt_after)
        else:
            undo_ = ""
        if n["state"] == "합쳐짐" or (n["state"] == "버림" and row != "B3"):
            r_ = row if row in ("B1", "B3") else "B1"
            body = (ask_box(r_, subj) + doubts_html(f"node:{tid}")
                    + (undo_ or "<p class='small'>버린 노드입니다. 되돌릴 결정이 없습니다.</p>")
                    + f"<h3>원문</h3>{passages_of_node(n)}" + back)
            return page(ROWS[r_][0], body, "todo")
        if n["state"] == "제안" or row == "B3":
            sq = q("sq") or n["name"]
            res = dict_find(sq, node_han(n), 30)
            sug = prop.get("suggest") or []

            def sug_li(d_):
                t_ = st.val("SELECT title FROM source WHERE key = ?", d_.get("key", ""), default="") or d_.get("title", "")
                return (f"<li>{E(db_title(RIGHTS.src_db(d_.get('key', ''))) if d_.get('key') else d_.get('db', ''))} {E(t_)} "
                        f"<a href='{H(d_.get('url', ''))}' target='_blank' rel='noopener'>열기</a> <span class='mono small'>{E(d_.get('key', ''))}</span></li>")
            sug_html = (("<h4>에이전트가 앞서 본 사전 후보</h4><p class='small'>맞지 않는다고 본 것일 수 있습니다. 쓰려면 열어 확인한 뒤, "
                         "키를 아래 2번 상자의 키 칸에 적습니다.</p><ul class='tight'>" + "".join(sug_li(d_) for d_ in sug if d_.get("key")) + "</ul>")
                        if any(d_.get("key") for d_ in sug) else "")
            arts = node_article_keys(n, prop)
            linked = {d_.get("key") for d_ in dl}
            picks = [k_ for k_ in dict.fromkeys((q("pk") or q("k_pk")).split("|"))
                     if k_ and k_ not in linked and st.one("SELECT 1 FROM source WHERE key = ?", k_) is not None]

            def cbox(k_):
                if k_ in linked:
                    return "<input type='checkbox' checked disabled title='이미 이은 근거'>"
                return f"<input type='checkbox' name='basis' value='{E(k_)}'{' checked' if k_ in picks else ''}>"

            def linked_tag(k_):
                return " <span class='small'>(이미 이음)</span>" if k_ in linked else ""
            shown = {a_[0] for a_ in arts} | {r_["key"] for r_ in res}
            kept = [k_ for k_ in picks if k_ not in shown]
            kept_html = (("<p class='small' style='margin:6px 0 2px'><b>앞서 고른 근거</b>(다른 말로 찾기 전에 고른 것. 풀려면 체크를 끕니다)</p>"
                          + "".join(f"<label>{cbox(k_)} <span class='small'>{E(db_title(RIGHTS.src_db(k_)))}</span> "
                                    f"{E(st.val('SELECT title FROM source WHERE key = ?', k_, default=k_))} <span class='mono small'>{E(k_)}</span></label>"
                                    for k_ in kept)) if kept else "")
            arts_html = (("<p class='small' style='margin:6px 0 2px'><b>이 대상을 말하는 의궤 기사</b>(제안 까닭이 짚은 면과 이 노드를 쓰는 줄의 근거에서 찾음). "
                          "아래 원문에서 그 면을 확인하고 고릅니다:</p>")
                         + "".join(f"<label>{cbox(k_)} {E(t_)}{linked_tag(k_)} <span class='small'>{E(', '.join(v_[:4]))}</span> "
                                   f"<span class='mono small'>{E(k_)}</span></label>"
                                   + "".join(tr_line(p_, q_) for p_, q_ in r_[:4] if q_)
                                   for k_, t_, v_, r_ in arts)
                         + "<p class='small' style='margin:6px 0 2px'><b>사전 항목</b></p>") if arts else ""
            choices = kept_html + arts_html + ("".join(
                f"<label>{cbox(r_['key'])} <span class='small'>{E(db_title(r_['db']))}</span> {E(r_['title'])}{linked_tag(r_['key'])}{dict_hint(r_)} "
                f"<a href='{H(r_['url'] or '')}' target='_blank' rel='noopener'>열기</a> <span class='mono small'>{E(r_['key'])}</span></label>"
                for r_ in res) or "<p class='small'>찾은 사전 항목이 없습니다. 다른 이름이나 한자로 찾거나, 아래 키 칸을 씁니다.</p>")
            have = "".join(f"<li>{E(d.get('db', ''))} {E(d.get('title', ''))} <span class='mono small'>{E(d.get('key', ''))}</span></li>" for d in dl)
            n_used = len(used)
            sub_pick = ""
            if n["sub"] == "미분류":
                gr_, or_ = class_groups()
                sub_pick = ("<label for='b3-sub'>옮길 범주(미분류인 채로는 받을 수 없습니다)</label><select name='sub' id='b3-sub' required>"
                            "<option value='' disabled selected>범주를 고르세요</option>" + "".join(f"<optgroup label='{E(g)}'>" + "".join(
                                f"<option value='{E(k_)}'>{E(class_name(k_))}</option>" for k_ in gr_[g] if k_ != "미분류") + "</optgroup>"
                                for g in or_ if g != "미분류") + "</select>")
            body = (ask_box("B3", subj)
                    + (f"<div class='draft'><b>제안 까닭</b>: {E(prop.get('why', ''))}{prop_words(prop.get('words', ''))}{quotes_tr(prop.get('why', ''))}</div>" if prop.get("why") else "")
                    + doubts_html(f"node:{tid}") + hint_box(f"node:{tid}", ("B3", row), more=sug_html)
                    + "<h3>이 노드를 어떻게 할까요</h3><p class='small'>아래 원문을 보고, 1부터 차례로 맞는지 봅니다. 맞는 상자의 단추를 누르면 저장하고 할 일 표로 돌아갑니다.</p>"
                    + (f"<div class='card'><h3 style='margin-top:0'>1. 이미 있는 노드와 같은 대상입니다</h3>"
                    f"<p class='small'>그 노드에 합칩니다. 이 노드를 쓰던 진술과 거기 내린 판정이 그 노드로 옮겨 갑니다. 노드 화면에서 되돌릴 수 있습니다.</p>"
                    f"<form method='post' action='{U('/act')}'>{hidden('merge', nxt_after)}<input type='hidden' name='node' value='{E(tid)}'>"
                    f"{merge_picker(n)}<label>메모(무엇이 같은지)</label>{gold_memo(merge=True)}<input type='text' name='memo'><button>이 노드를 고른 노드에 합침</button></form></div>"
                       if n["state"] != "버림" else "")
                    + f"<div class='card'><h3 style='margin-top:0'>2. 새 대상이고, 그것을 말하는 사전 항목이나 자료가 있습니다</h3>"
                    f"<p class='small'>근거를 하나 이상 붙여 정식 노드(사람이 확인한 노드)로 받습니다. 근거 없이는 받을 수 없습니다.</p>"
                    f"<p class='small'>이 노드에 이미 이은 사전:</p><ul class='tight'>{have or '<li>없음</li>'}</ul>"
                    f"<form method='get' action='{U(f'/d/{row}/{target}')}' id='b3-find'><label>사전에서 찾기(찾은 항목은 '열기'로 확인한 뒤, "
                    f"맞는 것을 모두 체크합니다. 다시 누르면 풀립니다. 다른 말로 다시 찾아도 고른 것은 남습니다)</label>"
                    f"<div style='display:flex;gap:6px'><input type='text' name='sq' value='{E(sq)}'><input type='hidden' name='pk' id='b3-pk'>"
                    f"<button style='flex:none;white-space:nowrap'>찾기</button></div></form>"
                    "<script>document.getElementById('b3-find').addEventListener('submit',function(){var v=[];"
                    "document.querySelectorAll('input[name=basis]:checked').forEach(function(x){v.push(x.value)});"
                    "document.getElementById('b3-pk').value=v.join('|');});</script>"
                    f"<form method='post' action='{U('/act')}'>{hidden('node_state', nxt_after)}<input type='hidden' name='node' value='{E(tid)}'>"
                    f"<input type='hidden' name='state' value='정식'>{choices}"
                    f"<label>사전에 없으면, 이 대상을 말하는 자료의 근거목록 키나 AKS 자료의 주소(예: 장서각센터:JSK_WA_K00000_004_004, "
                    f"https://waks.aks.ac.kr/rsh/dir/rview.aspx?…)</label>"
                    f"<input type='text' name='basis_key' value='{E(q('k_basis_key'))}'>"
                    f"<label>그 자료의 표제어(근거목록에 없는 AKS 주소일 때 꼭 적습니다)</label><input type='text' name='basis_title' value='{E(q('k_basis_title'))}'>"
                    f"<p class='small'>키는 <a href='{U('/sources')}' target='_blank'>근거목록 찾기</a>(새 창)에서 찾아 복사해 붙여 넣습니다. "
                    f"주소를 붙여 넣으면 근거목록에서 같은 자료를 찾아 씁니다. 근거목록에 없는 자료는 AKS(한국학중앙연구원) 사이트의 것만 "
                    f"적은 표제어로 근거목록에 새로 올리고(이용 조건은 링크만, 본문은 가져오지 않음), 그 밖의 사이트는 받지 않으니 메모에 주소를 적어 둡니다.</p>"
                    f"{sub_pick}<label>메모</label>{gold_memo('node:' + tid)}<input type='text' name='memo' value='{E(q('k_memo'))}'>"
                    f"<button class='pri'>고른 근거를 붙여 정식 노드로 받음</button></form></div>"
                    f"<div class='card'><h3 style='margin-top:0'>3. 그 대상을 말하는 것이 어디에도 없거나, 잘못 뽑힌 이름입니다</h3>"
                    f"<p class='small'>버립니다. " + (f"이 노드를 쓰는 진술 {n_used}개가 거부로 바뀌고, 그 진술에 내린 판정은 쓰이지 않습니다." if n_used else "이 노드를 쓰는 진술은 없습니다.")
                    + f"</p><form method='post' action='{U('/act')}'>{hidden('node_state', nxt_after)}<input type='hidden' name='node' value='{E(tid)}'>"
                    f"<input type='hidden' name='state' value='버림'><label>버리는 까닭(꼭 적습니다)</label>{gold_memo()}<input type='text' name='memo'><button class='warn'>버림</button></form></div>"
                    + undo_ + guide_values("B3") + f"<h3>원문</h3>{passages_of_node(n)}"
                    + f"<h3>이 노드를 쓰는 진술</h3><ul class='tight'>{ulist or '<li>없음</li>'}</ul>" + back)
            return page(RN("B3"), body, "todo")
        ch = acts.class_choices()
        draft = n["sub"] or ""
        groups, order = class_groups()
        now_sub = draft if n["state"] != "초안" else ""
        opts = f"<option value='' disabled{'' if now_sub in ch else ' selected'}>범주를 고르세요</option>" + "".join(f"<optgroup label='{E(g)}'>" + "".join(
            f"<option value='{E(k_)}' data-n='{E(class_name(k_))}'{' selected' if k_ == now_sub else ''}>{E(class_name(k_))}</option>" for k_ in groups[g]) + "</optgroup>"
            for g in order)
        all_desc = "".join(f"<p style='margin:8px 0 2px'><b>{E(g)}</b></p><ul class='tight'>" + "".join(
            f"<li><b>{E(class_name(k_))}</b>{class_desc(k_)}</li>" for k_ in groups[g]) + "</ul>" for g in order)
        descs = json.dumps({k_: class_desc(k_) for k_ in ch}, ensure_ascii=False).replace("</", "<\\/")
        alt = ", ".join(loads(n["alt"], []) or [])
        dicts = "".join(f"<li><a href='{H(d.get('url', ''))}' target='_blank' rel='noopener'>{E(d.get('db', ''))} {E(d.get('title', ''))}</a> "
                        f"<span class='mono small'>{E(d.get('key', ''))}</span></li>" for d in dl)
        left = (f"<div class='card'><h3 style='margin-top:0'>이 노드</h3>"
                f"<p class='b1-big'><b>{E(n['name'] or '')}</b>{(' <span class=hj>' + E(n['hanja']) + '</span>') if n['hanja'] else ''}</p>"
                f"<p class='small' style='margin-top:10px'><b>만든 까닭</b> {E(note_text(n['note']))}</p>{quotes_tr(n['note'] or '')}"
                + (f"<p class='small'><b>다른 이름</b> {E(alt)}</p>" if alt else "")
                + (f"<p class='small' style='margin-bottom:0'><b>이은 사전</b></p><ul class='tight small'>{dicts}</ul>" if dicts else "")
                + "</div>")
        right = (f"<div class='card'><h3 style='margin-top:0'>사람이 정함</h3>"
                 f"<form method='post' action='{U('/act')}'>{hidden('node_class', nxt_after)}<input type='hidden' name='node' value='{E(tid)}'>"
                 f"<label for='b1-sub'>범주</label><select name='sub' id='b1-sub' class='b1-sel' required>{opts}</select>"
                 f"<div id='b1-desc' class='b1-desc'></div>{class_bound()}"
                 f"<label id='b1-memo-l' for='b1-memo'>메모</label>{gold_memo('node:' + tid)}<textarea name='memo' id='b1-memo' class='memo-ml' rows='4'></textarea>"
                 f"<div class='btns'><button class='pri' id='b1-go'>고른 범주로 정함</button></div></form>"
                 f"<details><summary class='small'>범주 설명 모두 보기</summary>{all_desc}</details></div>")
        js = ("<script>(function(){var D=" + descs
              + ";var s=document.getElementById('b1-sub'),d=document.getElementById('b1-desc'),b=document.getElementById('b1-go'),"
              "m=document.getElementById('b1-memo'),l=document.getElementById('b1-memo-l');"
              "function up(){var k=s.value,o=s.options[s.selectedIndex],n=o?o.getAttribute('data-n'):'';if(!k)return;d.innerHTML=D[k]||'';"
              "b.textContent='고른 범주로 정함: '+n;"
              "var need=(k==='미분류');m.required=need;"
              "l.textContent=need?'메모(꼭 적음: 어떤 범주가 있어야 할지, 그 이름과 뜻)':'메모';}"
              "s.addEventListener('change',up);up();})();</script>")
        hdraft = {"answer": class_path(n["cls"], draft) if (n["state"] == "초안" and draft) else "", "why": ""}
        subj = (f"{nlink(tid)} · {state_badge(n['state'])}"
                + (f", 지금 범주: <b>{E(class_path(n['cls'], now_sub))}</b>" if now_sub else ""))
        body = (ask_box("B1", subj) + doubts_html(f"node:{tid}")
                + hint_box(f"node:{tid}", ("B1", row), hdraft) + f"<div class='two'>{left}{right}</div>" + js
                + undo_ + guide_values("B1")
                + f"<p class='small'>이름 바꾸기, 합치기는 <a href='{U('/n/' + tid)}'>노드 화면</a>에서 합니다.</p>"
                + f"<h3>원문</h3>{passages_of_node(n)}"
                f"<h3>이 노드를 쓰는 진술</h3><ul class='tight'>{ulist or '<li>없음</li>'}</ul>" + back)
        return page(RN("B1"), body, "todo")
    if kind == "exemplar":
        x = v["exemplars"].get(tid)
        if x is None:
            return None
        xrows = [r_ for r_ in st.q("SELECT * FROM stmt WHERE owner = ? ORDER BY rel, id", tid)
                 if "folded_into" not in (r_["extra"] or "")]
        xr_ = "줄" if row == "줄" else "B4"
        here = (getattr(_req, "page", "") or f"/d/{xr_}/exemplar:{tid}").split("#")[0]
        n_ok = sum(1 for r_ in xrows if r_["state"] == "확인")
        n_no = sum(1 for r_ in xrows if r_["state"] == "거부")
        n_left = len(xrows) - n_ok - n_no
        if xr_ == "줄":
            tail_ = ". 줄마다 맞음이나 틀림을 누릅니다." if n_left else ". 모두 보았습니다."
        else:
            tail_ = ". 아래 줄을 보고 이 칸에서 승인하거나 거부합니다." if n_left else ". 모두 보았습니다. 이 칸에서 승인하거나 거부합니다."
        prog = f"<p class='xprog'>진술 {len(xrows)}줄 가운데 <b>맞음 {n_ok}</b>, <b>틀림 {n_no}</b>, <b>아직 {n_left}</b>{tail_}</p>"
        when_ = (f"때: {E(x['period'] or '미상')}" + (f" (원문 날짜: {E(x['orig_date'])})" if x["orig_date"] else ""))
        subj = (f"<a href='{U('/x/' + tid)}'>{E(x['title'])}</a><br><span class='small'>{when_} / 지금 상태:</span> {dbl_badge('exemplar', tid)}"
                + when_fix(x, here))
        blocks = acts.exemplar_blocks(st, tid)
        dnote, dbtn = dbl_controls("exemplar", tid, "승인합니다 (첫 확인 1/2)", "승인합니다 (두 번째 확인 2/2, 이것으로 승인됨)",
                                   disabled=bool(blocks))
        warn_left = (f"<p class='flash f-warn'>아직 승인할 수 없습니다: {E(' / '.join(b_.split('(')[0] for b_ in blocks))}. "
                     + ("승인은 줄마다 근거가 그 진술을 말한다는 뜻이니, 아래 줄부터 봅니다. " if n_left else "")
                     + (f"어긋남은 <a href='{U('/todo?row=D2')}'>{E(RN('D2'))}</a>에서 정합니다. " if any('어긋남' in b_ for b_ in blocks) else "")
                     + "거부는 지금도 할 수 있습니다.</p>" if blocks else "")
        seen_ = f"<input type='hidden' name='seen' value='{approve_seen('exemplar', tid)}'>"
        aform = (f"<form method='post' action='{U('/act')}'>{hidden('approve_x', nxt_after)}{seen_}<input type='hidden' name='xid' value='{E(tid)}'>"
                 f"<label>{second_ui().approve_memo('exemplar:' + tid, '메모(승인은 적지 않아도 됩니다)')}</label>{gold_memo('exemplar:' + tid)}<input type='text' name='reason'><div class='btns'>{dbtn}</div></form>" if dbtn else "")
        aform += (
                 f"<details><summary>거부하기</summary><form method='post' action='{U('/act')}'>{hidden('approve_x', nxt_after)}{seen_}"
                 f"<input type='hidden' name='xid' value='{E(tid)}'><label>거부하는 까닭(꼭): 어느 줄이 왜 기준으로 쓸 수 없는지 적습니다</label>"
                 f"{gold_memo()}<input type='text' name='reason' required><div class='btns'><button class='warn' name='ok' value='0'>거부</button></div>"
                 f"<p class='small'>거부는 한 사람으로 되고, 먼저 받은 첫 확인을 거둡니다.</p></form></details>")
        table_ = (f"<p class='small'>왼쪽 진술을 가운데 의궤 원문(곁의 국역)이 말하는지 보고 오른쪽에서 맞음이나 틀림을 누릅니다. "
                  f"원문 면 전체를 나란히 보거나 근거를 고치려면 \"자세히\"를 누릅니다.</p>" + x_check_table(v, xrows, here))
        if xr_ == "줄":
            later = (f"<p class='small'>승인은 이 화면에서 하지 않고, 줄을 모두 본 뒤 빈 장면칸을 닫고 할 일의 "
                     f"<a href='{U('/todo?row=B4')}'>사료 기준 승인</a>에서 합니다. "
                     f"빈 장면칸을 채우면 이 사료 기준에 줄이 더해져, 먼저 누른 승인 확인이 쓰이지 않게 됩니다. "
                     f"사료 기준 전체를 기준으로 쓸 수 없으면 <a href='{U('/d/B4/exemplar:' + tid)}'>사료 기준 승인 화면</a>에서 사유를 적고 거부합니다.</p>")
            done = (f"<p class='flash f-ok'>줄을 모두 보았습니다. 이 사료 기준은 이제 할 일의 사료 기준 승인에 있습니다. "
                    f"<a href='{U(nxt_after)}'>할 일 표로 →</a></p>" if not n_left else "")
            form = f"<div class='card'><h3 style='margin-top:0'>이 사료 기준 전체에 대하여</h3>{prog}{done}{later}</div>"
            body = (ask_box(xr_, subj) + prog + doubts_html(f"exemplar:{tid}")
                    + f"<h3>진술 {len(xrows)}줄: 그날 무엇이 있었다고 적었나</h3>" + table_
                    + hint_box(f"exemplar:{tid}", (xr_, row)) + form + guide_values(xr_) + back)
            return page(ROWS[xr_][0], body, "todo")
        x_sc = [sid_ for sid_, s_ in v["scenes"].items() if tid in (loads(s_["exemplar"], []) or [])]
        sc_li = []
        for sid_ in x_sc:
            cells_ = (v["report"]["scenes"].get(sid_) or {}).get("칸_자세히", {})
            n_emp = sum(1 for c_ in cells_.values() if c_.get("상태") in ("비어 있음", "근거 없음"))
            sc_li.append(f"{E(v['scenes'][sid_]['title'])} (빈 장면칸 {n_emp})")
        sc_line = ("이 사료 기준을 쓰는 씬: " + ", ".join(sc_li) if sc_li
                   else "이 사료 기준을 쓰는 씬이 없습니다(골든 셋에는 필요 없음).")
        n_dbt = len(doubts_of(f"exemplar:{tid}", *[f"stmt:{r_['id']}" for r_ in xrows]))
        dbt_line = f"풀지 않은 의심: {n_dbt}개" + (" (아래 분홍 상자와 줄의 '의심' 표지)" if n_dbt else "")
        what_ = ("<ul class='tight'>"
                 "<li><b>두 사람 확인</b>: 서로 다른 두 사람이 따로 승인해야 끝납니다. 먼저 누른 사람은 첫 확인(1/2), 다른 사람이 누르면 "
                 "승인(2/2)입니다. 그 뒤 줄이나 근거가 바뀌면 다시 두 사람이 확인합니다.</li></ul>")
        form = (f"<div class='card'><h3 style='margin-top:0'>이 사료 기준을 판정의 기준으로 믿고 승인하나</h3>{what_}"
                f"<h4 style='margin-bottom:2px'>지금 상태</h4>{prog}{warn_left}"
                f"<p class='small' style='margin:2px 0'>{sc_line}</p><p class='small' style='margin:2px 0'>{E(dbt_line)}</p>"
                f"{dnote}{aform}</div>")
        if st.val("SELECT approval FROM exemplar WHERE id = ?", tid, default="") == golden.OK:
            form += undo_box("approve_reopen", {"tab": "exemplar", "oid": tid}, "되돌리기(승인 대기로)",
                             "승인을 거두고 승인 대기로 돌려 할 일의 사료 기준 승인에 다시 둡니다. 다시 서로 다른 두 사람이 확인해야 승인됩니다. "
                             "기준으로 쓸 수 없다고 보면 되돌리기 대신 위의 거부를 씁니다.", nxt_after)
        body = (ask_box(xr_, subj, g="-") + form + guide_box(xr_) + doubts_html(f"exemplar:{tid}")
                + f"<h3>줄 다시 보기: 진술 {len(xrows)}줄(그날 무엇이 있었다고 적었나)</h3>" + table_
                + hint_box(f"exemplar:{tid}", (xr_, row)) + guide_values(xr_) + back)
        return page(ROWS[xr_][0], body, "todo")
    if kind == "scene":
        s = v["scenes"].get(tid)
        if s is None:
            return None
        if tid in v["weaves"] and row in ("B5", "D4"):
            return (weave_ui().b5 if row == "B5" else weave_ui().d4)(v, tid, nxt_after, back)
        if row == "B5":
            ds = s["desc_source"] or ""
            dc = (loads(s["extra"], {}) or {}).get("desc_check")
            xs = loads(s["exemplar"], []) or []
            if dc:
                state_b = (f"지금 묘사의 출처 <b>{E(ds or '적지 않음')}</b> "
                           + badge(f"사람이 정함: {dc.get('by', '')}, {_when(dc.get('at', ''))}", "b-ok"))
            else:
                state_b = "묘사의 출처 " + badge("사람 확인 전", "b-wait")
            subj = f"씬: <a href='{U('/x/' + (xs or [''])[0])}'>{E(s['title'])}</a> · {state_b}"
            hdraft = {"answer": ds if (ds and not dc) else "", "why": ""}
            texts = loads(s["texts"], []) or []
            tl = []
            for t in texts:
                if t.get("passages"):
                    ps_ = t["passages"]
                    body_ = "".join(r_["text"] or "" for r_ in st.q(
                        f"SELECT text FROM passage WHERE id IN ({','.join('?' * len(ps_))}) ORDER BY ord", *ps_))
                    tl.append(f"<li>{E(t.get('label') or '')} {page_link(ps_[0])}"
                              + (f"~{E(ps_[-1].split(':')[-1])}" if len(ps_) > 1 else "")
                              + (f"<div class='two'><div><div class='small'>원문</div><div class='txt ev-box'>{E(body_)}</div></div>"
                                 f"<div>{pages_trans(ps_)}</div></div>" if body_ else "") + "</li>")
                elif t.get("text"):
                    tl.append(f"<li><div class='small pre'>{E(t['text'][:600])}</div></li>")
            card = ("<div class='card'><h3 style='margin-top:0'>씬의 묘사</h3>"
                    + (f"<p class='small' style='margin:2px 0'>요약: {E(s['summary'])}</p>" if s["summary"] else "")
                    + (f"<p style='margin:8px 0 2px'><b>씬의 글</b> <span class='small'>(묘사가 나온 곳)</span></p><ul class='tight'>{''.join(tl)}</ul>"
                       if tl else "<p class='small'>씬의 글이 적혀 있지 않습니다.</p>") + "</div>")
            radios = "".join(f"<label class='inl'><input type='radio' name='value' value='{x}' required{' checked' if (dc and x == ds) else ''}> "
                             f"<b>{x}</b> <span class='small'>{E(DESC_NOTE.get(x, ''))}</span></label><br>" for x in golden.SOURCE_KINDS)
            form = (f"<form method='post' action='{U('/act')}'>{hidden('desc_source', nxt_after)}<input type='hidden' name='scene' value='{E(tid)}'>"
                    f"<div class='card'><h3 style='margin-top:0'>{E(RN('B5'))}</h3>{radios}"
                    f"<label>메모(지금 값과 다르게 고를 때 까닭)</label>{gold_memo('scene:' + tid)}<input type='text' name='memo'>"
                    f"<div class='btns'><button class='pri'>이대로 저장</button></div></div></form>")
            undo_ = undo_box("desc_reopen", {"scene": tid}, "되돌리기(사람 확인 전으로)",
                             f"사람의 확인을 거두고 묘사의 출처를 사람이 처음 정하기 전의 값으로 돌려 할 일의 {E(RN('B5'))}에 다시 둡니다.", nxt_after) if dc else ""
            body = (ask_box("B5", subj) + card + doubts_html(f"scene:{tid}") + hint_box(f"scene:{tid}", ("B5",), hdraft)
                    + form + undo_ + guide_values("B5") + back)
            return page(RN("B5"), body, "todo")
        if row == "D4":
            confirmed = s["missing_state"] == "확인"
            miss = old_miss = loads(s["missing"], []) or []
            dr = loads(s["draft"], {}) or {}
            xs_back = (loads(s["extra"], {}) or {}).get("missing_back") if not confirmed else None
            no_back = (xs_back or {}).get("아님") or []
            morig = (loads(s["extra"], {}) or {}).get("missing_orig") or {}
            if xs_back is not None:
                done_ = {*miss, *morig.values(), *(x.get("글") for x in no_back)}
                miss = [*miss, *(x.get("글", "") for x in no_back), *(x for x in dr.get("missing") or [] if acts._clean(x, 600) not in done_ and acts._clean(x, 300) not in done_)]
            elif dr.get("missing") and not confirmed:
                miss = dr["missing"]
            was = ("<details><summary class='small'>예전 사이트에서 적었던 누락 목록(참고)</summary><ul class='tight small'>"
                   + "".join(f"<li>{E(x)}</li>" for x in old_miss) + "</ul></details>") if old_miss and miss is not old_miss and xs_back is None else ""
            last = st.one("SELECT after, by, at FROM decision WHERE row = 'D4' AND target = ? ORDER BY id DESC LIMIT 1", f"scene:{tid}")
            no_ = ((loads(last["after"], {}) or {}).get("아님") or []) if last and confirmed else []
            prev_no = (f"<details><summary class='small'>지난 확인({E(last['by'])}, {E(_when(last['at']))})에서 아님으로 고른 것 {len(no_)}개</summary>"
                       "<ul class='tight small'>" + "".join(f"<li>{E(x.get('글', ''))} <span class='small'>({E(x.get('까닭', ''))})</span></li>" for x in no_)
                       + "</ul><p class='small'>다시 누락으로 넣으려면 아래 '더할 누락'에 적습니다.</p></details>") if no_ else ""
            xs = loads(s["exemplar"], []) or []
            subj = f"씬: <a href='{U('/x/' + (xs or [''])[0])}'>{E(s['title'])}</a>"
            spages = scene_pages(s)
            prec_ = prec_info(xs)
            refs_all = [miss_refs(morig.get(x, x), spages, prec_) for x in miss]
            mev = {**((loads(s["extra"], {}) or {}).get("missing_ev") or {}), **{x["글"]: x["근거"] for x in no_back if x.get("근거")}}
            was_no = {x.get("글"): next((c_ for c_, w_ in acts.MISS_CHOICE.items() if w_ == x.get("까닭")), "") for x in no_back}
            picked = {x: "miss" for x in old_miss} if confirmed or xs_back is not None else {}
            picked.update(was_no)
            rows_ = "".join(miss_row(k, x, picked.get(x, ""), spages, refs_all[k], mev.get(x), morig.get(x, "")) for k, x in enumerate(miss))
            xnodes = {v["exemplars"][x]["node"] for x in xs if x in v["exemplars"]}
            have = {r_["o"] for r_ in st.q("SELECT o FROM stmt WHERE owner = ? AND rel = 'ekc:depicts' AND state != '거부'", s["code"])}
            inx: dict[str, str] = {}
            for r_ in st.q(f"SELECT s, rel, o FROM stmt WHERE owner IN ({','.join('?' * len(xs)) or 'NULL'}) AND state != '거부' ORDER BY rel, id", *xs):
                other = r_["o"] if r_["s"] in xnodes else r_["s"]
                if (v["nodes"].get(other) or {}).get("class") in ("Event", "Record", "Work"):
                    continue
                if other not in xnodes:
                    inx.setdefault(other, REL_KO.get(r_["rel"], r_["rel"]))
            lx = "".join(f"<li>{nlink(n_)} <span class='small'>{E(rk)}</span>{'' if n_ in have else ' <span class=' + chr(39) + 'gone' + chr(39) + '>묘사함 진술 없음</span>'}</li>"
                         for n_, rk in inx.items())
            ls = "".join(f"<li>{nlink(n_)}</li>" for n_ in sorted(have, key=node_name))
            nodes_ = (f"<details class='card'><summary><b>참고: 사료 기준의 노드와 이 씬의 묘사함 진술</b> <span class='small'>(묘사함 진술 없음 "
                      f"{sum(1 for n_ in inx if n_ not in have)}개)</span></summary>"
                      f"<p class='small'>노드 목록끼리의 비교입니다. 묘사함 진술이 없어도 씬의 글에는 나올 수 있습니다(이름 대신 역할로 묘사한 때 등). "
                      f"누락은 위의 씬의 묘사로 정합니다.</p><div class='two'><div><h4>사료 기준의 노드 ({len(inx)})</h4><ul class='tight'>{lx or '<li>없음</li>'}</ul></div>"
                      f"<div><h4>이 씬의 묘사함 진술 ({len(have)})</h4><ul class='tight'>{ls or '<li>없음</li>'}</ul></div></div></details>")
            n_in = sum(1 for f_, _, _ in refs_all if any(x["in_desc"] for x in f_))
            form = (f"<form method='post' action='{U('/act')}' id='d4f'>{hidden('missing', nxt_after)}<input type='hidden' name='scene' value='{E(tid)}'>"
                    f"<input type='hidden' name='n' value='{len(miss)}'><div class='card'>"
                    f"<h3 style='margin-top:0'>누락 후보 {len(miss)}개 <span class='small'>{'지난번에 확인한 목록' if confirmed else '되돌리기 전에 고른 것' if xs_back is not None else '에이전트 초안'}</span></h3>"
                    + ("<p class='small'>후보마다 고릅니다. 이름은 고쳐 쓸 수 있습니다. <span class='b-same badge'>씬의 글에 있음</span>은 후보가 짚은 구절이 "
                       "씬의 글에서 찾아졌다는 뜻입니다. 대조로 든 구절(\"이 책의 홀기는 '…'만 적음\")일 수도 있으니 후보 글을 읽고 고릅니다."
                       + (f" 이런 후보가 {n_in}개입니다." if n_in else "")
                       + " 찾은 곳과 구절은 어느 값을 고르든 둘 다 적거나 둘 다 비웁니다. 하나만 적으면 저장되지 않습니다.</p>" + rows_
                       if miss else "<p class='small'>누락 후보가 없습니다. 더할 것이 없으면 그대로 저장하면 이 씬은 누락 없음으로 저장됩니다.</p>")
                    + "<h4>더할 누락 <span class='small'>후보에 없는 누락. 찾은 곳과 구절을 함께 적습니다. "
                      "더 필요하면 저장한 뒤 다시 열어 더합니다.</span></h4><input type='hidden' name='na' value='2'>" + miss_add_rows(2)
                    + f"<label>메모</label>{gold_memo('scene:' + tid)}" + "<input type='text' name='memo'><div id='d4msg' class='flash f-err' hidden></div>"
                    + "<div class='btns'><button class='pri'>고른 대로 저장</button></div>"
                    + "<p class='small'>모든 후보가 아님이고 더한 누락도 없으면, 이 씬은 누락 없음으로 저장됩니다. 고르지 않은 후보가 있으면 저장되지 않습니다.</p></div></form>"
                    + D4_CHECK_JS)
            dm_ = dr.get("missing") or []
            hdraft = {"answer": (f"누락 {len(dm_)}개: " + ", ".join(str(x) for x in dm_)) if dm_ else ("누락 없음" if dr else ""),
                      "why": dr.get("why") or ""}
            undo_ = undo_box("missing_reopen", {"scene": tid}, "되돌리기(누락을 확인하기 전으로)",
                             f"확인을 거두고 할 일의 {E(RN('D4'))}에 다시 둡니다. 확인한 누락 목록과 그 근거는 지우지 않고 남깁니다.", nxt_after) if confirmed else ""
            body = (ask_box("D4", subj) + f"<div class='two dj'>{miss_desc_col(s, xs)}{miss_cmp_col(s, xs)}</div>"
                    + was + prev_no + doubts_html(f"scene:{tid}") + hint_box(f"scene:{tid}", ("D4",), hdraft) + form + undo_ + guide_values("D4")
                    + d4_pages(spages, refs_all) + nodes_ + back)
            return page(RN("D4"), body, "todo")
        unmet = scene_unmet(v, tid)
        rep = v["report"]["scenes"].get(tid) or {}
        cgo = {"사료 기준 승인": ("B4", "사료 기준 승인으로")}
        woven_ = tid in v["weaves"]

        def cwhy(c_):
            w_ = E(c_["까닭"])
            w_ = re.sub(r"\b([A-Z]\d{1,3}(?:-\d{1,3})?)\b", lambda m: nlink(m.group(1)) if m.group(1) in v["nodes"] else m.group(0), w_)
            go_ = cgo.get(c_["이름"])
            more_ = ""
            if c_["이름"] == golden.WOVEN_COND and not c_["채움"]:
                more_ += f" <a href='#weave'>엮은 진술 보기</a>"
            return w_ + (f" <a href='{U('/todo?row=' + go_[0])}'>{E(go_[1])}</a>" if go_ and not c_["채움"] else "") + more_
        conds = "".join(f"<li>{'✓' if c['채움'] else '✗'} {E(c['이름'])}{(': ' + cwhy(c)) if c['까닭'] else ''}</li>" for c in rep.get("조건", []))
        subj = f"<a href='{U('/x/' + (loads(s['exemplar'], []) or [''])[0])}'>{E(s['title'])}</a> · 지금 {dbl_badge('scene', tid)}"
        dnote, dbtn = dbl_controls("scene", tid, "첫 확인(1/2): 골든 셋으로 받음", "두 번째 확인(2/2): 골든 셋으로 받음", disabled=bool(unmet))
        scene_memo = "사유(거부면 꼭) <span class='small'>거부할 때만 적습니다. 받을 때는 비워도 됩니다</span>"
        form = (f"{dnote}<form method='post' action='{U('/act')}'>{hidden('approve_s', nxt_after)}<input type='hidden' name='seen' value='{approve_seen('scene', tid)}'><input type='hidden' name='sid' value='{E(tid)}'>"
                f"<label>{second_ui().approve_memo('scene:' + tid, scene_memo)}</label>{gold_memo('scene:' + tid, drop='거부하면 이 씬이') if dbtn else gold_memo()}<input type='text' name='reason'><div class='btns'>"
                f"{dbtn}<button class='warn' name='ok' value='0'>거부</button></div></form>")
        if (s["approval"] or "") == golden.OK:
            form += undo_box("approve_reopen", {"tab": "scene", "oid": tid}, "되돌리기(승인 대기로)",
                             f"골든 셋에서 거두고 승인 대기로 돌려 할 일의 {E(RN('E1'))}에 다시 둡니다. 다시 서로 다른 두 사람이 확인해야 받습니다. "
                             "받을 수 없다고 보면 되돌리기 대신 위의 거부를 씁니다.", nxt_after)
        dc_ = (loads(s["extra"], {}) or {}).get("desc_check")
        dline = (f"<p class='small'>묘사의 출처: <b>{E(s['desc_source'] or '적지 않음')}</b> "
                 f"({('사람이 확인함: ' + E(dc_.get('by', ''))) if dc_ else '사람 확인 전'}, "
                 f"<a href='{U('/d/B5/scene:' + tid)}'>{E(RN('B5'))}에서 보기</a>).</p>")
        if woven_:
            dline = weave_ui().b5_line(s) + weave_ui().block(v, tid)
        subj += weave_ui().seat_badge(v, tid)
        body = (ask_box("E1", subj, g="엮음E1" if woven_ else "") + dline + doubts_html(f"scene:{tid}") + cells_html(v, tid) + f"<p class='small'>{E(CELLS_NOTE)}</p>"
                + f"<h3>받아들임 조건</h3><ul class='tight'>{conds}</ul>"
                + ("<p class='flash f-err'>조건을 채워야 받을 수 있습니다. ✗ 줄의 고리에서 그 일을 먼저 끝내면 '골든 셋으로 받음'을 누를 수 있습니다. "
                   "거부는 지금도 할 수 있습니다.</p>" if unmet else "") + hint_box(f"scene:{tid}", ("E1", row))
                + form + weave_ui().swap_box(v, tid, f"/d/E1/scene:{tid}") + guide_values("엮음E1" if woven_ else "E1") + back)
        return page(RN("E1"), body, "todo")
    if kind == "cell":
        sid, _, cell = tid.partition("/")
        s = v["scenes"].get(sid)
        if s is None or cell not in golden.CELLS:
            return None
        cur = st.one("SELECT * FROM cell WHERE scene = ? AND cell = ?", sid, cell)
        dr = loads(cur["draft"], {}) if cur else {}
        dr = dr or {}
        stv = cur["state"] if cur and cur["state"] else ""
        why = cur["why"] if cur and cur["why"] else ""
        searched = cur["searched"] if cur and cur["searched"] else ""
        hdraft = ({"answer": dr.get("state") or "닫지 않음: 자료로 채울 수 있음",
                   "why": (dr.get("why") or "") + (("\n\n찾아본 범위: " + dr["searched"]) if dr.get("searched") else "")} if (dr.get("state") or dr.get("why")) else {})
        srep = v["report"]["scenes"].get(sid) or {}
        rep = srep.get("칸_자세히", {}).get(cell, {})
        xs_ = loads(s["exemplar"], []) or []
        st_ = rep.get('상태', '')
        subj = (f"<b>정할 것</b>: 씬 <a href='{U('/x/' + (xs_ or [''])[0])}'>{E(s['title'])}</a>의 <b>{E(cell)}</b> 칸"
                f"{(' (' + E(CELL_Q[cell]) + ')') if cell in CELL_Q else ''}을 자료로 채울 수 있습니까, 찾아봐도 없어서 닫습니까?"
                f"<div class='small' style='margin-top:4px'>기계가 센 값: <b>{E(st_)}</b>"
                f"{(' (' + E(CELL_STATE_MEAN[st_]) + ')') if st_ in CELL_STATE_MEAN else ''}</div>")
        em_ = edges_of_stmt(v)
        crow = []
        for k_ in srep.get("칸_진술", {}).get(cell, []):
            e_ = em_.get(k_, {})
            n_ev = len([x for x in (e_.get("근거") or "").split(";") if x])
            g_ = e_.get("근거_등급", "")
            rl_ = e_.get('relation', '')
            sent_ = REL_SENT.get(rl_) or ("씬 {s}은(는) {o}을(를) 묘사합니다" if rl_ == "ekc:depicts" else "")
            line_ = (sent_.format(s=nlink(e_.get('source', '')), o=nlink(e_.get('target', ''))) if sent_
                     else f"{nlink(e_.get('source', ''))} {E(REL_KO.get(rl_, rl_))} {nlink(e_.get('target', ''))}")
            crow.append(f"<li>{line_} "
                        f"<span class='small'>(붙은 근거 {n_ev}개{(', 등급 ' + E(g_) + ' ' + E(golden_label(g_))) if g_ else ''}"
                        f"{(': ' + E(GRADE_MEAN[g_])) if g_ in GRADE_MEAN and not golden_label(g_) else ''})</span> "
                        f"<a class='small' href='{U(f'/d/C1/stmt:{k_}')}'>{'자세히' if n_ev else '자세히(근거 더하기)'}</a>"
                        f"{(' ' + paired_html(k_)) if k_ in paired_of() else ''}</li>")
        xlinks = ", ".join(f"<a href='{U('/d/' + x_row(st, x) + '/exemplar:' + x)}'>{E(v['exemplars'][x]['title'])}</a>" for x in xs_ if x in v["exemplars"])
        cstmts = (f"<h3>이 칸의 진술</h3>" + (f"<ul class='tight'>{''.join(crow)}</ul>" if crow else
                  "<p class='small'>이 칸에는 아직 진술이 없습니다. </p>"))
        opts = "".join(f"<option value='{E(o)}' {'selected' if o == stv else ''}>{E(o or '(비움)')}</option>" for o in ("", "닫음", "해당 없음"))
        how_ = ("<p class='small'>근거가 있으면 진술에 근거를 더합니다(칸은 기계가 다시 셉니다). 없으면 아래에서 값을 고르고 까닭이나 찾아본 범위를 적습니다."
                + (f" 이 씬의 사료 기준: {xlinks}" if xlinks else "") + "</p>")
        body = (ask_box("장면칸", subj)
                + f"<p class='small' style='margin:6px 0 2px'>이 씬의 장면칸(빈 칸을 누르면 그 칸의 화면)</p>{cells_html(v, sid)}"
                + cstmts + how_ + doubts_html(f"cell:{sid}/{cell}")
                + hint_box(f"cell:{sid}/{cell}", ("장면칸",), hdraft)
                + (f"<p class='flash f-warn'>이 칸은 {acts.CELL_FILLED}.</p>" if acts.cell_filled(srep, cell) else
                   f"<form method='post' action='{U('/act')}'>{hidden('cell', nxt_after)}<input type='hidden' name='scene' value='{E(sid)}'>"
                f"<input type='hidden' name='cell' value='{E(cell)}'><label>값 <span class='small'>(비움: 아직 닫지 않음)</span></label><select name='state'>{opts}</select>"
                f"<label>까닭(해당 없음이면 꼭) <span class='small'>왜 이 씬에 이 칸이 맞지 않는지</span></label>{cell_memo(sid)}<textarea name='why'>{E(why)}</textarea>"
                f"<label>찾아본 범위(닫음이면 꼭) <span class='small'>어디를 찾아봤는지</span></label>{gold_memo()}<textarea name='searched'>{E(searched)}</textarea>"
                f"<button class='pri'>이 값으로 저장</button></form>")
                + (undo_box("cell", {"scene": sid, "cell": cell, "state": ""}, "되돌리기(값을 비움)",
                            f"사람이 적은 값 {E(stv)}과 까닭, 찾아본 범위를 지워 이 칸을 기계가 센 값으로 돌립니다. "
                            f"칸이 비어 있으면 할 일의 빈 장면칸에 다시 놓입니다.", nxt_after) if stv else "")
                + guide_values("장면칸") + back)
        return page("장면칸", body, "todo")
    if kind == "source":
        r = st.one("SELECT * FROM source WHERE key = ?", tid)
        if r is None:
            return None
        u_ = source_use(st).get(tid) or {"n": 0, "xs": []}
        ex = loads(r["extra"], {}) or {}
        hum, mach = ex.get("사람"), ex.get("기계")
        lv, pr = r["level"] or "", r["period"] or ""
        sc = SRC.scope_of(lv, ex)
        part_of = P.parent_of(ex)
        state_b = (badge(f"사람이 정함: {hum.get('by', '')}, {_when(hum.get('at', ''))}", "b-ok") if hum
                   else badge("기계 기본값(사람 확인 전)", "b-draft"))
        subj = (f"{badge('구절', 'b-same') + ' ' if part_of else ''}<b>{E(r['title'] or tid)}</b> <span class='mono small'>{E(tid)}</span><br>"
                f"지금 자료의 종류(자료 종류) <b>{E(level_text(lv, ex) or '없음')}</b>, 시기 <b>{E(pr or '빈칸')}</b>"
                f"{(', 원문_날짜 <b>' + E(ex.get(P.ORIG) or '빈칸') + '</b>') if part_of else ''} {state_b}")
        links = []
        art_box = first_ = ""
        p0 = None
        m_ = re.fullmatch(r"장서각센터:JSK_WA_(K[\w]+)", part_of or tid)
        if m_:
            art = m_.group(1)
            rec = art.split("_")[0]
            p0 = st.one("SELECT * FROM passage WHERE article = ? ORDER BY ord LIMIT 1", "JSK_WA_" + art) if art != rec else None
            if p0:
                ent = uigwe_toc_entry(rec, art)
                if ent:
                    art_box += (f"<p style='margin:4px 0'><a href='{U(f'/u/{rec}')}#a-{ent['no']}' target='_blank'>의궤 탭</a>의 "
                                f"<b>{ent['no']}번째 조목</b>({E(ent['section'])}, {E(ent['rng'])}, {ent['n']}면)</p>")
                links.append(f"<a class='btn pri' href='{U(f'/u/{rec}/{art}')}' target='_blank'>원문 면 열기(새 탭)</a>")
                t0 = st.one("SELECT * FROM trans WHERE passage = ? AND kind = ?", p0["id"], TR_KIND)
                first_ = f"<details style='margin:6px 0'><summary>원문 첫 면 보기</summary>{passage_card(p0, rec, art, t0)}</details>"
            elif st.val("SELECT 1 FROM passage WHERE record = ? LIMIT 1", "JSK_WA_" + rec):
                links.append(f"<a href='{U(f'/u/{rec}')}' target='_blank'>이 책의 기사 목록(이 웹)</a>")
        if r["url"]:
            links.append(f"<a href='{H(r['url'])}' target='_blank' rel='noopener'>AKS DB에서 열기</a>")
        rec_t = st.val("SELECT title FROM source WHERE key = ?", r["record"]) if r["record"] and r["record"] not in (tid, part_of) else ""
        hj = (ex.get("해제") or "").strip()
        info = (f"<div class='card'><h3 style='margin-top:0'>이 자료</h3>"
                f"<p class='small' style='margin:2px 0'>DB {E(r['db'] or '')}{(' · 기록물: ' + E(rec_t)) if rec_t else ''}</p>"
                + art_box
                + (f"<p style='margin:6px 0'>{(' ' if p0 else ' · ').join(links)}</p>" if links else "")
                + first_
                + (f"<details><summary class='small'>DB가 붙인 해제(앞 600자)</summary><p class='small pre'>{E(hj[:600])}</p></details>" if hj else "")
                + (f"<p class='small' style='margin:4px 0'>처음 기계가 넣은 값: 자료 종류 {E((mach or {}).get('자료_종류', '') or '없음')}, "
                   f"시기 {E((mach or {}).get('시기', '') or '빈칸')}</p>" if hum and mach else "")
                + "</div>")
        em_ = edges_of_stmt(v)
        sids = [x["stmt"] for x in st.q("SELECT DISTINCT e.stmt FROM stmt_ev e JOIN stmt s ON s.id = e.stmt "
                                         "WHERE e.src = ? AND e.kind = '근거' AND s.state != '거부' ORDER BY e.stmt", tid)]
        dist = Counter(em_.get(k, {}).get("근거_등급", "") or "등급 없음" for k in sids)
        lis = "".join(f"<li>{nlink(em_[k].get('source', ''))} {E(REL_KO.get(em_[k].get('relation', ''), em_[k].get('relation', '')))} "
                      f"{nlink(em_[k].get('target', ''))} <span class='small'>(층 {E(em_[k].get('층', ''))}, 등급 {E(em_[k].get('근거_등급', '') or '없음')})</span> "
                      f"<a class='small' href='{U(f'/d/C1/stmt:{k}')}'>자세히</a>{(' ' + paired_html(k)) if k in paired_of() else ''}</li>"
                      for k in sids[:60] if k in em_)
        use = (f"<div class='card'><h3 style='margin-top:0'>이 자료를 근거로 든 진술 {len(sids)}개</h3>"
               + (f"<p class='small' style='margin:2px 0'>지금 등급: {E(', '.join(f'{g} {n}개' for g, n in sorted(dist.items())))}</p>"
                  f"<details><summary class='small'>진술 보기{' (앞 60개)' if len(sids) > 60 else ''}</summary><ul class='tight small'>{lis}</ul></details>"
                  if sids else "<p class='small'>진술의 근거로는 쓰이지 않았고 사료 기준의 사료 목록에만 있습니다.</p>")
               + "<p class='small'>이 자료의 종류나 시기를 바꾸면 위 진술들에 새 값이 쓰입니다.</p></div>")
        xg: dict[tuple, list] = {}
        for x_, no_, lv_ in u_["xs"]:
            xg.setdefault((x_, lv_), []).append(str(no_))
        xs_rows = "".join(f"<tr><td><a href='{U('/x/' + x_)}'>{E((v['exemplars'].get(x_) or {'title': x_})['title'])}</a></td><td>사료 {E(', '.join(nos_))}</td>"
                          f"<td>{E(lv_ or '적지 않음')}{(' ' + badge('아래 값과 다름', 'b-wait')) if lv_ and lv_ != lv else ''}</td></tr>"
                          for (x_, lv_), nos_ in xg.items())
        xs_html = (f"<div class='card'><h3 style='margin-top:0'>에이전트가 사료 기준에 적어 둔 종류</h3>"
                   f"<p class='small'>에이전트가 사료 기준(그날 있었던 일을 의궤에서 한 줄씩 적은 정답지)을 만들 때 이 자료에 적어 둔 종류입니다. "
                   f"'아래 값과 다름'이 붙어 있으면 원문을 보고 맞는 쪽을 아래에서 고릅니다.</p>"
                   f"<table><tr><th>사료 기준</th><th>사료 번호</th><th>적어 둔 종류</th></tr>{xs_rows}</table></div>") if xs_rows else ""
        radios = "".join(f"<label class='inl'><input type='radio' name='level' value='{x}' required{' checked' if x == lv else ''}> {x}</label>"
                         for x in acts.SOURCE_LEVELS)
        form = (f"<form method='post' action='{U('/act')}' id='a2f'>{hidden('source_check', nxt_after)}<input type='hidden' name='key' value='{E(tid)}'>"
                f"<div class='card'><h3 style='margin-top:0'>이 자료의 종류(자료 종류)와 시기</h3><label>자료의 종류</label><div>{radios}</div>{scope_box('scope', '')}"
                f"<label>시기(서기로 적습니다. 1801 한 해, 1801-03-17 그날, 1801/1850 그 사이, 1801? 확실하지 않음, "
                f"[1801,1802] 둘 가운데 하나, [..1801] 늦어도 그 해. 자료가 말하지 않으면 비웁니다)</label>"
                + (f"<p class='small' style='margin:0 0 4px'>{E(PART_PERIOD)}</p>" if part_of else
                   "")
                + f"<input type='text' name='period' value='{E(pr)}'>"
                + (f"<label>원문_날짜(구절의 날짜 글 그대로)</label><input type='text' name='orig_date' value='{E(ex.get(P.ORIG) or '')}'>"
                   if part_of else "")
                + f"<label>메모(지금 값과 다르게 고를 때 까닭)</label>{gold_memo()}<input type='text' name='memo'>"
                f"<div class='btns'><button class='pri' id='a2go'>지금 값이 맞음(사람이 확인함)</button></div></div></form>"
                "<script>(function(){var f=document.getElementById('a2f'),b=document.getElementById('a2go');if(!f||!b)return;"
                "var L0=" + json.dumps(level_text(lv, ex), ensure_ascii=False) + ",P0=" + json.dumps(pr, ensure_ascii=False) + ";"
                "function up(){var r=f.querySelector('input[name=level]:checked'),l=r?r.value:'',s=f.querySelector('input[name=scope]:checked');"
                "var p=f.querySelector('input[name=period]').value.trim();"
                "b.textContent=(l===L0&&p===P0)?'지금 값이 맞음(사람이 확인함)':'고친 값으로 저장: '+(L0||'없음')+', '+(P0||'빈칸')+' → '+(l||'없음')+', '+(p||'빈칸');}"
                "f.addEventListener('change',up);f.addEventListener('input',up);up();})();</script>")
        undo_ = undo_box("source_reopen", {"key": tid}, "되돌리기(기계 값으로)",
                         f"사람이 정한 값을 거두고 처음 기계가 넣은 값(자료 종류 {E(level_text((mach or {}).get('자료_종류', lv), None) or '없음')}, "
                         f"시기 {E((mach or {}).get('시기', pr) or '빈칸')})으로 돌려 할 일의 {E(RN('A2'))}에 다시 둡니다.", nxt_after) if hum else ""
        if part_of:
            ptop, pbottom = part_screen_boxes(st, tid, ex, _req.page)
            info += ptop
            tail_ = pbottom
        else:
            tail_ = part_make_box(st, tid, r, lv, pr) if r["db"] == "장서각센터" else ""
        body = (ask_box("A2", subj) + info + xs_html + use + doubts_html(f"source:{tid}") + hint_box(f"source:{tid}", ("A2",))
                + form + undo_ + tail_ + guide_values("A2") + back)
        return page(RN("A2"), body, "todo")
    if kind == "db":
        d = st.one("SELECT * FROM dbinfo WHERE db = ?", tid)
        if d is None:
            return None
        subj = (f"<b>{E(d['title'] or tid)}</b><br>라이선스: {E(d['license'] or '모름')}. "
                f"기계가 라이선스로 고른 값: {E(d['rights_default'] or '없음')}. 지금 값: <b>{E(d['rights'] or '정하지 않음')}</b>")
        n = st.val("SELECT COUNT(*) FROM source WHERE db = ?", tid, default=0)
        used, alone = RIGHTS.impact(st, tid)
        now_r = d["rights"] or ""
        warn = ("<p class='flash f-warn'>지금 제외되어 있습니다. 이 DB의 자료는 근거, 등급, 장면칸, 내려받기, 찾기에서 빠져 있습니다.</p>" if now_r == "제외" else "")
        conf = (f" onclick=\"return confirm('제외하면 진술 {used}개에서 이 DB의 근거가 빠지고, {alone}개는 근거가 하나도 남지 않습니다. 제외할까요?')\""
                if used else "")
        body = (ask_box("A1", subj) + warn
                + f"<p class='small'>근거목록에 든 이 DB의 자료 {n:,}건.</p>"
                + (f"<p><b>제외하면</b>: 이 DB를 근거로 든 진술 {used}개에서 근거가 빠지고, 그 가운데 {alone}개는 근거가 하나도 남지 않습니다.</p>"
                   if used else "<p><b>제외하면</b>: 근거가 빠지는 진술은 없습니다. 사전 찾기와 근거목록 찾기에서만 빠집니다.</p>")
                + hint_box(f"db:{tid}", ("A1",))
                + f"<form method='post' action='{U('/act')}'>{hidden('rights', nxt_after)}<input type='hidden' name='db' value='{E(tid)}'>"
                f"<label>메모(기계가 고른 값과 다르게 고르거나 제외할 때 까닭)</label>{gold_memo()}<input type='text' name='memo'>"
                f"<p class='small' style='margin:8px 0 0'>셋 가운데 하나를 누르면 저장하고 할 일 표로 돌아갑니다.</p><div class='btns'>"
                + "".join(f"<button name='rights' value='{x}' class='{'warn' if x == '제외' else ''}'"
                          f"{conf if x == '제외' else ''}>{x}: {lab}{' (지금 값)' if x == now_r else ''}</button>"
                          for x, lab in (("수집", "사본을 꾸러미에 넣음"), ("링크만", "주소로만 가리킴"), ("제외", "이 DB를 쓰지 않음")))
                + "</div></form>"
                + (undo_box("rights_reopen", {"db": tid}, "되돌리기(정하기 전으로)",
                            f"정한 이용 조건 {E(now_r)}을(를) 비워 할 일의 {E(RN('A1'))}에 다시 둡니다."
                            + (" 지금 제외라, 되돌리면 이 DB의 근거가 다시 쓰입니다." if now_r == "제외" else ""), nxt_after) if now_r else "")
                + guide_values("A1") + back)
        return page(RN("A1"), body, "todo")
    if kind == "pair" and re.fullmatch(r"\d+-\d+", tid):
        a_, b_ = (int(x) for x in tid.split("-"))
        ra, rb = st.one("SELECT * FROM stmt WHERE id = ?", a_), st.one("SELECT * FROM stmt WHERE id = ?", b_)
        if ra is None or rb is None:
            return None
        em = edges_of_stmt(v)

        def side(r_, label):
            e_ = em.get(r_["id"], {})
            return (f"<div class='card'><h3 style='margin-top:0'>{label}: {nlink(r_['s'])} {E(REL_KO.get(r_['rel'], r_['rel']))} {nlink(r_['o'])}</h3>"
                    f"<p class='small'>층 {E(r_['layer'] or '적지 않음')} · 시기 {E(r_['period'] or '모름')} · 근거 등급 {E(e_.get('근거_등급', ''))}"
                    f"{(' (' + E(GRADE_MEAN[e_.get('근거_등급', '')]) + ')') if e_.get('근거_등급', '') in GRADE_MEAN else ''} "
                    f"{E(golden_label(e_.get('근거_등급', '')))}</p>{ev_list(r_['id'])}{passages_of_stmt(r_['id'])}</div>")
        dec = st.one("SELECT id, state, memo, by FROM clash WHERE a = ? AND b = ?", a_, b_)
        kind_ = CLASH.pair_kind(ra["layer"], rb["layer"])
        cross = kind_ == CLASH.PAIRED_KIND
        subj = (f"{nlink(ra['s'])} <b>{E(REL_KO.get(ra['rel'], ra['rel']))}</b>: {nlink(ra['o'])} / {nlink(rb['o'])}"
                + (f" · 지금 {badge(dec['state'], 'b-ok' if dec['state'] == CLASH.SAME else 'b-wait')} ({E(dec['by'] or '')})" if dec else "")
                + (f" {badge(CLASH.PAIRED, 'b-var')}"
                   if dec and dec["state"] == CLASH.DIFF and cross else "")
                )
        form = (f"<form method='post' action='{U('/act')}'>{hidden('clash_decide', nxt_after)}<input type='hidden' name='a' value='{a_}'>"
                f"<input type='hidden' name='b' value='{b_}'><label>메모(까닭)</label>"
                f"{gold_memo()}<input type='text' name='memo'><div class='btns'><button name='state' value='{CLASH.SAME}'>{CLASH.SAME}</button>"
                f"<button name='state' value='{CLASH.DIFF}'>{CLASH.DIFF}</button></div>"
                "</form>")
        undo_ = undo_box("clash_reopen", {"clash": dec["id"]}, "되돌리기(정하기 전으로)",
                         f"정한 값 {E(dec['state'])}을(를) 거두어 이 짝을 할 일의 {E(RN('D2'))}에 다시 둡니다.", nxt_after) \
            if dec and dec["state"] != CLASH.OPEN else ""
        body = (ask_box("D2", subj) + doubts_html(f"stmt:{a_}", f"stmt:{b_}", form=False) + hint_box(f"pair:{tid}", ("D2",))
                + form + undo_ + guide_values("D2")
                + side(ra, "진술 가(근거 가가 말하는 것)") + side(rb, "진술 나(근거 나가 말하는 것)") + back)
        return page(RN("D2"), body, "todo")
    if kind == "clash" and num(tid) is not None:
        c_ = st.one("SELECT * FROM clash WHERE id = ?", int(tid))
        if c_ is None:
            return None
        ra = st.one("SELECT * FROM stmt WHERE id = ?", c_["a"])
        if ra is None:
            return None
        subj = (f"{nlink(ra['s'])} <b>{E(REL_KO.get(ra['rel'], ra['rel']))}</b> {nlink(ra['o'])} · 알린 이 {E(c_['by'] or '')} {E(c_['at'] or '')}"
                f" · 지금 {badge(c_['state'], 'b-wait' if c_['state'] == CLASH.OPEN else 'b-ok')}")
        memo_box = f"<div class='doubt'>{E(c_['memo'] or '')}{quotes_tr(c_['memo'] or '')}</div>"
        evs = st.q("SELECT * FROM stmt_ev WHERE stmt = ? AND kind = '근거' ORDER BY src, passage", c_["a"])
        rel_ko = REL_KO.get(ra["rel"], ra["rel"])
        s_pl, o_pl = node_nh(ra["s"])[0], node_nh(ra["o"])[0]
        on_ = st.one("SELECT name, hanja, alt FROM node WHERE id = ?", ra["o"])
        o_words = sorted({w.strip() for w in ([on_["name"], on_["hanja"], *(loads(on_["alt"], []) or [])] if on_ else []) + [node_nh(ra["o"])[1]]
                          if isinstance(w, str) and len(w.strip()) >= 2}, key=lambda w: (-len(w), w))

        def ev_val(src_, pas_):
            return json.dumps([src_, pas_ or ""], ensure_ascii=False)

        def ev_lab(x):
            return x["passage"] or x["src"]

        def same_mark(qt):
            w_ = next((w for w in o_words if w in (qt or "")), "")
            return " " + badge(f"인용에 {w_}: 이 줄과 같은 말", "b-same") if w_ else ""

        radios = "".join(
            f"<label style='color:inherit;font-size:14px'><input type='radio' name='ev' value='{E(ev_val(x['src'], x['passage']))}' required> "
            f"<span class='mono'>{E(x['src'])}</span> {E((x['passage'] or '').split(':')[-1])}{'면' if x['passage'] else ''} "
            f"「{E((x['quote'] or '')[:60])}」{same_mark(x['quote'])}{tr_line(x['passage'], x['quote']) if x['passage'] and x['quote'] else ''}</label>"
            for x in evs if RIGHTS.usable(st, x["src"]))
        same_rows = acts.clash_same_lines(st.q, ra)
        same_m: dict = {}
        for r_ in same_rows:
            same_m.setdefault(r_["o"], {"id": r_["id"], "name": node_nh(r_["o"])[0],
                                        "has": [ev_val(y["src"], y["passage"]) for y in
                                                st.q("SELECT src, passage FROM stmt_ev WHERE stmt = ? AND kind = '근거'", r_["id"])]})
        same_html = ("<p class='small' style='margin:8px 0 2px'>이미 있는 줄(이 가운데 하나를 고르면 새 줄을 세우지 않고 그 줄로 근거를 옮깁니다):</p>"
                     "<ul class='small' style='margin:0 0 4px 18px;padding:0'>"
                     + "".join(f"<li>{E(node_name(o_))} <span class='mono'>{E(o_)}</span>, "
                               f"<a href='{U('/d/C1/stmt:' + str(m_['id']))}' target='_blank'>진술 {m_['id']}</a> "
                               f"<button type='button' class='sm' data-o='{E(o_)}'>2번 칸에 넣기</button></li>"
                               for o_, m_ in same_m.items())
                     + "</ul>") if same_m else ""
        pv_data = json.dumps({"a": ra["id"], "s": s_pl, "rel": rel_ko, "o": o_pl, "o0": ra["o"],
                              "ev": [[ev_val(x["src"], x["passage"]), ev_lab(x)] for x in evs], "same": same_m},
                             ensure_ascii=False).replace("</", "<\\/")
        pv_js = ("<script>(function(){var f=document.getElementById('csf'),pv=document.getElementById('csprev');if(!f||!pv)return;"
                 "var D=" + pv_data + ",ni=f.querySelector('input[name=node]');"
                 "function nm(v){if(D.same[v])return D.same[v].name;var os=document.querySelectorAll('#nodes-split option');"
                 "for(var i=0;i<os.length;i++){if(os[i].value===v){var t=os[i].textContent,k=t.lastIndexOf(' ');return k>0?t.slice(0,k):t.trim();}}return '';}"
                 "function add(t){var d=document.createElement('div');d.textContent=t;pv.appendChild(d);}"
                 "function up(){var r=f.querySelector('input[name=ev]:checked'),v=ni.value.trim();pv.textContent='';"
                 "if(!r||!v){add('근거와 대상을 고르면 저장 뒤 모습이 여기에 보입니다.');return;}"
                 "if(v===D.o0){add('같은 대상이면 어긋남이 아닙니다. 2번 칸에는 '+D.o+' 말고 그 근거가 말하는 다른 대상을 고릅니다.');return;}"
                 "var n=nm(v);if(!n){add('2번 칸의 '+v+'은(는) 노드 목록에 없습니다. 이름을 쳐서 뜨는 노드를 고릅니다.');return;}"
                 "var lab='',rest=[];D.ev.forEach(function(x){if(x[0]===r.value)lab=x[1];else rest.push(x[1]);});"
                 "var m=D.same[v],h=D.s+' '+D.rel+' ';add('저장하면:');"
                 "add('진술 '+D.a+' '+h+D.o+'(남는 근거 '+(rest.join(', ')||'없음')+')');"
                 "add(m?'진술 '+m.id+' '+h+n+'(옮겨 갈 근거 '+lab+', 이미 있는 줄'+(m.has.indexOf(r.value)>=0?', 같은 근거가 이미 붙어 있어 하나로 둠':'')+')'"
                 ":'새 진술 '+h+n+'(옮겨 갈 근거 '+lab+', 새 줄)');}"
                 "f.querySelectorAll('button[data-o]').forEach(function(b){b.addEventListener('click',function(){ni.value=b.getAttribute('data-o');up();});});"
                 "f.addEventListener('change',up);f.addEventListener('input',up);up();})();</script>")
        split_ = (f"<div class='card'><h3 style='margin-top:0'>{CLASH.DIFF}</h3>"
                  f"<p>지금 줄: <b>{E(node_name(ra['s']))} {E(rel_ko)} {E(node_name(ra['o']))}</b>. 이 줄에 근거가 {len(evs)}개 붙어 있습니다. "
                  f"{E(josa(o_pl, '이/가'))} 아닌 다른 것을 말하는 근거를 이 줄에서 떼어, 그 근거가 말하는 대상으로 줄을 따로 둡니다. "
                  f"주어 {E(josa(s_pl, '과/와'))} 관계 {E(josa(rel_ko, '은/는'))} 그대로이고 대상만 바뀝니다. 두 줄 다 남깁니다.</p>"
                  f"<form method='post' action='{U('/act')}' id='csf'>"
                  f"{hidden('clash_split', nxt_after)}<input type='hidden' name='clash' value='{c_['id']}'>"
                  f"<label>1. 이 줄에서 떼어 낼 근거({E(josa(o_pl, '이/가'))} 아닌 것을 말하는 근거)</label>{radios}"
                  f"<label>2. 뗀 근거가 {E(o_pl)} 대신 말하는 대상 <span class='small'>이름이나 한자를 치면 노드가 뜹니다. 고르면 번호가 들어갑니다</span></label>"
                  f"<input type='text' name='node' list='nodes-split' placeholder='이름이나 한자, 또는 노드 번호' autocomplete='off' required>{node_datalist('nodes-split')}"
                  f"{same_html}"
                  f"<p class='small'>뜨지 않으면 <a href='{U('/n')}' target='_blank'>노드 목록</a>에서 찾아 번호를 적습니다.</p>"
                  f"<div class='xprog' id='csprev' aria-live='polite'>근거와 대상을 고르면 저장 뒤 모습이 여기에 보입니다.</div>"
                  f"<label>메모</label>{gold_memo()}<input type='text' name='memo'><button class='warn'>떼어 내어 줄을 따로 둠(두 줄 다 남김)</button></form>{pv_js}</div>")
        close_ = (f"<div class='card'><h3 style='margin-top:0'>{CLASH.SAME}</h3>"
                  + (f"<p class='small'>근거를 떼지 않고 이 줄과 근거 {len(evs)}개를 그대로 둡니다.</p>" if c_["state"] != CLASH.DIFF else "")
                  + f"<form method='post' action='{U('/act')}'>"
                  f"{hidden('clash_close', nxt_after)}<input type='hidden' name='clash' value='{c_['id']}'>"
                  f"<label>까닭</label>{gold_memo()}<input type='text' name='memo'><button>{CLASH.SAME}</button></form></div>")
        if c_["state"] != CLASH.OPEN:
            res = f"<p>정함: {E(c_['state'])}</p>"
            if c_["b"]:
                cut_ = next((a_["뗀 근거"] for a_ in (loads(d_["after"], {}) or {} for d_ in st.q(
                    "SELECT after FROM decision WHERE row = 'D2' AND target = ? ORDER BY id DESC", f"clash:{c_['id']}"))
                    if isinstance(a_, dict) and isinstance(a_.get("뗀 근거"), dict)), None)
                cut_l = (cut_.get("면") or cut_.get("키") or "") if cut_ else ""

                def line_of(sid_, extra_=""):
                    r_ = st.one("SELECT s, rel, o FROM stmt WHERE id = ?", sid_)
                    nm_ = f" {E(node_name(r_['s']))} {E(REL_KO.get(r_['rel'], r_['rel']))} {E(node_name(r_['o']))}" if r_ else ""
                    return f"진술 <a href='{U(f'/d/C1/stmt:{sid_}')}'>{sid_}</a>{nm_}{extra_}"

                res = (f"<p>정함: {E(c_['state'])}. {line_of(c_['a'])} / "
                       f"{line_of(c_['b'], f'(뗀 근거 {E(cut_l)})' if cut_l else '')}</p>")
                if c_["state"] == CLASH.DIFF and c_["a"] in paired_of():
                    res += f"<p>{badge(CLASH.PAIRED, 'b-var')}</p>"
            forms = (res + "<h3>다른 값으로 다시 고르기</h3>"
                     + (f"<p class='small'>어긋나지 않음으로 고르면 따로 세운 진술을 되돌리고(뗀 근거는 본 줄로, 받은 줄에 나누기 전부터 있던 같은 근거는 남김) 닫습니다.</p>{close_}"
                        if c_["state"] == CLASH.DIFF else split_)
                     + undo_box("clash_reopen", {"clash": c_["id"]}, "되돌리기(열림으로)",
                                f"정한 값 {E(c_['state'])}을(를) 거두어 할 일의 {E(RN('D2'))}에 다시 둡니다"
                                + (". 따로 세운 진술은 되돌립니다(뗀 근거는 본 줄로, 받은 줄에 나누기 전부터 있던 같은 근거는 남김)" if c_["b"] else "") + ".", nxt_after))
        else:
            forms = f"<div class='two'>{split_}{close_}</div>"
        body = (ask_box("D2", subj) + memo_box + (hint_box(f"clash:{tid}", ("D2",)) if c_["state"] == CLASH.OPEN else "")
                + forms + guide_values("D2")
                + f"<h3>근거</h3>{passages_of_stmt(c_['a'])}" + back)
        return page(RN("D2"), body, "todo")
    if kind == "doubt" and num(tid) is not None:
        d = st.one("SELECT * FROM doubt WHERE id = ?", int(tid))
        if d is None:
            return None
        tk_ko, tname, tlink, tmore = doubt_target(d["target"], v, d["text"] or "")
        subj = (f"의심을 남긴 이: {E(d['by'] or '')}({E((d['at'] or '')[:10])}). 걸린 {E(tk_ko)}: "
                + (f"<a href='{U(tlink)}'>{E(tname)} 고치러 가기 →</a>" if tlink else f"<b>{E(tname)}</b>")
                + f" <span class='mono small'>{E(d['target'])}</span>" + "".join(f" <a href='{U(h_)}'>{E(t_)}</a>" for h_, t_ in tmore))
        free = (f"<form method='post' action='{U('/act')}'>{hidden('doubt_resolve', nxt_after)}<input type='hidden' name='doubt' value='{d['id']}'>"
                f"<label>어떻게 풀었나(무엇을 고쳤는지, 또는 그대로 두는 까닭)</label>{gold_memo()}<textarea name='answer'></textarea>"
                f"<button class='pri'>적은 대로 풂(이 의심을 닫음)</button></form>")
        left_ = d["state"] == acts.DOUBT_LEFT
        leave = (f"<form method='post' action='{U('/act')}'>{hidden('doubt_leave', nxt_after)}<input type='hidden' name='doubt' value='{d['id']}'>"
                 f"<label>전문가 검수로 남기는 까닭(꼭 적습니다. 무엇을 가릴 수 없는지, 무엇을 보아야 하는지)</label>{expert_memo(d['target'])}"
                 f"<textarea name='why' required>{E(d['answer'] or '') if left_ else ''}</textarea>"
                 f"<p class='small'>할 일에서는 끝낸 것이 되고, 걸린 {E(tk_ko)}의 화면과 골든 셋에 '{EXPERT_LAB}' 라벨과 까닭이 남습니다. "
                 f"승인과 최종본을 막지 않고, 되돌리기로 다시 열 수 있습니다.</p>"
                 f"<button>{'고친 까닭으로 저장' if left_ else '전문가 검수로 남김'}</button></form>")
        leave_card = f"<div class='card' id='leave'><h3 style='margin-top:0'>지금 자료로 가릴 수 없으면: 전문가 검수로 남김</h3>{leave}</div>"
        ids = doubt_nodes(d) if d["state"] == "열림" else []
        if len(ids) >= 2:
            radios = "".join(f"<label class='inl'><input type='radio' name='keep' value='{E(x)}' required> {nchip(x)} <span class='mono small'>{E(x)}</span></label>" for x in ids)
            checks = "".join(f"<label class='inl'><input type='checkbox' name='m_{E(x)}' value='1' data-id='{E(x)}'> {nchip(x)} <span class='mono small'>{E(x)}</span></label>" for x in ids)
            js = ("<script>(function(){var f=document.getElementById('dm-form');if(!f)return;"
                  "f.querySelectorAll('input[name=keep]').forEach(function(r){r.addEventListener('change',function(){"
                  "f.querySelectorAll('input[type=checkbox]').forEach(function(c){var me=c.getAttribute('data-id')===r.value;c.checked=!me;c.disabled=me;});});});})();</script>")
            cmp_ = (f"<h3>노드 나란히</h3><div class='ncmp'>{''.join(node_card(x) for x in ids)}</div>"
                    f"<p class='small'>둘 가운데 하나를 누르면 이 의심이 닫히고 할 일 표로 돌아갑니다.</p>"
                    f"<div class='two'><div class='card'><h3 style='margin-top:0'>같은 대상이면: 합침</h3>"
                    f"<form method='post' action='{U('/act')}' id='dm-form'>{hidden('doubt_merge', nxt_after, *(f'node:{x}' for x in ids))}<input type='hidden' name='doubt' value='{d['id']}'>"
                    f"<label>남길 노드</label><div>{radios}</div><label>그리로 합칠 노드 <span class='small'>(남길 노드를 고르면 나머지가 저절로 표시됩니다. 다시 누르면 표시가 풀립니다)</span></label><div>{checks}</div>"
                    f"<label>메모</label>{gold_memo(merge=True)}<input type='text' name='memo'>"
                    f"<div class='btns'><button class='pri' onclick=\"return confirm('고른 노드를 남길 노드로 합칩니다. 합친 노드의 진술과 원문 언급이 남길 노드로 옮겨 갑니다. 노드 화면에서 되돌릴 수 있습니다.')\">고른 노드를 남길 노드에 합침</button></div></form>{js}</div>"
                    f"<div class='card'><h3 style='margin-top:0'>다른 대상이면: 따로 둠</h3>"
                    f"<form method='post' action='{U('/act')}'>{hidden('doubt_apart', nxt_after)}<input type='hidden' name='doubt' value='{d['id']}'>"
                    f"<input type='hidden' name='ids' value='{E(','.join(ids))}'>"
                    f"<label>따로 두는 까닭(무엇이 다른지)</label>{gold_memo()}<input type='text' name='memo' required>"
                    f"<div class='btns'><button>따로 둠(다른 대상)</button></div></form></div></div>"
                    f"{leave_card}<details><summary>합치지도 따로 두지도 않았으면(이름만 고친 경우 등)</summary>{free}</details>")
        else:
            cmp_ = free + leave_card
        hrow = "B2" if len(ids) >= 2 or (row == "B2" and d["state"] != "열림") else "의심"
        if d["state"] == "풂":
            ans_ = d["answer"] or ""
            m_ = acts.RE_MERGED.match(ans_)
            redo_ = ("<p class='small'>합침이나 따로 둠을 바꾸려면 되돌린 뒤 다시 고릅니다.</p>" if ans_.startswith(("합침", "따로 둠")) else
                     f"<form method='post' action='{U('/act')}'>{hidden('doubt_resolve', nxt_after)}<input type='hidden' name='doubt' value='{d['id']}'>"
                     f"<label>답 고치기(고쳐 저장해도 푼 채로 남음)</label>{gold_memo()}<textarea name='answer'>{E(ans_)}</textarea>"
                     f"<button class='pri'>고친 답으로 저장</button></form>")
            if not ans_.startswith(("합침: ", "따로 둠: ")):
                redo_ += f"<details><summary>풀지 않고 전문가 검수로 남기는 것으로 바꾸기</summary>{leave}</details>"
            cmp_ = (f"<p>풂: {E(ans_)} ({E(d['answered_by'] or '')})</p>" + redo_
                    + undo_box("doubt_reopen", {"doubt": d["id"]}, "되돌리기(열림으로)",
                               "이 의심을 다시 열어 할 일에 둡니다"
                               + (f". 먼저 {E(m_.group(1))}을(를) {E(m_.group(2))}에 합친 것을 되돌립니다(옮겨 간 진술과 원문 언급이 돌아옴)" if m_ else "")
                               + ".", nxt_after))
        elif left_ and (d["key"] or "").startswith(acts.SECOND_KEY):
            cmp_ = (f"<p>{badge(EXPERT_LAB, 'b-doubt')} <span style='white-space:pre-wrap'>{E(d['answer'] or '')}</span> ({E(d['answered_by'] or '')})</p>"
                    f"<p>2차 판정에서 고른 것입니다. 사유를 고치거나 되돌리는 것은 <a href='{U(second_ui().href(d['target']))}'>2차 판정 화면</a>에서 합니다.</p>")
        elif left_:
            cmp_ = (f"<p>{badge(EXPERT_LAB, 'b-doubt')} 전문가 검수로 남김: <span style='white-space:pre-wrap'>{E(d['answer'] or '')}</span> ({E(d['answered_by'] or '')})</p>"
                    f"<details><summary>까닭 고치기(고쳐 저장해도 남긴 채로 남음)</summary>{leave}</details>"
                    f"<details><summary>이제 풀렸으면: 풂으로 바꾸기</summary>{free}</details>"
                    + undo_box("doubt_reopen", {"doubt": d["id"]}, "되돌리기(열림으로)", "이 의심을 다시 열어 할 일에 둡니다. 걸린 것의 라벨도 빠집니다.", nxt_after))
        else:
            cmp_ = hint_box(f"doubt:{tid}", (hrow, row, "의심", "B2")) + cmp_
        body = (ask_box(hrow, subj) + f"<div class='doubt'>{E(d['text'])}{quotes_tr(d['text'])}</div>"
                + target_facts(d["target"], v, d["text"] or "") + cmp_ + guide_values(hrow) + back)
        return page(ROWS[hrow][0] if hrow == "B2" else "의심", body, "todo")
    return None


SPARQL_EX = [
    ("골든 셋 씬의 장면칸", "SELECT ?scene ?cell ?state WHERE { ?scene tric:cell ?c . ?c tric:cellName ?cell ; tric:cellLabel ?state . } ORDER BY ?scene ?cell"),
    ("등급별 진술 수", "SELECT ?grade (COUNT(?st) AS ?n) WHERE { ?st tric:evidenceGrade ?grade . } GROUP BY ?grade ORDER BY ?grade"),
]


RUNQ_JS = ("<script>function runq(){var b=new URLSearchParams(),o=document.getElementById('sr');"
           "b.set('query',document.getElementById('sq').value);b.set('csrf',RQ.csrf);o.textContent='묻는 중입니다';"
           "function t(x){return String(x).replace(/[&<>]/g,function(c){return {'&':'&amp;','<':'&lt;','>':'&gt;'}[c];});}"
           "fetch(RQ.url,{method:'POST',body:b}).then(function(r){return r.json();}).then(function(d){"
           "if(d.error){o.textContent=d.error;return;}"
           "if(d.type==='ask'){o.textContent=d.boolean?'참':'거짓';return;}"
           "var cut=d.truncated?', 한도에서 잘림':'';"
           "if(d.type==='graph'){o.innerHTML='<pre class=mono style=\"white-space:pre-wrap\">'+t(d.turtle)+'</pre><p class=small>'+d.triples+'트리플'+cut+'</p>';return;}"
           "var h='<table><tr>'+d.vars.map(function(v){return '<th>'+t(v)+'</th>';}).join('')+'</tr>';"
           "d.rows.forEach(function(r){h+='<tr>'+d.vars.map(function(v,i){var x=r[i];return '<td>'+(x?t(x.short||x.value):'')+'</td>';}).join('')+'</tr>';});"
           "o.innerHTML=h+'</table><p class=small>'+d.rows.length+'줄'+cut+'</p>';"
           "}).catch(function(){o.textContent='질의를 보내지 못했습니다. 화면을 새로 고친 뒤 다시 해 주세요';});}</script>")


def csv_rows(p: Path) -> int:
    try:
        with p.open(encoding="utf-8-sig", newline="") as f:
            return max(sum(1 for _ in csv.reader(f)) - 1, 0)
    except OSError:
        return 0


def notice_html(v: dict) -> str:
    st = app().st
    noq = [e["_stmt"] for e in v["edges"] if e.get("_noquote") and e.get("_stmt") is not None]
    left = st.q("SELECT id, answer FROM doubt WHERE state = ? ORDER BY id", acts.DOUBT_LEFT)
    li = [f"<li>원문 인용이 없는 근거를 든 진술 {len(noq)}개: " + ", ".join(f"<a href='{U(f'/d/C1/stmt:{n}')}'>진술 {n}</a>" for n in noq[:40])
          + "</li>"] if noq else []
    li += [f"<li>전문가 검수로 남긴 의심 {len(left)}개: " + ", ".join(
        f"<a href='{U('/d/의심/doubt:' + str(r['id']))}' title='{E(r['answer'] or '')}'>의심 {r['id']}</a>" for r in left[:60]) + "</li>"] if left else []
    return f"<div class='card' id='notices'><b>점검 알림</b> <span class='small'>(승인과 내려받기를 막지 않음)</span><ul class='tight'>{''.join(li)}</ul></div>" if li else ""


def view_kg() -> bytes:
    a = app()
    v = build(a.st)
    rep = v["report"]
    n_nodes = len([n for n in v["nodes"].values() if n.get("class") not in ("Scene", "Work")])
    from collections import Counter
    g = Counter(e.get("근거_등급", "") for e in v["edges"])
    grades = " · ".join(f"{k or '없음'} {n}" for k, n in sorted(g.items()))
    srows = "".join(f"<tr><td>{E(node_name(sid))}{weave_ui().seat_badge(v, sid)}</td><td>{appr_badge(r['승인'])}</td><td>{r['부품']['노드']} / {r['부품']['관계']}</td>"
                    f"<td class='small'>{E(' / '.join(golden.unmet(r))) or '모두 채움'}</td></tr>" for sid, r in sorted(rep["scenes"].items()))
    files = []
    for name, what, sub in (("tric-kg-golden.zip", "골든 셋: 서로 다른 두 사람이 승인한 씬에서 사람이 정한 것만(판정, 이은 근거와 인용, 메모)과 그것을 읽는 온톨로지(ontology.ttl), 한눈에 보는 그림(시각화.html)", "golden"),
                            ("tric-kg-interim.zip", "중간본: 사람이 판정을 마친 줄만, 골든 셋 채택 전이라 골든 셋이 아님", "interim")):
        p = OUT / name
        if p.is_file():
            cnt = (f"승인된 씬 {csv_rows(OUT / sub / '씬.csv')}, 줄 {csv_rows(OUT / sub / '관계.csv')}" if sub == "golden"
                   else f"사람이 판정을 마친 줄 {csv_rows(OUT / sub / '관계.csv')}")
            files.append(f"<li><a href='{U('/download/' + name)}'>{E(name)}</a> {E(what)} <span class='small'>{E(cnt)} · {p.stat().st_size:,}바이트 · "
                         f"{time.strftime('%m-%d %H:%M', time.localtime(p.stat().st_mtime))}</span></li>")
    for name, what in (("tric-kg.zip", "꾸러미(전체 + 골든 셋)"), ("kg.ttl", "RDF(Turtle)"), ("nodes.csv", "노드"), ("edges.csv", "관계"),
                       ("sources.csv", "근거목록(쓰인 것)"), ("scene_cells.csv", "씬마다 장면칸")):
        p = OUT / name
        if p.is_file():
            files.append(f"<li><a href='{U('/download/' + name)}'>{E(name)}</a> {E(what)} <span class='small'>{p.stat().st_size:,}바이트 · "
                         f"{time.strftime('%m-%d %H:%M', time.localtime(p.stat().st_mtime))}</span></li>")
    exp = a.exporter
    ex_state = ""
    if exp:
        ex_state = f"<p class='small'>그래프 파일: {'갱신 중' if exp.dirty() else '최신'}{(' · 마지막 ' + E(exp.last_at)) if exp.last_at else ''}{(' · 오류 ' + E(exp.last_error)) if exp.last_error else ''}</p>"
    qtext = q("query") or SPARQL_EX[0][1]
    exs = "".join(f"<a class='badge' href='{U('/kg?query=' + urllib.parse.quote(x))}'>{E(t)}</a> " for t, x in SPARQL_EX)
    body = (f"<h1>결과</h1><div class='card'>노드 {n_nodes} · 진술 {len(v['edges'])} · 근거 등급: {E(grades)}{ex_state}</div>{second_ui().kg_line(v)}{notice_html(v)}"
            f"<h2>씬과 골든 셋</h2><table><tr><th>씬</th><th>승인</th><th>노드 / 관계</th><th>못 채운 조건</th></tr>{srows}</table>"
            f"<h2>내려받기</h2><ul>{''.join(files) or '<li>아직 없음</li>'}</ul>"
            f"<h2>SPARQL</h2><p>{exs}</p><textarea id='sq' style='min-height:120px' class='mono'>{E(qtext)}</textarea>"
            f"<div class='btns'><button class='pri' onclick='runq()'>질의</button></div><div id='sr'></div>"
            f"<script>var RQ={{url:'{U('/api/sparql')}',csrf:'{E(csrf())}'}};</script>" + RUNQ_JS)
    return page("결과", body, "kg")


def view_sources() -> bytes:
    st = app().st
    qq = q("q")
    db = q("db")
    rows = []
    if qq:
        args = [f"%{qq}%"]
        w = "(title LIKE ? OR key LIKE ?)"
        args.append(f"%{qq}%")
        if db:
            w += " AND db = ?"
            args.append(db)
        exd = sorted(RIGHTS.excluded(st))
        if exd:
            w += f" AND db NOT IN ({','.join('?' * len(exd))})"
            args += exd
        rows = st.q(f"SELECT * FROM source WHERE {w} ORDER BY db, LENGTH(title) LIMIT 100", *args)
    dbs = st.q("SELECT d.*, (SELECT COUNT(*) FROM source s WHERE s.db = d.db) n FROM dbinfo d ORDER BY db")
    opts = "".join(f"<option value='{E(d['db'])}' {'selected' if d['db'] == db else ''}>{E(d['title'] or d['db'])}</option>" for d in dbs)
    trs = "".join(f"<tr><td class='mono'>{E(r['key'])} <button type='button' class='sm' data-k='{E(r['key'])}'>키 복사</button></td>"
                  f"<td>{E(r['title'])}</td><td>{E(level_text(r['level'], r['extra']))}</td><td>{E(r['period'] or '')}</td>"
                  f"<td>{('<a href=' + chr(39) + H(r['url']) + chr(39) + ' target=_blank rel=noopener>열기</a>') if r['url'] else ''}</td></tr>" for r in rows)
    dtab = "".join(f"<tr><td>{E(d['title'] or d['db'])}</td><td class='mono'>{E(d['db'])}</td><td>{d['n']:,}</td><td>{E(d['license'] or '')}</td>"
                   f"<td>{E(d['rights'] or '')}{'' if d['rights'] else ' ' + badge('아직 정하지 않음', 'b-wait')}</td>"
                   f"<td><a href='{U('/d/A1/db:' + d['db'])}'>{'바꾸기' if d['rights'] else '정하기'}</a></td></tr>" for d in dbs)
    copy_js = ("<script>document.querySelectorAll('button[data-k]').forEach(function(b){b.addEventListener('click',function(){"
               "var k=b.getAttribute('data-k');function ok(){b.textContent='복사함';setTimeout(function(){b.textContent='키 복사';},1500);}"
               "if(navigator.clipboard){navigator.clipboard.writeText(k).then(ok,function(){window.prompt('키를 복사하세요',k);});}"
               "else{window.prompt('키를 복사하세요',k);}});});</script>")
    res = ""
    if qq:
        res = ((f"<table><tr><th>키</th><th>이름</th><th>자료의 종류(자료 종류)</th><th>시기</th><th></th></tr>{trs}</table>"
                + ("<p class='small'>앞 100건만 보입니다. 더 좁히려면 찾을 말을 길게 쓰거나 DB를 고릅니다.</p>" if len(rows) >= 100 else "")
                + copy_js) if rows else "<p class='small'>찾은 자료가 없습니다. 한자나 다른 이름, 키의 일부로도 찾아보세요.</p>")
    body = (f"<h1>근거목록 찾기</h1><p class='lead'>근거로 쓸 수 있는 자료(사전 항목, 의궤 기사, 해제)의 목록입니다. 제안 노드에 근거를 붙이거나 "
            f"진술에 근거를 더할 때, 여기서 자료를 찾아 '키 복사'를 누른 뒤 그 화면의 키 칸에 붙여 넣습니다. "
            f"키는 'DB 약칭:레코드 번호' 꼴입니다(예: 장서각센터:JSK_WA_K00000_004_004). "
            f"의궤 기사는 한자 이름(예: 親祭儀)이나 키 끝(예: 005_001)으로 찾습니다.</p>"
            f"<form method='get' action='{U('/sources')}' class='card'><label>찾을 말(한글 이름, 한자, 키의 일부. 예: 한글 이름, 漢字, K00000)</label>"
            f"<input type='text' name='q' value='{E(qq)}'>"
            f"<label>DB</label><select name='db'><option value=''>모두</option>{opts}</select><button>찾기</button></form>"
            + ("<p class='small'>이용 조건이 제외인 DB의 자료는 찾기에 나오지 않습니다.</p>" if RIGHTS.excluded(st) else "")
            + res
            + f"<h2>DB마다의 이용 조건</h2><p class='small'>DB의 자료를 우리가 어떻게 써도 되는지입니다(수집, 링크만, 제외). '바꾸기'로 다시 정할 수 있습니다.</p>"
            f"<table><tr><th>DB</th><th>약칭</th><th>자료 수</th><th>라이선스</th><th>이용 조건</th><th></th></tr>{dtab}</table>")
    return page("근거목록", body, "sources")


def view_papers() -> bytes:
    st = app().st
    rows = st.q("SELECT * FROM paper ORDER BY id")
    folder = st.meta("paper_folder")
    cards = ""
    for r in rows:
        who = ", ".join(x for x in (r["author"] or "", r["year"] or "") if x)
        where = ", ".join(x for x in (r["venue"] or "", r["pages"] or "") if x)
        cards += (f"<div class='paper' id='{E(paper_anchor(r['id']))}'><h3>{E(r['title'] or r['id'])}</h3>"
                  f"<div class='small'>{E(who)}{'. ' + E(where) if where else ''} <span class='mono'>{E(r['id'])}</span></div>"
                  + (f"<p class='gist'>{E(r['gist'])}</p>" if r["gist"] else "")
                  + (f"<div class='small'><a href='{H(r['url'])}' target='_blank' rel='noopener'>원문 열기</a></div>" if r["url"] else "")
                  + "</div>")
    body = (f"<h1>참고 논문</h1><p class='lead'>판정에 참고할 수 있는 논문의 색인입니다. 논문은 연구자의 해석이라 근거가 아닙니다. "
            f"값을 정하는 근거는 원문과 사전에서 찾습니다. 결정 화면의 '힌트 2 보기'가 이 가운데 그 판정에 닿는 논문과 쪽을 알려 줍니다.</p>"
            + (f"<p><a href='{H(folder)}' target='_blank' rel='noopener'>논문 PDF 폴더 열기</a> "
               f"<span class='small'>(팀 공유 폴더)</span></p>" if folder else "")
            + (f"<p class='small'>논문 {len(rows)}편</p>{cards}" if rows else "<p class='small'>아직 실린 논문이 없습니다.</p>"))
    return page("참고 논문", body, "papers")


def view_admin() -> bytes:
    st = app().st
    bs = st.q("SELECT * FROM batch ORDER BY at DESC")
    btab = "".join(f"<tr><td class='mono'>{E(b['id'])}</td><td>{E(b['at'])}</td><td>{E(b['by'])}</td><td>{E(b['file'] or '')}</td>"
                   f"<td class='small'>{E(', '.join(f'{k} {v}' for k, v in (loads(b['counts'], {}) or {}).items() if v))}</td></tr>" for b in bs)
    tgt = q("t")
    ds = st.q("SELECT * FROM decision " + ("WHERE target = ? " if tgt else "") + "ORDER BY id DESC LIMIT 200", *((tgt,) if tgt else ()))
    dtab = "".join(f"<tr><td class='small'>{E(d['at'])}</td><td>{E(d['by'])}</td><td>{E(d['row'])}</td>"
                   f"<td><a href='{U('/admin?t=' + urllib.parse.quote(d['target']))}'>{E(d['target'])}</a></td><td>{E(CRIT.said(d['what'], d['target'] or ''))}</td>"
                   f"<td class='small'>{E((d['memo'] or '')[:120])}</td></tr>" for d in ds)
    ar = st.q("SELECT id, what, name, LENGTH(data) n, CASE WHEN json_valid(data) THEN (CASE json_type(data) WHEN 'array' "
              "THEN json_array_length(data) END) END k FROM archive ORDER BY what, name")
    atab = "".join(f"<tr><td>{E(r['what'])}</td><td><a href='{U('/admin/archive/' + str(r['id']))}'>{E(r['name'])}</a></td>"
                   f"<td>{'' if r['k'] is None else format(r['k'], ',')}</td><td>{r['n']:,}</td></tr>" for r in ar)
    fbs = st.q("SELECT * FROM feedback ORDER BY id DESC LIMIT 100")
    ftab = "".join(f"<tr><td>{f['id']}</td><td class='small'>{E(f['at'])}</td><td>{E(f['by'])}</td><td class='small'>{E(f['page'])}</td>"
                   f"<td>{E(f['text'])}</td></tr>" for f in fbs)
    body = (f"<h1>관리</h1><p class='lead'><a href='{U('/sources')}'>근거목록과 이용 조건</a></p>"
            f"<h2>올림 묶음</h2><p class='small'>에이전트가 앞에서 지어 넣은 것입니다. 다시 넣어도 사람이 정한 것은 덮지 않습니다.</p>"
            f"<table><tr><th>번호</th><th>때</th><th>넣은 이</th><th>파일</th><th>수</th></tr>{btab}</table>"
            f"<h2>결정 기록 {('(' + E(tgt) + ')') if tgt else ''}</h2><table><tr><th>때</th><th>누가</th><th>행</th><th>대상</th><th>무엇</th><th>메모</th></tr>{dtab}</table>"
            f"<h2>건의</h2><table><tr><th>번호</th><th>때</th><th>누가</th><th>화면</th><th>글</th></tr>{ftab}</table>"
            f"<h2>보관(읽기만)</h2><p class='small'>옛 사이트(v0.13.0)의 자료와, 웹에서 걷어낸 지식그래프(무엇이 '걷어냄', 이름은 보관 이름/표)입니다. "
            f"고칠 수 없고 읽기만 합니다.</p><table><tr><th>무엇</th><th>이름</th><th>줄 수</th><th>크기</th></tr>{atab}</table>")
    return page("관리", body, "admin")


def view_archive(aid: str) -> bytes | None:
    r = app().st.one("SELECT * FROM archive WHERE id = ?", num(aid)) if num(aid) is not None else None
    if r is None:
        return None
    data = loads(r["data"], None)
    body = (f"<h1>보관: {E(r['what'])} · {E(r['name'])}</h1><p><a href='{U('/admin')}'>관리로</a></p>"
            f"<pre class='mono' style='white-space:pre-wrap;background:#fff;padding:10px;border:1px solid #ddd'>"
            f"{E(json.dumps(data, ensure_ascii=False, indent=1)[:400000])}</pre>")
    return page("보관", body, "admin")


def view_help() -> bytes:
    p = ROOT / "server" / "사용법-새웹.md"
    text = p.read_text(encoding="utf-8") if p.is_file() else "# 사용법\n\n준비 중입니다."
    return page("도움말", md.render(text, link=lambda x: url(x) if x.startswith("/") else x), "help")


OUT_MSG = "로그인이 끝나 저장하지 않았습니다"


def view_login(msg: str = "", nxt: str | None = None) -> bytes:
    nxt = safe_next(q("next", "/") if nxt is None else nxt)
    if not msg and q("out") == "1":
        msg = OUT_MSG + ". 들어가면 적던 화면으로 돌아갑니다"
    body = (f"<div class='card' style='max-width:460px;margin:60px auto'><h1>들어가기</h1>"
            f"<p class='small'>옛 사이트와 같은 접근 키로 들어갑니다.</p>{('<p class=' + chr(39) + 'flash f-err' + chr(39) + '>' + E(msg) + '</p>') if msg else ''}"
            f"<form method='post' action='{U('/login')}'><label>접근 키</label><input type='password' name='key' autocomplete='current-password' "
            f"style='width:100%;padding:6px'><input type='hidden' name='next' value='{E(nxt)}'>"
            f"<div class='btns'><button class='pri'>들어가기</button></div></form></div>")
    html_ = (f"<!doctype html><html lang='ko'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
             f"<title>들어가기 · {E(app().title)}</title><style>{CSS}</style></head><body><main>{body}</main></body></html>")
    return html_.encode("utf-8")


def do_act(f: dict) -> str:
    act = f.get("act", "")
    if act == "second_save":
        out = second_ui().do_save(f)
    elif act == "second_undo":
        out = second_ui().do_undo(f)
    else:
        with app().st.atomic():
            out, info = SECOND.rejudge(app().st, act, f, me(), lambda keep: _do_act(f, keep))
        more = second_ui().rejudge_msg(info)
        if info.get("재판정") and not re.match(r"/n/|/second$", urllib.parse.urlsplit(out).path):
            out = _with("/todo?row=" + urllib.parse.quote("2차"), "ok", dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(out.partition("#")[0]).query)).get("ok", ""))
        if more:
            ok_ = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(out.partition("#")[0]).query)).get("ok", "")
            out = _with(out, "ok", ". ".join(x for x in (ok_, more) if x))
    if app().exporter:
        app().exporter.poke()
    return out


def _do_act(f: dict, keep: bool = False) -> str:
    a = app()
    st = a.st
    who = me()
    act = f.get("act", "")
    nxt = f.get("next") or "/"
    benign = False
    form_check(f)
    approved = None if keep or act in ("claim", "second_keep", "doubt_add") else acts.Approved(st)
    def i(name):
        v_ = f.get(name, "")
        if num(v_) is None:
            raise acts.ActError("번호가 틀립니다")
        return int(v_)
    if act == "judge":
        acts.judge(st, i("stmt"), f.get("value", ""), who, f.get("memo", ""), f.get("broader") == "1")
        msg = f"판정을 저장했습니다: {f.get('value')}"
    elif act == "confirm":
        old_ = st.one("SELECT state, rel, layer FROM stmt WHERE id = ?", i("stmt"))
        acts.confirm(st, i("stmt"), f.get("ok") == "1", who, f.get("memo", ""), f.get("rel", ""), f.get("layer", ""))
        benign = _same_content(st, i("stmt"), old_)
        msg = ("맞음으로 적었습니다" if f.get("ok") == "1" else "틀림으로 적었습니다. 이 줄은 사료 기준에서 빠집니다") \
            if re.match(r"/d/[^/]+/exemplar:", urllib.parse.unquote(nxt)) \
            else "진술을 " + ("확인" if f.get("ok") == "1" else "거부") + "했습니다"
    elif act == "reopen":
        old_ = st.one("SELECT state, rel, layer FROM stmt WHERE id = ?", i("stmt"))
        acts.reopen(st, i("stmt"), who, f.get("memo", ""))
        benign = _same_content(st, i("stmt"), old_)
        msg = "다시 열었습니다"
    elif act in ("ev_add", "ev_del"):
        acts.evidence(st, i("stmt"), f.get("src", ""), f.get("passage", ""), f.get("quote", ""), who, remove=act == "ev_del",
                      title=f.get("src_title", ""))
        msg = "근거를 " + ("뺐습니다" if act == "ev_del" else "더했습니다")
    elif act == "ev_add_many":
        n = 0
        try:
            many = json.loads(f.get("many", "") or "[]")
        except ValueError:
            many = []
        for x in many[:50] if isinstance(many, list) else []:
            if isinstance(x, list) and len(x) == 2 and str(x[0]).strip():
                acts.evidence(st, i("stmt"), "", str(x[0]).strip(), str(x[1]), who)
                n += 1
        msg = f"근거 {n}개를 더했습니다"
    elif act == "node_edit":
        alt = [x.strip() for x in re.split(r"[,;]", f.get("alt", "")) if x.strip()]
        acts.node_edit(st, f.get("node", ""), who, name=f.get("name"), hanja=f.get("hanja"), alt=alt, memo=f.get("memo", ""))
        msg = "노드를 고쳤습니다"
    elif act == "node_state":
        picks_ = [x for x in ((getattr(f, "multi", None) or {}).get("basis") or ([f["basis"]] if f.get("basis") else [])) if x]
        acts.node_state(st, f.get("node", ""), f.get("state", ""), who, f.get("memo", ""),
                        (f.get("basis_key", "") or "").strip(), f.get("basis_title", ""), picks_, f.get("sub", ""))
        msg = ({"정식": f"{node_name(f.get('node', ''))}을(를) 정식 노드로 받았습니다",
                "버림": f"{node_name(f.get('node', ''))}을(를) 버렸습니다. 이 노드를 쓰던 진술은 거부로 바뀌었습니다"}
               .get(f.get("state", "")) or f"노드를 {f.get('state')}(으)로 바꿨습니다")
    elif act == "node_class":
        acts.node_class(st, f.get("node", ""), f.get("sub", ""), who, f.get("memo", ""))
        msg = f"범주를 {SCHEMA.display_name(f.get('sub', ''))}(으)로 정했습니다"
    elif act == "node_dict":
        acts.node_dict(st, f.get("node", ""), f.get("key", ""), who, remove=f.get("remove") == "1")
        msg = "사전 연결을 " + ("뺐습니다" if f.get("remove") == "1" else "이었습니다")
    elif act == "merge":
        into = (f.get("into_t", "") or f.get("into", "")).strip()
        if not into:
            raise acts.ActError("합칠 노드를 고르거나 번호를 적어 주세요")
        moved_ = acts.merge(st, f.get("node", ""), into, who, f.get("memo", ""))
        msg = (f"{node_name(f.get('node', ''))}({f.get('node')})을(를) {node_name(into)}({into})에 합쳤습니다. " + _merged_lines([moved_]) +
               f"되돌리려면 {node_name(into)}의 노드 화면에서 '이 노드에 합쳐 받은 노드'의 되돌리기를 누릅니다")
    elif act == "unmerge":
        acts.unmerge(st, f.get("node", ""), who, f.get("memo", ""))
        msg = "합치기를 되돌렸습니다"
    elif act == "approve_x":
        res = acts.approve_exemplar(st, f.get("xid", ""), f.get("ok") == "1", who, f.get("reason", ""))
        msg = {"첫 확인": "첫 확인(1/2)을 적었습니다. 다른 사람이 따로 한 번 더 확인하면 승인됩니다",
               "승인": "두 번째 확인(2/2)으로 사료 기준을 승인했습니다", "거부": "사료 기준을 거부했습니다"}[res]
    elif act == "approve_s":
        v = build(st)
        res = acts.approve_scene(st, f.get("sid", ""), f.get("ok") == "1", who, scene_unmet(v, f.get("sid", "")), f.get("reason", ""))
        msg = {"첫 확인": "첫 확인(1/2)을 적었습니다. 다른 사람이 따로 한 번 더 확인하면 골든 셋으로 받습니다",
               "승인": "두 번째 확인(2/2)으로 씬을 골든 셋으로 받았습니다", "거부": "씬을 거부했습니다"}[res]
    elif act == "cell":
        acts.set_cell(st, f.get("scene", ""), f.get("cell", ""), f.get("state", ""), who, f.get("why", ""), f.get("searched", ""),
                      f.get("memo", ""))
        msg = "장면칸을 저장했습니다" if f.get("state") else "장면칸의 사람 값을 지웠습니다"
    elif act == "missing":
        n_, na_ = f.get("n", ""), f.get("na", "")
        sp_ = scene_pages(st.one("SELECT texts FROM scene WHERE id = ?", f.get("scene", "")))
        judged = []
        for k in range(min(num(n_) or 0, 200)):
            fd_, po_, _ = miss_refs(f.get(f"o{k}", "") or f.get(f"m{k}", ""), sp_)
            judged.append({"text": f.get(f"m{k}", ""), "choice": f.get(f"c{k}", ""), "src": f.get(f"u{k}", ""),
                           "quote": f.get(f"q{k}", ""), "need": not fd_ and not po_, "orig": f.get(f"o{k}", "")})
        added = [{"text": f.get(f"a{j}", ""), "src": f.get(f"au{j}", ""), "quote": f.get(f"aq{j}", "")}
                 for j in range(min(num(na_) or 0, 20))]
        dd = acts.set_missing(st, f.get("scene", ""), f.get("missing", "").splitlines(), who, f.get("memo", ""), judged, added)
        msg = "누락을 확인했습니다" + (f". 묘사 글에 있으나 요소가 없는 것 {len(dd)}개는 이 씬의 의심으로 달았습니다" if dd else "")
    elif act == "doubt_add":
        acts.add_doubt(st, f.get("target", ""), f.get("text", ""), who)
        msg = "의심을 달았습니다"
    elif act == "doubt_resolve":
        acts.resolve_doubt(st, i("doubt"), f.get("answer", ""), who)
        msg = "의심을 풀었습니다"
    elif act == "doubt_leave":
        acts.leave_doubt(st, i("doubt"), f.get("why", ""), who)
        msg = f"의심을 전문가 검수로 남겼습니다. 걸린 것에 '{EXPERT_LAB}' 라벨과 까닭이 보입니다"
    elif act == "doubt_merge":
        keep_ = f.get("keep", "").strip()
        others = [k[2:] for k, v in f.items() if k.startswith("m_") and v == "1" and k[2:] != keep_]
        moved_ = acts.resolve_by_merge(st, i("doubt"), keep_, others, who, f.get("memo", ""))
        msg = f"{', '.join(others)}를 {keep_}에 합치고 의심을 풀었습니다" + (". " + _merged_lines(moved_)).rstrip(". ")
    elif act == "doubt_apart":
        acts.resolve_apart(st, i("doubt"), [x for x in f.get("ids", "").split(",") if x], who, f.get("memo", ""))
        msg = "따로 두고 의심을 풀었습니다"
    elif act == "rights":
        acts.set_rights(st, f.get("db", ""), f.get("rights", ""), who, f.get("memo", ""))
        msg = f"{db_title(f.get('db', ''))}의 이용 조건을 {f.get('rights', '')}(으)로 정했습니다"
    elif act == "source_check":
        acts.check_source(st, f.get("key", ""), f.get("level", ""), f.get("period", ""), who, f.get("memo", ""),
                          f.get("orig_date") if "orig_date" in f else None, f.get("scope") if "scope" in f else None)
        msg = "자료 종류와 시기를 저장했습니다. 이 자료를 근거로 든 진술의 등급을 다시 셉니다"
    elif act == "part_make":
        picks_ = (getattr(f, "multi", None) or {}).get("ln") or []
        key_ = acts.part_make(st, f.get("key", ""), f.get("ps", ""), f.get("pf", ""), f.get("pe", ""), f.get("pl", ""),
                              f.get("level", ""), f.get("period", ""), f.get("orig_date", ""), picks_, who, f.get("memo", ""), f.get("scope", ""))
        n_ = st.val("SELECT COUNT(*) FROM stmt_ev WHERE src = ?", key_, default=0)
        msg = f"구절을 만들었습니다. 근거 줄 {n_}개를 이 구절로 옮겼고, 그 진술들의 등급을 구절의 값으로 다시 셉니다"
        nxt = f"/d/A2/source:{key_}"
    elif act == "part_move":
        n_ = acts.part_move(st, f.get("key", ""), (getattr(f, "multi", None) or {}).get("ln") or [], who)
        msg = f"근거 줄 {n_}개를 이 구절로 옮겼습니다"
    elif act == "part_remove":
        parent_ = P.parent_of(st.val("SELECT extra FROM source WHERE key = ?", f.get("key", ""), default=""))
        n_ = acts.part_remove(st, f.get("key", ""), who, f.get("memo", ""))
        msg = f"구절을 거뒀습니다. 근거 줄 {n_}개를 위 자료로 옮겼습니다"
        nxt = f"/d/A2/source:{parent_}" if parent_ else nxt
    elif act == "desc_source":
        acts.set_desc_source(st, f.get("scene", ""), f.get("value", ""), who, f.get("memo", ""))
        msg = "묘사의 출처를 저장했습니다"
    elif act == "set_period":
        res = acts.set_period(st, f.get("xid", ""), f.get("period", ""), f.get("orig_date"), who, f.get("memo", ""), keep_approval=keep)
        if res.get("same"):
            msg = "때는 그대로이고, 메모를 결정 기록에 남겼습니다"
        else:
            now_p = st.val("SELECT period FROM exemplar WHERE id = ?", f.get("xid", ""), default="")
            also = ([f"노드 {', '.join(res['nodes'])}"] if res["nodes"] else []) + ([f"줄 {len(res['lines'])}개"] if res["lines"] else [])
            msg = f"때를 {now_p}(으)로 고쳤습니다" + (f". {', '.join(also)}의 때도 함께 고쳤습니다" if also else "")
            if res["reopened"]:
                msg += (f". 승인되었거나 첫 확인을 받은 {', '.join(('사료 기준 ' if k.startswith('exemplar:') else '씬 ') + node_name_of(k) for k in res['reopened'])}"
                        "을(를) 승인 대기로 돌렸습니다. 다시 두 사람이 확인해야 합니다")
    elif act == "node_period":
        res = acts.node_period(st, f.get("node", ""), f.get("period", ""), f.get("orig_date"), who, f.get("memo", ""))
        msg = ("시기는 그대로이고, 메모를 결정 기록에 남겼습니다" if res["same"] else
               f"시기를 저장했습니다: {res['period'] or '빈칸'}, 원문 날짜 {res['orig_date'] or '없음'}")
    elif act == "clash_raise":
        cid = acts.clash_raise(st, i("stmt"), who, f.get("memo", ""))
        msg = f"{RN('D2')}에 올렸습니다({cid})"
    elif act == "clash_decide":
        acts.clash_decide(st, i("a"), i("b"), f.get("state", ""), who, f.get("memo", ""))
        msg = f"{RN('D2')}: {f.get('state')}"
    elif act == "clash_close":
        acts.clash_close(st, i("clash"), who, f.get("memo", ""))
        msg = f"{RN('D2')}: {CLASH.SAME}"
    elif act == "clash_split":
        try:
            src_, pas_ = json.loads(f.get("ev", "") or "[]")
        except (ValueError, TypeError):
            raise acts.ActError("떼어 낼 근거를 고르세요")
        nid_ = acts.clash_split(st, i("clash"), str(src_), str(pas_), f.get("node", ""), who, f.get("memo", ""))
        last_ = st.one("SELECT what FROM decision WHERE row = 'D2' AND target = ? ORDER BY id DESC LIMIT 1", f"clash:{i('clash')}")
        rn_ = st.one("SELECT s, rel, o FROM stmt WHERE id = ?", nid_)
        line_ = (f"진술 {nid_}({node_nh(rn_['s'])[0]} {REL_KO.get(rn_['rel'], rn_['rel'])} {node_nh(rn_['o'])[0]})" if rn_ else f"진술 {nid_}")
        if last_ and "같은 말을 하는 줄에 옮김" in (last_["what"] or ""):
            msg = f"근거가 서로 다름: 뗀 근거를 이미 있는 {josa(line_, '으로/로')} 옮겼습니다"
        else:
            msg = f"근거가 서로 다름: 뗀 근거로 {josa(line_, '을/를')} 따로 세웠습니다"
    elif act.startswith(("weave_", "scene_swap")):
        msg = weave_ui().do(act, f, who)
    elif act == "claim":
        acts.claim(st, f.get("scene", ""), who, release=f.get("release") == "1")
        msg = "맡기를 " + ("풀었습니다" if f.get("release") == "1" else "했습니다")
    elif act == "second_keep":
        msg = "지금 값 그대로 다시 정했습니다"
    elif act == "judge_undo":
        acts.judge(st, i("stmt"), "", who, f.get("memo", ""))
        msg = "판정을 되돌렸습니다. 이 줄은 할 일의 " + RN("D1") + "로 돌아갑니다"
    elif act == "orphan_reopen":
        acts.orphan_reopen(st, i("stmt"), who, f.get("memo", ""))
        msg = "묶음에서 빠짐으로 되돌렸습니다"
    elif act == "node_reopen":
        r_ = acts.node_reopen(st, f.get("node", ""), who, f.get("memo", ""))
        msg = (f"{node_name(f.get('node', ''))}을(를) {r_['상태']}(으)로 되돌렸습니다"
               + (f". 거부로 바뀌었던 진술 {len(r_['되살림'])}개를 되살렸습니다" if r_["되살림"] else ""))
    elif act == "doubt_reopen":
        un_ = acts.doubt_reopen(st, i("doubt"), who, f.get("memo", ""))
        msg = "의심을 다시 열었습니다" + (f". {', '.join(un_)}의 합치기를 되돌렸습니다" if un_ else "")
    elif act == "clash_reopen":
        acts.clash_reopen(st, i("clash"), who, f.get("memo", ""))
        msg = f"{RN('D2')}을 다시 열었습니다"
    elif act == "source_reopen":
        acts.source_reopen(st, f.get("key", ""), who, f.get("memo", ""))
        msg = "근거 자료를 기계 값으로 되돌렸습니다. 이 자료를 근거로 든 진술의 등급을 다시 셉니다"
    elif act == "rights_reopen":
        acts.rights_reopen(st, f.get("db", ""), who, f.get("memo", ""))
        msg = f"{db_title(f.get('db', ''))}의 이용 조건을 정하기 전으로 되돌렸습니다"
    elif act == "missing_reopen":
        acts.missing_reopen(st, f.get("scene", ""), who, f.get("memo", ""))
        msg = f"{RN('D4')}를 확인하기 전으로 되돌렸습니다"
    elif act == "desc_reopen":
        acts.desc_source_reopen(st, f.get("scene", ""), who, f.get("memo", ""))
        msg = "묘사의 출처를 사람 확인 전으로 되돌렸습니다"
    elif act == "approve_reopen":
        acts.approval_reopen(st, f.get("tab", ""), f.get("oid", ""), who, f.get("memo", ""))
        msg = "승인을 되돌렸습니다(승인 대기로). 다시 서로 다른 두 사람이 확인해야 합니다"
    else:
        raise acts.ActError(f"모르는 동작: {act}")
    if act in ("ev_add", "ev_del", "ev_add_many", "confirm", "reopen", "orphan_reopen") and num(f.get("stmt")) is not None and not benign \
            and not keep and acts.touch_exemplar_of(st, int(f["stmt"]), who):
        msg += ". 승인되었거나 첫 확인을 받은 사료 기준의 진술이 바뀌어, 그 사료 기준을 승인 대기로 돌리고 첫 확인을 거뒀습니다"
    if approved is not None:
        with st.tx() as c:
            msg += _back_text(approved.settle(c, who, act))
    return _with(nxt, "ok", msg)


def _back_text(back: dict[str, str]) -> str:
    def names(ks) -> str:
        return ", ".join(("사료 기준 " if k.startswith("exemplar:") else "씬 ") + node_name_of(k) for k in ks)
    out = []
    ks = [k for k, w in back.items() if w == "내용"]
    if ks:
        out.append(f"승인된 {names(ks)}의 내용이 바뀌어 승인 대기로 돌렸습니다")
    ks = [k for k, w in back.items() if w == "사료 기준"]
    if ks:
        out.append(f"사료 기준이 승인에서 벗어나, 그것을 쓰는 {names(ks)}도 승인 대기로 돌렸습니다")
    out += [f"승인된 {names([k])}의 승인 조건이 깨져({w}) 승인 대기로 돌렸습니다" for k, w in back.items() if w not in ("내용", "사료 기준")]
    return ". " + ". ".join(out) + ". 다시 두 사람이 확인해야 합니다" if out else ""


def _merged_lines(moved: list[dict]) -> str:
    n, k = sum(len(m.get("folded") or []) for m in moved), sum(len(m.get("자기 줄") or []) for m in moved)
    return ((f"같은 말이 된 줄 {n}개는 한 줄로 묶었습니다. " if n else "")
            + (f"두 노드를 서로 잇던 줄 {k}개는 자기 자신을 가리키게 되어 뺐습니다(되돌리면 돌아옴). " if k else ""))


def node_name_of(k: str) -> str:
    tab, _, oid = k.partition(":")
    t = app().st.val(f"SELECT title FROM {'exemplar' if tab == 'exemplar' else 'scene'} WHERE id = ?", oid, default="")
    return t or oid


def _same_content(st, sid: int, old) -> bool:
    new = st.one("SELECT state, rel, layer FROM stmt WHERE id = ?", sid)
    if old is None or new is None:
        return False
    return ((old["state"] == "거부") == (new["state"] == "거부")) and (old["rel"], old["layer"]) == (new["rel"], new["layer"])


def _with(path: str, k: str, msg: str, **more: str) -> str:
    base, _, frag = path.partition("#")
    u = urllib.parse.urlsplit(base)
    qs = [(x, y) for x, y in urllib.parse.parse_qsl(u.query) if x not in ("ok", "err", "force", "stale")]
    qs += [(k, msg), *((x, y) for x, y in more.items() if y)]
    return urllib.parse.urlunsplit(("", "", u.path, urllib.parse.urlencode(qs), "")) + (("#" + frag) if frag else "")


class Form(dict):
    multi: dict[str, list[str]] = {}


def _keep(path: str, f: dict, names: tuple[str, ...]) -> str:
    base, _, frag = path.partition("#")
    u = urllib.parse.urlsplit(base)
    qs = [(x, y) for x, y in urllib.parse.parse_qsl(u.query) if not x.startswith("k_")]
    qs += [("k_" + n, (f.get(n) or "")[:1500]) for n in names if (f.get(n) or "").strip()]
    return urllib.parse.urlunsplit(("", "", u.path, urllib.parse.urlencode(qs), "")) + (("#" + frag) if frag else "")


def safe_next(n: str) -> str:
    n = (n or "/").strip()
    if not n.startswith("/") or n.startswith("//") or "\\" in n or any(ord(c) < 32 for c in n):
        return "/"
    return n


def form_page(f: dict) -> str:
    row_, cur_ = f.get("auto_row", ""), f.get("cur", "")
    return safe_next(f"/d/{row_}/{cur_}" if row_ in ROWS and cur_ else f.get("next") or f.get("page") or "/")


def check_nums(f: dict) -> None:
    if any(f.get(k) and num(f[k]) is None for k in ("stmt", "doubt", "clash", "a", "b")) or bad_target(f.get("target", "")):
        raise acts.ActError("번호가 틀립니다")


LONG = {**{k: ("메모", 2000) for k in ("memo", "reason", "why")}, "searched": ("찾아본 범위", 2000), "answer": ("답", 2000), "text": ("의심", 2000),
        "name": ("이름", 300), "hanja": ("한자", 300), "sent": ("문장", 2000), "same": ("까닭", 2000)}
LONG_N = {"w": ("까닭", 2000), "m": ("누락의 이름", 300), "a": ("누락의 이름", 300), "q": ("구절", 300), "aq": ("구절", 300), "u": ("찾은 곳", 500), "au": ("찾은 곳", 500)}


def check_long(f: dict) -> None:
    for k, x in f.items():
        m = re.fullmatch(r"([a-z]+)\d+", k)
        nm, n = LONG.get(k) or (LONG_N.get(m.group(1)) if m else None) or ("", 0)
        size = len(" ".join(str(x or "").split())) if n else 0
        if size > n:
            raise acts.ActError(f"{josa(nm, '은/는')} {n}자까지 적을 수 있습니다(지금 {size}자). 줄여서 다시 저장합니다")


class BodyError(Exception):

    def __init__(self, code: int, msg: str):
        super().__init__(msg)
        self.code, self.msg = code, msg


ROUTES = [
    (re.compile(r"/"), lambda m: view_main()),
    (re.compile(r"/board"), lambda m: view_home()),
    (re.compile(r"/e/([\w.-]+)"), lambda m: view_event(m.group(1))),
    (re.compile(r"/x/([\w.-]+)"), lambda m: view_exemplar(m.group(1))),
    (re.compile(r"/w/([\w.-]+)"), lambda m: weave_ui().view_scene(m.group(1))),
    (re.compile(r"/u"), lambda m: view_uigwe_list()),
    (re.compile(r"/u/([\w.-]+)"), lambda m: view_uigwe(m.group(1)) or u_jump(m.group(1))),
    (re.compile(r"/u/([\w.-]+:[\w.-]+)"), lambda m: u_jump(m.group(1))),
    (re.compile(r"/u/([\w.-]+)/([\w.-]+)"), lambda m: view_article(m.group(1), m.group(2)) or u_jump(m.group(1), m.group(2))),
    (re.compile(r"/n"), lambda m: view_nodes()),
    (re.compile(r"/n/([\w.-]+)"), lambda m: view_node(m.group(1))),
    (re.compile(r"/id/([\w.-]+)"), lambda m: ("redirect", "/n/" + m.group(1))),
    (re.compile(r"/todo"), lambda m: view_todo()),
    (re.compile(r"/d/([^/]+)/(.+)"), lambda m: None if bad_target(m.group(2)) else decision_seen(m.group(1), m.group(2))),
    (re.compile(r"/next(?:/[^/]+)?"), lambda m: ("redirect", list_back("", q("from")))),
    (re.compile(r"/second"), lambda m: second_ui().view_list()),
    (re.compile(r"/second/card/(.+)"), lambda m: None if bad_target(m.group(1)) else second_ui().view_card(m.group(1))),
    (re.compile(r"/second/side/([npds])/(.+)"), lambda m: second_ui().side().view(m.group(1), m.group(2))),
    (re.compile(r"/second/(.+)"), lambda m: None if bad_target(m.group(1)) else second_ui().view_target(m.group(1))),
    (re.compile(r"/kg"), lambda m: view_kg()),
    (re.compile(r"/sources"), lambda m: view_sources()),
    (re.compile(r"/papers"), lambda m: view_papers()),
    (re.compile(r"/admin"), lambda m: view_admin()),
    (re.compile(r"/admin/archive/(\d+)"), lambda m: view_archive(m.group(1))),
    (re.compile(r"/help"), lambda m: view_help()),
    (re.compile(r"/help/trans"), lambda m: view_help_trans()),
    (re.compile(r"/help/terms"), lambda m: view_help_terms()),
]
DOWNLOADS = {"tric-kg.zip": "application/zip", "tric-kg-golden.zip": "application/zip", "tric-kg-interim.zip": "application/zip", "kg.ttl": "text/turtle; charset=utf-8", "nodes.csv": "text/csv; charset=utf-8",
             "edges.csv": "text/csv; charset=utf-8", "sources.csv": "text/csv; charset=utf-8",
             "scene_cells.csv": "text/csv; charset=utf-8", "golden.json": "application/json"}


class Handler(BaseHTTPRequestHandler):
    server_version = "tric-kg-2"
    timeout = 60

    def log_message(self, fmt, *args):
        msg = re.sub(r"(csrf=)[^&\s\"]+", r"\1***", auth.KEY_RE.sub("tric_***", fmt % args))
        sys.stderr.write("%s %s\n" % (self.log_date_time_string(), msg))

    def _begin(self):
        a: App = self.server.app
        ip = self.client_address[0]
        u = urllib.parse.urlsplit(self.path)
        _req.__dict__.clear()
        _req.app = a
        _req.prefix = request_prefix(self.headers.get("X-Forwarded-Prefix"), ip)
        _req.https = ip in LOOPBACK and (self.headers.get("X-Forwarded-Proto") or "").lower() == "https"
        cookies = {}
        for part in (self.headers.get("Cookie") or "").split(";"):
            k, sep, val = part.strip().partition("=")
            if sep and k not in cookies:
                cookies[k] = val
        _req.session = a.auth.get(cookies.get(SID_COOKIE, ""))
        _req.path = urllib.parse.unquote(u.path) or "/"
        _req.query = {k: v[0] for k, v in urllib.parse.parse_qs(u.query, keep_blank_values=True).items()}
        _req.page = u.path + (f"?{u.query}" if u.query else "")
        _req.warn = ""
        _req.sub = ""
        _req.cur = ""
        _req.nxt_auto = None
        _req.row = ""

    def _send(self, code: int, body: bytes, ctype: str = "text/html; charset=utf-8", cookie: str | None = None,
              location: str | None = None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        if cookie:
            self.send_header("Set-Cookie", cookie)
        if location:
            self.send_header("Location", location)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        self.wfile.write(body)

    def _redirect(self, path: str, cookie: str | None = None):
        self._send(303, b"", "text/plain; charset=utf-8", cookie=cookie,
                   location=urllib.parse.quote(url(path), safe="/?&=%#:;,+@!$'()*~._-"))

    def _cookie(self, value: str, delete: bool = False) -> str:
        parts = [f"{SID_COOKIE}={value}", f"Path={getattr(_req, 'prefix', '') or '/'}", "HttpOnly", "SameSite=Strict"]
        if _req.https:
            parts.append("Secure")
        if delete:
            parts.append("Max-Age=0")
        return "; ".join(parts)

    def _body(self) -> dict:
        n = num((self.headers.get("Content-Length") or "0").strip())
        if n is None:
            raise BodyError(400, "본문의 길이를 읽지 못했습니다")
        if n > MAX_BODY:
            if _req.session is not None and n <= 10 * MAX_BODY:
                self.rfile.read(n)
            raise BodyError(413, f"적은 글이 너무 깁니다({MAX_BODY:,}바이트까지). 나누어 적어 주세요")
        raw = self.rfile.read(n).decode("utf-8", "replace") if n else ""
        qs = urllib.parse.parse_qs(raw, keep_blank_values=True)
        f = Form({k: v[0] for k, v in qs.items()})
        f.multi = qs
        return f

    def _notfound(self):
        self._send(404, page("없음", f"<h1>찾는 화면이 없습니다</h1><p><a href='{U('/')}'>첫 화면으로</a></p>"))

    def do_GET(self):
        try:
            self._begin()
            path = _req.path
            if path == "/login":
                return self._send(200, view_login())
            if path == "/favicon.ico":
                return self._send(404, b"", "text/plain")
            if _req.session is None:
                return self._redirect("/login?" + urllib.parse.urlencode({"next": _req.page}))
            if _req.query.get("from"):
                unmark_seen(_req.query["from"])
            m = re.fullmatch(r"/download/([\w.-]+)", path)
            if m:
                name = m.group(1)
                p = OUT / name
                if name not in DOWNLOADS or not p.is_file():
                    return self._notfound()
                return self._send(200, p.read_bytes(), DOWNLOADS[name])
            for rx, fn in ROUTES:
                mm = rx.fullmatch(path)
                if mm:
                    out = fn(mm)
                    if out is None:
                        return self._notfound()
                    if isinstance(out, tuple) and out[0] == "redirect":
                        return self._redirect(out[1])
                    if isinstance(out, tuple):
                        return self._send(404, out[1])
                    return self._send(200, out)
            return self._notfound()
        except Exception as ex:
            import traceback
            traceback.print_exc()
            return self._send(500, page("오류", f"<h1>서버 오류</h1><p>처리하지 못했습니다({E(time.strftime('%Y-%m-%d %H:%M:%S'))}, "
                                               f"{E(type(ex).__name__)}). 되풀이되면 화면 주소와 시각을 건의에 적어 주세요.</p>"))
        finally:
            _req.__dict__.clear()

    def do_POST(self):
        try:
            self._begin()
            path = _req.path
            a: App = self.server.app
            if path == "/login":
                f = self._body()
                s = a.auth.login(f.get("key", ""))
                if s is None:
                    return self._send(200, view_login("키가 맞지 않습니다", f.get("next", "/")))
                return self._redirect(safe_next(f.get("next", "/")), cookie=self._cookie(s.sid))
            if _req.session is None:
                if path.startswith("/api/"):
                    return self._send(401, json.dumps({"error": "로그인이 필요합니다"}).encode(), "application/json")
                if path not in ("/act", "/feedback"):
                    return self._redirect("/login")
                return self._redirect("/login?" + urllib.parse.urlencode(
                    {"next": _with(form_page(self._body()), "err", OUT_MSG), "out": "1"}))
            f = self._body()
            if not a.auth.csrf_ok(_req.session, f.get("csrf", "")):
                back_ = U(_with(form_page(f), "err", "화면이 낡아 저장하지 않았습니다"))
                return self._send(403, page("막힘", f"<h1>요청을 받지 않았습니다</h1><p>저장하지 않았습니다. <a href='{back_}'>적던 화면으로 돌아가</a> 다시 해 주세요.</p>"))
            if path == "/logout":
                a.auth.logout(_req.session.sid)
                return self._redirect("/login", cookie=self._cookie("", delete=True))
            if path == "/act":
                nxt = safe_next(f.get("next", "/"))
                row_, cur_ = f.get("auto_row", ""), f.get("cur", "")
                auto_ = row_ in ROWS and bool(cur_)
                line_ = (not auto_ and f.get("act") == "confirm" and cur_.startswith("exemplar:")
                         and urllib.parse.unquote(nxt).startswith("/d/줄/"))
                if auto_ or line_:
                    before_ = [f"{r}/{i['t']}" for r, i, _ in queue_all()]
                if auto_:
                    f["next"] = "/todo"
                    nxt = f"/d/{row_}/{cur_}"
                try:
                    check_nums(f)
                    check_long(f)
                    out_ = do_act(f)
                    if f.get("cur"):
                        unmark_seen(f["cur"])
                    if line_ and not x_left(a.st).get(cur_.partition(":")[2]):
                        row_, auto_ = "줄", True
                        out_ = _with(out_, "ok", "이 사료 기준의 줄을 모두 보았습니다. 이제 사료 기준 승인으로 갑니다")
                    if auto_:
                        for k_ in ("todo", "unsettled", "queue", "qstage", "qkey", "done"):
                            _req.__dict__.pop(k_, None)
                        msg_ = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(out_).query)).get("ok", "")
                        nx_ = list_back(row_, cur_, before_)
                        out_ = _with(nx_, "ok", msg_) if msg_ else nx_
                    return self._redirect(safe_next(out_))
                except (acts.ActError, PermissionError, ValueError) as ex:
                    at_ = safe_next(f.get("at") or nxt)
                    if isinstance(ex, SECOND.Stale) and not second_ui().is_card(f) and urllib.parse.unquote(at_).partition("?")[0] != re.split(r"[?#]", urllib.parse.unquote(nxt))[0]:
                        nxt = at_
                    back_ = _with(getattr(ex, "goto", "") or nxt, "err", str(ex), force=getattr(ex, "force", ""), stale="1" if isinstance(ex, SECOND.Stale) else "")
                    if f.get("act") == "node_state" and f.get("state") == "정식":
                        pk_ = "|".join(x for x in ((getattr(f, "multi", None) or {}).get("basis") or []) if x)
                        back_ = _keep(back_, {**f, "pk": pk_}, ("basis_key", "basis_title", "memo", "pk"))
                    return self._redirect(back_)
            if path == "/feedback":
                back_ = safe_next(f.get("page") or "/")
                try:
                    acts.feedback(a.st, f.get("page", ""), f.get("text", ""), me())
                except acts.ActError as ex:
                    return self._redirect(_with(back_, "err", str(ex)))
                return self._redirect(_with(back_, "ok", "건의를 받았습니다"))
            if path == "/api/sparql":
                res = sparql.run(f.get("query", ""))
                return self._send(200, json.dumps(res, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")
            return self._notfound()
        except BodyError as ex:
            return self._send(ex.code, page("막힘", f"<h1>요청을 받지 않았습니다</h1><p>{E(ex.msg)}.</p>") if _req.session is not None
                              else ex.msg.encode("utf-8"), "text/html; charset=utf-8" if _req.session is not None else "text/plain; charset=utf-8")
        except Exception as ex:
            import traceback
            traceback.print_exc()
            return self._send(500, page("오류", f"<h1>서버 오류</h1><p>{E(type(ex).__name__)}</p>"))
        finally:
            _req.__dict__.clear()


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def make_server(port: int | None = None, a: App | None = None) -> ThreadingHTTPServer:
    cfg = config()
    port = port or int((cfg.get("site") or {}).get("port") or 8762)
    srv = _Server(("127.0.0.1", port), Handler)
    srv.app = a or App()
    return srv


def serve(port: int | None = None) -> None:
    srv = make_server(port)
    if srv.app.exporter:
        srv.app.exporter.poke()
    print(f"tric-kg-2 v{VERSION}: http://127.0.0.1:{srv.server_address[1]}/", flush=True)
    srv.serve_forever()
