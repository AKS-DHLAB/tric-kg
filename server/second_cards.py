"""2차 판정의 카드."""
from __future__ import annotations

import hashlib
import re
import urllib.parse

from pipeline import acts, golden
from pipeline import clash as CLASH
from pipeline import criteria as CRIT
from pipeline import parts as P
from pipeline import rights as RIGHTS
from pipeline import second as SECOND
from pipeline import textnorm as TN
from pipeline.common import josa
from pipeline.store import loads
from pipeline.view import edges_of_stmt

from . import hanja as HJ
from . import second_ui as U2
from . import site as S

E, U, H = S.E, S.U, S.H
LOOK_ONLY = ("exemplar", "scene")
LEVEL_MEAN: dict[str, str] = {}
SCOPE_MEAN: dict[str, str] = {}
RIGHTS_MEAN: dict[str, str] = {}
CLASS_MEAN: dict[str, str] = {}
CLASH_MEAN: dict[str, str] = {}
SUG_HINT = {"db": "예: 수집", "source": "예: 시기는 1701", "node": "예: 범주는 시설", "clash": "예: 어긋나지 않음"}


def side(kind: str, key: str, qs: str = "") -> str:
    return f" data-side='{U(f'/second/side/{kind}/{urllib.parse.quote(str(key), safe=':@')}{qs}')}' target='_blank'"


def _one(s: str, n: int = 90) -> str:
    s = re.sub(r"\(?채팅으로 받은 [^()]*?에이전트가 넣음(?:\(\d{4}-\d\d-\d\d\)|, \d{4}-\d\d-\d\d)?\)?\.?", "", s or "")
    s = re.sub(r"\s*\(https?://[^\s)]+\)|https?://[^\s)\"']+\s*(?:<=\s*)?|\s*\(D-\d+\)", "", s)
    s = re.sub(r"[\"']?K\d+(?:_\d+)+:(\d+[ab])[\"']?(?: 이 면)?", r"\1면", s)
    return S.short_text(re.sub(r"\s+", " ", s).strip(), n)


def _first(s: str, n: int = 90) -> str:
    s = re.sub(r"\s+", " ", s or "").strip()
    m = re.search(r"(?<=[다요.])\.?\s|(?<=[.?!])\s", s + " ")
    k = m.end() if m else len(s)
    return S.short_text(s[:k].strip(), n)


def _ask_part(s: str, n: int = 110) -> str:
    s = re.sub(r"\s+", " ", s or "").strip()
    if (m := re.match(r"([^.:?]{2,40}):\s+", s)):
        ask = _ask_part(s[m.end():], n)
        return m[1] if m[1].endswith("지") else ask if ask.startswith(m[1]) else S.short_text(f"{m[1]}: {ask}", n + 30)
    xs = re.split(r"(?<=[.?!])\s+", s)
    if q := next((x for x in xs if x.endswith("?")), ""):
        return S.short_text(q, n)
    for x in xs:
        if m := re.search(r"^(.*지)[^가-힣]*(?:도 )?(?:함께 )?(?:사람이 )?(?:정할 것|정한다)\.?$", x):
            ps = m[1].split(", ")
            k = next((j for j, y in enumerate(ps) if re.search(r"[가-힣]지(?:\s|$)", y)), 0) if len(m[1]) > 60 else 0
            return S.short_text(", ".join(ps[k:]), n)
    return _first(s, n)


def when(p: str) -> str:
    p = (p or "").strip()
    if m := re.fullmatch(r"(\d{4})(?:-(\d\d))?(?:-(\d\d))?", p):
        return f"{m[1]}년" + (f" {int(m[2])}월" if m[2] else "") + (f" {int(m[3])}일" if m[3] else "")
    if m := re.fullmatch(r"(\d{4})/(\d{4})", p):
        return f"{m[1]}~{m[2]}년"
    if m := re.fullmatch(r"\[\.\.(\d{4})\]", p):
        return f"늦어도 {m[1]}년"
    return p


READ_NAME: dict[str, str] = {}


def read_han(h: str) -> str:
    if h in READ_NAME:
        return READ_NAME[h]
    for ko, hj in HJ.static().items():
        if hj == h:
            return ko
    rd = S._readings()
    ko = [rd.get(ch, "") for ch in TN.key(h)]
    return "".join(ko) if ko and all(ko) else ""


def src_name(title: str) -> str:
    def ko(x: str) -> str:
        r = "" if re.search(r"年|[正一二三四五六七八九十]月", x) else read_han(x)
        return f"{r}({x})" if r else x
    m = re.fullmatch(r"([가-힣 ]+?)\([^()]*\) (\S+)(?: 중 (.+?)(?:〔[^〕]*〕)? 항목)?", title or "")
    if not m or not S.RE_HAN.search(m[2]):
        return title or ""
    return f"{m[1]} {ko(m[2])}" + (f" 중 {ko(m[3])} 항목" if m[3] else "")


def node_row(nid: str):
    return S.app().st.one("SELECT * FROM node WHERE id = ?", nid)


def end_of(nid: str, status: str = "") -> dict:
    n = node_row(nid)
    if n is None:
        return {"id": nid, "name": S.node_nh(nid)[0], "hj": "", "sub": "", "han": [], "ko": [], "up": False, "node": False}
    ex = loads(n["extra"], {}) or {}
    orig = [o for o in ex.get("orig") or [] if isinstance(o, dict)]
    hj = HJ.node_hanja(n["name"], n["hanja"] or "", orig)
    han = [n["hanja"] or "", hj, *[o.get("hanja") or "" for o in orig]]
    ko = [n["name"] or "", *[o.get("name") or "" for o in orig]]
    for a in loads(n["alt"], []) or []:
        m = re.fullmatch(r"([^()]+)(?:\(([^()]+)\))?", a)
        if not m:
            continue
        ko.append(m[1].strip())
        han.append(m[2] or "")
        k = (n["name"] or "").find(m[1])
        if not m[2] and k >= 0 and len(hj) == len(n["name"]):
            han.append(hj[k:k + len(m[1])])
    if hj.endswith("神位") and (n["name"] or "").endswith(" 신위"):
        han += [hj[:-1] + "座"]
        ko += [n["name"][:-3] + "의 신좌", n["name"][:-3] + " 신좌", f"{n['name'][:-3]}({hj[:-2]})의 신좌"]
    if not hj and n["orig_date"]:
        han += [re.sub(r"^以", "", x.strip()) for x in n["orig_date"].split("/")]
    out = {"id": nid, "name": n["name"] or nid, "hj": hj, "sub": n["sub"] or "", "han": han, "ko": ko, "node": True}
    if status:
        s2 = end_of(status)
        out["han"], out["ko"] = out["han"] + s2["han"], out["ko"] + s2["ko"]
    for k in ("han", "ko"):
        out[k] = sorted({TN.key(x) for x in out[k] if x}, key=len, reverse=True)
    out["up"] = "殿下" in out["han"]
    return out


_words: dict = {}


def longer(term: str, end: dict, ko: bool) -> list[str]:
    st = S.app().st
    k = (str(st.path), st.rev())
    if _words.get("k") != k:
        han, kos = {}, {}
        for n in st.q("SELECT id, name, hanja, extra FROM node"):
            for o in [{"hanja": n["hanja"], "name": n["name"]}, *((loads(n["extra"], {}) or {}).get("orig") or [])]:
                if isinstance(o, dict):
                    han.setdefault(TN.key(o.get("hanja") or ""), set()).add(n["id"])
                    kos.setdefault(TN.key(o.get("name") or ""), set()).add(n["id"])
        _words.update(k=k, han=han, ko=kos)
    return [w for w, ids in _words["ko" if ko else "han"].items() if len(w) > len(term) and term in w and end["id"] not in ids]


def spots(text: str, end: dict, ko: bool = False) -> list[tuple[int, int]]:
    got: list[tuple[int, int]] = []

    def put(a: int, b: int) -> None:
        if not any(a < y and x < b for x, y in (*got, *other)):
            got.append((a, b))
    other: list[tuple[int, int]] = []
    for t in end["ko"] if ko else end["han"]:
        if ko and len(t) == 1:
            for m in re.finditer(rf"(?<![가-힣]){re.escape(t)}(?=[(〔]|[을를이가은는의에로과와](?![가-힣])|\s|$)", text):
                put(*m.span())
            continue
        at = S.find_all(text, t)
        other = [x for w in longer(t, end, ko) for x in S.find_all(text, w)] if at else []
        for a, b in at:
            put(a, b)
    other = []
    if end.get("up"):
        for m in re.finditer(r"(?<![가-힣])상(?=[이은](?![가-힣])|께서)" if ko else r"(?:(?<=\s)|^)上(?!辛)", text):
            put(*m.span())
    if ko and not got:
        return spots(text, end)
    return sorted(got)


def paint(text: str, marks: list[tuple[int, int, str]], quiet: list[tuple[int, int]] = (), to: tuple = (None, None)) -> str:
    cls: list[tuple] = [("",)] * len(text)
    for a, b in quiet:
        cls[a:b] = [("q",)] * (b - a)
    for n, (a, b, c) in enumerate(sorted(marks, key=lambda x: x[1] - x[0], reverse=True)):
        if all(len(x) == 1 for x in cls[a:b]):
            cls[a:b] = [(c, n)] * (b - a)
    out, i = [], 0
    while i < len(text):
        j = i
        while j < len(text) and cls[j] == cls[i]:
            j += 1
        s = E(re.sub(r"\n+", lambda m: " " if len(m[0]) > 1 else "", text[i:j]))
        c = cls[i][0]
        out.append(s if not c else f"<span class='sc-q'>{s}</span>" if c == "q" else text_a(to[c == "m2"], f"<b class='{c}'>{s}</b>"))
        i = j
    return "".join(out)


def _marks(text: str, a: dict | None, b: dict | None, ko: bool = False) -> list[tuple[int, int, str]]:
    return [(x, y, c) for e, c in ((a, "m1"), (b, "m2")) if e for x, y in spots(text, e, ko)]


CTX = 7
LONG = 30


def cuts(text: str, quote: str, a: dict | None, b: dict | None) -> list[tuple[int, int, int, int]]:
    sp: list[list[int]] = []
    for x, y in S.quote_spans(text, quote):
        if sp and not text[sp[-1][1]:x].strip():
            sp[-1][1] = y
        else:
            sp.append([x, y])
    out = []
    for x, y in sp:
        ms = [m for m in _marks(text, a, b) if m[0] < y and m[1] > x]
        if y - x > LONG:
            lo, hi = (min(m[0] for m in ms), max(m[1] for m in ms)) if ms else (x, x + LONG)
            if hi - lo > 2 * LONG:
                hi = min((m[1] for m in ms if m[1] - lo <= 2 * LONG), default=lo + LONG)
            x, y = max(x, lo - 6), min(y, max(hi + 8, lo + 24))
        para = text.rfind("\n\n", 0, x) + 1, text.find("\n\n", y)
        lo, hi = max(para[0], min([x - CTX, *(m[0] for m in ms)])), min(para[1] if para[1] >= 0 else len(text), max([y + CTX, *(m[1] for m in ms)]))
        out.append((*_whole(text, lo, x, y, hi),))
    return out[:2]


def _whole(text: str, lo: int, x: int, y: int, hi: int) -> tuple[int, int, int, int]:
    k = text.rfind("〕", lo, x)
    if k >= 0 and "〔" not in text[lo:k]:
        lo = k + 1
    k = text.find("〔", y, hi)
    if k >= 0 and "〕" not in text[k:hi]:
        hi = k
    return lo, x, y, hi


def quote_html(text: str, cs: list[tuple[int, int, int, int]], a: dict | None, b: dict | None, link: bool = True) -> str:
    ms = _marks(text, a, b)
    parts = []
    for lo, x, y, hi in cs:
        seg = [(p - lo, q - lo, c) for p, q, c in ms if p >= lo and q <= hi]
        parts.append(("…" if text[:lo].strip() else "") + paint(text[lo:hi], seg, [(0, x - lo), (y - lo, hi - lo)], (a, b) if link else (None, None)) + ("…" if text[hi:].strip() else ""))
    return " ".join(parts).replace("… …", "…")


_NOTE = re.compile(r"(?:(?<=\s)|^)- .+? -(?=\s|$)", re.M)


def _tr_doc(pid: str) -> list[tuple[str, str, float, str]]:
    st = S.app().st
    p = st.one("SELECT article, ord FROM passage WHERE id = ?", pid)
    ids = [r["id"] for r in st.q("SELECT id FROM passage WHERE article = ? AND ord < ? ORDER BY ord DESC LIMIT 1", p["article"], p["ord"])] if p else []
    out = []
    for base, q in [*((-1, x) for x in ids), (0, pid)]:
        t = S.trans_of(q)
        tx = re.sub(r"[ \t]{2,}", " ", _NOTE.sub("", (t["text"] if t else "") or ""))
        head = item = ""
        for lo, hi in S._tr_split(tx):
            s = tx[lo:hi].strip(" ○")
            if not s or s.startswith("《"):
                continue
            item = s if re.search(r"년 [가-힣]{2} ?\(\d{4}\)", s) and len(s) < 40 else item
            out.append((s, head, base + (lo + hi) / 2 / len(tx), item))
            head = "" if s.endswith((".", "다", "〉")) else s
    return out


NUM = {c: n for n, c in enumerate("一二三四五六七八九", 1)}


def _dates(key: str) -> set[str]:
    out = set()
    for m in re.finditer(r"([一二三四五六七八九十]+|正|元)([年月])", key):
        a, ten, b = m[1].partition("十")
        n = 1 if m[1] in "正元" else (NUM.get(a, 1) * 10 + NUM.get(b, 0) if ten else NUM.get(a, 0))
        out.add(("원" if m[1] == "元" else str(n)) + {"年": "년", "月": "월"}[m[2]])
    return out


GANJI = dict(zip("甲乙丙丁戊己庚辛壬癸子丑寅卯辰巳午未申酉戌亥", "갑을병정무기경신임계자축인묘진사오미신유술해"))


def _item(pid: str, y: int) -> str:
    st = S.app().st
    p = st.one("SELECT article, ord, text FROM passage WHERE id = ?", pid)
    pre = st.one("SELECT text FROM passage WHERE article = ? AND ord < ? ORDER BY ord DESC LIMIT 1", p["article"], p["ord"]) if p else None
    text = ((pre["text"] or "") if pre else "") + "\n\n" + (p["text"] or "")[:y] if p else ""
    ms = re.findall(r"\n\n[^\n]{0,6}?(?:[一二三四五六七八九十]+|元)年([甲乙丙丁戊己庚辛壬癸][子丑寅卯辰巳午未申酉戌亥])", "\n\n" + text)
    return "".join(GANJI[ch] for ch in ms[-1]) if ms else ""


def tr_pick(pid: str, src: str, a: dict | None = None, b: dict | None = None, x: int = 0) -> tuple[str, int, int] | None:
    got = tr_pick_at(pid, src, a, b, x)
    return got[0] if got else None


def tr_pick_at(pid: str, src: str, a: dict | None = None, b: dict | None = None, x: int = 0) -> tuple[tuple[str, int, int], list[tuple[str, float]]] | None:
    doc, item = _tr_doc(pid), _item(pid, x + len(src))
    at = x / max(1, len(S.app().st.val("SELECT text FROM passage WHERE id = ?", pid, default="") or ""))
    rd = S._readings()
    key = (TN.key(re.sub(r"〔[^〕]*〕", "", src)) or TN.key(src)).replace("糓", "穀")
    ko = [rd.get(ch, "") for ch in key]
    grams = {ko[i] + ko[i + 1] for i in range(len(ko) - 1) if ko[i] and ko[i + 1]} | (dates := _dates(key))
    full = [re.sub(r"\s", "", h + s) for s, h, *_ in doc]
    w = {g: 1 / n for g in grams if (n := sum(g in f for f in full))}
    need = [e for e in (a, b) if e and spots(src, e)]

    def rate(k: int) -> tuple[float, int]:
        s, head, pos, _ = doc[k]
        han = sum(len(m[1]) for m in re.finditer(r"[(〔]([㐀-鿿豈-﫿]{2,})[)〕]", s) if TN.key(m[1]) in key)
        n = sum(g in full[k] for g in w)
        got = sum(1 for e in need if spots(s, e, True))
        day = sum(g in head for g in dates if g.endswith("년"))
        score = sum(x for g, x in w.items() if g in full[k]) + day + .25 * min(han, 6) + .6 * got + (.8 if s.endswith("다.") else 0) - 1.5 * abs(pos - at)
        return score, n + han // 2 + (2 if got and len(doc) <= 8 else 0)
    xs = [(*rate(k), k) for k in range(len(doc)) if not item or not doc[k][3] or item in doc[k][3]]
    xs = [x for x in xs if x[1] >= max(2, .2 * len(w))]
    if not xs:
        return None
    k = max(xs)[2]
    s, head, *_ = doc[k]
    at_ = [(s, doc[k][2])]
    if head and re.search(r"[年月]", src):
        s = f"{head} {s}"
    for j in (k + 1, k - 1):
        if 0 <= j < len(doc) and any(e for e in need if not spots(s, e, True) and spots(doc[j][0], e, True)) and rate(j)[1] >= 1:
            s = " ".join(_near(y, need, w) for y in ((s, doc[j][0]) if j > k else (doc[j][0], s)))
            at_.append((doc[j][0], doc[j][2]))
            break
    hits = [(m.start(), m.end()) for g in w for m in re.finditer(r"\s?".join(g), s)]
    return (s, min((x for x, _ in hits), default=0), max((y for _, y in hits), default=0)), at_


def _near(s: str, need: list[dict], grams, n: int = 60) -> str:
    at = [x for e in need for x in spots(s, e, True)] or [(m.start(), m.end()) for g in grams for m in re.finditer(r"\s?".join(g), s)]
    if len(s) <= n or not at:
        return s
    lo, hi = max(0, min(x for x, _ in at) - 12), min(len(s), max(max(y for _, y in at) + 12, min(x for x, _ in at) + n))
    lo = s.rfind(" ", 0, lo) + 1 if lo else 0
    hi = hi if hi >= len(s) else (s.find(" ", hi) + 1 or len(s) + 1) - 1
    return ("…" if lo else "") + s[lo:hi] + ("…" if hi < len(s) else "")


def tr_html(got: tuple[str, int, int], a: dict | None, b: dict | None, n: int = 120, link: bool = True) -> str:
    s, x0, y0 = got
    ms = _marks(s, a, b, True)
    lo, hi = 0, len(s)
    if len(s) > n:
        lo, hi = (min(m[0] for m in ms), max(m[1] for m in ms)) if ms else (x0, max(y0, x0 + 1))
        if hi - lo > n:
            hi = max((m[1] for m in ms if m[1] - lo <= n), default=lo + n)
        room = max(0, n - (hi - lo)) // 2
        lo, hi = max(0, lo - room), min(len(s), hi + room)
        lo = s.rfind(" ", 0, lo) + 1 if lo else 0
        hi = (s.find(" ", hi) + 1 or len(s) + 1) - 1 if hi < len(s) else hi
    return ("…" if lo else "") + paint(s[lo:hi], [(x - lo, y - lo, c) for x, y, c in ms if x >= lo and y <= hi], to=(a, b) if link else (None, None)) + ("…" if hi < len(s) else "")


def tr_dd(pid: str, segs: list[tuple[str, int]], a: dict | None = None, b: dict | None = None, n: int = 120, link: bool = True) -> str:
    if not _tr_doc(pid):
        return "<span class='small'>이 면에는 국역이 없습니다</span>"
    got = list(dict.fromkeys(filter(None, (tr_pick(pid, t, a, b, x) for t, x in segs))))
    if not got:
        return f"<span class='small'>{NOT_FOUND}</span>"
    return " ".join(tr_html(x, a, b, n if len(got) == 1 else 80, link) for x in got) + " " + GUESS


def rows_html(rows: list[tuple[str, str]]) -> str:
    return "<dl class='sc-dl'>" + "".join(f"<dt>{k}</dt><dd>{x}</dd>" for k, x in rows if x) + "</dl>"


NOT_FOUND = "국역에서 맞는 대목을 찾지 못했습니다"
GUESS = "<span class='sc-g' title='원문 조각에 맞춰 고른 문장입니다(어림). 근거가 아니라 읽기를 돕는 것입니다.'>어림</span>"


def segs_of(text: str, cs: list[tuple[int, int, int, int]]) -> list[tuple[str, int]]:
    return [(text[x:y] if y - x >= 8 else text[lo:hi], x if y - x >= 8 else lo) for lo, x, y, hi in cs]


def pair_rows(pid: str, quote: str, a: dict | None = None, b: dict | None = None) -> list[tuple[str, str]]:
    p = S.app().st.one("SELECT text FROM passage WHERE id = ?", pid) if pid else None
    text = (p["text"] if p else "") or ""
    cs = cuts(text, quote, a, b) if text else []
    if not cs:
        q = re.sub(r"\s+", " ", quote or "").strip()
        ko = not S.RE_HAN.search(q)
        return [("원문", paint(q[:160], _marks(q[:160], a, b, ko), to=(a, b)) + ("…" if len(q) > 160 else ""))]
    tr = tr_dd(pid, segs_of(text, cs), a, b)
    return [("원문", f"<span class='sc-han'>{quote_html(text, cs, a, b)}</span>"), ("국역", tr)]


def node_a(e: dict, inner: str) -> str:
    return f"<a class='sc-nd' href='{U('/n/' + urllib.parse.quote(e['id']))}'{side('n', e['id'])}>{inner}</a>" if e["node"] else inner


def text_a(e: dict | None, inner: str) -> str:
    if not e or not e["node"]:
        return inner
    return f"<a class='sc-in' href='{U('/n/' + urllib.parse.quote(e['id']))}'{side('n', e['id'])} tabindex='-1' draggable='false'>{inner}</a>"


def end_html(e: dict, cls: str, tag: bool = False, link: bool = False) -> str:
    nm = f"<b class='{cls}' title='{E(S.class_name(e['sub']))}'>{E(e['name'])}</b>"
    return ((f"<span class='sc-sub'>{E({'모범 예시': '사료 기준'}.get(e['sub'], e['sub']))}</span> " if tag else "")
            + (node_a(e, nm) if link else nm) + (f"<span class='sc-hj'>{E(e['hj'])}</span>" if e["hj"] else ""))


WEAR = (("썼다", "쓴다", "冠帽巾笠冕弁", ("관", "모", "건", "립")), ("띠었다", "띤다", "帶綬", ("대", "띠")),
        ("신었다", "신는다", "靴鞋履舃襪", ("화", "혜", "신", "버선")), ("입었다", "입는다", "服袍領衣裳衫", ("복", "포", "령", "의", "상")))


def wear_verb(o: dict) -> tuple[str, str]:
    for past, now_, han, ko in WEAR:
        if (o["hj"] and o["hj"][-1] in han) or (not o["hj"] and o["name"].endswith(ko)):
            return past, now_
    return "갖추었다", "갖춘다"


SENT = {
    "ekc:participatesIn": ("{s:이/가} {o}에 참여했다", "{s:은/는} {o}에 참여한다"),
    "ekc:isUsedIn": ("{o}에 {s:을/를} 썼다", "{o}에 {s:을/를} 쓴다"),
    "edm:happenedAt": ("{s:은/는} {o}에서 있었다", "{s:은/는} {o}에서 있다"),
    "ekc:isPerformedAt": ("{s:을/를} {o}에서 치렀다", "{s:은/는} {o}에서 치른다"),
    "ekc:isHeldAt": ("{s:은/는} {o}에서 열렸다", "{s:은/는} {o}에서 열린다"),
    "dcterms:hasPart": ("{o:은/는} {s}의 한 부분이었다", "{o:은/는} {s}의 한 부분이다"),
    "dcterms:type": ("{s}의 의례 유형은 {o}였다", "{s}의 의례 유형은 {o}이다"),
    "ekc:isKindOf": ("{s:은/는} {o}의 한 종류였다", "{s:은/는} {o}의 한 종류이다"),
    "ekc:isLocatedIn": ("{s:은/는} {o} 안에 있었다", "{s:은/는} {o} 안에 있다"),
    "edm:isNextInSequenceTo": ("{s:은/는} {o} 다음 절차였다", "{s:은/는} {o} 다음 절차이다"),
    "edm:isRelatedTo": ("{s:은/는} {o:과/와} 관련이 있었다", "{s:은/는} {o:과/와} 관련이 있다"),
    "ekc:documents": ("{s:이/가} {o:을/를} 기록했다", "{s:은/는} {o:을/를} 기록한다"),
    "ekc:mentions": ("{s:이/가} {o:을/를} 언급했다", "{s:은/는} {o:을/를} 언급한다"),
    "ekc:isWornIn": ("{s:을/를} {o}에서 입었다", "{s:은/는} {o}에서 입는다"),
    "ekc:goesWith": ("{s:과/와} {o:을/를} 함께 놓았다", "{s:과/와} {o:을/를} 함께 놓는다"),
    "ekc:administrates": ("{s:이/가} {o:을/를} 주관했다", "{s:은/는} {o:을/를} 주관한다"),
    "ekc:depicts": ("{s:이/가} {o:을/를} 그렸다", "{s:이/가} {o:을/를} 그렸다"),
    "tric:reenacts": ("{s:이/가} {o:을/를} 재현했다", "{s:이/가} {o:을/를} 재현했다"),
    "dcterms:isReplacedBy": ("{o:이/가} {s:을/를} 대신했다", "{o:이/가} {s:을/를} 대신한다"),
    "owl:sameAs": ("{s:과/와} {o:은/는} 같은 대상이다", "{s:과/와} {o:은/는} 같은 대상이다"),
}


def sentence(r, a: dict, b: dict, link: bool = False) -> str:
    fact = r["layer"] == "층1"
    if r["rel"] == "ekc:wears":
        f = "{s:이/가} {o:을/를} " + wear_verb(b)[0] if fact else "{s:은/는} {o:을/를} " + wear_verb(b)[1]
    elif r["rel"] in SENT:
        f = SENT[r["rel"]][0 if fact else 1]
    else:
        f = f"{{s:과/와}} {{o}}의 관계는 '{E(S.REL_NAME.get(r['rel'], r['rel']))}'이다"
    ev = {a["sub"], b["sub"]} <= {"사건", "모범 예시"}

    def one(m) -> str:
        e, c = (a, "m1") if m[1] == "s" else (b, "m2")
        return end_html(e, c, ev, link) + (josa(e["name"], m[2])[len(e["name"]):] if m[2] else "")
    f = f.replace("{o}였다", "{o}" + ("이었다" if (ord(b["name"][-1]) - 0xAC00) % 28 else "였다") if b["name"] and "가" <= b["name"][-1] <= "힣" else "{o}였다")
    return re.sub(r"\{([so])(?::([^}]+))?\}", one, f)


def layer_tag(r, guess: bool) -> str:
    y = when(r["period"] or "")
    return (r["layer"] or "층 없음") + (f", {y}" if y else "")


def ends(r) -> tuple[dict, dict]:
    st_ = (loads(r["extra"], {}) or {}).get("status") or ""
    return end_of(r["s"], st_), end_of(r["o"])


def evs_of(r, a: dict, b: dict) -> list[dict]:
    st = S.app().st
    exd = RIGHTS.excluded(st)
    out = []
    for n, e in enumerate(st.q("SELECT * FROM stmt_ev WHERE stmt = ? ORDER BY kind, src, passage", r["id"])):
        if RIGHTS.src_db(e["src"]) in exd:
            continue
        so = st.one("SELECT key, title, level, period, extra, url, db FROM source WHERE key = ?", e["src"])
        title = (so["title"] if so else "") or e["src"]
        q = e["quote"] or ""
        ko = not S.RE_HAN.search(q)
        p = st.one("SELECT text FROM passage WHERE id = ?", e["passage"]) if e["passage"] else None
        cs = cuts(p["text"], q, a, b) if p else []
        seen = " ".join(p["text"][c[0]:c[3]] for c in cs) if cs else q
        hit = [bool(spots(seen, x, ko)) for x in (a, b)]
        named = [bool(spots(title, x)) for x in (a, b)]
        lv = (so["level"] if so else "") or ""
        out.append({"src": e["src"], "pid": e["passage"] or "", "quote": q, "kind": e["kind"] or "", "title": title, "so": so, "level": lv,
                    "rank": (e["kind"] != "근거", not q, -sum(x or y for x, y in zip(hit, named)), -sum(hit), n)})
    return sorted(out, key=lambda x: x["rank"])


def page_href(p, sid: int = 0) -> str:
    rec, art = p["record"].replace("JSK_WA_", ""), p["article"].replace("JSK_WA_", "")
    return f"{U(f'/u/{rec}/{art}')}{f'?hl={sid}' if sid else ''}#p-{E(p['page'])}"


def src_html(title: str, so, pid: str = "", sid: int = 0, a: dict | None = None, b: dict | None = None, kind: bool = True, node: str = "") -> str:
    nm = src_name(title)
    h = paint(nm, _marks(nm, a, b)) if a or b else E(nm)
    st = S.app().st
    p = st.one("SELECT record, article, page FROM passage WHERE id = ?", pid) if pid else None
    if p:
        h = f"<a href='{page_href(p, sid)}'{side('p', pid, f'?hl={sid}' if sid else f'?nd={urllib.parse.quote(node)}' if node else '')}>{h}{f" {E(p['page'])}면" if p['page'] != '0' else ''}</a>"
    elif so and so["url"]:
        h = f"<a href='{H(so['url'])}'{side('d', so['key'], f'?hl={sid}' if sid else '')} rel='noopener'>{E(S.db_title(so['db']))} 「{h}」</a>"
    k = ", ".join(x for x in (S.level_text(so["level"], so["extra"]), when(so["period"] or "")) if x) if so and kind else ""
    return h + (f" <span class='small'>({E(k)})</span>" if k else "")


def stmt_core(sid: int, v: dict, small: bool = False) -> tuple[str, str, object, bool]:
    st = S.app().st
    r = st.one("SELECT * FROM stmt WHERE id = ?", sid)
    a, b = ends(r)
    g = (edges_of_stmt(v).get(sid) or {}).get("근거_등급", "")
    guess = bool(S.golden_label(g))
    head = (f"<div class='sc-s'>{sentence(r, a, b, True)} <span class='sc-lay {'fact' if r['layer'] == '층1' else 'rule'}'>{E(layer_tag(r, guess))}</span></div>")
    evs = evs_of(r, a, b)
    out = ""
    for e in evs[:1 if small else 2]:
        rows = pair_rows(e["pid"], e["quote"], a, b) if e["quote"] else [("원문", "<span class='small'>원문 인용이 적혀 있지 않습니다</span>")]
        out += rows_html([*rows, ("출처", src_html(e["title"], e["so"], e["pid"], sid, a, b))])
    left = len(evs) - (1 if small else 2)
    if not evs:
        out = "<p class='sc-n'>붙은 근거가 없습니다.</p>"
    elif left > 0:
        out += f"<p class='sc-n'><a href='{U(U2.href(f'stmt:{sid}'))}'{side('s', sid)}>근거 {left}개 더</a></p>"
    return head, out, r, guess


def stmt_mat(i: dict, v: dict) -> tuple[str, str, str]:
    sid = int(i["t"][5:])
    head, out, r, guess = stmt_core(sid, v)
    rel = S.REL_NAME.get(r["rel"], "") or {"ekc:isPerformedAt": "치르는 곳", "ekc:isHeldAt": "열린 곳", "ekc:mentions": "언급", "ekc:isWornIn": "입는 의례",
                                           "ekc:goesWith": "함께 놓음", "ekc:administrates": "주관"}.get(r["rel"], r["rel"])
    sub = [f"관계 <b>{E(rel)}</b>"]
    if who := (loads(r["extra"], {}) or {}).get("status"):
        sub.append("그 일에서의 신분 " + node_a(e := end_of(who), E(e["name"])))
    if r["aspect"]:
        sub.append(E(r["aspect"]))
    if r["period"] and len(r["period"]) > 4:
        sub.append(f"시기 {E(when(r['period']))}")
    if r["rel"] == acts.LAST_REL:
        sub.append("까닭을 적는 관계")
    if r["broader"]:
        sub.append("근거가 일부만 말함")
    if r["owner"] and i["kind"] == "xstmt" and "모범 예시" not in (end_of(r["s"])["sub"], end_of(r["o"])["sub"]):
        sub.append("그날의 일: " + E(S.app().st.val("SELECT title FROM exemplar WHERE id = ?", r["owner"], default="") or r["owner"]))
    head += f"<div class='sc-m'>{' / '.join(sub)}</div>"
    if r["state"] == "거부":
        return head, "틀린 말로 보아 뺀 것이 맞습니까?", out
    if r["rel"] == "ekc:depicts":
        j = r["judge"] or "정하지 않음"
        return head, f"정한 판정 '{E(j)}'{'이' if (ord(j[-1]) - 0xAC00) % 28 else '가'} 맞습니까?", \
            (f"<p class='sc-n'>{E(j)}: {E(S.JUDGE_MEAN[j])}</p>" if j in S.JUDGE_MEAN else "") + out
    if guess:
        return head, "이 근거로 이렇게 보아도 됩니까?", f"<p class='sc-n'>{E(S.golden_label((edges_of_stmt(v).get(sid) or {}).get('근거_등급', '')))}</p>" + out
    return head, "이 근거가 이 말을 합니까?", out


def node_spot(n, e: dict) -> list[tuple[str, str]]:
    first = None
    k = 0
    for p, sp, qs in S._node_pages(n):
        text = p["text"] or ""
        at = spots(text, e)
        for a, b in [x for x in at if not qs or any(x[0] < q[1] and x[1] > q[0] for q in qs)] or at[:2]:
            rows = _around(p, text, a, b, e)
            row = [*rows, ("출처", _page_src(p, n["id"]))]
            if "class='m1'" in rows[1][1]:
                return row
            first = first or row
            k += 1
            if k >= 12:
                return first
    if first is None:
        for p, x in name_pages(n, e, 6):
            return [*_around(p, p["text"], *x, e), ("출처", _page_src(p, n["id"]))]
    return first or []


def name_pages(n, e: dict, limit: int = -1) -> list[tuple]:
    st = S.app().st
    mine = [x for x in e["han"] if len(x) >= 2 and st.val("SELECT 1 FROM node WHERE hanja = ? AND id != ?", x, n["id"]) is None]
    out: dict[str, tuple] = {}
    for t in mine[:3]:
        for p in st.q("SELECT p.* FROM passage p LEFT JOIN trans t ON t.passage = p.id AND t.kind = ? WHERE p.text LIKE ? "
                      "ORDER BY p.section = ? DESC, t.passage IS NULL, p.article, p.ord LIMIT ?", S.TR_KIND, f"%{t}%", t, limit):
            if at := S.find_all(p["text"] or "", t):
                out.setdefault(p["id"], (p, at[0]))
    return list(out.values())


def _around(p, text: str, a: int, b: int, e: dict, room: int = 16, link: bool = True) -> list[tuple[str, str]]:
    para = text.rfind("\n\n", 0, a) + 1, text.find("\n\n", b)
    lo, hi = max(para[0], a - room), min(para[1] if para[1] >= 0 else len(text), b + room)
    lo, _, _, hi = _whole(text, lo, a, b, hi)
    han = quote_html(text, [(lo, lo, hi, hi)], e, None, link)
    return [("원문", f"<span class='sc-han'>{han}</span>"), ("국역", tr_dd(p["id"], [(text[max(lo, a - 8):min(hi, b + 6)], a)], e, link=link))]


def _page_src(p, node: str = "") -> str:
    st = S.app().st
    so = st.one("SELECT key, title, level, period, extra, url, db FROM source WHERE key = ?", "장서각센터:" + p["article"])
    return src_html((so["title"] if so else "") or p["section"] or p["article"], so, p["id"], kind=False, node=node)


def dict_row(d: dict, name: str) -> str:
    r = S.app().st.one("SELECT * FROM source WHERE key = ?", d.get("key", ""))
    x = (loads(r["extra"], {}) or {}) if r else {}
    t = (r["title"] if r else "") or d.get("title", "") or d.get("key", "")
    df = _first(str(x.get("def") or x.get("definition") or ""))
    df = "" if "이미지 자료만" in df else df
    url = (r["url"] if r else "") or d.get("url", "")
    diff = S.badge("표제가 이름과 다름", "b-wait") if re.sub(r"\(.*", "", t).strip() != name else ""
    db = (r["db"] if r else "") or d.get("db", "")
    open_ = side("d", r["key"]) if r else " target='_blank'"
    return (f"<li><a href='{H(url)}'{open_} rel='noopener' title='{E(S.db_title(db))}'><b>{E(t)}</b></a> <span class='small'>{E(db)}</span> {diff}"
            + (f"<div>{E(df)}</div>" if df else "<span class='small'>저장된 뜻풀이 없음(눌러서 봄)</span>") + "</li>")


def class_row(sub: str) -> tuple[str, str]:
    mean = CLASS_MEAN.get(sub) or _first(S.CLASS_WEB_DESC.get(sub) or S.CLASS_WEB_DESC.get(S.class_name(sub)) or "", 80)
    return "범주", f"<b>{E(S.class_name(sub))}</b>" + (f" <span class='small'>{E(mean)}</span>" if mean else "")


def book_a(key: str, title: str) -> str:
    p = S.app().st.one("SELECT record, article, page FROM passage WHERE article = ? ORDER BY ord LIMIT 1", P.article_of(key))
    return f"<a href='{page_href(p)}'{side('d', key)}>{E(src_name(title))}</a>" if p else E(src_name(title))


def node_mat(i: dict, v: dict) -> tuple[str, str, str]:
    st = S.app().st
    n = node_row(i["t"][5:])
    e = end_of(n["id"])
    dl = [d for d in loads(n["dict"], []) or [] if isinstance(d, dict)]
    book = [d for d in dl if str(d.get("key", "")).startswith("장서각센터:")]
    dic = [d for d in dl if d not in book]
    alt = loads(n["alt"], []) or []
    meta = ([f"다른 이름 {E(', '.join(alt))}"] if alt else []) + ([f"시기 {E(when(n['period']))}"] if n["period"] else [])
    cls = class_row(n["sub"])
    head = f"<div class='sc-s'>{end_html(e, 'm1', link=True)}</div>" + (f"<div class='sc-m'>{' / '.join(meta)}</div>" if meta else "")
    spot = node_spot(n, e)
    if n["state"] == "버림":
        return head, "이 노드를 쓰지 않기로 버린 것이 맞습니까?", rows_html([*spot, cls]) + ("" if spot else "<p class='sc-n'>원문에서 이 이름을 찾지 못했습니다.</p>")
    if n["state"] == "합쳐짐":
        to = end_of(n["replaced_by"] or "")
        return head, f"{end_html(to, 'm2', link=True)}에 합친 것이 맞습니까?", rows_html([*spot, cls])
    if n["sub"] in ("사건", "모범 예시"):
        rows: list[tuple[str, str]] = []
        for p, _, qs in S._node_pages(n):
            hit = [x for x in spots(p["text"] or "", e) if not rows]
            if hit:
                rows = [*_around(p, p["text"], hit[0][0], hit[0][1], e, 12), ("출처", _page_src(p, n["id"]))]
        return head, "이 이름과 시기가 원문이 말하는 그 일과 맞습니까?", rows_html([*rows, ("원문 날짜", E(n["orig_date"] or "")), cls])
    if dic:
        lis = "".join(dict_row(d, n["name"]) for d in dic[:3]) + (f"<li class='small'>{len(dic) - 3}개 더</li>" if len(dic) > 3 else "")
        return head, "이 이름과 이은 사전 항목이 같은 것입니까?", \
            rows_html([("사전", f"<ul class='sc-ul'>{lis}</ul>"), *spot, cls])
    bk = ", ".join(book_a(d["key"], d.get("title", "")) for d in book[:2])
    return head, "이름과 범주가 원문이 말하는 것과 맞습니까?", \
        rows_html([("사전", "<span class='small'>맞는 항목이 없어 " + (f"의궤 조목에 이었습니다: {bk}" if bk else "잇지 않았습니다") + "</span>"), *spot, cls])


def source_mat(i: dict, v: dict) -> tuple[str, str, str]:
    st = S.app().st
    key = i["t"][7:]
    r = st.one("SELECT * FROM source WHERE key = ?", key)
    ex = loads(r["extra"], {}) or {}
    lv = S.level_text(r["level"], ex)
    par = P.parent_of(ex)
    sc = S.SRC.scope_of(r["level"] or "", ex)
    head = (f"<div class='sc-s'>{E(src_name(r['title'] or key))}</div>"
            + ("" if key.startswith("장서각센터:") else f"<div class='sc-m'>{E(S.db_title(r['db']))}의 항목</div>") +
            f"<div class='sc-v'>종류 <b>{E(lv or '정하지 않음')}</b> <span class='sc-bar'>/</span> 시기 <b>{E(when(r['period'] or '') or '비워 둠')}</b></div>")
    mean = LEVEL_MEAN.get(r["level"] or "", "")
    rows = [("종류의 뜻", E(mean + (f". {sc}은 {SCOPE_MEAN[sc]}" if sc in SCOPE_MEAN else "")))] if mean else []
    art = P.article_of(key)
    pid = text = ""
    at0 = 0
    if par:
        rng = ex.get(P.RANGE) or {}
        try:
            sg = P.resolve(st, par, rng.get("시작_면", ""), rng.get("시작_글", ""), rng.get("끝_면", ""), rng.get("끝_글", ""))["segs"][0]
            pid, text = sg["pid"], sg["text"]
            at0 = (st.val("SELECT text FROM passage WHERE id = ?", pid, default="") or "").find(text[:12])
        except P.PartError:
            rows.append(("원문", "<span class='small'>범위의 글을 지금 원문에서 찾지 못했습니다</span>"))
    elif art:
        p = st.one("SELECT id, text FROM passage WHERE article = ? ORDER BY ord LIMIT 1", art)
        if p:
            pid, text = p["id"], p["text"] or ""
            t0 = ex.get("section") or ""
            if t0 and text.lstrip().startswith(t0) and len(text.strip()) > len(t0) + 8:
                text = text.lstrip()[len(t0):].lstrip()
    if text:
        seg = re.sub(r"\n+", lambda m: " " if len(m[0]) > 1 else "", text.strip())
        cut = seg[:64]
        tr = tr_dd(pid, [(re.sub(r"〔[^〕]*(?:〕|$)", "", cut).strip()[:16], max(0, at0))], n=100)
        own = [d[0] for d in _tr_doc(pid) if d[2] >= 0 and d[0].endswith("다.")]
        if NOT_FOUND in tr and own and not par:
            tr = f"{tr_html((own[0], 0, 0), None, None, 100)} {GUESS}"
        rows += [("첫머리", f"<span class='sc-han'>{E(cut)}{'…' if len(seg) > 64 else ''}</span>"),
                 ("국역", tr)]
        p = st.one("SELECT record, article, page FROM passage WHERE id = ?", pid)
        rows.append(("범위" if par else "출처", f"<a href='{page_href(p)}'{side('d', key) if par else side('p', pid)}>"
                     + (E(P.range_label(ex.get(P.RANGE) or {})) if par else "원문 열기" + (f" ({E(span)})" if (span := P.page_span(st, key)) else "")) + "</a>"))
    lines = [x for x in acts.part_lines(st, key) if x["state"] != "거부"]
    if not text:
        q = next((x["quote"] for x in lines if x["quote"]), "")
        rows.append(("쓴 구절", E(_one(q, 120)) if q else ""))
        rows.append(("출처", f"<a href='{H(r['url'])}'{side('d', key)} rel='noopener'>{E(S.db_title(r['db']))}에서 열기</a>" if r["url"] else ""))
    ns = len({x["stmt"] for x in lines})
    np = len(S.part_list(st, key)) if art and not par else 0
    note = (f"이 자료를 근거로 든 진술 {ns}개" if ns else "이 자료를 근거로 든 진술은 없습니다") + (f". 따로 나눈 대목 {np}개는 자기 종류와 시기를 가짐" if np else "")
    return head, "이 자료의 종류와 시기가 맞습니까?", rows_html(rows) + f"<p class='sc-n'>{note}</p>"


def db_mat(i: dict, v: dict) -> tuple[str, str, str]:
    st = S.app().st
    db = i["t"][3:]
    d = st.one("SELECT * FROM dbinfo WHERE db = ?", db)
    n, alone = RIGHTS.impact(st, db)
    val = d["rights"] or "정하지 않음"
    head = (f"<div class='sc-s'>{E(d['title'] or db)}</div><div class='sc-v'>이용 조건 <b>{E(val)}</b>"
            f" <span class='small'>{E(RIGHTS_MEAN.get(val, ''))}</span></div>")
    nd = sum(any(isinstance(x, dict) and str(x.get("key", "")).startswith(db + ":") for x in loads(r["dict"], []) or [])
             for r in st.q("SELECT dict FROM node WHERE state = '정식' AND INSTR(dict, ?) > 0", db + ":"))
    return head, "이용 조건이 맞습니까?", rows_html([
        ("라이선스", E(d["license"] or "적힌 것이 없음")),
        ("쓰임", (f"근거로 든 진술 {n}개" + (f"(다른 근거가 없는 것 {alone}개)" if alone else "") if n else "근거로 든 진술 없음")
         + (f", 이 DB의 항목에 이은 노드 {nd}개" if nd else ""))])


def clash_ask(state: str, kd: str) -> str:
    return ("두 근거의 말이 어긋나지 않는다고 보는 것이 맞습니까?" if state != CLASH.DIFF else "다른 짝이 맞습니까?" if kd == CLASH.PAIRED_KIND
            else "두 근거가 같은 일을 서로 다르게 말한다고 보는 것이 맞습니까?")


def clash_mat(i: dict, v: dict) -> tuple[str, str, str]:
    x = i["value"]
    kd = x["종류"]
    cols = ""
    for sid in x["진술"]:
        head, out, _, _ = stmt_core(sid, v, True)
        cols += f"<div>{head}{out}</div>"
    res = f"{E(x['상태'])}" + (f" ({E(kd)})" if kd else "")
    return (f"<div class='sc-v'>정한 결론 <b>{res}</b>" + (f" <span class='small'>{E(CLASH_MEAN[kd])}</span>" if kd in CLASH_MEAN else "") + "</div>",
            clash_ask(x["상태"], kd), f"<p class='sc-n'>두 진술은 모두 남습니다.</p><div class='sc-two'>{cols}</div>")


def exemplar_mat(i: dict, v: dict) -> tuple[str, str, str]:
    st = S.app().st
    x = v["exemplars"][i["t"][9:]]
    ex = loads(x["extra"], {}) or {}
    n = st.val("SELECT COUNT(*) FROM stmt WHERE owner = ? AND state != '거부'", x["id"], default=0)
    src = []
    for s in loads(x["sources"], []) or []:
        t = re.sub(r"\([^()]*~[^()]*\)$", "", s.get("title", ""))
        p = st.one("SELECT id, record, article, page FROM passage WHERE id = ?", (s.get("passages") or [""])[0])
        src.append(f"<a href='{page_href(p)}'{side('p', p['id'], f'?x={urllib.parse.quote(x['id'])}')}>{E(src_name(t))} {E(p['page'])}면</a>" if p else book_a(s.get("key", ""), t))
    rit = node_a(e := end_of(x["ritual"]), E(e["name"] + (f"({e['hj']})" if e["hj"] else ""))) if x["ritual"] else "없음"
    head = (f"<div class='sc-s'>{E(x['title'] or x['id'])}</div><div class='sc-v'>때 <b>{E(when(x['period'] or '') or '미상')}</b> <span class='sc-bar'>/</span> "
            f"의례 <b>{rit}</b> <span class='sc-bar'>/</span> <b>{E(x['approval'] or golden.WAIT)}</b></div>")
    return head, "때와 의례, 요약이 사료가 말하는 것과 맞습니까?", rows_html([("요약", E(_one((ex.get("action") or {}).get("text") or "", 200))), ("사료", ", ".join(src)), ("줄", f"{n}개. 줄마다의 판정은 진술 카드에서")])


def scene_mat(i: dict, v: dict) -> tuple[str, str, str]:
    x, s = i["value"], v["scenes"][i["t"][6:]]
    head = (f"<div class='sc-s'>{E(s['title'] or s['id'])}</div><div class='sc-v'>묘사의 출처 <b>{E(x['묘사의 출처'] or '없음')}</b> <span class='sc-bar'>/</span> "
            f"누락 <b>{len(x['누락'])}개</b> <span class='sc-bar'>/</span> <b>{E(x['승인'])}</b></div>")
    return head, "묘사가 근거가 된 진술이 말하는 것과 맞고, 빠진 것이 없습니까?", rows_html([("요약", E(_one(s["summary"] or "", 200)))])


MAT = {"stmt": stmt_mat, "xstmt": stmt_mat, "sstmt": stmt_mat, "node": node_mat, "source": source_mat, "db": db_mat, "clash": clash_mat,
       "exemplar": exemplar_mat, "scene": scene_mat}


def firsts(i: dict) -> list[str]:
    return list(i.get("first") or dict.fromkeys(r["by"] for r in i["recs"] if r["by"] and not SECOND.is_judge(r["by"])))


def first_line(i: dict) -> str:
    fs = firsts(i)
    if not fs:
        return ""
    x = i["value"].get("맞음과 틀림", "")
    memos = [m for r in reversed(i["recs"]) if r["by"] in fs and (m := _one(r["memo"] or "", 110)) and not re.fullmatch(r"[a-z_]+", m)]
    memo = next((m for m in memos if len(m) >= 8), memos[0] if memos else "")
    return f"<p class='sc-f'><b>1차 판정</b> {E(', '.join(fs))}{', ' + E(x) if x else ''}{f'. <span>{E(memo)}</span>' if memo else ''}</p>"


def doubt_lines(t: str) -> str:
    rows = S.app().st.q("SELECT * FROM doubt WHERE target = ? AND COALESCE(key, '') NOT LIKE ? ORDER BY state = ? DESC, id DESC", t, acts.SECOND_KEY + "%", acts.DOUBT_LEFT)
    if not rows:
        return ""
    r = rows[0]
    left = r["state"] == acts.DOUBT_LEFT
    more = f" <span class='small'>(의심 {len(rows) - 1}개 더)</span>" if len(rows) > 1 else ""
    return rows_html([("의심", E(_ask_part(r["text"])) + more), ("남긴 까닭" if left else "답", E(_one(r["answer"] or "", 130)) or "<span class='small'>아직 답이 없습니다</span>")])


def ev_diff(old: list, new: list) -> list[str]:
    st = S.app().st

    def nm(k: str) -> str:
        return E(re.sub(r"^\S+ ", "", src_name(st.val("SELECT title FROM source WHERE key = ?", k, default="") or k)))

    def at(x: list) -> str:
        return (E(x[1].split(":")[-1]) + "면 " if x[1] else "") + (f"「{E(S.short_text(re.sub(chr(10), '', x[2]), 24))}」" if x[2] else "")
    cut, put = [x for x in old if x not in new], [x for x in new if x not in old]
    out, moved = [], {}
    for x in list(cut):
        y = next((y for y in put if y[1:] == x[1:]), None)
        if y:
            moved.setdefault((x[0], y[0]), []).append(x)
            cut.remove(x)
            put.remove(y)
    out += [f"근거 자료: {nm(a)} → <b>{nm(b)}</b> <span class='small'>(인용은 그대로)</span>" for a, b in moved]
    return out + [f"근거에서 뺌: <s>{nm(x[0])} {at(x)}</s>" for x in cut] + [f"근거를 더함: <b>{nm(x[0])}</b> {at(x)}" for x in put]


def change_html(i: dict) -> str:
    ch = SECOND.changes((i["last"] or {}).get("extra", {}).get("값"), i["value"])
    out = []
    for k, (a, b) in ch.items():
        if k == "근거":
            out += ev_diff(a or [], b or [])
        elif k in ("시기", "때"):
            out.append(f"{E(CRIT.key_name(k))}: {E(when(a or '') or '빈칸')} → <b>{E(when(b or '') or '빈칸')}</b>")
        else:
            out.append(U2.change_line(k, a, b))
    return "".join(f"<li>{x}</li>" for x in out)


def top_box(i: dict, v: dict, me: str) -> str:
    last, out = i["last"], ""
    if i["open"] and i["state"] in (SECOND.YET, SECOND.AGAIN):
        out += f"<p class='sc-w'>아직 동의할 수 없습니다: {E(i['open'])}.</p>"
    if U2.copied(i) and i["state"] == SECOND.AGAIN and not i["open"]:
        did = "".join(f"<li>{U2.change_line(k, a, b)}</li>" for k, (a, b) in (last["extra"].get("바뀐 값") or {}).items())
        ch = change_html(i)
        after = f"<ul class='sc-ul'>{ch}</ul>" if ch else "없음"
        head = "나의" if SECOND.is_judge(me) else f"{E(last['by'])}님의"
        out += (f"<div class='sc-w'><b>{E(U2.copied_line(i, me))}</b>"
                + rows_html([(f"{head} 앞선 2차 판정", f"{E(last['value'])}. {E(_one(last['why'] or '', 160))}"), ("그때 고친 값", f"<ul class='sc-ul'>{did}</ul>" if did else ""),
                             ("그 뒤에 바뀐 값", after)]) + "</div>")
    elif U2.to_judge(i) and last:
        out += (f"<div class='sc-w'>{rows_html([(E(last['by']) + '님의 제안', E(_one(' / '.join(x for x in (last['fix'], last['why']) if x), 160)))])}"
                + (f"<div class='sc-n'>{U2.SUG_HOW}</div>" if SECOND.is_judge(me) else "") + "</div>")
    elif i["state"] == SECOND.AGAIN and last:
        ch = change_html(i)
        ul = f"<ul class='sc-ul'>{ch}</ul>" if ch else "값은 그대로입니다."
        if last["value"] == SECOND.SUGGEST:
            ans = i["re"][-1] if i["re"] else None
            mine = "내 제안" if last["by"] == me else f"{last['by']}의 제안"
            out += f"<div class='sc-w'>{rows_html([(E(mine), E(_one(' / '.join(x for x in (last['fix'], last['why']) if x), 160))), ('답' if ans is None else f'답({E(ans['by'] or '')})', E(_one(ans['why'] or '', 160) or '까닭 없이 값을 고침') if ans else ''), ('바뀐 값', ul)])}</div>"
        else:
            out += f"<div class='sc-w'><b>{'나의' if last['by'] == me else E(last['by'] or '') + '님의'} 앞선 2차 판정({E(last['value'])}) 뒤에 바뀐 값</b>{ul}{rows_html([('그때의 사유', E(_one(last['why'] or '', 160)))]) if last['value'] == SECOND.REVIEW else ''}</div>"
    elif i["state"] == SECOND.HOLD and last and last["by"] != me:
        sug = next((r for r in reversed(i["hist"]) if r["value"] == SECOND.SUGGEST and r["by"] == last["by"]), None) if last["extra"].get(SECOND.OVER) else None
        ans = next((r for r in reversed(i["hist"]) if r["value"] == SECOND.REJUDGE), None) if sug else None
        rows = [(f"{E(sug['by'])}의 제안", E(_one(" / ".join(x for x in (sug["fix"], sug["why"]) if x), 160)))] if sug else []
        rows += [(f"{E(ans['by'])}의 답", E(_one(ans["why"] or "", 160) or "까닭 없이 값을 고침"))] if ans else []
        out += f"<div class='sc-w'>{rows_html([*rows, (('넘긴 까닭' if sug else '보류한 까닭') + '(' + E(last['by'] or '') + ')', E(_one(last['why'] or '', 160)))])}</div>"
    why, d = U2.why_text(i, me), doubt_lines(i["t"])
    named = i.get("named")
    if named and i["who"] == [named["who"]]:
        return out + ("" if U2.copied(i) or not why else f"<p class='sc-y'>{'내가' if SECOND.among(me, i['who']) else E(named['who']) + '님이'} 볼 까닭: {E(why)}</p>") + (f"<div class='sc-d'>{d}</div>" if d else "")
    if why and not (d and "의심" in why) and "다시 확인" not in why and not (i["state"] == SECOND.HOLD and "넘겨받" in why):
        g = (edges_of_stmt(v).get(int(i["t"][5:])) or {}).get("근거_등급", "") if "등급" in why and i["t"].startswith("stmt:") else ""
        out += f"<p class='sc-y'>{E(U2.judge_as('이/가', me))} 볼 까닭: {E(why)}{f'. 지금 등급 {E(g)}({E(S.GRADE_MEAN[g])})' if g in S.GRADE_MEAN else ''}</p>"
    return out + (f"<div class='sc-d'>{d}</div>" if d else "")


def cid(t: str) -> str:
    return "sc-" + hashlib.sha256(t.encode("utf-8")).hexdigest()[:10]


def path_of(t: str) -> str:
    return U2.href(t).replace("/second/", "/second/card/", 1)


def _form(i: dict, nxt: str, value: str, inner: str, act: str = "second_save") -> str:
    hid = {"target": i["t"], "seen": i["digest"], "value": value} if act == "second_save" else {"target": i["t"], "id": str((i["last"] or {}).get("id", ""))}
    return (f"<form method='post' action='{U('/act')}' class='sc-form'>{S.hidden(act, nxt)}"
            + "".join(f"<input type='hidden' name='{k}' value='{E(x)}'>" for k, x in hid.items()) + inner + "</form>")


def _text(name: str, label: str, mark: str, ph: str, val: str = "") -> str:
    rows = min(12, max(2, sum(1 + len(x) // 45 for x in val.split("\n")))) if val else 2
    return f"<label>{label} {mark}<textarea name='{name}' rows='{rows}' required maxlength='{SECOND.LIMIT}' placeholder='{E(ph)}'>{E(val)}</textarea></label>"


def _review_form(i: dict, nxt: str, val: str = "") -> str:
    t = i["t"]
    return _form(i, nxt, SECOND.REVIEW, f"<p class='sc-n'>{E(U2.VALUE_MEAN[SECOND.REVIEW].replace('{나감}', U2.review_out(t)))}</p>"
                 + _text("why", "사유(꼭)", S.expert_memo(t), "무엇을 정할 수 없고 무엇을 더 보아야 하는지", val) + "<button class='pri'>저장</button>")


def _fix_form(i: dict, nxt: str, val: str = "") -> str:
    return _form(i, nxt, SECOND.ASKED, f"<p class='sc-n'>{E(U2.VALUE_MEAN[SECOND.ASKED])}</p>"
                 + _text("fix", U2.FIX_ASK, S.gold_memo(), U2.fix_hint(i), val) + "<button class='pri'>저장</button>")


def edit_form(i: dict, me: str, nxt: str) -> str:
    if not SECOND.can_edit(i, me):
        return ""
    last = i["last"]
    form = _review_form(i, nxt, last["why"] or "") if i["state"] == SECOND.REVIEW else _fix_form(i, nxt, last["fix"] or "")
    return f"<details><summary class='btn sm'>고치기</summary>{form}</details>"


def _why(ph: str) -> str:
    return _text("why", "까닭(꼭)", S.gold_memo(), ph)


def buttons(i: dict, me: str, nxt: str) -> str:
    det = U(U2.href(i["t"]))
    no = SECOND.can_save(i, me)
    if i["kind"] in LOOK_ONLY:
        return f"<div class='sc-b'><a class='btn{'' if no else ' pri'}' href='{det}'>자세히 보{'기' if no else '고 판정'}</a>{f'<span class=small>{E(no)}</span>' if no else ''}</div>"
    if no:
        return f"<div class='sc-b'><span class='small'>{E(no)}</span> <a href='{det}'>자세히</a></div>"
    if SECOND.is_judge(me):
        t = i["t"]
        out = "" if i["open"] else (
            _form(i, nxt, SECOND.AGREE, "<button class='pri sc-ok'>동의</button>")
            + f"<details name='{cid(t)}'><summary class='btn'>{SECOND.REVIEW}</summary>"
            + _review_form(i, nxt) + "</details>")
        out += (f"<details name='{cid(t)}'><summary class='btn'>{U2.FIX_NAME}</summary>"
                + _fix_form(i, nxt) + "</details>")
        return U2.left_note(t) + f"<div class='sc-b'>{out}<a class='sc-more' href='{det}'>자세히</a></div>"
    again = SECOND.SUGGEST not in SECOND.choices(i, me)
    ch = SECOND.about_choices(S.app().st, i["t"])
    ab = ("<label>무엇에 대한 것입니까(꼭)<select name='about' required><option value=''>고르세요</option>"
          + "".join(f"<option value='{E(x)}'>{E(CRIT.key_name(x))}</option>" for x in ch) + "</select></label>") if ch else ""
    hint = SUG_HINT.get(i["kind"], "예: 관계는 쓰임")
    out = "" if i["open"] else _form(i, nxt, SECOND.AGREE, "<button class='pri sc-ok'>동의</button>")
    if again:
        out += (f"<details name='{cid(i['t'])}'><summary class='btn'>{E(U2.passed(me))}</summary>"
                + _form(i, nxt, SECOND.HOLD, "<input type='hidden' name='over' value='1'>" + _why(f"{U2.judge_as('이/가', me)} 무엇을 보아야 하는지")
                        + "<button class='pri'>넘기기</button>") + "</details>")
    else:
        out += (f"<details name='{cid(i['t'])}'><summary class='btn'>수정 제안</summary>"
                + _form(i, nxt, SECOND.SUGGEST, ab + f"<label>고칠 값(비워도 됩니다) {S.gold_memo()}<textarea name='fix' rows='1' maxlength='{SECOND.LIMIT}' placeholder='{E(hint)}'></textarea></label>"
                        + _why("무엇이 왜 다른지") + f"<button class='pri'>제안 보내기</button> <span class='small'>{E(U2.judge_as('이/가', me)) if SECOND.to_judge(i.get('named'), me) else '1차 판정한 사람이'} 다시 정합니다</span>") + "</details>")
        out += (f"<details name='{cid(i['t'])}'><summary class='btn'>보류</summary>"
                + _form(i, nxt, SECOND.HOLD, _why("무엇이 더 필요한지") + "<button class='pri'>보류로 저장</button>"
                        + f" <span class='small'>{E(U2.judge_as('이/가', me))} 이어서 봅니다</span>") + "</details>")
    return f"<div class='sc-b'>{out}<a class='sc-more' href='{det}'>자세히</a></div>"


def note_html(i: dict) -> str:
    t = SECOND.note_of(S.app().st, i)
    return f"<div class='sc-a'><b>에이전트 의견</b> <span class='small'>틀릴 수 있음</span><div>{E(t)}</div></div>" if t else ""


def is_done(i: dict, me: str) -> bool:
    last = i["last"]
    return i["state"] in (*SECOND.DONE, SECOND.ASKED) or (i["state"] == SECOND.SUGGEST and not (SECOND.is_judge(me) and SECOND.among(me, i["who"]))) or bool(i["state"] == SECOND.HOLD and last and last["by"] == me)


def short_name(i: dict) -> str:
    if i["t"].startswith("stmt:"):
        r = S.app().st.one("SELECT * FROM stmt WHERE id = ?", int(i["t"][5:]))
        return re.sub(r"<span class='sc-(?:hj|sub)'>.*?</span>", "", sentence(r, *ends(r)))
    if i["kind"] == "source":
        return E(src_name(U2.name_text(i)))
    return E(S.node_name(i["t"][5:]) if i["kind"] == "node" else U2.name_text(i))


def done_card(i: dict, me: str, nxt: str) -> str:
    last = i["last"] or {}
    mine = last.get("by") == me and bool(me)
    word = {SECOND.AGREE: "동의함", SECOND.FIX: "직접 고침", SECOND.ASKED: "고칠 것을 적음, 반영을 기다림", SECOND.SUGGEST: "제안함, 답을 기다림", SECOND.HOLD: "보류함"}.get(i["state"], i["state"])
    if i["state"] == SECOND.HOLD and last.get("extra", {}).get(SECOND.OVER):
        word = U2.passed(me)
    undo = SECOND.can_undo(i, me)
    cls = U2.STATE_CLS[i["state"]]
    return (f"<div class='sc-one'>{S.badge(word, cls)} <span class='sc-nm'>{short_name(i)}</span>"
            + ("" if mine else f" <span class='small'>{E(last.get('by') or '')}</span>")
            + edit_form(i, me, nxt)
            + (_form(i, nxt, "", "<button class='sm'>되돌리기</button>", "second_undo") if undo else "")
            + f"<a class='sc-more' href='{U(U2.href(i['t']))}'>자세히</a></div>")


def card(i: dict, v: dict, me: str, nxt: str = "", err: str = "") -> str:
    t = i["t"]
    nxt = nxt or f"/second#{cid(t)}"
    done = is_done(i, me)
    top = (f"<section class='sc tr-snip' id='{cid(t)}' tabindex='-1' data-t='{E(t)}' data-src='{E(U(path_of(t)))}' data-next='{E(path_of(t))}' data-done='{int(done)}' data-n='{i['n']}'"
           f"{' data-err=1' if err else ''}>")
    bad = f"<p class='sc-e' role='alert'>{E(err)}</p>" if err else "<p class='sc-e' role='alert' hidden></p>"
    if done:
        return f"{top}{done_card(i, me, nxt)}{bad}</section>"
    head, ask, mat = MAT[i["kind"]](i, v)
    st_ = U2.badge_of(i["state"]) if i["state"] != SECOND.YET else ""
    no = f" (진술 {E(t[5:])})" if t.startswith("stmt:") else ""
    return (f"{top}<div class='sc-k'><span>{i['n']}번 {E(SECOND.KINDS[i['kind']])}{no}</span>{st_}</div>{head}"
            + top_box(i, v, me) + (f"<p class='sc-ask'>{ask}</p>" if ask else "") + mat + note_html(i) + first_line(i) + bad + buttons(i, me, nxt) + "</section>")


def deck(items: list[dict], v: dict, me: str, nxt: str = "") -> str:
    out, k = [], None
    n = sum(not is_done(i, me) for i in items)
    for i in items:
        if i["kind"] != k:
            out.append(("</div>" if k else "") + f"<div class='sc-grp' data-sc-grp><h3>{E(SECOND.KINDS[i['kind']])} "
                       f"<span class='small'>남은 것 <b data-sc-left='grp'>{sum(1 for x in items if x['kind'] == i['kind'] and not is_done(x, me))}</b></span></h3>")
            k = i["kind"]
        out.append(card(i, v, me, nxt))
    return (HEAD + f"<div class='sc-deck' id='second-deck' data-sc-deck data-left='{n}'>" + "".join(out) + ("</div>" if k else "")
            + f"<p class='sc-end' data-sc-end tabindex='-1'{'' if n == 0 and items else ' hidden'}>볼 것을 모두 보았습니다.</p></div>")


CSS = """
.sc-deck{max-width:920px}.sc{--m1:#d5e6fb;--m1i:#12386f;--m2:#ffe2bd;--m2i:#6b3d00;background:var(--card);color:var(--ink);border:1px solid var(--line);border-radius:10px;padding:14px 18px;margin:12px 0;scroll-margin-top:76px;overflow-wrap:anywhere;outline:0}
.sc:focus-visible{border-color:var(--acc)}.sc.busy{opacity:.55;pointer-events:none}
.sc .m1,.sc .m2{font-weight:700;border-radius:3px;padding:0 2px;-webkit-box-decoration-break:clone;box-decoration-break:clone}.sc .m1{background:var(--m1);color:var(--m1i)}.sc .m2{background:var(--m2);color:var(--m2i)}
.sc-k{display:flex;gap:8px;align-items:center;font-size:12.5px;color:var(--sub)}
.sc-s{font-size:19px;line-height:1.55;font-weight:600;margin:2px 0}a.sc-nd{color:inherit;text-decoration:underline dotted var(--sub) 1px;text-underline-offset:5px}a.sc-nd:hover{text-decoration-style:solid}a.sc-in{color:inherit;cursor:pointer;text-decoration:underline dotted rgba(90,100,115,.7) 1px;text-underline-offset:4px;-webkit-user-drag:none}a.sc-in,a.sc-in *{-webkit-user-select:text;user-select:text}a.sc-in:hover{text-decoration-style:solid;text-decoration-color:currentColor}.sc-hj{font-size:.72em;font-weight:400;color:var(--sub);margin-left:2px;font-family:"Noto Serif CJK KR","Songti SC",serif}
.sc-sub{font-size:.62em;font-weight:400;color:var(--sub);border:1px solid var(--line);border-radius:8px;padding:0 5px;vertical-align:2px;white-space:nowrap}
.sc-lay{display:inline-block;font-size:12.5px;font-weight:600;line-height:1.5;border-radius:10px;padding:0 8px;vertical-align:2px;border:1px solid var(--line);color:var(--sub)}.sc-lay.fact{border-color:var(--ok);color:var(--ok)}.sc-lay.rule{border-color:var(--acc);color:var(--acc)}
.sc-m{font-size:13px;color:var(--sub)}.sc-v{font-size:15px}.sc-bar{color:var(--line);margin:0 4px}
.sc-ask{font-size:15.5px;font-weight:700;margin:12px 0 6px;padding-top:10px;border-top:1px solid var(--line)}
.sc-dl{display:grid;grid-template-columns:max-content minmax(0,1fr);gap:3px 12px;margin:6px 0 10px}.sc-dl dt{font-size:12.5px;color:var(--sub);line-height:1.85;min-width:3.2em}.sc-dl dd{margin:0;line-height:1.6}
.sc-han{font-family:"Noto Serif CJK KR","Songti SC",serif;font-size:17px;line-height:1.7}.sc-q{color:var(--sub);opacity:.75}.sc-g{font-size:11px;color:var(--sub);border:1px solid var(--line);border-radius:8px;padding:0 5px;white-space:nowrap}
.sc-n{font-size:13px;color:var(--sub);margin:4px 0}.sc-f{font-size:13.5px;margin:8px 0 0}.sc-f b{font-weight:600}.sc-f span{color:var(--sub)}
.sc-ul{margin:0;padding:0;list-style:none}.sc-ul li{margin:0 0 4px}
.sc-w{border-left:3px solid var(--acc);padding:2px 0 2px 12px;margin:10px 0}.sc-y{font-size:13.5px;margin:8px 0 0}.sc-d{border-left:3px solid #c2185b;padding:0 0 0 12px;margin:10px 0}.sc-d .sc-dl{margin:2px 0}
.sc-a{background:#f8f6ff;border-left:3px solid #b3a3e3;border-radius:0 6px 6px 0;padding:6px 12px;margin:10px 0;font-size:14px}.sc-a b{color:#46307a;font-weight:600}
.sc-e{color:var(--warn);font-weight:600;margin:8px 0 0}.sc-e[hidden],.sc-end[hidden]{display:none}
.sc-two{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:18px}.sc-two .sc-s{font-size:16.5px}
.sc-b{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin-top:12px}.sc-b form,.sc-one form{margin:0}.sc .sc-b .btn{color:var(--ink);background:var(--card)}.sc .sc-one summary.btn{color:var(--ink);background:var(--card);font-size:14px;padding:2px 10px}.sc .sc-one details[open] summary.btn{background:none;padding:0}.sc .sc-b .btn.pri{color:#fff;background:var(--acc)}
.sc-ok{min-width:92px;font-weight:600}.sc details summary.btn{list-style:none;cursor:pointer}.sc details summary.btn::-webkit-details-marker{display:none}.sc-more{margin-left:4px;font-size:14px}
.sc-b details[open],.sc-one details[open]{order:9;flex:1 0 100%;border:1px solid var(--line);border-radius:8px;padding:10px 12px}.sc-b details[open] summary.btn,.sc-one details[open] summary.btn{border:0;padding:0;font-weight:700}.sc-b label,.sc-one label{font-size:13px;color:var(--sub);margin:8px 0 0}.sc-b textarea,.sc-one textarea,.sc-b select{display:block;min-height:0;margin-top:2px;color:var(--ink);background:var(--card)}.sc-b details button,.sc-one details button{margin-top:10px}
.sc[data-done='1']{padding:7px 14px;margin:6px 0;background:transparent}.sc-one{display:flex;flex-wrap:wrap;gap:4px 10px;align-items:center;font-size:14px}.sc-nm{flex:1 1 200px;min-width:0}.sc-one .m1,.sc-one .m2{background:none;color:inherit;padding:0}
.sc-grp h3{margin:22px 0 4px}.sc-end{font-weight:600;margin:18px 0}
@media(max-width:600px){.sc{padding:12px 13px}.sc-s{font-size:17.5px}.sc-two{grid-template-columns:minmax(0,1fr)}.sc-dl{gap:2px 9px}.sc-ok{flex:1 1 auto}}
"""

JS = """
(function(){if(window.__scOn||!window.fetch||!window.URLSearchParams)return;window.__scOn=1;var lock=0;
function all(r,s){return Array.prototype.slice.call(r.querySelectorAll(s));}
function left(r){return all(r,".sc[data-done='0']").length;}
var keep=[];function init(){var n=left(document);keep=all(document,"[data-sc-left='all']").map(function(e){return [e,(parseInt(e.textContent,10)||0)-n];});}
if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',init);else init();
function count(){all(document,'[data-sc-deck]').forEach(function(d){var n=left(d);d.setAttribute('data-left',n);
all(d,'[data-sc-grp]').forEach(function(g){all(g,"[data-sc-left='grp']").forEach(function(e){e.textContent=left(g);});});
all(d,'[data-sc-end]').forEach(function(e){e.hidden=n>0;});});var a=left(document);keep.forEach(function(k){k[0].textContent=Math.max(0,k[1]+a);});}
function say(c,m){var e=c.querySelector('.sc-e');if(e){e.textContent=m;e.hidden=false;}c.classList.remove('busy');}
function go(e){if(!e)return;var slow=window.matchMedia&&matchMedia('(prefers-reduced-motion: reduce)').matches;
e.focus({preventScroll:true});e.scrollIntoView({behavior:slow?'auto':'smooth',block:'start'});}
function after(c){var d=c.closest('[data-sc-deck]')||document,xs=all(d,'.sc'),i=xs.indexOf(c),o=xs.slice(i+1).concat(xs.slice(0,i));
return o.filter(function(x){return x.getAttribute('data-done')==='0';})[0]||d.querySelector('[data-sc-end]');}
function put(c,h,old){var t=document.createElement('template');t.innerHTML=h;var n=t.content.querySelector('.sc');if(!n)return false;var was=c.getAttribute('data-done')==='1';c.replaceWith(n);
var p=t.content.querySelector('#second-prog'),q=document.getElementById('second-prog');if(p&&q&&+p.getAttribute('data-rev')>=+q.getAttribute('data-rev'))q.replaceWith(p);
if(n.hasAttribute('data-err')&&old){all(n,'form').forEach(function(f){if(!f.elements.value||f.elements.value.value!==old.value||!!f.elements.over!==!!old.over)return;
['why','fix','about'].forEach(function(k){if(f.elements[k]&&old[k])f.elements[k].value=old[k];});var b=f.closest('details');if(b)b.open=true;});}
count();lock=Date.now()+700;document.dispatchEvent(new CustomEvent('sc-put',{detail:n}));if(n.getAttribute('data-done')==='1'&&!was)go(after(n));else n.focus({preventScroll:true});return true;}
document.addEventListener('submit',function(ev){var f=ev.target,c=f.closest&&f.closest('.sc');if(!c||!f.classList.contains('sc-form'))return;ev.preventDefault();
if(c.classList.contains('busy')||Date.now()<lock)return;c.classList.add('busy');
var b=new URLSearchParams(new FormData(f)),old={};b.set('next',c.getAttribute('data-next'));['value','why','fix','about','over'].forEach(function(k){old[k]=b.get(k)||'';});
fetch(f.action,{method:'POST',body:b,credentials:'same-origin'}).then(function(r){var u=new URL(r.url),p=decodeURIComponent(u.pathname);
if(/\\/login$/.test(p)){say(c,'로그인이 끝나 저장하지 않았습니다. 새 탭에서 다시 들어온 뒤 누릅니다.');return;}
if(r.status===403){say(c,'화면이 낡아 저장하지 않았습니다. 쪽을 새로 엽니다.');return;}
var er=u.searchParams.get('err'),frag=p.indexOf('/second/card/')>=0;
if(r.ok&&frag)return r.text().then(function(h){if(!put(c,h,old))say(c,er||'저장한 결과를 읽지 못했습니다. 쪽을 새로 엽니다.');});
if(er){say(c,er);return;}
return fetch(c.getAttribute('data-src'),{credentials:'same-origin'}).then(function(q){return q.text();}).then(function(h){if(!put(c,h,old))say(c,'저장한 결과를 읽지 못했습니다. 쪽을 새로 엽니다.');});
}).catch(function(){say(c,'서버에 닿지 못했습니다. 저장되었는지 쪽을 새로 열어 봅니다.');});});
document.addEventListener('keydown',function(e){if(e.key==='Enter'&&(e.repeat||Date.now()<lock)&&e.target.closest&&e.target.closest('.sc')&&e.target.tagName!=='TEXTAREA')e.preventDefault();},true);
})();
"""
HEAD = f"<style>{CSS}</style><script>{JS}</script>"
