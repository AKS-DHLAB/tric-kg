"""모범 예시(결정 46, v0.5.0 계획 4.1 · 4.2): 사람이 사료 · 의례서로 쓴 기준. 재현 장면을 여기에 잇고 비교해 판정한다.

자리
- 내용: 올린입력/<M1-##>/meta.json(다른 자료와 같은 자리, kind "M1"). 고칠 때마다 옛 판을 올린입력/<id>/versions/<판>.json에
  남긴다(판 1이 처음 쓴 것).
- 기록: $TRIC_VAR/exemplars/events.jsonl(덧붙이기만). 작성 · 수정 · 승인 · 거부 한 줄씩. 지금 상태(승인 대기 · 승인 · 거부)는
  기록의 마지막 줄에서 나온다.
- 노드: 처음 쓸 때 등록부에 하위 클래스 "모범 예시"(V##) 노드를 세운다. 5단계가 이 파일을 읽어 노드와 관계를 싣는다(LLM 없음).

내용(meta["exemplar"])
  genre: 사건 · 의례 규범
  when: {"text": 원문 날짜(의례 규범이면 의례서와 그 시기), "year": "1636" · "1721-1724", "conf", "basis"}
  event: {"node": 사건 노드 id, "conf", "basis"}              속한 사건(선택)
  sources: [{"no", "title", "url", "quote", "checked"}]       사료 기사(번호가 칸의 근거로 쓰인다)
  ritual: {"node": 의례 노드 id, "conf", "basis", "note"}      일의 유형
  places: [{"node": 공간 개체 id, "conf", "basis", "note"}]    확정은 확실, 후보는 추정
  place_note: 글(예: 전각 미상, 후보 문정전 · 숭문당)
  people: [{"person": 인물 id, "name": 글(노드가 없을 때), "status": 신분 id, "role": 역할 id, "count", "conf", "basis", "note"}]
  attire: [{"wearer": 신분이나 역할 id, "item": 복식 · 복장 id(물품은 wears의 짝이 아니다), "conf", "basis", "note"}]
  layout: {"text": 배치 · 인원 · 자세의 글, "conf", "basis"}
  note: 글
  확신도(conf)는 확실 · 추정 · 미상. 미상인 칸은 그래프에 관계로 들지 않는다(모르는 것을 모른다고 적는 것도 올바른 정보다).

승인(물음 13): 새로 쓰면 승인 대기. 승인자(config.toml [server] exemplar_approvers)만 승인 · 거부한다. 거부는 사유가 있어야 한다.
승인자가 아닌 사람이 승인된 것 · 거부된 것을 고치면 승인 대기로 돌아간다. 승인자가 고치면 상태를 그대로 두거나(수정함(승인 유지))
고치고 승인한다. 승인자가 쓴 것은 본인이 승인할 수 있다(작성하고 승인함).
"""
from __future__ import annotations

import json
import re
import threading
import time
from pathlib import Path

from . import schema as SCHEMA
from .common import SUBCLASS, UPLOADS, append_jsonl, josa, new_node_id, now, read_json, registry, registry_lock, var_dir, write_json

KIND = "M1"
KIND_NAME = "모범 예시"
WAIT, OK, NO = "승인 대기", "승인", "거부"
GENRES = ("사건", "의례 규범")
CONF = ("확실", "추정", "미상")
FIELD_NAMES = {"title": "제목", "genre": "갈래", "when": "때", "event": "속한 사건", "sources": "사료", "ritual": "일의 유형",
               "places": "장소", "place_note": "장소 메모", "people": "사람", "attire": "복식", "layout": "배치 · 인원 · 자세",
               "note": "메모"}
ID_RE = re.compile(r"^M1-\d{2,4}$")  # 99를 넘으면 세 자리(M1-100)
URL_RE = re.compile(r"^https?://[^\s<>\"'{}|\\^`]{3,500}$")


class ExemplarError(Exception):
    def __init__(self, msg: str, code: int = 400):
        super().__init__(msg)
        self.msg, self.code = msg, code


def stamp(t: str) -> str:
    """'2026-11-20T21:30:05+09:00' -> '261120-2130'(사용자가 정한 기록 꼴)."""
    m = re.match(r"\d\d(\d\d)-(\d\d)-(\d\d)T(\d\d):(\d\d)", t or "")
    return f"{m.group(1)}{m.group(2)}{m.group(3)}-{m.group(4)}{m.group(5)}" if m else (t or "")


def history_line(ev: dict) -> str:
    """기록 한 줄: 'Claude가 261120-2130에 작성함' · '승인자가 261122-1015에 수정하고 승인함' · '…에 거부함: 사유'."""
    who = josa(ev.get("by", "?"), "이/가")
    what = ev.get("what", "")
    s = f"{who} {stamp(ev.get('t', ''))}에 {what}"
    if ev.get("fields"):
        s += f"(고친 칸: {' · '.join(ev['fields'])})"
    if ev.get("reason"):
        s += f": {ev['reason']}"
    return s


# ---------- 내용 고르기 ----------

def _s(v, n: int = 500) -> str:
    return " ".join(str(v or "").split())[:n] if not isinstance(v, (dict, list)) else ""


def _txt(v, n: int = 4000) -> str:
    return str(v or "").replace("\r\n", "\n").strip()[:n] if not isinstance(v, (dict, list)) else ""


def _conf(v) -> str:
    v = _s(v, 4)
    return v if v in CONF else "확실"


def _basis(v, nos: set[int]) -> list[int]:
    out = []
    items = v if isinstance(v, list) else re.split(r"[,\s·]+", str(v or ""))
    for x in items:
        try:
            k = int(x)
        except (TypeError, ValueError):
            continue
        if k not in nos:
            raise ExemplarError(f"근거로 적은 사료 {k}번이 사료 목록에 없습니다")
        if k not in out:
            out.append(k)
    return out


def _node(cons: dict, nid, subs: list[str], what: str, allow_empty: bool = True) -> str:
    nid = _s(nid, 20)
    if not nid:
        if allow_empty:
            return ""
        raise ExemplarError(f"{josa(what, '을/를')} 고르세요")
    c = cons.get(nid)
    if not c or c.get("status") == "그만 씀":
        raise ExemplarError(f"{what}: 없는 노드입니다({nid})")
    if c.get("subclass") not in subs:
        raise ExemplarError(f"{what}: {josa(nid + ' ' + c.get('name', ''), '은/는')} {josa(' 또는 '.join(SCHEMA.display_name(s) for s in subs), '이/가')} 아닙니다")
    return nid


def clean(data: dict, cons: dict | None = None) -> dict:
    """화면 · 명령에서 받은 내용을 고르고 확인한다. 돌려주는 것: {"title", "exemplar": {...}}."""
    from .nodes import PLACE_LEVELS, NodeError, clean_period
    cons = cons if cons is not None else registry()["concepts"]
    data = data or {}
    title = _s(data.get("title"), 200)
    if not title:
        raise ExemplarError("제목을 넣으세요")
    genre = _s(data.get("genre"), 10)
    if genre not in GENRES:
        raise ExemplarError("갈래를 고르세요(사건 또는 의례 규범)")
    srcs, nos = [], set()
    rows = [x for x in (data.get("sources") or []) if isinstance(x, dict)
            and (_s(x.get("title")) or _s(x.get("url")) or _txt(x.get("quote")))]
    given = [x.get("no") for x in rows]
    # 번호는 칸의 근거가 가리키므로 준 번호를 그대로 쓴다(쓰기 화면의 줄 번호. 빈 줄이 있어도 다시 매기지 않음). 없거나 겹치면 차례대로
    keep = all(isinstance(n, int) and n > 0 for n in given) and len(set(given)) == len(given)
    for k, s in enumerate(rows, 1):
        i = s["no"] if keep else k
        url = _s(s.get("url"), 500)
        if url and not URL_RE.match(url):
            raise ExemplarError(f"사료 {i}의 주소 형식이 올바르지 않습니다")
        if not _s(s.get("title"), 300):
            raise ExemplarError(f"사료 {i}의 이름(출처, 기사)을 넣으세요")
        row = {"no": i, "title": _s(s.get("title"), 300), "url": url, "quote": _txt(s.get("quote"), 3000)}
        if isinstance(s.get("checked"), dict) and s["checked"].get("url") == url:
            row["checked"] = s["checked"]
        srcs.append(row)
        nos.add(i)
    if not srcs:
        raise ExemplarError("사료(기사, 의례서의 대목)를 하나 이상 넣으세요. 사료 기준은 근거가 있는 것만 쓸 수 있습니다")
    w = data.get("when") or {}
    try:
        year = clean_period(_s(w.get("year"), 12))
    except NodeError as e:
        raise ExemplarError(str(e))
    when = {"text": _s(w.get("text"), 200), "year": year, "conf": _conf(w.get("conf")), "basis": _basis(w.get("basis"), nos)}
    if not when["text"] and not year:
        raise ExemplarError("때(원문 날짜, 의례 규범이면 의례서와 그 시기)를 넣으세요. 모르면 미상으로 적으세요")
    ev = data.get("event") or {}
    event = {"node": _node(cons, ev.get("node"), ["사건"], "속한 사건"), "conf": _conf(ev.get("conf")),
             "basis": _basis(ev.get("basis"), nos)}
    r = data.get("ritual") or {}
    ritual = {"node": _node(cons, r.get("node"), ["개념(의례)"], "일의 유형"), "conf": _conf(r.get("conf")),
              "basis": _basis(r.get("basis"), nos), "note": _s(r.get("note"), 300)}
    places = []
    for p in data.get("places") or []:
        if not isinstance(p, dict) or not _s(p.get("node")):
            continue
        places.append({"node": _node(cons, p.get("node"), PLACE_LEVELS, "장소"), "conf": _conf(p.get("conf")),
                       "basis": _basis(p.get("basis"), nos), "note": _s(p.get("note"), 300)})
    people = []
    for p in data.get("people") or []:
        if not isinstance(p, dict):
            continue
        row = {"person": _node(cons, p.get("person"), ["인물"], "사람(인물)"), "name": _s(p.get("name"), 100),
               "status": _node(cons, p.get("status"), ["개념(신분)"], "사람의 신분"),
               "role": _node(cons, p.get("role"), ["개념(역할)"], "사람의 역할"), "count": _s(p.get("count"), 40),
               "conf": _conf(p.get("conf")), "basis": _basis(p.get("basis"), nos), "note": _s(p.get("note"), 300)}
        if not (row["person"] or row["name"] or row["status"] or row["role"]):
            continue
        people.append(row)
    attire = []
    for a in data.get("attire") or []:
        if not isinstance(a, dict) or not (_s(a.get("wearer")) or _s(a.get("item"))):
            continue
        attire.append({"wearer": _node(cons, a.get("wearer"), ["개념(신분)", "개념(역할)"], "복식을 입은 사람", False),
                       "item": _node(cons, a.get("item"), ["복식", "복장"], "복식", False),
                       "conf": _conf(a.get("conf")), "basis": _basis(a.get("basis"), nos), "note": _s(a.get("note"), 300)})
    lay = data.get("layout") or {}
    layout = {"text": _txt(lay.get("text"), 3000), "conf": _conf(lay.get("conf") or ("미상" if not _txt(lay.get("text")) else "")),
              "basis": _basis(lay.get("basis"), nos)}
    return {"title": title, "exemplar": {"genre": genre, "when": when, "event": event, "sources": srcs, "ritual": ritual,
                                         "places": places, "place_note": _s(data.get("place_note"), 300), "people": people,
                                         "attire": attire, "layout": layout, "note": _txt(data.get("note"), 3000)}}


def changed_fields(old: dict, new: dict) -> list[str]:
    out = []
    if old.get("title") != new.get("title"):
        out.append(FIELD_NAMES["title"])
    a, b = old.get("exemplar") or {}, new.get("exemplar") or {}
    for k in ("genre", "when", "event", "sources", "ritual", "places", "place_note", "people", "attire", "layout", "note"):
        if k == "sources":
            strip = lambda xs: [{f: x.get(f) for f in ("no", "title", "url", "quote")} for x in xs or []]  # noqa: E731
            if strip(a.get(k)) != strip(b.get(k)):
                out.append(FIELD_NAMES[k])
        elif a.get(k) != b.get(k):
            out.append(FIELD_NAMES[k])
    return out


# ---------- 저장소 ----------

class Store:
    def __init__(self, uploads: Path | str | None = None, var: Path | str | None = None, clock=time.time):
        self.uploads = Path(uploads) if uploads else UPLOADS
        self.log_file = (Path(var) if var else var_dir()) / "exemplars" / "events.jsonl"
        self.clock = clock
        self.lock = threading.Lock()

    # 읽기
    def ids(self) -> list[str]:
        if not self.uploads.exists():
            return []
        return sorted((p.name for p in self.uploads.iterdir() if ID_RE.match(p.name) and (p / "meta.json").exists()),
                      key=lambda x: int(x[3:]))

    def get(self, xid: str) -> dict | None:
        if not ID_RE.match(xid or ""):
            return None
        m = read_json(self.uploads / xid / "meta.json")
        return m if m and m.get("kind") == KIND else None

    def all(self) -> list[dict]:
        return [m for m in (self.get(x) for x in self.ids()) if m]

    def events(self, xid: str | None = None) -> list[dict]:
        if not self.log_file.exists():
            return []
        out = []
        for line in self.log_file.read_bytes().decode("utf-8", errors="replace").splitlines():
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            if isinstance(ev, dict) and isinstance(ev.get("id"), str) and ev.get("state") in (WAIT, OK, NO) \
                    and (xid is None or ev["id"] == xid):
                out.append(ev)
        return out

    def state(self, xid: str) -> str:
        evs = self.events(xid)
        return evs[-1]["state"] if evs else WAIT

    def states(self) -> dict[str, str]:
        out: dict[str, str] = {}
        for ev in self.events():
            out[ev["id"]] = ev["state"]
        return out

    def version(self, xid: str, n: int) -> dict | None:
        return read_json(self.uploads / xid / "versions" / f"{int(n)}.json")

    def versions(self, xid: str) -> list[int]:
        d = self.uploads / xid / "versions"
        return sorted(int(p.stem) for p in d.glob("*.json") if p.stem.isdigit()) if d.exists() else []

    # 쓰기
    def _append(self, row: dict) -> dict:
        evs = self.events()
        row = {"n": max((e.get("n") for e in evs if isinstance(e.get("n"), int)), default=0) + 1, **row}
        append_jsonl(self.log_file, row)
        return row

    def _iso(self) -> str:
        return time.strftime("%Y-%m-%dT%H:%M:%S+09:00", time.localtime(self.clock()))

    def _next_id(self) -> str:
        nums = [int(x[3:]) for x in self.ids()]
        trash = self.uploads.parent / "보관" / "지운-자료"
        if trash.exists():
            nums += [int(m.group(1)) for p in trash.iterdir() if (m := re.match(r"M1-(\d{2,4})(?!\d)", p.name))]
        return f"M1-{max(nums, default=0) + 1:02d}"

    def save(self, by: str, data: dict, approvers: list[str], xid: str | None = None, approve: bool = False,
             reason: str = "", base_version: int | None = None) -> tuple[str, dict | None, dict]:
        """새로 쓰기(xid 없음) · 고치기. approve는 승인자만(고치고 승인 · 작성하고 승인). (id, 옛 meta, 새 meta).
        base_version: 고치기 화면을 열 때의 판. 그사이 다른 사람이 고쳤으면 덮지 않는다(409).
        쓰는 차례: 옛 판 파일을 먼저 쓰고, 기록 줄과 meta.json은 그 사이에 멈춰도 상태가 내용보다 보수적이도록 고른다.
        승인으로 바뀌는 쓰기(작성하고 승인 · 수정하고 승인)는 meta.json -> 기록 줄(멈추면 새 내용이 앞 상태인 승인 대기로 보임),
        그 밖은 기록 줄 -> meta.json(멈추면 앞 내용이 새 상태로 보임: 승인이 풀리거나 그대로). 어느 쪽이든 승인자가 보지 않은
        내용이 승인으로 보이는 일이 없다(감사 C8)."""
        is_app = by in approvers
        if approve and not is_app:
            raise ExemplarError("승인은 승인자만 할 수 있습니다", 403)
        with self.lock:
            with registry_lock() as reg:
                cons = reg["concepts"]
                c = clean(data, cons)
                old = self.get(xid) if xid else None
                if xid and not old:
                    raise ExemplarError(f"없는 사료 기준입니다: {xid}", 404)
                if old and base_version is not None and base_version != old.get("version"):
                    raise ExemplarError(f"고치는 사이에 다른 사람이 판 {old.get('version')}로 고쳤습니다. 내가 적은 내용은 칸에 그대로 두었습니다. "
                                        "기록에서 바뀐 칸을 본 뒤 그대로 저장하면 그 판을 덮어씁니다.", 409)
                t = self._iso()
                if old:
                    fields = changed_fields(old, c)
                    if not fields and not approve:
                        raise ExemplarError("바뀐 칸이 없습니다")
                    meta = json.loads(json.dumps(old, ensure_ascii=False))
                    meta["title"], meta["exemplar"] = c["title"], c["exemplar"]
                    meta["updated_by"], meta["updated_at"] = by, t
                    cur = self.state(xid)
                else:
                    fields = []
                    xid = self._next_id()
                    nid = _new_node_id(cons)
                    meta = {"id": xid, "kind": KIND, "kind_name": KIND_NAME, "roles": ["기준"], "title": c["title"],
                            "node_id": nid, "exemplar": c["exemplar"], "added_by": by, "added_at": t}
                    cons[nid] = {"id": nid, "class": SUBCLASS["모범 예시"][0], "subclass": "모범 예시", "name": c["title"], "hanja": "",
                                 "aliases": [], "first_input": xid, "basis": "사람", "status": "정식",
                                 "status_note": f"모범 예시 {xid}", "inputs": [xid],
                                 "source": {"db": "모범 예시", "db_label": f"모범 예시 {xid}", "db_id": xid, "name": c["title"],
                                            "hanja": "", "url": ""}}
                    cur = None
                if old:
                    cons_node = cons.get(meta.get("node_id", ""))
                    if cons_node:
                        cons_node["name"] = c["title"]
                d = self.uploads / xid
                d.mkdir(parents=True, exist_ok=True)
                vers = self.versions(xid)
                n = (vers[-1] if vers else 0) + 1
                meta["version"] = n
                write_json(d / "versions" / f"{n}.json", meta)
                # 상태와 기록 줄(meta.json보다 먼저)
                if cur is None:
                    state, what = (OK, "작성하고 승인함") if approve else (WAIT, "작성함")
                elif approve:
                    state, what = OK, "수정하고 승인함"
                elif is_app:
                    state = cur
                    what = "수정함(승인 유지)" if cur == OK else ("수정함" if cur == WAIT else "수정함(거부 그대로)")
                else:
                    state = WAIT
                    what = "수정함(다시 올림)" if cur == NO else ("수정함(다시 승인 대기)" if cur == OK else "수정함")
                ev = {"t": t, "by": by, "id": xid, "ev": "save", "what": what, "state": state, "fields": fields,
                      "version": n, "reason": (reason or "").strip()[:2000]}
                if state == OK and cur != OK:
                    write_json(d / "meta.json", meta)
                    self._append(ev)
                else:
                    self._append(ev)
                    write_json(d / "meta.json", meta)
            return xid, old, meta

    def decide(self, by: str, xid: str, approve: bool, reason: str, approvers: list[str],
               version: int | None = None) -> dict:
        """승인 · 거부. version: 승인자가 본 판. 그사이 고쳐져 판이 바뀌었으면 받지 않는다(보지 않은 판을 승인하지 않게)."""
        if by not in approvers:
            raise ExemplarError("승인과 거부는 승인자만 할 수 있습니다", 403)
        with self.lock:
            m = self.get(xid)
            if not m:
                raise ExemplarError(f"없는 사료 기준입니다: {xid}", 404)
            if version is not None and version != m.get("version", 1):
                raise ExemplarError(f"보는 사이에 판 {m.get('version', 1)}로 고쳐졌습니다. 바뀐 것을 다시 보고 판단하세요.", 409)
            reason = (reason or "").strip()[:2000]
            if not approve and not reason:
                raise ExemplarError("거부할 때는 사유를 적으세요")
            return self._append({"t": self._iso(), "by": by, "id": xid, "ev": "decide", "what": "승인함" if approve else "거부함",
                                 "state": OK if approve else NO, "fields": [], "version": m.get("version", 1), "reason": reason})


def _new_node_id(cons: dict) -> str:
    return new_node_id(cons, SUBCLASS["모범 예시"][1])


def default() -> Store:
    return Store()


def get(xid: str) -> dict | None:
    return default().get(xid)


# ---------- 잇기(재현 장면 -> 모범 예시, 4.2) ----------

def link_holder(meta: dict) -> dict | None:
    """잇기(reenacts)를 담는 자리: 영상 씬 · 캡처 묶음은 meta["scene"], 분석 대상인 그림(E1)은 meta 자체.
    잇지 못하는 자료면 None."""
    meta = meta or {}
    if isinstance(meta.get("scene"), dict):
        return meta["scene"]
    if meta.get("kind") == "E1" and "대상" in (meta.get("roles") or []):
        return meta
    return None


def links_of(meta: dict) -> list[dict]:
    sc = link_holder(meta) or {}
    return [x for x in sc.get("reenacts") or [] if isinstance(x, dict) and ID_RE.match(x.get("exemplar", ""))]


def reenacted_by(xid: str, metas: dict[str, dict]) -> list[tuple[str, dict]]:
    """그 모범 예시에 이어진 (입력 id, 잇기) 목록."""
    return [(iid, x) for iid, m in metas.items() for x in links_of(m) if x["exemplar"] == xid]


# ---------- 그래프(5단계) ----------

def graph(store: Store | None = None, cons: dict | None = None) -> tuple[list[dict], list[dict]]:
    """모범 예시의 노드 줄과 관계 줄. 관계의 층은 갈래가 사건이면 사실, 의례 규범이면 규범. 검증은 입력 메타(사람이 쓴 것).
    미상인 칸은 관계로 싣지 않는다."""
    st = store or default()
    cons = cons if cons is not None else registry()["concepts"]
    states = st.states()
    nodes, edges = [], []
    for m in st.all():
        ex = m.get("exemplar") or {}
        nid = m.get("node_id")
        if not nid or nid not in cons:
            continue
        src = {s["no"]: s for s in ex.get("sources") or []}
        layer = "사실" if ex.get("genre") == "사건" else "규범"
        year = (ex.get("when") or {}).get("year", "")
        state = states.get(m["id"], WAIT)
        when = ex.get("when") or {}
        note = [f"모범 예시 {m['id']} · {ex.get('genre', '')}", f"때: {when.get('text') or year or '미상'}"]
        if ex.get("place_note"):
            note.append(f"장소: {ex['place_note']}")
        lay = ex.get("layout") or {}
        note.append(f"배치 · 인원 · 자세: {lay.get('text') or '미상'}({lay.get('conf', '미상')})")
        # 갈래는 RDF만 쓴다(갈래 사건이면 ekc:사건, D-0020). nodes.csv에는 칸이 없다
        nodes.append({"id": nid, "class": SUBCLASS["모범 예시"][0], "subclass": "모범 예시", "갈래": ex.get("genre", ""),
                      "name": m.get("title", ""), "hanja": "",
                      "period": year, "timecode": "", "aks_url": "", "상태": "정식", "근거_상태": "", "승인": state,
                      "다른_이름": "", "note": " · ".join(note)})

        def urls(basis):
            return ";".join(src[b]["url"] for b in basis or [] if b in src and src[b].get("url"))

        def edge(s, rel, t, row, **kw):
            if row.get("conf") == "미상" or not s or not t:
                return
            edges.append({"source": s, "relation": rel, "target": t, "근거": urls(row.get("basis")), "근거_상태": "사람 확인",
                          "시기": year, "확신도": row.get("conf", "확실"), "검증": "입력 메타", "출처": m["id"], "층": layer,
                          "선택": "선택지", "관계_설명": row.get("note", ""), **kw})
        r = ex.get("ritual") or {}
        edge(nid, "dcterms:type", r.get("node"), r)
        for p in ex.get("places") or []:
            edge(nid, "edm:happenedAt", p.get("node"), p)
        e = ex.get("event") or {}
        edge(e.get("node"), "dcterms:hasPart", nid, e)
        for p in ex.get("people") or []:
            who = p.get("person") or p.get("status") or p.get("role")
            edge(who, "ekc:participatesIn", nid, p, 신분=p.get("status", "") if p.get("person") else "",
                 역할=p.get("role", "") if (p.get("person") or p.get("status")) else "")
        for a in ex.get("attire") or []:
            edge(a.get("wearer"), "ekc:wears", a.get("item"), a)
    return nodes, edges


def source_urls(store: Store | None = None) -> list[dict]:
    """점검 "URL 응답"에 넘길 사료 주소(쓸 때 서버가 열어 본 것)."""
    out = []
    for m in (store or default()).all():
        for s in (m.get("exemplar") or {}).get("sources") or []:
            if s.get("url"):
                out.append({"url": s["url"], "opened": bool((s.get("checked") or {}).get("opened"))})
    return out


def check_sources(data: dict) -> dict:
    """사료 주소를 열어 본다(국사편찬위원회 등 AKS 밖 사이트는 제목만). 열린 것에 checked를 단다."""
    from .s4_evidence import Web, _title
    web = Web.fresh()
    for s in data.get("sources") or []:
        u = (s.get("url") or "").strip()
        if not u or (isinstance(s.get("checked"), dict) and s["checked"].get("url") == u and s["checked"].get("opened")):
            continue
        st, page = web.get(u)
        s["checked"] = {"url": u, "opened": st == 200, "http_status": st, "title": _title(page)[:200] if page else "", "at": now()}
    return data


# ---------- 비교의 줄 이름과 자동 알림(4.3 (4), LLM 없음) ----------

def compare_rows(ex: dict) -> list[tuple[str, str, dict]]:
    """비교 화면의 줄: (열쇠, 칸, 줄). 열쇠는 줄의 번호가 아니라 내용(노드 id)이다(모범 예시를 고쳐 줄이 당겨져도
    판정이 다른 줄에 붙지 않게). 같은 내용의 줄이 또 있으면 열쇠 끝에 #2 · #3을 붙인다."""
    e = ex.get("exemplar") or {}
    raw: list[tuple[str, str, dict]] = []
    r = e.get("ritual") or {}
    if r.get("node"):
        raw.append(("ritual", r["node"], r))
    for p in e.get("places") or []:
        if p.get("node"):
            raw.append(("places", p["node"], p))
    for p in e.get("people") or []:
        tok = "+".join(x for x in (p.get("person"), p.get("status"), p.get("role")) if x) or ("이름=" + (p.get("name") or ""))
        raw.append(("people", tok, p))
    for a in e.get("attire") or []:
        raw.append(("attire", f"{a.get('wearer', '')}+{a.get('item', '')}", a))
    out, seen = [], {}
    for f, tok, row in raw:
        k = f"miss:{f}:{tok}"
        seen[k] = seen.get(k, 0) + 1
        out.append((k if seen[k] == 1 else f"{k}#{seen[k]}", f, row))
    return out


def row_label(ex: dict, key: str, cons: dict) -> str:
    """비교 줄의 열쇠("miss:people:P03+S07" 등)를 사람이 읽는 이름으로."""
    def nm(i):
        return (cons.get(i) or {}).get("name", i) if i else ""
    got = next(((f, r) for k, f, r in compare_rows(ex) if k == key), None)
    if not got:
        return key
    f, r = got
    if f == "ritual":
        return f"일의 유형: {nm(r.get('node'))}"
    if f == "places":
        return f"장소: {nm(r.get('node'))}"
    if f == "people":
        who = nm(r.get("person")) or r.get("name") or ""
        tags = " · ".join(x for x in (nm(r.get("status")), nm(r.get("role"))) if x)
        return f"사람: {who}" + (f"({tags})" if tags else "") if who else f"사람: {tags}"
    return f"복식: {nm(r.get('wearer'))}의 {nm(r.get('item'))}"


def row_names(xid: str, keys: list[str], store: Store | None = None) -> list[str]:
    ex = (store or default()).get(xid)
    if not ex:
        return []
    cons = registry()["concepts"]
    have = {k for k, _, r in compare_rows(ex) if r.get("conf") != "미상"}
    # 모범 예시를 고쳐 그 줄이 없어졌거나 미상이 되었으면 그 줄에 준 판정은 싣지 않는다(열쇠 글이 그대로 남지 않게)
    return [row_label(ex, k, cons) for k in sorted(keys) if k in have]


def alerts(nodes: list[dict], edges: list[dict], scene_periods: dict[str, str]) -> list[tuple[str, list[str]]]:
    """5단계 점검의 알림(막지 않음): 모범 예시와 비교해 기계가 찾는 어긋남. 판정은 사람 몫이다."""
    from . import nodes as NODES
    cons = registry()["concepts"]
    by_id = {n["id"]: n for n in nodes}
    ex_by_node = {m.get("node_id"): m for m in default().all()}
    dep: dict[str, list[str]] = {}
    for e in edges:
        if e["relation"] == "ekc:depicts" and e.get("판정") != "요소가 틀림":
            dep.setdefault(e["source"], []).append(e["target"])
    place_diff, ritual_diff, period_diff, use_diff = [], [], [], []

    def nm(i):
        return (by_id.get(i) or cons.get(i) or {}).get("name", i)

    def broader_all(i):
        out, stack = set(), [i]
        while stack:
            x = stack.pop()
            for y in NODES.link_targets(cons.get(x) or {}, SCHEMA.BROADER):
                if y not in out:
                    out.add(y)
                    stack.append(y)
        return out

    for e in edges:
        if e["relation"] != "tric:reenacts":
            continue
        m = ex_by_node.get(e["target"])
        if not m:
            continue
        ex = m.get("exemplar") or {}
        scene, tag = e["source"], f"{e['source']}({e.get('출처', '')}) -> {m['id']} {m.get('title', '')}"
        shown = dep.get(scene, [])
        s_types = {t for t in shown if (cons.get(t) or {}).get("subclass") == NODES.PLACE_TYPE}
        ex_types = {NODES.place_type_of(p["node"], cons) for p in ex.get("places") or [] if p.get("conf") != "미상"}
        ex_types.discard(None)
        if s_types and ex_types and not (s_types & ex_types):
            place_diff.append(f"{tag}: 재현의 장소 유형 {' · '.join(nm(x) for x in sorted(s_types))} / 사료 기준 "
                              f"{' · '.join(nm(x) for x in sorted(ex_types))}")
        rid = (ex.get("ritual") or {}).get("node")
        s_rit = [t for t in shown if (cons.get(t) or {}).get("subclass") == NODES.RITUAL]
        if rid and s_rit:
            far = [r for r in s_rit if r != rid and rid not in broader_all(r) and r not in broader_all(rid)]
            if len(far) == len(s_rit):
                ritual_diff.append(f"{tag}: 재현의 의례 {' · '.join(nm(x) for x in s_rit)} / 사료 기준의 일의 유형 {nm(rid)}")
        sp, ey = scene_periods.get(scene, ""), (ex.get("when") or {}).get("year", "")
        if sp and ey and NODES.periods_overlap(sp, ey) is False:
            period_diff.append(f"{tag}: 극 중 시기 {sp} / 사료 기준의 때 {ey}")
    for scene, targets in dep.items():
        sp = scene_periods.get(scene, "")
        if not sp:
            continue
        for t in targets:
            up = (cons.get(t) or {}).get("period", "")
            if up and NODES.periods_overlap(sp, up) is False:
                use_diff.append(f"{scene}(시기 {sp}) -> {t} {nm(t)}: 사용 시기 {up}")
    return [("사료 기준과 장소 유형이 다름(없어야 함의 후보, 검수에서 볼 것)", place_diff),
            ("사료 기준과 일의 유형이 다름(없어야 함의 후보)", ritual_diff),
            ("극 중 시기와 사료 기준의 때가 다름", period_diff),
            ("사용 시기 밖의 장면에 나온 요소(없어야 함의 후보)", use_diff)]


def _scene_source(iid: str) -> Path | None:
    from .common import INPUTS
    for root in (UPLOADS, INPUTS):
        p = root / iid
        if (p / "meta.json").exists():
            return p
    return None


def apply_link(meta: dict, xid: str, by: str, conf: str = "추정", note: str = "", remove: bool = False) -> None:
    """meta(재현 장면)의 잇기를 고친다. 한 장면을 여러 모범 예시에 이을 수 있다(드라마가 여러 사건을 합친 경우)."""
    sc = link_holder(meta)
    if sc is None:
        raise ExemplarError("사료 기준에는 재현 장면(영상 씬, 캡처 묶음, 분석 대상 그림)만 이을 수 있습니다")
    cur = [x for x in sc.get("reenacts") or [] if isinstance(x, dict)]
    if remove:
        if not any(x.get("exemplar") == xid for x in cur):
            raise ExemplarError("이어져 있지 않습니다")
        sc["reenacts"] = [x for x in cur if x.get("exemplar") != xid]
        return
    if not ID_RE.match(xid) or not default().get(xid):
        raise ExemplarError(f"없는 사료 기준입니다: {xid}", 404)
    row = {"exemplar": xid, "conf": conf if conf in ("확실", "추정") else "추정", "note": _s(note, 500), "by": by, "at": now()}
    sc["reenacts"] = [x for x in cur if x.get("exemplar") != xid] + [row]


def set_link(iid: str, xid: str, by: str, conf: str = "추정", note: str = "", remove: bool = False) -> tuple[dict, dict]:
    """명령줄의 잇기(웹은 server/inputs.py update_meta로 같은 apply_link를 부른다). (옛 meta, 새 meta)."""
    if not default().get(xid):
        raise ExemplarError(f"없는 사료 기준입니다: {xid}", 404)
    p = _scene_source(iid)
    if not p:
        raise ExemplarError(f"없는 자료입니다: {iid}", 404)
    old = read_json(p / "meta.json") or {}
    new = json.loads(json.dumps(old, ensure_ascii=False))
    apply_link(new, xid, by, conf, note, remove)
    write_json(p / "meta.json", new)
    return old, new
