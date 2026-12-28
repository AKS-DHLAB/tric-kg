"""구절: 근거 자료 안의 한 대목을 근거 자료 한 건으로 다룬다."""
from __future__ import annotations

import re

from . import textnorm as TN
from .store import loads

SEP = "@"
PARENT, RANGE, ORIG = "위_자료", "범위", "원문_날짜"
YEAR_HEAD = re.compile(r"(?:[一-鿿][宗祖])?(?:元|[一二三四五六七八九十]{1,3})年[甲乙丙丁戊己庚辛壬癸][子丑寅卯辰巳午未申酉戌亥]"
                       r"(?:閏?(?:正|十[一二]|[一二三四五六七八九十])月)?")


class PartError(Exception):
    pass


def whole_key(key: str) -> str:
    return (key or "").split(SEP, 1)[0]


def parent_of(extra) -> str:
    ex = extra if isinstance(extra, dict) else (loads(extra, {}) or {})
    return str(ex.get(PARENT) or "")


def parents(q) -> dict[str, str]:
    out = {}
    for r in q("SELECT key, extra FROM source WHERE key IN (SELECT key FROM source WHERE INSTR(key, ?) > 0) AND extra LIKE ?",
               SEP, f'%"{PARENT}"%'):
        p = parent_of(r[1])
        if p:
            out[r[0]] = p
    return out


def range_label(rng: dict | None) -> str:
    if not rng:
        return ""
    return f"{rng.get('시작_면', '')} {rng.get('시작_글', '')} ~ {rng.get('끝_면', '')} {rng.get('끝_글', '')}".strip()


def article_of(key: str) -> str:
    k = whole_key(key)
    return k.split(":", 1)[1] if k.startswith("장서각센터:JSK_WA_") else ""


def pages(st, key: str) -> list:
    art = article_of(key)
    return st.q("SELECT id, page, ord, text FROM passage WHERE article = ? ORDER BY ord", art) if art else []


def page_span(st, key: str) -> str:
    ps = [p["page"] for p in pages(st, key)]
    if not ps or ps[-1] == "0":
        return ""
    if ps[0] == "0":
        return f"{ps[-1]}까지"
    return ps[0] if ps[0] == ps[-1] else f"{ps[0]}~{ps[-1]}"


def _find_all(hay: str, needle: str) -> list[int]:
    out, i = [], hay.find(needle)
    while i >= 0:
        out.append(i)
        i = hay.find(needle, i + 1)
    return out


def resolve(st, key: str, ps: str, pf: str, pe: str, pl: str) -> dict:
    ps, pe = (ps or "").strip(), (pe or "").strip()
    fk, lk = TN.key(pf or ""), TN.key(pl or "")
    rows = pages(st, key)
    if not rows:
        raise PartError("이 자료에는 이 웹에 실린 원문 면이 없어 구절을 만들 수 없습니다")
    if not ps or not pe or not fk or not lk:
        raise PartError("시작 면과 첫 글자들, 끝 면과 끝 글자들을 모두 적어 주세요")
    by_page: dict[str, list] = {}
    for r in rows:
        by_page.setdefault(r["page"], []).append(r)
    for p in (ps, pe):
        if p not in by_page:
            raise PartError(f"이 조목에 {p}면이 없습니다. 면 이름은 {', '.join(r['page'] for r in rows[:12])} 꼴입니다")
        if len(by_page[p]) > 1:
            raise PartError(f"이 조목에 {p}면이 여럿이라 면으로 가를 수 없습니다")
    a, b = by_page[ps][0], by_page[pe][0]
    if b["ord"] < a["ord"]:
        raise PartError(f"끝 면({pe})이 시작 면({ps})보다 앞에 있습니다")
    fa, ia = TN.flat(a["text"] or "")
    fb, ib = TN.flat(b["text"] or "")
    hits = _find_all(fa, fk)
    if not hits:
        raise PartError(f"시작 면 {ps}에서 첫 글자들 「{pf.strip()}」을 찾지 못했습니다")
    if len(hits) > 1:
        raise PartError(f"시작 면 {ps}에 첫 글자들 「{pf.strip()}」이 {len(hits)}번 나옵니다. 글자를 더 적어 하나로 좁혀 주세요")
    lo = hits[0]
    ends = _find_all(fb, lk)
    if not ends:
        raise PartError(f"끝 면 {pe}에서 끝 글자들 「{pl.strip()}」을 찾지 못했습니다")
    if len(ends) > 1:
        raise PartError(f"끝 면 {pe}에 끝 글자들 「{pl.strip()}」이 {len(ends)}번 나옵니다. 글자를 더 적어 하나로 좁혀 주세요")
    hi = ends[0] + len(lk)
    if a["id"] == b["id"] and ends[0] < lo:
        raise PartError("끝 글자들이 첫 글자들보다 앞에 있습니다")
    segs = []
    for r in rows:
        if r["ord"] < a["ord"] or r["ord"] > b["ord"]:
            continue
        f, idx = (fa, ia) if r["id"] == a["id"] else (fb, ib) if r["id"] == b["id"] else TN.flat(r["text"] or "")
        s0 = lo if r["id"] == a["id"] else 0
        s1 = hi if r["id"] == b["id"] else len(f)
        text = (r["text"] or "")[idx[s0]: idx[s1 - 1] + 1] if s1 > s0 else ""
        segs.append({"pid": r["id"], "page": r["page"], "flat": f, "lo": s0, "hi": s1, "text": text})
    return {"segs": segs, "range": {"시작_면": ps, "시작_글": " ".join((pf or "").split()), "끝_면": pe,
                                    "끝_글": " ".join((pl or "").split())}}


def quote_parts(quote: str) -> list[str]:
    return [k for k in (TN.key(x) for x in re.split(r"…|\.\.\.", quote or "")) if k]


def in_range(res: dict, passage: str, quote: str) -> bool:
    seg = next((s for s in res["segs"] if s["pid"] == passage), None) if passage else None
    if seg is None:
        return False
    parts = quote_parts(quote)
    if not parts:
        return seg["lo"] == 0 and seg["hi"] == len(seg["flat"])
    joined = "".join(s["flat"][s["lo"]:s["hi"]] for s in res["segs"])
    for x in parts:
        hits = _find_all(seg["flat"], x)
        if hits:
            if not any(seg["lo"] <= h and h + len(x) <= seg["hi"] for h in hits):
                return False
        elif x not in joined:
            return False
    return True


def covers(st, key: str, passage: str, quote: str) -> bool:
    ex = loads(st.val("SELECT extra FROM source WHERE key = ?", key, default=""), {}) or {}
    rng = ex.get(RANGE) or {}
    if not parent_of(ex) or not rng:
        return False
    try:
        return in_range(resolve(st, parent_of(ex), rng.get("시작_면", ""), rng.get("시작_글", ""), rng.get("끝_면", ""), rng.get("끝_글", "")), passage, quote)
    except PartError:
        return False


def year_heads(st, key: str) -> list[dict]:
    rows = pages(st, key)
    flat = [(r["page"], TN.flat(r["text"] or "")[0]) for r in rows]
    heads = [(i, m.start(), m.group()) for i, (_, f) in enumerate(flat) for m in YEAR_HEAD.finditer(f)]
    out = []
    for j, (i, pos, head) in enumerate(heads):
        if j + 1 < len(heads):
            ni, npos, _ = heads[j + 1]
        else:
            ni, npos = len(flat) - 1, len(flat[-1][1])
        ei, epos = ni, npos
        while epos == 0 and ei > i:
            ei -= 1
            epos = len(flat[ei][1])
        f = flat[ei][1][(pos + len(head) if ei == i else 0):epos]
        if not f:
            end = ""
        else:
            k = f.rfind("〔")
            end = f[k:] if k >= 0 and f.endswith("〕") and len(f) - k <= 20 else f[-8:]
        out.append({"page": flat[i][0], "head": head, "end_page": flat[ei][0], "end": end})
    return out
