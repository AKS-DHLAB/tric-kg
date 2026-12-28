"""2차 판정: 1차 판정하지 않은 사람이 대상을 하나씩 다시 본다."""
from __future__ import annotations

import hashlib
import json
import re
import threading
import unicodedata

from . import acts, edtf, golden, parts, view
from . import clash as CLASH
from . import criteria as CRIT
from . import textnorm as TN
from . import sources as SOURCES
from . import weave as WEAVE
from .acts import ActError
from .common import CONFIG_FILE, config, josa, now
from .store import SECOND_ROW, Store, dumps, is_human, loads

AGREE, FIX, SUGGEST, HOLD = "동의", "직접 수정", "수정 제안", "보류"
REVIEW = "전문가 검수 필요"
ASKED = "직접 수정(반영 전)"
VALUES = (AGREE, REVIEW, ASKED, FIX, SUGGEST, HOLD)
EXPERT = (AGREE, REVIEW, ASKED)
REJUDGE = "재판정"
UNDO, UNDONE = "되돌림", "되돌린 줄"
OVER = "넘김"
TEAM = (AGREE, SUGGEST, HOLD)
WAITING, ANSWERED, ENDED, PASSED, MOVING = "답을 기다림", "답이 옴", "끝남", "전문가에게 넘김", "진행 중"
YET, AGAIN = "아직", "다시 확인"
STATES = (YET, AGREE, REVIEW, ASKED, FIX, SUGGEST, HOLD, AGAIN)
DONE = (AGREE, REVIEW, FIX)
KINDS = {"db": CRIT.name("A1"), "source": "근거 자료", "node": "노드", "xstmt": "사료 기준 줄", "stmt": "노드 사이 줄",
         "sstmt": "층3 줄", "clash": CRIT.name("D2"), "exemplar": "사료 기준", "scene": "씬"}
NOT_DECISION = (SECOND_ROW, "맡기")
NO_CHANGE = "바뀐 값이 없습니다. 다른 길로 이미 고쳤으면 고친 값 없이 닫습니다"
WAIT_FIX = "적은 글을 값에 반영하기를 기다림"
MARK = "의심"
BY_AGENT = "적은 글을 보고 에이전트가 값에 반영함"
APPROVE = "승인"
MERGE = "합치기, 나누기, 버리기"
WOVEN = "엮은 진술과 문장"
ABOUT = {
    "node": {"갈래": (("갈래",), ("node_class",)),
             "이름과 한자": (("이름", "한자", "다른 이름"), ("node_edit",)),
             "시기": (("시기", "원문 날짜"), ("node_period",)),
             "사전 연결": (("사전 연결",), ("node_dict", "node_state")),
             MERGE: (("상태", "합친 곳"), ("merge", "unmerge", "node_state"))},
    "exemplar": {"때": (("때", "원문 날짜"), ("set_period",)),
                 "의례와 사료": (("의례", "사료"), ()),
                 APPROVE: (("승인",), ("approve_x",))},
    "scene": {"묘사의 출처": (("묘사의 출처",), ("desc_source",)),
              WOVEN: (("엮음", "묘사"), ("weave_drop", "weave_add", "weave_text")),
              "누락": (("누락", "누락 확인"), ("missing", "weave_missing")),
              "장면칸": (("장면칸",), ("cell",)),
              APPROVE: (("승인",), ("approve_s",))},
}
SAME_ACTS = ("judge", "confirm", "source_check", "rights", "node_class", "node_state", "node_edit", "node_period", "set_period",
             "desc_source", "missing", "weave_missing", "cell", "clash_decide", "clash_close", "approve_x", "approve_s", "second_keep")


class NeedForce(ActError):

    def __init__(self, msg: str, force: str, broken: dict[str, list[str]]):
        super().__init__(msg)
        self.force, self.broken = force, broken


class Stale(ActError):
    pass


_judge: dict = {}


def judge_name() -> str:
    try:
        m = CONFIG_FILE.stat().st_mtime_ns
    except OSError:
        m = 0
    if _judge.get("m") != m:
        v = (config().get("site") or {}).get("second_judge") if m else ""
        _judge.update(m=m, v=unicodedata.normalize("NFC", str(v).strip()) if v else "")
    return _judge["v"]


def judge_word(pair: str = "") -> str:
    w = f"{judge_name()}님" if judge_name() else "2차 판정 담당자"
    return josa(w, pair) if pair else w


LIMIT = 2000


def _limit(text: str, name: str) -> str:
    t = acts._clean_lines(text, 10 ** 9)
    if len(t) > LIMIT:
        raise ActError(f"{josa(name, '은/는')} {LIMIT}자까지 적을 수 있습니다(지금 {len(t)}자). 줄여서 다시 저장합니다")
    return t


def _nm(who) -> str:
    return unicodedata.normalize("NFC", str(who or "").strip())


def is_judge(who: str) -> bool:
    return bool(who) and _nm(who) == judge_name()


def among(who: str, names) -> bool:
    return bool(who) and _nm(who) in {_nm(x) for x in names}


def _split(target: str) -> tuple[str, str]:
    k, _, t = (target or "").partition(":")
    return k, t


def _pair_ids(st: Store) -> dict[str, str]:
    return {f"pair:{r['a']}-{r['b']}": f"clash:{r['id']}" for r in st.q("SELECT id, a, b FROM clash WHERE b IS NOT NULL ORDER BY id DESC")}


def canon(target: str, pairs: dict[str, str]) -> str:
    k, t = _split(target)
    if k == "cell":
        return "scene:" + t.partition("/")[0]
    if k == "pair":
        return pairs.get(target, "")
    return target if k in ("db", "source", "node", "stmt", "clash", "exemplar", "scene") else ""


def canon_of(st: Store, target: str) -> str:
    return canon(target, _pair_ids(st) if target.startswith("pair:") else {})


def records(st: Store) -> dict[str, list]:
    pairs = _pair_ids(st)
    out: dict[str, list] = {}
    for r in st.q("SELECT * FROM decision ORDER BY id"):
        if (r["row"] or "") in NOT_DECISION or not is_human(r):
            continue
        t = canon(r["target"] or "", pairs)
        if t:
            out.setdefault(t, []).append(r)
    return out


def kind_of(st: Store, target: str) -> str:
    k, t = _split(target)
    if k != "stmt":
        return k
    ow = st.val("SELECT owner FROM stmt WHERE id = ?", int(t), default="") if t.isdigit() else ""
    if ow and st.val("SELECT 1 FROM exemplar WHERE id = ?", ow):
        return "xstmt"
    return "sstmt" if ow and st.val("SELECT 1 FROM scene WHERE code = ?", ow) else "stmt"


def value(st: Store, target: str, v: dict | None = None) -> dict | None:
    k, t = _split(target)
    if k == "db":
        r = st.one("SELECT rights FROM dbinfo WHERE db = ?", t)
        return {"이용 조건": r["rights"] or ""} if r else None
    if k == "source":
        r = st.one("SELECT level, period, extra FROM source WHERE key = ?", t)
        if r is None:
            return None
        ex = loads(r["extra"], {}) or {}
        out = {"자료 종류": r["level"] or "", "시기": r["period"] or ""}
        if sc := SOURCES.scope_of(r["level"] or "", ex):
            out["종류 덧붙임"] = sc
        if parts.parent_of(ex):
            out["원문 날짜"] = ex.get(parts.ORIG, "") or ""
        return out
    if k == "node":
        r = st.one("SELECT * FROM node WHERE id = ?", t)
        if r is None:
            return None
        return {"갈래": r["sub"] or "", "이름": r["name"] or "", "한자": r["hanja"] or "", "다른 이름": loads(r["alt"], []) or [],
                "시기": r["period"] or "", "원문 날짜": r["orig_date"] or "",
                "사전 연결": [d.get("key", "") for d in (loads(r["dict"], []) or [])],
                "상태": r["state"] or "", "합친 곳": r["replaced_by"] or ""}
    if k == "stmt" and t.isdigit():
        r = st.one("SELECT * FROM stmt WHERE id = ?", int(t))
        if r is None:
            return None
        ev = [[e["src"], e["passage"] or "", e["quote"] or "", e["kind"] or ""]
              for e in st.q("SELECT src, passage, quote, kind FROM stmt_ev WHERE stmt = ? ORDER BY kind, src, passage", r["id"])]
        return {"주어": r["s"], "관계": r["rel"], "목적어": r["o"], "층": r["layer"] or "", "요소": r["aspect"] or "",
                "맞음과 틀림": "틀림(뺌)" if r["state"] == "거부" else "맞음", "판정": r["judge"] or "",
                "일부만": r["broader"] or "", "시기": r["period"] or "", "원문 날짜": r["orig_date"] or "", "근거": ev}
    if k == "clash" and t.isdigit():
        r = st.one("SELECT * FROM clash WHERE id = ?", int(t))
        if r is None:
            return None
        two = st.q("SELECT id, layer, state FROM stmt WHERE id IN (?, ?)", r["a"], r["b"])
        lay = {x["id"]: x["layer"] for x in two}
        kd = ""
        if r["state"] == CLASH.DIFF and r["b"]:
            kd = CLASH.pair_kind(lay.get(r["a"]), lay.get(r["b"]))
            no = [x["id"] for x in two if x["state"] == "거부"]
            if no:
                kd = f"짝이 풀림(진술 {', '.join(map(str, sorted(no)))}이 틀림으로 빠짐)"
        return {"상태": r["state"] or "", "종류": kd, "진술": [x for x in (r["a"], r["b"]) if x]}
    if k == "exemplar":
        r = st.one("SELECT * FROM exemplar WHERE id = ?", t)
        if r is None:
            return None
        return {"의례": r["ritual"] or "", "때": r["period"] or "", "원문 날짜": r["orig_date"] or "",
                "사료": [x.get("key", "") for x in (loads(r["sources"], []) or [])], "승인": r["approval"] or golden.WAIT}
    if k == "scene":
        r = st.one("SELECT * FROM scene WHERE id = ?", t)
        if r is None:
            return None
        rep = ((v or {}).get("report") or {}).get("scenes", {}).get(t) or {}
        cells = {c: x["상태"] + (f"({x['까닭']})" if x["상태"] == "해당 없음" and x.get("까닭") else "")
                 for c, x in (rep.get("칸_자세히") or {}).items()}
        return {"묘사의 출처": r["desc_source"] or "", **WEAVE.value(r["extra"]), "누락": loads(r["missing"], []) or [], "누락 확인": r["missing_state"] or "",
                "장면칸": cells, "승인": r["approval"] or golden.WAIT}
    return None


def undecided(st: Store, target: str) -> str:
    k, t = _split(target)
    if k == "stmt" and t.isdigit():
        r = st.one("SELECT state, rel, judge, extra FROM stmt WHERE id = ?", int(t))
        if r is not None and (loads(r["extra"], {}) or {}).get("orphan"):
            return "다시 올린 묶음에서 빠져 남길지 거둘지 정하지 않음"
        if r is not None and r["state"] == "초안":
            return "맞음이나 틀림을 정하지 않음"
        if r is not None and r["rel"] == "ekc:depicts" and r["state"] != "거부" and not r["judge"]:
            return "판정을 정하지 않음"
    elif k == "source":
        ex = loads(st.val("SELECT extra FROM source WHERE key = ?", t, default=""), {}) or {}
        if not ex.get("사람") and str(st.val("SELECT what FROM decision WHERE target = ? AND row = 'A2' ORDER BY id DESC LIMIT 1",
                                             target, default="") or "").startswith("근거 자료 되돌림"):
            return "종류와 시기를 되돌려 기계 값만 남음"
    elif k == "db":
        if not st.val("SELECT rights FROM dbinfo WHERE db = ?", t):
            return "이용 조건을 정하지 않음"
    elif k == "node":
        s = st.val("SELECT state FROM node WHERE id = ?", t, default="")
        if s in ("초안", "제안"):
            return f"노드를 받을지 정하지 않음(지금 상태 {s})"
    elif k == "clash" and t.isdigit():
        if st.val("SELECT state FROM clash WHERE id = ?", int(t), default="") == CLASH.OPEN:
            return "어긋나는지 정하지 않음"
    elif k == "scene":
        r = st.one("SELECT missing_state, extra FROM scene WHERE id = ?", t)
        if r is not None:
            return ", ".join(x for x in ("" if r["missing_state"] == "확인" else "누락을 확인하지 않음",
                                         "" if (loads(r["extra"], {}) or {}).get("desc_check") else "묘사의 출처를 확인하지 않음") if x)
    return ""


def _value_tx(st: Store, target: str) -> dict | None:
    return value(st, target, view._build(st) if target.startswith("scene:") else None)


def digest(val) -> str:
    return hashlib.sha256(dumps(val).encode("utf-8")).hexdigest()[:16]


def changes(old: dict | None, new: dict | None) -> dict[str, list]:
    old, new = old or {}, new or {}
    return {k: [old.get(k), new.get(k)] for k in dict.fromkeys([*old, *new]) if old.get(k) != new.get(k)}


def about_choices(st: Store, target: str) -> list[str]:
    k, t = _split(target)
    xs = list(ABOUT.get(k, {}))
    if k == "node" and st.val("SELECT state FROM node WHERE id = ?", t) in ("합쳐짐", "버림"):
        return [MERGE]
    if k == "scene" and not WEAVE.is_woven(loads(st.val("SELECT extra FROM scene WHERE id = ?", t), {}) or {}):
        xs.remove(WOVEN)
    if k == "node" and st.val("SELECT 1 FROM exemplar WHERE event = ? OR node = ?", t, t):
        xs.remove("시기")
    return xs


def history(st: Store, target: str) -> list[dict]:
    return [_row(r) for r in st.q("SELECT * FROM second WHERE target = ? ORDER BY id", target)]


def _row(r) -> dict:
    return {**{k: r[k] for k in r.keys()}, "extra": loads(r["extra"], {}) or {}}


def effective(rows: list[dict]) -> list[dict]:
    off = {r["extra"].get(UNDONE) for r in rows if r["value"] == UNDO}
    return [r for r in rows if r["value"] != UNDO and r["id"] not in off] if off else rows


def last_of(rows: list[dict]) -> tuple[dict | None, list[dict]]:
    rows = effective(rows)
    k = next((i for i in range(len(rows) - 1, -1, -1) if rows[i]["value"] in VALUES), None)
    return (None, []) if k is None else (rows[k], [r for r in rows[k + 1:] if r["value"] == REJUDGE])


def state_of(last: dict | None, re: list[dict], dg: str, open_: str = "", named: dict | None = None) -> str:
    if last is None:
        return YET
    if last["value"] == ASKED:
        return ASKED
    if last["value"] == SUGGEST:
        return AGAIN if re and (re[-1]["why"] or last["digest"] != dg) else SUGGEST
    if last["value"] in DONE and (open_ or copied(named, last)):
        return AGAIN
    return last["value"] if last["digest"] == dg else AGAIN


def first_of(recs: list) -> list[str]:
    return list(dict.fromkeys(_nm(r["by"]) for r in recs if not is_judge(r["by"])))


def team_of(recs: dict[str, list]) -> list[str]:
    return sorted({x for rs in recs.values() for x in first_of(rs)})


def rejudgers(first: list[str], team: list[str], by: str) -> list[str]:
    return [x for x in first if x != _nm(by)] or [x for x in team if x != _nm(by)]


OPINION = "전문가의 의견"
TO_JUDGE = f"{OPINION}에 대한 수정 제안"


def _named_all(st: Store) -> dict:
    x = loads(st.meta("second_to"), {})
    return x if isinstance(x, dict) else {}


def _named(x, team: list[str]) -> dict | None:
    if not isinstance(x, dict) or not isinstance(x.get("who"), str) or not among(x["who"], team) or not isinstance(x.get("why", ""), str):
        return None
    n = x.get("after")
    if n is not None and (type(n) is not int or n < 1):
        return None
    return {"who": _nm(x["who"]), "why": x.get("why", "").strip(), "after": n or 0}


def named_of(st: Store, target: str, team: list[str]) -> dict | None:
    return _named(_named_all(st).get(target), team)


def copied(named: dict | None, last: dict | None) -> bool:
    return bool(named and named["after"] and last and is_judge(last["by"]) and last["id"] <= named["after"])


def to_judge(named: dict | None, by: str) -> bool:
    return bool(named and named["after"] and judge_name() and not is_judge(by))


def sug_to_judge(st: Store, target: str, by: str) -> bool:
    return to_judge(named_of(st, target, team_of(records(st))), by)


def rejudge_who(st: Store, target: str, by: str) -> list[str]:
    recs = records(st)
    if to_judge(named_of(st, target, team_of(recs)), by):
        return []
    return rejudgers(first_of(recs.get(target, [])), team_of(recs), by)


def _experts_extra(st: Store) -> dict[str, str]:
    x = loads(st.meta("second_expert"), {})
    return {str(k): str(y) for k, y in x.items()} if isinstance(x, dict) else {}


def note_of(st: Store, i: dict) -> str:
    xs = loads(st.meta("second_note"), {})
    x = xs.get(i["t"]) if isinstance(xs, dict) else None
    return str(x.get("글") or "").strip() if isinstance(x, dict) and x.get("지문") == i["digest"] else ""


def assign(i: dict, doubted=(), extra: dict[str, str] | None = None) -> tuple[list[str], str]:
    last, first, team, j, named = i["last"], i["first"], i["team"], judge_name(), i.get("named")
    by = _nm(last["by"]) if last else ""
    if i["state"] in DONE:
        return [], ""
    if i["state"] == ASKED:
        return [], WAIT_FIX
    if i["state"] == SUGGEST:
        if to_judge(named, by):
            return [j], TO_JUDGE
        re_ = rejudgers(first, team, by)
        return (re_, "") if re_ else ([j] if j else [], "재판정할 연구진이 없음")
    if last and last["value"] == SUGGEST and by != j and (by not in first or (named and by == named["who"])):
        return [by], ""
    if named and not (last and (last["value"] in (HOLD, SUGGEST) or (named["after"] and by == j and not copied(named, last)))):
        return [named["who"]], named["why"]
    whys = []
    if last and by == j:
        whys.append("보류해 둔 것" if i["state"] == HOLD else "수정 제안에 답이 옴" if last["value"] == SUGGEST else "값이 바뀌어 다시 확인")
    elif last and last["value"] == HOLD:
        whys.append("넘겨받음")
    if i["t"] in doubted:
        whys.append("의심이 붙었던 것")
    if (extra or {}).get(i["t"]):
        whys.append(extra[i["t"]])
    left = [x for x in team if x not in first]
    if not left and not whys:
        whys.append("두 사람이 모두 손댐" if len(first) > 1 else "1차 판정하지 않은 연구진이 없음")
    if whys:
        return [j] if j else [], ", ".join(whys)
    return ([by] if by in left else left), ""


def can_save(i: dict, by: str) -> str:
    if not judge_name():
        return "2차 판정 담당자가 아직 정해지지 않아 저장할 수 없습니다(설정 파일의 [site] second_judge)"
    if is_judge(by):
        return ""
    me, last = _nm(by), i["last"]
    if not me or me not in i["team"]:
        return f"2차 판정은 {judge_word('과/와')} 1차 판정을 한 연구진만 저장합니다"
    if me in i["first"] and not (i.get("named") and i["named"]["who"] == me):
        return "자기가 1차 판정한 것은 다른 사람이 2차 판정합니다"
    if last and _nm(last["by"]) != me:
        if last["value"] == SUGGEST:
            return f"{last['by']}님의 수정 제안이 걸려 있어, " + (f"확인도 {judge_word('이/가')} 합니다" if is_judge(last["by"]) else f"확인은 제안한 사람이나 {judge_word('이/가')} 합니다")
        if last["value"] == ASKED:
            return f"{last['by']}님이 어떻게 고칠지 적어 두어 값에 반영하기를 기다립니다"
        if i["state"] in DONE:
            return f"{last['by']}님이 이미 2차 판정을 마쳤습니다. 다시 볼 까닭이 있으면 {judge_word()}에게 알립니다"
    return ""


def answered(rows: list[dict], by: str) -> bool:
    for k, r in enumerate(rows):
        if r["value"] == SUGGEST and _nm(r["by"]) == _nm(by):
            re_ = []
            for x in rows[k + 1:]:
                if x["value"] != REJUDGE:
                    break
                re_.append(x)
            if re_ and (re_[-1]["why"] or re_[-1]["digest"] != r["digest"]):
                return True
    return False


def choices(i: dict, by: str) -> tuple[str, ...]:
    if can_save(i, by):
        return ()
    if is_judge(by):
        return EXPERT
    return tuple(x for x in TEAM if x != SUGGEST or not answered(i["hist"], by))


def can_undo(i: dict, by: str) -> int:
    r = i["last"]
    return r["id"] if r and not i["re"] and r["value"] != FIX and _nm(r["by"]) == _nm(by) else 0


def can_edit(i: dict, by: str) -> bool:
    return is_judge(by) and i["state"] in (REVIEW, ASKED) and bool(can_undo(i, by))


def _my_sug(i: dict, who: str) -> bool:
    return bool(i["last"]) and i["last"]["value"] == SUGGEST and _nm(i["last"]["by"]) == _nm(who)


def mine(bd: list[dict], who: str) -> dict[str, list[dict]]:
    return {"볼_것": [i for i in live(bd) if among(who, i["who"]) and not i["open"] and not _my_sug(i, who) and (i["state"] != SUGGEST or is_judge(who))],
            "온_제안": [i for i in bd if i["state"] == SUGGEST and i["fold"] != WEAVE.REPLACED and among(who, i["who"]) and not is_judge(who)],
            "낸_제안": [i for i in live(bd) if any(r["value"] == SUGGEST and _nm(r["by"]) == _nm(who) for r in i["hist"])]}


def sug_state(i: dict, who: str) -> str:
    if i["state"] in DONE:
        return ENDED
    if _my_sug(i, who):
        return WAITING if i["state"] == SUGGEST or i["open"] else ANSWERED if among(who, i["who"]) else MOVING
    return PASSED if i["last"] and i["last"]["value"] == HOLD and _nm(i["last"]["by"]) == _nm(who) else MOVING


def my_count(bd: list[dict], who: str) -> int:
    m = mine(bd, who)
    return len(m["볼_것"]) + len(m["온_제안"]) + sum(sug_state(i, who) == ANSWERED for i in m["낸_제안"])


_cache: dict = {}
_lock = threading.Lock()


def board(st: Store, v: dict) -> list[dict]:
    rev = st.rev()
    extra = _experts_extra(st)
    to = _named_all(st)
    key = (str(st.path), rev, judge_name(), dumps(extra), dumps(to))
    with _lock:
        if _cache.get("key") == key:
            return _cache["v"]
    recs = records(st)
    hist: dict[str, list[dict]] = {}
    for r in st.q("SELECT * FROM second ORDER BY id"):
        hist.setdefault(r["target"], []).append(_row(r))
    hist = {t: xs for t, rs in hist.items() if (xs := effective(rs))}
    order, fold, team = list(KINDS), WEAVE.folded(st), team_of(recs)
    doubted = {r["target"] for r in st.q("SELECT DISTINCT target FROM doubt WHERE COALESCE(key, '') NOT LIKE ?", acts.SECOND_KEY + "%")}
    out = []
    for t in {t for t, rs in recs.items() if first_of(rs)} | set(hist):
        val = value(st, t, v)
        if val is None:
            continue
        last, re_ = last_of(hist.get(t, []))
        dg, open_, named = digest(val), undecided(st, t), _named(to.get(t), team)
        out.append({"t": t, "kind": kind_of(st, t), "recs": recs.get(t, []), "last": last, "re": re_, "value": val,
                    "digest": dg, "open": open_, "fold": fold.get(t, ""), "state": state_of(last, re_, dg, open_, named), "named": named,
                    "hist": hist.get(t, []), "first": first_of(recs.get(t, [])), "team": team})
        out[-1]["who"], out[-1]["why"] = assign(out[-1], doubted, extra)

    def place(i):
        tid = _split(i["t"])[1]
        return bool(i["fold"]), order.index(i["kind"]), (int(tid), "") if tid.isdigit() else (0, tid)
    out.sort(key=place)
    for n, i in enumerate(out, 1):
        i["n"] = n
    if v.get("_rev") == rev == st.rev():
        with _lock:
            _cache.update(key=key, v=out)
    return out


def live(bd: list[dict]) -> list[dict]:
    return [i for i in bd if not i["fold"]]


def gone(st: Store, bd: list[dict]) -> list[dict]:
    have = {i["t"] for i in bd}
    out: dict[str, list[dict]] = {}
    for r in st.q("SELECT * FROM second ORDER BY id"):
        if r["target"] not in have:
            out.setdefault(r["target"], []).append(_row(r))
    return [xs[-1] for t in sorted(out) if (xs := effective(out[t]))]


FINAL = "최종본"


def final(bd: list[dict], v: dict) -> str:
    bd = live(bd)
    if not finished(counts(i["state"] for i in bd)):
        return ""
    if any(i["value"].get("승인") == golden.WAIT for i in bd):
        return "승인 대기인 사료 기준이나 씬이 있어"
    if any(how == WEAVE.WAITING for how in v["seats"].values()):
        return "새 씬으로 아직 바꾸지 않은 씬이 있어"
    ok = [i["t"][6:] for i in bd if i["kind"] == "scene" and i["value"]["승인"] == golden.OK]
    if not ok:
        return "승인된 씬이 없어"
    if any(view.scene_unmet(v, s) for s in ok):
        return "승인된 씬에 채우지 못한 받아들임 조건(사료 기준의 거부 등)이 있어"
    return FINAL


def state_map(st: Store, v: dict) -> dict[str, str]:
    return {i["t"]: i["state"] for i in board(st, v)}


def counts(states) -> dict[str, int]:
    xs = list(states)
    return {s: sum(1 for x in xs if x == s) for s in STATES}


def finished(c: dict[str, int]) -> bool:
    n = sum(c.values())
    return n > 0 and sum(c[s] for s in DONE) == n


def tally(bd: list[dict]) -> list[dict]:
    out = {x: {"who": x, "done": 0, "all": 0, "ask": 0, "wait": 0} for x in ([judge_name()] if judge_name() else []) + (bd[0]["team"] if bd else [])}

    def row(x: str) -> dict:
        return out.setdefault(x, {"who": x, "done": 0, "all": 0, "ask": 0, "wait": 0})
    for i in live(bd):
        end = i["state"] in DONE
        r = row(_nm(i["last"]["by"]) if end or i["state"] in (SUGGEST, ASKED) else _nm(i["who"][0]) if len(i["who"]) == 1 else "")
        r["all"] += 1
        r["done"] += end
        r["wait"] += i["state"] == ASKED
        if i["state"] == SUGGEST:
            for x in i["who"]:
                row(_nm(x))["ask"] += 1
    return sorted(out.values(), key=lambda r: not r["who"])


def count_text(c: dict[str, int]) -> str:
    return ", ".join(f"{s} {n}" for s, n in c.items() if n)


def suggestions(st: Store, v: dict) -> list[dict]:
    if st.val("SELECT 1 FROM second WHERE value = ? LIMIT 1", SUGGEST) is None:
        return []
    return [i for i in board(st, v) if i["state"] == SUGGEST and i["fold"] != WEAVE.REPLACED and not to_judge(i["named"], i["last"]["by"])]


def _names(st: Store, text: str) -> str:
    def one(m):
        n = st.val("SELECT name FROM node WHERE id = ?", m.group(0), default="")
        return f"{n}({m.group(0)})" if n else m.group(0)
    return re.sub(r"(?<![A-Za-z0-9-])[A-Z]\d{2,4}(?![0-9-])", one, text)


def _blocks(st: Store, v: dict) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for r in st.q("SELECT id FROM exemplar WHERE approval = ? ORDER BY id", golden.OK):
        out[f"exemplar:{r['id']}"] = acts.exemplar_blocks(st, r["id"])
    for r in st.q("SELECT id, missing_state, extra FROM scene WHERE approval = ? ORDER BY id", golden.OK):
        why = view.scene_unmet(v, r["id"])
        if r["missing_state"] != "확인":
            why.append("누락을 확인하지 않음")
        if not (loads(r["extra"], {}) or {}).get("desc_check"):
            why.append("묘사의 출처를 사람이 확인하지 않음")
        out[f"scene:{r['id']}"] = why
    return out


def _worse(now_: list[str], old: list[str]) -> list[str]:
    def parse(x):
        return [int(n) for n in re.findall(r"\d+(?=개|건)", x)], set(re.findall(r"[\w:-]+", re.sub(r"\d+(?=개|건)", "", x)))
    was = [parse(x) for x in old]
    return [x for x in now_ for n, w in [parse(x)]
            if not any(w <= w0 and len(n) == len(n0) and all(a <= b for a, b in zip(n, n0)) for n0, w0 in was)]


def title_of(st: Store, key: str) -> str:
    tab, oid = _split(key)
    t = st.val(f"SELECT title FROM {'exemplar' if tab == 'exemplar' else 'scene'} WHERE id = ?", oid, default="") or oid
    return f"{'사료 기준' if tab == 'exemplar' else '씬'} '{t}'"


class _Keep:

    def __init__(self, st: Store, c):
        self.st, self.c = st, c
        self.blocks = _blocks(st, view._build(st))
        self.dg = acts.approved_digests(st.q)

    def close(self, by: str, force: str, memo: str, more=()) -> dict:
        st = self.st
        v = view._build(st)
        broken: dict[str, list[str]] = {}
        for tab in ("exemplar", "scene"):
            now_ = _blocks(st, v)
            for k in [k for k in now_ if k.startswith(tab + ":") and k in self.blocks]:
                new = _worse(now_[k], self.blocks[k])
                if new:
                    broken[k] = [_names(st, x) for x in new]
                    acts._reopen(self.c, tab, _split(k)[1], by, memo)
            if broken and tab == "exemplar":
                v = view._build(st)
        if broken and force != digest(broken):
            txt = " / ".join(f"{title_of(st, k)}: {', '.join(x)}" for k, x in broken.items())
            raise NeedForce(f"아직 저장하지 않았습니다. 이대로 고치면 승인 조건이 깨집니다. {txt}. 그래도 고치려면 '그래도 저장'을 골라 "
                            f"다시 저장합니다. 그러면 이 승인은 승인 대기로 돌아갑니다", digest(broken), broken)
        dg1 = acts.approved_digests(st.q)
        return {"승인 유지": sorted((set(more) & set(dg1)) | {k for k in dg1 if self.dg.get(k) != dg1[k]}),
                "승인 대기로": sorted(broken)}


def _has(e: dict, *ks: str) -> bool:
    return any(str(e.get(k) or "").strip() for k in ks)


def _fix_stmt(st: Store, sid: int, e: dict, by: str, why: str) -> None:
    r = st.one("SELECT * FROM stmt WHERE id = ?", sid)
    own = [x["src"] for x in st.q("SELECT src FROM stmt_ev WHERE stmt = ? AND kind = '근거' ORDER BY src", sid)]
    for x in e.get("ev_del") or []:
        try:
            src, pas, kind = json.loads(x)
        except (ValueError, TypeError):
            raise ActError("뺄 근거를 다시 고릅니다")
        acts.evidence(st, sid, str(src), str(pas), "", by, remove=True, kind=str(kind), memo=why)
    if _has(e, "ev_src", "ev_passage", "ev_quote"):
        src, pas, quote = (str(e.get(k) or "").strip() for k in ("ev_src", "ev_passage", "ev_quote"))
        if src and st.val("SELECT 1 FROM source WHERE key = ?", src) is None:
            raise ActError(f"근거목록에 없는 키입니다: {src}. 근거목록 찾기에서 키를 복사해 붙여 넣습니다")
        if pas and quote:
            flat = TN.flat(st.val("SELECT text FROM passage WHERE id = ?", pas, default="") or "")[0]
            ps = [TN.key(x) for x in re.split(r"…|\.\.\.", quote) if TN.key(x)]
            if flat and not (ps and all(x in flat for x in ps)):
                raise ActError("적은 인용이 그 면의 글에 없습니다. 원문 글자를 그대로 옮겨 적습니다")
        if pas and not src:
            src = next((k for k in own if parts.covers(st, k, pas, quote)), "")
        acts.evidence(st, sid, src, pas, quote, by, memo=why)
    was = r["state"] != "거부"
    if e.get("ok", "1" if was else "0") != "1":
        if was:
            acts.confirm(st, sid, False, by, why)
        return
    rel, layer = str(e.get("rel") or "").strip(), str(e.get("layer") or "").strip()
    if not was or (r["state"] == "초안" and r["rel"] != "ekc:depicts") or (loads(r["extra"], {}) or {}).get("orphan") or (rel and rel != r["rel"]) or (layer and layer != (r["layer"] or "")):
        acts.confirm(st, sid, True, by, why, rel, layer)
    jv, bro = str(e.get("judge") or "").strip(), e.get("broader") == "1"
    if r["rel"] == "ekc:depicts" and bro and not jv and not r["broader"]:
        raise ActError("판정을 고르지 않으면 '근거가 일부만 말함'은 표시할 수 없습니다. 판정을 함께 고릅니다")
    if r["rel"] == "ekc:depicts" and jv and (jv != (r["judge"] or "") or bro != bool(r["broader"])):
        acts.judge(st, sid, jv, by, why, bro)
    j = st.val("SELECT judge FROM stmt WHERE id = ?", sid, default="")
    if j in acts.EV_NEEDED and not acts.judge_ev_count(st.q, sid):
        raise ActError(f"이렇게 고치면 판정 '{j}'에 쓴 근거가 하나도 남지 않습니다. 맞는 근거를 함께 더하거나 판정을 '근거 없음'으로 함께 고칩니다")


def _same_date(a, b) -> bool:
    return edtf.normalize((a or "").strip()) == edtf.normalize((b or "").strip())


def _fix_node(st: Store, nid: str, e: dict, by: str, why: str) -> None:
    r = st.one("SELECT * FROM node WHERE id = ?", nid)
    if r["state"] in ("합쳐짐", "버림"):
        raise ActError("합쳐졌거나 버린 노드는 값으로 고칠 수 없습니다. 따로 되살리거나 나눈 뒤 고친 값 없이 닫습니다")
    if e.get("sub") and e["sub"] != (r["sub"] or ""):
        acts.node_class(st, nid, e["sub"], by, why)
    if any(k in e for k in ("name", "hanja", "alt")):
        alt = [x.strip() for x in re.split(r"[,;\n]", str(e["alt"])) if x.strip()] if "alt" in e else None
        acts.node_edit(st, nid, by, name=e.get("name"), hanja=e.get("hanja"), alt=alt, memo=why)
    if "period" in e:
        od = e.get("orig_date")
        if not _same_date(e["period"], r["period"]) or (od is not None and od.strip() != (r["orig_date"] or "")):
            acts.node_period(st, nid, e["period"], od, by, why)


def _fix_scene(st: Store, sid: str, e: dict, by: str, why: str) -> None:
    r = st.one("SELECT * FROM scene WHERE id = ?", sid)
    if e.get("desc_source") and e["desc_source"] != (r["desc_source"] or ""):
        acts.set_desc_source(st, sid, e["desc_source"], by, why)
    ex = loads(r["extra"], {}) or {}
    if WEAVE.is_woven(ex):
        return WEAVE.fix(st, sid, e, by, why)
    cur, mev, morig = loads(r["missing"], []) or [], ex.get("missing_ev") or {}, ex.get("missing_orig") or {}
    keep = [x for x in cur if x in e["miss_keep"]] if "miss_keep" in e else cur
    add = [x for x in (e.get("miss_add") or []) if any((x.get(k) or "").strip() for k in ("text", "src", "quote"))]
    if keep == cur and not add:
        return
    judged = [{"text": x, "choice": "miss" if x in keep else "none", "src": (mev.get(x) or {}).get("src", ""),
               "quote": (mev.get(x) or {}).get("quote", ""), "orig": morig.get(x, "")} for x in cur]
    acts.set_missing(st, sid, [], by, why, judged, add)


def _fix_clash(st: Store, cid: int, e: dict, by: str, why: str) -> None:
    r = st.one("SELECT * FROM clash WHERE id = ?", cid)
    want = e.get("state") or r["state"]
    if want == r["state"]:
        return
    if want not in (CLASH.SAME, CLASH.DIFF):
        raise ActError(f"모르는 값: {want}")
    if r["kind"] != "사람":
        acts.clash_decide(st, r["a"], r["b"], want, by, why)
    elif want == CLASH.SAME:
        acts.clash_close(st, cid, by, why)
    else:
        try:
            src, pas = json.loads(e.get("ev") or "")
        except (ValueError, TypeError):
            raise ActError("근거가 서로 다름으로 고치려면 떼어 낼 근거와 그 근거가 말하는 대상을 고릅니다")
        acts.clash_split(st, cid, str(src), str(pas), str(e.get("node") or ""), by, why)


def _apply(st: Store, target: str, e: dict, by: str, why: str) -> list[str]:
    k, t = _split(target)
    if k == "stmt":
        _fix_stmt(st, int(t), e, by, why)
    elif k == "node":
        _fix_node(st, t, e, by, why)
    elif k == "source":
        r = st.one("SELECT level, period, extra FROM source WHERE key = ?", t)
        od = e.get("orig_date")
        ex = loads(r["extra"], {}) or {}
        lv, pr = e.get("level") or r["level"] or "", e.get("period", r["period"] or "")
        sc = None
        if lv != (r["level"] or "") or not _same_date(pr, r["period"]) \
                or (sc and sc != SOURCES.scope_of(lv, ex)) \
                or (od is not None and od.strip() != (ex.get(parts.ORIG) or "")):
            acts.check_source(st, t, lv, pr, by, why, od, sc)
    elif k == "db":
        if e.get("rights") and e["rights"] != (st.val("SELECT rights FROM dbinfo WHERE db = ?", t) or ""):
            acts.set_rights(st, t, e["rights"], by, why)
    elif k == "exemplar":
        r = st.one("SELECT period, orig_date FROM exemplar WHERE id = ?", t)
        od = e.get("orig_date")
        if "period" in e and (not _same_date(e["period"], r["period"]) or (od is not None and od.strip() != (r["orig_date"] or ""))):
            return acts.set_period(st, t, e["period"], od, by, why, keep_approval=True)["kept"]
    elif k == "scene":
        _fix_scene(st, t, e, by, why)
    elif k == "clash":
        _fix_clash(st, int(t), e, by, why)
    return []


def _what(head: str, info: dict) -> str:
    return (head + ("(승인은 유지함)" if info.get("승인 유지") else "")
            + ("(승인 조건이 깨져 승인 대기로 돌린 것 있음)" if info.get("승인 대기로") else ""))


def _put(c, target: str, val: str, why: str, by: str, cur: dict, was: str, what: str, fix: str = "", **more) -> int:
    more = {k: x for k, x in more.items() if x}
    rid = c.execute("INSERT INTO second(target, value, fix, why, by, at, digest, extra) VALUES(?,?,?,?,?,?,?,?)",
              (target, val, fix, why, by, now(), digest(cur), dumps({"값": cur, **more}))).lastrowid
    Store.log(c, by, SECOND_ROW, target, what, {"2차 판정": was},
              {"2차 판정": AGAIN if val == REJUDGE else val, **({"고칠 값": fix} if fix else {}), **more}, memo=why)
    return rid


def _sync_mark(st: Store, c, target: str) -> None:
    rows = history(st, target)
    ids = {r["extra"].get(MARK) for r in rows if r["value"] == REVIEW}
    if not ids:
        return
    mine = next((r for r in reversed(effective(rows)) if r["value"] in VALUES and is_judge(r["by"])), None)
    keep = mine["extra"].get(MARK) if mine and mine["value"] == REVIEW else 0
    for d in ids - {keep}:
        c.execute("DELETE FROM doubt WHERE id = ? AND key = ?", (d, f"{acts.SECOND_KEY}{d}"))
    if keep and c.execute("SELECT 1 FROM doubt WHERE id = ?", (keep,)).fetchone() is None:
        c.execute("INSERT INTO doubt(id, key, target, text, by, at, state, answer, answered_by) VALUES(?,?,?,?,?,?,?,?,?)",
                  (keep, f"{acts.SECOND_KEY}{keep}", target, f"2차 판정에서 '{REVIEW}'를 고름", mine["by"], mine["at"], acts.DOUBT_LEFT, mine["why"], mine["by"]))


def save(st: Store, target: str, val: str, by: str, why: str = "", fix: str = "", about: str = "", seen: str = "", over: bool = False) -> int:
    expert = is_judge(by)
    if val == FIX and (expert or not judge_name()):
        raise ActError("직접 수정은 어떻게 고칠지 글로 적습니다. 화면을 새로 열고 적습니다")
    if val in (FIX, ASKED, REVIEW) and judge_name() and not expert:
        raise ActError(f"{'전문가 검수 필요는' if val == REVIEW else '직접 수정은'} {judge_word()}만 합니다. 고쳐야 하면 수정 제안으로 적습니다")
    if val not in (EXPERT if expert else (*TEAM, REVIEW, ASKED)):
        raise ActError(f"{', '.join('직접 수정' if x == ASKED else x for x in (EXPERT if expert else TEAM))} 가운데 하나를 고릅니다")
    why = "" if val == ASKED else _limit(why, {AGREE: "메모", REVIEW: "사유"}.get(val, "까닭"))
    fix = _limit(fix, "고칠 값" if val == SUGGEST else "어떻게 고칠지 적는 글") if val in (SUGGEST, ASKED) else ""
    ch = about_choices(st, target) if val == SUGGEST else []
    if ch and about not in ch:
        raise ActError("무엇에 대한 제안인지 고릅니다")
    if val == ASKED and not fix:
        raise ActError("직접 수정에는 어떻게 고칠지 꼭 적습니다")
    if val not in (AGREE, ASKED) and not why:
        raise ActError(f"{val}에는 {'사유를' if val == REVIEW else '까닭을'} 꼭 적습니다")
    with st.atomic() as c:
        rows, recs = effective(history(st, target)), records(st)
        cur = _value_tx(st, target)
        first = first_of(recs.get(target, []))
        last, re_ = last_of(rows)
        if cur is None or not (rows or first):
            raise ActError(can_save({"last": None, "first": [], "team": team_of(recs)}, by) or "2차 판정의 대상이 아닙니다(1차 판정이 없거나 지금은 없는 것)")
        named = named_of(st, target, team_of(recs))
        was = state_of(last, re_, digest(cur), undecided(st, target), named)
        i = {"last": last, "first": first, "team": team_of(recs), "state": was, "hist": rows, "named": named}
        if no := can_save(i, by):
            raise ActError(no)
        if seen and seen != digest(cur):
            raise Stale("이 화면을 연 뒤 값이 바뀌었습니다. 지금 값을 다시 보고 고릅니다")
        used = not expert and answered(rows, by)
        if val == SUGGEST and used:
            raise ActError(f"이 제안은 이미 한 번 오갔습니다. 지금 값이 맞으면 동의하고, 아니면 까닭을 적어 '{judge_word()}에게 넘김'을 고릅니다")
        over = val == HOLD and not expert and (over or used)
        if val in DONE and undecided(st, target):
            raise ActError(f"1차에서 아직 정하지 않았거나 되돌린 값입니다({undecided(st, target)}). 1차에서 다시 정한 뒤에 {'동의할' if val == AGREE else f'{REVIEW}를 고를'} 수 있습니다")
        if was == val and _nm(last["by"]) == _nm(by) and over == bool(last["extra"].get(OVER)) and (last["why"], last["fix"], last["extra"].get("무엇에 대한") or "") == (why, fix, about if ch else ""):
            return 0
        mark = Store.new_id(c, "doubt") if val == REVIEW else 0
        rid = _put(c, target, val, why, by, cur, was, f"2차 판정: {val}" + (f"({PASSED})" if over else ""), fix, **{OVER: over}, **({"무엇에 대한": about} if ch else {}), **{MARK: mark})
        _sync_mark(st, c, target)
    return rid


def undo(st: Store, target: str, rid: int, by: str) -> str:
    def already(rows: list[dict]) -> str:
        done = any(r["value"] == UNDO and r["extra"].get(UNDONE) == rid and _nm(r["by"]) == _nm(by) for r in rows)
        return next((r["value"] for r in rows if r["id"] == rid), "") if done else ""
    if val := already(history(st, target)):
        return val
    with st.atomic() as c:
        rows = history(st, target)
        if val := already(rows):
            return val
        last, re_ = last_of(rows)
        if last is None or last["id"] != rid:
            raise ActError("그 뒤에 다른 판정이 적혀 되돌릴 수 없습니다. 지금 상태를 다시 봅니다")
        if _nm(last["by"]) != _nm(by):
            raise ActError("자기가 적은 2차 판정만 되돌립니다")
        if last["value"] == FIX:
            raise ActError("직접 수정은 이미 값에 반영한 것이라 되돌리지 않습니다. 다시 고칠 것이 있으면 새로 적습니다")
        if re_:
            raise ActError("이미 재판정한 수정 제안이라 되돌리지 않습니다. 답을 보고 동의하거나 다시 판정합니다")
        cur = _value_tx(st, target)
        if cur is None:
            raise ActError("지금은 없는 대상이라 되돌릴 수 없습니다")
        dg, open_, named = digest(cur), undecided(st, target), named_of(st, target, team_of(records(st)))
        now_ = state_of(*last_of([r for r in rows if r["id"] != rid]), dg, open_, named)
        c.execute("INSERT INTO second(target, value, fix, why, by, at, digest, extra) VALUES(?,?,'','',?,?,?,?)",
                  (target, UNDO, by, now(), dg, dumps({UNDONE: rid})))
        Store.log(c, by, SECOND_ROW, target, f"2차 판정 되돌림: {last['value']}", {"2차 판정": state_of(last, re_, dg, open_, named)}, {"2차 판정": now_, UNDONE: rid})
        _sync_mark(st, c, target)
    return last["value"]


EDIT_KEYS = {"stmt": ("ok", "rel", "layer", "judge", "broader", "ev_del", "ev_src", "ev_passage", "ev_quote"),
             "node": ("sub", "name", "hanja", "alt", "period", "orig_date"), "source": ("level", "scope", "period", "orig_date"), "db": ("rights",),
             "exemplar": ("period", "orig_date"), "clash": ("state", "ev", "node"),
             "scene": ("desc_source", "miss_keep", "miss_add", "w_drop", "w_add", "w_el", "w_asp", "w_sents", "w_miss")}


class _Preview(Exception):
    pass


def asked(st: Store) -> list[dict]:
    out, v = [], None
    for r in st.q("SELECT DISTINCT target FROM second WHERE value = ?", ASKED):
        t = r["target"]
        last, _ = last_of(history(st, t))
        if last is None or last["value"] != ASKED:
            continue
        if t.startswith("scene:") and v is None:
            v = view.build(st)
        out.append({"t": t, "id": last["id"], "by": last["by"], "at": last["at"], "text": last["fix"], "was": last["extra"].get("값") or {}, "value": value(st, t, v)})
    return sorted(out, key=lambda x: x["id"])


def _filled(st: Store, target: str, e: dict) -> dict:
    k, t = _split(target)
    if not isinstance(e, dict) or not e:
        raise ActError("고칠 칸이 없습니다")
    if bad := [x for x in e if x not in EDIT_KEYS.get(k, ())]:
        raise ActError(f"이 대상에 없는 칸입니다: {', '.join(map(str, bad))}. 쓸 수 있는 칸: {', '.join(EDIT_KEYS.get(k, ()))}")
    e = dict(e)
    for x in ("ok", "broader"):
        if x in e:
            e[x] = "1" if str(e[x]) in ("1", "True") else "0" if x == "ok" else ""
    if "ev_del" in e:
        e["ev_del"] = [x if isinstance(x, str) else json.dumps(x, ensure_ascii=False) for x in e["ev_del"]]
    if isinstance(e.get("ev"), list):
        e["ev"] = json.dumps(e["ev"], ensure_ascii=False)
    if isinstance(e.get("alt"), list):
        e["alt"] = ", ".join(e["alt"])
    if k == "stmt" and ("judge" in e or "broader" in e):
        r = st.one("SELECT judge, broader FROM stmt WHERE id = ?", int(t))
        e.setdefault("judge", r["judge"] or "")
        e.setdefault("broader", "1" if r["broader"] else "")
    return e


def reflect(st: Store, target: str, rid: int, edits: dict | None = None, note: str = "", force: str = "", dry: bool = False) -> dict:
    out: dict = {}
    try:
        with st.atomic() as c:
            last, _ = last_of(history(st, target))
            if last is None or last["value"] != ASKED:
                raise ActError("반영을 기다리는 직접 수정이 아닙니다(이미 반영했거나, 되돌렸거나, 다른 판정이 적힘)")
            if last["id"] != rid:
                raise ActError(f"그 뒤 글을 다시 적었습니다(지금 번호 {last['id']}). 새 글을 읽고 다시 합니다")
            by, note = last["by"], _limit(note, "적는 글")
            cur, info = _value_tx(st, target), {}
            if edits is None:
                new, chg = cur, changes(last["extra"].get("값"), cur)
            else:
                if cur is None:
                    raise ActError("지금은 없는 대상이라 고칠 수 없습니다. 고친 값 없이 닫습니다")
                e, open_was = _filled(st, target, edits), undecided(st, target)
                k = _Keep(st, c)
                n0 = c.execute("SELECT COALESCE(MAX(id), 0) FROM decision").fetchone()[0]
                kept = _apply(st, target, e, by, "적은 글대로 고침")
                c.execute("UPDATE decision SET memo = '' WHERE id > ?", (n0,))
                new = _value_tx(st, target)
                if new is None:
                    raise ActError("이 수정으로 대상이 없어집니다. 따로 고친 뒤 고친 값 없이 닫습니다")
                if new == cur and not (open_was and not undecided(st, target)):
                    raise ActError(NO_CHANGE)
            if new is not None and (left := undecided(st, target)):
                raise ActError(f"정하지 않은 것이 남아 끝낼 수 없습니다({left}). 함께 정합니다")
            if edits is not None:
                info = k.close(by, force, f"2차 판정의 직접 수정({target})으로 승인 조건이 깨짐", kept)
                new = _value_tx(st, target)
                chg = changes(cur, new)
            _put(c, target, FIX, BY_AGENT + (f". {note}" if note else ""), by, new or {}, ASKED, _what(f"2차 판정: {FIX}({BY_AGENT})", info),
                 **{"반영": rid, "바뀐 값": chg, **info})
            out = {"바뀐 값": chg, "없어짐": new is None, "승인 유지": [], "승인 대기로": [], **info}
            if dry:
                raise _Preview
    except _Preview:
        pass
    return out


def act_targets(st: Store, act: str, f: dict) -> tuple[list[str], list[str]]:
    g = lambda k: str(f.get(k) or "").strip()
    if act in ("judge", "confirm", "ev_add", "ev_del", "ev_add_many"):
        return [f"stmt:{g('stmt')}"], []
    if act in ("node_edit", "node_class", "node_state", "node_dict", "node_period", "merge", "unmerge"):
        to = (g("into_t") or g("into")) if act == "merge" else \
            st.val("SELECT replaced_by FROM node WHERE id = ? AND state = '합쳐짐'", g("node"), default="") if act == "unmerge" else ""
        return [f"node:{g('node')}"], ([f"node:{to}"] if to else [])
    if act == "doubt_merge":
        return [f"node:{k[2:]}" for k, x in f.items() if k.startswith("m_") and x == "1" and k[2:] != g("keep")], [f"node:{g('keep')}"]
    if act in ("source_check", "part_remove"):
        return [f"source:{g('key')}"], []
    if act == "rights":
        return [f"db:{g('db')}"], []
    if act in ("set_period", "approve_x"):
        r = st.one("SELECT event, node FROM exemplar WHERE id = ?", g("xid")) if act == "set_period" else None
        return [f"exemplar:{g('xid')}"], [f"node:{x}" for x in ((r["event"], r["node"]) if r else ()) if x]
    if act in ("desc_source", "missing", "cell", "weave_drop", "weave_add", "weave_text", "weave_missing"):
        return [f"scene:{g('scene')}"], []
    if act == "approve_s":
        return [f"scene:{g('sid')}"], []
    if act in ("clash_close", "clash_split"):
        return [f"clash:{g('clash')}"], []
    if act == "clash_decide" and g("a").isdigit() and g("b").isdigit():
        a, b = sorted((int(g("a")), int(g("b"))))
        t = canon_of(st, f"pair:{a}-{b}")
        return [t] if t else [], []
    if act == "second_keep":
        return [g("target")], []
    return [], []


def waiting(st: Store, target: str) -> tuple[dict, list[dict]] | None:
    last, re_ = last_of(history(st, target))
    return (last, re_) if last is not None and last["value"] == SUGGEST else None


def _about(target: str, sug: dict) -> tuple[tuple[str, ...], tuple[str, ...], str]:
    ab = sug["extra"].get("무엇에 대한") or ""
    ks, acts_ = ABOUT.get(_split(target)[0], {}).get(ab, ((), ()))
    if target.startswith("node:") and ks:
        ks, acts_ = (*ks, "상태", "합친 곳"), (*acts_, "merge", "unmerge")
    return ks, acts_, ab


def _covers(target: str, sug: dict, act: str) -> bool:
    _, acts_, ab = _about(target, sug)
    return not ab or act in acts_ or (act == "second_keep" and ab != APPROVE)


def undo_target(act: str, f: dict) -> str:
    g = lambda k: str(f.get(k) or "").strip()
    if act in ("reopen", "judge_undo", "orphan_reopen"):
        return f"stmt:{g('stmt')}"
    if act in ("missing_reopen", "desc_reopen", "weave_undo"):
        return f"scene:{g('scene')}"
    k, n = {"node_reopen": ("node", "node"), "clash_reopen": ("clash", "clash"), "source_reopen": ("source", "key"), "rights_reopen": ("db", "db")}.get(act, ("", ""))
    return f"{k}:{g(n)}" if k else ""


_ST = ("주어", "관계", "목적어", "층", "요소", "맞음과 틀림", "판정", "일부만", "근거", "정함")
SEEN = {**{a: (("stmt",), _ST) for a in ("judge", "confirm", "ev_add", "ev_del", "ev_add_many", "reopen", "judge_undo", "orphan_reopen")},
        "node_edit": (("node",), ("이름", "한자", "다른 이름", "상태")), "node_class": (("node",), ("갈래", "상태")),
        "node_state": (("node",), ("갈래", "상태", "합친 곳")), "node_reopen": (("node",), ("갈래", "상태", "합친 곳")),
        "node_dict": (("node",), ("사전 연결", "상태")), "node_period": (("node",), ("시기", "원문 날짜", "상태")),
        **{a: (("node",), ("상태", "합친 곳")) for a in ("merge", "unmerge", "doubt_merge")},
        **{a: (("source",), ()) for a in ("source_check", "source_reopen", "part_remove")},
        **{a: (("db",), ()) for a in ("rights", "rights_reopen")},
        "set_period": (("exemplar",), ("때", "원문 날짜")),
        **{a: (("scene",), ("묘사의 출처",)) for a in ("desc_source", "desc_reopen")},
        **{a: (("scene",), ("누락", "누락 확인", "누락의 근거")) for a in ("missing", "missing_reopen")},
        **{a: (("scene",), ("엮음", "묘사")) for a in ("weave_drop", "weave_add", "weave_text", "weave_undo")},
        "weave_missing": (("scene",), ("엮음", "누락", "누락 확인")), "scene_swap": (("scene",), ("엮음", "묘사", "승인")),
        "cell": (("cell",), ()),
        **{a: (("clash", "pair"), ("상태", "진술")) for a in ("clash_decide", "clash_close", "clash_split", "clash_reopen")},
        "second_keep": (tuple(ABOUT) + ("db", "source", "stmt", "clash"), ())}


def _seen_value(st: Store, act: str, target: str, tx: bool) -> dict | None:
    k, t = _split(target)
    ks = SEEN[act][1]
    if k == "cell":
        r = st.one("SELECT state, why, searched FROM cell WHERE scene = ? AND cell = ?", *(t.partition("/")[::2]))
        return {x: (r[x] if r else "") or "" for x in ("state", "why", "searched")}
    if k == "pair":
        a, _, b = t.partition("-")
        r = st.one("SELECT state FROM clash WHERE a = ? AND b = ?", int(a), int(b)) if a.isdigit() and b.isdigit() else None
        return {"상태": r["state"] if r else CLASH.OPEN}
    v = (view._build if tx else view.build)(st) if act == "second_keep" and k == "scene" else None
    val = value(st, target, v)
    if val is None:
        return None
    if k == "stmt" and act != "second_keep":
        val["정함"] = st.val("SELECT state FROM stmt WHERE id = ?", int(t)) != "초안"
    if k == "scene" and "누락의 근거" in ks:
        ev = (loads(st.val("SELECT extra FROM scene WHERE id = ?", t), {}) or {}).get("missing_ev") or {}
        val["누락의 근거"] = {x: [y.get("src"), y.get("quote")] for x, y in ev.items()}
    return {x: y for x, y in val.items() if not ks or x in ks}


def stamp(st: Store, act: str, *targets: str) -> str:
    ts = [t for t in targets if act in SEEN and _split(t)[0] in SEEN[act][0]]
    if not ts:
        return ""
    last = st.val("SELECT MAX(id) FROM decision", default=0) or 0
    return dumps({t: [digest(_seen_value(st, act, t, False)), _sug(st, t), last] for t in ts})


def _sug(st: Store, target: str) -> int:
    t = canon_of(st, target)
    w = waiting(st, t) if t else None
    return w[0]["id"] if w else 0


def check_seen(st: Store, act: str, f: dict) -> None:
    seen = loads(f.get("seen"), {}) if act in SEEN else {}
    if not isinstance(seen, dict):
        return
    if act == "doubt_merge":
        use = {x for xs in act_targets(st, act, f) for x in xs}
        seen = {t: x for t, x in seen.items() if t in use}
    for t, x in seen.items():
        if not (isinstance(x, list) and len(x) == 3 and isinstance(x[2], int) and _split(t)[0] in SEEN[act][0]):
            continue
        sug = _sug(st, t)
        if sug and sug != x[1]:
            raise Stale("수정 제안이 새로 걸렸습니다. 보고 다시 저장합니다")
        if digest(_seen_value(st, act, t, True)) != x[0]:
            also = canon_of(st, t)
            rs = [r for r in st.q("SELECT by, row, target, what FROM decision WHERE id > ? AND target IN (?, ?) ORDER BY id DESC", x[2], t, also or t)
                  if r["by"] and (r["row"] or "") not in NOT_DECISION]
            who = f"{rs[0]['by']}, {CRIT.said(rs[0]['what'], rs[0]['target'] or '')[:60]}" if rs else "다른 것을 고친 여파"
            raise Stale(f"그 사이 값이 바뀌었습니다({who}). 지금 값을 보고 다시 저장합니다")
        if x[1] and not sug:
            raise Stale("제안한 사람이 그 사이 다시 판정해 걸린 수정 제안이 없습니다. 보고 다시 저장합니다")


def _banned(st: Store, act: str, f: dict, by: str, wait: dict[str, tuple], main: list[str]) -> dict[str, str]:
    if is_judge(by):
        return {}
    recs, ban = records(st), {}
    team = team_of(recs)
    for t, (sug, _) in wait.items():
        own = _nm(sug["by"]) == _nm(by)
        if _about(t, sug)[2] == APPROVE:
            if own and act in ("approve_x", "approve_s") and t in main and str(f.get("ok") or "") != "1":
                raise ActError("자기가 낸 수정 제안은 스스로 재판정하지 않습니다. 승인의 거부는 다른 사람이 합니다")
            continue
        jd = to_judge(named_of(st, t, team), sug["by"])
        who = [] if jd else rejudgers(first_of(recs.get(t, [])), team, sug["by"])
        if _nm(by) in who:
            continue
        if jd:
            ban[t] = (("자기가 낸 수정 제안은 스스로 재판정하지 않습니다. " if own else f"{sug['by']}님의 수정 제안이 걸려 있습니다. ")
                      + f"이 값은 {judge_word()}의 의견을 옮겨 적은 것이라 {judge_word('이/가')} 2차 판정 탭에서 정합니다")
            if t in main and _covers(t, sug, act):
                raise ActError(ban[t])
            continue
        ban[t] = (f"자기가 낸 수정 제안은 스스로 재판정하지 않습니다. 답이 오면 2차 판정 탭에서 동의하거나 {judge_word()}에게 넘깁니다" if own else
                  f"{sug['by']}님의 수정 제안이 걸려 있어, 이 값은 1차 판정한 사람({', '.join(who) or '없음'})이 다시 정합니다")
        if t in main and _covers(t, sug, act):
            raise ActError(ban[t])
    return ban


def rejudge(st: Store, act: str, f: dict, by: str, run) -> tuple[object, dict]:
    check_seen(st, act, f)
    ut = undo_target(act, f)
    if ut and (w_ := waiting(st, ut)) is not None and not (act == "node_reopen" and _about(ut, w_[0])[2] == MERGE) and state_of(*w_, digest(_value_tx(st, ut) or {})) == SUGGEST:
        if sug_to_judge(st, ut, w_[0]["by"]):
            raise ActError(f"수정 제안이 걸려 {judge_word()}의 답을 기다리는 대상은 되돌리지 않습니다(되돌리면 값이 풀려 골든 셋에서 빠짐)")
        raise ActError("수정 제안이 걸려 재판정을 기다리는 대상은 되돌리지 않습니다(되돌리면 값이 풀려 골든 셋에서 빠짐). "
                       "그 항목의 화면에서 값을 다시 고르거나, 지금 값이 맞으면 까닭을 적고 '지금 값 그대로 재판정'을 누릅니다")
    main, follow = act_targets(st, act, f)
    wait = {t: w for t in dict.fromkeys([*main, *follow]) if (w := waiting(st, t)) is not None}
    if not wait:
        if act == "second_keep":
            raise ActError("재판정을 기다리는 수정 제안이 아닙니다(제안한 사람이 이미 다시 판정했거나 되돌림)")
        return run(False), {}
    ban = _banned(st, act, f, by, wait, main)
    memo = _limit(next((f[k] for k in ("memo", "reason", "why") if (f.get(k) or "").strip()), ""), "까닭")
    with st.atomic() as c:
        wait = {t: w for t in wait if (w := waiting(st, t)) is not None}
        old = {t: _value_tx(st, t) for t in wait}
        if ban:
            run0, no = run, {t: wait.pop(t) for t in ban if t in wait}

            def run(keep_: bool):
                out_ = run0(keep_)
                for t_, (sug_, _) in no.items():
                    ks_ = _about(t_, sug_)[0]
                    ch_ = changes(old[t_], _value_tx(st, t_))
                    if t_ in main and any(not ks_ or k_ in ks_ for k_ in ch_):
                        raise ActError(ban[t_])
                return out_
            if not wait:
                return run(False), {}
        open_ = {t for t, (sug, re_) in wait.items() if old[t] is not None and state_of(sug, re_, digest(old[t])) == SUGGEST}
        if is_judge(by):
            if any(sug_to_judge(st, t, wait[t][0]["by"]) for t in open_ & set(main)):
                raise ActError("내 의견에 대한 수정 제안이 걸려 있습니다. 2차 판정 탭에서 정합니다")
            if open_ & set(main):
                raise ActError("수정 제안이 걸려 있어, 재판정은 1차 판정한 사람이 합니다. "
                               "고칠 것은 2차 판정 탭의 '직접 수정'에 적습니다")
            return run(False), {}
        if act == "second_keep":
            t = main[0]
            if t not in open_:
                raise ActError("이미 재판정했습니다. 제안한 사람이 다시 확인합니다")
            if _about(t, wait[t][0])[2] == APPROVE:
                raise ActError("승인에 대한 제안입니다. 승인을 되돌려 승인 대기로 연 뒤 서로 다른 두 사람이 다시 승인하거나 거부합니다")
        keep = act not in ("approve_x", "approve_s") and all(t in wait and _covers(t, wait[t][0], act) for t in main)
        k = _Keep(st, c) if keep else None
        out = run(keep)
        info = {"승인 유지": [], "승인 대기로": []}
        if k is not None:
            more = []
            if act == "set_period":
                xid = _split(main[0])[1]
                more = [main[0]] + [f"scene:{s['id']}" for s in st.q("SELECT id, exemplar FROM scene") if xid in (loads(s["exemplar"], []) or [])]
            info = k.close(by, str(f.get("force") or ""), f"수정 제안의 재판정({main[0]})으로 승인 조건이 깨짐", more)
        done, removed = [], []
        for t, (sug, re_) in wait.items():
            new = _value_tx(st, t)
            if old[t] is None:
                continue
            if new is None:
                _put(c, t, REJUDGE, memo, by, {}, SUGGEST if t in open_ else AGAIN, _what("재판정(2차 판정의 수정 제안): 대상을 거둠", info),
                     **{"제안": sug["id"], "바뀐 값": changes(old[t], {}), **info})
                removed.append(t)
                continue
            ks, acts_, ab = _about(t, sug)
            pick = lambda x: {a: b for a, b in (x or {}).items() if not ks or a in ks}
            same_act = t in main and act in SAME_ACTS and (not ab or act in acts_ or act == "second_keep")
            if ab == APPROVE and (act not in acts_ or new["승인"] == golden.WAIT):
                continue
            moved = pick(old[t]) != pick(new)
            why_ = memo
            if act in ("merge", "doubt_merge", "unmerge") and t not in main:
                moved = ab == MERGE
                if not memo:
                    nm = ", ".join(_names(st, _split(x)[1]) for x in main)
                    why_ = f"{nm} 노드를 " + ("나눔" if act == "unmerge" else "합쳐 받음")
            back = pick(sug["extra"].get("값")) == pick(new)
            if same_act and (t in open_ or moved) and (back or not moved) and not memo:
                raise ActError("수정 제안이 걸린 것을 같은 값으로 다시 판정할 때는 까닭을 꼭 적습니다")
            if not (moved or (same_act and t in open_)):
                continue
            _put(c, t, REJUDGE, why_, by, new, SUGGEST if t in open_ else AGAIN,
                 _what("재판정(2차 판정의 수정 제안): " + ("값을 고침" if moved and not back else "같은 값"), info),
                 **{"제안": sug["id"], "바뀐 값": changes(old[t], new), **info})
            done.append(t)
    return out, {**info, "재판정": done, "없어짐": removed}


