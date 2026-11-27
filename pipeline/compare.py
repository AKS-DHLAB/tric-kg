"""_기준/(설계안 7절의 사람 작업)과 파이프라인 결과를 비교한다(완료 기준 1).

입력의 meta.json reference에 적힌 컷 id(W01-K01 등)로 기준 컷을 찾는다. 이름은 괄호 · 공백을 지운 꼴로 맞춘다.
id는 파이프라인이 따로 붙이므로 이름으로 비교한다.

출력: out/compare/<입력 id>.md, out/compare/<입력 id>.json
"""
from __future__ import annotations

import re

from .common import BASELINE, DATA, OUT, norm_name, read_csv, read_json, write_json


def _baseline():
    nodes = {n["id"]: n for n in read_csv(BASELINE / "설계안7절_nodes.csv")}
    edges = read_csv(BASELINE / "설계안7절_edges.csv")
    return nodes, edges


def compare_one(iid: str, base_cut: str) -> dict | None:
    bn, be = _baseline()
    if base_cut not in bn:
        return None
    on = {n["id"]: n for n in read_csv(DATA / iid / "05_nodes.csv")}
    oe = read_csv(DATA / iid / "05_edges.csv")
    reg = read_json(DATA / iid / "01_register.json")
    our_cut = reg["cut"]["id"]

    def nm(nodes, i):
        n = nodes.get(i, {})
        return norm_name(n.get("name", i))

    def alias_names(n):
        names = {norm_name(n.get("name", ""))}
        m = re.search(r"다른 이름: ([^·]+)", n.get("note", ""))
        if m:
            names |= {norm_name(x) for x in m.group(1).split(",")}
        return names

    b_dep = {e["target"]: e for e in be if e["source"] == base_cut and e["relation"] == "ekc:depicts"}
    o_dep = {e["target"]: e for e in oe if e["source"] == our_cut and e["relation"] == "ekc:depicts"}
    o_by_name = {}
    for t in o_dep:
        for a in alias_names(on.get(t, {})):
            o_by_name.setdefault(a, t)
    rows, matched_o = [], set()
    for bt, b in b_dep.items():
        bnode = bn[bt]
        ot = o_by_name.get(norm_name(bnode["name"]))
        o = o_dep.get(ot) if ot else None
        if ot:
            matched_o.add(ot)
        rows.append({
            "기준": f"{bnode['name']}({bnode['subclass']})", "결과": f"{on[ot]['name']}({on[ot]['subclass']})" if ot else "",
            "기준_확신도": b.get("확신도", ""), "결과_확신도": o.get("확신도", "") if o else "",
            "기준_판정 · 검증": f"{b.get('판정', '')} · {b.get('검증', '')}",
            "기준_AKS": bnode.get("aks_url", ""), "결과_AKS": on[ot].get("aks_url", "") if ot else "",
            "같은_AKS": bool(ot and bnode.get("aks_url") and bnode.get("aks_url") == on[ot].get("aks_url")),
            "기준_관찰": b.get("관찰", ""), "결과_관찰": o.get("관찰", "") if o else "",
        })
    extra = [f"{on[t]['name']}({on[t]['subclass']}, {o_dep[t].get('확신도', '')})" for t in o_dep if t not in matched_o]

    # 역사 지식 관계: 기준 컷의 depicts 끝에서 닿는 관계를 이름 꼴로 비교
    b_ids = set(b_dep)
    b_rel = {(nm(bn, e["source"]), e["relation"], nm(bn, e["target"])) for e in be
             if e["relation"] not in ("ekc:depicts",) and not e["source"].startswith("W")
             and (e["source"] in b_ids or e["target"] in b_ids)}
    o_rel = {(nm(on, e["source"]), e["relation"], nm(on, e["target"])) for e in oe
             if e["relation"] != "ekc:depicts" and not e["source"].startswith("W")}
    hit = sorted(b_rel & o_rel)
    n_b = len(b_dep)
    n_hit = sum(1 for r in rows if r["결과"])
    res = {"input_id": iid, "base_cut": base_cut, "our_cut": our_cut,
           "depicts_base": n_b, "depicts_ours": len(o_dep), "depicts_matched": n_hit,
           "recall": round(n_hit / n_b, 3) if n_b else None, "rows": rows, "extra": extra,
           "relations_base": sorted(b_rel), "relations_matched": hit,
           "relations_ours": len(o_rel),
           "images_base": sum(1 for e in be if e["source"] == base_cut and e["relation"] == "dcterms:hasPart"),
           "images_ours": len(reg["images"])}
    return res


def to_md(r: dict) -> str:
    L = [f"# 비교: {r['input_id']}(결과 {r['our_cut']}) ↔ 설계안 7절 {r['base_cut']}", "",
         f"기준은 사람이 검토한 예시 데이터다(이미지 {r['images_base']}장). 파이프라인은 같은 구간의 이미지 "
         f"{r['images_ours']}장을 받았다. id는 따로 붙으므로 이름(괄호 · 공백을 지운 꼴, 다른 이름 포함)으로 맞췄다. "
         "기준의 판정 · 검증은 사람이 쓴 것이고, 결과의 판정은 비어 있다(사람 몫).", "",
         f"- 기준의 depicts {r['depicts_base']}개 가운데 결과에도 있는 것: {r['depicts_matched']}개"
         f"(재현율 {r['recall']})",
         f"- 결과의 depicts: {r['depicts_ours']}개(기준에 없는 것 {len(r['extra'])}개)",
         f"- 기준 컷에 닿는 역사 지식 관계 {len(r['relations_base'])}개 가운데 결과에도 있는 것: {len(r['relations_matched'])}개", "",
         "## depicts", "", "| 기준 | 결과 | 확신도(기준 / 결과) | 기준의 판정 · 검증 | AKS 같음 | 기준 관찰 | 결과 관찰 |",
         "|---|---|---|---|---|---|---|"]
    for x in r["rows"]:
        L.append(f"| {x['기준']} | {x['결과'] or '없음'} | {x['기준_확신도']} / {x['결과_확신도']} | {x['기준_판정 · 검증']} | "
                 f"{'예' if x['같은_AKS'] else ('아니오' if x['결과'] else '')} | {x['기준_관찰']} | {x['결과_관찰'][:80]} |")
    L += ["", "## 결과에만 있는 depicts", ""] + [f"- {x}" for x in r["extra"]] + ["", "## 역사 지식 관계", ""]
    m = set(map(tuple, r["relations_matched"]))
    for x in r["relations_base"]:
        L.append(f"- {'[같음]' if tuple(x) in m else '[결과에 없음]'} {x[0]} {x[1]} {x[2]}")
    return "\n".join(L) + "\n"


def run_all() -> list[str]:
    done = []
    for p in sorted(DATA.glob("*/05_nodes.csv")):
        iid = p.parent.name
        meta = read_json(DATA / iid / "input" / "meta.json") or {}
        refs = " ".join(meta.get("reference", []) if isinstance(meta.get("reference"), list) else [])
        m = re.search(r"W\d{2}-K\d{2}", refs)
        if not m or "설계안" not in refs:
            continue
        r = compare_one(iid, m.group(0))
        if r is None:
            continue
        (OUT / "compare").mkdir(parents=True, exist_ok=True)
        write_json(OUT / "compare" / f"{iid}.json", r)
        (OUT / "compare" / f"{iid}.md").write_text(to_md(r), encoding="utf-8")
        done.append(iid)
    return done
