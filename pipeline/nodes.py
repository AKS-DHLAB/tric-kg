"""사람이 노드를 만들고 잇는 일, 장소 계층과 의례 나무."""
from __future__ import annotations

import re

from . import edtf
from . import schema as SCHEMA
from .common import DATA, SUBCLASS, josa, new_node_id, norm_name, now, read_json, registry, registry_lock, write_json
from .schema import BROADER, DOCUMENTS, HELD_AT, NEXT, WITHIN, WORN_IN

PLACE_LEVELS = ["지역", "시설", "전각", "구획"]
PLACE_TYPE = "장소"
PLACE_SUBS = [PLACE_TYPE] + PLACE_LEVELS
RITUAL = "개념(의례)"
STATUS, ROLE = "개념(신분)", "개념(역할)"
PERSON_SUBS = [STATUS, ROLE]
LEVEL_RANK = {lv: i for i, lv in enumerate(PLACE_LEVELS)}

LINK_RELS = {
    WITHIN: "안에 있음",
    "dcterms:type": "유형",
    BROADER: "상위 유형",
    "dcterms:hasPart": "구성 절차",
    NEXT: "앞 절차(이 절차가 그 다음)",
    DOCUMENTS: "기록한 일",
    HELD_AT: "열린 곳",
    WORN_IN: "입는 의례",
}
EVENT_SUBS = ["사건", "행사"]
RECORD_SUBS = ["의궤", "회화", "문헌"]
CLOTHING_SUBS = ["복장", "복식"]
CONF = ("확실", "추정")
PERIOD_RE = re.compile(r"^\d{3,4}(-\d{3,4})?$")


class NodeError(Exception):
    pass


def period_range(v: str) -> tuple[int, int] | None:
    v = (v or "").strip()
    p = edtf.parse(v)
    if p.kind not in ("빈칸", "알 수 없음"):
        return (-9999 if p.lo is None else p.lo, p.hi)
    m = re.search(r"(\d{3,4})\s*(?:[-~]\s*(\d{3,4}))?", v)
    if not m:
        return None
    a = int(m.group(1))
    b = int(m.group(2)) if m.group(2) else a
    return (min(a, b), max(a, b))


def periods_overlap(a: str, b: str) -> bool | None:
    ra, rb = period_range(a), period_range(b)
    if not ra or not rb:
        return None
    return ra[0] <= rb[1] and rb[0] <= ra[1]


def clean_period(v: str) -> str:
    raw = (v or "").strip()
    v = edtf.normalize(raw)
    if not v:
        return ""
    m = re.fullmatch(r"(\d{3,4})[-~/](\d{3,4})", raw.replace(" ", ""))
    if m and int(m.group(1)) > int(m.group(2)):
        raise NodeError(f"시기의 앞 연도가 뒤 연도보다 큽니다: {raw}")
    if not edtf.valid(v):
        raise NodeError(f"시기는 EDTF 꼴로 적으세요(1866 · 1866-05-05 · 1721/1724 · 1866? · [1636,1637] · [..1801] · 18XX). 입력한 값: {raw}")
    return v


def active(c: dict) -> bool:
    return c.get("status") != "그만 씀"


def links(c: dict, rel: str | None = None) -> list[dict]:
    return [x for x in c.get("links") or [] if rel is None or x.get("rel") == rel]


def link_targets(c: dict, rel: str) -> list[str]:
    return [x["to"] for x in links(c, rel)]


def place_entities(cons: dict | None = None) -> dict[str, dict]:
    cons = cons if cons is not None else registry()["concepts"]
    return {k: v for k, v in cons.items() if v.get("subclass") in PLACE_LEVELS and active(v)}


def by_subclass(subs: list[str], cons: dict | None = None, formal_only: bool = False) -> dict[str, dict]:
    cons = cons if cons is not None else registry()["concepts"]
    return {k: v for k, v in cons.items() if v.get("subclass") in subs and active(v)
            and (not formal_only or v.get("status") == "정식")}


def find_name(cons: dict, subs: list[str], name: str) -> str | None:
    k = norm_name(name)
    if not k:
        return None
    hits = [c for c in cons.values() if c.get("subclass") in subs and active(c) and (
        norm_name(c.get("name", "")) == k or k in {norm_name(a) for a in c.get("aliases") or []})]
    hits.sort(key=lambda c: (c.get("status") != "정식", c["id"]))
    return hits[0]["id"] if hits else None


def tree(subs: list[str], rel: str, cons: dict | None = None) -> tuple[list[str], dict[str, list[str]]]:
    cons = cons if cons is not None else registry()["concepts"]
    nodes = by_subclass(subs, cons)
    kids: dict[str, list[str]] = {}
    has_parent: set[str] = set()
    for nid, c in nodes.items():
        for x in links(c, rel):
            if x["to"] not in nodes:
                continue
            if rel == "dcterms:hasPart":
                kids.setdefault(nid, []).append(x["to"])
                has_parent.add(x["to"])
            else:
                kids.setdefault(x["to"], []).append(nid)
                has_parent.add(nid)

    def key(i: str):
        c = nodes[i]
        return (LEVEL_RANK.get(c.get("subclass"), 9), c.get("name", ""))
    for k in kids:
        if rel == "dcterms:hasPart":
            order = {x["to"]: (x.get("order") or 99) for x in links(nodes[k], rel)}
            kids[k].sort(key=lambda i: (order.get(i, 99), nodes[i].get("name", "")))
        else:
            kids[k].sort(key=key)
    roots = sorted((i for i in nodes if i not in has_parent), key=key)
    return roots, kids


def ancestors(nid: str, cons: dict | None = None) -> list[str]:
    cons = cons if cons is not None else registry()["concepts"]
    out, cur = [], nid
    while True:
        ups = link_targets(cons.get(cur) or {}, WITHIN)
        if not ups or ups[0] in out or ups[0] == nid:
            return out
        out.append(ups[0])
        cur = ups[0]


def ritual_ups(nid: str, cons: dict) -> set[str]:
    wholes: dict[str, set[str]] = {}
    for k, c in cons.items():
        for t in link_targets(c, "dcterms:hasPart"):
            wholes.setdefault(t, set()).add(k)
    out, stack = set(), [nid]
    while stack:
        x = stack.pop()
        for y in set(link_targets(cons.get(x) or {}, BROADER)) | wholes.get(x, set()):
            if y not in out:
                out.add(y)
                stack.append(y)
    out.discard(nid)
    return out


def descendants(nid: str, rel: str = WITHIN, cons: dict | None = None) -> list[str]:
    cons = cons if cons is not None else registry()["concepts"]
    subs = PLACE_LEVELS if rel == WITHIN else [RITUAL]
    roots, kids = tree(subs, rel, cons)
    out, stack = [], list(kids.get(nid, []))
    while stack:
        x = stack.pop()
        if x in out or x == nid:
            continue
        out.append(x)
        stack.extend(kids.get(x, []))
    return out


def place_type_of(nid: str, cons: dict | None = None) -> str | None:
    cons = cons if cons is not None else registry()["concepts"]
    c = cons.get(nid) or {}
    if c.get("subclass") == PLACE_TYPE:
        return nid
    t = link_targets(c, "dcterms:type")
    return t[0] if t else None


def label(nid: str, cons: dict | None = None) -> str:
    cons = cons if cons is not None else registry()["concepts"]
    c = cons.get(nid) or {}
    ups = [cons[u]["name"] for u in reversed(ancestors(nid, cons)) if u in cons]
    return " > ".join(ups + [c.get("name", nid)])


def checked_source(rec: dict) -> dict:
    return {"db": rec.get("db", ""), "db_label": rec.get("db", ""), "db_id": "", "name": rec.get("headword", ""),
            "hanja": rec.get("hanja", ""), "url": rec["url"], "gloss": rec.get("excerpt", "")[:300],
            "checked": {"opened": bool(rec.get("opened")), "http_status": rec.get("http_status"),
                        "headword": rec.get("headword", ""), "at": rec.get("checked_at") or now()}}


def basis_source(basis: dict) -> tuple[dict, str]:
    k = (basis or {}).get("kind")
    if k == "aks":
        rec = basis.get("rec") or {}
        if not rec.get("opened") or not rec.get("headword"):
            raise NodeError("AKS 주소가 열리지 않았거나 표제어를 읽지 못했습니다. 주소를 확인하세요.")
        return checked_source(rec), f"{rec.get('db', '')} 「{rec.get('headword', '')}」(사람이 주소를 붙임)"
    if k == "input":
        iid = basis.get("id", "")
        if not re.fullmatch(r"E\d-\d{2}(-\d{1,2})?", iid or ""):
            raise NodeError(f"근거 자료 번호가 아닙니다: {iid}")
        meta = read_json(DATA / iid / "input" / "meta.json") or _source_meta(iid)
        if not meta or meta.get("kind", "")[:1] != "E":
            raise NodeError(f"근거 자료가 아닙니다: {iid}")
        src = meta.get("source") or {}
        return ({"db": "근거 입력", "db_label": f"근거 입력 {iid} 「{meta.get('title', '')}」", "db_id": iid,
                 "name": meta.get("title", ""), "hanja": "", "url": src.get("url", "")},
                f"근거 자료 {iid} 「{meta.get('title', '')}」")
    if k == "exemplar":
        from . import exemplar
        ex = exemplar.get(basis.get("id", ""))
        if not ex:
            raise NodeError(f"없는 사료 기준입니다: {basis.get('id')}")
        try:
            no = int(basis.get("no") or 0)
        except (TypeError, ValueError):
            no = 0
        srcs = {s["no"]: s for s in ex["exemplar"].get("sources", [])}
        s = srcs.get(no)
        if not s:
            raise NodeError(f"사료 기준 {ex['id']}에 사료 {no}번이 없습니다")
        return ({"db": "모범 예시", "db_label": f"사료 기준 {ex['id']}의 사료 {no}", "db_id": f"{ex['id']}#{no}",
                 "name": s.get("title", ""), "hanja": "", "url": s.get("url", ""), "gloss": s.get("quote", "")[:300]},
                f"사료 기준 {ex['id']}의 사료 {no} 「{s.get('title', '')}」")
    raise NodeError("근거를 하나 고르세요(AKS 레코드 주소, 근거 자료, 사료 기준의 사료 기사).")


def _source_meta(iid: str) -> dict | None:
    from .common import INPUTS, ROOT
    for root in (ROOT / "올린입력", INPUTS):
        m = read_json(root / iid / "meta.json")
        if m:
            return m
    return None


def _new_id(cons: dict, subclass: str) -> str:
    return new_node_id(cons, SUBCLASS[subclass][1])


def _check_link(cons: dict, nid: str, rel: str, to: str) -> None:
    c, t = cons.get(nid), cons.get(to)
    if not c or not t:
        raise NodeError(f"없는 노드입니다: {to if c else nid}")
    if to == nid:
        raise NodeError("자기 자신에게는 이을 수 없습니다")
    if not SCHEMA.relation_allowed(rel, c["subclass"], t["subclass"]):
        raise NodeError(f"{SCHEMA.display_name(c['subclass'])} {LINK_RELS.get(rel, rel)} {josa(SCHEMA.display_name(t['subclass']), '은/는')} "
                        "스키마에 없는 조합입니다")
    if rel == WITHIN:
        rc, rt = LEVEL_RANK.get(c["subclass"], -1), LEVEL_RANK.get(t["subclass"], -1)
        if rt >= rc:
            raise NodeError(josa(f"{t['name']}({t['subclass']})", "은/는") + f" {c['name']}({c['subclass']})보다 위 단계가 아닙니다")
        if rc - rt != 1:
            raise NodeError(josa(f"{c['name']}({c['subclass']})", "은/는") + f" 한 단계 위({PLACE_LEVELS[rc - 1]})의 곳에만 이을 수 있습니다. "
                            f"{t['name']}({t['subclass']}) 안에 두려면 그 사이의 곳을 먼저 만들어 이으세요")
        if nid in ancestors(to, cons) or nid == to:
            raise NodeError("그렇게 이으면 계층이 순환합니다. 자기 안에 있는 곳 안에는 둘 수 없습니다.")
    if rel in (BROADER, "dcterms:hasPart", NEXT):
        seen, stack = set(), [to]
        while stack:
            x = stack.pop()
            if x == nid:
                raise NodeError("그렇게 이으면 나무가 순환합니다. 자기 아래에 있는 것을 위에 둘 수 없습니다.")
            if x in seen:
                continue
            seen.add(x)
            stack.extend(link_targets(cons.get(x) or {}, rel))


def put_link(cons: dict, nid: str, rel: str, to: str, by: str, verification: str = "인간 확인", conf: str = "확실",
             basis: str = "", note: str = "", order: int | None = None, replace: bool = False,
             opened: bool | None = None) -> dict:
    if rel not in LINK_RELS:
        raise NodeError(f"모르는 관계입니다: {rel}")
    _check_link(cons, nid, rel, to)
    c = cons[nid]
    keep = [x for x in c.get("links") or [] if not (x.get("rel") == rel and (replace or x.get("to") == to))]
    row = {"rel": rel, "to": to, "확신도": conf if conf in CONF else "확실", "근거": basis, "검증": verification,
           "by": by, "at": now(), "note": note}
    if order:
        row["order"] = int(order)
    if opened is not None and basis:
        row["열어 봄"] = bool(opened)
    c["links"] = keep + [row]
    return row


def drop_link(cons: dict, nid: str, rel: str, to: str) -> bool:
    c = cons.get(nid) or {}
    before = len(c.get("links") or [])
    c["links"] = [x for x in c.get("links") or [] if not (x.get("rel") == rel and x.get("to") == to)]
    return len(c["links"]) != before


def create(by: str, name: str, subclass: str, basis: dict, hanja: str = "", within: str = "", type_: str = "",
           broader: str = "", period: str = "", period_basis: str = "", verification: str = "인간 확인",
           whole: str = "", order: int | None = None) -> tuple[str, dict]:
    name = " ".join((name or "").split())[:100]
    if not name:
        raise NodeError("이름을 넣으세요")
    if subclass not in SCHEMA.subclasses(True) or SCHEMA.is_media(subclass) or subclass in ("미분류", "모범 예시"):
        raise NodeError(f"사람이 만들 수 있는 종류가 아닙니다: {subclass}")
    period = clean_period(period)
    src, note = basis_source(basis)
    with registry_lock() as reg:
        cons = reg["concepts"]
        dup = find_name(cons, [subclass], name)
        if dup:
            raise NodeError(f"같은 이름의 {SCHEMA.display_name(subclass)} 노드가 이미 있습니다: {dup} {cons[dup]['name']}")
        nid = _new_id(cons, subclass)
        cons[nid] = {"id": nid, "class": SUBCLASS[subclass][0], "subclass": subclass, "name": name,
                     "hanja": (hanja or "").strip()[:40], "aliases": [], "first_input": "", "basis": "사람",
                     "status": "정식", "evidence_status": "사람 확인", "source": src,
                     "status_note": f"사람이 만듦: {note}({by})", "inputs": [], "made": {"by": by, "at": now()}}
        if period:
            cons[nid]["period"] = period
            cons[nid]["period_basis"] = (period_basis or "").strip()[:300]
        try:
            if within:
                put_link(cons, nid, WITHIN, within, by, verification, replace=True)
            if type_:
                put_link(cons, nid, "dcterms:type", type_, by, verification, replace=True)
            if broader:
                put_link(cons, nid, BROADER, broader, by, verification)
            if whole:
                if subclass != RITUAL or (cons.get(whole) or {}).get("subclass") != RITUAL:
                    raise NodeError("구성 절차는 의례끼리만 잇습니다")
                put_link(cons, whole, "dcterms:hasPart", nid, by, verification, order=order)
                prev = [x["to"] for x in cons[whole].get("links") or []
                        if x.get("rel") == "dcterms:hasPart" and order and x.get("order") == order - 1 and x.get("to") in cons]
                if prev:
                    put_link(cons, nid, NEXT, prev[0], by, verification)
        except NodeError:
            if whole and whole in cons:
                drop_link(cons, whole, "dcterms:hasPart", nid)
            del cons[nid]
            raise
        return nid, dict(cons[nid])


def set_period(nid: str, period: str, basis_text: str, by: str) -> tuple[dict, dict]:
    period = clean_period(period)
    with registry_lock() as reg:
        c = reg["concepts"].get(nid)
        if not c:
            raise NodeError(f"없는 노드입니다: {nid}")
        before = dict(c)
        if period:
            c["period"], c["period_basis"] = period, (basis_text or "").strip()[:300]
            c["period_by"] = {"by": by, "at": now()}
        else:
            for k in ("period", "period_basis", "period_by"):
                c.pop(k, None)
        return before, dict(c)


def edit_links(nid: str, rel: str, to: str, by: str, remove: bool = False, conf: str = "확실", basis: str = "",
               order: int | None = None) -> tuple[dict, dict]:
    with registry_lock() as reg:
        cons = reg["concepts"]
        c = cons.get(nid)
        if not c:
            raise NodeError(f"없는 노드입니다: {nid}")
        before = {"links": list(c.get("links") or [])}
        if remove:
            if not drop_link(cons, nid, rel, to):
                raise NodeError("그 관계가 없습니다")
        else:
            put_link(cons, nid, rel, to, by, "인간 확인", conf, basis, order=order,
                     replace=rel in (WITHIN, "dcterms:type"))
        return before, {"links": list(c.get("links") or [])}


def promote_with_basis(nid: str, by: str, basis: dict) -> tuple[dict, dict]:
    from . import accept
    src, note = basis_source(basis)
    with registry_lock() as reg:
        before, _ = accept.promote_in(reg["concepts"], nid, by, "근거")
        c = reg["concepts"][nid]
        c["handled"]["was_source"] = before.get("source")
        c["handled"]["was_evidence_status"] = before.get("evidence_status")
        c["source"], c["evidence_status"] = src, "사람 확인"
        c["status_note"] = f"사람이 근거를 골라 정식 노드로 올림: {note}({by})"
        c["handled"]["basis"] = {k: v for k, v in basis.items() if k != "rec"} | ({"url": src.get("url")} if src.get("url") else {})
        return before, dict(c)


def _fetch(url: str) -> dict:
    from .s4_evidence import Web, fetch_record
    return fetch_record(Web.fresh(), url)


def seed_places(data: dict, by: str = "Claude", fetch=_fetch, dry: bool = False) -> list[str]:
    log: list[str] = []
    recs: dict[str, dict] = {}
    for x in (data.get("types") or []) + (data.get("places") or []):
        u = (x.get("aks_url") or "").strip()
        if u and u not in recs:
            recs[u] = fetch(u)
            r = recs[u]
            if not r.get("opened"):
                log.append(f"주소가 열리지 않음: {x['name']} {u} ({r.get('error', '')})")
            elif norm_name(r.get("headword", "")) != norm_name(x.get("aks_title") or x["name"]):
                log.append(f"표제어가 다름: {x['name']} {u} -> 「{r.get('headword', '')}」(조사 때 「{x.get('aks_title', '')}」)")
    with registry_lock() as reg:
        cons = reg["concepts"]
        ids: dict[str, str] = {}

        def upsert(x: dict, sub: str) -> str:
            nid = find_name(cons, PLACE_SUBS, x["name"])
            rec = recs.get((x.get("aks_url") or "").strip())
            if nid:
                c = cons[nid]
                if c["subclass"] != sub:
                    log.append(f"종류 옮김: {nid} {c['name']} {c['subclass']} -> {sub}")
                    c["subclass_was"] = c["subclass"]
                    c["subclass"] = sub
                if rec and rec.get("opened") and (c.get("source") or {}).get("url") == rec["url"] \
                        and not (c["source"].get("checked") or {}).get("opened"):
                    c["source"]["checked"] = checked_source(rec)["checked"]
                if rec and rec.get("opened") and (not c.get("source") or (c.get("source") or {}).get("url") != rec["url"]):
                    if (c.get("source") or {}).get("url"):
                        log.append(f"근거 바꿈: {nid} {c['name']} {(c.get('source') or {}).get('url')} -> {rec['url']}")
                        c["source_was"] = c.get("source")
                    c["source"], c["evidence_status"] = checked_source(rec), "자동 후보"
                if c.get("status") == "제안" and rec and rec.get("opened"):
                    c["status"], c["status_note"] = "정식", f"공간 씨앗(근거 {rec.get('db', '')} 「{rec.get('headword', '')}」)"
                    log.append(f"정식으로: {nid} {c['name']}")
            else:
                nid = _new_id(cons, sub)
                cons[nid] = {"id": nid, "class": SUBCLASS[sub][0], "subclass": sub, "name": x["name"],
                             "hanja": x.get("hanja", ""), "aliases": [], "first_input": "", "basis": "씨앗",
                             "status": "정식" if rec and rec.get("opened") else "제안",
                             "status_note": "공간 씨앗" + ("" if rec and rec.get("opened") else "(근거 주소 없음: 사람이 근거를 골라 정식 노드로)"),
                             "inputs": [], "made": {"by": by, "at": now(), "how": "씨앗"}}
                if rec and rec.get("opened"):
                    cons[nid]["source"], cons[nid]["evidence_status"] = checked_source(rec), "자동 후보"
                log.append(f"만듦: {nid} {x['name']}({sub})")
            if x.get("note"):
                cons[nid]["seed_note"] = x["note"][:500]
            have = {norm_name(cons[nid]["name"])} | {norm_name(y) for y in cons[nid].get("aliases") or []}
            for y in x.get("aliases") or []:
                if norm_name(y) and norm_name(y) not in have:
                    cons[nid].setdefault("aliases", []).append(y)
                    have.add(norm_name(y))
                    log.append(f"다른 이름: {nid} {cons[nid]['name']} += {y}")
            return nid

        for x in data.get("types") or []:
            ids[x["name"]] = upsert(x, PLACE_TYPE)
        for x in sorted(data.get("places") or [], key=lambda p: LEVEL_RANK.get(p.get("level"), 9)):
            if x.get("level") not in PLACE_LEVELS:
                log.append(f"단계를 모름, 건너뜀: {x.get('name')} {x.get('level')}")
                continue
            ids[x["name"]] = upsert(x, x["level"])
        for x in data.get("places") or []:
            nid = ids.get(x["name"])
            if not nid:
                continue
            for rel, key in ((WITHIN, "within"), ("dcterms:type", "type")):
                to = ids.get(x.get(key) or "")
                if x.get(key) and not to:
                    log.append(f"{x['name']}의 {key} {x[key]}를 목록에서 찾지 못함")
                    continue
                u = (x.get("aks_url") or "").strip()
                for row in links(cons[nid], rel):
                    if to and row["to"] == to and u and row.get("근거") == u:
                        row["열어 봄"] = bool((recs.get(u) or {}).get("opened"))
                if to and to not in link_targets(cons[nid], rel):
                    try:
                        u = (x.get("aks_url") or "").strip()
                        put_link(cons, nid, rel, to, by, "LLM 초안", basis=u, replace=True,
                                 opened=bool((recs.get(u) or {}).get("opened")) if u else None)
                        log.append(f"이음: {cons[nid]['name']} {LINK_RELS[rel]} {cons[to]['name']}")
                    except NodeError as e:
                        log.append(f"잇지 못함: {x['name']} {rel} {x.get(key)}: {e}")
        if dry:
            raise _DryRun(log)
    return log


def seed_rituals(data: dict, by: str = "Claude", fetch=_fetch, dry: bool = False) -> list[str]:
    log: list[str] = []
    opened: dict[str, bool] = {}
    for x in (data.get("broader") or []) + (data.get("parts") or []) + (data.get("next") or []):
        u = (x.get("basis_url") or "").strip()
        if u and u not in opened:
            opened[u] = bool(fetch(u).get("opened"))
            if not opened[u]:
                log.append(f"근거 주소가 열리지 않음: {u}")
    with registry_lock() as reg:
        cons = reg["concepts"]
        for x in data.get("new_nodes") or []:
            if find_name(cons, [RITUAL], x["name"]):
                continue
            u = (x.get("aks_url") or "").strip()
            rec = fetch(u) if u else {}
            nid = _new_id(cons, RITUAL)
            ok = bool(rec.get("opened"))
            cons[nid] = {"id": nid, "class": SUBCLASS[RITUAL][0], "subclass": RITUAL, "name": x["name"], "hanja": x.get("hanja", ""),
                         "aliases": [a for a in x.get("aliases") or [] if a != x["name"]][:10], "first_input": "", "basis": "씨앗",
                         "status": "정식" if ok else "제안",
                         "status_note": "의례 나무 씨앗" + ("" if ok else "(근거 주소가 열리지 않음)"),
                         "inputs": [], "made": {"by": by, "at": now(), "how": "씨앗"}, "seed_note": (x.get("why") or "")[:500]}
            if ok:
                cons[nid]["source"], cons[nid]["evidence_status"] = checked_source(rec), "자동 후보"
                if norm_name(rec.get("headword", "")) != norm_name(x.get("aks_title") or x["name"]):
                    log.append(f"표제어가 다름: {x['name']} -> 「{rec.get('headword', '')}」(본문 근거)")
            log.append(f"만듦: {nid} {x['name']}" + ("" if ok else "(제안)"))
        for rel, items, a, b in ((BROADER, data.get("broader") or [], "narrower", "broader"),
                                 ("dcterms:hasPart", data.get("parts") or [], "whole", "part"),
                                 (NEXT, data.get("next") or [], "later", "earlier")):
            for x in items:
                s, t = find_name(cons, [RITUAL], x.get(a, "")), find_name(cons, [RITUAL], x.get(b, ""))
                if not s or not t:
                    log.append(f"노드를 찾지 못함: {x.get(a)} {LINK_RELS[rel]} {x.get(b)}")
                    continue
                if t in link_targets(cons[s], rel):
                    for row in links(cons[s], rel):
                        u = (x.get("basis_url") or "").strip()
                        if row["to"] == t and u and row.get("근거") == u:
                            row["열어 봄"] = opened.get(u, False)
                    continue
                try:
                    u = (x.get("basis_url") or "").strip()
                    put_link(cons, s, rel, t, by, "LLM 초안", conf=x.get("confidence", "확실"), basis=u,
                             note=(x.get("quote") or "")[:300], order=x.get("order"), opened=opened.get(u) if u else None)
                    log.append(f"이음: {cons[s]['name']} {LINK_RELS[rel]} {cons[t]['name']}")
                except NodeError as e:
                    log.append(f"잇지 못함: {x.get(a)} {rel} {x.get(b)}: {e}")
        if dry:
            raise _DryRun(log)
    return log


class _DryRun(Exception):
    def __init__(self, log):
        super().__init__("dry")
        self.log = log


ROLE_NAMES: list[str] = []
FIXES: dict[tuple[str, str], str] = {}


def migrate_v050(fetch=_fetch, dry: bool = False) -> list[str]:
    log: list[str] = []
    fixed = {}
    for (sub, name), u in FIXES.items():
        fixed[(sub, name)] = fetch(u)
    with registry_lock() as reg:
        cons = reg["concepts"]
        for c in cons.values():
            if c.get("subclass") == STATUS and norm_name(c["name"]) in {norm_name(x) for x in ROLE_NAMES}:
                c["subclass_was"], c["subclass"] = c["subclass"], ROLE
                log.append(f"신분 -> 역할: {c['id']} {c['name']}")
            if c.get("subclass") == "건축 요소" and norm_name(c["name"]) == norm_name("월대"):
                c["subclass_was"], c["subclass"] = c["subclass"], PLACE_TYPE
                log.append(f"건축 요소 -> 장소 유형: {c['id']} {c['name']}")
            for (sub, name), rec in fixed.items():
                if c.get("subclass") == sub and norm_name(c["name"]) == norm_name(name) and rec.get("opened") \
                        and (c.get("source") or {}).get("url") != rec["url"]:
                    c["source_was"] = c.get("source")
                    c["source"], c["evidence_status"] = checked_source(rec), "자동 후보"
                    log.append(f"근거 바꿈: {c['id']} {c['name']} -> {rec['url']}(「{rec.get('headword', '')}」)")
        if dry:
            raise _DryRun(log)
    n = 0
    for p in sorted(DATA.glob("*/03_match.json")):
        m = read_json(p) or {}
        touched = False
        for dp in m.get("depicts") or []:
            if "착용_신분" in dp:
                was = dp.pop("착용_신분")
                if not dp.get("입은_사람"):
                    dp["입은_사람"] = was
                touched = True
        if touched:
            write_json(p, m)
            n += 1
    log.append(f"03_match.json의 칸 이름을 옮김(착용_신분 -> 입은_사람): {n}개")
    return log


def summary_line(c: dict) -> str:
    return f"{c['id']} {c['name']}({SCHEMA.display_name(c['subclass'])})"


__all__ = ["NodeError", "create", "put_link", "drop_link", "edit_links", "set_period", "promote_with_basis", "seed_places",
           "seed_rituals", "migrate_v050", "tree", "ancestors", "descendants", "place_type_of", "label", "find_name",
           "period_range", "periods_overlap", "clean_period", "josa"]
