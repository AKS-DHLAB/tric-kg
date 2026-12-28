"""사료 기준의 화면과 노드 만들기 화면."""
from __future__ import annotations

import json
import re
import urllib.parse

from pipeline import exemplar as X
from pipeline import nodes as NODES
from pipeline import reviews
from pipeline import schema as SCHEMA
from pipeline.common import josa, read_json, registry, source_meta

from . import app as A

PRINCIPLE = ""
ROWS = {"sources": 3, "places": 3, "people": 4, "attire": 3, "items": 3}


def E(x) -> str:
    return A.E(str(x if x is not None else ""))


def cons() -> dict:
    got = getattr(A._req, "cons", None)
    if got is None:
        got = A._req.cons = registry().get("concepts", {})
    return got


def edges() -> list[dict]:
    got = getattr(A._req, "x_edges", None)
    if got is None:
        got = A._req.x_edges = A.all_edges()
    return got


def store() -> X.Store:
    return A._req.app.exemplars


def approvers() -> list[str]:
    return A._req.app.approvers()


def alias() -> str:
    s = A.session()
    return s.alias if s else ""


def admin() -> bool:
    return A.can_make(alias())


def approver() -> bool:
    return alias() in approvers()


def state_badge(st: str) -> str:
    return f"<span class='badge b-{E(st.replace(' ', ''))}'>{E(st)}</span>"


def nname(nid: str) -> str:
    return (cons().get(nid) or {}).get("name", nid) if nid else ""


def nlink(nid: str, place_label: bool = False) -> str:
    if not nid:
        return ""
    c = cons().get(nid)
    if not c:
        return E(nid)
    name = NODES.label(nid, cons()) if place_label and c.get("subclass") in NODES.PLACE_LEVELS else c.get("name", nid)
    prop = " <span class='badge b-prop'>제안</span>" if c.get("status") == "제안" else ""
    return f"<a href='{A.U('/id/' + nid)}'>{E(name)}</a>{prop}"


def options(subs: list[str], cur: str = "", empty: str = "고르기…", formal_first: bool = True,
            exclude: set[str] | frozenset = frozenset()) -> str:
    cs = cons()
    rows = [c for c in cs.values() if c.get("subclass") in subs and NODES.active(c) and c["id"] not in exclude]
    rows.sort(key=lambda c: (c.get("status") != "정식" if formal_first else False,
                             NODES.label(c["id"], cs) if c["subclass"] in NODES.PLACE_LEVELS else c.get("name", "")))
    out = [f"<option value=''>{E(empty)}</option>"]
    for c in rows:
        lab = NODES.label(c["id"], cs) if c["subclass"] in NODES.PLACE_LEVELS else c.get("name", "")
        tag = f" · {SCHEMA.display_name(c['subclass'])}" if len(subs) > 1 else ""
        tag += " · 제안" if c.get("status") == "제안" else ""
        out.append(f"<option value='{E(c['id'])}'{' selected' if c['id'] == cur else ''}>{E(lab)} ({E(c['id'])}{E(tag)})</option>")
    if cur and cur not in {c["id"] for c in rows}:
        out.append(f"<option value='{E(cur)}' selected>{E(cur)}(지금은 없는 노드)</option>")
    return "".join(out)


def conf_select(name: str, cur: str, allow_unknown: bool = True) -> str:
    vals = X.CONF if allow_unknown else ("확실", "추정")
    return (f"<select name='{E(name)}'>" + "".join(f"<option{' selected' if v == (cur or '확실') else ''}>{E(v)}</option>" for v in vals)
            + "</select>")


def basis_text(b) -> str:
    if isinstance(b, str):
        return b
    return ", ".join(str(x) for x in b or [])


def basis_links(ex: dict, basis: list) -> str:
    src = {s["no"]: s for s in (ex.get("exemplar") or {}).get("sources") or []}
    out = []
    for no in basis or []:
        s = src.get(no)
        if not s:
            continue
        t = f"[{no}]"
        out.append(f"<a href='{A.H(s['url'])}' target='_blank' rel='noopener noreferrer' title='{E(s.get('title', ''))}'>{t}</a>"
                   if s.get("url") else f"<span title='{E(s.get('title', ''))}'>{t}</span>")
    return " ".join(out)


def field_rows(ex: dict) -> list[tuple[str, str, str, str]]:
    e = ex.get("exemplar") or {}
    rows = [("갈래", E(e.get("genre", "")) + (" "
                                              if e.get("genre") == "글의 대목" else ""), "", "")]
    w = e.get("when") or {}
    rows.append(("때", E(w.get("text", "")) + (f" <span class='muted small'>(연도 {E(w['year'])})</span>" if w.get("year") else ""),
                 w.get("conf", ""), basis_links(ex, w.get("basis"))))
    ev = e.get("event") or {}
    if ev.get("node"):
        rows.append(("속한 사건", nlink(ev["node"]), ev.get("conf", ""), basis_links(ex, ev.get("basis"))))
    r = e.get("ritual") or {}
    rows.append(("일의 유형", nlink(r.get("node", "")) or "<span class='muted'>미상</span>" + (f" {E(r.get('note', ''))}" if r.get("note") else ""),
                 r.get("conf", "") if r.get("node") else "미상", basis_links(ex, r.get("basis"))))
    for p in e.get("places") or []:
        t = NODES.place_type_of(p["node"], cons())
        rows.append(("장소", nlink(p["node"], True) + (f" <span class='muted small'>유형 {E(nname(t))}</span>" if t else "")
                     + (f" <span class='small'>{E(p['note'])}</span>" if p.get("note") else ""), p.get("conf", ""), basis_links(ex, p.get("basis"))))
    if e.get("place_note"):
        rows.append(("장소 메모", E(e["place_note"]), "", ""))
    for p in e.get("people") or []:
        who = nlink(p.get("person", "")) or E(p.get("name", ""))
        tags = []
        if p.get("status"):
            tags.append("신분 " + nlink(p["status"]))
        if p.get("role"):
            tags.append("역할 " + nlink(p["role"]))
        if p.get("count"):
            tags.append("인원 " + E(p["count"]))
        rows.append(("사람", (who + " " if who else "") + " · ".join(tags) + (f" <span class='small'>{E(p['note'])}</span>" if p.get("note") else ""),
                     p.get("conf", ""), basis_links(ex, p.get("basis"))))
    for a in e.get("attire") or []:
        rows.append(("복식", f"{nlink(a['wearer'])}: {nlink(a['item'])}" + (f" <span class='small'>{E(a['note'])}</span>" if a.get("note") else ""),
                     a.get("conf", ""), basis_links(ex, a.get("basis"))))
    for a in e.get("items") or []:
        rows.append(("기물", nlink(a["item"]) + (f" <span class='small'>{E(a['note'])}</span>" if a.get("note") else ""),
                     a.get("conf", ""), basis_links(ex, a.get("basis"))))
    lay = e.get("layout") or {}
    rows.append(("배치 · 인원", (E(lay.get("text", "")).replace("\n", "<br>") or "<span class='muted'>원문이 말하지 않음</span>"),
                 lay.get("conf", "미상"), basis_links(ex, lay.get("basis"))))
    act_ = e.get("action") or {}
    if act_.get("text"):
        rows.append(("동작 · 자세", E(act_["text"]).replace("\n", "<br>"), act_.get("conf", ""), basis_links(ex, act_.get("basis"))))
    if e.get("note"):
        rows.append(("메모", E(e["note"]).replace("\n", "<br>"), "", ""))
    return rows


def render(ex: dict, with_sources: bool = True) -> str:
    b = ["<table><tr><th style='width:150px'>칸</th><th>값</th><th style='width:110px'>근거(사료)</th></tr>"]
    for k, v, c, bs in field_rows(ex):
        b.append(f"<tr><td>{E(k)}</td><td>{v}</td><td class='small'>{bs}</td></tr>")
    b.append("</table>")
    if with_sources:
        srcs = (ex.get("exemplar") or {}).get("sources") or []
        b.append(f"<h3>사료 ({len(srcs)})</h3><ol class='small' style='padding-left:22px'>")
        for s in srcs:
            ck = s.get("checked") or {}
            mark = "" if not s.get("url") else (" <span class='badge b-확실'>열림</span>" if ck.get("opened")
                                                 else " <span class='badge b-none'>열어 보지 못함</span>")
            link = (f"<a href='{A.H(s['url'])}' target='_blank' rel='noopener noreferrer'>{E(s['title'])}</a>" if s.get("url") else E(s["title"]))
            kind = " · ".join(x for x in (s.get("level", ""), s.get("period", "")) if x)
            b.append(f"<li value='{s['no']}'>{link}{mark}" + (f" <span class='badge'>{E(kind)}</span>" if kind else "")
                     + f" <span class='muted'>사료 키 {E(X.sakey(ex.get('id', ''), s['no']))}</span>"
                     + (f"<br><span class='muted'>{E(s['quote'])}</span>" if s.get("quote") else "") + "</li>")
        b.append("</ol>")
    return "".join(b)


def history(xid: str) -> str:
    evs = store().events(xid)
    if not evs:
        return "<p class='muted small'>기록 없음</p>"
    li = []
    for ev in evs:
        v = ev.get("version")
        link = f" <a class='small' href='{A.U(f'/exemplar/{xid}/v/{v}')}'>판 {v}</a>" if v and ev.get("ev") == "save" else ""
        li.append(f"<li>{E(X.history_line(ev))}{link}</li>")
    return "<ul class='hist'>" + "".join(li) + "</ul>"


def scene_metas() -> dict[str, dict]:
    got = getattr(A._req, "scene_metas", None)
    if got is None:
        got = {}
        for x in A._req.app.inputs.all():
            m = x["meta"]
            if X.link_holder(m) is not None:
                got[x["id"]] = m
        A._req.scene_metas = got
    return got


def linked_list(xid: str) -> str:
    rows = X.reenacted_by(xid, scene_metas())
    if not rows:
        return "<p class='muted small'>아직 이어진 재현이 없습니다. 재현 장면의 자료 화면에 있는 ‘사료 기준과 비교’에서 이으세요.</p>"
    groups: dict[str, list[str]] = {}
    for iid, x in rows:
        m = scene_metas()[iid]
        nat = (m.get("work") or {}).get("nature") or "그 밖에"
        groups.setdefault(nat, []).append(
            f"<li><a href='{A.U('/input/' + iid)}'>{E(iid)}</a> {E(m.get('title', ''))} "
            f"<a class='small' href='{A.U(f'/input/{iid}/compare/{xid}')}'>비교 화면</a></li>")
    return "".join(f"<h3>{E(k)} ({len(v)})</h3><ul class='tight'>{''.join(v)}</ul>" for k, v in sorted(groups.items()))


def view_one(xid: str, ver: int | None = None) -> bytes | None:
    st = store()
    ex = st.version(xid, ver) if ver else st.get(xid)
    if not ex:
        return None
    state = st.state(xid)
    b = [f"<p class='small'><a href='{A.U('/exemplars')}'>사료 기준</a> › {E(xid)}</p>",
         f"<h1>{E(ex.get('title', ''))} <span class='badge'>{E(xid)}</span>{state_badge(state)}</h1>"]
    if ver:
        b.append(f"<p class='note'>{josa(f'옛 판 {ver}', '을/를')} 보고 있습니다. <a href='{A.U('/exemplar/' + xid)}'>지금 판 보기</a></p>")
    b.append(f"<p class='muted small'>노드 {nlink(ex.get('node_id', ''))} · 판 {ex.get('version', 1)} · {E(PRINCIPLE)}</p>")
    btn = []
    if (admin() or approver()) and not ver:
        btn.append(f"<a class='btn' href='{A.U(f'/exemplar/{xid}/edit')}'>고치기</a>")
    if A.cur_side() in ("qa", None):
        btn.append(f"<a class='btn ghost' href='{A.U('/review/approve')}?x={E(xid)}'>승인 창에서 보기</a>")
    else:
        btn.append(A.cross_note("qa", "승인과 거부는 ‘승인’ 탭"))
    if A.is_admin(alias()) and not ver:
        btn.append(f"<a class='btn ghost' href='{A.U(f'/exemplar/{xid}/delete')}'>지우기</a>")
    b.append("<p class='btns'>" + " ".join(btn) + "</p>")
    b.append(render(ex))
    b.append("<h2>기록</h2>" + history(xid))
    b.append("<h2>이어진 재현</h2>" + linked_list(xid))
    return A.page(f"사료 기준 {xid}", "".join(b))


def delete_blocked() -> str:
    if not A.is_admin(alias()):
        return "사료 기준은 관리자만 지울 수 있습니다."
    if any(j["state"] == "도는 중" for j in A._req.app.jobs.all()):
        return "지금 진행 중인 작업이 있습니다. 끝난 뒤에 지우세요(보통 몇 초에서 몇 분)."
    return ""


def view_delete(xid: str) -> bytes | None:
    st = store()
    ex = st.get(xid)
    if not ex:
        return None
    title = ex.get("title", "")
    linked = X.reenacted_by(xid, scene_metas())
    rs = A.review_state()
    n_cmp = sum(len(rs.compares_of(iid, xid)) for iid, _ in linked) if rs else 0
    b = [f"<p class='small'><a href='{A.U('/exemplars')}'>사료 기준</a> › <a href='{A.U('/exemplar/' + xid)}'>{E(xid)}</a> › 지우기</p>",
         f"<h1>사료 기준 지우기: {E(xid)} ‘{E(title)}’</h1><div class='kv'>"
         f"<div>상태 · 판</div><div>{state_badge(st.state(xid))} 판 {ex.get('version', 1)}</div>"
         f"<div>쓴 사람</div><div>{E(ex.get('added_by', ''))} {E((ex.get('added_at') or '')[:16].replace('T', ' '))}</div>"
         f"<div>이어진 재현</div><div>{len(linked)}개" + (f" · 비교 판정 {n_cmp}건" if n_cmp else "") + "</div></div>"]
    why = delete_blocked()
    if why:
        b.append(f"<p class='err'>{E(why)}</p><p><a href='{A.U('/exemplar/' + xid)}'>사료 기준으로 돌아가기</a></p>")
        return A.page(f"{xid} 지우기", "".join(b))
    li = [("지우지 않고 <b>보관으로 옮깁니다</b>. 사료 기준 목록, 승인 화면, 그래프에서는 사라지지만 파일은 남아 "
           "관리자가 되살릴 수 있습니다."),
          "그래프에서 이 사료 기준의 노드와 관계가 빠집니다. 그래프는 바로 다시 만들어지며 돈이 들지 않습니다.",
          "작성, 수정, 승인 기록과 비교 판정 기록은 남습니다.",
          f"번호 {E(josa(xid, '은/는'))} 다시 쓰지 않습니다. 누가 언제 지웠는지 바뀐 기록에 남습니다."]
    if linked:
        li.insert(2, f"이어진 재현 {len(linked)}개의 잇기는 그 자료에 남지만 그래프에는 반영되지 않습니다. "
                  "떼려면 그 자료 화면의 ‘사료 기준과 비교’에서 떼세요("
                  + ", ".join(f"<a href='{A.U('/input/' + iid + '#reenacts')}'>{E(iid)}</a>" for iid, _ in linked) + ").")
    b.append("<div class='danger'><ul>" + "".join(f"<li>{x_}</li>" for x_ in li) + "</ul>"
             f"<form method='post' action='{A.U(f'/exemplar/{xid}/delete')}' class='btns'>{A.csrf_field()}"
             f"<input type='hidden' name='confirm' value='{E(xid)}'>"
             f"<button type='submit' class='bad'>{E(xid)} 지우기(보관으로 옮김)</button> "
             f"<a class='btn ghost' href='{A.U('/exemplar/' + xid)}'>그만두기</a></form></div>")
    return A.page(f"{xid} 지우기", "".join(b))


def post_delete(h, xid: str, f: dict, s):
    ex = store().get(xid)
    if not ex:
        return h._notfound()
    why = delete_blocked()
    if why:
        return h._send(403 if "관리자" in why else 409, A.view_message("지우지 않음", why, "/exemplar/" + xid))
    if f.get("confirm") != xid:
        return h._send(400, A.view_message("지우지 않음", "확인 화면에서 ‘지우기’를 누르세요.", f"/exemplar/{xid}/delete"))
    with store().lock:
        try:
            row = A._req.app.inputs.remove(xid, s.alias, exemplar=True)
        except A.inputs.InputError as e:
            return h._send(e.code, A.view_message("지우지 않음", e.msg, "/exemplars"))
    job = h._queue_rebuild(s)
    A._req.app.changes.add(s.alias, "사료 기준 지움", xid, f"「{ex.get('title', '')}」 · 판 {ex.get('version', 1)} · 보관 {row['to']}",
                           before=ex, job=job)
    s.flash = (f"{josa(xid, '을/를')} 보관으로 옮겼습니다. {josa(f'작업 {job}', '이/가')} 그래프를 다시 만듭니다.", f"/job/{job}")
    return h._redirect("/exemplars")


def view_list() -> bytes:
    st = store()
    states = st.states()
    exs = st.all()
    b = ["<h1>사료 기준</h1>",
         "<p class='lead'>한 번 있었던 일이나 의례의 한 대목을 사람이 사료에 근거해 씁니다. "
         "재현 장면을 여기에 이어 비교하고 판정합니다. 승인자가 승인한 것만 앞으로 LLM에 넘길 본보기로 쓸 예정입니다.</p>",
         f"<p class='muted small'>{E(PRINCIPLE)}</p>"]
    if admin():
        b.append(f"<p><a class='btn' href='{A.U('/exemplars/new')}'>새 사료 기준 쓰기</a> "
                 + A.cross_note("qa", "승인은 ‘승인’ 탭") + "</p>")
    else:
        b.append("<p class='muted small'>쓰기는 관리자가, 고치기는 관리자와 승인자가 할 수 있습니다.</p>")
    if not exs:
        b.append("<p class='muted'>아직 없음</p>")
        return A.page("사료 기준", "".join(b))
    pick = A.is_admin(alias())
    btn = ("<p class='btns'><button type='submit' class='bad'>고른 것 지우기</button> <span class='muted small'>고른 사료 기준을 "
           "보관으로 옮깁니다. 다음 화면에서 한 번 더 확인합니다.</span></p>")
    b.append((f"<form method='get' action='{A.U('/inputs/delete')}' class='pickform'>{btn}" if pick else "")
             + "<table><tr>" + ("<th><input type='checkbox' data-check-all title='모두 고르기'></th>" if pick else "")
             + "<th>id</th><th>제목</th><th>갈래</th><th>때</th><th>상태</th><th>이어진 재현</th><th>쓴 사람</th></tr>")
    sm = scene_metas()
    for m in exs:
        e = m.get("exemplar") or {}
        n = len(X.reenacted_by(m["id"], sm))
        box = f"<td><input type='checkbox' name='id' value='{E(m['id'])}'></td>" if pick else ""
        b.append(f"<tr>{box}<td><a href='{A.U('/exemplar/' + m['id'])}'>{E(m['id'])}</a></td><td>{E(m.get('title', ''))}</td>"
                 f"<td>{E(e.get('genre', ''))}</td><td class='small'>{E((e.get('when') or {}).get('text', ''))}</td>"
                 f"<td>{state_badge(states.get(m['id'], X.WAIT))}</td><td>{n}</td><td class='small'>{E(m.get('added_by', ''))}</td></tr>")
    b.append("</table>" + (f"{btn}</form>" if pick else ""))
    return A.page("사료 기준", "".join(b))


def _row_inputs(prefix: str, i: int, fields: list[tuple[str, str, str]]) -> str:
    out = []
    for key, lab, html_ in fields:
        out.append(f"<div><label>{E(lab)}</label>{html_}</div>")
    return f"<div class='rowform'>{''.join(out)}</div>"


def form(ex: dict | None, err: str = "", data: dict | None = None) -> bytes:
    xid = (ex or {}).get("id", "")
    e = (data or (ex or {}).get("exemplar") or {})
    title = (data or {}).get("title", (ex or {}).get("title", ""))
    act = A.U(f"/exemplar/{xid}/edit" if xid else "/exemplars/new")
    st = store().state(xid) if xid else ""
    b = [f"<p class='small'><a href='{A.U('/exemplars')}'>사료 기준</a> › {E(xid) + ' › 고치기' if xid else '새로 쓰기'}</p>",
         f"<h1>{'사료 기준 고치기: ' + E(xid) if xid else '새 사료 기준 쓰기'} {state_badge(st) if st else ''}</h1>"]
    if err:
        b.append(f"<p class='err'>{E(err)}</p>")
    b.append("<div class='note small'><b>쓰는 법.</b> 실록, 승정원일기, 의궤 같은 원문에서 확인한 것만 적으세요. 모르면 비워 둡니다. "
             "칸마다 근거(아래 사료 목록의 번호, 예: 1, 3)를 적습니다."
             "<br>"
             "사람, 장소, 의례, 복식은 그래프의 노드에서 고릅니다. 고를 노드가 없으면 "
             f"<a href='{A.U('/nodes/new')}' target='_blank'>노드 만들기</a>에서 근거와 함께 먼저 만드세요. "
             "반차도나 도설 같은 그림은 근거 자료로 올리고 그 주소를 사료에 적으세요. "
             "새로 쓰면 승인 대기가 되고, 승인자가 승인합니다." + f"<br>{E(PRINCIPLE)}</div>")
    base = (data or {}).get("_base_version") or (ex or {}).get("version") or ""
    b.append(f"<form method='post' action='{act}'>{A.csrf_field()}"
             + (f"<input type='hidden' name='base_version' value='{E(str(base))}'>" if xid else ""))
    genre = e.get("genre", "사건")
    w = e.get("when") or {}
    b.append("<fieldset class='ex'><legend>무엇</legend><div class='rowform'>"
             f"<div style='grid-column:1/-1'><label>제목</label><input name='title' value='{E(title)}' maxlength='200' required "
             "placeholder='예: 어느 해에 있었던 일 하나'></div>"
             "<div><label>갈래</label>" + "".join(
                 f"<label style='display:inline;color:inherit;margin-right:10px'><input type='radio' name='genre' value='{g}'"
                 f"{' checked' if genre == g else ''}> {g}</label>" for g in X.GENRES) + "</div></div>"
             "<p class='small muted'>"
             "</p>"
             "<div class='rowform'>"
             f"<div><label>때(원문 날짜)</label><input name='when_text' value='{E(w.get('text', ''))}' "
             "placeholder='예: 광무 원년 9월 17일'></div>"
             f"<div><label>연도(EDTF: 1636 · 1721/1724 · 1866?)</label><input name='when_year' value='{E(w.get('year', ''))}' placeholder='1897'></div>"
             f"<div><label>근거(사료 번호)</label><input name='when_basis' value='{E(basis_text(w.get('basis')))}' placeholder='1, 2'></div></div>")
    ev = e.get("event") or {}
    b.append("<div class='rowform'>"
             f"<div><label>속한 사건(선택)</label><select name='event_node'>{options(['사건'], ev.get('node', ''), '없음')}</select></div>"
             f"<div><label>근거</label><input name='event_basis' value='{E(basis_text(ev.get('basis')))}'></div></div></fieldset>")
    srcs = e.get("sources") or []
    b.append("<fieldset class='ex'><legend>사료(번호를 칸의 근거로 씀)</legend>"
             "<p class='small muted'>기사나 대목마다 한 줄씩 적습니다. 이름에는 출처와 대목(예: 장서각 『대례의궤』(K2-2626) 儀註 登極儀)을, "
             "인용에는 원문이나 번역의 발췌를 적으세요. 저장하면 주소가 열리는지 확인합니다. 줄을 비우면 그 번호는 빠지고, 번호는 다시 매기지 않습니다.</p>")
    n_src = max([s.get("no", 0) for s in srcs] + [0]) + ROWS["sources"]
    by_no = {s.get("no"): s for s in srcs}
    for i in range(1, min(n_src, 30) + 1):
        s = by_no.get(i, {})
        b.append(f"<div class='rowform'><div style='max-width:40px'><label>번호</label><b>{i}</b></div>"
                 f"<div style='grid-column:span 2'><label>이름</label><input name='src_title_{i}' value='{E(s.get('title', ''))}'></div>"
                 f"<div style='grid-column:span 2'><label>주소</label><input name='src_url_{i}' value='{E(s.get('url', ''))}' placeholder='https://'></div>"
                 f"<div><label>자료 종류</label><select name='src_level_{i}'>"
                 + "".join(f"<option value='{E(v)}'{' selected' if v == s.get('level', '') else ''}>{E(v or '이름으로 어림')}</option>"
                           for v in ("",) + X.SOURCE_LEVELS)
                 + "</select></div>"
                 f"<div><label>시기(EDTF)</label><input name='src_period_{i}' value='{E(s.get('period', ''))}' placeholder='예: 1744'></div>"
                 f"<div style='grid-column:1/-1'><label>인용</label><textarea name='src_quote_{i}' style='min-height:44px;font:inherit;font-size:13.5px'>"
                 f"{E(s.get('quote', ''))}</textarea></div></div>")
    b.append("</fieldset>")
    r = e.get("ritual") or {}
    b.append("<fieldset class='ex'><legend>일의 유형 · 장소</legend><div class='rowform'>"
             f"<div><label>일의 유형(의례)</label><select name='ritual_node'>{options([NODES.RITUAL], r.get('node', ''), '미상')}</select></div>"
             f"<div><label>근거</label><input name='ritual_basis' value='{E(basis_text(r.get('basis')))}'></div>"
             f"<div><label>메모</label><input name='ritual_note' value='{E(r.get('note', ''))}' placeholder='원문의 말(예: 인견)'></div></div>"
             "<p class='small muted'>장소는 여러 줄을 쓸 수 있습니다(후보면 메모에 적음). 지역 > 시설 > 전각 > 구획 계층의 고유 장소에서 고르고, "
             f"없으면 <a href='{A.U('/graph/places')}' target='_blank'>장소 계층</a>에서 만드세요.</p>")
    pls = list(e.get("places") or [])
    for i in range(1, len(pls) + ROWS["places"] + 1):
        p = pls[i - 1] if i <= len(pls) else {}
        b.append("<div class='rowform'>"
                 f"<div style='grid-column:span 2'><label>장소 {i}</label><select name='pl_node_{i}'>{options(NODES.PLACE_LEVELS, p.get('node', ''), '없음')}</select></div>"
                 f"<div><label>근거</label><input name='pl_basis_{i}' value='{E(basis_text(p.get('basis')))}'></div>"
                 f"<div><label>메모</label><input name='pl_note_{i}' value='{E(p.get('note', ''))}'></div></div>")
    b.append(f"<div class='rowform'><div style='grid-column:1/-1'><label>장소 메모(예: 전각 미상, 후보 문정전 · 숭문당)</label>"
             f"<input name='place_note' value='{E(e.get('place_note', ''))}'></div></div></fieldset>")
    b.append("<fieldset class='ex'><legend>사람</legend><p class='small muted'>줄마다 인물, 그때의 신분(관직과 품계 포함), 그 일에서 맡은 역할, "
             "인원을 적습니다. 인물 노드가 없으면 이름만 적어도 됩니다. 그래프에는 신분과 역할로 반영됩니다.</p>")
    pps = list(e.get("people") or [])
    for i in range(1, len(pps) + ROWS["people"] + 1):
        p = pps[i - 1] if i <= len(pps) else {}
        b.append("<div class='rowform'>"
                 f"<div><label>인물</label><select name='pp_person_{i}'>{options(['인물'], p.get('person', ''), '없음')}</select></div>"
                 f"<div><label>이름(노드가 없을 때)</label><input name='pp_name_{i}' value='{E(p.get('name', ''))}'></div>"
                 f"<div><label>신분</label><select name='pp_status_{i}'>{options([NODES.STATUS], p.get('status', ''), '없음')}</select></div>"
                 f"<div><label>역할</label><select name='pp_role_{i}'>{options([NODES.ROLE], p.get('role', ''), '없음')}</select></div>"
                 f"<div><label>인원</label><input name='pp_count_{i}' value='{E(p.get('count', ''))}'></div>"
                 f"<div><label>근거</label><input name='pp_basis_{i}' value='{E(basis_text(p.get('basis')))}'></div>"
                 f"<div><label>메모</label><input name='pp_note_{i}' value='{E(p.get('note', ''))}'></div></div>")
    b.append("</fieldset>")
    b.append("<fieldset class='ex'><legend>복식</legend><p class='small muted'>줄마다 입은 사람(신분이나 역할)과 복식이나 복장을 고릅니다. 원문에 없으면 비워 두세요.</p>")
    ats = list(e.get("attire") or [])
    for i in range(1, len(ats) + ROWS["attire"] + 1):
        a = ats[i - 1] if i <= len(ats) else {}
        b.append("<div class='rowform'>"
                 f"<div><label>입은 사람</label><select name='at_wearer_{i}'>{options([NODES.STATUS, NODES.ROLE], a.get('wearer', ''), '없음')}</select></div>"
                 f"<div><label>복식 · 복장</label><select name='at_item_{i}'>{options(['복식', '복장'], a.get('item', ''), '없음')}</select></div>"
                 f"<div><label>근거</label><input name='at_basis_{i}' value='{E(basis_text(a.get('basis')))}'></div>"
                 f"<div><label>메모</label><input name='at_note_{i}' value='{E(a.get('note', ''))}'></div></div>")
    b.append("</fieldset>")
    b.append("<fieldset class='ex'><legend>기물</legend><p class='small muted'>그 일에 쓰인 물건(물품 노드)을 줄마다 고릅니다. 원문에 없으면 비워 두세요.</p>")
    its = list(e.get("items") or [])
    for i in range(1, len(its) + ROWS["items"] + 1):
        a = its[i - 1] if i <= len(its) else {}
        b.append("<div class='rowform'>"
                 f"<div style='grid-column:span 2'><label>기물(물품)</label><select name='it_item_{i}'>{options(['물품', '의장'], a.get('item', ''), '없음')}</select></div>"
                 f"<div><label>근거</label><input name='it_basis_{i}' value='{E(basis_text(a.get('basis')))}'></div>"
                 f"<div><label>메모</label><input name='it_note_{i}' value='{E(a.get('note', ''))}'></div></div>")
    b.append("</fieldset>")
    lay = e.get("layout") or {}
    act_ = e.get("action") or {}
    b.append("<fieldset class='ex'><legend>배치 · 동작 · 메모</legend><div class='rowform'>"
             f"<div style='grid-column:1/-1'><label>배치 · 인원(원문에 있는 것만, 없으면 비움)</label>"
             f"<textarea name='layout_text' style='min-height:70px;font:inherit'>{E(lay.get('text', ''))}</textarea></div>"
             f"<div><label>배치의 근거</label><input name='layout_basis' value='{E(basis_text(lay.get('basis')))}'></div>"
             f"<div style='grid-column:1/-1'><label>동작 · 자세(원문에 있는 것만, 없으면 비움)</label>"
             f"<textarea name='action_text' style='min-height:70px;font:inherit'>{E(act_.get('text', ''))}</textarea></div>"
             f"<div><label>동작의 근거</label><input name='action_basis' value='{E(basis_text(act_.get('basis')))}'></div>"
             f"<div style='grid-column:1/-1'><label>메모(줄거리 · 사료끼리의 차이 · 후보의 근거)</label>"
             f"<textarea name='note' style='min-height:90px;font:inherit'>{E(e.get('note', ''))}</textarea></div></div></fieldset>")
    btns = ["<button type='submit' name='action' value='save' class='btn'>" + ("고친 것 저장" if xid else "저장(승인 대기)") + "</button>"]
    if approver():
        btns.append("<button type='submit' name='action' value='approve' class='btn'>" + ("고치고 승인" if xid else "작성하고 승인") + "</button>")
    b.append("<p class='btns'>" + " ".join(btns) + f" <a class='btn ghost' href='{A.U('/exemplar/' + xid if xid else '/exemplars')}'>그만두기</a></p>"
             "<p class='muted small'>" + ("승인자가 고칠 때 ‘고친 것 저장’은 상태를 그대로 두고, ‘고치고 승인’은 승인합니다. " if approver() else
                                          "승인되거나 거부된 것을 고치면 다시 승인 대기가 됩니다. ")
             + "고칠 때마다 옛 판이 남고, 누가 언제 무엇을 고쳤는지 기록됩니다.</p></form>")
    return A.page("사료 기준 쓰기", "".join(b))


def parse_form(f: dict) -> dict:
    def rows(prefix: str, keys: list[str]) -> list[dict]:
        out = []
        for i in range(1, 41):
            r = {k: f.get(f"{prefix}_{k}_{i}", "") for k in keys}
            if any(str(v).strip() for k, v in r.items() if k not in ("conf",)):
                out.append(r)
        return out
    srcs = []
    for i in range(1, 31):
        s = {"no": i, "title": f.get(f"src_title_{i}", ""), "url": f.get(f"src_url_{i}", ""), "quote": f.get(f"src_quote_{i}", ""),
             "level": f.get(f"src_level_{i}", ""), "period": f.get(f"src_period_{i}", "")}
        if any(str(s[k]).strip() for k in ("title", "url", "quote")):
            srcs.append(s)
    return {"title": f.get("title", ""), "genre": f.get("genre", ""),
            "when": {"text": f.get("when_text", ""), "year": f.get("when_year", ""), "conf": f.get("when_conf", ""),
                     "basis": f.get("when_basis", "")},
            "event": {"node": f.get("event_node", ""), "conf": f.get("event_conf", ""), "basis": f.get("event_basis", "")},
            "sources": srcs,
            "ritual": {"node": f.get("ritual_node", ""), "conf": f.get("ritual_conf", ""), "basis": f.get("ritual_basis", ""),
                       "note": f.get("ritual_note", "")},
            "places": [r for r in rows("pl", ["node", "conf", "basis", "note"]) if r["node"]],
            "place_note": f.get("place_note", ""),
            "people": rows("pp", ["person", "name", "status", "role", "count", "conf", "basis", "note"]),
            "attire": [r for r in rows("at", ["wearer", "item", "conf", "basis", "note"]) if r["wearer"] or r["item"]],
            "items": [r for r in rows("it", ["item", "basis", "note"]) if r["item"]],
            "layout": {"text": f.get("layout_text", ""), "conf": f.get("layout_conf", ""), "basis": f.get("layout_basis", "")},
            "action": {"text": f.get("action_text", ""), "basis": f.get("action_basis", "")},
            "note": f.get("note", "")}


def _keep_checked(data: dict, old: dict | None) -> dict:
    prev = {s.get("url"): s.get("checked") for s in ((old or {}).get("exemplar") or {}).get("sources") or [] if s.get("url")}
    for s in data.get("sources") or []:
        ck = prev.get(s.get("url"))
        if ck and ck.get("opened"):
            s["checked"] = ck
    return data


def post_save(h, xid: str | None, f: dict, s):
    if not (admin() or (xid and approver())):
        return h._send(403, A.view_message("거절", "사료 기준은 관리자가 쓰고, 관리자와 승인자가 고칠 수 있습니다.", "/exemplars"))
    st = store()
    old = st.get(xid) if xid else None
    if xid and not old:
        return h._notfound()
    data = parse_form(f)
    approve = f.get("action") == "approve"
    base = int(f["base_version"]) if (f.get("base_version") or "").isdigit() else None
    try:
        X.clean(data, cons())
        X.check_sources(_keep_checked(data, old))
        nid, b4, af = st.save(s.alias, data, approvers(), xid=xid, approve=approve, base_version=base)
    except X.ExemplarError as e:
        if e.code == 409:
            data["_base_version"] = (st.get(xid) or {}).get("version", "")
        else:
            data["_base_version"] = base or ""
        return h._send(e.code if e.code != 404 else 400, form(st.get(xid) if xid else old, e.msg, data))
    A._req.app.changes.add(s.alias, "사료 기준 " + ("고침" if b4 else "씀"), nid, f"{nid} 「{af['title']}」 · {st.state(nid)}",
                           before=b4, after=af, job=h._queue_rebuild(s))
    bad = [x for x in af["exemplar"]["sources"] if x.get("url") and not (x.get("checked") or {}).get("opened")]
    s.flash = (f"{josa(nid, '을/를')} {'고쳤습니다' if b4 else '저장했습니다'} · {st.state(nid)}"
               + (f" · 사료 주소 {len(bad)}개가 열리지 않았습니다. 주소를 확인하세요." if bad else ""), None)
    return h._redirect("/exemplar/" + nid)


def view_approve(qs: dict) -> bytes:
    st = store()
    states = st.states()
    exs = st.all()
    b = ["<h1>사료 기준 승인</h1>",
         f"<p class='lead'>승인과 거부는 승인자({E(', '.join(approvers()) or '정하지 않음')})만 할 수 있습니다. "
         "누르면 다음 승인 대기로 넘어갑니다.</p>"]
    if not exs:
        b.append("<p class='muted'>아직 사료 기준 없음</p>")
        return A.page("사료 기준 승인", "".join(b))
    ids = [m["id"] for m in exs]
    cur = qs.get("x") if qs.get("x") in ids else next((i for i in ids if states.get(i, X.WAIT) == X.WAIT), ids[0])
    bar = "".join(f"<a href='{A.U('/review/approve')}?x={E(i)}' class='v-{E(states.get(i, X.WAIT).replace(' ', ''))}"
                  f"{' now' if i == cur else ''}' title='{E(i)} {E(states.get(i, X.WAIT))}'></a>" for i in ids)
    n_wait = sum(1 for i in ids if states.get(i, X.WAIT) == X.WAIT)
    b.append(f"<div class='pbar'>{bar}</div><div class='plegend'><span><i></i>승인 대기 {n_wait}</span>"
             f"<span><i style='background:#7dbb88'></i>승인 {sum(1 for i in ids if states.get(i) == X.OK)}</span>"
             f"<span><i style='background:#dc8b82'></i>거부 {sum(1 for i in ids if states.get(i) == X.NO)}</span></div>")
    k = ids.index(cur)
    prev = f"<a class='btn ghost' href='{A.U('/review/approve')}?x={E(ids[k - 1])}'>← 앞</a>" if k > 0 else ""
    nxt = f"<a class='btn ghost' href='{A.U('/review/approve')}?x={E(ids[k + 1])}'>다음 →</a>" if k < len(ids) - 1 else ""
    ex = st.get(cur)
    b.append(f"<div class='inav'>{prev}<b>{k + 1} / {len(ids)}</b>{nxt}</div>"
             f"<h2>{E(cur)} ‘{E(ex.get('title', ''))}’ {state_badge(states.get(cur, X.WAIT))}</h2>")
    b.append(render(ex))
    b.append("<h3>기록</h3>" + history(cur))
    b.append("<h3>이어진 재현</h3>" + linked_list(cur))
    dis = "" if approver() else f" disabled title='승인과 거부는 승인자({E(', '.join(approvers()) or '정하지 않음')})만 할 수 있습니다'"
    b.append(f"<form method='post' action='{A.U(f'/exemplar/{cur}/decide')}' class='judge' data-fold='decide'>{A.csrf_field()}"
             f"<input type='hidden' name='version' value='{E(str(ex.get('version', 1)))}'>"
             f"<h2>{A.FOLD_BTN}판단 <span class='small muted jhint'>거부할 때는 사유를 꼭 적어 주세요. 승인할 때도 적을 수 있습니다.</span>"
             "<span class='small muted jfold-note'>접어 두었습니다. 승인 · 거부는 펼친 뒤에 누릅니다.</span></h2>"
             f"<textarea name='reason' maxlength='2000' style='min-height:60px;font:inherit' placeholder='사유'{dis}></textarea>"
             f"<div class='btns'><button type='submit' name='action' value='approve' class='btn'{dis}>승인</button>"
             f"<button type='submit' name='action' value='reject' class='btn ghost'{dis}>거부</button>"
             + (f"<a class='btn ghost' href='{A.U(f'/exemplar/{cur}/edit')}'>고치기</a>" if approver() or admin() else "")
             + "</div>" + ("" if approver() else "<p class='muted small'>고치기는 관리자와 승인자가 할 수 있습니다. 승인자가 아닌 사람이 고치면 다시 승인 대기가 됩니다.</p>")
             + "</form>")
    return A.page("사료 기준 승인", "".join(b))


def view_scene_approve(qs: dict) -> bytes:
    from pipeline import golden
    sc = {sid: r for sid, r in A.golden_scenes().items() if r.get("골든_대상")}
    b = ["<h1>씬 승인(골든 셋)</h1>",
         "<p class='lead'>승인한 씬이 골든 셋이 됩니다. "
         f"승인과 거부는 승인자({E(', '.join(approvers()) or '정하지 않음')})만 할 수 있습니다. "
         "조건을 못 채운 씬은 승인 단추가 막힙니다. 승인한 뒤 그래프를 다시 지으면 꾸러미의 골든셋/에 듭니다.</p>"]
    if not sc:
        b.append("<p class='muted'>아직 씬이 없습니다.</p>")
        return A.page("씬 승인", "".join(b))
    ids = sorted(sc)
    cur = qs.get("s") if qs.get("s") in sc else next((i for i in ids if sc[i].get("승인") == golden.WAIT), ids[0])
    b.append("<table><tr><th>씬</th><th>자료</th><th>승인</th><th>못 채운 조건</th></tr>" + "".join(
        f"<tr{' class=now' if i == cur else ''}><td><a href='{A.U('/review/scenes?s=' + i)}'>{E(i)}</a></td>"
        f"<td><a href='{A.U('/input/' + sc[i]['input'] + '?step=3')}'>{E(sc[i]['input'])}</a></td>"
        f"<td>{state_badge(sc[i].get('승인') or golden.WAIT)}</td><td class='small'>{len(golden.unmet(sc[i]))}</td></tr>" for i in ids)
        + "</table>")
    r = sc[cur]
    b.append(f"<h2>{E(cur)} {state_badge(r.get('승인') or golden.WAIT)}</h2>" + A.scene_cells_html(cur, with_link=False))
    hist = golden.Approvals().events(cur)
    if hist:
        b.append("<h3>기록</h3><ul class='small'>" + "".join(
            f"<li>{E(x['t'][:16].replace('T', ' '))} {E(x['by'])}: {E(x['state'])}" + (f" ({E(x['reason'])})" if x.get("reason") else "") + "</li>"
            for x in hist) + "</ul>")
    unmet = golden.unmet(r)
    dis = "" if approver() else f" disabled title='승인과 거부는 승인자({E(', '.join(approvers()) or '정하지 않음')})만 할 수 있습니다'"
    dis_ok = dis or (" disabled title='받아들임 조건을 먼저 채워야 합니다'" if unmet else "")
    b.append(f"<form method='post' action='{A.U(f'/scene/{cur}/decide')}' class='judge' data-fold='decide'>{A.csrf_field()}"
             f"<h2>{A.FOLD_BTN}판단 <span class='small muted jhint'>거부할 때는 사유를 꼭 적어 주세요.</span>"
             "<span class='small muted jfold-note'>접어 두었습니다.</span></h2>"
             f"<textarea name='reason' maxlength='500' style='min-height:60px;font:inherit' placeholder='사유'{dis}></textarea>"
             f"<div class='btns'><button type='submit' name='action' value='approve' class='btn'{dis_ok}>골든 셋으로 승인</button>"
             f"<button type='submit' name='action' value='reject' class='btn ghost'{dis}>거부</button></div></form>")
    return A.page("씬 승인", "".join(b))


def post_scene_decide(h, sid: str, f: dict, s):
    from pipeline import golden
    r = A.golden_scenes().get(sid)
    if not r or not r.get("골든_대상"):
        return h._send(404, A.view_message("저장하지 않음", "골든 셋으로 받을 수 있는 씬이 아닙니다.", "/review/scenes"))
    try:
        row = golden.Approvals().decide(s.alias, sid, f.get("action") == "approve", f.get("reason", ""), approvers(), golden.unmet(r))
    except (PermissionError, ValueError) as e:
        return h._send(400, A.view_message("저장하지 않음", str(e), f"/review/scenes?s={sid}"))
    A._req.app.changes.add(s.alias, f"씬 {row['state']}", sid, row.get("reason", ""), job=h._queue_rebuild(s))
    s.flash = (f"{sid}: {row['state']}", None)
    return h._redirect(f"/review/scenes?s={sid}")


def post_decide(h, xid: str, f: dict, s):
    st = store()
    try:
        ver = int(f["version"]) if (f.get("version") or "").isdigit() else None
        ev = st.decide(s.alias, xid, f.get("action") == "approve", f.get("reason", ""), approvers(), version=ver)
    except X.ExemplarError as e:
        return h._send(e.code, A.view_message("저장하지 않음", e.msg, f"/review/approve?x={xid}"))
    A._req.app.changes.add(s.alias, f"사료 기준 {ev['what'][:2]}", xid, X.history_line(ev), job=h._queue_rebuild(s))
    states = st.states()
    nxt = next((m["id"] for m in st.all() if states.get(m["id"], X.WAIT) == X.WAIT), None)
    s.flash = (f"{xid}: {ev['what']}" + ("" if nxt else " · 남은 승인 대기 없음"), None)
    return h._redirect(f"/review/approve?x={nxt or xid}")


def linked_exemplars(iid: str) -> list[tuple[dict, dict]]:
    m = source_meta(iid) or {}
    st = store()
    out = []
    for x in X.links_of(m):
        ex = st.get(x["exemplar"])
        if ex and st.state(ex["id"]) != X.NO:
            out.append((ex, x))
    return out


def scene_period(iid: str) -> tuple[str, str]:
    m = source_meta(iid) or {}
    p = ((m.get("scene") or {}).get("period") or "").strip()
    if p:
        return p, "사람이 아는 정보"
    for ex, _ in linked_exemplars(iid):
        y = ((ex.get("exemplar") or {}).get("when") or {}).get("year", "")
        if y:
            return y, f"이어진 사료 기준 {ex['id']}"
    return "", ""


def input_section(iid: str, meta: dict) -> str:
    if X.link_holder(meta) is None:
        return ""
    st = store()
    links = X.links_of(source_meta(iid) or meta)
    b = ["<h2 id='reenacts'>사료 기준과 비교</h2>"]
    if not admin():
        b.append("<p class='muted small'>잇기와 떼기, 극 중 시기와 신분 · 역할 저장은 관리자만 할 수 있습니다. 비교 화면은 누구나 열 수 있습니다.</p>")
    if links:
        b.append("<ul class='tight'>")
        for x in links:
            ex = st.get(x["exemplar"])
            if not ex:
                b.append(f"<li>{E(x['exemplar'])}(없는 사료 기준) "
                         f"<form method='post' action='{A.U(f'/input/{iid}/reenacts')}' class='inline'>{A.csrf_field()}"
                         f"<input type='hidden' name='exemplar' value='{E(x['exemplar'])}'><button type='submit' name='remove' value='1' "
                         f"class='quiet'{'' if admin() else ' disabled'}>떼기</button></form></li>")
                continue
            dis = "" if admin() else " disabled"
            b.append(f"<li><a href='{A.U('/exemplar/' + ex['id'])}'>{E(ex['id'])} ‘{E(ex.get('title', ''))}’</a> "
                     f"{state_badge(st.state(ex['id']))} "
                     f"<a class='btn' href='{A.U(f'/input/{iid}/compare/{ex[chr(105) + chr(100)]}')}'>비교 화면</a> "
                     f"<form method='post' action='{A.U(f'/input/{iid}/reenacts')}' class='inline'>{A.csrf_field()}"
                     f"<input type='hidden' name='exemplar' value='{E(ex['id'])}'><button type='submit' name='remove' value='1' class='quiet'{dis}>떼기</button></form>"
                     + (f" <span class='small muted'>{E(x['note'])}</span>" if x.get("note") else "") + "</li>")
        b.append("</ul>")
    else:
        b.append("<p class='muted small'>아직 이어진 사료 기준이 없습니다. 이 장면이 재현하려 한 일의 사료 기준에 이으면, "
                 "검수 항목에 그 사료 기준이 나오고 비교 화면에서 배치, 인원, 자세까지 판정할 수 있습니다.</p>")
    if admin():
        opts = "".join(f"<option value='{E(m['id'])}'>{E(m['id'])} {E(m.get('title', ''))} ({E(st.state(m['id']))})</option>"
                       for m in st.all() if st.state(m["id"]) != X.NO)
        if opts:
            b.append(f"<form method='post' action='{A.U(f'/input/{iid}/reenacts')}' class='rowform'>{A.csrf_field()}"
                     f"<div style='grid-column:span 2'><label>사료 기준</label><select name='exemplar' required>{opts}</select></div>"
                     "<div style='grid-column:span 2'><label>메모(왜 이 일의 재현으로 보나)</label><input name='note'></div>"
                     "<div><button type='submit' class='btn'>사료 기준에 잇기</button></div></form>"
                     "<p class='muted small'>드라마는 여러 사건을 합치기도 하므로 한 장면을 여러 사료 기준에 이을 수 있습니다. "
                     "잇기는 돈이 들지 않습니다.</p>")
        else:
            b.append(f"<p class='small'>이을 사료 기준이 없습니다. <a href='{A.U('/exemplars/new')}'>새로 쓰기</a></p>")
    if "scene" not in meta:
        return "".join(b)
    sc = (source_meta(iid) or meta).get("scene") or {}
    period, where = scene_period(iid)
    people = (sc.get("known") or {}).get("people") or []
    roles = (sc.get("known") or {}).get("people_roles") or {}
    dis = "" if admin() else " disabled"
    rows = "".join(
        f"<div class='rowform'><div><label>인물</label><b>{E(p)}</b><input type='hidden' name='person_{i}' value='{E(p)}'></div>"
        f"<div><label>화면에서의 신분</label><select name='status_{i}'{dis}>{options([NODES.STATUS], (roles.get(p) or {}).get('status', ''), '없음')}</select></div>"
        f"<div><label>역할</label><select name='role_{i}'{dis}>{options([NODES.ROLE], (roles.get(p) or {}).get('role', ''), '없음')}</select></div></div>"
        for i, p in enumerate(people, 1))
    b.append(f"<form method='post' action='{A.U(f'/input/{iid}/scene-extra')}'>{A.csrf_field()}"
             "<h3>극 중 시기 · 사람의 신분과 역할</h3><div class='rowform'>"
             f"<div><label>극 중 시기(EDTF: 1636 · 1721/1724 · 1866?)</label><input name='period' value='{E(sc.get('period', ''))}'{dis} "
             f"placeholder='{E(period)}'></div><div class='small muted' style='grid-column:span 2'>지금: {E(period) or '없음'}"
             + (f"({E(where)})" if where else "") + ". 비우면 이어진 사료 기준의 연도를 씁니다.</div></div>"
             + (rows or "<p class='muted small'>사람이 아는 정보에 인물을 적으면 여기서 그 인물의 신분과 역할을 고를 수 있습니다.</p>")
             + f"<p><button type='submit' class='btn ghost'{dis}>저장(돈 들지 않음)</button></p></form>")
    return "".join(b)


def post_reenacts(h, iid: str, f: dict, s):
    if not admin():
        return h._send(403, A.view_message("거절", "잇기는 관리자만 할 수 있습니다.", f"/input/{iid}"))
    xid = f.get("exemplar", "")
    remove = f.get("remove") == "1"
    if not store().get(xid) and not (remove and X.ID_RE.match(xid)):
        return h._send(400, A.view_message("저장하지 않음", "사료 기준을 고르세요.", f"/input/{iid}"))
    try:
        old, new = A._req.app.inputs.update_meta(iid, lambda m: X.apply_link(m, xid, s.alias, f.get("conf", "추정"), f.get("note", ""), remove))
    except X.ExemplarError as e:
        return h._send(400, A.view_message("저장하지 않음", e.msg, f"/input/{iid}"))
    except A.inputs.InputError as e:
        return h._send(e.code, A.view_message("저장하지 않음", e.msg, f"/input/{iid}"))
    job = h._queue_rebuild(s)
    A._req.app.changes.add(s.alias, "재현 " + ("뗌" if remove else "이음"), iid, f"{iid} -> {xid}",
                           before=X.links_of(old), after=X.links_of(new), job=job)
    s.flash = ((f"{josa(iid, '을/를')} {xid}에 이었습니다" if not remove else f"{iid}에서 {josa(xid, '을/를')} 뗐습니다")
               + ". 그래프를 다시 만듭니다.", f"/job/{job}")
    return h._redirect(f"/input/{iid}?step=3#reenacts")


def post_scene_extra(h, iid: str, f: dict, s):
    if not admin():
        return h._send(403, A.view_message("거절", "관리자만 고칠 수 있습니다.", f"/input/{iid}"))
    try:
        period = NODES.clean_period(f.get("period", ""))
    except NODES.NodeError as e:
        return h._send(400, A.view_message("저장하지 않음", str(e), f"/input/{iid}"))
    pr: dict[str, dict] = {}
    for i in range(1, 41):
        p = (f.get(f"person_{i}") or "").strip()
        if not p:
            continue
        stt, rl = f.get(f"status_{i}", ""), f.get(f"role_{i}", "")
        for nid, sub in ((stt, NODES.STATUS), (rl, NODES.ROLE)):
            if nid and (cons().get(nid) or {}).get("subclass") != sub:
                return h._send(400, A.view_message("저장하지 않음", f"{josa(nid, '은/는')} {josa(SCHEMA.display_name(sub), '이/가')} 아닙니다.", f"/input/{iid}"))
        if stt or rl:
            pr[p] = {"status": stt, "role": rl}

    def fn(m):
        if "scene" not in m:
            raise A.inputs.InputError("영상 씬과 캡처 묶음에만 있습니다.")
        m["scene"]["period"] = period
        m["scene"].setdefault("known", {})["people_roles"] = pr
    try:
        old, new = A._req.app.inputs.update_meta(iid, fn)
    except A.inputs.InputError as e:
        return h._send(e.code, A.view_message("저장하지 않음", e.msg, f"/input/{iid}"))
    job = h._queue_rebuild(s)
    A._req.app.changes.add(s.alias, "극 중 시기 · 신분과 역할", iid, f"시기 {period or '비움'} · 사람 {len(pr)}",
                           before=old.get("scene"), after=new.get("scene"), job=job)
    s.flash = ("저장했습니다. 그래프를 다시 만듭니다.", f"/job/{job}")
    return h._redirect(f"/input/{iid}?step=3#reenacts")


def related_rituals(a: str, b: str) -> bool:
    if a == b:
        return True
    cs = cons()
    return b in NODES.ritual_ups(a, cs) or a in NODES.ritual_ups(b, cs)


def matches(ex: dict, target: str) -> list[tuple[str, int, dict]]:
    cs = cons()
    sub = (cs.get(target) or {}).get("subclass", "")
    e = ex.get("exemplar") or {}
    out = []
    if sub == NODES.RITUAL and (e.get("ritual") or {}).get("node"):
        out.append(("ritual", 0, e["ritual"]))
    if sub in NODES.PLACE_SUBS:
        for i, p in enumerate(e.get("places") or []):
            out.append(("places", i, p))
    if sub in (NODES.STATUS, NODES.ROLE, "인물"):
        for i, p in enumerate(e.get("people") or []):
            if target in (p.get("person"), p.get("status"), p.get("role")):
                out.append(("people", i, p))
    if sub in ("복식", "복장", "물품", "의장"):
        for i, a in enumerate(e.get("attire") or []):
            if a.get("item") == target:
                out.append(("attire", i, a))
    if sub in ("물품", "의장"):
        for i, a in enumerate(e.get("items") or []):
            if a.get("item") == target:
                out.append(("items", i, a))
    return out


def row_text(ex: dict, f: str, row: dict) -> str:
    if f == "ritual":
        return "일의 유형 " + nlink(row.get("node", ""))
    if f == "places":
        t = NODES.place_type_of(row["node"], cons())
        return "장소 " + nlink(row["node"], True) + (f" (유형 {E(nname(t))})" if t else "")
    if f == "people":
        who = nlink(row.get("person", "")) or E(row.get("name", ""))
        tags = " · ".join(x for x in (("신분 " + nlink(row["status"])) if row.get("status") else "",
                                      ("역할 " + nlink(row["role"])) if row.get("role") else "") if x)
        return f"사람 {who} {tags}".strip()
    if f == "attire":
        return f"복식 {nlink(row.get('wearer', ''))}: {nlink(row.get('item', ''))}"
    if f == "items":
        return f"기물 {nlink(row.get('item', ''))}"
    return ""


def item_exemplar_pane(iid: str, e: dict, t: dict) -> str:
    linked = linked_exemplars(iid)
    if not linked:
        return ""
    target = e["target"]
    b = []
    for ex, x in linked:
        st = store().state(ex["id"])
        rows = matches(ex, target)
        head = (f"<h3>비교할 근거: 사료 기준 <a href='{A.U('/exemplar/' + ex['id'])}'>{E(ex['id'])} ‘{E(ex.get('title', ''))}’</a> "
                f"{state_badge(st)}</h3>")
        body = []
        if rows:
            for f, i, row in rows:
                warn = ""
                if f == "places":
                    t_ex = NODES.place_type_of(row["node"], cons())
                    t_sc = NODES.place_type_of(target, cons())
                    if t_ex and t_sc and t_ex != t_sc:
                        warn = " <span class='badge b-그밖'>장소 유형이 다름</span>"
                if f == "ritual" and row.get("node") and not related_rituals(target, row["node"]):
                    warn = " <span class='badge b-그밖'>일의 유형이 다름</span>"
                body.append(f"<p>{row_text(ex, f, row)} {basis_links(ex, row.get('basis'))}{warn}"
                            + (f"<br><span class='small muted'>{E(row['note'])}</span>" if row.get("note") else "") + "</p>")
            pn = (ex.get("exemplar") or {}).get("place_note")
            if pn and any(f == "places" for f, _, _ in rows):
                body.append(f"<p class='small'>장소 메모: {E(pn)}</p>")
        else:
            body.append("<p class='small muted'>사료 기준에 이 요소의 짝이 없습니다.</p>")
        body.append(f"<details class='memo'><summary>사료 기준 전체 보기</summary>{render(ex)}</details>")
        body.append(f"<p class='small'><a href='{A.U(f'/input/{iid}/compare/{ex[chr(105) + chr(100)]}')}'>비교 화면에서 칸마다 보기</a>"
                    + (" · 아직 승인되지 않은 기준" if st == X.WAIT else "") + "</p>")
        b.append(f"<div class='pane exrow'>{head}{''.join(body)}</div>")
    return "".join(b)


def period_line(iid: str, e: dict) -> str:
    sp, where = scene_period(iid)
    up = (cons().get(e["target"]) or {}).get("period", "")
    if not sp and not up:
        return ""
    bad = NODES.periods_overlap(sp, up) is False
    mark = "시기가 어긋남(검수에서 볼 것)"
    return (f"<p class='small'><span class='muted'>시기:</span> 장면 {E(sp) or '모름'}"
            + (f"({E(where)})" if where else "") + f" · 이 요소의 사용 시기 {E(up) or '적지 않음'}"
            + (f" <span class='badge b-그밖'>{mark}</span>" if bad else "") + "</p>")


def row_pairs(ex: dict, c: dict, items: list[dict]) -> dict[str, list[tuple[int, dict]]]:
    e = ex.get("exemplar") or {}
    idx = {id(r): i for f_ in ("places", "people", "attire", "items") for i, r in enumerate(e.get(f_) or [])}
    out: dict[str, list[tuple[int, dict]]] = {}
    hits = [(k, it, {(ff, ii) for ff, ii, _ in matches(ex, it["target"])}) for k, it in enumerate(items, 1)]
    for key, f, row in X.compare_rows(ex):
        if row.get("conf") == "미상":
            continue
        i = idx.get(id(row), 0)
        pairs = []
        for k, it, hs in hits:
            if (f, i) in hs:
                if f == "places" and c["nodes"].get(it["target"], {}).get("subclass") not in NODES.PLACE_SUBS:
                    continue
                pairs.append((k, it))
        out[key] = pairs
    return out


def view_compare(iid: str, xid: str) -> bytes | None:
    c = A.load_cut(iid)
    ex = store().get(xid)
    if c is None or ex is None:
        return None
    st = A.review_state()
    cmp = st.compares_of(iid, xid) if st else {}
    items = A.depicts_items(c) if c["nodes"] else []
    reg = c["reg"]
    e = ex.get("exemplar") or {}
    b = [f"<p class='small'><a href='{A.U('/input/' + iid)}'>{E(iid)} {E(reg.get('title', ''))}</a> › 사료 기준과 비교</p>",
         f"<h1>비교: {E(iid)} ↔ <a href='{A.U('/exemplar/' + xid)}'>{E(xid)} ‘{E(ex.get('title', ''))}’</a> {state_badge(store().state(xid))}</h1>",
         f"<p class='note small'>{E(PRINCIPLE)} 짝이 있는 줄은 검수 항목에서 판정합니다. 여기서는 배치 · 인원 · 자세와 짝이 없는 줄만 판정합니다.</p>"]
    b.append("<div class='imgs'>")
    for im in reg.get("images", []):
        b.append(f"<figure><a href='{A.img_url(iid, im['file'])}' target='_blank'><img src='{A.img_url(iid, im['file'])}' loading='lazy'></a>"
                 f"<figcaption>{E(im['timecode'])}</figcaption></figure>")
    b.append("</div>")
    used: set[str] = set()
    rows = []

    def item_cell(k: int, it: dict) -> str:
        tn = c["nodes"].get(it["target"], {})
        return (f"<a href='{A.U(f'/input/{iid}/item/{k}')}'>{E(tn.get('name', it['target']))}</a> "
                f"<span class='muted small'>{E(A.sub_name(tn.get('subclass', '')))}</span> {A.judge_badge(it, tn)}")
    paired = row_pairs(ex, c, items)
    for key, f, row in X.compare_rows(ex):
        if key not in paired:
            continue
        pairs = paired[key]

        def warn(it):
            if f == "places":
                return place_badges(row.get("node", ""), it["target"], cons())
            if f == "ritual" and not related_rituals(it["target"], row.get("node", "")):
                return " <span class='badge b-그밖'>일의 유형 다름</span>"
            return ""
        cell = "<br>".join(item_cell(k, it) + warn(it) for k, it in pairs)
        for _, it in pairs:
            used.add(it["target"])
        if pairs:
            judge = "<span class='muted small'>검수 항목에서 판정</span>"
        else:
            cur = cmp.get(key)
            judge = miss_form(iid, xid, key, cur)
            cell = "<span class='muted'>짝 없음</span>"
        rows.append(f"<tr><td>{row_text(ex, f, row)} {basis_links(ex, row.get('basis'))}</td>"
                    f"<td>{cell}</td><td>{judge}</td></tr>")
    lay, act_ = e.get("layout") or {}, e.get("action") or {}
    act_html = (f"<br><span class='small muted'>동작</span> {E(act_['text']).replace(chr(10), '<br>')} {basis_links(ex, act_.get('basis'))}"
                if act_.get("text") else "")
    rows.append(f"<tr><td><b>배치 · 인원 · 자세</b><br>{E(lay.get('text', '')).replace(chr(10), '<br>') or '<span class=muted>원문이 말하지 않음</span>'} "
                f"{basis_links(ex, lay.get('basis'))}{act_html}</td>"
                f"<td class='small muted'>위의 프레임과 비교</td><td>{layout_form(iid, xid, cmp.get('layout'))}</td></tr>")
    b.append("<table><tr><th>사료가 말하는 것</th><th>재현의 짝(검수 항목)</th><th>판정</th></tr>" + "".join(rows) + "</table>")
    rest = [(k, it) for k, it in enumerate(items, 1) if it["target"] not in used
            and reviews.judged_kind(c["nodes"].get(it["target"], {}).get("subclass", ""))]
    b.append(f"<h2>재현에 있는데 사료가 말하지 않는 요소 ({len(rest)})</h2>"
             "<p class='small muted'>평소 검수처럼 비교합니다.</p><ul class='tight'>"
             + "".join(f"<li>{item_cell(k, it)}</li>" for k, it in rest) + "</ul>")
    return A.page(f"{iid} 비교 {xid}", "".join(b))


def place_badges(ex_place: str, scene_place: str, cs: dict) -> str:
    a_, b_ = NODES.place_type_of(ex_place, cs), NODES.place_type_of(scene_place, cs)
    out = (" <span class='badge b-그밖'>유형 다름</span>" if a_ and b_ and a_ != b_
           else " <span class='badge b-확실'>유형 같음</span>" if a_ and b_ else "")
    if (ex_place and scene_place and scene_place != ex_place and ex_place not in NODES.ancestors(scene_place, cs)
            and scene_place not in NODES.ancestors(ex_place, cs)):
        out += (" <span class='badge b-차이' title='사료 기준의 곳과 재현의 곳이 다릅니다. 장소는 장소 유형으로 비교합니다. "
                "이 일을 그릴 때 쓰면 안 되는 곳이면 그 검수 항목에서 그 밖으로 판정합니다'>곳이 다름</span>")
    return out


def _cmp_form(iid: str, xid: str, key: str, values: tuple, cur: dict | None, memo: bool) -> str:
    now = (f"<span class='badge'>{E(cur['value'])}</span> <span class='small muted'>{E(cur.get('by', ''))}</span> "
           + (f"<span class='small'>{E(cur['memo'])}</span>" if cur.get("memo") else "")) if cur else ""
    btns = "".join(f"<button type='submit' name='value' value='{E(v)}' class='quiet'>{E(v)}</button> " for v in values)
    return (f"<form method='post' action='{A.U(f'/input/{iid}/compare/{xid}/judge')}'>{A.csrf_field()}"
            f"<input type='hidden' name='row' value='{E(key)}'>{now}<div class='btns'>{btns}"
            + ("<button type='submit' name='value' value='' class='quiet'>지우기</button>" if cur else "") + "</div>"
            + (f"<input name='memo' placeholder='메모(차이는 꼭)' style='width:100%'>" if memo else "") + "</form>")


def layout_form(iid, xid, cur):
    return _cmp_form(iid, xid, "layout", reviews.COMPARE_LAYOUT, cur, True)


def miss_form(iid, xid, key, cur):
    return _cmp_form(iid, xid, key, reviews.COMPARE_MISSING, cur, True)


def post_compare(h, iid: str, xid: str, f: dict, s):
    if not store().get(xid) or A.load_cut(iid) is None:
        return h._notfound()
    row = f.get("row", "")
    ex = store().get(xid)
    if not any(x.get("exemplar") == xid for x in X.links_of(source_meta(iid) or {})):
        return h._send(400, A.view_message("저장하지 않음", f"{josa(iid, '은/는')} {xid}에 이어져 있지 않습니다.", f"/input/{iid}"))
    c = A.load_cut(iid)
    paired = row_pairs(ex, c, A.depicts_items(c) if c["nodes"] else [])
    if row != "layout" and row not in paired:
        return h._send(400, A.view_message("저장하지 않음", "알 수 없는 줄입니다. 사료 기준이 바뀌었으면 비교 화면을 다시 여세요.",
                                           f"/input/{iid}/compare/{xid}"))
    if row != "layout" and paired[row] and f.get("value"):
        return h._send(400, A.view_message("저장하지 않음", "이 줄은 재현 쪽에 짝이 있으니 검수 항목에서 판정하세요.",
                                           f"/input/{iid}/compare/{xid}"))
    try:
        A._req.app.reviews.compare(s.alias, iid, xid, row, f.get("value", ""), f.get("memo", ""))
    except reviews.ReviewError as e:
        return h._send(e.code, A.view_message("저장하지 않음", e.msg, f"/input/{iid}/compare/{xid}"))
    if row.startswith("miss:"):
        h._queue_rebuild(s)
    s.flash = ("저장했습니다", None)
    return h._redirect(f"/input/{iid}/compare/{xid}")


def making() -> bool:
    return A.cur_side() in ("reg", None)


def make_nav(on: str) -> str:
    if A.cur_side() != "reg":
        return ""
    items = [("new", "/nodes/new", "새 노드"), ("places", "/graph/places", "장소 계층에서 만들기"), ("rituals", "/graph/rituals", "의례 나무에서 만들기")]
    return ("<nav class='subnav small'>" + " · ".join(f"<b>{E(t)}</b>" if k == on else f"<a href='{A.U(h)}'>{E(t)}</a>" for k, h, t in items)
            + "</nav>")


def counts_for_place(nid: str) -> tuple[int, int]:
    cs = cons()
    under = {nid} | set(NODES.descendants(nid, NODES.WITHIN, cs))
    n_ex = sum(1 for m in store().all() if any(p.get("node") in under for p in (m.get("exemplar") or {}).get("places") or []))
    t = NODES.place_type_of(nid, cs)
    scenes = set()
    for e in edges():
        if e["relation"] == "ekc:depicts" and (e["target"] in under or (t and e["target"] == t)):
            scenes.add(e["source"])
    return n_ex, len(scenes)


def view_places() -> bytes:
    cs = cons()
    roots, kids = NODES.tree(NODES.PLACE_LEVELS, NODES.WITHIN, cs)

    def li(nid: str, depth: int = 0) -> str:
        c = cs[nid]
        t = NODES.place_type_of(nid, cs)
        n_ex, n_sc = counts_for_place(nid)
        lv = f"<span class='badge'>{E(c['subclass'])}</span>"
        tt = f"<span class='badge b-meta'>{E(nname(t))}</span>" if t else ""
        cnt = (f" <span class='small muted' title='사료 기준: 이곳이나 그 아래를 장소로 적은 사료 기준 수. 같은 유형의 장면: "
               f"이곳이나 이곳과 유형이 같은 곳을 보여 주는 재현 장면 수(이곳에서 찍은 장면이라는 뜻은 아님)'>"
               f"사료 기준 {n_ex} · 같은 유형의 장면 {n_sc}</span>") if n_ex or n_sc else ""
        sub = "".join(li(k, depth + 1) for k in kids.get(nid, []))
        add = (f" <a class='small' href='{A.U('/nodes/new')}?sub={urllib.parse.quote(_child_level(c['subclass']))}&within={E(nid)}'>+ 아래에 만들기</a>"
               if admin() and _child_level(c["subclass"]) and making() else "")
        return f"<li>{lv}{nlink(nid)} {tt}{cnt}{add}" + (f"<ul class='tree'>{sub}</ul>" if sub else "") + "</li>"
    types = [c for c in cs.values() if c.get("subclass") == NODES.PLACE_TYPE and NODES.active(c)]
    b = [make_nav("places"), "<h1>장소 계층</h1><p class='lead'>고유 장소를 지역 > 시설 > 전각 > 구획 순서로 연결합니다. "
         "LLM은 화면에서 정전, 편전, 대청 같은 장소 유형만 고르고, 고유 장소는 사람이 아는 정보나 사료 기준에서 사람이 고릅니다.</p>"]
    if admin() and making():
        b.append(f"<p><a class='btn' href='{A.U('/nodes/new')}?sub=%EC%8B%9C%EC%84%A4'>곳 만들기</a> "
                 "<span class='muted small'>AKS 레코드 주소, 근거 자료, 사료 기준의 사료 가운데 근거가 하나 꼭 있어야 합니다. ‘+ 아래에 만들기’는 "
                 "그 곳 안에 한 단계 아래 곳을 만듭니다.</span></p>")
    elif not making():
        b.append("<p class='small muted'>곳을 만들거나 이으려면 " + A.cross_note("reg", "노드 만들기") + "</p>")
    b.append("<ul class='tree top'>" + "".join(li(r) for r in roots) + "</ul>")
    b.append(f"<h2>장소 유형 ({len(types)})</h2><p class='small muted'>장소의 쓰임을 나타내는 일반 이름입니다. 고유 장소가 이 유형을 가리킵니다.</p><ul class='tight'>")
    for c in sorted(types, key=lambda c: c["name"]):
        users = [k for k, v in cs.items() if c["id"] in NODES.link_targets(v, "dcterms:type") and NODES.active(v)]
        b.append(f"<li>{nlink(c['id'])} <span class='small muted'>" + (" · ".join(nname(u) for u in users) or "이 유형의 곳 없음") + "</span></li>")
    b.append("</ul>")
    return A.page("장소 계층", "".join(b))


def _child_level(sub: str) -> str:
    lv = NODES.PLACE_LEVELS
    return lv[lv.index(sub) + 1] if sub in lv and lv.index(sub) + 1 < len(lv) else ""


def view_rituals() -> bytes:
    cs = cons()
    roots, kids = NODES.tree([NODES.RITUAL], NODES.BROADER, cs)
    _, parts = NODES.tree([NODES.RITUAL], "dcterms:hasPart", cs)

    part_of = {p for ps in parts.values() for p in ps}

    def li(nid: str, seen: frozenset = frozenset()) -> str:
        if nid in seen:
            return ""
        ps = parts.get(nid, [])
        sub = "".join(li(k, seen | {nid}) for k in kids.get(nid, []) + [p for p in ps if parts.get(p) or kids.get(p)])

        pt = (" <span class='small muted'>절차: " + " → ".join(nlink(p) for p in ps) + "</span>") if ps else ""
        add = (f" <a class='small' href='{A.U('/nodes/new')}?sub={urllib.parse.quote(NODES.RITUAL)}&broader={E(nid)}'>+ 아래 갈래 만들기</a>"
               f" <a class='small' href='{A.U('/nodes/new')}?sub={urllib.parse.quote(NODES.RITUAL)}&whole={E(nid)}&order={len(ps) + 1}'>+ 절차 만들기</a>"
               if admin() and making() else "")
        return f"<li>{nlink(nid)}{pt}{add}" + (f"<ul class='tree'>{sub}</ul>" if sub else "") + "</li>"
    b = [make_nav("rituals"), "<h1>의례 나무</h1><p class='lead'>의례를 상위 유형(예: 상참 → 조회)으로 묶어 나무로 보이고, 줄마다 구성 절차를 차례대로 붙입니다. "
         "처음 넣은 상위와 절차는 LLM 초안이니 사람이 확인해 주세요.</p>",
         "<ul class='tree top'>" + "".join(li(r) for r in roots if r not in part_of) + "</ul>"]
    if admin() and making():
        b.append(f"<p><a class='btn' href='{A.U('/nodes/new')}?sub={urllib.parse.quote(NODES.RITUAL)}'>의례 만들기</a> "
                 "<span class='small muted'>상위와 절차는 노드 화면의 ‘나무 고치기’에서 고칩니다.</span></p>")
    elif not making():
        b.append("<p class='small muted'>의례를 만들거나 나무를 고치려면 " + A.cross_note("reg", "노드 만들기") + "</p>")
    return A.page("의례 나무", "".join(b))


CREATABLE = [NODES.PLACE_LEVELS[0], *NODES.PLACE_LEVELS[1:], NODES.PLACE_TYPE, NODES.RITUAL, NODES.STATUS, NODES.ROLE,
             "인물", "단체", "사건", "행사", "복식", "복장", "물품", "의장", "건축 요소", *NODES.RECORD_SUBS]


def basis_choices(cur: str = "") -> str:
    def opt(v, label):
        return f"<option value='{E(v)}'{' selected' if v == cur else ''}>{label}</option>"
    opts = ["<option value=''>고르기…</option>"]
    for x in A._req.app.inputs.all():
        m = x["meta"]
        if (m.get("kind") or "").startswith("E"):
            opts.append(opt(f"input:{x['id']}", f"근거 자료 {E(x['id'])} ‘{E(m.get('title', ''))}’"))
    for m in store().all():
        for s in (m.get("exemplar") or {}).get("sources") or []:
            opts.append(opt(f"exemplar:{m['id']}:{s['no']}", f"사료 기준 {E(m['id'])}의 사료 {s['no']} ‘{E(s['title'][:60])}’"))
    return "".join(opts)


def within_options(cur: str) -> str:
    cs = cons()
    rows = sorted((c for c in cs.values() if c.get("subclass") in NODES.PLACE_LEVELS and NODES.active(c)),
                  key=lambda c: (NODES.PLACE_LEVELS.index(c["subclass"]), NODES.label(c["id"], cs)))
    out = ["<option value=''>없음</option>"]
    for c in rows:
        out.append(f"<option value='{E(c['id'])}' data-level='{E(c['subclass'])}'{' selected' if c['id'] == cur else ''}>"
                   f"{E(NODES.label(c['id'], cs))} ({E(c['id'])} · {E(c['subclass'])})</option>")
    return "".join(out)


def view_node_new(qs: dict, err: str = "", data: dict | None = None) -> bytes:
    d = data or {}
    sub = d.get("sub") or qs.get("sub") or ""
    within = d.get("within") or qs.get("within") or ""
    if not d and qs.get("broader"):
        d = {"broader": qs["broader"]}
    if not d and qs.get("whole"):
        d = {"whole": qs["whole"], "order": qs.get("order", "")}
    b = [make_nav("new"), "<h1>노드 만들기</h1>",
         "<p class='lead'>정식 노드는 근거가 있어야 만들 수 있습니다. AKS 레코드 주소, 근거 자료, 사료 기준의 사료 기사 가운데 하나를 꼭 가리키세요. "
         "AKS 주소는 열어서 표제어를 확인합니다.</p>"]
    if not admin():
        b.append("<p class='err'>노드 만들기는 관리자만 할 수 있습니다.</p>")
        return A.page("노드 만들기", "".join(b))
    if err:
        b.append(f"<p class='err'>{E(err)}</p>")
    subopts = "".join(f"<option value='{E(s_)}'{' selected' if s_ == sub else ''}>{E(SCHEMA.display_name(s_))}</option>" for s_ in CREATABLE)
    b.append(f"<form method='post' action='{A.U('/nodes/new')}'>{A.csrf_field()}<div class='rowform'>"
             f"<div><label>이름</label><input name='name' value='{E(d.get('name', ''))}' required></div>"
             f"<div><label>종류</label><select name='sub'>{subopts}</select></div>"
             f"<div><label>한자</label><input name='hanja' value='{E(d.get('hanja', ''))}'></div></div>"
             "<fieldset class='ex'><legend>근거(하나)</legend><div class='rowform'>"
             f"<div style='grid-column:span 2'><label>AKS 레코드 주소</label><input name='url' value='{E(d.get('url', ''))}' placeholder='https://encykorea.aks.ac.kr/Article/E…'></div>"
             f"<div style='grid-column:span 2'><label>또는 근거 자료 · 사료 기준의 사료</label><select name='basis'>{basis_choices(d.get('basis', ''))}</select></div></div>"
             f"<p class='small muted'>근거 자료를 새로 올리려면 <a href='{A.U('/upload')}' target='_blank'>올리기</a>, 사료 기사를 근거로 하려면 "
             f"<a href='{A.U('/exemplars/new')}' target='_blank'>사료 기준 쓰기</a>를 먼저 하세요.</p></fieldset>"
             "<fieldset class='ex'><legend>잇기(선택)</legend><div class='rowform'>"
             f"<div style='grid-column:span 2'><label>안에 있음(공간: 한 단계 위)</label><select name='within' data-levels='{E(' '.join(NODES.PLACE_LEVELS))}'>"
             f"{within_options(within)}</select></div>"
             f"<div><label>장소 유형(공간)</label><select name='type'>{options([NODES.PLACE_TYPE], d.get('type', ''), '없음')}</select></div>"
             f"<div><label>상위 유형(의례)</label><select name='broader'>{options([NODES.RITUAL], d.get('broader', ''), '없음')}</select></div>"
             f"<div><label>구성 절차로 넣을 의례</label><select name='whole'>{options([NODES.RITUAL], d.get('whole', ''), '없음')}</select></div>"
             f"<div><label>절차의 차례</label><input name='order' size=3 value='{E(d.get('order', ''))}'></div>"
             f"<div><label>사용 시기(EDTF: 1636 · 1721/1724 · 18XX)</label><input name='period' value='{E(d.get('period', ''))}'></div>"
             f"<div style='grid-column:span 2'><label>사용 시기의 근거(문헌 기록 · 현존 유물)</label><input name='period_basis' value='{E(d.get('period_basis', ''))}'></div></div></fieldset>"
             + ("<input type='hidden' name='confirm' value='1'>" if d.get("_ask") else "")
             + "<p><button type='submit' class='btn'>" + ("표제어가 달라도 만들기" if d.get("_ask") else "만들기") + "</button></p></form>")
    return A.page("노드 만들기", "".join(b))


def _basis_from_form(h, f: dict) -> tuple[dict | None, str]:
    u = (f.get("url") or "").strip()
    if u:
        rec = h._fetch(u)
        if not rec.get("opened"):
            return None, rec.get("error") or "주소가 열리지 않습니다."
        return {"kind": "aks", "rec": rec}, ""
    v = f.get("basis") or ""
    if v.startswith("input:"):
        return {"kind": "input", "id": v[6:]}, ""
    m = re.fullmatch(r"exemplar:(M1-\d{2,4}):(\d{1,2})", v)
    if m:
        return {"kind": "exemplar", "id": m.group(1), "no": int(m.group(2))}, ""
    return None, "AKS 레코드 주소, 근거 자료, 사료 기준의 사료 가운데 근거를 하나 고르세요."


def post_node_new(h, f: dict, s):
    if not admin():
        return h._send(403, A.view_message("거절", "노드 만들기는 관리자만 할 수 있습니다.", "/graph/places"))
    basis, err = _basis_from_form(h, f)
    if not basis:
        return h._send(400, view_node_new({}, err, f))
    if basis["kind"] == "aks" and not f.get("confirm"):
        from pipeline.common import norm_name
        hw = basis["rec"].get("headword", "")
        if norm_name(hw) != norm_name(f.get("name", "")):
            hw_q, nm_q = "‘" + hw + "’", "‘" + f.get("name", "") + "’"
            return h._send(200, view_node_new({}, f"주소의 표제어 {josa(hw_q, '이/가')} 이름 {josa(nm_q, '과/와')} 다릅니다. 같은 대상이면 아래 단추로 만드세요.",
                                              {**f, "_ask": True}))
    try:
        order = int(f["order"]) if (f.get("order") or "").strip().isdigit() else None
        nid, c = NODES.create(s.alias, f.get("name", ""), f.get("sub", ""), basis, f.get("hanja", ""), f.get("within", ""),
                              f.get("type", ""), f.get("broader", ""), f.get("period", ""), f.get("period_basis", ""),
                              whole=f.get("whole", ""), order=order)
    except NODES.NodeError as e:
        return h._send(400, view_node_new({}, str(e), f))
    job = h._queue_rebuild(s)
    A._req.app.changes.add(s.alias, "노드 만듦", "", NODES.summary_line(c), after=c, job=job)
    s.flash = (f"노드 {nid} {josa(c['name'], '을/를')} 만들었습니다", f"/id/{nid}")
    return h._redirect(f"/id/{nid}")


def node_extra(nid: str, n: dict) -> str:
    cs = cons()
    c = cs.get(nid)
    if not c:
        return ""
    sub = c.get("subclass", "")
    b = []
    if sub in NODES.PLACE_SUBS:
        ups = NODES.ancestors(nid, cs)
        kids = [k for k, v in cs.items() if nid in NODES.link_targets(v, NODES.WITHIN) and NODES.active(v)]
        t = NODES.place_type_of(nid, cs) if sub != NODES.PLACE_TYPE else None
        b.append("<h2>공간</h2><div class='kv'>")
        if ups:
            b.append("<div>위</div><div>" + " &gt; ".join(nlink(u) for u in reversed(ups)) + "</div>")
        if kids:
            b.append("<div>아래</div><div>" + " · ".join(nlink(k) for k in sorted(kids, key=lambda k: cs[k]['name'])) + "</div>")
        if t:
            b.append(f"<div>장소 유형</div><div>{nlink(t)}</div>")
        if sub == NODES.PLACE_TYPE:
            users = [k for k, v in cs.items() if nid in NODES.link_targets(v, "dcterms:type") and NODES.active(v)]
            b.append("<div>이 유형의 곳</div><div>" + (" · ".join(nlink(u, True) for u in users) or "없음") + "</div>")
            held = [k for k, v in cs.items() if v.get("subclass") == NODES.RITUAL and any(
                e_["target"] == nid and e_["relation"] == SCHEMA.HELD_IN and e_["source"] == k for e_ in [])]
        b.append("</div>")
        under = {nid} | set(NODES.descendants(nid, NODES.WITHIN, cs))
        exs = [m for m in store().all() if any(p.get("node") in under for p in (m.get("exemplar") or {}).get("places") or [])]
        b.append(f"<h3>여기(아래 포함)에서 있었던 일: 사료 기준 ({len(exs)})</h3>")
        b.append("<ul class='tight'>" + "".join(
            f"<li><a href='{A.U('/exemplar/' + m['id'])}'>{E(m['id'])} ‘{E(m.get('title', ''))}’</a> "
            f"{state_badge(store().state(m['id']))}</li>" for m in exs) + "</ul>" if exs else "<p class='muted small'>없음</p>")
        edges_ = edges()
        shown = sorted({e["source"] for e in edges_ if e["relation"] == "ekc:depicts" and (e["target"] in under or (t and e["target"] == t))})
        held = sorted({e["source"] for e in edges_ if e["relation"] == SCHEMA.HELD_IN and e["target"] in ({nid} | ({t} if t else set()))})
        si = A.scene_index()
        b.append(f"<h3>이곳이나 같은 유형을 보여 주는 재현 장면 ({len(shown)})</h3>"
                 + ("<p class='small'>" + " · ".join(f"<a href='{A.U('/input/' + si[x])}'>{E(si[x])}</a>" for x in shown if x in si) + "</p>"
                    if shown else "<p class='muted small'>없음</p>"))
        if held:
            b.append("<h3>이 유형에서 치르는 의례(층2)</h3><p class='small'>" + " · ".join(nlink(x) for x in held) + "</p>")
    if sub == NODES.RITUAL:
        ups = NODES.link_targets(c, NODES.BROADER)
        downs = [k for k, v in cs.items() if nid in NODES.link_targets(v, NODES.BROADER) and NODES.active(v)]
        parts = [x["to"] for x in sorted(NODES.links(c, "dcterms:hasPart"), key=lambda x: x.get("order") or 99)]
        wholes = [k for k, v in cs.items() if nid in NODES.link_targets(v, "dcterms:hasPart")]
        before = NODES.link_targets(c, NODES.NEXT)
        after = [k for k, v in cs.items() if nid in NODES.link_targets(v, NODES.NEXT) and NODES.active(v)]
        b.append("<h2>의례 나무</h2><div class='kv'>"
                 f"<div>상위 유형</div><div>{' · '.join(nlink(x) for x in ups) or '없음'}</div>"
                 f"<div>하위 유형</div><div>{' · '.join(nlink(x) for x in downs) or '없음'}</div>"
                 f"<div>구성 절차</div><div>{' → '.join(nlink(x) for x in parts) or '없음'}</div>"
                 f"<div>이것을 절차로 가진 의례</div><div>{' · '.join(nlink(x) for x in wholes) or '없음'}</div>"
                 + (f"<div>앞 절차</div><div>{' · '.join(nlink(x) for x in before)}</div>" if before else "")
                 + (f"<div>다음 절차</div><div>{' · '.join(nlink(x) for x in after)}</div>" if after else "")
                 + "</div>")
    if sub in NODES.EVENT_SUBS or sub in NODES.RECORD_SUBS:
        rows = []
        if sub in NODES.EVENT_SUBS:
            tys = NODES.link_targets(c, "dcterms:type")
            recs = [k for k, v in cs.items() if nid in NODES.link_targets(v, NODES.DOCUMENTS) and NODES.active(v)]
            rows.append(f"<div>의례 유형</div><div>{' · '.join(nlink(x) for x in tys) or '없음'}</div>")
            rows.append(f"<div>기록</div><div>{' · '.join(nlink(x) for x in recs) or '없음'}</div>")
            if sub == "행사":
                rows.append(f"<div>열린 곳</div><div>{' · '.join(nlink(x) for x in NODES.link_targets(c, NODES.HELD_AT)) or '없음'}</div>")
        else:
            rows.append(f"<div>기록한 일</div><div>{' · '.join(nlink(x) for x in NODES.link_targets(c, NODES.DOCUMENTS)) or '없음'}</div>")
        b.append("<h2>이어진 것</h2><div class='kv'>" + "".join(rows) + "</div>")
    if not A.is_media(sub) and sub not in ("모범 예시",):
        when = "때" if sub in NODES.EVENT_SUBS else "만든 때" if sub in NODES.RECORD_SUBS else "사용 시기"
        hint = "근거" if when != "사용 시기" else "근거(문헌 기록인지 현존 유물인지도 함께)"
        b.append(f"<h2>{when}</h2><p>" + (E(c.get("period", "")) or "<span class='muted'>적지 않음</span>")
                 + (f" <span class='small muted'>근거: {E(c.get('period_basis', ''))}</span>" if c.get("period_basis") else "") + "</p>")
        if admin():
            b.append(f"<form method='post' action='{A.U(f'/id/{nid}/period')}' class='rowform'>{A.csrf_field()}"
                     f"<div><label>{when}(EDTF: 1636 · 1721/1724, 비우면 지움)</label><input name='period' value='{E(c.get('period', ''))}'></div>"
                     f"<div style='grid-column:span 2'><label>{hint}</label><input name='basis' value='{E(c.get('period_basis', ''))}'></div>"
                     "<div><button type='submit' class='btn ghost'>저장</button></div></form>")
    links_here = NODES.PLACE_SUBS + [NODES.RITUAL] + NODES.EVENT_SUBS + NODES.RECORD_SUBS + NODES.CLOTHING_SUBS
    if admin() and sub in links_here:
        rels = ([NODES.WITHIN, "dcterms:type"] if sub in NODES.PLACE_LEVELS else
                [NODES.BROADER, "dcterms:hasPart", NODES.NEXT] if sub == NODES.RITUAL else
                ["dcterms:type"] + ([NODES.HELD_AT] if sub == "행사" else []) if sub in NODES.EVENT_SUBS else
                [NODES.DOCUMENTS] if sub in NODES.RECORD_SUBS else
                [NODES.WORN_IN] if sub in NODES.CLOTHING_SUBS else [])
        rank = NODES.LEVEL_RANK.get(sub, -1)
        if sub in NODES.PLACE_LEVELS and rank == 0:
            rels = [r for r in rels if r != NODES.WITHIN]
        if rels:
            subs_for = {NODES.WITHIN: NODES.PLACE_LEVELS[rank - 1:rank] if rank > 0 else [],
                        "dcterms:type": [NODES.RITUAL] if sub in NODES.EVENT_SUBS else [NODES.PLACE_TYPE],
                        NODES.BROADER: [NODES.RITUAL], "dcterms:hasPart": [NODES.RITUAL], NODES.NEXT: [NODES.RITUAL],
                        NODES.DOCUMENTS: ["사건", NODES.RITUAL] if sub == "문헌" else ["사건"], NODES.HELD_AT: NODES.PLACE_LEVELS,
                        NODES.WORN_IN: [NODES.RITUAL]}
            below = {r: {nid} | (set(NODES.descendants(nid, r, cs)) if r in (NODES.WITHIN, NODES.BROADER) else set())
                     for r in rels if r != "dcterms:type"}
            cur = "".join(f"<li>{E(NODES.LINK_RELS[x['rel']])} {nlink(x['to'])} <span class='small muted'>{E(x.get('검증', ''))} · {E(x.get('by', ''))}</span> "
                          f"<form method='post' action='{A.U(f'/id/{nid}/link')}' class='inline'>{A.csrf_field()}"
                          f"<input type='hidden' name='rel' value='{E(x['rel'])}'><input type='hidden' name='to' value='{E(x['to'])}'>"
                          "<button type='submit' name='remove' value='1' class='quiet'>떼기</button></form></li>"
                          for x in c.get("links") or [] if x["rel"] in rels)
            forms = "".join(f"<form method='post' action='{A.U(f'/id/{nid}/link')}' class='rowform'>{A.csrf_field()}"
                            f"<input type='hidden' name='rel' value='{E(r)}'><div style='grid-column:span 2'><label>{E(NODES.LINK_RELS[r])}</label>"
                            f"<select name='to'>{options(subs_for[r], '', '고르기…', exclude=below.get(r, frozenset()))}</select></div>"
                            + ("<div><label>차례</label><input name='order' size=3></div>" if r == "dcterms:hasPart" else "")
                            + "<div><button type='submit' class='btn ghost'>잇기</button></div></form>" for r in rels)
            what = "나무 고치기" if sub in NODES.PLACE_SUBS or sub == NODES.RITUAL else "잇기 고치기"
            b.append(f"<details class='fold'><summary>{what}(관리자)</summary><ul class='tight'>{cur}</ul>{forms}"
                     "<p class='small muted'>사람이 고친 관계는 검증이 ‘인간 확인’이 됩니다. LLM 초안이 맞으면 떼었다가 다시 이어 ‘인간 확인’으로 바꿀 수 있습니다.</p></details>")
    return "".join(b)


def post_node_period(h, nid: str, f: dict, s):
    if not admin():
        return h._send(403, A.view_message("거절", "관리자만 고칠 수 있습니다.", f"/id/{nid}"))
    try:
        b4, af = NODES.set_period(nid, f.get("period", ""), f.get("basis", ""), s.alias)
    except NODES.NodeError as e:
        return h._send(400, A.view_message("저장하지 않음", str(e), f"/id/{nid}"))
    job = h._queue_rebuild(s)
    A._req.app.changes.add(s.alias, "사용 시기", "", f"{nid} {af['name']}: {af.get('period', '지움')}", before=b4, after=af, job=job)
    s.flash = ("사용 시기를 저장했습니다", None)
    return h._redirect(f"/id/{nid}")


def post_node_link(h, nid: str, f: dict, s):
    if not admin():
        return h._send(403, A.view_message("거절", "관리자만 고칠 수 있습니다.", f"/id/{nid}"))
    try:
        order = int(f["order"]) if (f.get("order") or "").strip().isdigit() else None
        b4, af = NODES.edit_links(nid, f.get("rel", ""), f.get("to", ""), s.alias, remove=f.get("remove") == "1", order=order)
    except NODES.NodeError as e:
        return h._send(400, A.view_message("저장하지 않음", str(e), f"/id/{nid}"))
    job = h._queue_rebuild(s)
    tree = (cons().get(nid) or {}).get("subclass") in NODES.PLACE_SUBS + [NODES.RITUAL]
    A._req.app.changes.add(s.alias, "나무 고침" if tree else "잇기 고침", "", f"{nid} {f.get('rel')} {f.get('to')}" + (" 뗌" if f.get("remove") == "1" else ""),
                           before=b4, after=af, job=job)
    s.flash = ("고쳤습니다. 그래프를 다시 만듭니다.", None)
    return h._redirect(f"/id/{nid}")


def proposal_basis_box(nid: str, name: str) -> str:
    q = urllib.parse.quote(name)
    links = (f"<a href='{A.U('/review/evidence/' + nid)}?promote=1'>사전 항목 찾아 붙이기</a> · "
             f"<a href='{A.U('/upload')}?kind=E4&element={q}' target='_blank'>근거 자료 올리기(글)</a> · "
             f"<a href='{A.U('/upload')}?kind=E1&element={q}' target='_blank'>그림 올리기</a> · "
             f"<a href='{A.U('/exemplars/new')}' target='_blank'>사료 기준 쓰기(사료 기사)</a>")
    if not admin():
        return ("<div class='act'><h3>③ 근거를 골라 정식 노드로 올리기</h3><p class='small'>근거 자료나 사료 기준의 사료 기사를 골라 정식 노드로 올립니다. "
                f"관리자만 할 수 있습니다. 근거 더하기: {links}</p></div>")
    return (f"<form method='post' action='{A.U('/proposals/' + nid + '/promote')}' class='act'>{A.csrf_field()}"
            "<h3>③ 근거를 골라 정식 노드로 올리기</h3><p class='small'>사전에 항목이 없으면, 이 대상이 실제로 있다는 근거(근거 자료나 사료 기준의 사료 기사)를 "
            "하나 골라 정식으로 올립니다. 근거 없이는 정식이 될 수 없습니다. 근거가 아직 없으면 먼저 더하고(" + links + "), 이 화면을 새로 고치세요."
            "</p>"
            f"<p><select name='basis' required>{basis_choices()}</select></p><button type='submit' class='btn'>정식 노드로 올리기</button></form>")


def post_promote(h, nid: str, f: dict, s):
    if not admin():
        return h._send(403, A.view_message("거절", "근거를 골라 정식 노드로 올리기는 관리자만 할 수 있습니다.", f"/proposals/{nid}"))
    why = A.registry_blocked()
    if why:
        return h._send(409, A.view_message("처리하지 않음", why, f"/proposals/{nid}"))
    basis, err = _basis_from_form(h, {"basis": f.get("basis", "")})
    if not basis:
        return h._send(400, A.view_message("처리하지 않음", err, f"/proposals/{nid}"))
    try:
        b4, af = NODES.promote_with_basis(nid, s.alias, basis)
    except (NODES.NodeError, A.accept.AcceptError) as e:
        return h._send(400, A.view_message("처리하지 않음", str(e), f"/proposals/{nid}"))
    job = A._req.app.jobs.submit(f"{nid} 제안 처리 뒤 그래프 다시 만들기", [["stage", "5"]], s.alias, [], None, True, True)
    A._req.app.changes.add(s.alias, "제안 정식으로", "", f"노드 {af['name']}({nid}): {af['status_note']}", before=b4, after=af, job=job)
    s.flash = (f"‘{af['name']}’{A.particle(af['name'], '을/를')} 근거를 골라 정식 노드로 올렸습니다", f"/job/{job}")
    return h._redirect("/proposals")


def home_todo() -> str:
    st = store()
    states = st.states()
    wait = [m for m in st.all() if states.get(m["id"], X.WAIT) == X.WAIT]
    if not wait:
        return ""
    return (f"<li>사료 기준 <b>승인 대기 {len(wait)}</b> · <a href='{A.U('/review/approve')}'>이어서 승인</a>"
            + (" <span class='small muted'>(승인은 승인자만)</span>" if not approver() else "") + "</li>")


NOTHING = object()


def get(h, path: str):
    return None if _get(h, path) is NOTHING else True


def post(h, path: str, f: dict, s):
    return None if _post(h, path, f, s) is NOTHING else True


def _get(h, path: str):
    qs = A._req.query
    if path == "/exemplars":
        return h._send(200, view_list())
    if path == "/exemplars/new":
        if not admin():
            return h._send(200, A.view_message("관리자만", "사료 기준은 관리자만 쓸 수 있습니다. 관리자에게 부탁하세요.", "/exemplars"))
        return h._send(200, form(None))
    m = re.fullmatch(r"/exemplar/(M1-\d{2,4})", path)
    if m:
        r = view_one(m.group(1))
        return h._send(200, r) if r else h._notfound()
    m = re.fullmatch(r"/exemplar/(M1-\d{2,4})/v/(\d{1,4})", path)
    if m:
        r = view_one(m.group(1), int(m.group(2)))
        return h._send(200, r) if r else h._notfound()
    m = re.fullmatch(r"/exemplar/(M1-\d{2,4})/delete", path)
    if m:
        r = view_delete(m.group(1))
        return h._send(200, r) if r else h._notfound()
    m = re.fullmatch(r"/exemplar/(M1-\d{2,4})/edit", path)
    if m:
        ex = store().get(m.group(1))
        if not ex:
            return h._notfound()
        if not (admin() or approver()):
            return h._send(200, A.view_message("관리자 · 승인자만", "사료 기준은 관리자와 승인자만 고칠 수 있습니다.", "/exemplar/" + ex["id"]))
        return h._send(200, form(ex))
    if path == "/review/approve":
        return h._send(200, view_approve(qs))
    if path == "/review/scenes":
        return h._send(200, view_scene_approve(qs))
    m = re.fullmatch(r"/scene/([A-Za-z0-9-]+)/decide", path)
    if m:
        return h._redirect(f"/review/scenes?s={m.group(1)}")
    m = re.fullmatch(r"/input/([A-Za-z0-9-]+)/compare/(M1-\d{2,4})", path)
    if m:
        r = view_compare(m.group(1), m.group(2))
        return h._send(200, r) if r else h._notfound()
    if path == "/graph/places":
        return h._send(200, view_places())
    if path == "/graph/rituals":
        return h._send(200, view_rituals())
    if path == "/nodes/new":
        return h._send(200, view_node_new(qs))
    m = re.fullmatch(r"/input/([A-Za-z0-9-]+)/(reenacts|scene-extra)|/exemplar/(M1-\d{2,4})/decide|/id/([A-Z]\d{2,})/(period|link)", path)
    if m:
        return h._redirect(f"/input/{m.group(1)}" if m.group(1) else (f"/review/approve?x={m.group(3)}" if m.group(3) else f"/id/{m.group(4)}"))
    m = re.fullmatch(r"/input/([A-Za-z0-9-]+)/compare/(M1-\d{2,4})/judge", path)
    if m:
        return h._redirect(f"/input/{m.group(1)}/compare/{m.group(2)}")
    m = re.fullmatch(r"/id/(V\d{2,})", path)
    if m:
        xid = next((x["id"] for x in store().all() if x.get("node_id") == m.group(1)), None)
        if xid:
            return h._redirect("/exemplar/" + xid)
    return NOTHING


def _post(h, path: str, f: dict, s):
    if path == "/exemplars/new":
        return post_save(h, None, f, s)
    m = re.fullmatch(r"/exemplar/(M1-\d{2,4})/edit", path)
    if m:
        return post_save(h, m.group(1), f, s)
    m = re.fullmatch(r"/exemplar/(M1-\d{2,4})/decide", path)
    if m:
        return post_decide(h, m.group(1), f, s)
    m = re.fullmatch(r"/scene/([A-Za-z0-9-]+)/decide", path)
    if m:
        return post_scene_decide(h, m.group(1), f, s)
    m = re.fullmatch(r"/exemplar/(M1-\d{2,4})/delete", path)
    if m:
        return post_delete(h, m.group(1), f, s)
    m = re.fullmatch(r"/input/([A-Za-z0-9-]+)/reenacts", path)
    if m:
        return post_reenacts(h, m.group(1), f, s)
    m = re.fullmatch(r"/input/([A-Za-z0-9-]+)/scene-extra", path)
    if m:
        return post_scene_extra(h, m.group(1), f, s)
    m = re.fullmatch(r"/input/([A-Za-z0-9-]+)/compare/(M1-\d{2,4})/judge", path)
    if m:
        return post_compare(h, m.group(1), m.group(2), f, s)
    if path == "/nodes/new":
        return post_node_new(h, f, s)
    m = re.fullmatch(r"/id/([A-Z]\d{2,})/(period|link)", path)
    if m:
        return (post_node_period if m.group(2) == "period" else post_node_link)(h, m.group(1), f, s)
    m = re.fullmatch(r"/proposals/([A-Za-z0-9-]+)/promote", path)
    if m:
        return post_promote(h, m.group(1), f, s)
    return NOTHING


__all__ = ["get", "post", "input_section", "item_exemplar_pane", "period_line", "linked_exemplars", "node_extra",
           "proposal_basis_box", "home_todo", "json"]
