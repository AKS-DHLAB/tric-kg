"""노드의 한자 이름이 원문의 어느 면에 나오는지 찾는다."""
from __future__ import annotations

import re

from . import textnorm as TN
from .store import Store, loads

ORIGIN = "노드 이름 대조"
HANJA_RE = re.compile(r"[㐀-鿿豈-﫿]")


def targets(st: Store) -> list[str]:
    t = st.meta("targets")
    if t:
        return [x for x in t.split(",") if x]
    recs = set()
    for r in st.q("SELECT texts FROM scene"):
        for x in loads(r["texts"], []) or []:
            for p in x.get("passages") or []:
                row = st.one("SELECT record FROM passage WHERE id = ?", p)
                if row:
                    recs.add(row["record"])
    return sorted(recs)


def terms_of(n) -> list[str]:
    out = []
    for h in [n["hanja"] or ""] + [o.get("hanja", "") for o in (loads(n["extra"], {}) or {}).get("orig", [])]:
        h = TN.key("".join(HANJA_RE.findall(h or "")))
        if len(h) >= 2 and h not in out:
            out.append(h)
    return out


def link(st: Store) -> dict:
    recs = targets(st)
    if not recs:
        return {"대상": [], "언급": 0}
    ph = ",".join("?" * len(recs))
    pas = st.q(f"SELECT id, record, article, ord, text FROM passage WHERE record IN ({ph}) ORDER BY article, ord", *recs)
    flat_by_art: dict[str, tuple[str, list[tuple[str, int]]]] = {}
    for p in pas:
        s, m = flat_by_art.get(p["article"], ("", []))
        f, ix = TN.flat(p["text"] or "")
        flat_by_art[p["article"]] = (s + f, m + [(p["id"], i) for i in ix])
    nodes = st.q("SELECT id, hanja, extra FROM node WHERE state NOT IN ('합쳐짐', '버림')")
    rows = []
    for n in nodes:
        for t in terms_of(n):
            for art, (flat, idx) in flat_by_art.items():
                start = 0
                while True:
                    k = flat.find(t, start)
                    if k < 0:
                        break
                    pid, a = idx[k]
                    pid2, b = idx[k + len(t) - 1]
                    end = b + 1 if pid2 == pid else len(st.val("SELECT text FROM passage WHERE id = ?", pid) or "")
                    rows.append((pid, a, end, t, "노드", n["id"], ORIGIN))
                    start = k + len(t)
    with st.tx() as c:
        c.execute("DELETE FROM mention WHERE origin = ?", (ORIGIN,))
        c.executemany("INSERT INTO mention(passage, start, end, text, cls, node, origin) VALUES(?,?,?,?,?,?,?)", rows)
    return {"대상": recs, "언급": len(rows)}


def counts_in(st: Store, term: str) -> int:
    recs = targets(st)
    if not recs or not term:
        return 0
    ph = ",".join("?" * len(recs))
    n = 0
    for r in st.q(f"SELECT text FROM passage WHERE record IN ({ph})", *recs):
        n += TN.key(r["text"] or "").count(TN.key(term))
    return n
