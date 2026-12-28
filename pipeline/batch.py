"""초안 묶음(JSONL)을 저장에 넣는다. 한 줄이 동작 하나다."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

from . import acts
from . import schema as SCHEMA
from . import weave as WEAVE
from .common import now
from .store import Store, dumps, get, loads

NODE_FIELDS = ("cls", "sub", "name", "hanja", "alt", "period", "orig_date", "dict", "state", "note", "draft", "extra")
STMT_FIELDS = ("s", "rel", "o", "layer", "aspect", "period", "orig_date", "owner", "note", "draft", "extra")
EX_FIELDS = ("node", "event", "ritual", "title", "genre", "period", "orig_date", "sources", "extra")
SCENE_FIELDS = ("code", "title", "work", "exemplar", "desc_source", "summary", "texts", "period", "missing", "draft",
                "extra")
JSON_FIELDS = {"alt", "dict", "draft", "extra", "sources", "texts", "missing", "exemplar"}
HINT_ROWS = ("A1", "A2", "B1", "B2", "B3", "줄", "B4", "B5", "C1", "빠짐", "장면칸", "D1", "D2", "D4", "E1", "의심")
HINT_KINDS = ("답", "논문")
PAPER_FIELDS = ("author", "year", "title", "venue", "pages", "url", "gist", "extra")
PAPER_ID = re.compile(r"[\w.-]{1,80}")
META_KEYS = ("paper_folder",)


def sha(*parts) -> str:
    return hashlib.sha1(dumps(list(parts)).encode("utf-8")).hexdigest()[:16]


def node_key(n: dict) -> str:
    return n.get("key") or f"{n.get('cls', '')}:{n.get('sub', '')}:{n.get('name', '')}"


def stmt_key(s: dict) -> str:
    if s.get("key"):
        return s["key"]
    places = sorted({(e.get("src", ""), e.get("passage", "")) for e in s.get("ev") or [] if e.get("kind", "근거") == "근거"})
    return sha(s.get("s"), s.get("rel"), s.get("o"), s.get("aspect") or "", s.get("owner") or "", places)


def _val(f: str, v):
    if f in JSON_FIELDS:
        return dumps(v) if v not in (None, "") else None
    return v if v is not None else ""


def new_node_id(c, sub: str) -> str:
    tab = SCHEMA.subclass_table()
    p = (tab.get(sub) or ("", "X"))[1] or "X"
    nums = [int(r[0][1:]) for r in c.execute(
        "SELECT id FROM node WHERE id LIKE ? UNION SELECT SUBSTR(target, 6) FROM decision WHERE target LIKE ?",
        (p + "%", f"node:{p}%")).fetchall() if r[0][1:].isdigit()]
    return f"{p}{(max(nums) + 1) if nums else 1:02d}"


def _differs(row, new: dict, fields) -> list[str]:
    out = []
    for f in fields:
        if f in ("draft", "extra", "note"):
            continue
        a = row[f] if f in row.keys() else None
        b = _val(f, new.get(f))
        if (a or "") != (b or ""):
            out.append(f)
    return out


def _changed(row, new: dict, fields) -> bool:
    if _differs(row, new, fields):
        return True
    return any(((row[f] if f in row.keys() else None) or "") != (_val(f, new.get(f)) or "")
               for f in ("draft", "extra", "note") if f in fields)


def apply(store: Store, lines: list[dict], by: str, batch_id: str, file: str = "", dry: bool = False) -> dict:
    counts = {"더함": 0, "바뀜": 0, "그대로": 0, "사람 것 둠": 0, "지움": 0, "빠짐 표시": 0, "의심": 0, "오류": 0}
    errors: list[str] = []
    notes: list[str] = []
    seen = {"node": set(), "stmt": set(), "exemplar": set(), "scene": set(), "cell": set(), "doubt": set()}
    paper_refs: set[str] = set()
    with store.tx() as c:
        approved = acts.Approved(store)

        def doubt(target: str, text: str, key: str | None = None):
            k = key or sha(target, text)
            seen["doubt"].add(k)
            r = c.execute("SELECT id, by, state FROM doubt WHERE key = ?", (k,)).fetchone()
            if r is None:
                c.execute("INSERT INTO doubt(id, key, target, text, by, at, batch) VALUES(?,?,?,?,?,?,?)",
                          (Store.new_id(c, "doubt"), k, target, text, by, now(), batch_id))
                counts["의심"] += 1
            else:
                c.execute("UPDATE doubt SET batch = ? WHERE id = ?", (batch_id, r["id"]))

        for i, d in enumerate(lines, 1):
            op = d.get("op")
            try:
                woven = op == "weave"
                if woven:
                    d = WEAVE.from_batch(c, d)
                    op = "scene"
                if op == "node":
                    key = node_key(d)
                    seen["node"].add(key)
                    r = c.execute("SELECT * FROM node WHERE key = ?", (key,)).fetchone()
                    if r is None and d.get("id"):
                        r = c.execute("SELECT * FROM node WHERE id = ?", (d["id"],)).fetchone()
                        if r is not None:
                            c.execute("UPDATE node SET key = ? WHERE id = ?", (key, r["id"]))
                    if r is None:
                        nid = d.get("id") or new_node_id(c, d.get("sub", ""))
                        cols = ["id", "key", "by", "batch"] + [f for f in NODE_FIELDS]
                        vals = [nid, key, by, batch_id] + [_val(f, d.get(f)) for f in NODE_FIELDS]
                        if not d.get("state"):
                            vals[cols.index("state")] = "정식"
                        c.execute(f"INSERT INTO node({','.join(cols)}) VALUES({','.join('?' * len(cols))})", vals)
                        counts["더함"] += 1
                    elif r["touched"]:
                        diff = _differs(r, d, NODE_FIELDS)
                        if diff:
                            doubt(f"node:{r['id']}", "새 묶음의 초안이 다릅니다(" + ", ".join(diff) + "): "
                                  + "; ".join(f"{f}={d.get(f)}" for f in diff))
                        c.execute("UPDATE node SET batch = ?, draft = ? WHERE id = ?",
                                  (batch_id, _val("draft", d.get("draft")), r["id"]))
                        counts["사람 것 둠"] += 1
                    else:
                        diff = _differs(r, d, NODE_FIELDS)
                        sets = ", ".join(f"{f} = ?" for f in NODE_FIELDS)
                        c.execute(f"UPDATE node SET {sets}, batch = ?, by = ? WHERE id = ?",
                                  [_val(f, d.get(f)) for f in NODE_FIELDS[:8]] + [_val("state", d.get("state") or r["state"])]
                                  + [_val(f, d.get(f)) for f in NODE_FIELDS[9:]] + [batch_id, by, r["id"]])
                        counts["바뀜" if diff else "그대로"] += 1
                elif op == "stmt":
                    key = stmt_key(d)
                    seen["stmt"].add(key)
                    r = c.execute("SELECT * FROM stmt WHERE key = ?", (key,)).fetchone()
                    if r is None:
                        cols = ["id", "key", "by", "batch", "state", "judge", "broader"] + list(STMT_FIELDS)
                        vals = [Store.new_id(c, "stmt"), key, by, batch_id, d.get("state") or "초안", d.get("judge") or "", d.get("broader") or ""] \
                            + [_val(f, d.get(f)) for f in STMT_FIELDS]
                        sid = c.execute(f"INSERT INTO stmt({','.join(cols)}) VALUES({','.join('?' * len(cols))})",
                                        vals).lastrowid
                        counts["더함"] += 1
                    elif r["touched"]:
                        sid = r["id"]
                        old_draft = loads(r["draft"], {}) or {}
                        new_draft = d.get("draft") or {}
                        if new_draft and new_draft.get("judge") and old_draft.get("judge") != new_draft.get("judge") \
                                and r["judge"] and r["judge"] != new_draft.get("judge"):
                            doubt(f"stmt:{sid}", f"새 초안의 판정은 '{new_draft.get('judge')}'입니다(지금 판정 '{r['judge']}'). "
                                  + (new_draft.get("why") or ""))
                        c.execute("UPDATE stmt SET batch = ?, draft = ? WHERE id = ?", (batch_id, _val("draft", new_draft), sid))
                        counts["사람 것 둠"] += 1
                        continue
                    else:
                        sid = r["id"]
                        old_ev = sorted(tuple(x) for x in c.execute(
                            "SELECT src, passage, quote, kind FROM stmt_ev WHERE stmt = ?", (sid,)).fetchall())
                        new_ev = sorted((e.get("src", ""), e.get("passage", ""), e.get("quote", ""), e.get("kind", "근거"))
                                        for e in d.get("ev") or [])
                        changed = (_changed(r, d, STMT_FIELDS) or (r["judge"] or "") != (d.get("judge") or "")
                                   or old_ev != new_ev)
                        sets = ", ".join(f"{f} = ?" for f in STMT_FIELDS)
                        c.execute(f"UPDATE stmt SET {sets}, batch = ?, by = ?, state = ?, judge = ?, broader = ? WHERE id = ?",
                                  [_val(f, d.get(f)) for f in STMT_FIELDS]
                                  + [batch_id, by, d.get("state") or r["state"] or "초안", d.get("judge") or "",
                                     d.get("broader") or "", sid])
                        c.execute("DELETE FROM stmt_ev WHERE stmt = ?", (sid,))
                        counts["바뀜" if changed else "그대로"] += 1
                    for e in d.get("ev") or []:
                        c.execute("INSERT OR IGNORE INTO stmt_ev(stmt, src, passage, quote, kind) VALUES(?,?,?,?,?)",
                                  (sid, e.get("src", ""), e.get("passage", ""), e.get("quote", ""), e.get("kind", "근거")))
                elif op in ("exemplar", "scene"):
                    tab, fields = (("exemplar", EX_FIELDS) if op == "exemplar" else ("scene", SCENE_FIELDS))
                    oid = d["id"]
                    seen[op].add(oid)
                    r = c.execute(f"SELECT * FROM {tab} WHERE id = ?", (oid,)).fetchone()
                    if r is None:
                        cols = ["id", "by", "batch", "approval"] + list(fields)
                        vals = [oid, by, batch_id, "승인 대기"] + [_val(f, d.get(f)) for f in fields]
                        c.execute(f"INSERT INTO {tab}({','.join(cols)}) VALUES({','.join('?' * len(cols))})", vals)
                        counts["더함"] += 1
                    elif r["touched"]:
                        c.execute(f"UPDATE {tab} SET batch = ? WHERE id = ?", (batch_id, oid))
                        if op == "scene" and d.get("draft"):
                            c.execute("UPDATE scene SET draft = ? WHERE id = ?", (_val("draft", d.get("draft")), oid))
                        counts["사람 것 둠"] += 1
                    else:
                        changed = _changed(r, d, fields)
                        sets = ", ".join(f"{f} = ?" for f in fields)
                        c.execute(f"UPDATE {tab} SET {sets}, batch = ?, by = ? WHERE id = ?",
                                  [_val(f, d.get(f)) for f in fields] + [batch_id, by, oid])
                        counts["바뀜" if changed else "그대로"] += 1
                    if woven:
                        WEAVE.after_batch(c, d, by, batch_id, doubt)
                elif op == "cell":
                    k = f"{d['scene']}/{d['cell']}"
                    seen["cell"].add(k)
                    r = c.execute("SELECT * FROM cell WHERE scene = ? AND cell = ?", (d["scene"], d["cell"])).fetchone()
                    draft = _val("draft", d.get("draft"))
                    if r is None:
                        c.execute("INSERT INTO cell(scene, cell, state, why, searched, draft, by) VALUES(?,?,?,?,?,?,?)",
                                  (d["scene"], d["cell"], "", "", "", draft, by))
                        counts["더함"] += 1
                    else:
                        c.execute("UPDATE cell SET draft = ? WHERE scene = ? AND cell = ?", (draft, d["scene"], d["cell"]))
                        counts["바뀜" if (r["draft"] or "") != (draft or "") else "그대로"] += 1
                elif op == "doubt":
                    doubt(d["target"], d["text"], d.get("key"))
                elif op == "hint":
                    put_hint(c, d, by, batch_id, counts, paper_refs)
                elif op == "paper":
                    put_paper(c, d, by, batch_id, counts)
                elif op == "meta":
                    put_meta(c, d, counts)
                else:
                    raise ValueError(f"모르는 동작: {op}")
            except Exception as ex:
                counts["오류"] += 1
                errors.append(f"{i}줄({op}): {type(ex).__name__}: {ex}")

        prev = [r[0] for r in c.execute("SELECT id FROM batch WHERE by = ? AND id != ?", (by, batch_id)).fetchall()]
        if prev:
            ph = ",".join("?" * len(prev))
            for r in c.execute(f"SELECT id, key, touched, extra FROM stmt WHERE by = ? AND batch IN ({ph})",
                               [by, *prev]).fetchall():
                if r["key"] in seen["stmt"]:
                    continue
                if r["touched"]:
                    ex = loads(r["extra"], {}) or {}
                    ex["orphan"] = 1
                    c.execute("UPDATE stmt SET extra = ? WHERE id = ?", (dumps(ex), r["id"]))
                    counts["빠짐 표시"] += 1
                else:
                    c.execute("DELETE FROM stmt_ev WHERE stmt = ?", (r["id"],))
                    c.execute("DELETE FROM stmt WHERE id = ?", (r["id"],))
                    counts["지움"] += 1
            for r in c.execute(f"SELECT id, key, touched, extra FROM node WHERE by = ? AND batch IN ({ph})",
                               [by, *prev]).fetchall():
                if r["key"] in seen["node"]:
                    continue
                used = c.execute("SELECT 1 FROM stmt WHERE s = ? OR o = ? LIMIT 1", (r["id"], r["id"])).fetchone()
                if r["touched"] or used:
                    ex = loads(r["extra"], {}) or {}
                    ex["orphan"] = 1
                    c.execute("UPDATE node SET extra = ? WHERE id = ?", (dumps(ex), r["id"]))
                    counts["빠짐 표시"] += 1
                else:
                    c.execute("DELETE FROM node WHERE id = ?", (r["id"],))
                    counts["지움"] += 1
            keep_d = sorted(seen["doubt"])
            c.execute(f"DELETE FROM doubt WHERE by = ? AND state = '열림' AND batch IN ({ph})"
                      + (f" AND key NOT IN ({','.join('?' * len(keep_d))})" if keep_d else ""), [by, *prev, *keep_d])
        if paper_refs:
            missing = sorted(x for x in paper_refs if c.execute("SELECT 1 FROM paper WHERE id = ?", (x,)).fetchone() is None)
            if missing:
                counts["힌트 2 논문 색인에 없음"] = len(missing)
                notes.append("힌트 2가 가리킨 논문이 논문 색인에 없습니다(paper 줄을 넣으세요): " + ", ".join(missing))
        reopened = approved.settle(c, by, f"올림 묶음 {batch_id}")
        if reopened:
            counts["승인 대기로"] = len(reopened)
        c.execute("INSERT OR REPLACE INTO batch(id, at, by, file, sha, counts) VALUES(?,?,?,?,?,?)",
                  (batch_id, now(), by, file, batch_id, dumps(counts)))
        Store.log(c, by, "올림 묶음", f"batch:{batch_id}", "올림 묶음을 넣음", after=counts, memo=file)
        if dry:
            raise _Dry(counts, errors, notes)
    return {"counts": counts, "errors": errors, **({"notes": notes} if notes else {})}


def put_hint(c, d: dict, by: str, batch_id: str, counts: dict, paper_refs: set | None = None) -> None:
    target, row = (d.get("target") or "").strip(), (d.get("row") or "").strip()
    kind = str(d.get("kind") or "답").strip()
    if not target or ":" not in target:
        raise ValueError("hint에는 대상(target, 예: stmt:12)이 있어야 합니다")
    if row not in HINT_ROWS:
        raise ValueError(f"hint의 행(row)이 결정 화면의 행이 아닙니다: {row}")
    if kind not in HINT_KINDS:
        raise ValueError(f"hint의 종류(kind)는 {', '.join(HINT_KINDS)} 가운데 하나입니다: {kind}")
    if kind == "논문":
        bad = [k for k in ("answer", "why", "evidence") if k in d]
        if bad:
            raise ValueError("힌트 2(kind 논문)는 값을 말하지 않습니다. 받지 않는 칸: " + ", ".join(bad))
        papers = d.get("papers")
        if not isinstance(papers, list) or not papers:
            raise ValueError("힌트 2(kind 논문)에는 논문 목록(papers)이 하나 이상 있어야 합니다")
        clean = []
        for x in papers:
            if not isinstance(x, dict) or not str(x.get("paper") or "").strip():
                raise ValueError("papers의 줄마다 논문 id(paper)가 있어야 합니다")
            aks = x.get("aks") or []
            if not isinstance(aks, list) or any(not isinstance(a, dict) or not str(a.get("passage") or "").strip() for a in aks):
                raise ValueError("papers의 aks는 원문 면(passage)과 인용(quote)의 목록입니다")
            pid = str(x["paper"]).strip()
            if paper_refs is not None:
                paper_refs.add(pid)
            clean.append({"paper": pid, "page": str(x.get("page") or ""), "about": str(x.get("about") or ""),
                          "question": str(x.get("question") or ""),
                          "aks": [{"passage": str(a["passage"]).strip(), "quote": str(a.get("quote") or "")} for a in aks]})
        vals = ("", str(d.get("diff") or "").strip(), dumps(clean))
        name = "힌트 2"
    else:
        if "papers" in d or "diff" in d:
            raise ValueError("힌트 1(kind 답)에는 papers와 diff를 쓰지 않습니다. 논문 추천은 kind 논문으로 넣습니다")
        ev = d.get("evidence")
        if ev in (None, ""):
            ev = []
        if not isinstance(ev, list):
            ev = [ev]
        vals = (str(d.get("answer") or ""), str(d.get("why") or ""), dumps(ev))
        name = "힌트"
    r = c.execute("SELECT answer, why, evidence FROM hint WHERE target = ? AND row = ? AND kind = ?", (target, row, kind)).fetchone()
    c.execute("INSERT INTO hint(target, row, kind, answer, why, evidence, by, batch) VALUES(?,?,?,?,?,?,?,?) "
              "ON CONFLICT(target, row, kind) DO UPDATE SET answer = excluded.answer, why = excluded.why, "
              "evidence = excluded.evidence, by = excluded.by, batch = excluded.batch",
              (target, row, kind, *vals, by, batch_id))
    k = f"{name} 더함" if r is None else (f"{name} 바뀜" if tuple(r) != vals else f"{name} 그대로")
    counts[k] = counts.get(k, 0) + 1


def put_paper(c, d: dict, by: str, batch_id: str, counts: dict) -> None:
    pid = str(d.get("id") or "").strip()
    if not PAPER_ID.fullmatch(pid):
        raise ValueError(f"paper의 id는 글자, 숫자, _ . - 로 된 80자 안의 이름입니다(예: 038_저자_2000): {pid!r}")
    if not str(d.get("title") or "").strip():
        raise ValueError("paper에는 제목(title)이 있어야 합니다")
    u_ = str(d.get("url") or "").strip()
    if u_ and not re.match(r"(?i)https?://", u_):
        raise ValueError(f"paper의 원문 고리(url)는 http(s) 주소입니다: {u_}")
    ex = d.get("extra")
    vals = tuple((dumps(ex) if ex not in (None, "", {}) else "") if f == "extra" else
                 (u_ if f == "url" else str(d.get(f) or "").strip()) for f in PAPER_FIELDS)
    r = c.execute(f"SELECT {', '.join(PAPER_FIELDS)} FROM paper WHERE id = ?", (pid,)).fetchone()
    c.execute(f"INSERT INTO paper(id, {', '.join(PAPER_FIELDS)}, by, batch) VALUES({','.join('?' * (len(PAPER_FIELDS) + 3))}) "
              f"ON CONFLICT(id) DO UPDATE SET {', '.join(f'{f} = excluded.{f}' for f in PAPER_FIELDS)}, by = excluded.by, "
              "batch = excluded.batch", (pid, *vals, by, batch_id))
    k = "논문 더함" if r is None else ("논문 바뀜" if tuple(x or "" for x in r) != vals else "논문 그대로")
    counts[k] = counts.get(k, 0) + 1


def put_meta(c, d: dict, counts: dict) -> None:
    k, v = str(d.get("key") or "").strip(), str(d.get("value") or "").strip()
    if k not in META_KEYS:
        raise ValueError(f"meta로 넣을 수 있는 설정은 {', '.join(META_KEYS)}뿐입니다: {k}")
    if k == "paper_folder" and v and not re.match(r"(?i)https?://", v):
        raise ValueError(f"paper_folder는 http(s) 주소입니다: {v}")
    r = c.execute("SELECT v FROM meta WHERE k = ?", (k,)).fetchone()
    if v:
        c.execute("INSERT OR REPLACE INTO meta(k, v) VALUES(?, ?)", (k, v))
    else:
        c.execute("DELETE FROM meta WHERE k = ?", (k,))
    n = "설정 그대로" if (r[0] if r else "") == v else "설정 바뀜"
    counts[n] = counts.get(n, 0) + 1


class _Dry(Exception):
    def __init__(self, counts, errors, notes=None):
        self.counts, self.errors, self.notes = counts, errors, notes or []


def read_lines(path: Path) -> list[dict]:
    out = []
    for ln in path.read_text(encoding="utf-8").splitlines():
        ln = ln.strip()
        if ln:
            out.append(json.loads(ln))
    return out


def run(path: Path, by: str, dry: bool = False, store: Store | None = None) -> dict:
    st = store or get()
    lines = read_lines(path)
    bid = hashlib.sha1(path.read_bytes()).hexdigest()[:12]
    try:
        res = apply(st, lines, by, bid, file=path.name, dry=dry)
    except _Dry as d:
        return {"counts": d.counts, "errors": d.errors, "dry": True, "batch": bid, **({"notes": d.notes} if d.notes else {})}
    from . import mentions
    res["mentions"] = mentions.link(st) if not dry else {}
    res["batch"] = bid
    return res


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="tric batch", description="올림 묶음을 저장에 넣는다")
    ap.add_argument("file")
    ap.add_argument("--by", required=True)
    ap.add_argument("--dry", action="store_true", help="넣지 않고 수만 본다")
    a = ap.parse_args(argv)
    res = run(Path(a.file), a.by, a.dry)
    print(json.dumps(res, ensure_ascii=False, indent=1))
    return 1 if res["counts"]["오류"] else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
