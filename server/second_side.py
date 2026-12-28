"""2차 판정 카드의 오른쪽 패널. 보기만 한다."""
from __future__ import annotations

import re
import urllib.parse

from pipeline import parts as P
from pipeline import rights as RIGHTS
from pipeline import second as SECOND
from pipeline import textnorm as TN
from pipeline.common import josa
from pipeline.store import loads
from pipeline.view import build, edges_of_stmt

from . import second_cards as C
from . import second_ui as U2
from . import site as S

E, U, H = S.E, S.U, S.H
FRAME_HOSTS = {"dh.aks.ac.kr", "waks.aks.ac.kr"}
PLACES = 5
SAYS = 8
CUT = 110


def view(kind: str, key: str) -> bytes | tuple[str, bytes]:
    h = {"n": node, "p": page, "d": source, "s": stmt}[kind](key)
    if h is None:
        return "gone", _frag("<p class='sd-none'>찾는 것이 없습니다. 합쳐졌거나 지워졌을 수 있습니다.</p>")
    return h


def _frag(body: str) -> bytes:
    return f"<div class='sd-f tr-snip'>{body}</div>".encode("utf-8")


def _head(name: str, full: str = "", more: str = "", word: str = "전체 화면에서 보기") -> str:
    return (f"<div class='sd-h'><h3 tabindex='-1'>{name}</h3>"
            + (f"<a class='sd-full' href='{full}' target='_blank' rel='noopener'>{word}</a>" if full else "") + f"</div>{more}")


def _fold(n: int, word: str, body: str) -> str:
    return f"<details><summary>{n}{word} 더</summary>{body}</details>" if n > 0 else ""


def _split(text: str, spans: list[tuple[int, int]], sep: str) -> list[tuple[int, int]]:
    got: list[list[int]] = []
    for x, y in sorted(set(spans)):
        if got and not text[got[-1][1]:x].strip():
            got[-1][1] = max(got[-1][1], y)
        else:
            got.append([x, y])
    out = []
    for x, y in got:
        for m in re.finditer(rf"(?:(?!{sep}).)+", text[x:y], re.S):
            if m[0].strip():
                out.append((x + m.start(), x + m.end()))
    return out


def lit(text: str, spans: list[tuple[int, int]], a: dict | None = None, b: dict | None = None, ko: bool = False, cls: str = "sd-hl",
        own: dict | None = None) -> str:
    def plain(s: str) -> str:
        return E(s if ko else re.sub(r"\n+", lambda m: "\n" if len(m[0]) > 1 else "", s))
    marks = C._marks(text, a, b, ko)
    out, at = [], 0
    for n, (x, y) in enumerate(_split(text, spans, r"\n" if ko else r"\n\n")):
        ms = [(max(p, x) - x, min(q, y) - x, c) for p, q, c in marks if p < y and q > x]
        out.append(f"{plain(text[at:x])}<mark class='{cls}'{' data-at' if n == 0 else ''}>{C.text_a(own, C.paint(text[x:y], ms, to=(None, None) if own else (a, b)))}</mark>")
        at = y
    return "".join(out) + plain(text[at:])


def tr_places(pid: str, segs: list[tuple[str, int]], a: dict | None, b: dict | None) -> dict[str, list[tuple[int, int]]]:
    out: dict[str, list[tuple[int, int]]] = {}
    for src, x in segs:
        got = C.tr_pick_at(pid, src, a, b, x)
        for s, pos in got[1] if got else []:
            q = pid if pos >= 0 else (_beside(pid)[0] or {"id": pid})["id"]
            t = S.trans_of(q)
            tx = (t["text"] if t else "") or ""
            at = S.find_all(C._NOTE.sub(lambda m: " " * len(m[0]), tx), TN.key(s))
            if at:
                out.setdefault(q, []).append(min(at, key=lambda o: abs((o[0] + o[1]) / 2 / len(tx) - pos % 1)))
    return out


def _beside(pid: str) -> tuple:
    st = S.app().st
    p = st.one("SELECT article, ord FROM passage WHERE id = ?", pid)
    return (st.one("SELECT * FROM passage WHERE article = ? AND ord < ? ORDER BY ord DESC LIMIT 1", p["article"], p["ord"]),
            st.one("SELECT * FROM passage WHERE article = ? AND ord > ? ORDER BY ord LIMIT 1", p["article"], p["ord"])) if p else (None, None)


def _art_name(p) -> str:
    t = S.app().st.val("SELECT title FROM source WHERE key = ?", "장서각센터:" + p["article"], default="")
    return C.src_name(t) or p["section"] or p["article"]


def _pg(p) -> str:
    return f"{p['page']}면" if p["page"] != "0" else "면 표시 없음"


def page(pid: str, src: str = "") -> bytes | None:
    st = S.app().st
    p = st.one("SELECT * FROM passage WHERE id = ?", pid)
    if p is None:
        return None
    text = p["text"] or ""
    sid, xid, nid, src = S.num(S.q("hl")), S.q("x"), S.q("nd"), src or S.q("src")
    r = st.one("SELECT * FROM stmt WHERE id = ?", sid) if sid is not None else None
    a, b = C.ends(r) if r else (None, None)
    before, after = _beside(pid)
    spans: list[tuple[int, int]] = []
    ko: dict[str, list[tuple[int, int]]] = {}
    note = keep = pre = ""
    cls = kcls = "sd-hl"
    e = None

    def add(got: dict) -> None:
        for k, xs in got.items():
            ko.setdefault(k, []).extend(xs)
    if r or xid:
        keep = f"?hl={sid}" if r else f"?x={urllib.parse.quote(xid)}"
        if r:
            exd = RIGHTS.excluded(st)
            evs = [(e["passage"], e["quote"]) for e in st.q("SELECT * FROM stmt_ev WHERE stmt = ? AND passage != '' AND quote != ''", sid) if RIGHTS.src_db(e["src"]) not in exd]
        else:
            evs = [(k, y.get("quote") or "") for y in loads(st.val("SELECT sources FROM exemplar WHERE id = ?", xid, default=""), []) or [] for k in y.get("passages") or []]
        for at, quote in evs:
            for q in (p, after):
                if q is not None and at == q["id"]:
                    t = q["text"] or ""
                    spans += S.quote_spans(t, quote) if q is p else []
                    add(tr_places(q["id"], C.segs_of(t, C.cuts(t, quote, a, b)), a, b))
        far = list(dict.fromkeys(at for at, _ in evs if at != pid))
        if not spans and far:
            to = [st.one("SELECT * FROM passage WHERE id = ?", x) for x in far[:3]]
            note = f"<p class='sd-n'>인용한 자리는 {', '.join(_page_a(x, keep, sid or 0, E(_pg(x) if x['article'] == p['article'] else _art_name(x) + ' ' + _pg(x))) for x in to if x)}에 있습니다.</p>"
    elif nid and C.node_row(nid) is not None:
        keep, cls, e = f"?nd={urllib.parse.quote(nid)}", "m1", C.end_of(nid)
        spans = C.spots(text, e)
        t = S.trans_of(pid)
        named = C.spots((t["text"] if t else "") or "", e, True)
        if not named and spans:
            x, y = spans[0]
            add(tr_places(pid, [(text[max(0, x - 8):y + 6], x)], e, None))
            a = e
        elif named:
            ko[pid], kcls = named, "m1"
    elif src:
        keep = f"?src={urllib.parse.quote(src)}"
        x = loads(st.val("SELECT extra FROM source WHERE key = ?", src, default=""), {}) or {}
        seg = next((s["text"] for s in _range(src, x) if s["pid"] == pid), "")
        k = text.find(seg) if seg else -1
        if k >= 0 and len(seg.strip()) < len(text.strip()):
            spans = [(k, k + len(seg))]
    t = S.trans_of(pid)
    tx = ((t["text"] if t else "") or "").strip("\n")
    lead = len((t["text"] or "")) - len((t["text"] or "").lstrip("\n")) if t else 0
    prev = ko.get(before["id"], []) if before is not None and spans else []
    if prev:
        ptx = S.trans_of(before["id"])["text"]
        said = " ".join(lit(ptx[x:y], [(0, y - x)], a, b, True).replace(" data-at", "") for x, y in _split(ptx, prev, r"\n"))
        pre = f"<p class='sd-n'>이 대목은 {_page_a(before, keep, sid or 0, E(_pg(before)))}의 국역에 있습니다. <span class='sd-ko'>{said}</span></p>"
    pic = ""
    if S.is_picture(p["section"]):
        url = st.val("SELECT url FROM source WHERE key = ?", "장서각센터:" + p["article"], default="")
        pic = f"<p class='sd-n'>그림이 본체인 조목입니다. 그림은 <a href='{H(url)}' target='_blank' rel='noopener'>장서각센터 원문</a>에서 봅니다.</p>"
    nav = " ".join(filter(None, (_page_a(before, keep, sid or 0, f"← {E(_pg(before))}") if before is not None else "",
                                 _page_a(after, keep, sid or 0, f"{E(_pg(after))} →") if after is not None else "")))
    own = [(max(0, x - lead), y - lead) for x, y in ko.get(pid, [])]
    guess = ", 칠한 문장은 어림" if pre or (own and kcls == "sd-hl") else ""
    return _frag(_head(f"{E(_art_name(p))} {E(_pg(p))}", C.page_href(p, sid if r else 0), (f"<p class='sd-nav'>{nav}</p>" if nav else "") + pic + note)
                 + f"<h4>원문</h4><div class='sd-box sc-han'>{lit(text.strip(chr(10)), _shift(text, spans), *((a, b) if r else ()), cls=cls, own=e) or '글이 없는 면입니다.'}</div>"
                 + f"<h4>국역 <span class='small'>{f'근거 아님{guess}' if tx or pre else ''}</span></h4>{pre}"
                 + (f"<div class='sd-box sd-ko'>{lit(tx, own, a, b, True, kcls, e if kcls == "m1" else None)}</div>" if tx else "<p class='sd-n'>이 면에는 국역이 없습니다.</p>"))


def _shift(text: str, spans: list[tuple[int, int]]) -> list[tuple[int, int]]:
    k = len(text) - len(text.lstrip("\n"))
    return [(max(0, x - k), y - k) for x, y in spans]


def _page_a(p, keep: str, sid: int, inner: str) -> str:
    return f"<a href='{C.page_href(p, sid)}'{C.side('p', p['id'], keep)}>{inner}</a>"


def _range(key: str, extra: dict) -> list[dict]:
    par, g = P.parent_of(extra), extra.get(P.RANGE) or {}
    if not par:
        return []
    try:
        return P.resolve(S.app().st, par, g.get("시작_면", ""), g.get("시작_글", ""), g.get("끝_면", ""), g.get("끝_글", ""))["segs"]
    except P.PartError:
        return []


def _def_of(r) -> str:
    x = loads(r["extra"], {}) or {} if r else {}
    return re.sub(r"[ \t]+", " ", str(x.get("def") or x.get("definition") or x.get("해제") or "")).strip()


def _dict_li(d: dict) -> str:
    r = S.app().st.one("SELECT * FROM source WHERE key = ?", d.get("key", ""))
    t, db = (r["title"] if r else "") or d.get("title", "") or d.get("key", ""), (r["db"] if r else "") or d.get("db", "")
    df = _def_of(r)
    link = f"<a href='{H((r['url'] if r else '') or d.get('url', ''))}'{C.side('d', r['key']) if r else ' target=_blank'} rel='noopener'><b>{E(t)}</b></a>"
    said = (f"<details class='sd-def'><summary><span>{E(df[:CUT])}…</span> <u>더 보기</u></summary>{E(df)}</details>" if len(df) > CUT + 20 else f"<div>{E(df)}</div>") \
        if df else "<span class='small'>저장된 뜻풀이 없음(눌러서 봄)</span>"
    return f"<li>{link} <span class='small'>{E(S.db_title(db))}</span> {said}</li>"


def _places(n, e: dict) -> str:
    st = S.app().st
    got = []
    for p, _, qs in S._node_pages(n):
        at = C.spots(p["text"] or "", e)
        if at:
            got.append((p, next((x for x in at if any(x[0] < y and x[1] > z for z, y in qs)), at[0])))
    got = got or C.name_pages(n, e)
    if not got:
        return "<p class='sd-n'>원문에서 이 이름을 찾지 못했습니다.</p>"
    top = [(p, dict(C._around(p, p["text"], *x, e, link=False))) for p, x in got[:12]]
    top.sort(key=lambda x: "class='m1'" not in x[1]["국역"])
    keep = f"?nd={urllib.parse.quote(n['id'])}"
    out = "".join(f"<div class='sd-p'>{_page_a(p, keep, 0, f'{E(_art_name(p))} {E(_pg(p))}')}<div>{x['원문']}</div><div class='sd-ko'>{x['국역']}</div></div>" for p, x in top[:PLACES])
    rest: dict[str, list[str]] = {}
    for p in [p for p, _ in top[PLACES:]] + [p for p, _ in got[12:]]:
        rest.setdefault(_art_name(p), []).append(_page_a(p, keep, 0, E(_pg(p))))
    return (f"<h4>원문에 나온 곳 {len(got)}</h4>{out}"
            + _fold(len(got) - PLACES, "곳", "<ul class='sc-ul'>" + "".join(f"<li>{E(k)} {', '.join(xs)}</li>" for k, xs in rest.items()) + "</ul>"))


def _full_stmt(sid: int, r) -> str:
    st = S.app().st
    if any(i["t"] == f"stmt:{sid}" for i in SECOND.board(st, build(st))):
        return U(U2.href(f"stmt:{sid}"))
    return U(f"/d/{'D1' if r['rel'] == 'ekc:depicts' else 'C1'}/stmt:{sid}")


def _line(r) -> str:
    s = re.sub(r"<span class='sc-hj'>.*?</span>", "", C.sentence(r, *C.ends(r)))
    return f"<li><a href='{_full_stmt(r['id'], r)}'{C.side('s', r['id'])}>{s}</a> <span class='small'>{E(C.layer_tag(r, False))}</span></li>"


def node(nid: str) -> bytes | None:
    n = C.node_row(nid)
    if n is None:
        return None
    st = S.app().st
    e = C.end_of(nid)
    alt = loads(n["alt"], []) or []
    dl = [d for d in loads(n["dict"], []) or [] if isinstance(d, dict)]
    book = [d for d in dl if str(d.get("key", "")).startswith("장서각센터:")]
    to = C.end_of(n["replaced_by"]) if n["state"] == "합쳐짐" and n["replaced_by"] else None
    rows = [("합친 곳", C.end_html(to, "m2", link=True) if to else ""), C.class_row(n["sub"]), ("다른 이름", E(", ".join(alt))), ("시기", E(C.when(n["period"] or ""))),
            ("원문 날짜", E(n["orig_date"] or "")), ("의궤 조목", ", ".join(C.book_a(d["key"], d.get("title", "")) for d in book))]
    dic = "".join(_dict_li(d) for d in dl if d not in book)
    ss = st.q("SELECT * FROM stmt WHERE (s = ? OR o = ?) AND state != '거부' ORDER BY owner = '', owner, rel, id", nid, nid)
    li = [_line(r) for r in ss]
    says = f"<ul class='sd-ul'>{''.join(li[:SAYS])}</ul>" + _fold(len(li) - SAYS, "개", f"<ul class='sd-ul'>{''.join(li[SAYS:])}</ul>") if li else ""
    state = f" {S.state_badge(n['state'])}" if n["state"] != "정식" else ""
    return _frag(_head(C.end_html(e, "m1") + state, U("/n/" + urllib.parse.quote(nid)))
                 + C.rows_html(rows) + (f"<h4>사전</h4><ul class='sd-ul'>{dic}</ul>" if dic else "") + _places(n, e)
                 + (f"<h4>이 노드가 든 진술 {len(li)}</h4>{says}" if li else "<p class='sd-n'>이 노드가 든 진술은 없습니다.</p>"))


def frame_url(url: str) -> str:
    try:
        u = urllib.parse.urlsplit(url or "")
        ok = u.scheme in ("http", "https") and u.hostname in FRAME_HOSTS and u.port is None and "@" not in u.netloc
    except ValueError:
        ok = False
    return url if ok else ""


def source(key: str) -> bytes | None:
    st = S.app().st
    r = st.one("SELECT * FROM source WHERE key = ?", key)
    if r is None:
        return None
    x = loads(r["extra"], {}) or {}
    seg = _range(key, x)
    first = seg[0]["pid"] if seg else st.val("SELECT id FROM passage WHERE article = ? ORDER BY ord LIMIT 1", P.article_of(key) or "-", default="")
    if first:
        return page(first, key)
    df, url = _def_of(r), r["url"] or ""
    kind = ", ".join(str(x[k]) for k in ("type", "template", "era", "분야", "path", "분류") if x.get(k))
    body = f"<p class='sd-n'>{E(S.db_title(r['db']))}{f' <span class=small>({E(kind)})</span>' if kind else ''}</p>"
    if df:
        sid = S.num(S.q("hl"))
        s = st.one("SELECT * FROM stmt WHERE id = ?", sid) if sid is not None else None
        a, b = C.ends(s) if s else (None, None)
        qs = [y for e in st.q("SELECT quote FROM stmt_ev WHERE stmt = ? AND src = ?", sid, key) for y in S.quote_spans(df, e["quote"] or "")] if s else []
        body += f"<div class='sd-def'>{lit(df, qs, a, b, True)}</div>"
    elif f := frame_url(url):
        body += (f"<div class='sd-if' data-wait><p class='sd-none' role='status'>{E(josa(S.db_title(r['db']), '을/를'))} 불러오는 중입니다. 오래 걸리면 새 탭에서 엽니다.</p>"
                 f"<iframe src='{H(f)}' title='{E(S.db_title(r['db']))}: {E(r['title'] or key)}' referrerpolicy='no-referrer' "
                 "sandbox='allow-scripts allow-same-origin allow-popups allow-popups-to-escape-sandbox'></iframe></div>")
    else:
        body += f"<p>저장된 뜻풀이가 없습니다.{' 새 탭에서 열어 봅니다.' if url else ''}</p>"
    return _frag(_head(E(r["title"] or key), H(url) if url else "", word="새 탭에서 열기") + body)


def stmt(key: str) -> bytes | None:
    st = S.app().st
    sid = S.num(key)
    r = st.one("SELECT * FROM stmt WHERE id = ?", sid) if sid is not None else None
    if r is None:
        return None
    a, b = C.ends(r)
    g = (edges_of_stmt(build(st)).get(sid) or {}).get("근거_등급", "")
    fact = "fact" if r["layer"] == "층1" else "rule"
    rows = [("상태", S.state_badge(r["state"]) if r["state"] == "거부" else ""), ("판정", E(r["judge"] or "정하지 않음") if r["rel"] == "ekc:depicts" else ""),
            ("시기", E(C.when(r["period"] or ""))), ("등급", f"<b>{E(g)}</b> <span class='small'>{E(S.GRADE_MEAN.get(g, ''))}</span>" if g else "")]
    evs = C.evs_of(r, a, b)
    out = ""
    for e in evs:
        got = C.pair_rows(e["pid"], e["quote"], a, b) if e["quote"] else [("원문", "<span class='small'>원문 인용이 적혀 있지 않습니다</span>")]
        out += C.rows_html([*got, ("출처", C.src_html(e["title"], e["so"], e["pid"], sid, a, b) + (f" <span class='small'>{E(e['kind'])}</span>" if e["kind"] not in ("", "근거") else ""))])
    return _frag(_head(C.sentence(r, a, b, True) + f" <span class='sc-lay {fact}'>{E(C.layer_tag(r, bool(S.golden_label(g))))}</span>", _full_stmt(sid, r))
                 + C.rows_html(rows) + f"<h4>근거 {len(evs) or ''}</h4>" + (out or "<p class='sd-n'>붙은 근거가 없습니다.</p>"))


NONE = "<p class='sd-none'>노드 이름이나 출처를 누르면 여기에 나옵니다. 원문과 국역에 칠한 이름도 됩니다.</p>"


def wrap(deck: str) -> str:
    return (f"<style>{CSS}</style><div class='sd-wrap'>{deck}<aside class='sd tr-snip' id='second-side' aria-label='카드에서 연 것' data-none=\"{E(NONE)}\">"
            "<div class='sd-top' hidden><button type='button' class='sm' data-sd='back' hidden>← 뒤로</button><span class='small' data-sd='from'></span>"
            f"<button type='button' class='sm' data-sd='close'>닫기</button></div><div class='sd-body' tabindex='-1'>{NONE}</div></aside></div><script>{JS}</script>")


CSS = """
.sd{--sdh:calc(100vh - 74px);--m1:#d5e6fb;--m1i:#12386f;--m2:#ffe2bd;--m2i:#6b3d00;box-sizing:border-box;background:var(--card);border:1px solid var(--line);border-radius:10px;overflow:hidden;overflow-wrap:anywhere;flex-direction:column;max-height:var(--sdh)}
.sd .m1,.sd .m2{font-weight:700;border-radius:3px;padding:0 2px;-webkit-box-decoration-break:clone;box-decoration-break:clone}.sd .m1{background:var(--m1);color:var(--m1i)}.sd .m2{background:var(--m2);color:var(--m2i)}
.sd-top{display:flex;gap:10px;align-items:center;padding:7px 12px;border-bottom:1px solid var(--line);background:#f3f6fb;flex:none}.sd-top[hidden],.sd-top [hidden]{display:none}.sd-top [data-sd=close]{margin-left:auto}
.sd-body{flex:1 1 auto;min-height:0;overflow:auto;overscroll-behavior:contain;padding:0 16px 14px;outline:0;font-size:14.5px}
.sd-h{position:sticky;top:0;z-index:1;display:flex;gap:4px 12px;align-items:baseline;justify-content:space-between;flex-wrap:wrap;background:var(--card);padding:10px 0 6px;border-bottom:1px solid var(--line);margin-bottom:8px}
.sd-h h3{margin:0;font-size:17.5px;line-height:1.5;outline:0}.sd-full{font-size:13px;white-space:nowrap}.sd h4{font-size:13.5px;margin:14px 0 4px}.sd h4 .small{font-weight:400}
.sd-n,.sd-nav{font-size:13.5px;margin:4px 0}.sd-nav a+a{margin-left:14px}.sd-none{color:var(--sub);font-size:14px;margin:14px 0}
.sd-hl{background:#ffe9b8;border-radius:2px;padding:1px 0;color:inherit;-webkit-box-decoration-break:clone;box-decoration-break:clone}
.sd-box{white-space:pre-wrap;overflow:auto;max-height:max(130px,calc((var(--sdh) - 240px)/2));background:#fffdf7;border:1px solid #eee3c8;border-radius:6px;padding:8px 12px}.sd-box.sd-ko{background:#f6f6f2;border-color:#e3e1d8}
.sd-ko{font-size:14px;line-height:1.7;color:#444}.sd-p{border-top:1px solid var(--line);padding:6px 0}.sd-p:first-of-type{border-top:0}.sd-p .sc-han{font-size:16px}
.sd-ul{margin:0;padding:0;list-style:none}.sd-ul li{margin:0 0 6px}.sd-ul .m1,.sd-ul .m2{background:none;color:inherit;padding:0;font-weight:600}.sd-def{white-space:pre-line;line-height:1.7}.sd-def[open]>summary span{display:none}.sd-def summary{list-style:none;color:inherit}.sd-def summary::-webkit-details-marker{display:none}.sd-def u{color:var(--acc);text-decoration:none;font-size:13px}.sd-def[open]>summary u{font-size:0}.sd-def[open]>summary u::after{content:'접기';font-size:13px}
.sd-if{overflow:hidden;--h:max(260px,calc(var(--sdh) - 175px));height:var(--h);border:1px solid var(--line);border-radius:6px;background:#fff}.sd-if iframe{display:block;width:133.4%;height:calc(var(--h)*1.334);border:0;transform:scale(.75);transform-origin:0 0}.sd-if .sd-none{margin:14px}.sd-if:not([data-wait])>.sd-none{display:none}
a.sd-cur{outline:2px solid var(--acc);outline-offset:2px;border-radius:3px}
@media(min-width:1100px){main{max-width:1500px}.sd-wrap{display:grid;grid-template-columns:minmax(0,1.5fr) minmax(0,1fr);gap:22px;align-items:start}.sd{display:flex;position:sticky;top:12px;margin-top:22px}
.sd:not(.on){border-style:dashed;background:transparent}}
@media(max-width:1099.9px){.sd{--sdh:60vh;display:none;position:fixed;left:0;right:0;bottom:0;z-index:30;height:var(--sdh);border-width:1px 0 0;border-radius:14px 14px 0 0;box-shadow:0 -6px 24px rgba(20,30,50,.22)}.sd.on{display:flex;animation:sdup .18s ease-out}
.sd-box{max-height:max(120px,calc((var(--sdh) - 226px)/2))}body.sd-open main{padding-bottom:64vh}body.sd-open .fb{display:none}@keyframes sdup{from{transform:translateY(40%)}}}
@media(max-width:600px){.sd-body{padding:0 13px 12px}}@media(prefers-reduced-motion:reduce){.sd.on{animation:none}}
"""

JS = """
(function(){var P=document.getElementById('second-side');if(!P||P.__on||!window.fetch)return;P.__on=1;
var B=P.querySelector('.sd-body'),T=P.querySelector('.sd-top'),W=P.parentNode,seq=0,hist=[],cur='',link=null,card='';
function $(k){return T.querySelector("[data-sd='"+k+"']");}function wide(){return window.innerWidth>=1100;}
function fit(){if(wide())P.style.setProperty('--sdh',Math.max(280,window.innerHeight-Math.max(12,W.getBoundingClientRect().top+22)-62)+'px');else P.style.removeProperty('--sdh');}
function mark(a){if(link){link.classList.remove('sd-cur');link.removeAttribute('aria-current');}link=a;if(a){a.classList.add('sd-cur');a.setAttribute('aria-current','true');}}
function note(m){B.innerHTML='';var p=document.createElement('p');p.className='sd-none';p.setAttribute('role','status');p.textContent=m;B.appendChild(p);}
function clear(){seq++;hist=[];cur=card='';mark(null);P.classList.remove('on');document.body.classList.remove('sd-open');T.hidden=true;B.innerHTML=P.getAttribute('data-none');fit();}
function put(h,y){B.innerHTML=h;B.scrollTop=y||0;Array.prototype.forEach.call(B.querySelectorAll('.sd-box'),function(x){var m=x.querySelector('[data-at]');
if(m)x.scrollTop+=m.getBoundingClientRect().top-x.getBoundingClientRect().top-Math.max(8,(x.clientHeight-m.getBoundingClientRect().height)/3);});$('back').hidden=!hist.length;}
function load(u,focus){var my=++seq,wait=setTimeout(function(){if(my===seq)note('불러오는 중입니다.');},150);cur=u;
function end(m,h){if(my!==seq)return;clearTimeout(wait);if(h)put(h);else{note(m);$('back').hidden=!hist.length;}if(focus){var e=B.querySelector('h3')||B;e.focus({preventScroll:true});}}
fetch(u,{credentials:'same-origin'}).then(function(r){if(/\\/login$/.test(new URL(r.url).pathname))return end('로그인이 끝났습니다. 새 탭에서 다시 들어온 뒤 누릅니다.');
return r.text().then(function(h){if((r.ok||r.status===404)&&h.indexOf("<div class='sd-f")===0)return end('',h);
end(r.status===404?'찾는 것이 없습니다.':'서버에서 읽지 못했습니다('+r.status+'). 잠시 뒤 다시 누릅니다.');});}).catch(function(){end('서버에 닿지 못했습니다. 잠시 뒤 다시 누릅니다.');});}
function show(c,a){if(wide())return;var free=window.innerHeight-P.offsetHeight-16,q=c.querySelector('.sc-ask'),b=c.querySelector('.sc-b'),R=function(e){return e.getBoundingClientRect();},
xs=[[q||c,b],[q||c,a],[a,b]].filter(function(x){return x[0]&&x[1];}).map(function(x){return [Math.min(R(x[0]).top,R(x[1]).top)-8,Math.max(R(x[0]).bottom,R(x[1]).bottom)+8];}),
g=xs.filter(function(x){return x[1]-x[0]<=free;})[0]||[R(a).top-60,R(a).bottom+8],d=g[0]<8?g[0]-8:g[1]>free?g[1]-free:0;if(d)window.scrollBy({top:d,behavior:'smooth'});}
var held=null;function back(){if(held){held.a.setAttribute('href',held.h);held.a.setAttribute('tabindex','-1');held=null;}}
document.addEventListener('mousedown',function(e){back();var a=e.target.closest&&e.target.closest('a.sc-in');if(!a||e.button||e.metaKey||e.ctrlKey||e.shiftKey||e.altKey)return;
held={a:a,h:a.getAttribute('href')};a.removeAttribute('href');a.removeAttribute('tabindex');});
document.addEventListener('mouseup',function(){setTimeout(back,0);});window.addEventListener('blur',back);
document.addEventListener('click',function(e){var t=e.target;if(!t.closest)return;var k=t.closest('[data-sd]');
if(k&&P.contains(k)){if(k===$('close'))shut();else if(k===$('back')&&hist.length){var o=hist.pop();seq++;cur=o.u;put(o.h,o.y);}return;}
var a=t.closest('a[data-side]'),c=a&&a.closest('.sc');if(!a||e.defaultPrevented||e.button||e.metaKey||e.ctrlKey||e.shiftKey||e.altKey)return;
if(a.classList.contains('sc-in')&&e.detail){var s=window.getSelection();if(s&&!s.isCollapsed&&s.containsNode(a,true)){e.preventDefault();return;}}
if(P.contains(a)){e.preventDefault();if(B.querySelector('.sd-f'))hist.push({u:cur,h:B.innerHTML,y:B.scrollTop});load(a.getAttribute('data-side'),true);return;}
if(!c)return;e.preventDefault();hist=[];mark(a);card=c.id;$('from').textContent=c.getAttribute('data-n')+'번 카드에서 연 것';$('back').hidden=true;T.hidden=false;
P.classList.add('on');document.body.classList.add('sd-open');fit();load(a.getAttribute('data-side'),e.detail===0);show(c,a);});
function shut(){if(!P.classList.contains('on'))return;var a=link,w=document.activeElement&&/^(TEXTAREA|SELECT|INPUT)$/.test(document.activeElement.tagName);clear();if(a&&a.isConnected&&!w)a.focus({preventScroll:wide()});}
document.addEventListener('keydown',function(e){if(e.key==='Escape'&&!e.isComposing&&e.keyCode!==229)shut();});
document.addEventListener('sc-put',function(e){var n=e.detail;if(!P.classList.contains('on'))return;if(n.getAttribute('data-done')==='1')return clear();
if(n.id===card&&link){var u=link.getAttribute('data-side'),f=function(r){return Array.prototype.filter.call(r.querySelectorAll('a[data-side]'),function(x){return x.getAttribute('data-side')===u;});},
o=link.closest('.sc'),xs=f(n);mark(xs[o?f(o).indexOf(link):0]||xs[0]||null);}});
document.addEventListener('focusin',function(e){if(window.innerWidth<=600&&e.target.tagName==='TEXTAREA'&&e.target.closest('.sc')&&P.classList.contains('on'))clear();});
document.addEventListener('load',function(e){if(e.target.tagName==='IFRAME'&&P.contains(e.target))e.target.parentNode.removeAttribute('data-wait');},true);
var raf=0;function later(){if(!raf)raf=requestAnimationFrame(function(){raf=0;fit();});}window.addEventListener('scroll',later,{passive:true});window.addEventListener('resize',later);fit();})();
"""
