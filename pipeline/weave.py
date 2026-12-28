"""확인한 진술을 엮어 만드는 씬."""
from __future__ import annotations

from . import golden, grade
from .acts import ActError, _clean, _whole_ev
from .store import Store, dumps, loads

LINES, SENTS, MISS, NEXT, SWAPPED = "엮음", "문장", "누락_후보", "이을_씬", "바뀐_씬"
ROW, SWAP_ROW = "엮음", "씬 바꿈"
ASPECTS = ("", "측면1", "측면2")
HEAD = "엮음("
MISS_YES, MISS_NO = "누락", "아님"
MISS_KO = {MISS_YES: "누락 맞음", MISS_NO: "아님: 이 씬에 넣지 않음"}
WAITING, REPLACED = "바꾸기 전", "바뀜"
UNDO = "엮음을 앞 단계로 돌림"
RITE = "개념(의례)"
REL_WORD = {"ekc:participatesIn": "참여", "ekc:wears": "입음", "ekc:isUsedIn": "쓰임", "edm:happenedAt": "장소", "dcterms:hasPart": "부분",
            "dcterms:type": "유형", "ekc:isLocatedIn": "자리", "edm:isRelatedTo": "관련 있음", "ekc:isKindOf": "종류",
            "edm:isNextInSequenceTo": "다음 차례", "ekc:isWornIn": "입는 의례", "ekc:goesWith": "함께 씀"}


def lines_of(extra) -> list[dict]:
    ex = extra if isinstance(extra, dict) else loads(extra, {}) or {}
    return [{"stmt": int(x["stmt"]), "el": x.get("el") or "", "aspect": x.get("aspect") or ""} for x in ex.get(LINES) or []]


def sents_of(extra) -> list[dict]:
    ex = extra if isinstance(extra, dict) else loads(extra, {}) or {}
    return [{"text": x.get("text") or "", "stmts": [int(n) for n in x.get("stmts") or []]} for x in ex.get(SENTS) or []]


def is_woven(scene) -> bool:
    ex = scene if isinstance(scene, dict) else loads(scene["extra"], {}) or {}
    return LINES in ex


def nums(ns) -> str:
    return "진술 " + ", ".join(str(n) for n in ns)


def soon(rows) -> dict[str, tuple[str, str]]:
    rows = {r["id"]: r for r in rows}
    out = {}
    for sid, r in rows.items():
        if '"이을_씬"' not in (r["extra"] or "") and '"바뀐_씬"' not in (r["extra"] or ""):
            continue
        ex = loads(r["extra"], {}) or {}
        done, nxt = (ex.get(SWAPPED) or {}).get("씬") or "", ex.get(NEXT) or ""
        if done:
            out[sid] = (REPLACED, done)
        elif nxt in rows and rows[nxt]["approval"] != golden.NO:
            out[sid] = (WAITING, nxt)
    return out


def soon_of(st: Store) -> dict[str, tuple[str, str]]:
    return soon(st.q("SELECT id, approval, extra FROM scene"))


def seats(old: dict[str, tuple[str, str]]) -> dict[str, str]:
    return {(sid if how == REPLACED else new): how for sid, (how, new) in old.items()}


def folded(st: Store) -> dict[str, str]:
    old = soon_of(st)
    if not old:
        return {}
    out: dict[str, str] = {}
    own: dict[int, str] = {}
    for sid, (how, _) in old.items():
        out[f"scene:{sid}"] = how
        for r in st.q("SELECT s.id FROM stmt s JOIN scene c ON c.code = s.owner WHERE c.id = ?", sid):
            own[r["id"]] = out[f"stmt:{r['id']}"] = how
    for r in st.q("SELECT id, a, b FROM clash"):
        hows = [own.get(x) for x in (r["a"], r["b"]) if x]
        if hows and all(hows):
            out[f"clash:{r['id']}"] = hows[0]
    return out


def pool_of(xs: list, procedure: str, nodes: dict, edges: list[dict]) -> tuple[dict[int, str], str]:
    xids = {x["id"] for x in xs}
    proc = next((n for n in sorted(nodes) if procedure and nodes[n].get("subclass") == RITE and procedure in (n, nodes[n].get("name"))), "")
    return {e["_stmt"]: e["층"] for e in edges if e.get("_stmt") is not None and (e.get("출처") or "") in xids
            and e.get("층") not in (grade.SCENE, grade.MEDIA)}, proc


def els_of(e: dict, xnodes: set[str]) -> list[str]:
    a, b = e["source"], e["target"]
    two = [b, a] if e["relation"] in ("ekc:wears", "dcterms:type", "dcterms:hasPart", "edm:happenedAt") else [a, b]
    return [x for x in dict.fromkeys(two) if x and x not in xnodes]


def expand(st: Store, scenes: dict, edges: list[dict], nodes: dict, exs: dict, info, scene_year: dict, code_of: dict) -> dict:
    out = {"edges": [], "scenes": {}, "seats": seats(soon(scenes.values()))}
    woven = {sid: s for sid, s in scenes.items() if is_woven(s)}
    if not woven:
        return out
    by = {e["_stmt"]: e for e in edges if e.get("_stmt") is not None}
    to = {r["id"]: r["replaced_by"] for r in st.q("SELECT id, replaced_by FROM node WHERE state = '합쳐짐'")}
    for sid, s in sorted(woven.items()):
        ex = loads(s["extra"], {}) or {}
        xs = [exs[x] for x in loads(s["exemplar"], []) or [] if x in exs and exs[x]["node"] in nodes]
        vids = [x["node"] for x in xs]
        pool, proc = pool_of(xs, str(ex.get("procedure") or ""), nodes, edges)
        lines, sents = lines_of(ex), sents_of(ex)
        code, seen, asp = code_of[sid], set(), set()
        gone, away, odd = [], [], []

        def put(rel: str, target: str, e: dict | None, aspect: str = "") -> None:
            g = (e or {}).get("근거_등급", "") or ""
            out["edges"].append({
                "source": sid, "relation": rel, "target": target, "층": grade.SCENE, "반영_요소": aspect, "출처": code,
                "근거": (e or {}).get("근거", ""), "참고": "", "판정": "", "일부만": (e or {}).get("일부만", ""),
                "근거_등급": g,
                "검증": (e or {}).get("검증", ""), "관계_설명": f"{HEAD}진술 {e['_stmt']})" if e else f"{HEAD}이 씬이 잇는 사료 기준)",
                "_from": e["_stmt"] if e else None, "_woven": True})
        for x in lines:
            n, e, el = x["stmt"], by.get(x["stmt"]), x["el"]
            for _ in range(20):
                if e is None or el in (e["source"], e["target"]) or not to.get(el):
                    break
                el = to[el]
            x["el"] = el
            if e is None:
                gone.append(n)
                continue
            if n not in pool:
                away.append(n)
            if el not in (e["source"], e["target"]):
                odd.append(n)
                continue
            if (n, el) not in seen and el not in vids:
                put("ekc:depicts", el, e)
            seen.add((n, el))
            if x["aspect"]:
                asp.add(x["aspect"])
                for v_ in vids:
                    put("tric:reenacts", v_, e, x["aspect"])
        if not asp:
            for v_ in vids:
                put("tric:reenacts", v_, None)
        used = list(dict.fromkeys(x["stmt"] for x in lines))
        ok = [n for n in used if n in by]
        yet = [n for n in ok if by[n]["검증"] != "사람 확인"]
        in_sent = {n for t in sents for n in t["stmts"]}
        bare = [k + 1 for k, t in enumerate(sents) if not set(t["stmts"]) & set(ok)]
        why = [] if used else ["엮은 진술이 없음"]
        why += [f"{w} {len(ns)}개({nums(sorted(ns))}{more})" for w, ns, more in (
            ("사람이 확인하지 않은 엮은 진술", yet, ""), ("거부했거나 없는 엮은 진술", list(dict.fromkeys(gone)), ""),
            ("엮을 수 없는 진술", list(dict.fromkeys(away)), ""), ("그리는 요소가 두 끝에 없는 엮은 진술", list(dict.fromkeys(odd)), "")) if ns]
        why += [] if sents else ["묘사 문장이 없음"]
        why += [f"엮은 진술이 없는 문장 {len(bare)}개({', '.join(f'{k}번째' for k in bare)})"] if bare else []
        out["scenes"][sid] = {"줄": lines, "문장": sents, "까닭": why, "pool": pool, "절차": proc, "후보": [], "못 엮음": away, "안_적힘": [n for n in ok if n not in in_sent], "칸": {}}
    return out


def missing_left(v: dict, sid: str) -> list[int]:
    w = v["weaves"].get(sid)
    if w is None:
        return []
    got = (loads(v["scenes"][sid]["extra"], {}) or {}).get(MISS) or {}
    return [c["stmt"] for c in w["후보"] if not any(str(n) in got for n in (c["stmt"], *c["같은 말"]))]


def users(v: dict, n: int) -> list[str]:
    return [sid for sid, w in v["weaves"].items() if any(x["stmt"] == n for x in w["줄"])]


def digest_tail(q, extra) -> list:
    ex = extra if isinstance(extra, dict) else loads(extra, {}) or {}
    if LINES not in ex:
        return []
    ls, ss = lines_of(ex), sents_of(ex)
    ids = sorted({x["stmt"] for x in ls})
    ph = ",".join("?" * len(ids)) or "NULL"
    rows = q(f"SELECT id, s, rel, o, layer, state = '거부' FROM stmt WHERE id IN ({ph}) ORDER BY id", *ids)
    ev = _whole_ev(q, list(q(f"SELECT stmt, src, passage, quote, kind FROM stmt_ev WHERE stmt IN ({ph}) ORDER BY 1, 2, 3, 4, 5", *ids)))
    miss = [(k, x.get("값"), x.get("까닭")) for k, x in sorted((ex.get(MISS) or {}).items())]
    return ([(LINES,)] + [(x["stmt"], x["el"], x["aspect"]) for x in ls] + [(SENTS,)] + [(t["text"], str(t["stmts"])) for t in ss]
            + [(MISS,)] + miss + [("엮은 진술",)] + list(rows) + [("엮은 근거",)] + list(ev))


def sent_label(t: dict) -> str:
    return t["text"] + (f" [{nums(t['stmts'])}]" if t["stmts"] else " [진술 없음]")


def value(extra) -> dict:
    ex = extra if isinstance(extra, dict) else loads(extra, {}) or {}
    if LINES not in ex:
        return {}
    return {"엮음": [[x["stmt"], x["el"], x["aspect"]] for x in lines_of(ex)], "묘사": [sent_label(t) for t in sents_of(ex)]}


def _get(c, sid: str):
    r = c.execute("SELECT * FROM scene WHERE id = ?", (sid,)).fetchone()
    if r is None:
        raise ActError("씬이 없습니다")
    ex = loads(r["extra"], {}) or {}
    if LINES not in ex:
        raise ActError("진술을 엮은 씬이 아닙니다")
    return r, ex


def _log_value(ex: dict) -> dict:
    return {LINES: [{"글": f"진술 {x['stmt']} / {x['el']}" + (f" / {x['aspect']}" if x["aspect"] else ""), **x} for x in lines_of(ex)],
            SENTS: [{"글": sent_label(t), **t} for t in sents_of(ex)]}


def _save(c, sid: str, ex: dict, new_l: list[dict], new_s: list[dict], by: str, what: str, memo: str = "") -> None:
    before = _log_value(ex)
    ex[LINES], ex[SENTS] = new_l, new_s
    c.execute("UPDATE scene SET extra = ?, summary = ?, touched = 1 WHERE id = ?", (dumps(ex), join(new_s), sid))
    Store.log(c, by, ROW, f"scene:{sid}", what, before, _log_value(ex), memo=memo)


def join(sents: list[dict]) -> str:
    return " ".join(t["text"] for t in sents if t["text"])


def _why(why: str) -> str:
    w = _clean(why)
    if not w:
        raise ActError("엮음이나 문장을 고치는 까닭을 적어 주세요")
    return w


def drop(st: Store, sid: str, n: int, by: str, why: str) -> None:
    w = _why(why)
    with st.tx() as c:
        _, ex = _get(c, sid)
        ls = lines_of(ex)
        if not any(x["stmt"] == n for x in ls):
            raise ActError(f"이 씬에 엮은 진술이 아닙니다: {n}")
        ss = [{**t, "stmts": [k for k in t["stmts"] if k != n]} for t in sents_of(ex)]
        _save(c, sid, ex, [x for x in ls if x["stmt"] != n], ss, by, f"엮은 진술 {n} 뺌", w)


def add(st: Store, sid: str, n: int, el: str, aspects, by: str, why: str, sent: int | None = None) -> None:
    from . import view
    w = _why(why)
    asp = [a for a in aspects or [] if a]
    if any(a not in ASPECTS for a in asp):
        raise ActError(f"요소는 {ASPECTS[1]}이나 {ASPECTS[2]}입니다")
    v = view._build(st)
    wv = v["weaves"].get(sid)
    if wv is None:
        raise ActError("진술을 엮은 씬이 아닙니다" if sid in v["scenes"] else "씬이 없습니다")
    e = view.edges_of_stmt(v).get(n)
    if e is None:
        raise ActError(f"없거나 거부한 진술은 엮을 수 없습니다: {n}")
    if n not in wv["pool"]:
        raise ActError(f"진술 {n}: 이 씬에 엮을 수 있는 진술이 아닙니다")
    xn = {v["exemplars"][x]["node"] for x in loads(v["scenes"][sid]["exemplar"], []) or [] if x in v["exemplars"]}
    ends = els_of(e, xn)
    el = el or (ends[0] if ends else "")
    if el not in ends:
        raise ActError("씬이 그리는 것은 그 진술의 두 끝 가운데 하나를 고릅니다(사료 기준 노드는 뺌)")
    with st.tx() as c:
        _, ex = _get(c, sid)
        ls, ss = lines_of(ex), sents_of(ex)
        new = [{"stmt": n, "el": el, "aspect": a} for a in (asp or [""])]
        new = [x for x in new if x not in ls]
        if not new:
            raise ActError(f"이미 엮은 진술입니다: {n}")
        if sent is not None:
            if not 1 <= sent <= len(ss):
                raise ActError("문장의 차례가 틀립니다")
            ss[sent - 1]["stmts"] = list(dict.fromkeys([*ss[sent - 1]["stmts"], n]))
        _save(c, sid, ex, ls + new, ss, by, f"진술 {n} 엮음", w)


def set_sentence(st: Store, sid: str, k: int, text: str, stmts: list[int], by: str, why: str) -> None:
    w, t = _why(why), _clean(text)
    ns = list(dict.fromkeys(stmts))
    with st.tx() as c:
        _, ex = _get(c, sid)
        ls, ss = lines_of(ex), sents_of(ex)
        if not 1 <= k <= len(ss) + 1:
            raise ActError("문장의 차례가 틀립니다")
        have = {x["stmt"] for x in ls}
        bad = [n for n in ns if n not in have]
        if bad:
            raise ActError(f"엮지 않은 진술은 문장에 달 수 없습니다: {nums(bad)}. 먼저 그 진술을 엮습니다")
        if t and not ns:
            raise ActError("이 문장이 말하는 엮은 진술의 번호를 하나 이상 적어 주세요")
        if k == len(ss) + 1:
            if not t:
                raise ActError("새 문장의 글을 적어 주세요")
            new, what = ss + [{"text": t, "stmts": ns}], f"{k}번째 문장 더함"
        elif not t:
            new, what = ss[:k - 1] + ss[k:], f"{k}번째 문장 지움"
        else:
            new, what = ss[:k - 1] + [{"text": t, "stmts": ns}] + ss[k:], f"{k}번째 문장 고침"
        if new == ss:
            raise ActError("바뀐 것이 없습니다")
        _save(c, sid, ex, ls, new, by, what, w)


def fix(st: Store, sid: str, e: dict, by: str, why: str) -> None:
    for n in e.get("w_drop") or []:
        drop(st, sid, n, by, why)
    if e.get("w_add"):
        if not str(e["w_add"]).strip().isdigit():
            raise ActError("엮을 진술은 번호로 적습니다")
        add(st, sid, int(e["w_add"]), str(e.get("w_el") or "").strip(), e.get("w_asp") or [], by, why)
    if "w_sents" in e:
        ss = sents_of(st.val("SELECT extra FROM scene WHERE id = ?", sid))
        gone_ = set(e.get("w_drop") or [])
        for k in range(len(e["w_sents"]), 0, -1):
            t, ns = _clean(e["w_sents"][k - 1][0]), [n for n in dict.fromkeys(e["w_sents"][k - 1][1]) if n not in gone_]
            if k > len(ss) and not t or k <= len(ss) and (t, ns) == (ss[k - 1]["text"], ss[k - 1]["stmts"]):
                continue
            set_sentence(st, sid, min(k, len(ss) + 1), t, ns, by, why)
    if "w_miss" in e:
        ex = loads(st.val("SELECT extra FROM scene WHERE id = ?", sid), {}) or {}
        was, want = ex.get(MISS) or {}, set(e["w_miss"])
        if any((x.get("값") == MISS_YES) != (int(n) in want) for n, x in was.items()):
            from . import view
            left = [c["stmt"] for c in view._build(st)["weaves"][sid]["후보"]]
            set_missing(st, sid, {n: ((MISS_YES if n in want else MISS_NO), was[str(n)]["까닭"] if str(n) in was and
                                      (was[str(n)]["값"] == MISS_YES) == (n in want) else why) for n in left}, by, why)


def edits(q, sid: str) -> list:
    out: list = []
    for r in q("SELECT id, at, by, what, before, after, memo FROM decision WHERE row = ? AND target = ? ORDER BY id", ROW, f"scene:{sid}"):
        if r["what"].startswith(UNDO):
            out = out[:-1]
        else:
            out.append(r)
    return out


def undo(st: Store, sid: str, by: str) -> str:
    with st.tx() as c:
        _, ex = _get(c, sid)
        xs = edits(lambda sql, *a: c.execute(sql, a).fetchall(), sid)
        if not xs:
            raise ActError("되돌릴 고침이 없습니다")
        last = xs[-1]
        now_, was, got = _log_value(ex), loads(last["before"], {}), loads(last["after"], {})
        if now_ != got:
            raise ActError("그 뒤 엮음이 다른 길로 바뀌어 되돌릴 수 없습니다. 직접 고칩니다")
        _save(c, sid, ex, lines_of(was), sents_of(was), by, f"{UNDO}({last['what']})")
        return last["what"]


def stmt_text(v: dict, n: int) -> str:
    from .view import edges_of_stmt
    e = edges_of_stmt(v).get(n)
    if e is None:
        return f"진술 {n}"
    nm = lambda x: (v["nodes"].get(x) or {}).get("name") or x
    return f"{nm(e['source'])} {REL_WORD.get(e['relation'], e['relation'])} {nm(e['target'])}"


def set_missing(st: Store, sid: str, picks: dict[int, tuple[str, str]], by: str, memo: str = "") -> int:
    from . import view
    v = view._build(st)
    w = v["weaves"].get(sid)
    if w is None:
        raise ActError("진술을 엮은 씬이 아닙니다")
    want = [c["stmt"] for c in w["후보"]]
    got, no = {}, []
    for n in want:
        val, why = picks.get(n) or ("", "")
        if val not in MISS_KO:
            raise ActError(f"고르지 않은 후보가 있습니다(진술 {n}). 후보마다 누락 맞음이나 아님을 고르거나, 그 진술을 엮습니다")
        if not _clean(why):
            raise ActError(f"진술 {n}: 엮지 않은 까닭을 적어 주세요")
        got[str(n)] = {"값": val, "까닭": _clean(why)}
    if set(picks) - set(want):
        raise ActError("그 사이 누락 후보가 바뀌었습니다. 다시 보고 고릅니다")
    texts = {n: f"진술 {n}: {stmt_text(v, n)}" for n in want}
    miss = [texts[n] for n in want if got[str(n)]["값"] == MISS_YES]
    no = [{"글": texts[n], "까닭": got[str(n)]["까닭"]} for n in want if got[str(n)]["값"] == MISS_NO]
    with st.tx() as c:
        r, ex = _get(c, sid)
        ex.pop("missing_back", None)
        ex[MISS] = got
        c.execute("UPDATE scene SET missing = ?, missing_state = '확인', touched = 1, extra = ? WHERE id = ?", (dumps(miss), dumps(ex), sid))
        Store.log(c, by, "D4", f"scene:{sid}", "누락 확인", {"누락": loads(r["missing"], []) or []},
                  {"누락": miss, **({"아님": no} if no else {})}, memo=_clean(memo))
    return len(miss)


def old_of(st: Store, new: str) -> tuple[str, str]:
    return next(((o, how) for o, (how, n) in sorted(soon_of(st).items()) if n == new), ("", ""))


def swap(st: Store, new: str, by: str, why: str, unmet: list[str]) -> str:
    from .common import now
    w = _clean(why)
    if not w:
        raise ActError("씬을 바꾸는 까닭을 적어 주세요")
    old, how = old_of(st, new)
    if how != WAITING:
        raise ActError("이미 바꾼 씬입니다" if how else "이 씬으로 바꿀 옛 씬이 정해져 있지 않습니다")
    if st.val("SELECT approval FROM scene WHERE id = ?", new) != golden.OK:
        raise ActError("새 씬이 두 사람의 승인을 받은 뒤에 바꿀 수 있습니다")
    if unmet:
        raise ActError("새 씬이 받아들임 조건을 채우지 못했습니다: " + " / ".join(unmet))
    with st.tx() as c:
        ex = loads(c.execute("SELECT extra FROM scene WHERE id = ?", (old,)).fetchone()["extra"], {}) or {}
        ex.pop(NEXT, None)
        ex[SWAPPED] = {"씬": new, "by": by, "at": now(), "why": w}
        c.execute("UPDATE scene SET extra = ?, touched = 1 WHERE id = ?", (dumps(ex), old))
        Store.log(c, by, SWAP_ROW, f"scene:{new}", "이 씬으로 바꿈", {"골든 셋의 씬": old}, {"골든 셋의 씬": new}, memo=w)
    return old


def swap_undo(st: Store, new: str, by: str, memo: str = "") -> str:
    old, how = old_of(st, new)
    if how != REPLACED:
        raise ActError("바꾼 씬이 아닙니다")
    with st.tx() as c:
        ex = loads(c.execute("SELECT extra FROM scene WHERE id = ?", (old,)).fetchone()["extra"], {}) or {}
        ex.pop(SWAPPED, None)
        ex[NEXT] = new
        c.execute("UPDATE scene SET extra = ?, touched = 1 WHERE id = ?", (dumps(ex), old))
        Store.log(c, by, SWAP_ROW, f"scene:{new}", "씬 바꿈 되돌림", {"골든 셋의 씬": new}, {"골든 셋의 씬": old}, memo=_clean(memo))
    return old


def from_batch(c, d: dict) -> dict:
    sid, code = str(d.get("scene") or "").strip(), str(d.get("code") or "").strip()
    if not sid or not code or not str(d.get("title") or "").strip():
        raise ValueError("weave에는 scene(씬 번호), code, title이 있어야 합니다")
    r = c.execute("SELECT touched, extra FROM scene WHERE id = ?", (sid,)).fetchone()
    if r is not None and not is_woven(r):
        raise ValueError(f"{sid}은(는) 이미 있는, 엮지 않은 씬입니다. 새 번호를 씁니다")
    if c.execute("SELECT 1 FROM scene WHERE code = ? AND id != ?", (code, sid)).fetchone() or \
            c.execute("SELECT 1 FROM exemplar WHERE id = ?", (code,)).fetchone():
        raise ValueError(f"이미 쓰는 code입니다: {code}")
    xids = d.get("exemplar") or []
    xids = [xids] if isinstance(xids, str) else list(xids)
    xs = [c.execute("SELECT node FROM exemplar WHERE id = ?", (x,)).fetchone() for x in xids]
    if not xs or None in xs:
        raise ValueError("weave의 exemplar는 있는 사료 기준의 번호 목록입니다")
    xn = {x["node"] for x in xs}
    proc = str(d.get("procedure") or "")

    def stmt(x):
        r_ = (c.execute("SELECT * FROM stmt WHERE id = ?", (int(x),)) if str(x).isdigit() else c.execute("SELECT * FROM stmt WHERE key = ?", (str(x),))).fetchone()
        if r_ is None or r_["state"] == "거부":
            raise ValueError(f"없거나 거부한 진술입니다: {x}")
        return r_
    lines = []
    for x in d.get("lines") or []:
        r_ = stmt(x.get("stmt"))
        ends = els_of({"source": r_["s"], "relation": r_["rel"], "target": r_["o"]}, xn)
        el = str(x.get("el") or "") or (ends[0] if ends else "")
        if el not in ends:
            raise ValueError(f"진술 {r_['id']}: 그리는 노드(el)가 그 진술의 끝이 아니거나 사료 기준 노드입니다: {el}")
        asp = x.get("aspect") or ""
        for a in ([asp] if isinstance(asp, str) else asp) or [""]:
            if a not in ASPECTS:
                raise ValueError(f"요소(aspect)는 {ASPECTS[1]}이나 {ASPECTS[2]}입니다: {a}")
            y = {"stmt": r_["id"], "el": el, "aspect": a}
            if y not in lines:
                lines.append(y)
    if not lines:
        raise ValueError("weave에는 엮은 줄(lines)이 하나 이상 있어야 합니다")
    have = {x["stmt"] for x in lines}
    sents = []
    for t in d.get("sentences") or []:
        ns = list(dict.fromkeys(stmt(n)["id"] for n in t.get("stmts") or []))
        if not _clean(t.get("text", "")) or not ns or set(ns) - have:
            raise ValueError(f"문장마다 글과 엮은 진술(lines에 있는 것)이 있어야 합니다: {str(t.get('text'))[:40]}")
        sents.append({"text": _clean(t["text"]), "stmts": ns})
    old = str(d.get("replaces") or "").strip()
    if old:
        o = c.execute("SELECT extra FROM scene WHERE id = ?", (old,)).fetchone()
        oex = (loads(o["extra"], {}) or {}) if o else {}
        if o is None or old == sid:
            raise ValueError(f"바꿀 옛 씬이 없습니다: {old}")
        if oex.get(SWAPPED) or oex.get(NEXT) not in (None, "", sid):
            raise ValueError(f"{old}은(는) 이미 다른 씬으로 바꾸었거나 바꿀 예정입니다")
    skip = [{"stmt": stmt(x["stmt"])["id"], "why": str(x.get("why") or "")} for x in d.get("skip") or []]
    ex = {LINES: lines, SENTS: sents, "procedure": proc, "work_title": str(d.get("work_title") or d.get("work") or "")}
    return {"op": "scene", "id": sid, "code": code, "title": str(d["title"]).strip(), "work": d.get("work") or "", "exemplar": xids,
            "desc_source": golden.WOVEN, "summary": join(sents), "texts": d.get("texts") or [], "period": d.get("period") or "", "missing": [],
            "draft": {"why": str(d.get("why") or ""), "엮지_않음": skip}, "extra": ex, "_replaces": old, "_was": value(r["extra"]) if r is not None and r["touched"] else None}


def after_batch(c, d: dict, by: str, batch: str, doubt) -> None:
    if d["_was"] is not None and value(d["extra"]) != d["_was"]:
        doubt(f"scene:{d['id']}", "새 묶음의 엮음이나 문장이 사람이 고친 것과 다릅니다(사람 것을 그대로 둠)")
    old = d["_replaces"]
    if not old:
        return
    ex = loads(c.execute("SELECT extra FROM scene WHERE id = ?", (old,)).fetchone()["extra"], {}) or {}
    if ex.get(NEXT) != d["id"]:
        ex[NEXT] = d["id"]
        c.execute("UPDATE scene SET extra = ? WHERE id = ?", (dumps(ex), old))
        Store.log(c, by, SWAP_ROW, f"scene:{old}", f"바꿀 예정: {d['id']}", None, {NEXT: d["id"]}, batch=batch)
