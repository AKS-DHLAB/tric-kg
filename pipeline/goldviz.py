"""골든 셋 폴더의 표에서 그림과 열람용 HTML을 만든다."""
from __future__ import annotations

import base64
import csv
import hashlib
import heapq
import html
import io
import json
import re
import unicodedata
from dataclasses import dataclass, field

from . import golden, grade, ontology

HTML, PDF = "시각화.html", "시각화.pdf"
FILES = ("씬.csv", "노드.csv", "관계.csv", "근거.csv", "근거목록.csv")
EXPERT = "전문가_검수"
U = 24
A3 = (4200, 2970)
MAX_WORK = 6_000_000
MAX_GROW = 1.2
esc = html.escape

COL = {"씬": "#C4573B", "의례": "#7A5BB5", "사건": "#4A4A4A", "기록": "#8A8A8A", "사람": "#2F6DB0", "복식": "#B8487F", "기물": "#B07A10",
       "장소": "#2E8560", "미분류": "#8A8A8A"}
CAT = {"씬": "씬", "의례": "의례", "사건": "사건", "행사": "사건", "사료 기준": "사건", "의궤": "기록", "회화": "기록", "문헌": "기록",
       "인물": "인물", "단체": "인물", "신분": "사람", "역할": "사람", "복장": "복식", "복식": "복식", "물품": "기물", "의장": "기물",
       "지역": "장소", "시설": "장소", "전각": "장소", "장소 유형": "장소", "구획": "장소", "건축 요소": "장소", "미분류": "미분류"}
UPPER = {"Actor": "인물", "Place": "장소", "Architecture": "장소", "Object": "기물", "Clothing": "복식", "Event": "사건", "Record": "기록", "Scene": "씬"}
ZONE = {"사람": "신분과 역할", "복식": "복식", "인물": "인물", "의례": "의례 유형", "사건": "사건과 사료 기준", "기록": "기록", "씬": "다른 씬",
        "미분류": "미분류", "기물": "기물", "장소": "장소와 건축 요소"}
LEGEND = (("씬", "씬"), ("의례", "의례 유형"), ("사건", "사건, 사료 기준"), ("기록", "기록"), ("사람", "인물, 신분, 역할"), ("복식", "복장, 복식"),
          ("기물", "기물"), ("장소", "시설, 장소 유형, 구획, 건축 요소"), ("미분류", "미분류"))
COLS = (("사람", "복식", "인물"), ("의례", "", "사건", "기록", "씬"), ("미분류", "기물", "장소"))


def _rows(data: str | bytes) -> list[dict]:
    t = data.decode("utf-8") if isinstance(data, bytes) else data
    return list(csv.DictReader(io.StringIO(t.lstrip("\ufeff"), newline="")))


class Data:

    def __init__(self, files: dict):
        self.scenes, self.nodes, self.rels, self.evid, self.srcs = (_rows(files[f]) for f in FILES)
        self.N = {r["id"]: r for r in self.nodes}
        self.S = {r["키"]: r for r in self.srcs}
        names = ontology.texts()["relations"]
        ev: dict[str, list] = {}
        for x in self.evid:
            ev.setdefault(x["진술"], []).append({"k": x["근거_키"], "p": x["면"], "q": x["인용"]})
        self.E = []
        for i, r in enumerate(self.rels):
            for a, b in (("주어", "주어_이름"), ("목적어", "목적어_이름"), ("신분", "신분_이름")):
                if r[a] and r[a] not in self.N:
                    self.N[r[a]] = {**dict.fromkeys(self.nodes[0] if self.nodes else (), ""), "id": r[a], "이름": r[b] or r[a], "하위_범주": "미분류"}
            m = re.search(r"진술 (\d+)", r["끌어옴"])
            src = m.group(1) if m else ""
            self.E.append({"i": i, "no": r["진술"], "from": src, "s": r["주어"], "o": r["목적어"], "rel": names[r["관계"]][0] if r["관계"] in names else r["관계"].split(":")[-1],
                           "layer": r["층"], "grade": r["근거_등급"], "el": r["반영_요소"], "role": r["신분"], "when": r["시기"], "judge": r["판정"], "how": r["끌어옴"],
                           "broad": r["일부만"], "why": r[EXPERT], "ev": ev.get(r["진술"] or src, []), "guess": bool(grade.label(r["근거_등급"]))})

    def kind(self, nid: str) -> str:
        k = self.N[nid]["하위_범주"]
        return k[3:-1] if k.startswith("개념(") and k.endswith(")") else k

    def zone(self, nid: str) -> str:
        return CAT.get(self.kind(nid)) or UPPER.get(self.N[nid]["상위_범주"], "미분류")

    def color(self, nid: str) -> str:
        z = self.zone(nid)
        return COL["사람" if z == "인물" else z]

    def pages(self) -> list[tuple[dict, list[str], list[dict]]]:
        ids = {r["씬"] for r in self.scenes}
        core = []
        for r in self.scenes:
            w = r["씬"]
            woven = {x for x in r["엮은_진술"].split(";") if x}
            seat = {x for x in r["사료_기준"].split(";") if x in self.N}
            c = {w} | seat | {x for e in self.E if e["s"] == w or (e["no"] and e["no"] in woven) for x in (e["s"], e["o"])}
            c |= {x for e in self.E if (e["s"] in seat or e["o"] in seat) for x in (e["s"], e["o"]) if x not in ids}
            core.append(c - (ids - {w}))
        if len(core) == 1:
            core[0] |= set(self.N)
        left = [e for e in self.E if not any(e["s"] in c and e["o"] in c for c in core)]
        while left:
            hit = [e for e in left if any(e["s"] in c or e["o"] in c for c in core)] or left[:1]
            for e in hit:
                to = [c for c in core if e["s"] in c or e["o"] in c] or core[:1]
                to[0].update((e["s"], e["o"]))
            left = [e for e in left if not any(e["s"] in c and e["o"] in c for c in core)]
        rest = set(self.N) - set().union(*core)
        core[0] |= rest
        for r, c in zip(self.scenes, core):
            c |= {e["role"] for e in self.E if e["role"] and e["s"] in c and e["o"] in c}
        return [(r, sorted(c), [e for e in self.E if e["s"] in c and e["o"] in c]) for r, c in zip(self.scenes, core)]

    def articles(self, e: dict) -> str:
        d: dict[str, list] = {}
        for x in e["ev"]:
            t = self.S.get(x["k"], {}).get("이름") or x["k"]
            t = (t.split(") ")[-1] if re.search(r"\) \S", t) else t).split(" 중 ")[0]
            p = x["p"].split(":")[-1]
            if p not in d.setdefault(t, []) and p:
                d[t].append(p)
        return "; ".join(f"{a} {', '.join(p)}".strip() for a, p in d.items())


def tw(t: str, fs: float) -> float:
    w = 0.0
    for c in t:
        k = unicodedata.east_asian_width(c)
        w += (.94 if "가" <= c <= "힣" else 1.0) if k in "WF" else .3 if c in " ,.;:()'!|" else .68 if c.isupper() else .6
    return w * fs


def wrap(t: str, w: float, fs: float) -> list[str]:
    out, cur = [], ""
    for word in t.split(" "):
        x = f"{cur} {word}" if cur else word
        if tw(x, fs) <= w:
            cur = x
            continue
        if cur:
            out.append(cur)
        cur = ""
        for c in word:
            if cur and tw(cur + c, fs) > w:
                out.append(cur)
                cur = ""
            cur += c
    return [*out, cur]


@dataclass(frozen=True)
class Style:
    name: int = 34
    hz: int = 28
    sub: int = 22
    lab: int = 28
    num: int = 24
    title: int = 32
    scene: int = 46
    cell: int = 24
    cell2: int = 22
    r: int = 11
    scene_w: int = 27
    gut: int = 16
    edge: int = 4


PAPER = Style()
SCREEN = Style(name=60, hz=46, sub=46, lab=46, num=40, title=50, scene=62, cell=42, cell2=38, r=15, scene_w=43, gut=13, edge=2)
WL, WC, WR = 40, 44, 50
CSS = """
.gv{font-family:'KoPubWorldDotum','KoPubWorld돋움체','KoPubWorldDotum Medium','KoPubWorld Dotum','Apple SD Gothic Neo','Malgun Gothic','Noto Sans KR','Noto Sans CJK KR',sans-serif;font-weight:500}
.gv text{fill:#1c1c1c} .gv .b{font-weight:700} .gv .g{fill:#5c5c5c}
.gv .f{stroke:#1c1c1c;stroke-width:6;fill:none} .gv .q{stroke:#1c1c1c;stroke-width:6;fill:none;stroke-dasharray:3 13;stroke-linecap:round}
.gv .r{stroke:#2B5F9E;stroke-width:5;fill:none;stroke-dasharray:20 11} .gv .w{stroke:#EBCFC4;stroke-width:20;fill:none;stroke-linejoin:round}
.gv .v{stroke:#C4573B;stroke-width:4;fill:none} .gv .lab{paint-order:stroke;stroke:#fff;stroke-width:10px;stroke-linejoin:round} .gv .lz{stroke:#F7F7F5;stroke-width:8px}
"""
ARROW = {"f": "mf", "q": "mf", "r": "mr", "w": "mw", "v": "mv"}


def defs(k: str) -> str:
    return "<defs>" + "".join(f'<marker id="{i}{k}" viewBox="0 0 10 10" refX="9.5" refY="5" markerWidth="30" markerHeight="30" markerUnits="userSpaceOnUse" orient="auto"><path d="M0,0.8 L10,5 L0,9.2 z" fill="{c}"/></marker>'
                              for i, c in (("mf", "#1c1c1c"), ("mr", "#2B5F9E"), ("mw", "#D9A693"), ("mv", "#C4573B"))) + "</defs>"


def text(x, y, t, fs, c="", a="start", extra="") -> str:
    return f'<text x="{x:g}" y="{y:g}" font-size="{fs:g}" class="{c}" text-anchor="{a}"{extra}>{esc(str(t))}</text>'


def rect(x, y, w, h, fill="#fff", st="#1c1c1c", sw=3.0, rx=8, extra="") -> str:
    return f'<rect x="{x:g}" y="{y:g}" width="{w:g}" height="{h:g}" rx="{rx}" fill="{fill}" stroke="{st}" stroke-width="{sw:g}"{extra}/>'


@dataclass
class Bundle:
    rel: str
    cls: str
    hub: str
    leaves: list
    into: bool
    text: str = ""
    tail: str = ""
    side: str = ""
    paths: list = field(default_factory=list)
    nums: list = field(default_factory=list)
    label: tuple | None = None


DIR = ((1, 0), (0, 1), (-1, 0), (0, -1))
SIDE = {"R": 0, "B": 1, "L": 2, "T": 3}
STEP, TURN, CROSS, WIDE, NEAR, ALIEN = 10, 70, 60, 25, 14, 30


class Figure:
    def __init__(self, d: Data, scene: dict, nodes: list[str], edges: list[dict], st: Style, gut: int, loose: int = 0, split: bool = False):
        self.d, self.scene, self.nodes, self.E, self.st = d, scene, nodes, edges, st
        self.W, self.gut, self.loose = scene["씬"], gut, loose
        self.problems: list[str] = []
        self.work = 0
        self.seen: dict[str, list[dict]] = {}
        for e in edges:
            if e["s"] == self.W:
                self.seen.setdefault(e["o"], []).append(e)
        self.bundles = self._bundle()
        self.marked = {e["o"] for e in edges if e["judge"].startswith("다른 짝")}
        self._place()
        self._route(split)

    def _bundle(self) -> list[Bundle]:
        d = self.d
        links: dict[tuple, dict] = {}
        self.loops = [e["i"] for e in self.E if e["s"] == e["o"]]
        for e in self.E:
            if e["s"] == self.W or e["s"] == e["o"]:
                continue
            cls = "r" if e["layer"] == "층2" else "v" if e["layer"] != "층1" else "q" if e["guess"] else "f"
            links.setdefault((e["rel"], cls, e["role"]), {}).setdefault((e["s"], e["o"]), []).append(e["i"])
        out = []
        for (rel, cls, role), ls in links.items():
            ls = dict(ls)
            tail = (f" (신분 {d.N[role]['이름']})" if role else "") + (f" ({grade.label(e['grade'])})" if cls == "q" else "")
            while ls:
                g: dict[tuple, list] = {}
                for (s, o), es in ls.items():
                    g.setdefault((o, d.zone(s), True), []).append((s, es, (s, o)))
                    g.setdefault((s, d.zone(o), False), []).append((o, es, (s, o)))
                (hub, _, into), got = max(g.items(), key=lambda x: (len(x[1]), x[0][2], [-ord(c) for c in x[0][0]], x[0][1]))
                n = sum(len(es) for _, es, _ in got)
                out.append(Bundle(rel, cls, hub, [(x, es) for x, es, _ in got], into, rel + (f" {n}" if len(got) > 1 else "") + tail, tail))
                for *_, k in got:
                    del ls[k]
        zs: dict[str, list] = {}
        for o, es in self.seen.items():
            zs.setdefault(d.zone(o), []).extend(es)
        self.trunk = {}
        for z, es in zs.items():
            cnt: dict[str, int] = {}
            for e in es:
                cnt[e["rel"]] = cnt.get(e["rel"], 0) + 1
            self.trunk[z] = (", ".join(f"{k} {v}" for k, v in cnt.items()), [e["i"] for e in es])
        return out

    def num(self, es: list[int]) -> str:
        E = self.d.E
        return ", ".join((E[i]["no"] or (f"({E[i]['from']})" if E[i]["from"] else "번호 없음")) + ("*" if E[i]["why"] else "") for i in es)

    def _node(self, nid: str, w: int) -> dict:
        d, st = self.d, self.st
        r, inner = d.N[nid], w * U - 42
        be = self.seen.get(nid, [])
        side = any(e["el"] for e in be)
        dots: list[tuple[list, bool, str]] = [([e["i"]], e["guess"], e["el"]) for e in be]
        if not side and len(dots) > 3:
            dots = [([e["i"] for e in be if e["guess"] == g], g, str(sum(e["guess"] == g for e in be))) for g in (False, True) if any(e["guess"] == g for e in be)]
        dw = [2 * st.r + 14 + (tw(t, st.cell2) + 6 if t else 0) for *_, t in dots]
        tops = 0 if side or not dots else sum(dw) + 4
        it, y = [], 0.0
        lines = wrap(r["이름"], inner - tops, st.name)
        hz = f"({r['한자']})" if r["한자"] else ""
        for k, t in enumerate(lines):
            y += st.name * (1.0 if k == 0 else 1.18)
            it.append((0, y, t, st.name, "b"))
        if hz and tw(lines[-1], st.name) + tw(hz, st.hz) <= inner - tops:
            it.append((tw(lines[-1], st.name), y, hz, st.hz, "z"))
        elif hz:
            for t in wrap(r["한자"], inner - (tops if y < 2 * st.r + 20 else 0), st.hz):
                y += st.hz * 1.25
                it.append((0, y, t, st.hz, ""))
        sub = f"{d.kind(nid)} {nid}" + (f", {r['시기']}" if r["시기"] else "")
        for t in wrap(sub, inner, st.sub):
            y += st.sub * 1.55
            it.append((0, y, t, st.sub, "g"))
        x, tags, marks = tw(it[-1][2], st.sub) + 14, [], []
        for t in (["다른 짝"] if nid in self.marked else []) + (["검수"] if r.get(EXPERT) else []):
            a = tw(t, st.sub) + 18
            if x > 14 and x + a > inner:
                x, y = 0, y + st.sub * 1.65
            tags.append((x, y, a, t))
            x += a + 10
        if side:
            if x + sum(dw) > inner:
                y, x = y + st.sub * 1.65, 0
            rx = inner + 6
            for (es, g, t), a in reversed(list(zip(dots, dw))):
                marks.append((rx - st.r, y - st.cell2 * .36, es, g, t))
                rx -= a + 8
        else:
            rx = inner + 6
            for (es, g, t), a in reversed(list(zip(dots, dw))):
                marks.append((rx - st.r, st.name * .5, es, g, t))
                rx -= a
        h = max(4, -int(-(y + 24) // U))
        off = (h * U - y) / 2 - st.name * .06 - 2
        return {"w": w, "h": h, "off": off, "it": it, "tags": tags, "marks": marks}

    def _place(self) -> None:
        d, st = self.d, self.st
        by: dict[str, list[str]] = {}
        for n in self.nodes:
            if n != self.W:
                by.setdefault(d.zone(n), []).append(n)
        top = -int(-(st.title * 1.3 + 14) // U)
        self.T: dict[str, dict] = {}
        self.pref: dict[str, str] = {}
        lay: dict[str, tuple[int, int, list, str]] = {}
        deg: dict[str, int] = {}
        for b in self.bundles:
            for x, es in b.leaves:
                deg[x] = deg.get(x, 0) + len(es)
                deg[b.hub] = deg.get(b.hub, 0) + len(es)
        size = lambda n, w: self.T.setdefault(n, self._node(n, w))["h"]
        gap = 2 + self.loose

        def columns(cs: list[list[tuple[str, int, int, int]]], width: int, head: int = 1) -> tuple:
            out, high = [], 0
            for c in cs:
                y = top + head
                for k, (n, x, w, g) in enumerate(c):
                    y += g if k else 0
                    out.append((n, x, y))
                    y += size(n, w)
                high = max(high, y)
            return width, high + 1 + self.loose, out, "단"

        def rows(rs: list[list[tuple[str, int, int]]], width: int, head: int, g: int, foot: int, how: str) -> tuple:
            out, y = [], top + head
            for r in rs:
                h = max(size(n, w) for n, _, w in r)
                for n, _, w in r:
                    self.T[n]["h"] = h
                out += [(n, x, y) for n, x, _ in r]
                y += h + g
            return width, y - g + foot, out, how
        pair = lambda ns: [ns[i::2] for i in range(2)]
        reach = lambda ns, head: max([2, *(-int(-(tw(self.num(es), st.num) + 14 + 30 * head) // U) for b in self.bundles if len(b.leaves) > 1 for x, es in b.leaves if x in ns)])
        wl = WL
        if len(by.get("사람", ())) > 8 or len(by.get("인물", ())) > 4:
            wl = max(wl, 36 + 2 * reach({*by.get("사람", ()), *by.get("인물", ())}, 0))
        if by.get("복식"):
            wl = max(wl, 32 + reach(set(by["복식"]), 1) + 2)
        self.wl, two = wl, (3, wl - 18)
        for z, ns in by.items():
            if z in ("사람", "인물"):
                ns = sorted(ns, key=lambda n: (d.kind(n) == "신분", d.kind(n) == "신분" and deg.get(n, 0), n))
                if len(ns) <= (8 if z == "사람" else 4):
                    lay[z] = columns([[(n, 9, 19, gap) for n in ns]], wl)
                else:
                    lay[z] = columns([[(n, x, 15, gap) for n in c] for c, x in zip(pair(ns), two)], wl)
                    self.pref.update({n: s for c, s in zip(pair(ns), "RL") for n in c})
            elif z == "복식":
                fact = {x for b in self.bundles if b.cls in "fq" for x in ([b.hub] + [y for y, _ in b.leaves])}
                a, b2 = [n for n in ns if n in fact], [n for n in ns if n not in fact]
                if not (a and b2):
                    a, b2 = (ns, []) if len(ns) <= 4 else pair(ns)
                if b2:
                    self.pref.update(dict.fromkeys(ns, "L"))
                lay[z] = columns([[(n, 4, 14, gap) for n in a], [(n, wl - 14, 13, gap) for n in b2]], wl) if b2 else columns([[(n, 9, 19, gap) for n in a]], wl)
            elif z == "의례":
                hub = max(ns, key=lambda n: (deg.get(n, 0), len(self.seen.get(n, ())), [-ord(c) for c in n]))
                up = [x for b in self.bundles if b.hub == hub and b.into and b.rel == "부분" for x, _ in b.leaves if x in ns] \
                    + [b.hub for b in self.bundles if not b.into and b.rel == "부분" and b.hub in ns and any(x == hub for x, _ in b.leaves)]
                up = sorted(set(up) - {hub})
                rest = [n for n in ns if n != hub and n not in up]
                halves = lambda xs, mid: [[(n, x, 18) for n, x in zip(xs[i:i + 2], (2, 24) if len(xs[i:i + 2]) > 1 or not mid else (13,))] for i in range(0, len(xs), 2)]
                lay[z] = rows([*halves(up, True), [(hub, 11, 22)], *halves(rest, False)], WC, 1, 4 + self.loose, 2, "단")
            elif z == "사건":
                ns = sorted(ns, key=lambda n: (d.kind(n) != "사료 기준", -deg.get(n, 0), n))
                lay[z] = rows([[(n, *((2, 40) if d.kind(n) == "사료 기준" else (7, 30)))] for n in ns], WC, 1, 5 + self.loose, 2, "단")
            elif z in ("기록", "씬"):
                lay[z] = rows([[(n, x, 18) for n, x in zip(ns[i:i + 2], (2, 24))] for i in range(0, len(ns), 2)] if len(ns) > 1 else [[(ns[0], 12, 20)]], WC, 1, 4 + self.loose, 2, "단")
            elif z == "장소":
                lay[z] = self._places(ns, columns)
            else:
                n = 3 if len(ns) in (3, 5, 6) or len(ns) > 6 else 2
                w, xs = (14, (2, 18, 34)) if n == 3 else (20, (4, 26))
                lay[z] = rows([[(m, x, w) for m, x in zip(ns[i:i + n], xs)] for i in range(0, len(ns), n)], WR, 3, 7 + self.loose, 4, "줄")
        self._scene_box()
        gaps = [{"": 5}.get(z, 4) + self.loose for z in ("", "x")]
        cols, high = [], 0
        for c in COLS:
            zs = [z for z in c if z == "" or z in lay]
            hs = [self.sh if z == "" else lay[z][1] for z in zs]
            gs = [gaps[0] if "" in p else gaps[1] for p in zip(zs, zs[1:])]
            cols.append((zs, hs, gs))
            high = max(high, sum(hs) + sum(gs))
        self.Z, self.P, self.how = {}, {}, {}
        wide = (wl if any(z in lay for z in COLS[0]) else 0, WC, WR if any(z in lay for z in COLS[2]) else 0)
        x = st.edge
        for (zs, hs, gs), cw in zip(cols, wide):
            if not cw:
                continue
            slack = high - sum(hs) - sum(gs)
            more = min(8, slack // len(gs)) if gs else 0
            y = 1
            for k, z in enumerate(zs):
                if z == "":
                    self.P[self.W] = (x + (cw - st.scene_w) // 2, y, st.scene_w, self.sh)
                else:
                    w, h, ns, how = lay[z]
                    self.Z[z], self.how[z] = (x, y, w, h), how
                    for n, a, b in ns:
                        self.P[n] = (x + a, y + b, self.T[n]["w"], self.T[n]["h"])
                y += hs[k] + (gs[k] + more if k < len(gs) else 0)
            x += cw + self.gut
        self.gw, self.gh, self.top = x - self.gut + st.edge, high + 2, top

    def _places(self, ns: list[str], columns) -> tuple:
        up: dict[str, str] = {}
        for b in self.bundles:
            for x, _ in b.leaves:
                s, o = (x, b.hub) if b.into else (b.hub, x)
                a, p = (s, o) if b.rel == "안에 있음" else (o, s) if b.rel == "부분" else ("", "")
                if a in ns and p in ns and a not in up:
                    up[a] = p
        kids: dict[str, list] = {}
        for a, p in up.items():
            kids.setdefault(p, []).append(a)
        leafy = {p: sorted(k for k in ks if k not in kids) for p, ks in kids.items()}
        inner = {k for ks in leafy.values() for k in ks}
        blocks = [[(n, 0, 18), *((k, 4, 16) for k in leafy.get(n, ()))] for n in sorted(ns) if n not in inner]
        blocks.sort(key=lambda b: (len(b) == 1 and b[0][0] not in up and b[0][0] not in kids, 0))
        low = 3 if self.st.lab < 40 else 4
        a, b2, ha, hb = [], [], 0, 0
        for b in blocks:
            h = sum(self._node(n, w)["h"] + 3 for n, _, w in b) + 2
            left = ha <= hb
            (a if left else b2).extend((n, (4 if left else 28) + dx, w, (low if k else 4) + self.loose) for k, (n, dx, w) in enumerate(b))
            ha, hb = (ha + h, hb) if left else (ha, hb + h)
        return columns([a, b2], WR, 1)

    def _scene_box(self) -> None:
        st, r, w = self.st, self.scene, self.st.scene_w * U
        self.stitle = wrap(r["이름"], w - 60, st.scene)
        if len(self.stitle) > 1 and tw(self.stitle[-1], st.scene) < w * .3:
            self.stitle = wrap(r["이름"], max(tw(r["이름"], st.scene) / len(self.stitle) * 1.25, w * .4), st.scene)
        short = [(k, (r.get(k) or "").split("(")[0].strip()) for k in golden.CELLS]
        cw = max(tw(t, s) for a, b in short for t, s in ((a, st.cell), (b, st.cell2))) + 14
        per = next((n for n in (9, 5, 3) if n * (cw + 6) <= w - 40), 3)
        cw = (w - 40) / per - 6 if per == 9 else min(cw + 40, (w - 40) / per - 6)
        self.cells = [(k, v, j % per, j // per) for j, (k, v) in enumerate(short)]
        self.cw, self.per, self.cellh = cw, per, st.cell + st.cell2 + 30
        self.ty = 20 + st.sub * 1.2
        self.cy = self.ty + len(self.stitle) * st.scene * 1.28 + st.sub * 1.9 + 14
        self.sh = -int(-(self.cy + -(-9 // per) * (self.cellh + 8) + 14) // U)

    def _route(self, split: bool) -> None:
        st = self.st
        order = [(z, es) for z, (_, es) in self.trunk.items()]
        c = lambda n: (self.P[n][0] + self.P[n][2] / 2, self.P[n][1] + self.P[n][3] / 2)
        for z in [z for z, how in self.how.items() if how == "줄"]:
            bs = sorted((b for b in self.bundles if len(b.leaves) > 1 and self.d.zone(b.leaves[0][0]) == z), key=lambda b: (c(b.hub)[1], b.hub, b.rel, b.cls))
            for k, b in enumerate(bs if len(bs) > 1 else ()):
                b.side = "T" if k < len(bs) // 2 else "B"

        def far(b: Bundle) -> float:
            return min(abs(c(x)[0] - c(b.hub)[0]) + abs(c(x)[1] - c(b.hub)[1]) for x, _ in b.leaves)
        todo = sorted(self.bundles, key=lambda b: (far(b) - (6 if len(b.leaves) > 1 else 0), b.hub, b.rel, b.cls, b.leaves[0][0]))
        best = None
        for turn in range(5 if split else 3):
            bad = self._try(order, todo)
            if best is None or len(bad) < best[0]:
                best = (len(bad), [(b, b.paths, b.nums, b.label) for b in todo], self.wide, self.textbox, bad)
            if not bad:
                break
            again = [b for b in todo if any(b is x for x, _ in bad)]
            if not again:
                break
            rest = [b for b in todo if not any(b is x for x in again)]
            if split:
                lost = [b for b, why in bad if why == "길" and isinstance(b, Bundle) and len(b.leaves) > 1]
                again = [y for b in again for y in ([Bundle(b.rel, b.cls, b.hub if b.into else x, [(x if b.into else b.hub, es)], True, b.rel + b.tail, b.tail) for x, es in b.leaves] if any(b is x for x in lost) else [b])]
            elif todo[:len(again)] == again:
                again = again[::-1]
            todo = again + rest
        _, keep, self.wide, self.textbox, bad = best
        for b, *x in keep:
            b.paths, b.nums, b.label = x
        self.bundles = [b for b, *_ in keep]
        self.lost = list(self.loops)
        for b, why in bad:
            es = [i for _, xs in b.leaves for i in xs] if isinstance(b, Bundle) else b[1]
            if why == "길":
                self.lost += es
            name = b.text if isinstance(b, Bundle) else f"층3({ZONE[b[0]]})"
            self.problems.append(f"{'선의 길을' if why == '길' else '이름표의 자리를'} 찾지 못함: {name} (진술 {self.num(es)})")
        if self.loops:
            self.problems.append(f"자기 자신을 잇는 관계라 선으로 그리지 않음: 진술 {self.num(self.loops)}")

    def _try(self, trunks: list, todo: list[Bundle]) -> list:
        gw, gh = self.gw, self.gh
        n = gw * gh
        self.block, self.use, self.xc, self.near, self.zid = bytearray(n), bytearray(n), [0] * n, [0] * n, bytearray(n)
        self.textbox: list[tuple] = []
        for y in range(gh):
            for x in range(gw):
                if x < 1 or y < 1 or x > gw - 2 or y > gh - 2:
                    self.block[y * gw + x] = 1
        self.zno = {}
        for k, (z, (x, y, w, h)) in enumerate(self.Z.items(), 1):
            self.zno[z] = k
            for j in range(y, y + h + 1):
                self.zid[j * gw + x:j * gw + x + w + 1] = bytes([k]) * (w + 1)
            self._shut((x * U + 16, y * U + 6, x * U + 34 + tw(ZONE[z], self.st.title), y * U + 18 + self.st.title), f"구역 {z}")
        for a, (x, y, w, h) in self.P.items():
            for j in range(y, y + h + 1):
                self.block[j * gw + x:j * gw + x + w + 1] = b"\1" * (w + 1)
        bad: list = []
        self.wide = self._trunks(trunks, bad)
        for b in todo:
            if not self._bundle_path(b):
                b.paths, b.nums, b.label = [], [], None
                bad.append((b, "길"))
            elif b.label is None:
                bad.append((b, "이름표"))
        return bad

    def _shut(self, r: tuple, who: str, pad: float = 5) -> None:
        self.textbox.append((r, who))
        for p in self._pts(r, pad):
            self.block[p] = 1

    def _pts(self, r: tuple, pad: float = 5) -> list[int]:
        x0, y0, x1, y1 = -int(-(r[0] - pad) // U), -int(-(r[1] - pad) // U), int((r[2] + pad) // U), int((r[3] + pad) // U)
        return [y * self.gw + x for y in range(max(0, y0), min(self.gh - 1, y1) + 1) for x in range(max(0, x0), min(self.gw - 1, x1) + 1)]

    def _free(self, r: tuple) -> bool:
        if r[0] < U or r[2] > (self.gw - 1) * U or r[1] < 0:
            return False
        return not any(self.block[p] or self.use[p] for p in self._pts(r)) and not any(self.use[p] and self.xc[p] == WIDE for p in self._pts(r, 14)) and not any(r[0] < q[2] and q[0] < r[2] and r[1] < q[3] and q[1] < r[3] for q, _ in self.textbox)

    def _ports(self, box: tuple, sides: str, long: dict, num: str = "", head: bool = False) -> list[dict]:
        x, y, w, h = box
        gw, st, out = self.gw, self.st, []
        for s in sides:
            v = SIDE[s]
            dx, dy = DIR[v]
            m = long["LR" if dx else "TB"]
            for k in range(1, (h if dx else w)):
                px, py = (x + (w if dx > 0 else 0), y + k) if dx else (x + k, y + (h if dy > 0 else 0))
                ex, ey = px + dx * m, py + dy * m
                if not (1 <= ex <= gw - 2 and 0 <= ey <= self.gh - 1):
                    continue
                stub = [(py + dy * i) * gw + px + dx * i for i in range(1, m + 1)]
                if any(self.block[p] or self.use[p] for p in stub):
                    continue
                r = None
                if num:
                    a = tw(num, st.num)
                    if dx:
                        mid = px * U + dx * (34 + a / 2) if head else (px + ex) / 2 * U
                        r = (mid - a / 2, py * U - 11 - st.num * .8, mid + a / 2, py * U - 11 + st.num * .12)
                        if not self._free(r):
                            continue
                    else:
                        mid = (py + dy * (m + (1.1 if head else 0)) / 2) * U
                        for x0 in (px * U + 10, px * U - 10 - a):
                            r = (x0, mid - st.num * .42, x0 + a, mid + st.num * .5)
                            if self._free(r):
                                break
                        else:
                            continue
                out.append({"p": ey * gw + ex, "v": v, "stub": [py * gw + px, *stub], "r": r, "s": s, "c": m * STEP + abs(2 * k - (h if dx else w)) * (12 if num else 3 if dx else 2)})
        return out

    def _search(self, starts: list[dict], goals: dict[int, list], zp: list[int], dash: bool = False) -> tuple | None:
        gw, block, use, xc, near, zid = self.gw, self.block, self.use, self.xc, self.near, self.zid
        if not starts or not goals:
            return None
        xs, ys = [p % gw for p in goals], [p // gw for p in goals]
        x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)

        def h(p: int) -> int:
            x, y = p % gw, p // gw
            return ((x0 - x if x < x0 else x - x1 if x > x1 else 0) + (y0 - y if y < y0 else y - y1 if y > y1 else 0)) * STEP
        move = (1, gw, -1, -gw)
        heap, seen, cost = [], {}, {}
        k = 0
        for a in starts:
            s = a["p"] * 4 + a["v"]
            if a["c"] < cost.get(s, 1 << 60):
                cost[s], seen[s] = a["c"], (None, a)
                heapq.heappush(heap, (a["c"] + h(a["p"]), k, a["c"], s))
                k += 1
        while heap:
            self.work += 1
            _, _, g, s = heapq.heappop(heap)
            if s < 0:
                s, goal = seen[s]
                path = []
                while s is not None:
                    path.append(s >> 2)
                    s, a = seen[s]
                return path[::-1], a, goal, g
            if g > cost.get(s, 1 << 60):
                continue
            p, v = s >> 2, s & 3
            if p in goals:
                for gv, gc, goal in goals[p]:
                    if gv >= 0 and gv == (v + 2) % 4 or (use[p] and gv != v):
                        continue
                    k += 1
                    c = g + gc + (TURN if gv >= 0 and gv != v else 0)
                    seen[-k] = (s, goal)
                    heapq.heappush(heap, (c, k, c, -k))
                if any(x[0] < 0 for x in goals[p]):
                    continue
            for t in ((v, (v + 1) % 4, (v + 3) % 4) if not use[p] else (v,)):
                q = p + move[t]
                if block[q]:
                    continue
                u = use[q]
                if u == 3 or (u == 1 and t in (0, 2)) or (u == 2 and t in (1, 3)):
                    continue
                c = g + STEP + (TURN if t != v else 0) + (xc[q] if u else near[q]) + zp[zid[q]]
                ns = q * 4 + t
                if c < cost.get(ns, 1 << 60):
                    cost[ns], seen[ns] = c, (s, None)
                    k += 1
                    heapq.heappush(heap, (c + h(q), k, c, ns))
        return None

    def _mark(self, path: list[int], cross: int) -> None:
        gw = self.gw
        for k, p in enumerate(path):
            a, b = path[k - 1] if k else None, path[k + 1] if k + 1 < len(path) else None
            v = 3 if a is None or b is None else 1 if abs(a - b) == 2 else 2 if abs(a - b) == 2 * gw else 3
            self.use[p] = v if not self.use[p] or self.use[p] == v else 3
            self.xc[p] = cross
            for q in (p - 1, p + 1, p - gw, p + gw):
                if 0 <= q < len(self.near):
                    self.near[q] = NEAR

    def _trunks(self, trunks: list, bad: list) -> list:
        out, trees = [], {}
        hub = self.P[self.W]
        zp = [0] + [100000] * len(self.Z)
        mid = lambda z: abs(self.Z[z][0] + self.Z[z][2] / 2 - hub[0] - hub[2] / 2) + abs(self.Z[z][1] + self.Z[z][3] / 2 - hub[1] - hub[3] / 2)
        for z, es in sorted(trunks, key=lambda x: (mid(x[0]), x[0])):
            x, y, w, h = self.Z[z]
            off = x + w / 2 - hub[0] - hub[2] / 2
            tree = trees.setdefault(0 if abs(off) <= 5 else 1 if off > 0 else -1, {})
            ports = [p for p in self._ports((x, y, w, h), "RLTB", {"LR": 3, "TB": 3})
                     if (3 <= (p["stub"][0] % self.gw) - x <= w - 3 or p["s"] in "LR") and (1 <= p["stub"][0] // self.gw - y <= h - 1 or p["s"] in "TB")]
            for p in ports:
                p["c"] = p["c"] // 4 + (0 if (p["s"] in "LR") == (abs(off) > 5) else 400)
            goals: dict[int, list] = {}
            for g in self._ports(hub, "TB" if abs(off) <= 5 else "LR", {"LR": 1, "TB": 1}):
                goals.setdefault(g["p"], []).append(((g["v"] + 2) % 4, g["c"], g))
            for p in tree:
                goals.setdefault(p, []).append((-1, 0, None))
            got = self._search(ports, goals, zp)
            if got is None:
                bad.append(((z, es), "길"))
                continue
            path, a, goal, _ = got
            pts = a["stub"][:-1] + path + (goal["stub"][::-1][1:] if goal else [])
            if goal is None:
                p = pts[-1]
                while p in tree and tree[p] is not None:
                    p = tree[p]
                    pts.append(p)
            for p, q in zip(pts[1:], pts[2:]):
                tree.setdefault(p, q)
            for p in pts[1:4]:
                tree.pop(p, None)
            tree.pop(pts[-1], None)
            cut = len(a["stub"][:-1] + path) if goal is None else len(pts)
            out.append([z, es, pts, None, cut])
        for t in out:
            self._mark(t[2][1:], WIDE)
        for t in out:
            t[3] = self._label([(t[2][:t[4]], 0)], self.trunk[t[0]][0], {self.zno[t[0]]}, fat=13)
            if t[3] is None:
                bad.append(((t[0], t[1]), "이름표"))
        return out

    def _bundle_path(self, b: Bundle) -> bool:
        keep = (self.block, self.use, self.xc, self.near, self.textbox)
        first = None
        for way in ("", "TB", "LR"):
            self.block, self.use, self.xc, self.near, self.textbox = (x[:] for x in keep)
            done = self._bundle_way(b, way)
            got = (done, b.paths, b.nums, b.label, (self.block, self.use, self.xc, self.near, self.textbox))
            if first is None or done > first[0] or (done and b.label and not first[3]):
                first = got
            if done and b.label or not done and way:
                break
        done, b.paths, b.nums, b.label, now = first
        self.block, self.use, self.xc, self.near, self.textbox = now if done else keep
        return done

    def _bundle_way(self, b: Bundle, way: str) -> bool:
        st, gw = self.st, self.gw
        comb = len(b.leaves) > 1
        zones = {self.zno.get(self.d.zone(x), 0) for x in [b.hub, *(y for y, _ in b.leaves)] if x != self.W}
        zp = [0] + [0 if k in zones else ALIEN for k in range(1, len(self.Z) + 1)]
        box = [self.P[x] for x, _ in b.leaves]
        z = self.d.zone(b.leaves[0][0])
        sides = way or ("RLTB" if not comb or z == "장소" else "TB" if self.how.get(z) == "줄" else "LR")
        hc = (self.P[b.hub][0] + self.P[b.hub][2] / 2, self.P[b.hub][1] + self.P[b.hub][3] / 2)
        near = sorted(range(len(box)), key=lambda k: (abs(box[k][0] + box[k][2] / 2 - hc[0]) + abs(box[k][1] + box[k][3] / 2 - hc[1]), k))
        tree: dict[int, int] = {}
        b.paths, b.nums, b.label = [None] * len(box), [None] * len(box), None
        hubs = self._ports(self.P[b.hub], "RLTB", {"LR": 2 if b.into else 1, "TB": 2 if b.into else 1})
        goals: dict[int, list] = {}
        for g in hubs:
            goals.setdefault(g["p"], []).append(((g["v"] + 2) % 4, g["c"], g))
        end: list[int] = []
        head = not b.into
        wide = max(tw(self.num(es), st.num) for _, es in b.leaves)
        long = {"LR": max(2, -int(-(wide + 14 + (30 if head else 0)) // U)), "TB": max(2, -int(-(st.num + 6 + (28 if head else 0)) // U))} if comb \
            else {"LR": 2 if head else 1, "TB": 2 if head else 1}
        for k in near:
            num = self.num(b.leaves[k][1]) if comb else ""
            pref = (b.side or self.pref.get(b.leaves[k][0], "")) if comb and not way else ""
            for ss in dict.fromkeys(x for x in (pref, sides, "RLTB") if x):
                ports = [p for p in self._ports(box[k], ss, long, num, head) if not any(q in tree for q in p["stub"][:-1]) and (p["p"] not in tree or p["p"] in goals)
                         and not (p["r"] and any(q in tree for q in self._pts(p["r"])))]
                got = self._search(ports, goals, zp)
                while got and got[1]["r"] and (over := set(self._pts(got[1]["r"]))) and any(q in over for q in got[0]):
                    ports = [p for p in ports if p is not got[1]]
                    got = self._search(ports, goals, zp)
                if got:
                    break
            else:
                return False
            path, a, goal, _ = got
            pts = a["stub"][:-1] + path
            if goal is not None:
                pts += goal["stub"][::-1][1:]
                end = goal["stub"]
                if comb and len(sides) == 2 and not pref:
                    sides = a["s"]
            cut = len(pts)
            if goal is None:
                p = pts[-1]
                while p in tree:
                    p = tree[p]
                    pts.append(p)
            b.paths[k] = pts
            for p, q in zip(pts[:cut], pts[1:]):
                tree.setdefault(p, q)
            if a["r"]:
                b.nums[k] = (a["r"], num)
                self._shut(a["r"], f"번호 {num}")
            hold = {q for x in b.paths if x for q in x[:len(a["stub"]) - 1]} | set(end)
            goals = {p: [(-1, 0, None)] for p in tree if p not in hold and not self.use[p]}
            if not goals:
                goals = {end[-1]: [(-1, 0, None)]}
        for pts in b.paths:
            self._mark(pts[1:-1], CROSS)
        joints: dict[int, set] = {}
        for pts in b.paths:
            for p, q in zip(pts, pts[1:]):
                joints.setdefault(q, set()).add(p)
        for m in b.nums:
            for p in self._pts(m[0], 14) if m else ():
                self.block[p] = 1
        for p, xs in joints.items():
            if len(xs) > 1:
                self.use[p] = 3
        runs = [(pts, k) for k, pts in enumerate(b.paths)]
        if comb:
            share = {}
            for pts in b.paths:
                for p in pts:
                    share[p] = share.get(p, 0) + 1
            full = [p for p in b.paths[near[0]] if share[p] == len(b.paths)]
            most = [p for p in b.paths[near[0]] if share[p] > 1]
            runs = [(full, 0), (most, 150), *((pts, 400) for pts in b.paths)]
            b.label = self._label(runs, b.text, zones)
        else:
            b.label = self._label([(b.paths[0], 0)], b.text, zones, self.num(b.leaves[0][1]))
        return True

    def _label(self, runs: list, t: str, zones: set, num: str = "", fat: int = 0) -> tuple | None:
        fs, gw = self.st.lab, self.gw
        a = tw(t, fs)
        full = a + (12 + tw(num, self.st.num) if num else 0)
        best = None
        own = {p for pts, _ in runs for p in pts}
        for pts, more in runs:
            n = len(pts)
            for k, p in enumerate(pts):
                if not 0 < k < n - 1:
                    continue
                x, y = p % gw * U, p // gw * U
                flat = abs(pts[k + 1] - p) == 1 and abs(p - pts[k - 1]) == 1
                tall = abs(pts[k + 1] - p) == gw and abs(p - pts[k - 1]) == gw
                spot = [(x - full / 2, y - 13 - fat, 0), (x - full / 2, y + fs + 4 + fat, 25)] if flat \
                    else [(x + 16 + fat, y + fs * .36, 10), (x - 16 - fat - full, y + fs * .36, 20)] if tall else []
                for x0, y0, c in spot:
                    r = (x0, y0 - fs * .82, x0 + full, y0 + fs * .16)
                    c += more + (abs(k - n / 2) * 2 if num else k * 2)
                    if best is not None and c >= best[0]:
                        continue
                    for z, (zx, zy, zw, zh) in self.Z.items():
                        q = (zx * U - 12, zy * U - 12, (zx + zw) * U + 12, (zy + zh) * U + 12)
                        if r[0] < q[2] and q[0] < r[2] and r[1] < q[3] and q[1] < r[3]:
                            inside = q[0] < r[0] and r[2] < q[2] and q[1] < r[1] and r[3] < q[3]
                            c += (0 if self.zno[z] in zones else 80) if inside else 300
                    if (best is None or c < best[0]) and self._free(r):
                        c += 150 * any(self.use[p] and p not in own for p in self._pts(r, 20))
                        if best is not None and c >= best[0]:
                            continue
                        best = (c, x0, y0, r)
        if best is None:
            return None
        _, x0, y0, r = best
        self._shut(r, t, 20)
        return t, x0, y0, x0 + a + 12, num, r

    def lines(self) -> list[tuple[str, list[int], list[tuple[float, float]], bool]]:
        out = []
        xy = lambda p: (p % self.gw * U, p // self.gw * U)
        for z, es, pts, *_ in self.wide:
            q = [xy(p) for p in pts]
            a, b = q[0], q[1]
            half = 12
            q[0] = (a[0] + (half if b[0] > a[0] else -half if b[0] < a[0] else 0), a[1] + (half if b[1] > a[1] else -half if b[1] < a[1] else 0))
            out.append(("w", es, _bends(q[::-1]), True))
        for b in self.bundles:
            flow: dict[tuple, list] = {}
            for (_, es), pts in zip(b.leaves, b.paths or ()):
                for e in zip(pts, pts[1:]):
                    flow.setdefault(e, []).extend(es)
            for k, (_, es) in enumerate(b.leaves if b.paths else ()):
                pts = b.paths[k]
                run, cur = [pts[0]], None
                for e in zip(pts, pts[1:]):
                    f = flow.get(e)
                    if f is None:
                        break
                    if cur is not None and f != cur:
                        out.append(self._piece(b, cur, run, run[0] == pts[0], False))
                        run = [e[0]]
                    run.append(e[1])
                    cur = f
                if len(run) > 1:
                    out.append(self._piece(b, cur, run, run[0] == pts[0], run[-1] == pts[-1]))
                for e in zip(pts, pts[1:]):
                    flow.pop(e, None)
        return out

    def _piece(self, b: Bundle, es: list, run: list, first: bool, last: bool) -> tuple:
        q = _bends([(p % self.gw * U, p // self.gw * U) for p in run])
        return (b.cls, list(es), q if b.into else q[::-1], (last if b.into else first))

    def draw(self, x0: float, y0: float, key: str) -> str:
        d, st, o = self.d, self.st, []
        o.append(f'<g transform="translate({x0:g} {y0:g})">')
        for z, (x, y, w, h) in self.Z.items():
            o.append(rect(x * U - 12, y * U - 12, w * U + 24, h * U + 24, "#F7F7F5", "#B9B9B4", 2.5, 14))
            o.append(text(x * U + 24, y * U + 8 + st.title * .86, ZONE[z] if z != "인물" or all(d.kind(n) == "인물" for n in self.nodes if d.zone(n) == z) else "인물과 단체", st.title, "b"))
        for cls, es, pts, head in sorted(self.lines(), key=lambda x: x[0] != "w"):
            o.append(f'<path d="{_round(pts)}" class="{cls} e" data-es="{" ".join(map(str, es))}"' + (f' marker-end="url(#{ARROW[cls]}{key})"' if head else "") + "/>")
        for n in [self.W, *(n for n in self.nodes if n != self.W)]:
            o.append(self._draw_node(n))
        for b in self.bundles:
            es = [i for _, xs in b.leaves for i in xs]
            for (_, xs), m in zip(b.leaves, b.nums):
                if m:
                    o.append(text(m[0][0], m[0][3] - st.num * .12, m[1], st.num, "lab lz e", extra=f' data-es="{" ".join(map(str, xs))}"'))
            if b.label:
                t, x, y, nx, num, _ = b.label
                a = f' data-es="{" ".join(map(str, es))}"'
                o.append(text(x, y, t, st.lab, "lab e", extra=a) + (text(nx, y, num, st.num, "lab e", extra=a) if num else ""))
        for z, es, _, lb, _ in self.wide:
            if lb:
                o.append(text(lb[1], lb[2], lb[0], st.lab, "lab e", extra=f' data-es="{" ".join(map(str, es))}"'))
        o.append("</g>")
        return "".join(o)

    def _draw_node(self, n: str) -> str:
        d, st = self.d, self.st
        x, y, w, h = (v * U for v in self.P[n])
        o = [f'<g class="n" data-n="{esc(n)}">']
        k = d.color(n)
        if n == self.W:
            o.append(rect(x, y, w, h, "#FFF6F2", k, 6, 10))
            t = f"씬 {n}"
            o.append(text(x + w / 2, y + self.ty, t, st.sub * 1.15, "g", "middle"))
            if d.N[n].get(EXPERT):
                o.append(self._tag(x + w / 2 + tw(t, st.sub * 1.15) / 2 + 14, y + self.ty, "검수"))
            for j, t in enumerate(self.stitle):
                o.append(text(x + w / 2, y + self.ty + (j + 1) * st.scene * 1.28 - st.scene * .1, t, st.scene, "b", "middle"))
            o.append(text(x + w / 2, y + self.cy - 14, "장면 요소", st.sub, "g", "middle"))
            left = x + (w - self.per * (self.cw + 6) + 6) / 2
            for a, v, i, j in self.cells:
                bx, by, ok = left + i * (self.cw + 6), y + self.cy + j * (self.cellh + 8), v == "있음"
                o.append(rect(bx, by, self.cw, self.cellh, "#fff", k if ok else "#8a8a8a", 3, 6, "" if ok else ' stroke-dasharray="7 6"'))
                o.append(text(bx + self.cw / 2, by + st.cell + 8, a, st.cell, "", "middle") + text(bx + self.cw / 2, by + st.cell + st.cell2 + 15, v, st.cell2, "g", "middle"))
        else:
            t = self.T[n]
            big = len([1 for b in self.bundles if b.hub == n and len(b.leaves) > 1]) > 1
            o.append(rect(x, y, w, h, "#fff", "#1c1c1c" if big else "#6f6f6f", 5 if big else 2.5) + f'<rect x="{x}" y="{y}" width="14" height="{h}" rx="4" fill="{k}"/>')
            for dx, dy, s, fs, c in t["it"]:
                o.append(text(x + 30 + dx, y + t["off"] + dy, s, fs, "" if c == "z" else c))
            for dx, dy, _, s in t["tags"]:
                o.append(self._tag(x + 30 + dx, y + t["off"] + dy, s))
            for dx, dy, es, g, s in t["marks"]:
                cx, cy = x + 30 + dx, y + t["off"] + dy
                o.append(f'<circle cx="{cx:g}" cy="{cy:g}" r="{st.r}" fill="{"#fff" if g else COL["씬"]}" stroke="{COL["씬"]}" stroke-width="5" class="e" data-es="{" ".join(map(str, es))}"/>')
                if s:
                    o.append(text(cx - st.r - 8, cy + st.cell2 * .36, s, st.cell2, "", "end"))
        return "".join(o) + "</g>"

    def _tag(self, x: float, y: float, t: str) -> str:
        fs = self.st.sub * .95
        return tag(x, y, t, fs, tw(t, self.st.sub) + 14)

    def check(self) -> list[str]:
        out = []
        box = {n: tuple(v * U for v in (x, y, x + w, y + h)) for n, (x, y, w, h) in self.P.items()}
        hit = lambda a, b: a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]
        name = lambda n: f"{self.d.N[n]['이름']}({n})"
        ids = list(box)
        out += [f"자리 없는 노드: {name(n)}" for n in self.nodes if n not in box]
        out += [f"노드가 겹침: {name(a)}, {name(b)}" for k, a in enumerate(ids) for b in ids[k + 1:] if hit(box[a], box[b])]
        zone = {z: tuple(v * U for v in (x, y, x + w, y + h)) for z, (x, y, w, h) in self.Z.items()}
        out += [f"구역을 넘침: {name(n)}" for n in ids if n != self.W and not (zone[self.d.zone(n)][0] <= box[n][0] and box[n][2] <= zone[self.d.zone(n)][2]
                and zone[self.d.zone(n)][1] <= box[n][1] and box[n][3] <= zone[self.d.zone(n)][3])]
        zs = list(zone)
        out += [f"구역이 겹침: {a}, {b}" for k, a in enumerate(zs) for b in zs[k + 1:] if hit(zone[a], zone[b])]
        out += [f"구역이 씬과 겹침: {z}" for z in zs if hit(zone[z], box[self.W])]
        for n, t in self.T.items():
            w = t["w"] * U - 24
            if any(30 + dx + tw(s, fs) > w + 14 for dx, _, s, fs, _ in t["it"]) or t["it"][-1][1] + t["off"] > t["h"] * U - 4:
                out.append(f"글이 노드를 넘침: {name(n)}")
        segs = []
        for k, (cls, es, pts, _) in enumerate(self.lines()):
            for (ax, ay), (bx, by) in zip(pts, pts[1:]):
                r = (min(ax, bx), min(ay, by), max(ax, bx), max(ay, by))
                segs.append((r, "w" if cls == "w" else (es[0], cls), es))
                for n, q in box.items():
                    if r[0] < q[2] - 1 and q[0] + 1 < r[2] and r[1] < q[3] - 1 and q[1] + 1 < r[3] or (r[0] == r[2] and q[0] < r[0] < q[2] and r[1] < q[3] - 1 and q[1] + 1 < r[3]) \
                            or (r[1] == r[3] and q[1] < r[1] < q[3] and r[0] < q[2] - 1 and q[0] + 1 < r[2]):
                        out.append(f"선이 노드를 지남: 진술 {self.num(es)}, {name(n)}")
        owner = {}
        for k, b in enumerate(self.bundles):
            for _, es in b.leaves:
                owner.update(dict.fromkeys(es, k))
        own = lambda s: "w" if s[1] == "w" else owner[s[1][0]]
        for k, a in enumerate(segs):
            for b in segs[k + 1:]:
                if own(a) == own(b):
                    continue
                p, q = a[0], b[0]
                if p[0] == p[2] == q[0] == q[2] and p[1] < q[3] and q[1] < p[3] or p[1] == p[3] == q[1] == q[3] and p[0] < q[2] and q[0] < p[2]:
                    out.append(f"선이 겹침: 진술 {self.num(a[2])} / {self.num(b[2])}")
        for k, (r, t) in enumerate(self.textbox):
            out += [f"글자가 겹침: {t} / {u}" for q, u in self.textbox[k + 1:] if hit(r, q)]
            out += [f"글자가 노드에 닿음: {t}, {name(n)}" for n, q in box.items() if hit(r, q)]
            out += [f"선이 글자를 지남: {t} (진술 {self.num(s[2])})" for s in segs if hit(r, tuple(v + (9 if s[1] == "w" else 1) * (-1 if j < 2 else 1) for j, v in enumerate(s[0])))]
        drawn = {i for _, es, _, _ in self.lines() for i in es} | {i for es in self.seen.values() for i in (e["i"] for e in es)}
        miss = {e["i"] for e in self.E} - drawn - set(self.lost)
        if miss:
            out.append(f"그림에 없는 관계: 진술 {self.num(sorted(miss))}")
        return list(dict.fromkeys(out))


def tag(x: float, y: float, t: str, fs: float, w: float) -> str:
    dark = t == "검수"
    return rect(x, y - fs * 1.0, w, fs * 1.34, "#1c1c1c" if dark else "#fff", "#1c1c1c", 2, 5) + \
        f'<text x="{x + w / 2:g}" y="{y:g}" font-size="{fs:g}" class="b" text-anchor="middle"' + (' style="fill:#fff"' if dark else "") + f">{t}</text>"


def _bends(q: list) -> list:
    return [q[0], *(b for a, b, c in zip(q, q[1:], q[2:]) if not (a[0] == b[0] == c[0] or a[1] == b[1] == c[1])), q[-1]]


def _round(pts: list, rnd: float = 14) -> str:
    d = f"M{pts[0][0]:g},{pts[0][1]:g}"
    sg = lambda v: (v > 0) - (v < 0)
    for (ax, ay), (bx, by), (cx, cy) in zip(pts, pts[1:], pts[2:]):
        r = min(rnd, max(abs(bx - ax), abs(by - ay)) / 2, max(abs(cx - bx), abs(cy - by)) / 2)
        d += f" L{bx - sg(bx - ax) * r:g},{by - sg(by - ay) * r:g} Q{bx:g},{by:g} {bx + sg(cx - bx) * r:g},{by + sg(cy - by) * r:g}"
    return d + f" L{pts[-1][0]:g},{pts[-1][1]:g}"


def figure(d: Data, page: tuple, st: Style, more: int = 0) -> Figure:
    best, work = None, 0
    for loose, split in ((0, False), (1, False), (3, True), (5, True)):
        f = Figure(d, *page, st, st.gut + more + 2 * loose, loose, split)
        bad = f.problems + f.check()
        if best is None or len(bad) < len(best[1]):
            best = (f, bad)
        work += f.work
        if len(bad) == bool(f.loops) or work > MAX_WORK:
            break
    best[0].problems = best[1]
    return best[0]


def _legend(d: Data, w: float) -> tuple[float, str]:
    fs, o, y = 26, [], 46.0
    line = lambda c: lambda x, y: f'<path d="M{x:g},{y - 9:g}H{x + 104:g}" class="{c}" marker-end="url(#{ARROW[c]})"/>'
    dot = lambda g: lambda x, y: f'<circle cx="{x + 12:g}" cy="{y - 9:g}" r="11" fill="{"#fff" if g else COL["씬"]}" stroke="{COL["씬"]}" stroke-width="5"/>'
    box = lambda t: lambda x, y: tag(x, y - 2, t, 21, 58)
    bold = lambda t: lambda x, y: text(x, y, t, fs, "b")
    chip = lambda k: lambda x, y: rect(x, y - 26, 46, 34, "#fff", "#6f6f6f", 2.5, 4) + f'<rect x="{x:g}" y="{y - 26:g}" width="12" height="34" fill="{COL[k]}"/>'
    one = [(line("f"), 120, "층1"), (line("r"), 120, "층2")]
    if any(e["layer"] not in ("층1", "층2") and e["s"] not in {r["씬"] for r in d.scenes} for e in d.E):
        one.append((line("v"), 120, "그 밖의 층"))
    one += [(line("w"), 120, "층3: 씬에서 구역까지"), (dot(0), 36, "층3: 노드마다")]
    two = [(box("다른 짝"), 70, "다른 짝으로 적은 노드"), (box("검수"), 70, "전문가 검수를 남긴 노드"), (bold("*"), 22, "전문가 검수를 남긴 진술"),
           (bold("선의 숫자"), 128, "관계 이름 뒤는 개수, 작은 숫자는 진술 번호" + (", 괄호는 옮겨 온 진술" if any(not e["no"] and e["layer"] != "층3" for e in d.E) else ""))]
    for head, items in (("층", one), ("표시", two), ("노드", [(chip(k), 60, t) for k, t in LEGEND])):
        o.append(text(24, y, head, fs, "b"))
        x = 110.0
        for f, a, t in items:
            b = a + tw(t, fs)
            if x + b > w - 20 and x > 110:
                x, y = 110.0, y + 46
            o.append(f(x, y) + text(x + a, y, t, fs))
            x += b + 46
        y += 48
    return y - 24, rect(0, 0, w, y - 24, "#fff", "#8a8a8a", 2, 10) + "".join(o)


def _table(d: Data, edges: list[dict], W: str, w: float) -> list[tuple[float, str, float]]:
    fs, col = 25, (w - 90) / 3
    name = lambda n: d.N[n]["이름"]
    rows = [(e["no"] + ("*" if e["why"] else "") or (f"({e['from']})" if e["from"] else ""), f"{name(e['s'])} → {name(e['o'])}", e["rel"],
             e["grade"], d.articles(e)) for e in edges if e["s"] != W or e["no"]]
    big = lambda k, lo, hi: min(hi, max([lo, *(tw(r[k], fs) for r in rows)])) + 18
    wn, wr, wg, wa = big(0, 40, 120), big(2, 60, 170), big(3, 70, 170), big(4, 100, col * .27)
    out = []
    for r in rows:
        cs = [(wn - 8, [r[0]], "b", "end"), (wn + 8, wrap(r[1], col - wn - wr - wg - wa - 14, fs), "", "start"), (col - wa - wg - wr, wrap(r[2], wr - 14, fs), "", "start"),
              (col - wa - wg, wrap(r[3], wg - 10, fs), "", "start"), (col - wa, wrap(r[4], wa - 4, fs), "g", "start")]
        n = max(len(c[1]) for c in cs)
        out.append((8 + 30.0 * n, "".join(text(x, 28 + 30 * k, t, fs, c, a) for x, ts, c, a in cs for k, t in enumerate(ts) if t), col))
    return out


def _columns(rows: list, high: float) -> tuple[float, str, int]:
    total = sum(r[0] for r in rows)
    lim = max(total / 3, max((r[0] for r in rows), default=0))
    while True:
        cols, cur, used = [[]], 0.0, 0
        for r in rows:
            if cur + r[0] > min(lim, high) and cols[-1]:
                if len(cols) == 3:
                    break
                cols.append([])
                cur = 0.0
            cols[-1].append(r)
            cur += r[0]
            used += 1
        if used == len(rows) or lim >= high:
            break
        lim += 10
    o, top = [], 0.0
    for k, c in enumerate(cols):
        if not c:
            continue
        x, y = k * (c[0][2] + 45), 6.0
        o.append(f'<path d="M{x:g},0H{x + c[0][2]:g}" stroke="#8a8a8a" stroke-width="2"/>')
        for h, s, _ in c:
            o.append(f'<g transform="translate({x:g} {y:g})">{s}</g>')
            y += h
        top = max(top, y)
    return top, "".join(o), used


def sheets(d: Data, at: str = "") -> tuple[list[str], list[str]]:
    out, bad = [], []
    count = f"골든 셋: 씬 {len(d.scenes)}, 노드 {len(d.nodes)}, 관계 {len(d.rels)}, 근거 {len(d.evid)}, 근거 자료 {len(d.srcs)}"

    def sheet(w: float, h: float, title: str, right: str, body: str) -> str:
        fs = 58.0
        while tw(title, fs) + tw(right, 28) > w - 260 and fs > 30:
            fs -= 2
        return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w:g} {h:g}" class="gv" role="img" aria-label="{esc(title)}">{defs("")}<style>{CSS}</style><rect width="{w:g}" height="{h:g}" fill="#fff"/>'
                + text(100, 112, title, fs, "b") + text(w - 100, 84 if at else 112, right, 28, "g", "end") + (text(w - 100, 120, f"만든 때: {at}", 24, "g", "end") if at else "")
                + f'<path d="M100,146H{w - 100:g}" stroke="#1c1c1c" stroke-width="3"/>{body}</svg>')
    for page in d.pages():
        r, _, edges = page
        W, title, more, split = r["씬"], f"{r['이름']} 지식그래프", 0, False
        right = count if len(d.scenes) == 1 else f"{count} (이 쪽의 노드 {len(page[1])}, 관계 {len(edges)})"
        for _ in range(6):
            f = figure(d, page, PAPER, more)
            w = f.gw * U + 24.0
            lh, leg = _legend(d, w - 200)
            rows = _table(d, edges, W, w - 200)
            th, tab, _ = _columns(rows, 1e9) if rows and not split else (0, "", 0)
            fig = f.gh * U
            h = 156 + fig + (76 + th if th else 0) + 24 + lh + 44
            if h * A3[0] / A3[1] <= w + 1:
                break
            if th and h > A3[1] * MAX_GROW:
                split, more = True, 0
                continue
            more += max(1, -int(-(h * A3[0] / A3[1] - w) // (2 * U)))
        h = max(h, w * A3[1] / A3[0])
        w = max(w, h * A3[0] / A3[1])
        slack = h - (156 + fig + (76 + th if th else 0) + 24 + lh + 44)
        x0, y0 = (w - f.gw * U) / 2, 156 + slack * .3
        body = f.draw(x0, y0, "")
        note = lambda x, y: text(x, y, "진술과 근거", 30, "b") + text(x + tw("진술과 근거", 30) + 24, y, "번호는 관계.csv의 진술, 한자와 숫자는 근거 자료의 이름과 면", 22, "g")
        if f.lost:
            body += text(100, 182 if not split else h - lh - 60, f"선으로 그리지 못한 관계: 진술 {f.num(sorted(f.lost))}", 26, "b", extra=' style="fill:#C4573B"')
        if th:
            y = y0 + fig + 46
            body += note(100, y) + f'<g transform="translate(100 {y + 18:g})">{tab}</g>'
        out.append(sheet(w, h, title, right, body + f'<g transform="translate(100 {h - lh - 44:g})">{leg}</g>'))
        bad += [f"{W}: {x}" for x in f.problems]
        rows = _table(d, edges, W, A3[0] - 200) if split else []
        while rows:
            _, tab, n = _columns(rows, A3[1] - 300)
            out.append(sheet(*A3, title, "진술과 근거", note(100, 200) + f'<g transform="translate(100 218)">{tab}</g>'))
            rows = rows[n:]
    return out, bad


_PAGE_CSS = """*{box-sizing:border-box} html,body{height:100%;margin:0}
body{font:15px/1.55 'KoPubWorldDotum','KoPubWorld돋움체','Apple SD Gothic Neo','Malgun Gothic','Noto Sans KR',sans-serif;color:#1c1c1c;background:#fff;display:grid;grid-template:auto minmax(0,1fr) auto/minmax(0,1fr) 410px}
header{grid-column:1/3;display:flex;flex-wrap:wrap;gap:6px 16px;align-items:center;padding:8px 16px;border-bottom:1px solid #1c1c1c} h1{font-size:19px;margin:0} header .m{color:#5c5c5c;font-size:13px;margin-right:auto}
label{display:inline-flex;align-items:center;gap:6px;cursor:pointer} label svg{width:40px;height:14px} button,select{font:inherit;padding:3px 10px;border:1px solid #8a8a8a;border-radius:6px;background:#fff;color:inherit;cursor:pointer} select{max-width:230px}
#map{position:relative;overflow:hidden;min-height:0} #map>svg{width:100%;height:100%;display:block;cursor:grab;touch-action:none} #map>svg[hidden]{display:none}
.gv .n{cursor:pointer} .gv .n:focus{outline:none} .gv .n:focus-visible>rect:first-child,.gv .n.sel>rect:first-child{stroke:#C4573B;stroke-width:10}
.gv .off{display:none} .gv.pick .e,.gv.pick .n{opacity:.16} .gv.pick .e.hi,.gv.pick .n.hi,.gv.pick .n.hi .e.hi{opacity:1}
#key{border-top:1px solid #b9b9b4;padding:5px 16px;font-size:13px;display:flex;flex-wrap:wrap;gap:2px 16px} #key i{display:inline-block;width:12px;height:12px;border-radius:50%;border:3px solid #C4573B;margin-right:5px;vertical-align:-1px} #key i.d{background:#C4573B}
#key b{border:1px solid #1c1c1c;border-radius:4px;padding:0 4px;font-size:11px;margin-right:4px} #key b.k{background:#1c1c1c;color:#fff}
aside{grid-column:2;grid-row:2/4;border-left:1px solid #b9b9b4;overflow:auto;padding:14px 16px;min-height:0;overflow-wrap:anywhere} h2{font-size:22px;margin:0;line-height:1.3} h2 small{font-weight:500;font-size:17px} h3{font-size:15px;margin:20px 0 6px;padding-bottom:4px;border-bottom:1px solid #1c1c1c} .s{color:#5c5c5c;font-size:13px}
dl{display:grid;grid-template-columns:76px 1fr;gap:2px 10px;margin:10px 0 0} dt{color:#5c5c5c} dd{margin:0}
.i{padding:9px 0;border-bottom:1px solid #ddd} .i button{color:#1f4f8a;text-decoration:underline;text-underline-offset:3px;background:none;border:0;padding:0} .t{display:inline-block;border:1px solid #8a8a8a;border-radius:4px;padding:0 6px;font-size:12px;margin-left:5px} .t.d{border-style:dashed}
.y{margin:6px 0 0;padding:6px 10px;border:1px solid #1c1c1c;border-radius:6px;white-space:pre-line;font-size:14px} .y b{display:block;font-size:12px}
blockquote{margin:6px 0 0;padding:4px 0 4px 10px;border-left:3px solid #b9b9b4} blockquote p{margin:0;font-size:16px} a{color:#1f4f8a} .el{display:grid;grid-template-columns:repeat(3,1fr);gap:6px;margin-top:8px} .el span{border:1.5px solid #C4573B;border-radius:6px;padding:3px 8px;font-size:13px} .el span.d{border-style:dashed;border-color:#8a8a8a}
@media(max-width:1320px){body{grid-template-columns:minmax(0,1fr) 316px} body{font-size:14px} header{gap:5px 9px;padding:6px 12px} h1{font-size:16px} header .m{font-size:12px} select{max-width:128px} button{padding:3px 8px} label{gap:4px} label svg{width:28px} #key{padding:4px 12px;font-size:12px;gap:1px 12px} aside{padding:12px}}
@media(max-width:900px){html,body{height:auto} body{display:block} #map{height:86vw;min-height:320px} aside{border-left:0;border-top:1px solid #b9b9b4}}
@media print{@page{size:A3 landscape;margin:8mm} body{display:block} aside,header label,header button,header select{display:none} #map{height:250mm}}"""

_PAGE_JS = r"""'use strict';const D=JSON.parse(document.getElementById('d').textContent);
const $=(q,r=document)=>r.querySelector(q),$$=(q,r=document)=>[...r.querySelectorAll(q)],p=$('#p'),svgs=$$('#map>svg');let at=0,g=svgs[0],vp=$('.vp',g),sel=null;
const h=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const on=()=>new Set($$('[data-l]').filter(c=>c.checked).map(c=>c.dataset.l)),lay=e=>e.l==='층2'||e.l==='층3'?e.l:'층1';
const es=x=>x.dataset.es.split(' ').map(Number),why=t=>t?`<div class="y"><b>전문가 검수</b>${h(t)}</div>`:'';
const src=k=>{const s=D.S[k];return s?`${/^https?:\/\//.test(s.u)?`<a href="${h(s.u)}" target="_blank" rel="noopener noreferrer">${h(s.n)}</a>`:h(s.n)} <span class="s">${h(s.t)}${s.w?', '+h(s.w):''}</span>${why(s.y)}`:h(k)};
function rel(e,me){const out=e.s===me,o=out?e.o:e.s;
 return `<div class="i"><b>${h(e.r)}</b> ${me?(out?'→':'←')+' ':h(D.N[e.s].n)+' → '}<button data-go="${h(me?o:e.o)}">${h(D.N[me?o:e.o].n)}</button>${e.g?`<span class="t">${h(e.g)}</span>`:''}${e.x?`<span class="t">${h(e.x)}</span>`:''}${e.b?'<span class="t">일부만</span>':''}
 <div class="s">${e.no?'진술 '+h(e.no):h(e.how||'번호 없음')}${e.role?', 신분 '+h(D.N[e.role].n):''}${e.w?', '+h(e.w):''}${e.j?', '+h(e.j):''}</div>${why(e.y)}${e.ev.map(v=>`<blockquote><p lang="zh-Hant">${h(v.q)}</p><div class="s">${v.p?h(v.p.split(':').pop())+'면, ':''}${src(v.k)}</div></blockquote>`).join('')}</div>`}
function list(a,me){const L=on();return ['층1','층2','층3'].filter(l=>L.has(l)).map(l=>{const b=a.filter(e=>lay(e)===l);return b.length?`<h3>${l} ${b.length}</h3>${b.map(e=>rel(e,me)).join('')}`:''}).join('')}
function show(){const L=on(),P=D.P[at],E=P.e.map(i=>D.E[i]);$$('.e',g).forEach(x=>x.classList.toggle('off',!es(x).some(i=>L.has(lay(D.E[i])))));
 $('#find').value=sel||'';g.classList.toggle('pick',!!sel);$$('.n',g).forEach(n=>{n.classList.toggle('sel',n.dataset.n===sel);n.setAttribute('aria-pressed',n.dataset.n===sel)});
 if(!sel){const y=E.filter(e=>e.y).length+P.n.filter(i=>D.N[i].y).length;p.innerHTML=`<h2>관계 목록</h2>${P.lost?`<div class="y"><b>선으로 그리지 못한 관계</b>진술 ${h(P.lost)}</div>`:''}${y?`<h3>전문가 검수를 남긴 것 ${y}</h3>${P.n.filter(i=>D.N[i].y).map(i=>`<div class="i"><button data-go="${h(i)}">${h(D.N[i].n)}</button>${why(D.N[i].y)}</div>`).join('')}${E.filter(e=>e.y).map(e=>rel(e,null)).join('')}`:''}${list(E,null)}`;p.scrollTop=0;return}
 const n=D.N[sel],a=E.filter(e=>e.s===sel||e.o===sel),v=a.filter(e=>L.has(lay(e))),I=new Set(v.map(e=>e.i)),M=new Set([sel,...v.flatMap(e=>[e.s,e.o])]);
 $$('.e',g).forEach(x=>x.classList.toggle('hi',es(x).some(i=>I.has(i))));$$('.n',g).forEach(x=>x.classList.toggle('hi',M.has(x.dataset.n)));
 const dl=[['범주',n.k],['번호',sel],['다른 이름',n.a.split(';').join(', ')],['시기',n.w],['원문 날짜',n.o]].filter(x=>x[1]).map(x=>`<dt>${x[0]}</dt><dd>${h(x[1])}</dd>`).join(''),c=D.C[sel];
 p.innerHTML=`<h2>${h(n.n)}${n.h?` <small>(${h(n.h)})</small>`:''}</h2><dl>${dl}</dl>${why(n.y)}${c?`<h3>씬 묘사</h3><div>${h(c.t)}</div><h3>장면 요소</h3><div class="el">${c.el.map(k=>`<span class="${k[1].startsWith('있음')?'':'d'}"><b>${h(k[0])}</b> ${h(k[1])}</span>`).join('')}</div>`:''}${n.s.length?`<h3>식별 근거 ${n.s.length}</h3>${n.s.map(k=>`<div>${src(k)}</div>`).join('')}`:''}${list(a,sel)}`;p.scrollTop=0}
function go(x){sel=x;show()}
let k=1,tx=0,ty=0,dr=null,mv=false;const put=()=>vp.setAttribute('transform',`translate(${tx} ${ty}) scale(${k})`),pt=(x,y)=>new DOMPoint(x,y).matrixTransform(g.getScreenCTM().inverse());
function zoom(z,q){z=Math.min(8,Math.max(1,z));tx=q.x-(q.x-tx)*z/k;ty=q.y-(q.y-ty)*z/k;k=z;if(k===1)tx=ty=0;put()}
const mid=()=>{const b=g.getBoundingClientRect();return pt(b.x+b.width/2,b.y+b.height/2)};
function turn(i){go(null);at=i;svgs.forEach((s,j)=>s.toggleAttribute('hidden',j!==i));g=svgs[i];vp=$('.vp',g);k=1;tx=ty=0;put();
 $('#find').innerHTML='<option value="">노드 찾기</option>'+D.P[i].n.slice().sort((a,b)=>D.N[a].n.localeCompare(D.N[b].n,'ko')||(a<b?-1:1)).map(i=>`<option value="${h(i)}">${h(D.N[i].n)}${D.N[i].h?` (${h(D.N[i].h)})`:''}</option>`).join('');go(null)}
svgs.forEach(s=>{$$('.n',s).forEach(n=>{n.setAttribute('tabindex','0');n.setAttribute('role','button');n.setAttribute('aria-label',D.N[n.dataset.n].n+', '+D.N[n.dataset.n].k);
  n.onkeydown=e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();go(n.dataset.n)}};
  n.onfocus=()=>{if(k===1||dr)return;const a=n.getBoundingClientRect(),b=g.getBoundingClientRect();if(a.left<b.left||a.top<b.top||a.right>b.right||a.bottom>b.bottom){const q=pt(a.x+a.width/2,a.y+a.height/2),m=mid();tx+=m.x-q.x;ty+=m.y-q.y;put()}}});
 s.addEventListener('wheel',e=>{e.preventDefault();zoom(k*Math.exp(-e.deltaY*.0015),pt(e.clientX,e.clientY))},{passive:false});
 s.onpointerdown=e=>{dr={q:pt(e.clientX,e.clientY),tx,ty,x:e.clientX,y:e.clientY,n:e.target.closest('.n')};mv=false}});
window.addEventListener('pointermove',e=>{if(!dr)return;if(Math.hypot(e.clientX-dr.x,e.clientY-dr.y)>5)mv=true;if(mv){const q=pt(e.clientX,e.clientY);tx=dr.tx+q.x-dr.q.x;ty=dr.ty+q.y-dr.q.y;put()}});
window.addEventListener('pointerup',e=>{if(!dr)return;const n=dr.n;dr=null;if(!mv&&g.contains(e.target))go(n?n.dataset.n:null)});window.addEventListener('pointercancel',()=>{dr=null});
$('#find').onchange=e=>go(e.target.value||null);$$('[data-l]').forEach(c=>c.onchange=show);p.onclick=e=>{const b=e.target.closest('[data-go]');if(b)go(b.dataset.go)};
$('#in').onclick=()=>zoom(k*1.4,mid());$('#out').onclick=()=>zoom(k/1.4,mid());$('#fit').onclick=()=>{k=1;tx=ty=0;put();go(null)};if($('#scene'))$('#scene').onchange=e=>turn(+e.target.value);
window.addEventListener('keydown',e=>{if(e.key==='Escape')go(null)});turn(0);"""


def _screens(d: Data) -> tuple[list[dict], list[str]]:
    out, bad = [], []
    for k, page in enumerate(d.pages()):
        r, nodes, edges = page
        f = figure(d, page, SCREEN)
        svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {f.gw * U} {f.gh * U}" class="gv" role="group" aria-label="{esc(r["이름"])} 지식그래프"{' hidden=""' if k else ""}>{defs(str(k))}'
               f'<rect width="{f.gw * U}" height="{f.gh * U}" fill="#fff"/><g class="vp">{f.draw(0, 0, str(k))}</g></svg>')
        out.append({"n": nodes, "e": [e["i"] for e in edges], "lost": f.num(sorted(f.lost)) if f.lost else "", "svg": svg, "name": r["이름"]})
        bad += [f"{r['씬']}: {x}" for x in f.problems]
    return out, bad


_memo: dict = {}


def html_of(files: dict, at: str = "") -> tuple[str | None, list[str]]:
    key = hashlib.sha256(b"\0".join(x if isinstance(x, bytes) else x.encode("utf-8") for x in (files[f] for f in FILES))).hexdigest()
    if _memo.get("key") != key:
        d = Data(files)
        _memo.update(key=key, v=(d, *_screens(d)) if d.scenes else None)
    if _memo["v"] is None:
        return None, []
    d, pages, bad = _memo["v"]
    S = {k: {"n": r["이름"] or k, "u": r["주소"], "t": r["자료_종류"] + (f", {r['종류_덧붙임']}" if r["종류_덧붙임"] else ""), "w": r["시기"], "y": r.get(EXPERT, "")} for k, r in d.S.items()}
    N = {i: {"n": r["이름"], "h": r["한자"], "k": d.kind(i), "a": r["다른_이름"], "w": r["시기"], "o": r["원문_날짜"], "s": [k for k in r["근거"].split(";") if k], "y": r.get(EXPERT, "")} for i, r in d.N.items()}
    E = [{"i": e["i"], "no": e["no"], "how": e["how"], "s": e["s"], "o": e["o"], "r": e["rel"], "l": e["layer"], "g": e["grade"], "x": e["el"], "role": e["role"], "w": e["when"], "j": e["judge"],
          "b": e["broad"], "y": e["why"], "ev": e["ev"]} for e in d.E]
    C = {r["씬"]: {"t": r["묘사"], "el": [[k, r.get(k) or ""] for k in golden.CELLS]} for r in d.scenes}
    js = json.dumps({"N": N, "E": E, "S": S, "C": C, "P": [{k: p[k] for k in ("n", "e", "lost")} for p in pages]}, ensure_ascii=False, separators=(",", ":"))
    js = js.replace("&", "\\u0026").replace("<", "\\u003c").replace(">", "\\u003e").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
    title = f"{pages[0]['name']} 지식그래프" if len(pages) == 1 else "TRIC 지식그래프 골든 셋"
    sha = base64.b64encode(hashlib.sha256(_PAGE_JS.encode("utf-8")).digest()).decode()
    line = lambda c: f'<svg viewBox="0 0 40 14" class="gv"><path d="M0 7H40" class="{c}" style="stroke-width:{8 if c == "w" else 3}{";stroke-dasharray:1 6" if c == "q" else ";stroke-dasharray:8 5" if c == "r" else ""}"/></svg>'
    pick = "" if len(pages) == 1 else '<select id="scene" aria-label="씬">' + "".join(f'<option value="{k}">{esc(p["name"])}</option>' for k, p in enumerate(pages)) + "</select>"
    return "".join([
        '<!DOCTYPE html>\n<html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">\n',
        f"<meta http-equiv=\"Content-Security-Policy\" content=\"default-src 'none'; style-src 'unsafe-inline'; script-src 'sha256-{sha}'; base-uri 'none'; form-action 'none'\">\n",
        f"<title>{esc(title)}</title><style>{CSS}{_PAGE_CSS}</style></head><body>\n<header><h1>{esc(title)}</h1>",
        f'<span class="m">씬 {len(d.scenes)}, 노드 {len(d.nodes)}, 관계 {len(d.rels)}, 근거 {len(d.evid)}, 근거 자료 {len(d.srcs)}</span>{pick}\n',
        *(f'<label><input type="checkbox" data-l="{t}" checked>{line(c)}{t}</label>\n' for t, c in (("층1", "f"), ("층2", "r"), ("층3", "w"))),
        '<select id="find" aria-label="노드 찾기"></select><button id="in" aria-label="확대">+</button><button id="out" aria-label="축소">-</button><button id="fit">전체 보기</button></header>\n<div id="map">',
        *(p["svg"] for p in pages),
        f'</div>\n<div id="key"><span><i class="d"></i>층3</span>'
        '<span><b>다른 짝</b>다른 짝으로 적은 노드</span><span><b class="k">검수</b>전문가 검수를 남긴 노드</span><span>번호 뒤 *: 전문가 검수를 남긴 진술</span><span>선의 작은 숫자: 진술 번호</span>'
        + (f"<span>만든 때: {esc(at)}</span>" if at else "") + '</div>\n<aside id="p" aria-live="polite" tabindex="0" aria-label="근거"></aside>\n',
        f'<script type="application/json" id="d">{js}</script>\n<script>{_PAGE_JS}</script></body></html>\n']), bad
