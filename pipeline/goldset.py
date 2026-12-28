"""골든 셋과 중간본 꾸러미를 만든다. 사람이 정한 것만 담는다."""
from __future__ import annotations

import csv
import io
import logging
import os
import re
import zipfile
from pathlib import Path

from . import acts, edtf, golden, goldviz, grade, ontology, parts, rdf
from . import clash as CLASH
from . import second as SECOND
from . import schema as SCHEMA
from . import sources as SOURCES
from . import weave as WEAVE
from .common import josa, now
from .rights import excluded, src_db
from .store import SECOND_ROW, Store, is_human, loads
from .view import EDGE_COLS, NODE_COLS

LOG = logging.getLogger(__name__)
NAMES = False

NODE_H = ["id", "상위_범주", "하위_범주", "이름", "한자", "다른_이름", "시기", "원문_날짜", "근거", "승인", "승인_때", "사람_메모", "전문가_검수", "2차_판정"]
REL_H = ["진술", "주어", "주어_이름", "관계", "목적어", "목적어_이름", "신분", "신분_이름", "층", "반영_요소", "시기", "원문_날짜",
         "판정", "일부만", "근거", "근거_등급", "끌어옴", "사람_메모", "전문가_검수", "2차_판정"]
EV_H = ["진술", "근거_키", "면", "인용"]
SRC_H = ["키", "이름", "DB", "주소", "이용_조건", "자료_종류", "종류_덧붙임", "기록물", "시기", "위_자료", "범위", "원문_날짜", "전문가_검수", "2차_판정"]
SCENE_H = ["씬", "이름", "묘사", "묘사_출처", "사료_기준", "엮은_진술", *golden.CELLS, "승인", "승인_때", "사람_메모", "전문가_검수"]
EXPERT_H = "전문가_검수"
SECOND_H = "2차_판정"
SRC_COLS = ["키", "이름", "DB", "AKS", "주소", "이용_조건", "자료_종류", "종류_덧붙임", "기록물", "시기", "위_자료", "범위", "원문_날짜", "쓰인_진술"]
FORBIDDEN = ("에이전트", "초안", "AI", "LLM", "기계")
UNDO_RE = re.compile(r"되돌림|다시 열기|다시 엶|판정 지움|칸: 지움|승인 대기로\(")
DROP_RE = re.compile(r"^(?:진술|사료 기준|씬) 거부|→ 버림$|거둠$")
AUTO_RE = re.compile(r"의심 \d+(?:에서 합침| 되돌림)")
VALUE_KEYS = {"stmt": ("관계", "층", "때", "원문 날짜"), "exemplar": ("때", "원문 날짜"), "scene": ("묘사의 출처",), "cell": ("state",),
              "node": ("갈래", "상태", "이름", "한자", "name", "hanja", "note", "때", "시기", "원문 날짜")}
VALUE_NAME = {"때": "시기", "name": "이름", "hanja": "한자"}
METHOD = "에이전트가 초안을 내고 연구진이 판정하며, 골든셋은 서로 다른 두 사람이 씬을 승인한 것."
METHOD_INTERIM = "에이전트가 초안을 내고 연구진이 판정함."


def csv_text(cols: list[str], rows: list[dict]) -> str:
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=cols, extrasaction="ignore", lineterminator="\n")
    w.writeheader()
    for r in rows:
        w.writerow({c: r.get(c, "") for c in cols})
    return "﻿" + buf.getvalue()


def _write(p: Path, data: str | bytes) -> None:
    tmp = p.with_name(p.name + ".tmp")
    if isinstance(data, bytes):
        tmp.write_bytes(data)
    else:
        tmp.write_text(data, encoding="utf-8")
    os.replace(tmp, p)


def source_rows(st: Store, used: dict[str, int]) -> list[dict]:
    rights = {r["db"]: (r["rights"] or r["rights_default"] or "") for r in st.q("SELECT db, rights, rights_default FROM dbinfo")}
    used = dict(used)
    rows = {}
    todo = list(used)
    while todo:
        k = todo.pop()
        if k in rows:
            continue
        r = rows[k] = st.one("SELECT * FROM source WHERE key = ?", k)
        par = parts.parent_of(r["extra"]) if r is not None else ""
        if par and par not in used:
            used[par] = 0
            todo.append(par)
    out = []
    for k, n in sorted(used.items()):
        r = rows.get(k)
        db = k.split(":", 1)[0]
        ex = (loads(r["extra"], {}) or {}) if r is not None else {}
        par = parts.parent_of(ex)
        out.append({"키": k, "이름": r["title"] if r else "", "DB": db, "AKS": "예" if (r["aks"] if r else 1) else "아니오",
                    "주소": r["url"] if r else "", "이용_조건": rights.get(db, ""), "자료_종류": r["level"] if r else "",
                    SOURCES.SCOPE: SOURCES.scope_of(r["level"] or "", ex) if r is not None else "",
                    "기록물": r["record"] if r else "", "시기": r["period"] if r else "",
                    "위_자료": par, "범위": parts.range_label(ex.get(parts.RANGE)) if par else "",
                    "원문_날짜": ex.get(parts.ORIG, "") if par else "", "쓰인_진술": n})
    return out


def _sets(r, now_: dict) -> tuple[set, set]:
    kind, row, what = (r["target"] or "").partition(":")[0], r["row"] or "", r["what"] or ""
    old, new = (x if isinstance(x, dict) else {} for x in (loads(r["before"], {}), loads(r["after"], {})))

    def vals(d: dict) -> dict:
        out = {VALUE_NAME.get(k, k): d[k] or "" for k in VALUE_KEYS.get(kind, ()) if k in d}
        return {k: edtf.normalize(x) if k == "시기" else x for k, x in out.items()}

    def items(d: dict, k: str) -> set[str]:
        xs = [x.get("글") if isinstance(x, dict) else x for x in d[k]] if isinstance(d.get(k), list) else []
        return {x for x in xs if isinstance(x, str)}
    if kind == "node" and re.match("합침 → |합치기 되돌림", what):
        return set(), set()
    was, got = vals(old), vals(new)
    if row == "D1":
        was, got = ({"판정": (d["판정"] or "", d.get("일부만") or "")} if "판정" in d else {} for d in (old, new))
    elif row == "C2" and new.get("키"):
        got = {("근거", str(new.get("면") or parts.whole_key(str(new["키"]))), str(new.get("갈래") or "")): what != "근거 뺌"}
    elif kind in ("exemplar", "scene") and "승인" in new:
        got = {"승인": new["승인"] == golden.NO}
    for k in ("alt", "누락", WEAVE.LINES, WEAVE.SENTS):
        if k in new:
            xs, ys = items(old, k), items(new, k)
            for x in xs | ys | (items(new, "아님") if k == "누락" else set()):
                was[k, x], got[k, x] = x in xs, x in ys
    changed = {k for k, x in got.items() if was.get(k, now_.get(k, x)) != x}
    hold = changed or set(got)
    if what.startswith("진술 확인"):
        hold = set(got) or {"관계", "층"}
    elif what == "진술 더함":
        hold = {"관계"}
    elif row == "B1" and what.startswith("갈래 "):
        hold = {"갈래"}
    elif row == "D4":
        hold = (changed if changed and now_.get("누락 확인") else set(got)) | (set() if items(new, "누락") else {"누락 없음"})
        changed = changed | ({"누락 없음"} if changed else set())
        got["누락 확인"] = "누락" in new
    now_.update(got)
    if kind == "stmt":
        changed, hold = changed | ({"거부"} if what.startswith("진술 거부") else set()), hold | {"거부"}
    return changed, hold


def _stale(rows) -> set[int]:
    now_: dict[str, dict] = {}
    live: dict[str, list[tuple[int, set]]] = {}
    out: set[int] = set()
    for r in rows:
        t = r["target"] or ""
        changed, hold = _sets(r, now_.setdefault(t, {}))
        gone = {i for i, h in live.get(t, []) if h & changed}
        out |= gone
        live[t] = [x for x in live.get(t, []) if x[0] not in gone] + ([(r["id"], hold)] if (r["memo"] or "").strip() else [])
    return out


def memos(st: Store) -> dict[str, list[tuple[int, str]]]:
    rows = st.q("SELECT id, by, batch, row, target, what, before, after, memo FROM decision WHERE row IS NOT ? ORDER BY id", SECOND_ROW)
    stale = _stale(rows)

    def scope(r) -> str:
        t = r["target"] or ""
        return t if t.startswith("stmt:") else f"{r['row']}|{t}"
    cut: dict[str, int] = {}
    for r in rows:
        if UNDO_RE.search(r["what"] or ""):
            cut[scope(r)] = r["id"]
    split: dict[tuple[str, str], int] = {}
    drop: dict[tuple[str, str, str], int] = {}
    for r in rows:
        m = re.match(r"합치기 되돌림\((\S+?)에서 나눔\)", r["what"] or "")
        if m:
            split[(f"node:{m.group(1)}", f"{(r['target'] or '')[5:]}를 합쳐 받음")] = r["id"]
        if DROP_RE.search(r["what"] or "") and (r["memo"] or "").strip():
            drop[(r["target"] or "", r["by"] or "", _memo_key(r["memo"]))] = r["id"]
    out: dict[str, list[tuple[int, str]]] = {}
    for r in rows:
        m = (r["memo"] or "").strip()
        if not m or r["id"] in stale or not is_human(r) or UNDO_RE.search(r["what"] or "") or r["id"] < cut.get(scope(r), 0):
            continue
        if AUTO_RE.fullmatch(m) or r["id"] < split.get((r["target"] or "", r["what"] or ""), 0) \
                or r["id"] <= drop.get((r["target"] or "", r["by"] or "", _memo_key(m)), 0):
            continue
        out.setdefault(r["target"] or "", []).append((r["id"], f"{r['by']}: {m}" if NAMES else m))
    return out


def memos_on(st: Store, target: str, name: str) -> list[str]:
    now_: dict = {}
    ids = {r["id"] for r in st.q("SELECT id, row, target, what, before, after FROM decision WHERE target = ? AND row IS NOT ? ORDER BY id", target, SECOND_ROW)
           if name in _sets(r, now_)[1]}
    return [m for i, m in memos(st).get(target, []) if i in ids]


def _memo_key(m: str) -> str:
    return "\n".join(" ".join(ln.split()) for ln in m.strip().splitlines())


def _memo(mm: dict, *targets: str) -> str:
    got = sorted(x for t in targets for x in mm.get(t, []))
    seen: set[str] = set()
    out = []
    for _, m in got:
        k = _memo_key(m)
        if k not in seen:
            seen.add(k)
            out.append(m)
    return "\n\n".join(out)


def _checks(extra) -> str:
    cs = (loads(extra, {}) or {}).get("checks") or []
    return ";".join(f"{c.get('by', '')} {c.get('at', '')}".strip() if NAMES else (c.get("at") or "") for c in cs)


def observed_element(e: dict, note: str = "") -> str:
    if e.get("relation") != "ekc:depicts" or e.get("층") != "층3":
        return ""
    obs = str(e.get("관찰") or "")
    tail = obs.rsplit(" / ", 1)[-1].strip() if " / " in obs else ""
    tail = tail.rsplit("의 ", 1)[-1].strip() if "의 " in tail else tail
    for c in (tail, (note or "").strip()):
        if c in golden.CELLS:
            return c
    return ""


def aspect_of(e: dict, notes: dict) -> str:
    return e.get("반영_요소") or observed_element(e, notes.get(e.get("_stmt"), ""))


def status_of(e: dict, vn: dict) -> str:
    x = (e.get("신분") or "").strip()
    return x if x in vn else ""


def golden_pick(st: Store, v: dict, states: dict[int, str]) -> tuple[list[str], set[str], list[int], int]:
    edges, rep = v["edges"], v["report"]
    by_stmt = {e["_stmt"]: i for i, e in enumerate(edges) if e.get("_stmt") is not None}
    scenes = sorted(sid for sid, r in rep["scenes"].items() if r["골든_대상"] and r["승인"] == golden.OK and not r["자리"])
    nset = set(rep["golden"]["nodes"])
    idx = set(rep["golden"]["edges"])
    for sid in scenes:
        for ids in rep["scenes"][sid]["칸_진술"].values():
            for n in ids:
                i = by_stmt.get(n)
                if i is not None and edges[i].get("층") != "층4":
                    idx.add(i)
                    nset |= {edges[i]["source"], edges[i]["target"]}
        for x in (v["weaves"].get(sid) or {}).get("줄", ()):
            i = by_stmt.get(x["stmt"])
            if i is not None:
                idx.add(i)
                nset |= {edges[i]["source"], edges[i]["target"]}
    for r in st.q("SELECT id FROM stmt WHERE (owner IS NULL OR owner = '') AND state = '확인'"):
        i = by_stmt.get(r["id"])
        if i is not None and edges[i].get("층") != "층4" and edges[i]["source"] in nset and edges[i]["target"] in nset:
            idx.add(i)
    vids = {sid: set(rep["scenes"][sid]["사료 기준"]) for sid in scenes}

    def decided(e: dict) -> bool:
        n = e.get("_stmt")
        if n is not None:
            if states.get(n) == "확인":
                return True
            return e.get("relation") == "tric:reenacts" and e["target"] in vids.get(e["source"], ()) and not e.get("근거")
        if e.get("_woven"):
            return e["_from"] is None or states.get(e["_from"]) == "확인"
        return grade.pulled(e) and states.get(e.get("_from")) == "확인"
    keep = sorted(i for i in idx if decided(edges[i]))
    keep_nodes = {sid for sid in scenes} | {x for sid in scenes for x in vids[sid]}
    keep_nodes |= {edges[i][k] for i in keep for k in ("source", "target")}
    keep_nodes |= {x for i in keep if (x := status_of(edges[i], v["nodes"]))}
    return scenes, keep_nodes, keep, len(idx) - len(keep)


_held: dict = {}


def held(st: Store, v: dict) -> set[str]:
    key = (str(st.path), v.get("_rev"))
    if key[1] is not None and _held.get("key") == key:
        return _held["v"]
    states = {r["id"]: r["state"] for r in st.q("SELECT id, state FROM stmt")}
    scenes, nodes, keep, _ = golden_pick(st, v, states)
    nodes = {n for n in nodes if n in v["nodes"] and v["nodes"][n].get("class") != "Work"}
    out = {f"scene:{s}" for s in scenes} | {f"node:{n}" for n in nodes} | {f"stmt:{v['edges'][i]['_stmt']}" for i in keep if v["edges"][i].get("_stmt") is not None}
    out |= {f"exemplar:{r['id']}" for r in st.q("SELECT id, node FROM exemplar") if r["node"] in nodes}
    ks = {x for i in keep for x in (v["edges"][i].get("근거") or "").split(";") if x}
    ex_db = excluded(st)
    ks |= {d["key"] for r in st.q("SELECT id, dict FROM node") if r["id"] in nodes for d in (loads(r["dict"], []) or [])
           if d.get("key") and src_db(d["key"]) not in ex_db}
    out |= {f"source:{r['키']}" for r in source_rows(st, dict.fromkeys(ks, 0))}
    _held.update(key=key, v=out)
    return out


def interim_pick(v: dict, states: dict[int, str]) -> tuple[list[str], set[str], list[int]]:
    edges, rep = v["edges"], v["report"]
    past = {v["code_of"][sid] for sid, how in v["seats"].items() if how == WEAVE.REPLACED}
    keep = [i for i, e in enumerate(edges) if e.get("_stmt") is not None and states.get(e["_stmt"]) == "확인"
            and e.get("층") != "층4" and (e.get("출처") or "") not in past]
    keep += [i for i, e in enumerate(edges) if e.get("_woven") and states.get(e["_from"]) == "확인"]
    stmts = {edges[i].get("_stmt") for i in keep}
    owners = {edges[i].get("출처") or "" for i in keep}
    ends = {edges[i][k] for i in keep for k in ("source", "target")}
    scenes = []
    for sid, s in sorted(v["scenes"].items()):
        if v["code_of"][sid] in past:
            continue
        r = rep["scenes"].get(sid) or {}
        counted = {n for ids in (r.get("칸_진술") or {}).values() for n in ids}
        xids = set(loads(s["exemplar"], []) or [])
        if v["code_of"][sid] in owners or xids & owners or counted & stmts or sid in ends:
            scenes.append(sid)
    nodes = ends | set(scenes) | {x for sid in scenes for x in (rep["scenes"].get(sid) or {}).get("사료 기준", [])}
    nodes |= {x for i in keep if (x := status_of(edges[i], v["nodes"]))}
    return scenes, nodes, keep


def judge_text(e: dict) -> str:
    j = e.get("판정", "") or ""
    pair = e.get("다른_짝")
    if pair in (None, ""):
        return j
    t = f"{CLASH.PAIRED}(진술 {pair})"
    if j in ("", CLASH.PAIRED):
        return t
    return f"{j} / {t}"


def _pulled_text(e: dict) -> str:
    d = e.get("관계_설명") or ""
    if e.get("_woven"):
        return d
    d = d[len(grade.PULLED_HEAD):-1] if d.startswith(grade.PULLED_HEAD) and d.endswith(")") else d
    return f"{d}, 진술 {e['_from']}에서 옮김" if e.get("_from") is not None else d


def stmt_notes(st: Store) -> dict[int, str]:
    return {r["id"]: r["note"] or "" for r in st.q("SELECT id, note FROM stmt")}


def node_expert(marks: dict, nid: str, xid: str = "") -> list[str]:
    return acts.expert_whys(marks, f"node:{nid}", f"scene:{nid}", *([f"exemplar:{xid}"] if xid else []))


def mark_sources(marks: dict, srows: list[dict]) -> None:
    for r in srows:
        r["_expert"] = acts.expert_whys(marks, f"source:{r['키']}")
        r[EXPERT_H] = "\n\n".join(r["_expert"])


def build_files(st: Store, v: dict, scenes: list[str], node_ids: set[str], keep: list[int], mm: dict,
                interim: bool, notes: dict | None = None, sec: dict | None = None) -> tuple[dict[str, str], dict, list[dict]]:
    sec = sec or {}
    marks = acts.expert_marks(st.q)
    edges, rep, vn = v["edges"], v["report"], v["nodes"]
    notes = stmt_notes(st) if notes is None else notes
    ex_db = excluded(st)
    raw = {r["id"]: r for r in st.q("SELECT id, dict FROM node")}
    ex_of = {r["node"]: r for r in st.q("SELECT id, node, approval, extra FROM exemplar")}
    node_ids = {n for n in node_ids if n in vn and vn[n].get("class") != "Work"}
    name = {n: vn[n].get("name", "") for n in vn}
    nrows = []
    for nid in sorted(node_ids):
        n, x = vn[nid], ex_of.get(nid)
        s2 = sec.get(f"scene:{nid}") or sec.get(f"node:{nid}", "")
        x2 = sec.get(f"exemplar:{x['id']}", "") if x else ""
        keys = [d.get("key") for d in (loads(raw[nid]["dict"], []) or []) if d.get("key") and src_db(d["key"]) not in ex_db] \
            if nid in raw else []
        nrows.append({"id": nid, "상위_범주": n.get("class", ""), "하위_범주": SCHEMA.display_name(n.get("subclass", "")),
                      "이름": n.get("name", ""), "한자": n.get("hanja", ""), "다른_이름": n.get("다른_이름", ""),
                      "시기": n.get("period", ""), "원문_날짜": n.get("원문_날짜", ""), "근거": ";".join(dict.fromkeys(keys)),
                      "승인": (x["approval"] or golden.WAIT) if x else "", "승인_때": _checks(x["extra"]) if x else "",
                      "사람_메모": _memo(mm, f"node:{nid}", *([f"exemplar:{x['id']}"] if x else [])),
                      EXPERT_H: "\n\n".join(node_expert(marks, nid, x["id"] if x else "")),
                      SECOND_H: f"{s2} / 사료 기준: {x2}" if s2 and x2 else (f"사료 기준: {x2}" if x2 else s2)})
    rrows, kept_stmt = [], set()
    for i in keep:
        e = edges[i]
        n = e.get("_stmt")
        if n is not None:
            kept_stmt.add(n)
        stat = status_of(e, vn)
        rrows.append({"진술": "" if n is None else n, "주어": e["source"], "주어_이름": name.get(e["source"], ""),
                      "관계": e["relation"], "목적어": e["target"], "목적어_이름": name.get(e["target"], ""),
                      "신분": stat, "신분_이름": name.get(stat, "") if stat else "",
                      "층": e.get("층", ""), "반영_요소": aspect_of(e, notes), "시기": e.get("시기", ""),
                      "원문_날짜": e.get("원문_날짜", ""), "판정": judge_text(e), "일부만": e.get("일부만", ""),
                      "근거": e.get("근거", ""), "근거_등급": e.get("근거_등급", ""),
                      "끌어옴": _pulled_text(e) if n is None else "", "사람_메모": _memo(mm, f"stmt:{n}") if n is not None else "",
                      EXPERT_H: "\n\n".join(acts.expert_whys(marks, f"stmt:{n}")) if n is not None else "",
                      SECOND_H: sec.get(f"stmt:{n}", "") if n is not None else ""})
    erows = [{"진술": r["stmt"], "근거_키": r["src"], "면": r["passage"] or "", "인용": r["quote"] or ""}
             for r in st.q("SELECT stmt, src, passage, quote FROM stmt_ev WHERE kind = '근거' ORDER BY stmt, rowid")
             if r["stmt"] in kept_stmt and src_db(r["src"]) not in ex_db]
    used: dict[str, int] = {}
    for r in rrows:
        for k in [x for x in r["근거"].split(";") if x]:
            used[k] = used.get(k, 0) + 1
    for r in nrows:
        for k in [x for x in r["근거"].split(";") if x]:
            used.setdefault(k, 0)
    srows = source_rows(st, used)
    for r in srows:
        r[SECOND_H] = sec.get(f"source:{r['키']}", "")
    mark_sources(marks, srows)
    crows = []
    for sid in scenes:
        s, r = v["scenes"][sid], rep["scenes"][sid]
        crows.append({"씬": sid, "이름": s["title"] or "", "묘사": s["summary"] or "", "묘사_출처": r["묘사_출처"],
                      "사료_기준": ";".join(r["사료 기준"]),
                      "엮은_진술": ";".join(str(n) for n in dict.fromkeys(x["stmt"] for x in (v["weaves"].get(sid) or {}).get("줄", ()))), **r["칸"], "승인": s["approval"] or golden.WAIT,
                      "승인_때": _checks(s["extra"]),
                      "사람_메모": _memo(mm, f"scene:{sid}", *[f"cell:{sid}/{c}" for c in golden.CELLS if not acts.cell_filled(r, c)]),
                      EXPERT_H: "\n\n".join(node_expert(marks, sid)),
                      "못_채운_조건": " / ".join(golden.unmet(r)), SECOND_H: sec.get(f"scene:{sid}", "")})
    files = {"노드.csv": csv_text(NODE_H, nrows), "관계.csv": csv_text(REL_H, rrows), "근거.csv": csv_text(EV_H, erows),
             "근거목록.csv": csv_text(SRC_H, srows), "씬.csv": csv_text(SCENE_H + (["못_채운_조건"] if interim else []) + [SECOND_H], crows)}
    counts = {"씬": len(crows), "노드": len(nrows), "관계": len(rrows), "근거": len(erows), "근거목록": len(srows)}
    return files, counts, srows


def ttl_rows(v: dict, node_ids: set[str], keep: list[int], notes: dict | None = None, sec: dict | None = None,
             marks: dict | None = None, xids: dict | None = None) -> tuple[list[dict], list[dict]]:
    blank_n = {"상태", "근거_상태", "제안_까닭", "제안_범주", "찾은_낱말", "note"}
    blank_e = {"참고", "근거_상태", "관찰", "누락", "근거_이미지", "검증"}
    nodes = [{c: ("" if c in blank_n else v["nodes"][n].get(c, "")) for c in NODE_COLS}
             for n in sorted(node_ids) if n in v["nodes"] and v["nodes"][n].get("class") != "Work"]
    for n in nodes:
        n["_expert"] = node_expert(marks or {}, n["id"], (xids or {}).get(n["id"], ""))
    edges = []
    for i in keep:
        e = v["edges"][i]
        row = {c: ("" if c in blank_e else e.get(c, "")) for c in EDGE_COLS}
        row["반영_요소"] = aspect_of(e, notes or {})
        if e.get("_stmt") is not None:
            row["_stmt"] = e["_stmt"]
            if e.get("다른_짝") is not None:
                row["다른_짝"] = e["다른_짝"]
            row["_expert"] = acts.expert_whys(marks or {}, f"stmt:{e['_stmt']}")
            if (sec or {}).get(f"stmt:{e['_stmt']}"):
                row["_second"] = sec[f"stmt:{e['_stmt']}"]
        if e.get("_woven"):
            row["_woven"], row["_from"] = True, e["_from"]
        elif not grade.pulled(e):
            row["관계_설명"] = ""
        edges.append(row)
    return nodes, edges


EXPERT_MEAN = ("분야별 전문가의 검수가 필요하다고 연구진이 남긴 까닭. 확실하지 않은 점을 이번에 풀지 않고 남긴 것이라 승인과 최종본을 막지 않음. "
               "여럿이면 빈 줄을 두고 이음. 남긴 것이 없으면 비어 있음. kg.ttl의 tric:expertReview와 같음.")
GLOSS = {
    "노드.csv": [("id", "노드 번호. 관계.csv의 주어, 목적어, 신분과 씬.csv의 씬, 사료_기준이 이 번호를 씀"),
                ("상위_범주", "EKC 상위 클래스(Actor, Place, Object, Event, Concept, Record, Scene 등)"),
                ("하위_범주", "TRIC 스키마의 하위 클래스 이름(인물, 시설, 복식, 사건, 사료 기준, 씬 등)"),
                ("이름", "노드 이름(씬은 씬의 제목)"), ("한자", "한자 표기"), ("다른_이름", "다른 이름들(;로 나눔)"),
                ("시기", "때(EDTF)"), ("원문_날짜", "사료에 적힌 날짜 글 그대로. 날짜 글이 둘이면 \" / \"로 이음"),
                ("근거", "이 대상임을 뒷받침하는 근거목록 키(사전 항목, 의궤 기사 등, ;로 나눔)"),
                ("승인", "사료 기준 노드만: 승인, 승인 대기, 거부"), ("승인_때", "사료 기준 노드만: 서로 다른 두 사람이 확인한 때(;로 나눔)"),
                ("사람_메모", "연구진이 이 노드(사료 기준이면 그 사료 기준 포함)를 정하며 남긴 메모 가운데 지금 값에 적은 것(값을 바꾸면 옛 값에 적은 메모는 빠짐). 여럿이면 때 차례로 빈 줄을 두고 이음"),
                (EXPERT_H, EXPERT_MEAN + " 사료 기준 노드이면 그 사료 기준에 남긴 것도, 씬이면 씬.csv와 같음"),
                (SECOND_H, "이 노드의 2차 판정 상태(아래 2차 판정). 사료 기준 노드이면 노드와 사료 기준을 따로 판정하므로 \"동의 / 사료 기준: 아직\"처럼 함께 적음. "
                           "씬이면 씬.csv와 같음. 2차 판정의 대상이 아니면 비어 있음")],
    "관계.csv": [("진술", "진술 번호. 근거.csv의 진술과 이음. 끌어온 줄과 엮은 줄은 비어 있음"),
                ("주어, 주어_이름", "주어 노드의 번호와 이름"), ("관계", "표준 어휘의 관계(ekc:depicts, ekc:participatesIn, tric:reenacts 등)"),
                ("목적어, 목적어_이름", "목적어 노드의 번호와 이름"),
                ("신분, 신분_이름", "그 일에서 주어(인물)가 지닌 신분의 노드 번호와 이름. "
                                "사료 기준에서 인물이 그 일에 참여한 줄(ekc:participatesIn)에 신분이 적혀 있을 때만 채우고 그 밖은 비어 있음. "
                                "kg.ttl의 tric:statusInEvent와 같음"),
                ("층", "진술의 층"),
                ("반영_요소", "그 진술이 보는 장면 요소. 없으면 비어 있음"),
                ("시기, 원문_날짜", "그 진술의 때와 사료의 날짜 글. 날짜 글이 둘이면 \" / \"로 이음"),
                ("판정", "연구진이 내린 판정"),
                ("일부만", "근거가 일부만 맞으면 예"), ("근거", "근거목록 키(;로 나눔). 면과 인용은 근거.csv"),
                ("근거_등급", "등급 모듈(pipeline/grade.py)이 돌려준 값"),
                ("끌어옴", "다른 진술에서 옮겨 온 줄이면 어디서 옮겼는지. 진술을 엮은 씬이 그리는 줄이면 \"엮음(진술 n)\": "
                          "n은 엮은 진술의 번호이고 면과 인용은 그 진술의 근거.csv 줄에 있음"),
                ("사람_메모", "연구진이 이 진술을 판정하거나 확인하며 남긴 메모 가운데 지금 값에 적은 것(값을 바꾸면 옛 값에 적은 메모는 빠짐)"),
                (EXPERT_H, EXPERT_MEAN + " 두 진술의 짝에 남긴 것은 그 두 진술에 모두 적음"),
                (SECOND_H, "이 진술의 2차 판정 상태(아래 2차 판정). 끌어온 줄처럼 2차 판정의 대상이 아니면 비어 있음. kg.ttl의 tric:secondReview와 같음")],
    "근거.csv": [("진술", "관계.csv의 진술 번호"), ("근거_키", "근거목록 키(근거 자료가 구절이면 구절의 키)"),
                ("면", "의궤의 면(글귀 번호, 예: K00000_005_001:2b). :0으로 끝나는 면(예: K00000_004_002:0)은 그 기사 본문에서 "
                      "첫 면 표지(1a 같은 표지) 앞에 놓인 글귀라 면 번호가 없다는 뜻(면 표지가 하나도 없는 기사는 본문 전체가 :0). "
                      "비어 있으면 면이 아니라 기사나 사전 항목 단위의 근거"),
                ("인용", "그 면에서 근거로 든 글귀. 비어 있으면 원문 인용을 적지 않은 근거")],
    "근거목록.csv": [("키", "근거목록 키(DB 약칭:레코드 번호). 구절(자료 안의 한 대목)은 위 자료 키 뒤에 @와 면 범위를 붙인 꼴"
                         "(예: 장서각센터:JSK_WA_K00000_007_001@2b-3a)"),
                  ("이름", "자료 이름"), ("DB", "DB 약칭"), ("주소", "자료의 웹 주소(구절은 위 자료의 주소)"),
                  ("이용_조건", "그 DB의 이용 조건(링크만 등)"), ("자료_종류", "근거 자료의 종류"),
                  ("종류_덧붙임", "종류에 덧붙이는 값. 없으면 비어 있음"),
                  ("기록물", "그 자료가 든 기록물의 키"),
                  ("시기", "그 자료의 때(EDTF)"),
                  ("위_자료", "구절이면 그 구절이 든 위 자료(조목 등)의 키. 위 자료 줄도 이 파일에 있음. 구절이 아니면 비어 있음"),
                  ("범위", "구절이면 그 범위: 시작 면과 그 면의 첫 글자 ~ 끝 면과 그 면의 끝 글자"
                          ". 구절이 아니면 비어 있음"),
                  ("원문_날짜", "구절이면 그 구절의 날짜 글 그대로. 구절이 아니면 비어 있음"),
                  (EXPERT_H, EXPERT_MEAN),
                  (SECOND_H, "이 자료의 종류와 시기에 대한 2차 판정 상태(아래 2차 판정). 대상이 아니면 비어 있음")],
    "씬.csv": [("씬", "씬 노드 번호"), ("이름", "씬 제목"), ("묘사", "씬의 묘사 글"), ("묘사_출처", "씬의 묘사가 온 곳: 글에서, 그림에서, 영상에서, 진술을 엮음 가운데 하나"),
              ("사료_기준", "이 씬이 잇는 사료 기준 노드(;로 나눔)"),
              ("엮은_진술", "진술을 엮은 씬이면 엮은 진술의 번호(관계.csv의 진술, ;로 나눔). 다른 씬이면 비어 있음. kg.ttl의 tric:wovenFrom과 같음"),
              ("칸1 …", "장면칸의 상태: 있음(근거 n), 닫음, 해당 없음(까닭), 비어 있음, 근거 없음. n은 서로 다른 근거 키의 수"),
              ("승인", "씬의 승인: 승인, 승인 대기, 거부"), ("승인_때", "서로 다른 두 사람이 확인한 때(;로 나눔)"),
              ("사람_메모", "연구진이 이 씬(묘사의 출처, 누락, 장면칸, 승인)을 정하며 남긴 메모 가운데 지금 값에 적은 것(값을 바꾸면 옛 값에 적은 메모는 빠짐). "
                        "장면칸의 메모는 진술로 채워지지 않은 칸의 것만"),
              (EXPERT_H, EXPERT_MEAN + " 장면칸에 남긴 것 포함"),
              (SECOND_H, "이 씬(묘사의 출처, 누락, 장면칸, 승인)의 2차 판정 상태(아래 2차 판정)")],
}
SECOND_MEAN = (("아직", "2차 판정을 아직 하지 않음"), ("동의", "1차 판정이 맞다고 봄(끝남)"),
               ("전문가 검수 필요", f"지금 자료로는 정할 수 없어 분야별 전문가의 검수가 필요하다고 2차 판정 담당 연구진이 봄. 값은 그대로이고 까닭은 {EXPERT_H} 칸에 적음(끝남)"),
               ("직접 수정(반영 전)", "2차 판정 담당 연구진이 고칠 것을 정했으나 아직 값에 반영하지 않음. 적힌 값은 고치기 전의 값"),
               ("직접 수정", "2차 판정 담당 연구진의 뜻대로 값을 고침, 적힌 값이 고친 값(끝남)"),
               ("수정 제안", "고쳐야 한다고 보아 1차 판정한 연구진이나 2차 판정 담당 연구진의 재판정을 기다림. 적힌 값은 고치기 전의 값"), ("보류", "정하지 못하고 미룸"),
               ("다시 확인", "재판정했거나, 2차 판정 뒤 값이 바뀌었거나, 2차 판정 담당 연구진의 의견을 다른 연구진이 확인하는 중이라 다시 볼 것"))


def second_text(counts: dict[str, int] | None, interim: bool, n_scene: int, final: str = "", folded: int = 0,
                by: tuple[int, int] | None = None) -> str:
    c = counts or {}
    n = sum(c.values())
    out = ("\n## 2차 판정\n\n연구진이 1차 판정한 것(이용 조건, 근거 자료, 노드, 진술, 서로 다른 근거, 사료 기준, 씬)을 다른 사람이 다시 본 상태. "
           f"줄은 상태와 상관없이 모두 담고 {SECOND_H} 칸에 상태를 적음. 끝난 것은 동의, 전문가 검수 필요, 직접 수정.\n\n"
           + "".join(f"- {s}: {m}\n" for s, m in SECOND_MEAN))
    if not n:
        return out + "\n아직 2차 판정의 대상이 없음\n"
    out += f"\n대상 {n}개(이 꾸러미의 줄이 아닌 것 포함): {SECOND.count_text(c)}\n"
    if by and any(by):
        out += f"\n끝난 것 {sum(by)}개 가운데 2차 판정 담당 연구진이 본 것 {by[0]}개, 다른 연구진이 본 것 {by[1]}개\n"
    if folded:
        out += f"\n다른 씬으로 바뀔(또는 바뀐) 씬과 그 씬의 줄에 대한 판정 {folded}개는 세지 않음\n"
    if not final:
        return out + "\n아직 끝나지 않은 대상이 있어 최종본이 아님\n"
    if final != SECOND.FINAL:
        return out + f"\n모든 대상의 2차 판정이 끝났지만 {final} 최종본이 아님\n"
    return out + ("\n모든 대상의 2차 판정이 끝나 이 골든셋이 최종본임\n" if not interim and n_scene else "\n모든 대상의 2차 판정이 끝남\n")


SCENE_TEXT = "묘사_출처가 진술을 엮음인 씬은 사람이 확인한 진술을 엮고 그 진술이 말하는 것을 문장으로 이은 씬."


GRADE_TEXT = "이 저장소에는 등급을 매기는 규칙이 들어 있지 않아 모든 줄이 해당 없음. 규칙을 넣는 자리는 pipeline/grade.py."


VIZ_LINE = f"- {goldviz.HTML}: 씬마다의 노드와 관계 그림, 관계마다의 인용과 출처와 전문가 검수의 까닭 열람용(인터넷과 로그인 없이 웹 브라우저에서 열림)\n"


def visual(files: dict[str, str], at: str) -> tuple[bytes | None, list[str]]:
    try:
        page, bad = goldviz.html_of(files, at)
    except Exception as e:
        LOG.exception("골든 셋의 시각화를 만들지 못함")
        return None, [f"만들지 못함: {type(e).__name__}: {e}"]
    for x in bad:
        LOG.warning("골든 셋의 시각화: %s", x)
    return page.encode("utf-8") if page else None, bad


def readme(interim: bool, at: str, counts: dict, dropped: int, second: dict[str, int] | None = None, final: str = "",
           unmet: dict[str, list[str]] | None = None, folded: int = 0, by: tuple[int, int] | None = None, onto: dict | None = None,
           viz: bool = False) -> str:
    if interim:
        head = ("# TRIC 지식그래프 중간본\n\n"
                "사람이 판정을 마친 줄만, 골든셋으로 채택하기 전이라 골든셋이 아님. 연구진이 확인하거나 판정한 진술과 그 끝 노드, "
                "그 진술을 가진 씬(그 씬의 사료 기준이 가진 것 포함)을 담음. 끌어온 줄은 넣지 않음.\n\n"
                f"방법: {METHOD_INTERIM}\n")
    else:
        head = ("# TRIC 지식그래프 골든셋\n\n"
                "골든셋은 받아들임 조건을 채우고 서로 다른 두 사람이 승인한 씬과, "
                "그 씬과 그 씬이 잇는 사료 기준에서 닿는 노드와 진술 가운데 연구진이 확인한 것.\n\n"
                f"방법: {METHOD}\n")
    lines = [head, f"\n만든 때: {at}\n\n## 든 것\n\n"]
    for f, k in (("씬.csv", "씬"), ("노드.csv", "노드"), ("관계.csv", "관계"), ("근거.csv", "근거"), ("근거목록.csv", "근거목록")):
        lines.append(f"- {f}: {counts[k]}줄\n")
    lines.append("- kg.ttl: 같은 노드와 진술의 RDF(Turtle). 노드와 어휘의 주소"
                 f"({rdf.BASE}/id/..., {rdf.BASE}/vocab#...)는 아직 정하지 않은 임시 주소\n")
    if onto:
        lines.append(f"- ontology.ttl: 이 꾸러미가 쓰는 온톨로지(OWL, Turtle). 클래스 {onto['클래스']}, 관계 {onto['관계']}, 속성 {onto['속성']}의 이름은 rdfs:label에 한국어로 적음. "
                     "바깥 어휘(EKC 2025 v2025.1.17, Dublin Core)의 정의는 원문 그대로 skos:definition에, 가져온 곳은 dcterms:source에 적고, "
                     "TRIC에서 그 이름을 어떻게 쓰는지는 rdfs:comment에 \"TRIC에서의 쓰임:\"으로 시작해 적음. "
                     "원문에 정의가 없거나 옮기지 않은 것(EDM), EKC의 옛 판(1.1)에서 옮긴 것은 skos:editorialNote에 밝힘. tric: 이름은 rdfs:comment가 TRIC의 정의임. "
                     "연구진이 판정한 데이터가 아니라 kg.ttl을 읽는 데 필요한 정의이고, "
                     f"스키마 판 {SCHEMA.version()}에서 만듦. kg.ttl과 함께 Protégé 같은 도구에서 열어 볼 수 있음\n")
    if viz:
        lines.append(VIZ_LINE)
    if unmet and not interim:
        lines.append("\n승인된 뒤 받아들임 조건에서 벗어난 것이 있음: "
                     + " / ".join(f"씬 {sid}의 {', '.join(xs)}" for sid, xs in sorted(unmet.items())) + "\n")
    if dropped:
        lines.append(f"\n사람이 정하지 않아 뺀 줄 {dropped}개\n")
    lines.append("\n## 칸\n")
    for f, cols in GLOSS.items():
        extra = [("못_채운_조건", "받아들임 조건 가운데 아직 채우지 못한 것")] if interim and f == "씬.csv" else []
        lines.append(f"\n### {f}\n\n" + "".join(f"- {c}: {d}\n" for c, d in cols + extra))
    lines.append(f"\n## 씬을 만든 법\n\n{SCENE_TEXT}\n")
    lines.append(second_text(second, interim, counts["씬"], final, folded, by))
    lines.append(f"\n## 근거_등급 읽는 법\n\n{GRADE_TEXT}\n")
    return "".join(lines)


def write(st: Store, v: dict, out: Path) -> dict:
    states = {r["id"]: r["state"] for r in st.q("SELECT id, state FROM stmt")}
    mm = memos(st)
    notes = stmt_notes(st)
    marks, xids = acts.expert_marks(st.q), {r["node"]: r["id"] for r in st.q("SELECT id, node FROM exemplar")}
    bd = SECOND.board(st, v)
    sec = {i["t"]: i["state"] for i in bd}
    ended = [SECOND.is_judge(i["last"]["by"]) for i in SECOND.live(bd) if i["state"] in SECOND.DONE]
    seen = (sum(ended), len(ended) - sum(ended)) if SECOND.judge_name() else None
    at = now()
    res = {}
    picks = {"golden": golden_pick(st, v, states), "interim": (*interim_pick(v, states), 0)}
    for kind, (scenes, node_ids, keep, dropped) in picks.items():
        interim = kind == "interim"
        files, counts, srows = build_files(st, v, scenes, node_ids, keep, mm, interim, notes, sec)
        d = out / kind
        d.mkdir(parents=True, exist_ok=True)
        data = {k: t.encode("utf-8") for k, t in files.items()}
        ttl, onto = (None, None) if interim else ontology.build()
        page, wrong = (None, []) if interim else visual(files, at)
        data["README.md"] = readme(interim, at, counts, dropped, SECOND.counts(i["state"] for i in SECOND.live(bd)), SECOND.final(bd, v),
                                   {sid: xs for sid in scenes if (xs := golden.unmet(v["report"]["scenes"][sid]))}, len(bd) - len(SECOND.live(bd)), seen, onto, bool(page)).encode("utf-8")
        tn, te = ttl_rows(v, node_ids, keep, notes, sec, marks, xids)
        codes = {v["code_of"][sid]: sid for sid in scenes}
        per_cut = {code: {"cut": sid, "edges": {j for j, e in enumerate(te) if e.get("출처") == code}} for code, sid in codes.items()}
        rdf.build(tn, te, per_cut, cells={sid: v["report"]["scenes"][sid] for sid in scenes}, path=d / "kg.ttl", sources=srows)
        data["kg.ttl"] = (d / "kg.ttl").read_bytes()
        if ttl:
            data["ontology.ttl"] = ttl
        if page:
            data[goldviz.HTML] = page
        for old in (goldviz.HTML, goldviz.PDF):
            if old not in data:
                (d / old).unlink(missing_ok=True)
        for k, b in data.items():
            if k != "kg.ttl":
                _write(d / k, b)
        zp = out / f"tric-kg-{kind}.zip"
        tmp = zp.with_name(zp.name + ".tmp")
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
            for k, b in data.items():
                z.writestr(k, b)
        os.replace(tmp, zp)
        res[kind] = {**counts, "뺀 줄": dropped, **({} if interim else {"시각화": wrong}), "files": data}
    return res
