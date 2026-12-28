"""새 웹에서 사람이 하는 동작. 모두 저장의 한 거래로 쓰고 결정 기록을 남긴다."""
from __future__ import annotations

import re

from . import clash as CLASH
from . import criteria as CRIT
from . import golden
from . import schema as SCHEMA
from .common import josa
from .rights import excluded, impact, src_db
from .store import Store, dumps, is_human, loads, row_dict


class ActError(Exception):

    def __init__(self, msg: str = "", goto: str = ""):
        super().__init__(msg)
        self.goto = goto


def _clean(s: str, n: int = 2000) -> str:
    return " ".join((s or "").split())[:n]


def _clean_lines(s: str, n: int = 2000) -> str:
    out: list[str] = []
    for ln in (s or "").splitlines():
        ln = " ".join(ln.split())
        if ln or (out and out[-1]):
            out.append(ln)
    return "\n".join(out).strip()[:n]


MEMO_NEEDED: dict[str, str] = {}
LAYERS = ("층3", "층2", "층1", "층4")
EV_NEEDED: tuple[str, ...] = ()
C1_NOT_CHOSEN = ("dcterms:isReplacedBy", "owl:sameAs")

LAST_REL = "edm:isRelatedTo"
RITUAL = "개념(의례)"

DOUBT_OPEN, DOUBT_DONE, DOUBT_LEFT = "열림", "풂", "전문가 검수로 남김"
SECOND_KEY = "second:"

RE_NID = re.compile(r"(?<![A-Za-z0-9])([A-Z])(\d{2,3})(?:\s*[~∼]\s*\1?(\d{2,3}))?(?![0-9])")
UNSETTLED_WHY = {"초안": "범주 확인 전", "제안": "제안 노드", "B2": josa(CRIT.name("B2"), "이/가") + " 열림"}


def doubt_node_ids(q, target: str, text: str) -> list[str]:
    tk, _, tv = (target or "").partition(":")
    if tk != "node":
        return []
    ids = [tv]
    for m in RE_NID.finditer(text or ""):
        a_, b_ = int(m.group(2)), int(m.group(3) or m.group(2))
        if b_ < a_ or b_ - a_ > 20:
            b_ = a_
        for k in range(a_, b_ + 1):
            x = f"{m.group(1)}{k:0{len(m.group(2))}d}"
            if x not in ids:
                ids.append(x)
    out = []
    for x in ids:
        r = q("SELECT state FROM node WHERE id = ?", x)
        if r and r[0][0] not in ("합쳐짐", "버림"):
            out.append(x)
    return out


def unsettled_nodes(q) -> dict[str, str]:
    out = {r[0]: UNSETTLED_WHY[r[1]] for r in q("SELECT id, state FROM node WHERE state IN ('초안', '제안')")}
    for d in q("SELECT target, text FROM doubt WHERE state = '열림' AND target LIKE 'node:%'"):
        ids = doubt_node_ids(q, d[0], d[1])
        if len(ids) >= 2:
            for x in ids:
                out[x] = UNSETTLED_WHY["B2"]
    return out


def line_blocks(q, sid: int, unsettled: dict[str, str] | None = None) -> list[tuple[str, str]]:
    r = q("SELECT s, o FROM stmt WHERE id = ?", sid)
    if not r:
        return []
    un = unsettled_nodes(q) if unsettled is None else unsettled
    out = []
    for x in (r[0][0], r[0][1]):
        if x in un and all(x != y for y, _ in out):
            out.append((x, un[x]))
    return out


def _blocked_msg(c, blocks: list[tuple[str, str]]) -> str:
    names = []
    for x, why in blocks:
        n = c.execute("SELECT name FROM node WHERE id = ?", (x,)).fetchone()
        names.append(f"{n[0] if n else x}({x}, {why})")
    return ("이 줄이 쓰는 노드가 아직 정해지지 않았습니다: " + ", ".join(names)
            + ". 노드를 먼저 정합니다(합치거나 버리면 줄이 묶이거나 거부되어 판정이 비기 때문)")


def _check_line_open(c, sid: int) -> None:
    q = lambda sql, *a: c.execute(sql, a).fetchall()
    b = line_blocks(q, sid)
    if b:
        raise ActError(_blocked_msg(c, b))


def dropped_ends(q, sid: int) -> list[tuple[str, str]]:
    r = q("SELECT s, o FROM stmt WHERE id = ?", sid)
    return [(x[0], x[1] or x[0]) for x in q("SELECT id, name FROM node WHERE id IN (?, ?) AND state = '버림' ORDER BY id", r[0][0], r[0][1])] if r else []


def _check_ends_alive(c, sid: int) -> None:
    ds = dropped_ends(lambda sql, *a: c.execute(sql, a).fetchall(), sid)
    if ds:
        raise ActError("이 줄이 쓰는 노드를 버렸습니다: " + ", ".join(f"{n}({x})" for x, n in ds)
                       + ". 그 노드의 버림을 먼저 되돌린 뒤 정합니다(이 줄을 빼는 것은 지금도 됩니다)")


def _agent_broader(c, sid: int, now_: str) -> str:
    for d in c.execute("SELECT by, batch, before FROM decision WHERE target = ? AND row = 'D1' ORDER BY id", (f"stmt:{sid}",)).fetchall():
        if is_human(d):
            return (loads(d["before"], {}) or {}).get("일부만") or ""
    return now_ or ""


def judge_ev_count(q, sid: int) -> int:
    ex = {r[0] for r in q("SELECT db FROM dbinfo WHERE rights = '제외'")}
    return sum(1 for r in q("SELECT src FROM stmt_ev WHERE stmt = ? AND kind = '근거'", sid) if src_db(r[0]) not in ex)


def judge(st: Store, sid: int, value: str, by: str, memo: str = "", broader: bool = False) -> None:
    if value and value not in SCHEMA.values("judgement"):
        raise ActError(f"모르는 판정 값: {value}")
    if value == CLASH.DIFF:
        raise ActError(f"근거가 서로 다름은 판정 값이 아니라 '{CRIT.name('D2')}'에서 정합니다. 판정 창의 '근거끼리 말이 다름'으로 알려 주세요")
    with st.tx() as c:
        r = c.execute("SELECT * FROM stmt WHERE id = ?", (sid,)).fetchone()
        if r is None:
            raise ActError("진술이 없습니다")
        if value in MEMO_NEEDED and not _clean(memo):
            raise ActError(f"{value} 판정에는 {MEMO_NEEDED[value]} 메모를 꼭 적어 주세요")
        if value:
            _check_line_open(c, sid)
            _check_ends_alive(c, sid)
        if value in EV_NEEDED and not judge_ev_count(lambda sql, *a: c.execute(sql, a).fetchall(), sid):
            raise ActError(f"{value} 판정에는 판정에 쓴 근거가 하나는 있어야 합니다. 판단에 쓴 원문 면을 '근거 더하기'로 먼저 붙입니다")
        before = {"판정": r["judge"], "일부만": r["broader"], "상태": r["state"]}
        state = "확인" if value else "초안"
        br = ("예" if broader else "") if value else _agent_broader(c, sid, r["broader"])
        c.execute("UPDATE stmt SET judge = ?, broader = ?, state = ?, touched = 1 WHERE id = ?", (value, br, state, sid))
        Store.log(c, by, "D1", f"stmt:{sid}", f"판정 {value}" if value else "판정 지움", before,
                  {"판정": value, "일부만": br, "상태": state}, memo=_clean(memo))


def is_scene_reenacts(q, r) -> bool:
    return r["rel"] == "tric:reenacts" and bool(r["owner"]) and bool(q("SELECT 1 FROM scene WHERE code = ?", r["owner"]))


def last_reenacts(q, r) -> bool:
    if r["rel"] != "tric:reenacts" or r["state"] == "거부":
        return False
    return not q("SELECT 1 FROM stmt WHERE s = ? AND rel = 'tric:reenacts' AND o = ? AND state != '거부' AND id != ?",
                 r["s"], r["o"], r["id"])


def last_reenacts_msg(q, r) -> str:
    sc = q("SELECT title FROM scene WHERE id = ?", r["s"])
    nd = q("SELECT name FROM node WHERE id = ?", r["o"])
    s_nm, o_nm = (sc[0][0] if sc else r["s"]), (nd[0][0] if nd else r["o"])
    return (f"이 줄은 씬 '{s_nm}'에서 사료 기준 '{o_nm}'(으)로 가는 마지막 재현 줄이라 거부할 수 없습니다. 거부하면 씬이 그 사료 기준과 "
            f"끊어져 장면칸과 골든 셋에서 그 사료 기준이 빠집니다. 근거가 틀렸으면 근거를 빼고 확인하세요(근거 없는 재현 줄은 {CRIT.name('E1')}이 덮습니다)")


def rel_reason(st: Store, sid: int) -> str:
    from . import goldset
    return (goldset.memos_on(st, f"stmt:{sid}", "관계") or [""])[-1]


def _check_last_rel(st: Store, sid: int, rel: str, was: str, memo: str) -> None:
    if rel == LAST_REL and not _clean(memo) and (was != LAST_REL or not rel_reason(st, sid)):
        raise ActError("'관련 있음'(edm:isRelatedTo)으로 확인할 때는 까닭을 이 화면의 메모에 꼭 적어 주세요")


def confirm(st: Store, sid: int, ok: bool, by: str, memo: str = "", rel: str = "", layer: str = "") -> None:
    rel, layer = (rel or "").strip(), (layer or "").strip()
    with st.tx() as c:
        r = c.execute("SELECT * FROM stmt WHERE id = ?", (sid,)).fetchone()
        if r is None:
            raise ActError("진술이 없습니다")
        new = "확인" if ok else "거부"
        if not ok and not _clean(memo):
            raise ActError("거부에는 까닭을 적어 주세요")
        _check_line_open(c, sid)
        if ok:
            _check_ends_alive(c, sid)
        q = lambda sql, *a: c.execute(sql, a).fetchall()
        if not ok and last_reenacts(q, r):
            raise ActError(last_reenacts_msg(q, r))
        if ok and is_scene_reenacts(q, r) and ((rel and rel != r["rel"]) or (layer and layer != (r["layer"] or ""))):
            raise ActError("씬의 재현 줄은 관계와 층을 바꾸지 않습니다. 근거가 이 재현을 말하는지만 보고 확인합니다")
        before, after = {"상태": r["state"]}, {"상태": new}
        if ok and rel and rel != r["rel"]:
            if rel in C1_NOT_CHOSEN:
                raise ActError("대신함과 같은 대상은 여기서 고르지 않습니다. 두 노드가 같은 대상이면 노드 화면이나 "
                               f"'{CRIT.name('B2')}'에서 합칩니다")
            subs = {x["id"]: x["sub"] for x in c.execute("SELECT id, sub FROM node WHERE id IN (?, ?)", (r["s"], r["o"]))}
            if not SCHEMA.relation_allowed(rel, subs.get(r["s"], ""), subs.get(r["o"], "")):
                raise ActError(f"{rel}은(는) 이 두 노드의 범주로는 잇지 않는 관계입니다")
            before["관계"], after["관계"] = r["rel"], rel
        if ok:
            _check_last_rel(st, sid, after.get("관계", r["rel"]), r["rel"], memo)
        if ok and layer and layer != (r["layer"] or ""):
            if layer not in LAYERS:
                raise ActError(f"모르는 층: {layer}")
            before["층"], after["층"] = r["layer"], layer
        ex = loads(r["extra"], {}) or {}
        if ex.pop("orphan", None):
            before["빠짐"] = 1
        ex.pop(LATER, None)
        c.execute("UPDATE stmt SET state = ?, rel = ?, layer = ?, extra = ?, touched = 1 WHERE id = ?",
                  (new, after.get("관계", r["rel"]), after.get("층", r["layer"]), dumps(ex), sid))
        what = ("진술 확인" if ok else "진술 거부") + (" (관계 · 층 고침)" if len(after) > 1 else "")
        Store.log(c, by, "C1", f"stmt:{sid}", what, before, after, memo=_clean(memo))


def reopen(st: Store, sid: int, by: str, memo: str = "") -> None:
    with st.tx() as c:
        r = c.execute("SELECT state, judge, broader FROM stmt WHERE id = ?", (sid,)).fetchone()
        if r is None:
            raise ActError("진술이 없습니다")
        c.execute("UPDATE stmt SET state = '초안', judge = '', broader = ?, touched = 1 WHERE id = ?",
                  (_agent_broader(c, sid, r["broader"]) if r["judge"] else r["broader"], sid))
        Store.log(c, by, "C1", f"stmt:{sid}", "다시 열기", {"상태": r["state"], "판정": r["judge"]}, {"상태": "초안", "판정": ""},
                  memo=_clean(memo))


def _check_quote(quote: str) -> None:
    if not (quote or "").strip():
        raise ActError("근거를 더할 때는 인용(근거가 되는 원문 구절)을 꼭 적습니다. 그 면이나 항목의 글자를 그대로 옮겨 적어 주세요")


def evidence(st: Store, sid: int, src: str, passage: str, quote: str, by: str, remove: bool = False,
             kind: str = "근거", memo: str = "", title: str = "") -> None:
    src, passage = (src or "").strip(), (passage or "").strip()
    if passage and not remove:
        pr = st.one("SELECT article FROM passage WHERE id = ?", passage)
        if pr is None:
            raise ActError(f"그런 면이 없습니다: {passage}. 의궤 화면에서 면 이름을 확인합니다(예: K00000_005_001:8a)")
        if not src:
            src = f"장서각센터:{pr['article']}"
    if not src:
        raise ActError("근거목록 키가 비었습니다")
    with st.tx() as c:
        if c.execute("SELECT 1 FROM stmt WHERE id = ?", (sid,)).fetchone() is None:
            raise ActError("진술이 없습니다")
        new_src = None
        if not remove:
            src, new_src = _basis_key(c, src, title, by, line=True)
            if src_db(src) in excluded(st):
                raise ActError(f"이용 조건이 제외인 DB의 자료는 근거로 쓰지 않습니다: {src_db(src)}")
        if remove:
            if not c.execute("DELETE FROM stmt_ev WHERE stmt = ? AND src = ? AND passage = ? AND kind = ?",
                             (sid, src, passage, kind)).rowcount:
                raise ActError(f"이 진술에 그런 근거가 없어 빼지 않았습니다: {src}{', 면 ' + passage if passage else ', 면 빈칸'}. "
                               "근거 목록에 적힌 키와 면을 그대로 옮겨 적습니다")
        else:
            _check_quote(quote)
            q = re.sub(r"[^\S\u3000]+", " ", quote or "").strip()[:4000]
            old = c.execute("SELECT quote FROM stmt_ev WHERE stmt = ? AND src = ? AND passage = ? AND kind = ?",
                            (sid, src, passage, kind)).fetchone()
            if old is None:
                c.execute("INSERT INTO stmt_ev(stmt, src, passage, quote, kind) VALUES(?,?,?,?,?)", (sid, src, passage, q, kind))
            elif q and q not in (old["quote"] or ""):
                c.execute("UPDATE stmt_ev SET quote = ? WHERE stmt = ? AND src = ? AND passage = ? AND kind = ?",
                          ((old["quote"] + " … " + q) if old["quote"] else q, sid, src, passage, kind))
            if passage:
                c.execute("DELETE FROM stmt_ev WHERE stmt = ? AND src = ? AND passage = '' AND kind = ?", (sid, src, kind))
        c.execute("UPDATE stmt SET touched = 1 WHERE id = ?", (sid,))
        Store.log(c, by, "C2", f"stmt:{sid}", "근거 뺌" if remove else "근거 더함", None,
                  {"키": src, "면": passage, "갈래": kind, **({"새 근거": new_src} if new_src else {})}, basis=src, memo=_clean(memo))


def add_stmt(st: Store, s: str, rel: str, o: str, layer: str, by: str, src: str = "", passage: str = "",
             memo: str = "", quote: str = "") -> int:
    if rel not in SCHEMA.relations():
        raise ActError(f"모르는 관계: {rel}")
    if src:
        _check_quote(quote)
    with st.tx() as c:
        for n in (s, o):
            if c.execute("SELECT 1 FROM node WHERE id = ?", (n,)).fetchone() is None:
                raise ActError(f"노드가 없습니다: {n}")
        _check_last_rel(st, 0, rel, "", memo)
        from .batch import sha
        sid = Store.new_id(c, "stmt")
        key = "human:" + sha(s, rel, o, by, memo, src, passage, str(sid))
        sid = c.execute("INSERT INTO stmt(id, key, s, rel, o, layer, state, owner, note, by, touched) VALUES(?,?,?,?,?,?,?,?,?,?,1)",
                        (sid, key, s, rel, o, layer, "확인", "", _clean(memo), by)).lastrowid
        if src:
            c.execute("INSERT OR IGNORE INTO stmt_ev(stmt, src, passage, quote, kind) VALUES(?,?,?,?,?)",
                      (sid, src, passage or "", re.sub(r"[^\S\u3000]+", " ", quote).strip()[:4000], "근거"))
        Store.log(c, by, "C1", f"stmt:{sid}", "진술 더함", None, {"주어": s, "관계": rel, "목적어": o, "층": layer},
                  basis=src, memo=_clean(memo))
    return sid


def node_edit(st: Store, nid: str, by: str, name: str | None = None, hanja: str | None = None,
              alt: list[str] | None = None, note: str | None = None, memo: str = "") -> None:
    with st.tx() as c:
        r = c.execute("SELECT * FROM node WHERE id = ?", (nid,)).fetchone()
        if r is None:
            raise ActError("노드가 없습니다")
        before, after = {}, {}
        for f, v in (("name", name), ("hanja", hanja), ("note", note)):
            if v is not None and _clean(v, 300 if f != "note" else 2000) != (r[f] or ""):
                before[f], after[f] = r[f], _clean(v, 300 if f != "note" else 2000)
        if alt is not None:
            a = [_clean(x, 100) for x in alt if _clean(x, 100)]
            if a != (loads(r["alt"], []) or []):
                before["alt"], after["alt"] = loads(r["alt"], []), a
        if not after:
            return
        if "name" in after and not after["name"]:
            raise ActError("이름이 비었습니다")
        sets = ", ".join(f"{f} = ?" for f in after)
        c.execute(f"UPDATE node SET {sets}, touched = 1 WHERE id = ?",
                  [dumps(v) if f == "alt" else v for f, v in after.items()] + [nid])
        Store.log(c, by, "노드", f"node:{nid}", "노드 고침", before, after, memo=_clean(memo))


def class_choices() -> dict[str, dict]:
    return {k: v for k, v in SCHEMA.subclasses(True).items() if not SCHEMA.is_media(k) and k != "모범 예시"}


def node_class(st: Store, nid: str, sub: str, by: str, memo: str = "") -> None:
    ch = class_choices()
    if sub not in ch:
        raise ActError(f"고를 수 없는 범주: {sub}")
    if sub == "미분류" and not _clean(memo):
        raise ActError("미분류를 고를 때는 어떤 범주가 있어야 할지(그 이름과 뜻)를 메모에 적습니다")
    with st.tx() as c:
        r = c.execute("SELECT * FROM node WHERE id = ?", (nid,)).fetchone()
        if r is None:
            raise ActError("노드가 없습니다")
        if r["state"] in ("합쳐짐", "버림"):
            raise ActError("합쳐졌거나 버린 노드입니다")
        state = "정식" if r["state"] == "초안" else r["state"]
        if sub == "미분류":
            state = "제안"
        c.execute("UPDATE node SET cls = ?, sub = ?, state = ?, touched = 1 WHERE id = ?", (ch[sub]["upper"], sub, state, nid))
        Store.log(c, by, "B1", f"node:{nid}", f"갈래 {r['sub']} → {sub}" if r["sub"] != sub else f"갈래 {sub} 확인",
                  {"갈래": r["sub"], "상위": r["cls"], "상태": r["state"]}, {"갈래": sub, "상위": ch[sub]["upper"], "상태": state},
                  memo=_clean_lines(memo))


def _basis_key(c, text: str, title: str, by: str, line: bool = False) -> tuple[str, dict | None]:
    import urllib.parse as UP

    from . import sources as SRC
    from .common import now
    text = (text or "").strip()
    if not text or c.execute("SELECT 1 FROM source WHERE key = ?", (text,)).fetchone():
        return text, None
    url = text if re.match(r"^https?://", text, re.I) else (
        "https://" + text if re.match(r"^[\w-]+(\.[\w-]+)+/", text) else "")
    if not url:
        raise ActError(f"근거목록에 없는 키입니다: {text}. 근거목록 찾기에서 찾은 키를 그대로 복사해 붙여 넣거나, "
                       "AKS(한국학중앙연구원) 자료의 주소를 붙여 넣어 주세요")
    cands: set[str] = set()
    for u in (url, UP.unquote(url)):
        for v in (u, u.rstrip("/")):
            cands |= {v, re.sub(r"^http://", "https://", v, flags=re.I), re.sub(r"^https://", "http://", v, flags=re.I)}
    r = c.execute(f"SELECT key FROM source WHERE url IN ({','.join('?' * len(cands))}) ORDER BY key LIMIT 1",
                  tuple(sorted(cands))).fetchone()
    if r:
        return r["key"], None
    key = SRC.key_of_url(url)
    if key and c.execute("SELECT 1 FROM source WHERE key = ?", (key,)).fetchone():
        return key, None
    if not key or not SRC.is_aks_key(key):
        host = UP.urlsplit(url).hostname or text
        raise ActError(f"AKS(한국학중앙연구원) 사이트의 자료만 근거로 받습니다: {host}. "
                       + ("그 밖의 자료는 진술의 근거로 달지 않습니다" if line else "그 밖의 자료는 메모에 주소를 적어 둡니다"))
    title = _clean(title, 200)
    if not title:
        raise ActError("근거목록에 없는 AKS 자료의 주소입니다. 그 자료의 표제어를 '표제어' 칸에 적어 주세요. "
                       + ("근거목록에 새 자료로 올리고 이 진술의 근거로 답니다" if line else "근거목록에 새 근거로 올리고 정식으로 받습니다"))
    db, at = SRC.db_of(key), now()
    if c.execute("SELECT 1 FROM dbinfo WHERE db = ?", (db,)).fetchone() is None:
        c.execute("INSERT INTO dbinfo(db, title, license, rights_default, rights, level_default, by, at) VALUES(?,?,?,?,?,?,?,?)",
                  (db, SRC.DB_NAMES.get(db, db), "사람이 붙인 AKS 자료 링크(라이선스 확인 전)", "링크만", "링크만",
                   "", by, at))
        Store.log(c, by, "A1", f"db:{db}", "이용 조건 링크만(사람이 붙인 AKS 자료의 DB)", {"이용 조건": None},
                  {"이용 조건": "링크만"}, memo="AKS 자료의 주소를 근거로 붙이며 근거목록에 새 DB를 올림. 본문은 가져오지 않음")
    row = {"key": key, "db": db, "title": title, "url": url}
    c.execute("INSERT INTO source(key, db, title, url, level, period, record, aks, extra) VALUES(?,?,?,?,?,?,?,?,?)",
              (key, db, title, url, SRC.default_level(key, title), "", "", 1, dumps({"붙인 사람": by, "붙인 때": at})))
    return key, row


def node_state(st: Store, nid: str, state: str, by: str, memo: str = "", basis: str = "", basis_title: str = "",
               picks: list[str] | None = None, sub: str = "") -> None:
    if state not in ("정식", "버림", "제안", "초안"):
        raise ActError(f"모르는 상태: {state}")
    with st.tx() as c:
        r = c.execute("SELECT * FROM node WHERE id = ?", (nid,)).fetchone()
        if r is None:
            raise ActError("노드가 없습니다")
        if r["state"] == "합쳐짐":
            raise ActError(f"이 노드는 {r['replaced_by'] or '다른 노드'}에 합쳐졌습니다. 합치기를 먼저 되돌립니다")
        row = "B3" if r["state"] == "제안" or c.execute(
            "SELECT 1 FROM decision WHERE target = ? AND row = 'B3' LIMIT 1", (f"node:{nid}",)).fetchone() else "B1"
        basis, new_src = _basis_key(c, basis, basis_title, by)
        keys = list(dict.fromkeys([str(k).strip() for k in (picks or []) if str(k).strip()] + ([basis] if basis else [])))
        exd = excluded(st)
        for k in keys:
            if c.execute("SELECT 1 FROM source WHERE key = ?", (k,)).fetchone() is None:
                raise ActError(f"근거목록에 없는 키입니다: {k}")
            if src_db(k) in exd:
                raise ActError(f"이용 조건이 제외인 DB의 자료는 근거로 쓰지 않습니다: {src_db(k)}")
        if state == "정식" and (r["state"] == "제안" or (r["state"] == "버림" and row == "B3")):
            has = (loads(r["dict"], []) or []) or keys
            if not has:
                raise ActError("제안 노드를 정식으로 올리려면 그 대상을 말하는 근거(사전 항목이나 근거목록 키)가 하나 있어야 합니다")
        moved = ()
        if state == "정식" and r["sub"] == "미분류":
            ch = class_choices()
            if sub not in ch or sub == "미분류":
                raise ActError("미분류 노드는 정식으로 받을 때 옮길 범주를 골라 주세요")
            moved = (ch[sub]["upper"], sub)
        rejected: list = []
        if state == "버림":
            used = c.execute("SELECT COUNT(*) FROM stmt WHERE (s = ? OR o = ?) AND state != '거부'", (nid, nid)).fetchone()[0]
            if used and not _clean(memo):
                raise ActError(f"이 노드를 쓰는 진술이 {used}개 있습니다. 버리는 까닭을 적어 주세요(그 진술은 거부로 바뀝니다)")
            rejected = [[x["id"], x["state"]] for x in
                        c.execute("SELECT id, state FROM stmt WHERE (s = ? OR o = ?) AND state != '거부' ORDER BY id", (nid, nid))]
            c.execute("UPDATE stmt SET state = '거부', touched = 1 WHERE (s = ? OR o = ?)", (nid, nid))
        elif r["state"] == "버림":
            rejected = _unreject(c, nid)
        if keys:
            d = loads(r["dict"], []) or []
            for k in keys:
                if not any(x.get("key") == k for x in d):
                    t = c.execute("SELECT title, url, db FROM source WHERE key = ?", (k,)).fetchone()
                    d.append({"key": k, "title": t["title"] if t else k, "url": t["url"] if t else "", "db": t["db"] if t else ""})
            c.execute("UPDATE node SET dict = ? WHERE id = ?", (dumps(d), nid))
        c.execute("UPDATE node SET state = ?, touched = 1 WHERE id = ?", (state, nid))
        if moved:
            c.execute("UPDATE node SET cls = ?, sub = ? WHERE id = ?", (*moved, nid))
        Store.log(c, by, row, f"node:{nid}", f"노드 상태 {r['state']} → {state}" + (f", 갈래 미분류 → {sub}" if moved else ""),
                  {"상태": r["state"], **({"갈래": r["sub"], "상위": r["cls"]} if moved else {})},
                  {"상태": state, **({"갈래": moved[1], "상위": moved[0]} if moved else {}), **({"거부로": rejected} if state == "버림" else {"되살림": rejected} if rejected else {}),
                   **({"새 근거": new_src} if new_src else {}), **({"근거": keys} if len(keys) > 1 else {})},
                  basis=", ".join(keys), memo=_clean(memo))


def node_dict(st: Store, nid: str, key: str, by: str, remove: bool = False) -> None:
    with st.tx() as c:
        r = c.execute("SELECT dict FROM node WHERE id = ?", (nid,)).fetchone()
        if r is None:
            raise ActError("노드가 없습니다")
        d = loads(r["dict"], []) or []
        if remove:
            d = [x for x in d if x.get("key") != key]
        else:
            t = c.execute("SELECT title, url, db FROM source WHERE key = ?", (key,)).fetchone()
            if t is None:
                raise ActError("근거목록에 없는 키입니다")
            if not any(x.get("key") == key for x in d):
                d.insert(0, {"key": key, "title": t["title"], "url": t["url"] or "", "db": t["db"]})
        c.execute("UPDATE node SET dict = ?, touched = 1 WHERE id = ?", (dumps(d), nid))
        Store.log(c, by, "노드", f"node:{nid}", "사전 연결 뺌" if remove else "사전 연결 더함", None, {"키": key}, basis=key)


SELF, LATER = "self_line", "revive_later"


def _same_key(r) -> tuple:
    from .goldset import observed_element
    ex = loads(r["extra"], {}) or {}
    look = r["aspect"] or observed_element({"relation": r["rel"], "층": r["layer"], "관찰": ex.get("obs", "")}, r["note"] or "")
    return (r["s"], r["rel"], r["o"], r["owner"] or "", look or "", r["layer"] or "", str(ex.get("status") or ""), str(ex.get("role") or ""))


def _join_quote(have: str, more: str) -> str:
    if not (have or "").strip():
        return more or ""
    add = [x for x in (y.strip() for y in re.split(r"…", more or "")) if x and x not in have]
    return " … ".join([have, *add])


def _fold_dups(c, nid: str, moved: set[int]) -> list[dict]:
    out = []
    rows = c.execute("SELECT * FROM stmt WHERE (s = ? OR o = ?) AND state != '거부' ORDER BY id", (nid, nid)).fetchall()
    groups: dict[tuple, list] = {}
    for r in rows:
        groups.setdefault(_same_key(r), []).append(r)
    for g in groups.values():
        keep = next((r for r in g if r["id"] not in moved), g[0])
        rest = [r for r in g if r["id"] in moved and r["id"] != keep["id"]]
        if not rest:
            continue
        kb = {"state": keep["state"], "judge": keep["judge"] or ""}
        states, judges = {keep["state"]}, {keep["judge"] or ""}
        for d in rest:
            moved_ev, joined = [], []
            for e in c.execute("SELECT * FROM stmt_ev WHERE stmt = ?", (d["id"],)).fetchall():
                at = (keep["id"], e["src"], e["passage"], e["kind"])
                have = c.execute("SELECT quote FROM stmt_ev WHERE stmt = ? AND src = ? AND passage = ? AND kind = ?", at).fetchone()
                if have is not None:
                    nq = _join_quote(have["quote"] or "", e["quote"] or "")
                    if nq != (have["quote"] or ""):
                        c.execute("UPDATE stmt_ev SET quote = ? WHERE stmt = ? AND src = ? AND passage = ? AND kind = ?", (nq, *at))
                        joined.append([e["src"], e["passage"], e["kind"], have["quote"] or "", nq])
                else:
                    c.execute("INSERT INTO stmt_ev(stmt, src, passage, quote, kind) VALUES(?,?,?,?,?)",
                              (keep["id"], e["src"], e["passage"], e["quote"], e["kind"]))
                    moved_ev.append([e["src"], e["passage"], e["kind"]])
            ex = loads(d["extra"], {}) or {}
            ex["folded_into"] = keep["id"]
            c.execute("UPDATE stmt SET state = '거부', extra = ?, touched = 1 WHERE id = ?", (dumps(ex), d["id"]))
            dd = [x["id"] for x in c.execute("SELECT id FROM doubt WHERE target = ? AND state IN (?, ?)", (f"stmt:{d['id']}", DOUBT_OPEN, DOUBT_LEFT))]
            c.execute(f"UPDATE doubt SET target = ? WHERE id IN ({','.join('?' * len(dd)) or 'NULL'})", (f"stmt:{keep['id']}", *dd))
            out.append({"dup": d["id"], "keep": keep["id"], "ev": moved_ev, **({"인용": joined} if joined else {}), "state": d["state"], "judge": d["judge"] or "",
                        "doubts": dd, "keep_before": kb})
            states.add(d["state"])
            judges.add(d["judge"] or "")
        new_state = "확인" if states == {"확인"} else "초안"
        new_judge = judges.pop() if len(judges) == 1 else ""
        c.execute("UPDATE stmt SET state = ?, judge = ?, touched = 1 WHERE id = ?", (new_state, new_judge, keep["id"]))
    return out


def _unfold(c, folded: list[dict]) -> None:
    for f in reversed(folded or []):
        for src, passage, kind, old, new in f.get("인용", []):
            c.execute("UPDATE stmt_ev SET quote = ? WHERE stmt = ? AND src = ? AND passage = ? AND kind = ? AND quote = ?",
                      (old, f["keep"], src, passage, kind, new))
        for src, passage, kind in f.get("ev", []):
            q = c.execute("SELECT quote FROM stmt_ev WHERE stmt = ? AND src = ? AND passage = ? AND kind = ?",
                          (f["keep"], src, passage, kind)).fetchone()
            if q is None:
                continue
            c.execute("INSERT OR IGNORE INTO stmt_ev(stmt, src, passage, quote, kind) VALUES(?,?,?,?,?)",
                      (f["dup"], src, passage, q["quote"], kind))
            c.execute("DELETE FROM stmt_ev WHERE stmt = ? AND src = ? AND passage = ? AND kind = ?", (f["keep"], src, passage, kind))
        r = c.execute("SELECT extra FROM stmt WHERE id = ?", (f["dup"],)).fetchone()
        ex = (loads(r["extra"], {}) or {}) if r else {}
        ex.pop("folded_into", None)
        c.execute("UPDATE stmt SET state = ?, judge = ?, extra = ?, touched = 1 WHERE id = ?",
                  (f["state"], f["judge"], dumps(ex), f["dup"]))
        kb = f.get("keep_before") or {}
        if kb:
            c.execute("UPDATE stmt SET state = ?, judge = ? WHERE id = ?", (kb["state"], kb["judge"], f["keep"]))
        dd = f.get("doubts") or []
        c.execute(f"UPDATE doubt SET target = ? WHERE id IN ({','.join('?' * len(dd)) or 'NULL'})", (f"stmt:{f['dup']}", *dd))


def _swap_role(c, a: str, b: str) -> list[list]:
    out = []
    for r in c.execute("SELECT id, extra FROM stmt WHERE extra LIKE ? ORDER BY id", (f"%{a}%",)).fetchall():
        ex, hit = loads(r["extra"], {}) or {}, False
        for f in ("status", "role"):
            old = ex.get(f)
            xs = [x.strip() for x in old.split(";")] if isinstance(old, str) else []
            if a in xs:
                ex[f] = ";".join(dict.fromkeys(b if x == a else x for x in xs))
                out.append([r["id"], f, old, ex[f]])
                hit = True
        if hit:
            c.execute("UPDATE stmt SET extra = ?, touched = 1 WHERE id = ?", (dumps(ex), r["id"]))
    return out


def _drop_self(c, b: str, moved_s: list[int], moved_o: list[int]) -> list[list]:
    out = []
    for sid in sorted(set(moved_s) ^ set(moved_o)):
        r = c.execute("SELECT s, o, state, extra FROM stmt WHERE id = ?", (sid,)).fetchone()
        if r["s"] == r["o"] == b and r["state"] != "거부":
            ex = loads(r["extra"], {}) or {}
            ex[SELF] = 1
            c.execute("UPDATE stmt SET state = '거부', extra = ?, touched = 1 WHERE id = ?", (dumps(ex), sid))
            out.append([sid, r["state"]])
    return out


def merge(st: Store, a: str, b: str, by: str, memo: str = "", auto: str = "") -> dict:
    if a == b:
        raise ActError("같은 노드에는 합칠 수 없습니다. 다른 노드를 고르세요")
    with st.tx() as c:
        ra = c.execute("SELECT * FROM node WHERE id = ?", (a,)).fetchone()
        rb = c.execute("SELECT * FROM node WHERE id = ?", (b,)).fetchone()
        if ra is None:
            raise ActError("노드가 없습니다")
        if ra["state"] in ("합쳐짐", "버림"):
            raise ActError(f"{a}는 이미 {'합쳐진' if ra['state'] == '합쳐짐' else '버린'} 노드라 다른 노드에 합칠 수 없습니다"
                           + (f"(대신하는 노드: {ra['replaced_by']})" if ra["replaced_by"] else ""))
        if rb is None:
            raise ActError(f"{b}라는 노드가 없습니다. 노드 목록에서 이름 곁의 번호를 확인해 주세요")
        if rb["state"] == "합쳐짐" and rb["replaced_by"]:
            raise ActError(f"{b}는 이미 {rb['replaced_by']}에 합쳐졌습니다. {rb['replaced_by']}에 합쳐 주세요")
        if rb["state"] in ("합쳐짐", "버림"):
            raise ActError("합칠 곳이 이미 합쳐졌거나 버린 노드입니다")
        pre = {str(r[0]): r[1] for r in c.execute("SELECT id, state FROM stmt WHERE s = ? OR o = ?", (a, a)).fetchall()}
        moved_s = [r[0] for r in c.execute("SELECT id FROM stmt WHERE s = ?", (a,)).fetchall()]
        moved_o = [r[0] for r in c.execute("SELECT id FROM stmt WHERE o = ?", (a,)).fetchall()]
        moved_m = [r[0] for r in c.execute("SELECT id FROM mention WHERE node = ?", (a,)).fetchall()]
        c.execute("UPDATE stmt SET s = ?, touched = 1 WHERE s = ?", (b, a))
        c.execute("UPDATE stmt SET o = ?, touched = 1 WHERE o = ?", (b, a))
        c.execute("UPDATE mention SET node = ? WHERE node = ?", (b, a))
        roles = _swap_role(c, a, b)
        alt, alt_new = loads(rb["alt"], []) or [], []
        for x in [ra["name"]] + (loads(ra["alt"], []) or []):
            if x and x not in alt and x != rb["name"]:
                alt.append(x)
                alt_new.append(x)
        ex_b = loads(rb["extra"], {}) or {}
        orig_new = [o for o in (loads(ra["extra"], {}) or {}).get("orig") or [] if o not in (ex_b.get("orig") or [])]
        ex_b["orig"] = (ex_b.get("orig") or []) + orig_new
        c.execute("UPDATE node SET alt = ?, extra = ?, touched = 1 WHERE id = ?", (dumps(alt), dumps(ex_b), b))
        c.execute("UPDATE node SET state = '합쳐짐', replaced_by = ?, touched = 1 WHERE id = ?", (b, a))
        doubts = [r[0] for r in c.execute("SELECT id FROM doubt WHERE target = ? AND state IN (?, ?) ORDER BY id", (f"node:{a}", DOUBT_OPEN, DOUBT_LEFT)).fetchall()]
        c.execute("UPDATE doubt SET target = ? WHERE target = ? AND state IN (?, ?)", (f"node:{b}", f"node:{a}", DOUBT_OPEN, DOUBT_LEFT))
        selfs = _drop_self(c, b, moved_s, moved_o)
        folded = _fold_dups(c, b, set(moved_s) | set(moved_o))
        moved = {"s": moved_s, "o": moved_o, "m": moved_m, "a_state": ra["state"], "b_alt": loads(rb["alt"], []) or [],
                 "folded": folded, "앞상태": pre,
                 "더한 이름": alt_new, "더한 원문 이름": orig_new, "의심": doubts, "신분과 역할": roles, "자기 줄": selfs}
        Store.log(c, by, "노드", f"node:{a}", f"합침 → {b}", {"상태": ra["state"]},
                  {"상태": "합쳐짐", "대신": b, "옮김": moved, **({"까닭": auto} if auto else {})}, memo=_clean(memo))
        Store.log(c, by, "노드", f"node:{b}", f"{a}를 합쳐 받음", None, {"받음": a}, memo=_clean(memo))
    return moved


def _nm(c, nid: str) -> str:
    r = c.execute("SELECT name FROM node WHERE id = ?", (nid,)).fetchone()
    return f"{r['name']}({nid})" if r else nid


def _touched_by_merge(info: dict) -> set[int]:
    return ({x for f in info.get("folded") or [] for x in (f["keep"], f["dup"])} | {x[0] for x in info.get("자기 줄") or []}
            | {x[0] for x in info.get("신분과 역할") or []})


def _check_unmerge_order(c, a: str, b: str, merge_id: int, info: dict) -> None:
    rb = c.execute("SELECT state, replaced_by FROM node WHERE id = ?", (b,)).fetchone()
    if rb is not None and rb["state"] == "합쳐짐":
        raise ActError(f"{_nm(c, b)}이(가) 그 뒤 {_nm(c, rb['replaced_by'])}에 합쳐졌습니다. "
                       f"{_nm(c, b)}의 합치기를 먼저 되돌린 뒤 {_nm(c, a)}의 합치기를 되돌립니다")
    mine = set(info.get("s") or []) | set(info.get("o") or []) | _touched_by_merge(info)
    for d in c.execute("SELECT target, after FROM decision WHERE what = ? AND id > ? ORDER BY id DESC", (f"합침 → {b}", merge_id)).fetchall():
        x = (d["target"] or "").partition(":")[2]
        rx = c.execute("SELECT state, replaced_by FROM node WHERE id = ?", (x,)).fetchone()
        if x != a and rx is not None and rx["state"] == "합쳐짐" and rx["replaced_by"] == b \
                and mine & _touched_by_merge((loads(d["after"], {}) or {}).get("옮김") or {}):
            raise ActError(f"{_nm(c, x)}을(를) 나중에 {_nm(c, b)}에 합치면서 {_nm(c, a)}의 줄과 묶거나 고쳤습니다. "
                           f"{_nm(c, x)}의 합치기를 먼저 되돌립니다")


def _take_back(c, a: str, b: str, ra, info: dict) -> None:
    from .batch import sha
    rb = c.execute("SELECT alt, extra FROM node WHERE id = ?", (b,)).fetchone()
    ex_a = loads(ra["extra"], {}) or {}
    rest = c.execute("SELECT name, alt, extra FROM node WHERE state = '합쳐짐' AND replaced_by = ? AND id != ?", (b, a)).fetchall()
    still = {x for r in rest for x in [r["name"], *(loads(r["alt"], []) or [])]}
    still_o = [o for r in rest for o in (loads(r["extra"], {}) or {}).get("orig") or []]
    names = info.get("더한 이름")
    if names is None:
        names = [x for x in [ra["name"], *(loads(ra["alt"], []) or [])] if x not in (info.get("b_alt") or [])]
    alt = [x for x in loads(rb["alt"], []) or [] if x not in names or x in still]
    ex_b = loads(rb["extra"], {}) or {}
    gone = [o for o in info.get("더한 원문 이름") or [] if o not in still_o]
    if gone:
        ex_b["orig"] = [o for o in ex_b.get("orig") or [] if o not in gone]
    c.execute("UPDATE node SET alt = ?, extra = ? WHERE id = ?", (dumps(alt), dumps(ex_b), b))
    ids = info.get("의심")
    if ids is None:
        ids = []
        for r in c.execute("SELECT id, key, text FROM doubt WHERE target = ?", (f"node:{b}",)).fetchall():
            d = c.execute("SELECT after FROM decision WHERE target = ? AND what = '의심 닮' ORDER BY id LIMIT 1", (f"doubt:{r['id']}",)).fetchone()
            if r["key"] == sha(f"node:{a}", r["text"]) or d is not None and (loads(d["after"], {}) or {}).get("대상") == f"node:{a}":
                ids.append(r["id"])
    for did in ids:
        c.execute("UPDATE doubt SET target = ? WHERE id = ? AND target = ?", (f"node:{a}", did, f"node:{b}"))
    for sid, f, old, new in info.get("신분과 역할") or []:
        r = c.execute("SELECT extra FROM stmt WHERE id = ?", (sid,)).fetchone()
        ex = (loads(r["extra"], {}) or {}) if r is not None else {}
        if ex.get(f) == new:
            ex[f] = old
            c.execute("UPDATE stmt SET extra = ?, touched = 1 WHERE id = ?", (dumps(ex), sid))


def unmerge(st: Store, a: str, by: str, memo: str = "", auto: str = "") -> None:
    with st.tx() as c:
        ra = c.execute("SELECT * FROM node WHERE id = ?", (a,)).fetchone()
        if ra is None or ra["state"] != "합쳐짐":
            raise ActError("합쳐진 노드가 아닙니다")
        d = c.execute("SELECT id, after FROM decision WHERE target = ? AND what LIKE '합침 → %' ORDER BY id DESC LIMIT 1",
                      (f"node:{a}",)).fetchone()
        info = (loads(d["after"], {}) or {}).get("옮김") if d else None
        if not info:
            raise ActError("합친 기록을 찾지 못했습니다")
        b = ra["replaced_by"]
        _check_unmerge_order(c, a, b, d["id"], info)
        _unfold(c, info.get("folded"))
        for sid, prev in info.get("자기 줄") or []:
            r = c.execute("SELECT state, extra FROM stmt WHERE id = ?", (sid,)).fetchone()
            ex = (loads(r["extra"], {}) or {}) if r is not None else {}
            if ex.pop(SELF, None):
                c.execute("UPDATE stmt SET state = ?, extra = ?, touched = 1 WHERE id = ?",
                          (prev if r["state"] == "거부" else r["state"], dumps(ex), sid))
        for sid in info.get("s", []):
            c.execute("UPDATE stmt SET s = ? WHERE id = ? AND s = ?", (a, sid, b))
        for sid in info.get("o", []):
            c.execute("UPDATE stmt SET o = ? WHERE id = ? AND o = ?", (a, sid, b))
        for mid in info.get("m", []):
            c.execute("UPDATE mention SET node = ? WHERE id = ? AND node = ?", (a, mid, b))
        _take_back(c, a, b, ra, info)
        c.execute("UPDATE node SET state = ?, replaced_by = NULL, touched = 1 WHERE id = ?", (info.get("a_state") or "정식", a))
        fixed = _split_fix(c, a, b, info, d["id"])
        Store.log(c, by, "노드", f"node:{a}", f"합치기 되돌림({b}에서 나눔)", {"상태": "합쳐짐"}, {"상태": info.get("a_state"), **fixed, **({"까닭": auto} if auto else {})},
                  memo=_clean(memo))


def _split_fix(c, a: str, b: str, info: dict, merge_id: int) -> dict:
    rb = c.execute("SELECT state FROM node WHERE id = ?", (b,)).fetchone()
    if rb is None or rb["state"] != "버림":
        return {}
    pre = info.get("앞상태") or {}
    dd = c.execute("SELECT after FROM decision WHERE target = ? AND id > ? AND after LIKE '%\"거부로\"%' ORDER BY id DESC LIMIT 1",
                   (f"node:{b}", merge_id)).fetchone()
    rej = {str(x[0]): x[1] for x in ((loads(dd["after"], {}) or {}).get("거부로") or [])} if dd else {}
    revived, rejected = [], []
    for sid in dict.fromkeys(list(info.get("s") or []) + list(info.get("o") or [])):
        r = c.execute("SELECT * FROM stmt WHERE id = ?", (sid,)).fetchone()
        if r is None or r["state"] != "거부" or a not in (r["s"], r["o"]) or (loads(r["extra"], {}) or {}).get("folded_into"):
            continue
        if c.execute("SELECT 1 FROM decision WHERE target = ? AND id > ? AND row IS NOT '2차' LIMIT 1", (f"stmt:{sid}", merge_id)).fetchone():
            continue
        if pre:
            new = pre.get(str(sid))
        elif dd is not None:
            new = rej.get(str(sid))
        else:
            other = r["o"] if r["s"] == a else r["s"]
            ro = c.execute("SELECT state FROM node WHERE id = ?", (other,)).fetchone()
            new = None if (c.execute("SELECT 1 FROM decision WHERE target = ? AND row IS NOT '2차'", (f"stmt:{sid}",)).fetchone()
                           or (ro is not None and ro["state"] in ("버림", "합쳐짐"))) else "초안"
        if not new or new == "거부":
            continue
        if _revive(c, sid, a, new):
            revived.append([sid, new])
    for r in c.execute("SELECT id, state FROM stmt WHERE (s = ? OR o = ?) AND state != '거부' ORDER BY id", (b, b)).fetchall():
        c.execute("UPDATE stmt SET state = '거부', touched = 1 WHERE id = ?", (r["id"],))
        rejected.append([r["id"], r["state"]])
    return {k: v for k, v in (("되살림", revived), ("남은 쪽 거부", rejected)) if v}


def repair_split(st: Store, a: str, by: str, memo: str = "") -> dict:
    with st.tx() as c:
        ra = c.execute("SELECT state FROM node WHERE id = ?", (a,)).fetchone()
        if ra is None or ra["state"] == "합쳐짐":
            raise ActError("나눈 노드가 아닙니다")
        d = c.execute("SELECT id, after FROM decision WHERE target = ? AND what LIKE '합침 → %' ORDER BY id DESC LIMIT 1",
                      (f"node:{a}",)).fetchone()
        if d is None or c.execute("SELECT 1 FROM decision WHERE target = ? AND id > ? AND what LIKE '합치기 되돌림%'",
                                  (f"node:{a}", d["id"])).fetchone() is None:
            raise ActError("합치고 나눈 기록이 없습니다")
        after = loads(d["after"], {}) or {}
        fixed = _split_fix(c, a, after.get("대신") or "", after.get("옮김") or {}, d["id"])
        if fixed:
            Store.log(c, by, "노드", f"node:{a}", f"나누기 바로잡음({after.get('대신')}를 버린 뒤 나눔)", None, fixed,
                      memo=_clean(memo))
    return fixed


def _digest(rows) -> str:
    import hashlib
    import json
    return hashlib.sha256(json.dumps([list(r) for r in rows], ensure_ascii=False, default=str).encode()).hexdigest()[:16]


def _whole_ev(q, ev: list) -> list:
    if not ev:
        return ev
    from .parts import parents
    par = parents(q)
    if not par or not any(r[1] in par for r in ev):
        return ev
    out = [(r[0], par.get(r[1], r[1]), r[2], r[3], r[4]) for r in ev]
    return sorted(out, key=lambda t: tuple((x is not None, x) for x in t))


def _roles(q, owner: str) -> list:
    out = []
    for r in q("SELECT id, extra FROM stmt WHERE owner = ? AND (extra LIKE '%\"status\"%' OR extra LIKE '%\"role\"%') ORDER BY id", owner):
        ex = loads(r[1], {}) or {}
        if ex.get("status") or ex.get("role"):
            out.append((r[0], str(ex.get("status") or ""), str(ex.get("role") or "")))
    return [("roles",), *out] if out else []


def exemplar_digest(q, xid: str) -> str:
    rows = q("SELECT id, s, rel, o, layer, state = '거부' FROM stmt WHERE owner = ? ORDER BY id", xid)
    ev = q("SELECT e.stmt, e.src, e.passage, e.quote, e.kind FROM stmt_ev e JOIN stmt s ON s.id = e.stmt "
           "WHERE s.owner = ? ORDER BY 1, 2, 3, 4, 5", xid)
    return _digest(list(rows) + [("ev",)] + list(_whole_ev(q, list(ev))) + _roles(q, xid))


def scene_digest(q, sid: str) -> str:
    from .weave import digest_tail
    sc = q("SELECT code, missing, missing_state, desc_source FROM scene WHERE id = ?", sid)
    code = sc[0][0] if sc else ""
    rows = q("SELECT id, s, rel, o, layer, state = '거부', judge, broader FROM stmt WHERE owner = ? ORDER BY id", code)
    ev = _whole_ev(q, list(q("SELECT e.stmt, e.src, e.passage, e.quote, e.kind FROM stmt_ev e JOIN stmt s ON s.id = e.stmt "
                             "WHERE s.owner = ? ORDER BY 1, 2, 3, 4, 5", code)))
    cells = q("SELECT cell, state, why, searched FROM cell WHERE scene = ? ORDER BY cell", sid)
    xr = q("SELECT extra FROM scene WHERE id = ?", sid)
    mev = ((loads(xr[0][0], {}) or {}).get("missing_ev") or {}) if xr else {}
    tail = ([("missing_ev",)] + [(k, v.get("src"), v.get("quote")) for k, v in sorted(mev.items())]) if mev else []
    return _digest(list(sc) + [("rows",)] + list(rows) + [("ev",)] + list(ev) + [("cells",)] + list(cells) + tail + _roles(q, code) + (digest_tail(q, xr[0][0]) if xr else []))


def first_check(extra, digest: str) -> dict | None:
    c1 = (loads(extra, {}) or {}).get("check1") if not isinstance(extra, dict) else extra.get("check1")
    return c1 if c1 and c1.get("digest") == digest else None


def _double_check(c, tab: str, oid: str, ok: bool, by: str, reason: str, digest: str, row: str, noun: str) -> str:
    from .common import now
    r = c.execute(f"SELECT approval, extra FROM {tab} WHERE id = ?", (oid,)).fetchone()
    if r is None:
        raise ActError(f"{noun}이 없습니다")
    ex = loads(r["extra"], {}) or {}
    c1 = first_check(ex, digest)
    before = {"승인": r["approval"], "첫 확인": (c1 or {}).get("by", "")}
    if not ok:
        new, res = golden.NO, "거부"
        ex.pop("check1", None)
        ex.pop("checks", None)
    elif r["approval"] == golden.OK:
        raise ActError(f"이미 승인된 {noun}입니다")
    elif c1 is None:
        new, res = "승인 대기", "첫 확인"
        ex["check1"] = {"by": by, "at": now(), "digest": digest}
    elif c1.get("by") == by:
        raise ActError("첫 확인을 한 사람은 두 번째 확인을 할 수 없습니다. 다른 사람이 한 번 더 확인해야 승인됩니다(더블체크)")
    else:
        new, res = golden.OK, "승인"
        ex.pop("check1", None)
        ex["checks"] = [{"by": c1.get("by"), "at": c1.get("at")}, {"by": by, "at": now()}]
    c.execute(f"UPDATE {tab} SET approval = ?, extra = ?, touched = 1 WHERE id = ?", (new, dumps(ex), oid))
    what = {"첫 확인": f"{noun} 첫 확인(1/2)", "거부": f"{noun} 거부",
            "승인": f"{noun} 승인(두 번째 확인 2/2, 첫 확인 {(c1 or {}).get('by', '')})"}[res]
    Store.log(c, by, row, f"{tab}:{oid}", what, before, {"승인": new, "첫 확인": (ex.get("check1") or {}).get("by", "")},
              memo=_clean(reason))
    return res


def exemplar_blocks(st: Store, xid: str) -> list[str]:
    out = []
    n_left = st.val("SELECT COUNT(*) FROM stmt WHERE owner = ? AND state = '초안'", xid, default=0) or 0
    if n_left:
        out.append(f"맞음이나 틀림을 누르지 않은 줄 {n_left}개")
    ids = {r["id"] for r in st.q("SELECT id FROM stmt WHERE owner = ? AND state != '거부'", xid)}
    n_cl = sum(1 for r in CLASH.raised(st) if r["a"] in ids) + sum(1 for a, b in CLASH.candidates(st) if a in ids or b in ids)
    if n_cl:
        out.append(f"어긋남이 열린 줄 {n_cl}건(할 일의 '{CRIT.name('D2')}'에서 먼저 정함)")
    return out


def approve_exemplar(st: Store, xid: str, ok: bool, by: str, reason: str = "") -> str:
    if not ok and not _clean(reason):
        raise ActError("거부에는 사유를 적어 주세요")
    if ok:
        bl = exemplar_blocks(st, xid)
        if bl:
            raise ActError("아직 승인할 수 없습니다: " + " / ".join(bl))
    with st.tx() as c:
        dg = exemplar_digest(lambda sql, *a: c.execute(sql, a).fetchall(), xid)
        return _double_check(c, "exemplar", xid, ok, by, reason, dg, "B4", "사료 기준")


def _reopen(c, tab: str, oid: str, by: str, memo: str = "", why: str = "") -> bool:
    row, noun = ("B4", "사료 기준") if tab == "exemplar" else ("E1", "씬")
    r = c.execute(f"SELECT approval, extra FROM {tab} WHERE id = ?", (oid,)).fetchone()
    if r is None:
        return False
    ex = loads(r["extra"], {}) or {}
    if r["approval"] != golden.OK and not ex.get("check1"):
        return False
    c1 = ex.pop("check1", None)
    ex.pop("checks", None)
    new = "승인 대기" if r["approval"] == golden.OK else r["approval"]
    c.execute(f"UPDATE {tab} SET approval = ?, extra = ? WHERE id = ?", (new, dumps(ex), oid))
    Store.log(c, by, row, f"{tab}:{oid}", f"{noun} 승인 대기로({why or '승인이나 첫 확인 뒤 ' + ('진술' if tab == 'exemplar' else '내용') + '이 바뀜'})",
              {"승인": r["approval"], "첫 확인": (c1 or {}).get("by", "")}, {"승인": new, "첫 확인": ""}, memo=memo)
    return True


def touch_exemplar_of(st: Store, sid: int, by: str) -> bool:
    with st.tx() as c:
        r = c.execute("SELECT e.id FROM stmt s JOIN exemplar e ON e.id = s.owner WHERE s.id = ?", (sid,)).fetchone()
        return bool(r) and _reopen(c, "exemplar", r["id"], by, f"stmt:{sid}")


def approved_digests(q) -> dict[str, str]:
    out = {f"exemplar:{r[0]}": exemplar_digest(q, r[0]) for r in q("SELECT id FROM exemplar WHERE approval = ?", golden.OK)}
    out.update({f"scene:{r[0]}": scene_digest(q, r[0]) for r in q("SELECT id FROM scene WHERE approval = ?", golden.OK)})
    return out


def reopen_changed(c, before: dict[str, str], by: str, memo: str = "") -> list[str]:
    q = lambda sql, *a: c.execute(sql, a).fetchall()
    out = []
    for k, dg in before.items():
        tab, oid = k.split(":", 1)
        now_dg = exemplar_digest(q, oid) if tab == "exemplar" else scene_digest(q, oid)
        if now_dg != dg and _reopen(c, tab, oid, by, memo):
            out.append(k)
    return out


def reopen_if_changed(st: Store, before: dict[str, str], by: str, memo: str = "") -> list[str]:
    if not before or approved_digests(st.q) == before:
        return []
    with st.tx() as c:
        return reopen_changed(c, before, by, memo)


class Approved:

    def __init__(self, st: Store):
        self.st, self.dg, self.blocks = st, approved_digests(st.q), {}
        if self.dg:
            from . import second, view
            self.blocks = second._blocks(st, view.build(st))

    def settle(self, c, by: str, memo: str = "") -> dict[str, str]:
        st = self.st
        if not self.dg or not st.dirty():
            return {}
        from . import second, view
        out = {k: "내용" for k in reopen_changed(c, self.dg, by, memo)}

        def live(tab: str) -> list[str]:
            return [k for k in self.dg if k.startswith(tab + ":") and c.execute(
                f"SELECT approval FROM {tab} WHERE id = ?", (k.split(":", 1)[1],)).fetchone()["approval"] == golden.OK]

        def broke(k: str, now_: list[str]) -> None:
            new = [second._names(st, x) for x in second._worse(now_, self.blocks.get(k) or [])]
            tab, oid = k.split(":", 1)
            if new and _reopen(c, tab, oid, by, memo, "승인 조건이 깨짐: " + ", ".join(new)):
                out[k] = ", ".join(new)
        for k in live("exemplar"):
            broke(k, exemplar_blocks(st, k.split(":", 1)[1]))
        ok_x = set(live("exemplar"))
        gone = {k.split(":", 1)[1] for k in self.dg if k.startswith("exemplar:") and k not in ok_x}
        for s in c.execute("SELECT id, exemplar FROM scene ORDER BY id").fetchall() if gone else []:
            xs = sorted(gone & set(loads(s["exemplar"], []) or []))
            if xs and _reopen(c, "scene", s["id"], by, memo, f"사료 기준 {', '.join(xs)}이 승인에서 벗어남"):
                out[f"scene:{s['id']}"] = "사료 기준"
        if live("scene"):
            now_ = second._blocks(st, view._build(st))
            for k in live("scene"):
                broke(k, now_.get(k) or [])
        return out


def approve_scene(st: Store, sid: str, ok: bool, by: str, unmet: list[str], reason: str = "") -> str:
    if ok and unmet:
        raise ActError("받아들임 조건을 채우지 못했습니다: " + " / ".join(unmet))
    if not ok and not _clean(reason):
        raise ActError("거부에는 사유를 적어 주세요")
    with st.tx() as c:
        dg = scene_digest(lambda sql, *a: c.execute(sql, a).fetchall(), sid)
        return _double_check(c, "scene", sid, ok, by, reason, dg, "E1", "씬")


CELL_FILLED = "진술과 근거로 이미 채워져 있어 닫음이나 해당 없음을 골라도 듣지 않습니다"


def cell_filled(rep: dict, cell: str) -> bool:
    return ((rep.get("칸_자세히") or {}).get(cell) or {}).get("상태") in ("있음", "추정")


def set_cell(st: Store, sid: str, cell: str, state: str, by: str, why: str = "", searched: str = "", memo: str = "") -> None:
    if cell not in golden.CELLS:
        raise ActError(f"모르는 칸: {cell}")
    if state and state not in golden.HUMAN_STATES:
        raise ActError(f"모르는 값: {state}")
    if state == "닫음" and not _clean(searched):
        raise ActError("닫음은 찾아본 범위를 적어야 합니다")
    if state == "해당 없음" and not _clean(why):
        raise ActError("해당 없음에는 까닭을 적어 주세요")
    if state:
        from . import view
        rep = view._build(st)["report"]["scenes"].get(sid) or {}
        if cell_filled(rep, cell):
            raise ActError(f"{cell} 칸은 {CELL_FILLED}")
    with st.tx() as c:
        r = c.execute("SELECT * FROM cell WHERE scene = ? AND cell = ?", (sid, cell)).fetchone()
        before = row_dict(r) if r else None
        if r is None:
            c.execute("INSERT INTO cell(scene, cell, state, why, searched, by, touched) VALUES(?,?,?,?,?,?,1)",
                      (sid, cell, state, _clean(why), _clean(searched), by))
        else:
            c.execute("UPDATE cell SET state = ?, why = ?, searched = ?, by = ?, touched = 1 WHERE scene = ? AND cell = ?",
                      (state, _clean(why), _clean(searched), by, sid, cell))
        Store.log(c, by, "장면칸", f"cell:{sid}/{cell}", f"{cell} 칸: {state or '지움'}",
                  {k: before[k] for k in ("state", "why", "searched")} if before else None,
                  {"state": state, "why": _clean(why), "searched": _clean(searched)}, memo=_clean(memo))


MISS_CHOICE = {"miss": "누락 맞음", "desc": "아님: 묘사에 있음", "none": "아님: 근거 없음 또는 이 씬 밖"}
DESC_DOUBT = "묘사 글에 있으나 요소 없음: "


def ev_kind(src: str) -> str:
    if re.match(r"https?://", src or ""):
        from .sources import is_aks_key, key_of_url
        return "근거" if is_aks_key(key_of_url(src) or "") else "참고"
    return "근거"


def _out_host(src: str) -> str:
    return re.sub(r"^https?://([^/?#]+).*$", r"\1", src)


def miss_ev(st: Store, src: str, quote: str, where: str = "") -> dict | None:
    import re

    from . import textnorm as TN
    src, q = _clean(src, 500), _clean(quote, 300)
    if not src and not q:
        return None
    if not src:
        raise ActError(f"{where}구절을 찾은 곳(웹 주소나 이 사이트의 면)을 함께 적습니다")
    if not q:
        raise ActError(f"{where}찾은 곳의 구절(원문 글자)을 함께 적습니다")
    if re.fullmatch(r"https?://\S+", src):
        return {"src": src, "quote": q}
    row = st.one("SELECT text FROM passage WHERE id = ?", src)
    if row is None:
        raise ActError(f"{where}찾은 곳은 http로 시작하는 웹 주소나 이 사이트의 면(예: K00000_007_001:2b)입니다: {src}")
    parts = [TN.key(x) for x in re.split(r"…|\.\.\.", q) if TN.key(x)]
    flat = TN.flat(row["text"] or "")[0]
    if not parts or not all(x in flat for x in parts):
        raise ActError(f"{where}그 면에 이 구절이 없습니다: {src} 「{q}」")
    return {"src": src, "quote": q}


def set_missing(st: Store, sid: str, missing: list[str], by: str, memo: str = "",
                judged: list | None = None, added: list[dict] | None = None) -> list[int]:
    from .batch import sha
    from .common import now
    rows = []
    for k, x in enumerate(judged or []):
        d = x if isinstance(x, dict) else {"text": x[0], "choice": x[1]}
        t = _clean(d.get("text", ""), 300)
        if not t:
            raise ActError(f"{k + 1}번 후보의 이름이 비었습니다. 누락이 아니면 이름을 두고 아님을 고릅니다")
        ch = d.get("choice", "")
        if ch not in MISS_CHOICE:
            raise ActError("고르지 않은 후보가 있습니다. 후보마다 누락 맞음이나 아님을 고릅니다")
        ev = miss_ev(st, d.get("src", ""), d.get("quote", ""), f"{k + 1}번 후보: ")
        if ch == "miss" and d.get("need") and not ev:
            raise ActError(f"{k + 1}번 후보는 이 사이트에 근거가 없습니다. 찾은 곳의 주소와 구절을 적어야 누락 맞음으로 고를 수 있습니다")
        if ch == "miss" and d.get("need") and ev_kind(ev["src"]) != "근거":
            raise ActError(f"{k + 1}번 후보: 찾은 곳({_out_host(ev['src'])})이 AKS 밖이라 참고로만 걸립니다. 이 사이트에 근거가 없는 후보는 "
                           "AKS 자료(이 사이트의 면이나 AKS DB의 주소)를 찾아야 누락 맞음으로 고를 수 있습니다")
        rows.append((t, ch, ev, _clean(d.get("orig", ""), 600)))
    adds = []
    for j, x in enumerate(added or []):
        t = _clean(x.get("text", ""), 300)
        ev = miss_ev(st, x.get("src", ""), x.get("quote", ""), f"더할 누락 {j + 1}: ")
        if ev and not t:
            raise ActError(f"더할 누락 {j + 1}: 이름을 적습니다")
        if t and not ev:
            raise ActError(f"더할 누락 {j + 1}: 찾은 곳의 주소와 구절을 함께 적습니다")
        if t and ev_kind(ev["src"]) != "근거":
            raise ActError(f"더할 누락 {j + 1}: 찾은 곳({_out_host(ev['src'])})이 AKS 밖이라 참고로만 걸립니다. "
                           "더할 누락에는 AKS 자료(이 사이트의 면이나 AKS DB의 주소)가 있어야 합니다")
        if t:
            adds.append((t, ev))
    m = list(dict.fromkeys([t for t, ch, _, _ in rows if ch == "miss"] + [t for t, _ in adds]
                           + [_clean(x, 300) for x in missing if _clean(x, 300)]))
    evs = {t: ev for t, ch, ev, _ in rows if ch == "miss" and ev}
    evs.update({t: ev for t, ev in adds})
    no = [{"글": t, "까닭": MISS_CHOICE[ch], **({"근거": ev} if ev else {})} for t, ch, ev, _ in rows if ch != "miss"]
    origs = {t: o for t, _, _, o in rows if o and o != t}
    new_doubts = []
    with st.tx() as c:
        r = c.execute("SELECT missing, missing_state, extra FROM scene WHERE id = ?", (sid,)).fetchone()
        if r is None:
            raise ActError("씬이 없습니다")
        ex = loads(r["extra"], {}) or {}
        if "엮음" in ex:
            raise ActError("진술을 엮은 씬의 누락은 기계가 센 후보마다 고릅니다(그 씬의 누락 요소 화면)")
        was_desc = {x.get("글") for x in (ex.pop("missing_back", None) or {}).get("아님", []) if x.get("까닭") == MISS_CHOICE["desc"]}
        old = ex.get("missing_ev") or {}
        mev = {t: (old[t] if t in old and (old[t].get("src"), old[t].get("quote")) == (ev["src"], ev["quote"])
                   else {**ev, "by": by, "at": now()}) for t, ev in evs.items() if t in m}
        for k_, v_ in (("missing_ev", mev), ("missing_orig", origs)):
            if v_:
                ex[k_] = v_
            else:
                ex.pop(k_, None)
        c.execute("UPDATE scene SET missing = ?, missing_state = '확인', touched = 1, extra = ? WHERE id = ?", (dumps(m), dumps(ex), sid))
        Store.log(c, by, "D4", f"scene:{sid}", "누락 확인", {"누락": loads(r["missing"], []), "근거": old},
                  {"누락": m, **({"근거": {t: {"src": v["src"], "quote": v["quote"]} for t, v in mev.items()}} if mev else {}),
                   **({"아님": no} if no else {})}, memo=_clean(memo))
        for x in no:
            if x["까닭"] != MISS_CHOICE["desc"]:
                continue
            t = _clean(DESC_DOUBT + x["글"])
            if c.execute("SELECT 1 FROM doubt WHERE target = ? AND text = ? AND (state IN (?, ?) OR ?)",
                         (f"scene:{sid}", t, DOUBT_OPEN, DOUBT_LEFT, x["글"] in was_desc)).fetchone():
                continue
            did = Store.new_id(c, "doubt")
            c.execute("INSERT INTO doubt(id, key, target, text, by, at) VALUES(?,?,?,?,?,?)",
                      (did, "human:" + sha(f"scene:{sid}", t, by, now(), did), f"scene:{sid}", t, by, now()))
            Store.log(c, by, "의심", f"doubt:{did}", "의심 닮", None, {"대상": f"scene:{sid}", "글": t})
            new_doubts.append(did)
    return new_doubts


def add_doubt(st: Store, target: str, text: str, by: str) -> int:
    t = _clean(text)
    if not t:
        raise ActError("의심의 글이 비었습니다")
    from .batch import sha
    from .common import now
    with st.tx() as c:
        old = c.execute("SELECT id FROM doubt WHERE target = ? AND text = ? AND state = '열림'", (target, t)).fetchone()
        if old is not None:
            return old["id"]
        did = Store.new_id(c, "doubt")
        c.execute("INSERT INTO doubt(id, key, target, text, by, at) VALUES(?,?,?,?,?,?)",
                  (did, "human:" + sha(target, t, by, now(), did), target, t, by, now()))
        Store.log(c, by, "의심", f"doubt:{did}", "의심 닮", None, {"대상": target, "글": t})
    return did


def _not_second(r) -> None:
    if (r["key"] or "").startswith(SECOND_KEY):
        raise ActError("2차 판정에서 남긴 것이라 여기서 바꾸지 않습니다. 2차 판정 화면에서 되돌리거나 다시 판정합니다")


def resolve_doubt(st: Store, did: int, answer: str, by: str) -> None:
    a = _clean(answer)
    if not a:
        raise ActError("어떻게 풀었는지 적어 주세요")
    with st.tx() as c:
        r = c.execute("SELECT * FROM doubt WHERE id = ?", (did,)).fetchone()
        if r is None:
            raise ActError("의심이 없습니다")
        _not_second(r)
        if r["state"] == "풂" and (r["answer"] or "").startswith(("합침: ", "따로 둠: ")):
            raise ActError("이미 " + ("합쳐서" if r["answer"].startswith("합침") else "따로 두는 것으로") + " 푼 의심이라 답을 바꾸지 않습니다. "
                           "이 의심의 '되돌리기'로 다시 연 뒤 정합니다")
        c.execute("UPDATE doubt SET state = '풂', answer = ?, answered_by = ? WHERE id = ?", (a, by, did))
        Store.log(c, by, "의심", f"doubt:{did}", "의심 풂", {"상태": r["state"], **({"답": r["answer"]} if r["answer"] else {})},
                  {"상태": "풂", "답": a})


def leave_doubt(st: Store, did: int, why: str, by: str) -> None:
    w = _clean(why)
    if not w:
        raise ActError("전문가 검수로 남기는 까닭을 꼭 적어 주세요")
    with st.tx() as c:
        r = c.execute("SELECT * FROM doubt WHERE id = ?", (did,)).fetchone()
        if r is None:
            raise ActError("의심이 없습니다")
        _not_second(r)
        if r["state"] == DOUBT_DONE and (r["answer"] or "").startswith(("합침: ", "따로 둠: ")):
            raise ActError("이미 " + ("합쳐서" if r["answer"].startswith("합침") else "따로 두는 것으로") + " 푼 의심입니다. "
                           "이 의심의 '되돌리기'로 다시 연 뒤 전문가 검수로 남깁니다")
        ids = doubt_node_ids(lambda sql, *a: c.execute(sql, a).fetchall(), r["target"], r["text"])
        c.execute("UPDATE doubt SET state = ?, answer = ?, answered_by = ? WHERE id = ?", (DOUBT_LEFT, w, by, did))
        Store.log(c, by, "의심", f"doubt:{did}", DOUBT_LEFT, {"상태": r["state"], **({"답": r["answer"]} if r["answer"] else {})},
                  {"상태": DOUBT_LEFT, "답": w, **({"노드": ids} if len(ids) >= 2 else {})})


def expert_marks(q) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for d in q("SELECT * FROM doubt WHERE state = ? ORDER BY id", DOUBT_LEFT):
        ts = [d["target"] or ""]
        for cur in ts:
            k, _, t = cur.partition(":")
            to: list[str] = []
            if k == "node":
                to = [f"node:{r[0]}" for r in q("SELECT replaced_by FROM node WHERE id = ? AND state = '합쳐짐'", t) if r[0]]
            elif k == "stmt" and t.isdigit():
                r = q("SELECT extra FROM stmt WHERE id = ? AND state = '거부'", int(t))
                f = (loads(r[0][0], {}) or {}).get("folded_into") if r else None
                to = [f"stmt:{f}"] if f else []
            elif k == "cell":
                to = ["scene:" + t.partition("/")[0]]
            elif k == "clash" and t.isdigit():
                to = [f"stmt:{x}" for r in q("SELECT a, b FROM clash WHERE id = ?", int(t)) for x in r if x]
            ts += [x for x in dict.fromkeys(to) if x not in ts]
        for t in ts:
            out.setdefault(t, []).append({"id": d["id"], "text": d["text"] or "", "why": d["answer"] or "", "by": d["answered_by"] or "",
                                          "target": d["target"] or "", "second": (d["key"] or "").startswith(SECOND_KEY)})
    return out


def expert_whys(marks: dict[str, list[dict]], *targets: str) -> list[str]:
    got = {m["id"]: m["why"] for t in targets for m in marks.get(t, [])}
    return list(dict.fromkeys(got[k] for k in sorted(got) if got[k]))


def resolve_by_merge(st: Store, did: int, keep: str, others: list[str], by: str, memo: str = "") -> list[dict]:
    others = [x for x in dict.fromkeys(others) if x and x != keep]
    if not others:
        raise ActError("합칠 노드를 하나 이상 고르세요(남길 노드는 빼고)")
    with st.atomic():
        d = st.one("SELECT * FROM doubt WHERE id = ?", did)
        if d is None or d["state"] != "열림":
            raise ActError("열린 의심이 아닙니다")
        for nid in [keep] + others:
            r = st.one("SELECT state FROM node WHERE id = ?", nid)
            if r is None:
                raise ActError(f"노드가 없습니다: {nid}")
            if r["state"] in ("합쳐짐", "버림"):
                raise ActError(f"이미 합쳐졌거나 버린 노드입니다: {nid}")
        moved = [merge(st, nid, keep, by, memo, "" if _clean(memo) else f"의심 {did}에서 합침") for nid in others]
        resolve_doubt(st, did, f"합침: {', '.join(others)} → {keep}" + (f". {_clean(memo)}" if _clean(memo) else ""), by)
    return moved


def resolve_apart(st: Store, did: int, ids: list[str], by: str, memo: str) -> None:
    if not _clean(memo):
        raise ActError("따로 두는 까닭을 적어 주세요")
    d = st.one("SELECT * FROM doubt WHERE id = ?", did)
    if d is None or d["state"] != "열림":
        raise ActError("열린 의심이 아닙니다")
    resolve_doubt(st, did, f"따로 둠: {', '.join(ids)}. {_clean(memo)}", by)


def set_rights(st: Store, db: str, rights: str, by: str, memo: str = "") -> None:
    if rights not in ("수집", "링크만", "제외"):
        raise ActError(f"모르는 이용 조건: {rights}")
    from .common import now
    with st.tx() as c:
        r = c.execute("SELECT rights FROM dbinfo WHERE db = ?", (db,)).fetchone()
        if r is None:
            raise ActError("근거목록에 없는 DB입니다")
        if rights == "제외" and r["rights"] != "제외":
            n, alone = impact(st, db)
            if n and not _clean(memo):
                raise ActError(f"제외하면 이 DB를 근거로 쓴 진술 {n}개에서 근거가 빠지고, {alone}개는 근거가 하나도 남지 않습니다. "
                               "그래도 제외하려면 까닭을 적어 주세요")
        c.execute("UPDATE dbinfo SET rights = ?, by = ?, at = ? WHERE db = ?", (rights, by, now(), db))
        Store.log(c, by, "A1", f"db:{db}", f"이용 조건 {rights}", {"이용 조건": r["rights"]}, {"이용 조건": rights},
                  memo=_clean(memo))


SOURCE_LEVELS = ("원자료", "2차 자료")


def _real_date(pr: str) -> None:
    import calendar

    from . import edtf
    for m in RE_MONTH_DAY.finditer(pr):
        y, mo, d = int(m.group(1)), int(m.group(2)), m.group(3)
        if not 1 <= mo <= 12 or (d is not None and not 1 <= int(d) <= calendar.monthrange(y if y > 0 else 4, mo)[1]):
            raise ActError(f"없는 날짜입니다: {m.group(0)}")
    def ymd(d: str, m_: int, d_: int) -> tuple[int, int, int]:
        m = re.match(r"(-?[0-9]{4})(?:-([0-9]{2})(?:-([0-9]{2}))?)?", d)
        return int(m.group(1)), int(m.group(2) or m_), int(m.group(3) or d_)
    r = edtf.RE_RANGE.match(pr) or edtf.RE_ONEOF.match(pr)
    if r and ymd(r.group(1), 1, 1) > ymd(r.group(2), 12, 31):
        raise ActError(f"앞뒤가 바뀐 사이입니다: {pr}. 이른 해를 앞에 적습니다")


def _period(period: str) -> str:
    from . import edtf
    pr = edtf.normalize((period or "").strip())
    if pr and not edtf.valid(pr):
        raise ActError("시기를 읽지 못했습니다. 서기로 1801, 1801-03-17, 1801/1850, 1801?, [1801,1802], [..1801] 가운데 한 꼴로 적거나, 모르면 비웁니다")
    _real_date(pr)
    return pr


def _scope(level: str, scope: str | None) -> str | None:
    return ""


def check_source(st: Store, key: str, level: str, period: str, by: str, memo: str = "", orig_date: str | None = None,
                 scope: str | None = None) -> None:
    from .common import now
    from .parts import ORIG, parent_of
    from .sources import SCOPE, scope_of
    if level not in SOURCE_LEVELS:
        raise ActError(f"모르는 자료 종류: {level}")
    pr = _period(period)
    sc = _scope(level, scope)
    m = _clean(memo)
    with st.tx() as c:
        r = c.execute("SELECT level, period, extra FROM source WHERE key = ?", (key,)).fetchone()
        if r is None:
            raise ActError("근거목록에 없는 키입니다")
        ex = loads(r["extra"], {}) or {}
        sc0 = scope_of(r["level"] or "", ex)
        if sc is None:
            sc = (ex.get("사람") or {}).get(SCOPE) or ""
        mach = ex.setdefault("기계", {"자료_종류": r["level"] or "", "시기": r["period"] or ""})
        if parent_of(ex):
            mach.setdefault(ORIG, ex.get(ORIG, ""))
        ex["사람"] = {"자료_종류": level, **({SCOPE: sc} if sc else {}), "시기": pr, "by": by, "at": now(), **({"memo": m} if m else {})}
        od0 = ex.get(ORIG, "")
        od = _clean(orig_date, 200) if orig_date is not None and parent_of(ex) else od0
        if parent_of(ex):
            ex[ORIG] = od
        c.execute("UPDATE source SET level = ?, period = ?, extra = ? WHERE key = ?", (level, pr, dumps(ex), key))
        same = lambda a, b: "그대로 " if (a or "") == (b or "") else ""
        Store.log(c, by, "A2", f"source:{key}", f"자료 종류 {same(r['level'], level)}{level}"
                  + (f", 종류 덧붙임 {same(sc0, sc)}{sc}" if sc else ""),
                  {"자료 종류": r["level"] or "", **({"종류 덧붙임": sc0} if sc0 else {})},
                  {"자료 종류": level, **({"종류 덧붙임": sc} if sc else {})}, memo=m)
        Store.log(c, by, "C3", f"source:{key}", f"시기 {same(r['period'], pr)}{pr or '빈칸'}"
                  + (f", 원문_날짜 {od or '빈칸'}" if od != od0 else ""),
                  {"시기": r["period"] or "", **({"원문_날짜": od0} if od != od0 else {})},
                  {"시기": pr, **({"원문_날짜": od} if od != od0 else {})}, memo=m)


def _part_lines(c, key: str) -> list:
    return c.execute("SELECT e.stmt, e.src, e.passage, e.quote, e.kind, s.state FROM stmt_ev e JOIN stmt s ON s.id = e.stmt "
                     "WHERE e.src = ? ORDER BY e.stmt, e.passage, e.kind", (key,)).fetchall()


def part_lines(st: Store, key: str, res: dict | None = None) -> list[dict]:
    from . import parts as P
    out = []
    for r in st.q("SELECT e.stmt, e.passage, e.quote, e.kind, s.state FROM stmt_ev e JOIN stmt s ON s.id = e.stmt "
                  "WHERE e.src = ? ORDER BY e.stmt, e.passage, e.kind", key):
        pg = st.val("SELECT page FROM passage WHERE id = ?", r["passage"], default="") if r["passage"] else ""
        out.append({"stmt": r["stmt"], "state": r["state"] or "", "passage": r["passage"] or "", "page": pg or "",
                    "quote": r["quote"] or "", "kind": r["kind"] or "근거",
                    "pick": bool(res) and P.in_range(res, r["passage"] or "", r["quote"] or "")})
    return out


def _move_line(c, sid: int, frm: str, to: str, passage: str, kind: str) -> bool:
    r = c.execute("SELECT quote FROM stmt_ev WHERE stmt = ? AND src = ? AND passage = ? AND kind = ?",
                  (sid, frm, passage, kind)).fetchone()
    if r is None:
        return False
    have = c.execute("SELECT quote FROM stmt_ev WHERE stmt = ? AND src = ? AND passage = ? AND kind = ?",
                     (sid, to, passage, kind)).fetchone()
    if have is None:
        c.execute("UPDATE stmt_ev SET src = ? WHERE stmt = ? AND src = ? AND passage = ? AND kind = ?", (to, sid, frm, passage, kind))
    else:
        q = r["quote"] or ""
        if q and q not in (have["quote"] or ""):
            c.execute("UPDATE stmt_ev SET quote = ? WHERE stmt = ? AND src = ? AND passage = ? AND kind = ?",
                      ((have["quote"] + " … " + q) if have["quote"] else q, sid, to, passage, kind))
        c.execute("DELETE FROM stmt_ev WHERE stmt = ? AND src = ? AND passage = ? AND kind = ?", (sid, frm, passage, kind))
    c.execute("UPDATE stmt SET touched = 1 WHERE id = ?", (sid,))
    return True


def _picks(picks) -> list[tuple[int, str, str]]:
    out = []
    for x in picks or []:
        if isinstance(x, str):
            x = x.split("|")
        if isinstance(x, (list, tuple)) and len(x) == 3 and str(x[0]).isdigit():
            t = (int(x[0]), str(x[1] or ""), str(x[2] or "근거"))
            if t not in out:
                out.append(t)
    return out


def _move_many(c, by: str, picks, frm: str, to: str, what: str) -> int:
    n = 0
    for sid, pas, kind in _picks(picks):
        if _move_line(c, sid, frm, to, pas, kind):
            n += 1
            Store.log(c, by, "C2", f"stmt:{sid}", what, {"키": frm, "면": pas, "갈래": kind}, {"키": to, "면": pas, "갈래": kind}, basis=to)
    return n


def part_make(st: Store, parent: str, ps: str, pf: str, pe: str, pl: str, level: str, period: str, orig_date: str,
              picks, by: str, memo: str = "", scope: str | None = None) -> str:
    from .common import now
    from . import parts as P
    from .sources import SCOPE
    if level not in SOURCE_LEVELS:
        raise ActError("구절의 자료 종류를 하나 골라 주세요")
    sc = _scope(level, scope)
    pr = _period(period)
    od = _clean(orig_date, 200)
    m = _clean(memo)
    p = st.one("SELECT * FROM source WHERE key = ?", parent)
    if p is None:
        raise ActError("근거목록에 없는 키입니다")
    if P.parent_of(p["extra"]):
        raise ActError("구절 안에 다시 구절을 만들지 않습니다. 위 자료의 화면에서 만듭니다")
    if src_db(parent) in excluded(st):
        raise ActError(f"이용 조건이 제외인 DB의 자료는 근거로 쓰지 않습니다: {src_db(parent)}")
    try:
        res = P.resolve(st, parent, ps, pf, pe, pl)
    except P.PartError as e:
        raise ActError(str(e))
    rng = res["range"]
    tag = rng["시작_면"] if rng["시작_면"] == rng["끝_면"] else f"{rng['시작_면']}-{rng['끝_면']}"
    with st.tx() as c:
        for r_ in c.execute("SELECT key, extra FROM source WHERE key LIKE ?", (f"{parent}{P.SEP}%",)).fetchall():
            x_ = loads(r_["extra"], {}) or {}
            if P.parent_of(x_) == parent and x_.get(P.RANGE) == rng:
                raise ActError(f"같은 범위의 구절이 이미 있습니다: {r_['key']}. 근거 줄은 그 구절의 화면에서 더 옮깁니다", f"/d/A2/source:{r_['key']}")
        base = f"{parent}{P.SEP}{tag}"
        key, n = base, 1
        while c.execute("SELECT 1 FROM source WHERE key = ?", (key,)).fetchone():
            n += 1
            key = f"{base}_{n}"
        title = f"{p['title'] or parent} 중 {od or rng['시작_글']} 항목"
        ex = {P.PARENT: parent, P.RANGE: rng, P.ORIG: od, "만든 사람": by, "만든 때": now(),
              "기계": {"자료_종류": "", "시기": "", P.ORIG: od},
              "사람": {"자료_종류": level, **({SCOPE: sc} if sc else {}), "시기": pr, "by": by, "at": now(), **({"memo": m} if m else {})}}
        c.execute("INSERT INTO source(key, db, title, url, level, period, record, aks, extra) VALUES(?,?,?,?,?,?,?,?,?)",
                  (key, p["db"], title, p["url"] or "", level, pr, p["record"] or "", p["aks"] if p["aks"] is not None else 1,
                   dumps(ex)))
        lab = P.range_label(rng)
        Store.log(c, by, "A2", f"source:{key}", f"구절 만듦({lab}), 자료 종류 {level}" + (f", 종류 덧붙임 {sc}" if sc else ""), {"자료 종류": ""},
                  {"자료 종류": level, **({"종류 덧붙임": sc} if sc else {}), "위 자료": parent, "범위": lab}, basis=parent, memo=m)
        Store.log(c, by, "C3", f"source:{key}", f"시기 {pr or '빈칸'}" + (f", 원문_날짜 {od}" if od else ""),
                  {"시기": ""}, {"시기": pr, "원문_날짜": od}, basis=parent, memo=m)
        _move_many(c, by, picks, parent, key, "근거를 구절로 옮김")
    return key


def part_move(st: Store, key: str, picks, by: str) -> int:
    from . import parts as P
    r = st.one("SELECT extra FROM source WHERE key = ?", key)
    parent = P.parent_of(r["extra"]) if r else ""
    if not parent:
        raise ActError("구절이 아닙니다")
    if not _picks(picks):
        raise ActError("옮길 근거 줄을 골라 주세요")
    with st.tx() as c:
        return _move_many(c, by, picks, parent, key, "근거를 구절로 옮김")


def part_remove(st: Store, key: str, by: str, memo: str = "") -> int:
    from . import parts as P
    from .sources import scope_of
    with st.tx() as c:
        r = c.execute("SELECT * FROM source WHERE key = ?", (key,)).fetchone()
        ex = loads(r["extra"], {}) if r else {}
        parent = P.parent_of(ex)
        if not parent:
            raise ActError("구절이 아닙니다")
        lines = _part_lines(c, key)
        n = _move_many(c, by, [(x["stmt"], x["passage"], x["kind"]) for x in lines], key, parent, "근거를 위 자료로 옮김(구절 거둠)")
        c.execute("DELETE FROM source WHERE key = ?", (key,))
        sc = scope_of(r["level"] or "", ex)
        Store.log(c, by, "A2", f"source:{key}", "구절 거둠",
                  {"자료 종류": r["level"] or "", **({"종류 덧붙임": sc} if sc else {}), "시기": r["period"] or "", "원문_날짜": ex.get(P.ORIG, ""),
                   "위 자료": parent, "범위": P.range_label(ex.get(P.RANGE))},
                  {"옮긴 근거 줄": n}, basis=parent, memo=_clean(memo))
    return n


def set_desc_source(st: Store, sid: str, value: str, by: str, memo: str = "") -> None:
    from .common import now
    if value not in (*golden.SOURCE_KINDS, golden.WOVEN):
        raise ActError(f"모르는 묘사의 출처: {value}")
    m = _clean(memo)
    with st.tx() as c:
        r = c.execute("SELECT desc_source, extra FROM scene WHERE id = ?", (sid,)).fetchone()
        if r is None:
            raise ActError("씬이 없습니다")
        ex = loads(r["extra"], {}) or {}
        if (value == golden.WOVEN) != ("엮음" in ex):
            raise ActError("진술을 엮은 씬의 묘사의 출처는 '진술을 엮음'뿐이고, 다른 씬은 이 값을 고를 수 없습니다")
        ex["desc_check"] = {"value": value, "by": by, "at": now(), **({"memo": m} if m else {})}
        c.execute("UPDATE scene SET desc_source = ?, extra = ?, touched = 1 WHERE id = ?", (value, dumps(ex), sid))
        Store.log(c, by, "B5", f"scene:{sid}", f"묘사의 출처 {'그대로 ' if (r['desc_source'] or '') == value else ''}{value}",
                  {"묘사의 출처": r["desc_source"] or ""}, {"묘사의 출처": value}, memo=m)


RE_MONTH_DAY = re.compile(r"(-?[0-9]{4})-([0-9]{2})(?:-([0-9]{2}))?")


def check_date(period: str, memo: str) -> str:
    from . import edtf
    pr = edtf.normalize((period or "").strip())
    if not pr:
        return ""
    if not edtf.valid(pr):
        raise ActError("서기 날짜를 읽지 못했습니다. 1701 한 해, 1701-02-03 그날, 1701-02 그달, 1701/1702 그 사이, 1701? 확실하지 않음, "
                       "[1701,1702] 둘 가운데 하나, [..1801] 늦어도 그 해 가운데 한 꼴로 적습니다")
    _real_date(pr)
    if RE_MONTH_DAY.search(pr) and not _clean(memo):
        raise ActError("월이나 일을 적을 때는 무엇으로 확인했는지 메모에 꼭 적습니다")
    return pr


def set_period(st: Store, xid: str, period: str, orig_date: str | None, by: str, memo: str = "",
               keep_approval: bool = False) -> dict:
    from . import edtf
    if not edtf.normalize((period or "").strip()):
        raise ActError("서기 날짜를 적어 주세요(모르면 1701? 같이 확실하지 않음으로 적습니다)")
    pr = check_date(period, memo)
    m_ = _clean(memo)
    with st.tx() as c:
        x = c.execute("SELECT * FROM exemplar WHERE id = ?", (xid,)).fetchone()
        if x is None:
            raise ActError("사료 기준이 없습니다")
        old_p, old_o = x["period"] or "", x["orig_date"] or ""
        od = old_o if orig_date is None else _clean(orig_date, 300)
        old_n = edtf.normalize(old_p)
        if (pr, od) == (old_n, old_o):
            if not m_:
                raise ActError("바뀐 것이 없습니다. 서기 날짜나 원문 날짜를 고친 뒤 저장합니다")
            Store.log(c, by, "C3", f"exemplar:{xid}", f"때 그대로 {pr}", {"때": old_p, "원문 날짜": old_o},
                      {"때": pr, "원문 날짜": od}, memo=m_)
            return {"same": True, "lines": [], "nodes": [], "reopened": [], "kept": []}

        def follow(o_):
            return od if (o_ or "") in ("", old_o) else o_
        c.execute("UPDATE exemplar SET period = ?, orig_date = ?, touched = 1 WHERE id = ?", (pr, od, xid))
        nodes = []
        for nid in dict.fromkeys(n_ for n_ in (x["event"], x["node"]) if n_):
            n = c.execute("SELECT period, orig_date FROM node WHERE id = ?", (nid,)).fetchone()
            if n is None or (n["period"] and edtf.normalize(n["period"]) != old_n):
                continue
            c.execute("UPDATE node SET period = ?, orig_date = ?, touched = 1 WHERE id = ?", (pr, follow(n["orig_date"]), nid))
            Store.log(c, by, "C3", f"node:{nid}", f"때 {n['period'] or '빈칸'} → {pr}(사료 기준 {xid}의 때를 따름)",
                      {"때": n["period"] or "", "원문 날짜": n["orig_date"] or ""}, {"때": pr, "원문 날짜": follow(n["orig_date"])},
                      memo=m_)
            nodes.append(nid)
        lines = []
        for r in c.execute("SELECT id, period, orig_date FROM stmt WHERE owner = ? ORDER BY id", (xid,)).fetchall():
            if edtf.normalize(r["period"] or "") == old_n:
                c.execute("UPDATE stmt SET period = ?, orig_date = ?, touched = 1 WHERE id = ?", (pr, follow(r["orig_date"]), r["id"]))
                lines.append(r["id"])
        Store.log(c, by, "C3", f"exemplar:{xid}", f"때 {old_p or '빈칸'} → {pr}" + (", 원문 날짜 고침" if od != old_o else ""),
                  {"때": old_p, "원문 날짜": old_o},
                  {"때": pr, "원문 날짜": od, **({"노드": nodes} if nodes else {}), **({"줄": lines} if lines else {})}, memo=m_)
        todo = [("exemplar", xid, f"때 고침 {old_p or '빈칸'} → {pr}")]
        todo += [("scene", s["id"], f"사료 기준 {xid}의 때 고침") for s in c.execute("SELECT id, exemplar FROM scene ORDER BY id").fetchall()
                 if xid in (loads(s["exemplar"], []) or [])]
        reopened, kept = [], []
        for tab, oid, why in todo:
            if keep_approval and c.execute(f"SELECT approval FROM {tab} WHERE id = ?", (oid,)).fetchone()["approval"] == golden.OK:
                kept.append(f"{tab}:{oid}")
            elif _reopen(c, tab, oid, by, why):
                reopened.append(f"{tab}:{oid}")
        return {"lines": lines, "nodes": nodes, "reopened": reopened, "kept": kept}


def node_period(st: Store, nid: str, period: str, orig_date: str | None, by: str, memo: str = "") -> dict:
    from . import edtf
    m_ = _clean(memo)
    pr = check_date(period, m_)
    with st.tx() as c:
        r = c.execute("SELECT * FROM node WHERE id = ?", (nid,)).fetchone()
        if r is None:
            raise ActError("노드가 없습니다")
        if r["state"] in ("합쳐짐", "버림"):
            raise ActError("합쳐졌거나 버린 노드입니다")
        x = c.execute("SELECT id, title FROM exemplar WHERE event = ? OR node = ? ORDER BY id LIMIT 1", (nid, nid)).fetchone()
        if x is not None:
            raise ActError(f"사료 기준 {x['title'] or x['id']}의 사건이나 사료 기준 노드라, 때는 그 사료 기준의 때 고치기에서 고칩니다"
                           "(사료 기준, 노드, 줄을 함께 고침)")
        old_p, old_o = r["period"] or "", r["orig_date"] or ""
        od = old_o if orig_date is None else _clean(orig_date, 300)
        if (pr, od) == (edtf.normalize(old_p), old_o):
            if not m_:
                raise ActError("바뀐 것이 없습니다. 시기나 원문 날짜를 고친 뒤 저장합니다")
            Store.log(c, by, "노드", f"node:{nid}", f"시기 그대로 {pr or '빈칸'}", {"시기": old_p, "원문 날짜": old_o},
                      {"시기": pr, "원문 날짜": od}, memo=m_)
            return {"same": True, "period": pr, "orig_date": od}
        if old_p and not pr and not m_:
            raise ActError("시기를 비울 때는 까닭을 메모에 적습니다")
        c.execute("UPDATE node SET period = ?, orig_date = ?, touched = 1 WHERE id = ?", (pr, od, nid))
        Store.log(c, by, "노드", f"node:{nid}", f"시기 {old_p or '빈칸'} → {pr or '빈칸'}" + (", 원문 날짜 고침" if od != old_o else ""),
                  {"시기": old_p, "원문 날짜": old_o}, {"시기": pr, "원문 날짜": od}, memo=m_)
        return {"same": False, "period": pr, "orig_date": od}


def claim(st: Store, sid: str, by: str, release: bool = False) -> None:
    from .common import now
    with st.tx() as c:
        if release:
            c.execute("DELETE FROM claim WHERE scene = ? AND by = ?", (sid, by))
        else:
            c.execute("INSERT OR REPLACE INTO claim(scene, by, at) VALUES(?,?,?)", (sid, by, now()))
        Store.log(c, by, "맡기", f"scene:{sid}", "맡기 풂" if release else "맡음")


def feedback(st: Store, page: str, text: str, by: str) -> int:
    t = (text or "").strip()[:4000]
    if not t:
        raise ActError("건의의 글이 비었습니다")
    from .common import now
    with st.tx() as c:
        return c.execute("INSERT INTO feedback(at, by, page, text) VALUES(?,?,?,?)", (now(), by, page[:300], t)).lastrowid


def _clash_id(c, a: int = 0, b: int = 0) -> int:
    used = {r[0] for r in c.execute("SELECT id FROM clash").fetchall()}
    mine = 0
    for t, ex in c.execute("SELECT target, extra FROM second WHERE target LIKE 'clash:%' ORDER BY id").fetchall():
        n = int(t[6:]) if t[6:].isdigit() else 0
        if a and n not in used and ((loads(ex, {}) or {}).get("값") or {}).get("진술") == [a, b]:
            mine = n
    if mine:
        return mine
    seen = {int(r[0][6:]) for r in c.execute("SELECT target FROM decision WHERE target LIKE 'clash:%' UNION SELECT target FROM second WHERE target LIKE 'clash:%'").fetchall()
            if r[0][6:].isdigit()}
    return max(used | seen | {0}) + 1


def clash_decide(st: Store, a: int, b: int, state: str, by: str, memo: str = "") -> None:
    if state not in (CLASH.SAME, CLASH.DIFF):
        raise ActError(f"모르는 값: {state}")
    a, b = sorted((a, b))
    from .common import now
    with st.tx() as c:
        for x in (a, b):
            if c.execute("SELECT 1 FROM stmt WHERE id = ?", (x,)).fetchone() is None:
                raise ActError("진술이 없습니다")
        old = c.execute("SELECT id, state FROM clash WHERE a = ? AND b = ?", (a, b)).fetchone()
        if old:
            c.execute("UPDATE clash SET state = ?, memo = ?, by = ?, at = ? WHERE id = ?", (state, _clean(memo), by, now(), old["id"]))
        else:
            c.execute("INSERT INTO clash(id, a, b, kind, state, memo, by, at) VALUES(?,?,?,?,?,?,?,?)",
                      (_clash_id(c, a, b), a, b, "기계", state, _clean(memo), by, now()))
        Store.log(c, by, "D2", f"pair:{a}-{b}", state, {"값": old["state"] if old else CLASH.OPEN}, {"값": state}, memo=_clean(memo))


def clash_raise(st: Store, sid: int, by: str, memo: str = "") -> int:
    if not _clean(memo):
        raise ActError("어느 근거가 무엇을 말하는지 적어 주세요")
    from .common import now
    with st.tx() as c:
        if c.execute("SELECT 1 FROM stmt WHERE id = ?", (sid,)).fetchone() is None:
            raise ActError("진술이 없습니다")
        n = c.execute("SELECT COUNT(*) FROM stmt_ev WHERE stmt = ? AND kind = '근거'", (sid,)).fetchone()[0]
        if n < 2:
            raise ActError("근거가 하나뿐이면 근거끼리 어긋날 수 없습니다. 다른 말을 하는 근거를 먼저 더해 주세요")
        if c.execute("SELECT 1 FROM clash WHERE a = ? AND b IS NULL AND state = ?", (sid, CLASH.OPEN)).fetchone():
            raise ActError(f"이 진술은 이미 {CRIT.name('D2')}에 올라 있습니다")
        cid = c.execute("INSERT INTO clash(id, a, b, kind, state, memo, by, at) VALUES(?,?,?,?,?,?,?,?)",
                        (_clash_id(c), sid, None, "사람", CLASH.OPEN, _clean(memo), by, now())).lastrowid
        Store.log(c, by, "D2", f"clash:{cid}", "근거끼리 말이 다름을 알림", None, {"진술": sid}, memo=_clean(memo))
    return cid


def clash_close(st: Store, cid: int, by: str, memo: str = "") -> None:
    with st.tx() as c:
        r = c.execute("SELECT * FROM clash WHERE id = ?", (cid,)).fetchone()
        if r is None or r["kind"] != "사람":
            raise ActError("알린 어긋남이 없습니다")
        undone = _unsplit(c, r) if r["b"] is not None else None
        c.execute("UPDATE clash SET b = NULL, state = ?, memo = TRIM(COALESCE(memo, '') || ' / ' || ?), by = ? WHERE id = ?",
                  (CLASH.SAME, _clean(memo), by, cid))
        Store.log(c, by, "D2", f"clash:{cid}", CLASH.SAME, {"값": r["state"]},
                  {"값": CLASH.SAME, **({"되돌린 나눔": undone} if undone else {})}, memo=_clean(memo))


def clash_same_lines(q, s0, o: str | None = None) -> list:
    return q("SELECT id, o FROM stmt WHERE s = ? AND rel = ? AND " + ("o != ?" if o is None else "o = ?")
             + " AND COALESCE(owner, '') = ? AND COALESCE(aspect, '') = ? AND state != '거부' AND id != ? ORDER BY id",
             s0["s"], s0["rel"], s0["o"] if o is None else o, s0["owner"] or "", s0["aspect"] or "", s0["id"])


def clash_split(st: Store, cid: int, src: str, passage: str, new_o: str, by: str, memo: str = "") -> int:
    new_o = (new_o or "").strip()
    with st.tx() as c:
        r = c.execute("SELECT * FROM clash WHERE id = ?", (cid,)).fetchone()
        if r is None or r["b"] is not None or r["state"] == CLASH.DIFF:
            raise ActError("열려 있는 알린 어긋남이 없습니다")
        s0 = c.execute("SELECT * FROM stmt WHERE id = ?", (r["a"],)).fetchone()
        ev = c.execute("SELECT * FROM stmt_ev WHERE stmt = ? AND src = ? AND passage = ? AND kind = '근거'",
                       (r["a"], src, passage or "")).fetchone()
        if s0 is None or ev is None:
            raise ActError("떼어 낼 근거를 고르세요")
        if c.execute("SELECT COUNT(*) FROM stmt_ev WHERE stmt = ? AND kind = '근거'", (r["a"],)).fetchone()[0] < 2:
            raise ActError("근거가 하나뿐이라 뗄 수 없습니다")
        no = c.execute("SELECT state FROM node WHERE id = ?", (new_o,)).fetchone()
        if no is None or no["state"] in ("합쳐짐", "버림"):
            raise ActError(f"그 근거가 말하는 대상의 노드 번호를 적어 주세요(있는 노드): {new_o}")
        if new_o == s0["o"]:
            raise ActError("같은 대상이면 어긋남이 아닙니다")
        same_ = clash_same_lines(lambda sql, *a: c.execute(sql, a).fetchall(), s0, new_o)
        same = same_[0] if same_ else None
        if same is not None:
            nid = same["id"]
            had = c.execute("SELECT 1 FROM stmt_ev WHERE stmt = ? AND src = ? AND passage = ? AND kind = '근거'",
                            (nid, src, passage or "")).fetchone() is not None
            c.execute("INSERT OR IGNORE INTO stmt_ev(stmt, src, passage, quote, kind) VALUES(?,?,?,?,'근거')",
                      (nid, src, passage or "", ev["quote"]))
            c.execute("DELETE FROM stmt_ev WHERE stmt = ? AND src = ? AND passage = ? AND kind = '근거'", (r["a"], src, passage or ""))
            c.execute("UPDATE stmt SET touched = 1 WHERE id IN (?, ?)", (r["a"], nid))
            c.execute("UPDATE clash SET b = ?, state = ?, by = ? WHERE id = ?", (nid, CLASH.DIFF, by, cid))
            Store.log(c, by, "D2", f"clash:{cid}", CLASH.DIFF + ": 떼어 낸 근거를 같은 말을 하는 줄에 옮김", {"진술": r["a"], "값": r["state"]},
                      {"진술": [r["a"], nid], "뗀 근거": {"키": src, "면": passage, "인용": ev["quote"] or "", "받은 줄에 이미 있음": had},
                       "대상": new_o}, basis=src, memo=_clean(memo))
            return nid
        from .batch import sha
        nid = Store.new_id(c, "stmt")
        key = "split:" + sha(str(r["a"]), src, passage or "", new_o, str(nid))
        judge_v = CLASH.DIFF if s0["rel"] == "ekc:depicts" else ""
        nid = c.execute("INSERT INTO stmt(id, key, s, rel, o, layer, aspect, period, orig_date, state, judge, owner, by, touched, extra) "
                        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,1,?)",
                        (nid, key, s0["s"], s0["rel"], new_o, s0["layer"], s0["aspect"], s0["period"], s0["orig_date"], "확인", judge_v,
                         s0["owner"], by, dumps({"split_from": r["a"]}))).lastrowid
        c.execute("UPDATE stmt_ev SET stmt = ? WHERE stmt = ? AND src = ? AND passage = ? AND kind = '근거'",
                  (nid, r["a"], src, passage or ""))
        c.execute("UPDATE stmt SET touched = 1 WHERE id = ?", (r["a"],))
        c.execute("UPDATE clash SET b = ?, state = ?, by = ? WHERE id = ?", (nid, CLASH.DIFF, by, cid))
        Store.log(c, by, "D2", f"clash:{cid}", CLASH.DIFF + ": 근거마다 진술을 따로 세움", {"진술": r["a"], "값": r["state"]},
                  {"진술": [r["a"], nid], "뗀 근거": {"키": src, "면": passage, "인용": ev["quote"] or "", "받은 줄에 이미 있음": False},
                   "대상": new_o}, basis=src, memo=_clean(memo))
    return nid


def _revive(c, sid: int, nid: str, prev: str) -> bool:
    r = c.execute("SELECT s, o, extra FROM stmt WHERE id = ?", (sid,)).fetchone()
    ex = loads(r["extra"], {}) or {}
    off = c.execute("SELECT 1 FROM node WHERE id IN (?, ?) AND id != ? AND state = '버림'", (r["s"], r["o"], nid)).fetchone() is not None
    if off:
        ex[LATER] = prev
        c.execute("UPDATE stmt SET extra = ?, touched = 1 WHERE id = ?", (dumps(ex), sid))
        return False
    ex.pop(LATER, None)
    c.execute("UPDATE stmt SET state = ?, extra = ?, touched = 1 WHERE id = ?", (prev, dumps(ex), sid))
    return True


def _unreject(c, nid: str) -> list:
    d = c.execute("SELECT id, after FROM decision WHERE target = ? AND after LIKE '%\"거부로\"%' ORDER BY id DESC LIMIT 1",
                  (f"node:{nid}",)).fetchone()
    out = []
    for sid, prev in ((loads(d["after"], {}) or {}).get("거부로") or []) if d else []:
        r = c.execute("SELECT state FROM stmt WHERE id = ?", (sid,)).fetchone()
        if c.execute("SELECT 1 FROM decision WHERE target = ? AND id > ? AND what LIKE '진술 거부%' LIMIT 1", (f"stmt:{sid}", d["id"])).fetchone():
            continue
        if r is not None and r["state"] == "거부" and prev != "거부" and _revive(c, sid, nid, prev):
            out.append([sid, prev])
    for x in c.execute("SELECT id, extra FROM stmt WHERE (s = ? OR o = ?) AND state = '거부' AND extra LIKE ? ORDER BY id",
                       (nid, nid, f'%"{LATER}"%')).fetchall():
        prev = (loads(x["extra"], {}) or {}).get(LATER)
        if prev and _revive(c, x["id"], nid, prev):
            out.append([x["id"], prev])
    if d is None:
        for x in c.execute("SELECT id FROM stmt WHERE (s = ? OR o = ?) AND state = '거부' AND NOT EXISTS("
                           "SELECT 1 FROM decision WHERE target = 'stmt:' || stmt.id AND row IS NOT '2차') ORDER BY id", (nid, nid)).fetchall():
            if _revive(c, x["id"], nid, "초안"):
                out.append([x["id"], "초안"])
    return out


def node_reopen_info(q, nid: str) -> dict | None:
    r = q("SELECT state FROM node WHERE id = ?", nid)
    if not r:
        return None
    first = True
    for d in q("SELECT row, before, after FROM decision WHERE target = ? AND row IN ('B1', 'B3') ORDER BY id DESC", f"node:{nid}"):
        b, a = loads(d[1], {}) or {}, loads(d[2], {}) or {}
        if not b.get("상태") or b.get("상태") == a.get("상태"):
            continue
        if first and a.get("상태") != r[0][0]:
            return None
        first = False
        if b["상태"] in ("초안", "제안"):
            return None if b["상태"] == r[0][0] else {"상태": b["상태"], "갈래": b.get("갈래"), "상위": b.get("상위"), "행": d[0]}
        if a.get("상태") in ("초안", "제안"):
            return None
    return None


def node_reopen(st: Store, nid: str, by: str, memo: str = "") -> dict:
    with st.tx() as c:
        q = lambda sql, *a: c.execute(sql, a).fetchall()
        r = c.execute("SELECT * FROM node WHERE id = ?", (nid,)).fetchone()
        if r is None:
            raise ActError("노드가 없습니다")
        info = node_reopen_info(q, nid)
        if info is None:
            raise ActError("되돌릴 결정이 없습니다. 아직 할 일에 있거나 처음부터 정식인 노드, 또는 그 뒤 합쳐진 노드입니다"
                           "(합쳐진 노드는 합치기를 되돌립니다)")
        sub, cls = info.get("갈래") or r["sub"], info.get("상위") or r["cls"]
        back = _unreject(c, nid) if r["state"] == "버림" else []
        c.execute("UPDATE node SET state = ?, sub = ?, cls = ?, touched = 1 WHERE id = ?", (info["상태"], sub, cls, nid))
        Store.log(c, by, info["행"], f"node:{nid}", f"노드 되돌림 {r['state']} → {info['상태']}",
                  {"상태": r["state"], "갈래": r["sub"], "상위": r["cls"]},
                  {"상태": info["상태"], "갈래": sub, "상위": cls, **({"되살림": back} if back else {})}, memo=_clean(memo))
    return {**info, "되살림": back}


def orphan_reopen(st: Store, sid: int, by: str, memo: str = "") -> None:
    with st.tx() as c:
        r = c.execute("SELECT state, extra FROM stmt WHERE id = ?", (sid,)).fetchone()
        if r is None:
            raise ActError("진술이 없습니다")
        ex = loads(r["extra"], {}) or {}
        if ex.get("orphan"):
            raise ActError("이미 할 일의 묶음에서 빠짐에 있는 줄입니다")
        d = c.execute("SELECT before FROM decision WHERE row = 'C1' AND target = ? AND before LIKE '%\"빠짐\": 1%' ORDER BY id DESC LIMIT 1",
                      (f"stmt:{sid}",)).fetchone()
        if d is None:
            raise ActError("묶음에서 빠짐으로 정한 기록이 없는 줄입니다")
        prev = (loads(d["before"], {}) or {}).get("상태") or r["state"]
        ex["orphan"] = 1
        c.execute("UPDATE stmt SET state = ?, extra = ?, touched = 1 WHERE id = ?", (prev, dumps(ex), sid))
        Store.log(c, by, "빠짐", f"stmt:{sid}", "묶음에서 빠짐 되돌림", {"상태": r["state"]}, {"상태": prev, "빠짐": 1}, memo=_clean(memo))


RE_MERGED = re.compile(r"^합침: (.+?) → ([^\s.,]+)")


def doubt_reopen(st: Store, did: int, by: str, memo: str = "") -> list[str]:
    with st.atomic():
        return _doubt_reopen(st, did, by, memo)


def _doubt_reopen(st: Store, did: int, by: str, memo: str) -> list[str]:
    d = st.one("SELECT * FROM doubt WHERE id = ?", did)
    if d is None:
        raise ActError("의심이 없습니다")
    _not_second(d)
    if d["state"] not in (DOUBT_DONE, DOUBT_LEFT):
        raise ActError("풀린 의심이 아닙니다(전문가 검수로 남긴 것도 아님)")
    m = RE_MERGED.match(d["answer"] or "") if d["state"] == DOUBT_DONE else None
    todo: list[str] = []
    if m:
        keep = m.group(2)
        rk = st.one("SELECT state, replaced_by FROM node WHERE id = ?", keep)
        if rk is not None and rk["state"] == "합쳐짐":
            raise ActError(f"남긴 노드 {keep}이(가) 그 뒤 {rk['replaced_by']}에 합쳐졌습니다. 노드 화면에서 그 합치기를 먼저 되돌립니다")
        for x in [y.strip() for y in m.group(1).split(",") if y.strip()]:
            rx = st.one("SELECT state, replaced_by FROM node WHERE id = ?", x)
            if rx is None or rx["state"] != "합쳐짐":
                continue
            if rx["replaced_by"] != keep:
                raise ActError(f"{x}는 그 뒤 {rx['replaced_by']}에 합쳐져 있습니다. 노드 화면에서 먼저 되돌립니다")
            todo.append(x)
    for x in reversed(todo):
        unmerge(st, x, by, memo, "" if _clean(memo) else f"의심 {did} 되돌림")
    with st.tx() as c:
        r = c.execute("SELECT * FROM doubt WHERE id = ?", (did,)).fetchone()
        c.execute("UPDATE doubt SET state = '열림', answer = NULL, answered_by = NULL WHERE id = ?", (did,))
        Store.log(c, by, "의심", f"doubt:{did}", "의심 다시 엶", {"상태": r["state"], "답": r["answer"], "푼 이": r["answered_by"]},
                  {"상태": "열림", **({"되돌린 합침": todo} if todo else {})}, memo=_clean(memo))
    return todo


def _now_key(c, sid: int, src: str, pas: str) -> str:
    from .parts import whole_key
    ks = [r[0] for r in c.execute("SELECT src FROM stmt_ev WHERE stmt = ? AND passage = ? AND kind = '근거' ORDER BY src", (sid, pas)).fetchall()]
    return src if src in ks else next((k for k in ks if whole_key(k) == whole_key(src)), src)


def _split_had(c, d, a: int, b: int, ev: dict, src: str, pas: str) -> tuple[bool, str]:
    if isinstance(ev.get("받은 줄에 이미 있음"), bool):
        return ev["받은 줄에 이미 있음"], "기록"
    rb = c.execute("SELECT draft, extra FROM stmt WHERE id = ?", (b,)).fetchone()
    if rb is None:
        return True, "알 수 없음"
    moved = d is not None and "같은 말을 하는 줄에 옮김" in (d["what"] or "")
    if not moved and (loads(rb["extra"], {}) or {}).get("split_from") == a:
        return False, "새로 세운 줄"
    dsrc = (loads(rb["draft"], {}) or {}).get("src") if rb["draft"] else None
    for x in (dsrc if isinstance(dsrc, list) else [dsrc] if dsrc else []):
        xs, xp = (x.get("src", ""), x.get("passage", "") or "") if isinstance(x, dict) else (str(x), "")
        if xs == src and xp == pas:
            return True, "초안에 있음"
    if d is not None:
        for x in c.execute("SELECT row, what, after, basis FROM decision WHERE id < ? AND (target = ? OR (row = 'D2' AND after LIKE ?)) "
                           "ORDER BY id", (d["id"], f"stmt:{b}", '%"뗀 근거"%')).fetchall():
            af = loads(x["after"], {}) or {}
            if not isinstance(af, dict):
                continue
            if x["row"] == "C2" and x["what"] == "근거 더함" and af.get("키") == src and (af.get("면") or "") == pas \
                    or x["row"] == "C1" and x["what"] == "진술 더함" and x["basis"] == src \
                    or x["row"] == "D2" and isinstance(af.get("진술"), list) and af["진술"][-1:] == [b] \
                    and (af.get("뗀 근거") or {}).get("키") == src and ((af.get("뗀 근거") or {}).get("면") or "") == pas:
                return True, "앞선 기록에 있음"
    return True, "알 수 없음"


def _unsplit(c, r) -> dict:
    a, b = r["a"], r["b"]
    d = c.execute("SELECT id, what, after FROM decision WHERE target = ? AND row = 'D2' AND after LIKE '%\"뗀 근거\"%' "
                  "ORDER BY id DESC LIMIT 1", (f"clash:{r['id']}",)).fetchone()
    ev = (loads(d["after"], {}) or {}).get("뗀 근거") or {} if d else {}
    src, pas = ev.get("키", ""), ev.get("면", "") or ""
    had, why = _split_had(c, d, a, b, ev, src, pas)
    src = _now_key(c, b, src, pas)
    e = c.execute("SELECT quote FROM stmt_ev WHERE stmt = ? AND src = ? AND passage = ? AND kind = '근거'", (b, src, pas)).fetchone()
    if e is not None or "인용" in ev:
        c.execute("INSERT OR IGNORE INTO stmt_ev(stmt, src, passage, quote, kind) VALUES(?,?,?,?,'근거')",
                  (a, src, pas, ev["인용"] if "인용" in ev else e["quote"]))
    if e is not None and not had:
        c.execute("DELETE FROM stmt_ev WHERE stmt = ? AND src = ? AND passage = ? AND kind = '근거'", (b, src, pas))
    out = {"진술": b, "근거": {"키": src, "면": pas},
           "받은 줄의 근거": "없음" if e is None else "남김" if had else "뗌", "가름": why}
    rb = c.execute("SELECT * FROM stmt WHERE id = ?", (b,)).fetchone()
    if rb is not None and (loads(rb["extra"], {}) or {}).get("split_from") == a \
            and c.execute("SELECT 1 FROM stmt_ev WHERE stmt = ?", (b,)).fetchone() is None:
        out["지운 진술"] = {k: rb[k] for k in ("s", "rel", "o", "state", "judge")}
        c.execute("DELETE FROM stmt WHERE id = ?", (b,))
    else:
        c.execute("UPDATE stmt SET touched = 1 WHERE id = ?", (b,))
    c.execute("UPDATE stmt SET touched = 1 WHERE id = ?", (a,))
    return out


def clash_reopen(st: Store, cid: int, by: str, memo: str = "") -> str:
    with st.tx() as c:
        r = c.execute("SELECT * FROM clash WHERE id = ?", (cid,)).fetchone()
        if r is None:
            raise ActError(f"{CRIT.name('D2')} 항목이 없습니다")
        if r["state"] == CLASH.OPEN:
            raise ActError("이미 열린 어긋남입니다")
        before = {"값": r["state"], "메모": r["memo"] or "", "누가": r["by"] or ""}
        if r["kind"] != "사람":
            t = f"pair:{r['a']}-{r['b']}"
            c.execute("DELETE FROM clash WHERE id = ?", (cid,))
            Store.log(c, by, "D2", t, "어긋남 다시 엶", before, {"값": CLASH.OPEN}, memo=_clean(memo))
            return t
        t = f"clash:{cid}"
        undone = _unsplit(c, r) if r["b"] is not None else None
        d0 = c.execute("SELECT memo FROM decision WHERE target = ? AND what = '근거끼리 말이 다름을 알림' ORDER BY id LIMIT 1", (t,)).fetchone()
        c.execute("UPDATE clash SET b = NULL, state = ?, memo = ? WHERE id = ?", (CLASH.OPEN, d0["memo"] if d0 else r["memo"], cid))
        Store.log(c, by, "D2", t, "어긋남 다시 엶", before, {"값": CLASH.OPEN, **({"되돌린 나눔": undone} if undone else {})},
                  memo=_clean(memo))
        return t


def source_reopen(st: Store, key: str, by: str, memo: str = "") -> None:
    from .parts import ORIG, parent_of
    from .sources import scope_of
    with st.tx() as c:
        r = c.execute("SELECT level, period, extra FROM source WHERE key = ?", (key,)).fetchone()
        if r is None:
            raise ActError("근거목록에 없는 키입니다")
        ex = loads(r["extra"], {}) or {}
        sc0 = scope_of(r["level"] or "", ex)
        hum = ex.pop("사람", None)
        if not hum:
            raise ActError("사람이 정한 값이 없는 자료입니다")
        mach = ex.get("기계") or {}
        lv, pr = mach.get("자료_종류", r["level"] or ""), mach.get("시기", r["period"] or "")
        od0 = od = ex.get(ORIG, "")
        if parent_of(ex) and ORIG in mach:
            od = ex[ORIG] = mach[ORIG]
        c.execute("UPDATE source SET level = ?, period = ?, extra = ? WHERE key = ?", (lv, pr, dumps(ex), key))
        sc = scope_of(lv, ex)
        Store.log(c, by, "A2", f"source:{key}", "근거 자료 되돌림(기계 값으로)",
                  {"자료 종류": r["level"] or "", **({"종류 덧붙임": sc0} if sc0 else {}), "시기": r["period"] or "", "정한 이": hum.get("by", ""),
                   **({"원문_날짜": od0} if od != od0 else {})},
                  {"자료 종류": lv, **({"종류 덧붙임": sc} if sc else {}), "시기": pr, **({"원문_날짜": od} if od != od0 else {})}, memo=_clean(memo))


def rights_reopen(st: Store, db: str, by: str, memo: str = "") -> None:
    with st.tx() as c:
        r = c.execute("SELECT rights, by FROM dbinfo WHERE db = ?", (db,)).fetchone()
        if r is None:
            raise ActError("근거목록에 없는 DB입니다")
        if not r["rights"]:
            raise ActError("이용 조건을 정하지 않은 DB입니다")
        c.execute("UPDATE dbinfo SET rights = NULL, by = NULL, at = NULL WHERE db = ?", (db,))
        Store.log(c, by, "A1", f"db:{db}", "이용 조건 되돌림", {"이용 조건": r["rights"], "정한 이": r["by"] or ""},
                  {"이용 조건": ""}, memo=_clean(memo))


def missing_reopen(st: Store, sid: str, by: str, memo: str = "") -> None:
    with st.tx() as c:
        r = c.execute("SELECT missing, missing_state, extra FROM scene WHERE id = ?", (sid,)).fetchone()
        if r is None:
            raise ActError("씬이 없습니다")
        if r["missing_state"] != "확인":
            raise ActError("누락을 확인한 씬이 아닙니다")
        d = c.execute("SELECT after FROM decision WHERE row = 'D4' AND target = ? AND what = '누락 확인' ORDER BY id DESC LIMIT 1",
                      (f"scene:{sid}",)).fetchone()
        ex = loads(r["extra"], {}) or {}
        ex["missing_back"] = {"아님": (loads(d["after"], {}) or {}).get("아님") or [] if d else []}
        c.execute("UPDATE scene SET missing_state = '', touched = 1, extra = ? WHERE id = ?", (dumps(ex), sid))
        Store.log(c, by, "D4", f"scene:{sid}", "누락 확인 되돌림", {"상태": "확인", "누락": loads(r["missing"], [])}, {"상태": ""},
                  memo=_clean(memo))


def desc_source_reopen(st: Store, sid: str, by: str, memo: str = "") -> None:
    with st.tx() as c:
        r = c.execute("SELECT desc_source, extra FROM scene WHERE id = ?", (sid,)).fetchone()
        if r is None:
            raise ActError("씬이 없습니다")
        ex = loads(r["extra"], {}) or {}
        dc = ex.pop("desc_check", None)
        if not dc:
            raise ActError("묘사의 출처를 사람이 확인한 씬이 아닙니다")
        d0 = c.execute("SELECT before FROM decision WHERE row = 'B5' AND target = ? AND what LIKE '묘사의 출처 %' "
                       "AND what != '묘사의 출처 되돌림' AND (batch IS NULL OR batch = '') ORDER BY id LIMIT 1", (f"scene:{sid}",)).fetchone()
        orig = (loads(d0["before"], {}) or {}).get("묘사의 출처") if d0 else None
        new = r["desc_source"] or "" if orig is None else orig
        c.execute("UPDATE scene SET desc_source = ?, extra = ?, touched = 1 WHERE id = ?", (new, dumps(ex), sid))
        Store.log(c, by, "B5", f"scene:{sid}", "묘사의 출처 되돌림", {"묘사의 출처": r["desc_source"] or "", "확인한 이": dc.get("by", "")},
                  {"묘사의 출처": new}, memo=_clean(memo))


def approval_reopen(st: Store, tab: str, oid: str, by: str, memo: str = "") -> None:
    if tab not in ("exemplar", "scene"):
        raise ActError(f"모르는 대상: {tab}")
    row, noun = ("B4", "사료 기준") if tab == "exemplar" else ("E1", "씬")
    with st.tx() as c:
        r = c.execute(f"SELECT approval, extra FROM {tab} WHERE id = ?", (oid,)).fetchone()
        if r is None:
            raise ActError(f"{noun}이 없습니다")
        if r["approval"] != golden.OK:
            raise ActError(f"승인된 {noun}이 아닙니다")
        ex = loads(r["extra"], {}) or {}
        checks = ex.pop("checks", None) or []
        ex.pop("check1", None)
        c.execute(f"UPDATE {tab} SET approval = '승인 대기', extra = ?, touched = 1 WHERE id = ?", (dumps(ex), oid))
        Store.log(c, by, row, f"{tab}:{oid}", f"{noun} 승인 되돌림",
                  {"승인": r["approval"], "확인한 두 사람": [x.get("by", "") for x in checks]}, {"승인": "승인 대기"}, memo=_clean(memo))
