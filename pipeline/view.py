"""저장에서 노드와 진술을 펴고, 등급과 장면칸처럼 읽을 때 세는 값을 붙인다."""
from __future__ import annotations

import threading

from . import clash as CLASH
from . import edtf, golden, grade, pull
from .rights import excluded, src_db
from . import sources as SOURCES
from .store import Store, loads
from . import weave as WEAVE

EDGE_COLS = ["source", "relation", "target", "근거", "참고", "근거_상태", "근거_등급", "시기", "원문_날짜", "관찰", "판정",
             "일부만", "반영_요소", "누락", "근거_이미지", "검증", "출처", "층", "선택", "색", "입은_사람", "속한_것",
             "그림_주제", "관계_설명", "신분", "역할"]
NODE_COLS = ["id", "class", "subclass", "name", "hanja", "period", "원문_날짜", "timecode", "aks_url", "상태", "근거_상태",
             "다른_이름", "제안_까닭", "제안_범주", "찾은_낱말", "승인", "묘사_출처", "묘사", "그림", "note"]
STATE_OUT = {"정식": "정식", "초안": "정식", "제안": "제안"}

_cache: dict = {}
_lock = threading.Lock()


def info_fn(st: Store):
    rows = {r["key"]: r for r in st.q("SELECT key, level, period, aks, extra FROM source WHERE key IN (SELECT DISTINCT src FROM stmt_ev)")}

    def info(k: str) -> dict:
        if k not in rows:
            rows[k] = st.one("SELECT key, level, period, aks, extra FROM source WHERE key = ?", k)
        r = rows[k]
        if r is None:
            return {"자료_종류": SOURCES.default_level(k), "시기": "", "AKS": SOURCES.is_aks_key(k)}
        return {"자료_종류": r["level"] or "", "시기": edtf.normalize(r["period"] or ""), "AKS": bool(r["aks"]),
                SOURCES.SCOPE: SOURCES.scope_of(r["level"] or "", loads(r["extra"], {}))}
    return info


def build(st: Store) -> dict:
    if st.dirty():
        return _build(st)
    rev = st.rev()
    with _lock:
        if _cache.get("rev") == rev:
            return _cache["v"]
    v = _build(st)
    v["_rev"] = rev
    with _lock:
        _cache.update(rev=rev, v=v)
    return v


def _judge(r, flagged: set, paired: dict, apart: dict | None = None) -> str:
    j = r["judge"] or ""
    if j:
        return j
    return CLASH.DIFF if r["id"] in flagged else CLASH.PAIRED if r["id"] in paired else ""


def _build(st: Store) -> dict:
    ex_db = excluded(st)
    flagged = CLASH.flagged(st)
    paired = CLASH.paired(st)
    apart = CLASH.apart(st)
    nodes: dict[str, dict] = {}
    for r in st.q("SELECT * FROM node WHERE state IN ('정식', '초안', '제안')"):
        d = [x for x in (loads(r["dict"], []) or []) if src_db(x.get("key", "")) not in ex_db]
        nodes[r["id"]] = {"id": r["id"], "class": r["cls"], "subclass": r["sub"], "name": r["name"], "hanja": r["hanja"] or "",
                          "period": r["period"] or "", "원문_날짜": r["orig_date"] or "", "aks_url": d[0].get("url", "") if d else "",
                          "상태": STATE_OUT.get(r["state"], r["state"]), "다른_이름": ";".join(loads(r["alt"], []) or []),
                          "note": r["note"] or "", "_state": r["state"]}
    exs = {r["id"]: r for r in st.q("SELECT * FROM exemplar")}
    for x in exs.values():
        if x["node"] in nodes:
            nodes[x["node"]]["승인"] = x["approval"] or golden.WAIT
    scenes = {r["id"]: r for r in st.q("SELECT * FROM scene")}
    code_of = {sid: (s["code"] or sid) for sid, s in scenes.items()}
    edges: list[dict] = []
    ev_rows: dict[int, list] = {}
    for r in st.q("SELECT stmt, src, passage, quote, kind FROM stmt_ev"):
        if src_db(r["src"]) not in ex_db:
            ev_rows.setdefault(r["stmt"], []).append(r)
    for sid, s in scenes.items():
        if s["work"] and s["work"] not in nodes:
            nodes[s["work"]] = {"id": s["work"], "class": "Work", "subclass": "work", "name": (loads(s["extra"], {}) or {}).get("work_title", s["work"]),
                                "상태": "정식"}
        nodes[sid] = {"id": sid, "class": "Scene", "subclass": "scene", "name": s["title"], "period": s["period"] or "",
                      "상태": "정식", "승인": s["approval"] or golden.WAIT, "묘사_출처": s["desc_source"] or "",
                      "묘사": s["summary"] or "", "note": s["summary"] or ""}
        if s["work"]:
            edges.append({"source": s["work"], "relation": "dcterms:hasPart", "target": sid, "층": "층4",
                          "출처": code_of[sid], "근거_등급": grade.NA})
    for r in st.q("SELECT * FROM stmt WHERE state != '거부' ORDER BY id"):
        if r["s"] not in nodes or r["o"] not in nodes:
            continue
        ex = loads(r["extra"], {}) or {}
        evs = ev_rows.get(r["id"], [])
        e = {"source": r["s"], "relation": r["rel"], "target": r["o"], "층": r["layer"] or "", "반영_요소": r["aspect"] or "",
             "시기": r["period"] or "", "원문_날짜": r["orig_date"] or "",
             "판정": _judge(r, flagged, paired, apart),
             "일부만": r["broader"] or "", "출처": r["owner"] or "",
             "근거": ";".join(dict.fromkeys(x["src"] for x in evs if x["kind"] == "근거" and x["src"])),
             "참고": ";".join(dict.fromkeys(x["src"] for x in evs if x["kind"] == "참고" and x["src"])),
             "관찰": ex.get("obs", ""), "신분": ex.get("status", ""), "역할": ex.get("role", ""),
             "검증": "사람 확인" if r["state"] == "확인" else "에이전트 초안", "_stmt": r["id"]}
        if r["id"] in paired:
            e["다른_짝"] = paired[r["id"]]
        if any(x["kind"] == "근거" and x["src"] and not (x["quote"] or "").strip() for x in evs):
            e["_noquote"] = list(dict.fromkeys(x["src"] for x in evs if x["kind"] == "근거" and x["src"] and not (x["quote"] or "").strip()))
        edges.append(e)
    ex_list = [{"xid": x["id"], "node": x["node"], "genre": x["genre"] or "사건", "year": x["period"] or "",
                "ritual": x["ritual"] or ""} for x in exs.values()]
    info = info_fn(st)
    more, clash = pull.run(edges, ex_list, info)
    base = len(edges)
    for e in more:
        e = dict(e)
        e["_from"] = e.pop("_stmt", None)
        e.pop("다른_짝", None)
        edges.append(e)
    clash_rows = {base + i for i in clash}
    ex_year = {x["id"]: x["period"] or "" for x in exs.values()}
    scene_year = {}
    for sid, s in scenes.items():
        links = loads(s["exemplar"], []) or []
        yrs = [ex_year.get(x) for x in links if ex_year.get(x)]
        scene_year[sid] = edtf.normalize(yrs[0] if yrs else (s["period"] or ""))
    for i, e in enumerate(edges):
        x = e.get("출처") or ""
        if e.get("source") in scene_year and e.get("층") == "층3":
            yr = scene_year[e["source"]]
        elif x in ex_year:
            yr = edtf.normalize(ex_year[x])
        else:
            yr = e.get("시기", "")
        if e.get("근거_등급") != grade.NA:
            e["근거_등급"] = grade.of(e, info, yr, conflict=i in clash_rows or e.get("_stmt") in flagged)
    wv = WEAVE.expand(st, scenes, edges, nodes, exs, info, scene_year, code_of)
    edges += wv["edges"]
    per_cut, scene_meta = {}, {}
    human = {}
    for r in st.q("SELECT scene, cell, state, why FROM cell WHERE state != ''"):
        human.setdefault(r["scene"], {})[r["cell"]] = {"state": r["state"], "why": r["why"] or ""}
    for sid, s in scenes.items():
        code = code_of[sid]
        per_cut[code] = {"cut": sid, "edges": {i for i, e in enumerate(edges) if e.get("출처") == code}}
        texts = loads(s["texts"], []) or []
        meta = {"kind": "T1", "item": {"period": s["period"] or ""},
                "texts": [{"key": t.get("key", "")} for t in texts if t.get("key")],
                "scene": {"description_source": s["desc_source"] or "", "cells": human.get(sid, {})}}
        scene_meta[sid] = ("T1", meta)
    approvals = {sid: (s["approval"] or golden.WAIT) for sid, s in scenes.items()}
    rep = golden.report(nodes, edges, per_cut, scene_meta, approvals, wv["scenes"], wv["seats"])
    return {"nodes": nodes, "edges": edges, "report": rep, "scenes": scenes, "exemplars": exs, "info": info,
            "scene_year": scene_year, "code_of": code_of, "weaves": wv["scenes"], "seats": wv["seats"]}


def scene_unmet(v: dict, sid: str) -> list[str]:
    r = v["report"]["scenes"].get(sid)
    return golden.unmet(r) if r else ["씬이 없습니다"]


def edges_of_stmt(v: dict) -> dict[int, dict]:
    return {e["_stmt"]: e for e in v["edges"] if e.get("_stmt")}


_PAGE_RE = None


def _page_re():
    import re
    global _PAGE_RE
    if _PAGE_RE is None:
        art = r"(?:(K\d{4,6}(?:_\d{3})+):)?"
        page = r"(\d{1,3}[ab])(?:\s*[~～-]\s*\d{1,3}[ab])?"
        q = r"['‘]([^'’]{2,200})['’]"
        _PAGE_RE = re.compile(art + page + r"\s*(?:[^'‘\s(]{0,6}\s*)?" + q + "|" + q + r"\s*\(" + art + page + r"[^)]*\)")
    return _PAGE_RE


def ev_suggest(st: Store, sid: int) -> list[dict]:
    import re

    from . import textnorm as TN
    _page_re()
    r = st.one("SELECT draft FROM stmt WHERE id = ?", sid)
    if r is None:
        return []
    why = (loads(r["draft"], {}) or {}).get("why", "") or ""
    evs = st.q("SELECT src, passage, quote FROM stmt_ev WHERE stmt = ?", sid)
    have = {x["passage"]: TN.key(x["quote"] or "") for x in evs}
    from .parts import whole_key
    art = next((whole_key(x["src"]).split(":", 1)[1].removeprefix("JSK_WA_") for x in evs if x["src"].startswith("장서각센터:JSK_WA_")), "")
    out, seen = [], set()
    for m in _PAGE_RE.finditer(why):
        if m.group(3):
            a, pg, quote = m.group(1), m.group(2), m.group(3)
        else:
            quote, a, pg = m.group(4), m.group(5), m.group(6)
        if a:
            art = a
        if not art:
            continue
        pid = f"{art}:{pg}"
        quote = quote.strip()
        parts = [x.strip() for x in re.split(r"…|\.\.\.", quote) if x.strip()]
        row = st.one("SELECT id, article, text FROM passage WHERE id = ?", pid)
        if row is None or (pid, quote) in seen or (pid in have and all(TN.key(x) in have[pid] for x in parts)):
            continue
        flat = TN.flat(row["text"] or "")[0]
        if not parts or not all(TN.key(x) and TN.key(x) in flat for x in parts):
            continue
        seen.add((pid, quote))
        out.append({"src": f"장서각센터:{row['article']}", "passage": pid, "quote": quote})
    return out


def quote_refs(st: Store, text: str, records: list[str] | None = None) -> list[dict]:
    import re

    from . import textnorm as TN
    if not text:
        return []
    recs = records if records is not None else [x for x in (st.meta("targets") or "").split(",") if x]
    out, seen, art = [], set(), ""
    for m in _page_re().finditer(text):
        if m.group(3):
            a, pg, quote = m.group(1), m.group(2), m.group(3)
        else:
            quote, a, pg = m.group(4), m.group(5), m.group(6)
        if a:
            art = a
        quote = quote.strip()
        parts = [TN.key(x) for x in re.split(r"…|\.\.\.", quote) if TN.key(x)]
        if not parts:
            continue
        if art:
            cands = st.q("SELECT id, text FROM passage WHERE id = ?", f"{art}:{pg}")
        elif recs:
            ph = ",".join("?" * len(recs))
            cands = st.q(f"SELECT id, text FROM passage WHERE record IN ({ph}) AND page = ? ORDER BY id", *recs, pg)
        else:
            cands = st.q("SELECT id, text FROM passage WHERE page = ? ORDER BY id", pg)
        for row in cands:
            flat = TN.flat(row["text"] or "")[0]
            if all(x in flat for x in parts):
                if (row["id"], quote) not in seen:
                    seen.add((row["id"], quote))
                    out.append({"passage": row["id"], "quote": quote})
                break
    return out


_CTX_RE = None


def quote_refs_wide(st: Store, text: str, records: list[str] | None = None) -> tuple[list[dict], list[str]]:
    import re

    from . import textnorm as TN
    global _CTX_RE
    first = quote_refs(st, text, records)
    if not text:
        return first, []
    recs = records if records is not None else [x for x in (st.meta("targets") or "").split(",") if x]
    if _CTX_RE is None:
        _CTX_RE = re.compile(r"(?P<full>K\d{4,6}(?:_\d{3})+)(?::(?P<pg1>\d{1,3}[ab](?:-\d)?|0))?"
                             r"|(?<![A-Za-z0-9_])(?P<short>\d{1,3}_\d{3})(?::(?P<pg2>\d{1,3}[ab](?:-\d)?|0))?"
                             r"|(?<![A-Za-z0-9_:])(?P<pg3>\d{1,3}[ab](?:-\d)?)(?![A-Za-z0-9_])"
                             r"|['‘](?P<q>[^'’]{1,200})['’]")
    secs: dict[str, set] = {}
    if recs:
        ph = ",".join("?" * len(recs))
        for r in st.q(f"SELECT DISTINCT section, article FROM passage WHERE record IN ({ph})", *recs):
            if r["section"]:
                secs.setdefault(r["section"], set()).add(r["article"])
    sec_art = {k: next(iter(v)) for k, v in secs.items() if len(v) == 1 and len(k) >= 2}
    if "笏記" in sec_art:
        sec_art.setdefault("홀기", sec_art["笏記"])
    sec_re = re.compile("|".join(re.escape(k) for k in sorted(sec_art, key=len, reverse=True))) if sec_art else None
    book = recs[0].replace("JSK_WA_", "") if len(recs) == 1 else ""

    def art_of(short: str) -> str:
        a, b = short.split("_")
        return f"JSK_WA_{book}_{int(a):03d}_{b}" if book else ""
    events = []
    for m in _CTX_RE.finditer(text):
        if m.group("full"):
            events.append((m.start(), "art", "JSK_WA_" + m.group("full").rsplit(":", 1)[0]))
            if m.group("pg1"):
                events.append((m.start() + 1, "pg", m.group("pg1")))
        elif m.group("short"):
            a_ = art_of(m.group("short"))
            if a_:
                events.append((m.start(), "art", a_))
            if m.group("pg2"):
                events.append((m.start() + 1, "pg", m.group("pg2")))
        elif m.group("pg3"):
            events.append((m.start(), "pg", m.group("pg3")))
        elif m.group("q") is not None:
            events.append((m.start(), "q", m.group("q").strip()))
    if sec_re:
        qspans = [(e[0], e[0] + len(e[2]) + 2) for e in events if e[1] == "q"]
        for m in sec_re.finditer(text):
            if not any(a <= m.start() < b for a, b in qspans):
                events.append((m.start(), "art", sec_art[m.group()]))
    events.sort(key=lambda e: e[0])
    out = list(first)
    seen = {(r["passage"], r["quote"]) for r in out}
    got = {r["quote"] for r in out}
    used = [r["passage"] for r in out]
    miss: list[str] = []
    art, pg = "", ""

    def has(pid_text, parts):
        flat = TN.flat(pid_text or "")[0]
        return all(x in flat for x in parts)
    for _, kind, val in events:
        if kind == "art":
            art, pg = val, ""
            continue
        if kind == "pg":
            pg = val
            continue
        quote = val
        parts = [TN.key(x) for x in re.split(r"…|\.\.\.", quote) if TN.key(x)]
        if sum(len(x) for x in parts) < 2 or re.search(r"[가-힣]", quote):
            continue
        if quote in got:
            continue
        hit = None
        if pg:
            ids = [f"{art.replace('JSK_WA_', '')}:{pg}"] if art else []
            if recs:
                ph = ",".join("?" * len(recs))
                ids += [r["id"] for r in st.q(f"SELECT id FROM passage WHERE record IN ({ph}) AND page = ? ORDER BY id", *recs, pg)]
            hit = next((i for i in ids if has(st.val("SELECT text FROM passage WHERE id = ?", i, default=""), parts)), None)
        if hit is None:
            hit = next((i for i in used if has(st.val("SELECT text FROM passage WHERE id = ?", i, default=""), parts)), None)
        if hit is None and (art or quote in sec_art):
            hit = next((r["id"] for r in st.q("SELECT id, text FROM passage WHERE article = ? ORDER BY ord", art or sec_art[quote])
                        if has(r["text"], parts)), None)
        if hit is None and recs and sum(len(x) for x in parts) >= 4:
            ph = ",".join("?" * len(recs))
            ids = [r["id"] for r in st.q(f"SELECT id, text FROM passage WHERE record IN ({ph}) ORDER BY id", *recs)
                   if has(r["text"], parts)]
            hit = ids[0] if len(ids) == 1 else None
        if hit is None:
            if quote not in miss:
                miss.append(quote)
            continue
        got.add(quote)
        if (hit, quote) not in seen:
            seen.add((hit, quote))
            out.append({"passage": hit, "quote": quote})
            used.append(hit)
    return out, miss
