"""검수에서 맞는 노드로 바꾸기(v0.6.0, B-0020 · D-0004의 4, 개발/v0.6.0-계획.md 3절).

LLM이 고른 노드가 틀렸고 맞는 노드를 알 때, 등록부에서 그 노드를 골라 바꾼다. 종류는 가리지 않는다(역할 신랑 대신 신분 왕).
- 그 장면의 그 항목 하나만 바뀐다. 다른 장면의 같은 노드는 그대로다(노드 단위의 합치기와 다름).
- 옛 항목의 판정은 요소가 틀림(정체 확인이면 다른 대상)이 되고 판정 기록에 to(고른 노드)가 남는다(pipeline/reviews.py).
  그 장면에 새 항목(씬 depicts 고른 노드, 검증 인간 수정, 판정 빈칸)이 생긴다. 화면은 곧바로, 그래프 파일은 판정 반영 작업이 넣는다.
- 되돌리기는 옛 항목의 판정을 지우거나 고치는 것이다. 바꾼 새 항목을 또 바꾸면 옛 항목의 바꾸기를 고친다.
- 누가: 로그인한 누구나(판정과 같음). 맞는 노드가 없으면 관리자가 노드 만들기로 만든 뒤 고른다.

app.py의 도우미를 함수 안에서만 부른다(exemplar_ui와 같은 까닭).
"""
from __future__ import annotations

import re
import urllib.parse

from pipeline import reviews
from pipeline import schema as SCHEMA
from pipeline.common import josa, norm_name

from . import app as A

LIMIT = 120


def E(x) -> str:
    return A.E(str(x if x is not None else ""))


def choosable(c: dict | None) -> bool:
    """맞는 노드로 고를 수 있는가: 살아 있고, 씬이 묘사할 수 있고 판정하는 종류(매체 · 사료 기준 · 미분류가 아님)."""
    if not c or c.get("status") == "그만 씀":
        return False
    sub = c.get("subclass", "")
    return (sub in SCHEMA.depicts_targets() and reviews.judged_kind(sub) is not None and sub not in ("미분류", "모범 예시")
            and SCHEMA.relation_allowed(reviews.DEPICTS, "scene", sub))


def search(q: str, sub: str, exclude: str) -> list[dict]:
    """q가 있으면 이름 · 다른 이름 · 한자에 q가 든 노드(종류를 가리지 않음), 없으면 같은 종류 모두."""
    cs = A.cons_now()
    key = norm_name(q or "")
    out = []
    for c in cs.values():
        if c.get("id") == exclude or not choosable(c):
            continue
        if key:
            hay = [c.get("name", ""), c.get("hanja", ""), *(c.get("aliases") or [])]
            if not any(key in norm_name(h) for h in hay if h):
                continue
        elif c.get("subclass") != sub:
            continue
        out.append(c)
    out.sort(key=lambda c: (norm_name(c.get("name", "")) != key, c.get("status") != "정식",
                            SCHEMA.display_name(c.get("subclass", "")), c.get("name", "")))
    return out


def kind_value(kind: str | None) -> str:
    return reviews.WRONG if kind == "판정" else "차이"


def _item_of(c: dict, items: list[dict], target: str) -> int | None:
    return next((i for i, x in enumerate(items, 1) if x["target"] == target), None)


def item_note(iid: str, e: dict, c: dict, items: list[dict]) -> str:
    """검수 항목 화면 위쪽의 알림: 이 항목을 바꿨다 · 이 항목은 바꿔 고른 것이다."""
    st = A.review_state()
    if st is None:
        return ""
    out = []
    cur = st.judgment(A.review_key(iid, e))
    if cur and cur.get("to"):
        k2 = _item_of(c, items, cur["to"])
        nm = (c["nodes"].get(cur["to"]) or {}).get("name") or A.cons_name(cur["to"]) or cur["to"]
        out.append(f"<p class='note'>이 항목은 <b>맞는 노드 「{E(nm)}」{E(A.particle(nm, '으로/로'))} 바꿨다</b>"
                   f"<span class='small muted'>({E(cur.get('by', ''))} · {E(cur.get('t', '')[5:16].replace('T', ' '))})</span>. "
                   + (f"새 항목: <a href='{A.U(f'/input/{iid}/item/{k2}')}'>항목 {k2}</a>. " if k2 else "")
                   + "되돌리려면 이 항목의 판정을 지우거나 다른 값으로 고친다.</p>")
    if reviews.is_replaced(e):
        ev = st.replaced_by(iid, e["source"], e["target"])
        if ev:
            k0 = _item_of(c, items, ev["target"])
            nm = (c["nodes"].get(ev["target"]) or {}).get("name") or A.cons_name(ev["target"]) or ev["target"]
            out.append(f"<p class='note'>사람이 <b>「{E(nm)}」</b>"
                       + (f"(<a href='{A.U(f'/input/{iid}/item/{k0}')}'>항목 {k0}</a>)" if k0 else "")
                       + f" 대신 맞는 노드로 고른 항목이다<span class='small muted'>({E(ev.get('by', ''))} · "
                       f"{E(ev.get('t', '')[5:16].replace('T', ' '))})</span>. 아래 근거와 비교해 판정한다.</p>")
    return "".join(out)


def item_fold(iid: str, k: int, e: dict, t: dict, kind: str | None) -> str:
    """검수 항목 화면의 '맞는 노드로 바꾸기' 칸(찾기 화면으로 가는 폼)."""
    if not kind:
        return ""
    sub = SCHEMA.display_name(t.get("subclass", ""))
    st = A.review_state()
    orig = st.replaced_by(iid, e["source"], e["target"]) if st is not None and reviews.is_replaced(e) else None
    seen = st.last_n(A.review_key(iid, {**e, "target": orig["target"]} if orig else e)) if st is not None else 0
    return ("<details class='fold' id='replace'><summary>맞는 노드로 바꾸기: LLM이 고른 노드가 틀렸고 맞는 노드를 알 때</summary>"
            "<p class='small'>등록부에서 맞는 노드를 찾아 고른다. 종류는 가리지 않는다(예: 역할 「신랑」 대신 신분 「왕」). "
            "이 장면의 이 항목 하나만 바뀌고, 다른 장면은 그대로다. 이 항목은 '" + E(reviews.label(kind, kind_value(kind)))
            + "'" + E(A.particle(reviews.label(kind, kind_value(kind)), '으로/로')) + " 남고, 고른 노드로 가는 새 항목(검증 인간 수정)이 생긴다. "
            "새 항목은 이어서 판정한다.</p>"
            f"<form method='get' action='{A.U(f'/input/{iid}/item/{k}/replace')}' class='rowform' data-memo-key='{E(iid)}/{k}'>"
            f"<div style='grid-column:span 2'><label>노드 이름으로 찾기(비우면 같은 종류 「{E(sub)}」{E(A.particle(sub, '을/를'))} 모두 보인다)</label>"
            f"<input name='q' maxlength='40'><input type='hidden' name='seen' value='{seen}'></div>"
            "<div><button type='submit' class='btn ghost'>찾기</button></div></form></details>")


def view_replace(iid: str, k: int, q: str, seen: str = "") -> bytes | None:
    """seen: 검수 항목 화면을 연 때의 판정 사건 번호(그 뒤에 남이 판정했으면 저장할 때 멈춘다). 없으면 지금 것."""
    c = A.load_cut(iid)
    if c is None or not c["nodes"] or not A.is_current(c):
        return None
    items = A.depicts_items(c)
    if not 1 <= k <= len(items):
        return None
    e = items[k - 1]
    t = c["nodes"].get(e["target"], {})
    kind = reviews.judged_kind(t.get("subclass", ""))
    name, subn = t.get("name", e["target"]), A.sub_name(t.get("subclass", ""))
    back = f"/input/{iid}/item/{k}"
    b = [(f"<p class='small'><a href='{A.U('/review')}'>검수</a> › <a href='{A.U('/input/' + iid)}'>{E(iid)}</a> › "
          f"<a href='{A.U(back)}'>항목 {k}</a> › 맞는 노드로 바꾸기</p>"),
         f"<h1>항목 {k} 「{E(name)}」({E(subn)}){E(A.particle(subn, '을/를'))} 맞는 노드로 바꾸기</h1>"]
    if not kind:
        b.append(f"<p class='err'>{E(josa(subn, '은/는'))} 판정하지 않는 종류라 바꾸지 않는다.</p>")
        return A.page("맞는 노드로 바꾸기", "".join(b))
    st = A.review_state()
    orig = st.replaced_by(iid, e["source"], e["target"]) if st is not None and reviews.is_replaced(e) else None
    key = A.review_key(iid, {**e, "target": orig["target"]} if orig else e)
    if orig:  # 판정 값의 이름은 처음 항목의 종류로(정체 확인이면 다른 대상)
        kind = reviews.judged_kind((c["nodes"].get(orig["target"]) or A.cons_now().get(orig["target"]) or {}).get("subclass", "")) or kind
    cur = st.judgment(key) if st is not None else None
    if cur:  # 지금 판정(바꾸기 화면에서도 보이게). 바꿔 고른 항목이면 다시 바꿀 때 고치는 처음 항목의 판정
        whose = f"「{E(A.cons_name(orig['target']) or orig['target'])}」 항목의 지금 판정" if orig else "지금 판정"
        b.append(f"<p class='small'>{whose}: <b>{E(reviews.label(kind, cur['value']))}</b> "
                 f"<span class='muted'>{E(cur.get('by', ''))} · {E(cur.get('t', '')[5:16].replace('T', ' '))}</span>"
                 + (f" · 맞는 노드 {E(A.cons_name(cur['to']) or cur['to'])}" if cur.get("to") else "") + "</p>")
    imgs = {im["id"]: im for im in c["reg"].get("images", [])}
    shown = [imgs[x] for x in filter(None, (e.get("근거_이미지") or "").split(";")) if x in imgs] or list(imgs.values())
    if shown or e.get("관찰"):  # 고르는 동안 장면을 다시 보게(작게. 누르면 크게 열린다)
        b.append("<div class='imgs'>" + "".join(
            f"<figure><a href='{A.img_url(iid, im['file'])}' target='_blank'><img src='{A.img_url(iid, im['file'])}' loading='lazy'></a>"
            f"<figcaption>{E(im['id'].split('-')[-1])} · {E(im.get('timecode', ''))}</figcaption></figure>" for im in shown[:6]) + "</div>"
            + (f"<p class='small'><span class='muted'>{'사람이 적은 정보' if e.get('검증') == '입력 메타' else 'LLM이 본 것'}:</span> "
               f"{E(e['관찰'])}</p>" if e.get("관찰") else ""))
    lab = reviews.label(kind, kind_value(kind))
    if orig:
        on = A.cons_name(orig["target"]) or orig["target"]
        b.append(f"<p class='note'>이 항목은 사람이 「{E(on)}」 대신 고른 것이다. 여기서 다시 바꾸면 이 항목은 없어지고 「{E(on)}」 항목의 바꾸기가 "
                 "고른 노드로 바뀐다(사람이 만든 틀린 항목이 쌓이지 않게). 처음 노드로 되돌리려면 그 항목의 판정을 지운다.</p>")
        second = (f"<li>「{E(on)}」 항목은 <b>{E(lab)}</b>{E(A.particle(lab, '으로/로'))} 그대로 남고, 이 항목 대신 고른 노드로 가는 새 항목이 생긴다. "
                  "새 항목의 검증은 인간 수정이고 판정은 비어 있어 이어서 판정한다.</li>")
    else:
        second = (f"<li>이 항목은 <b>{E(lab)}</b>{E(A.particle(lab, '으로/로'))} 남고(지우지 않음), 고른 노드로 가는 새 항목이 생긴다. "
                  "새 항목의 검증은 인간 수정이고 판정은 비어 있어 이어서 판정한다.</li>")
    b.append("<ul class='small'><li>이 장면의 이 항목 하나만 바뀐다. 다른 장면의 「" + E(name) + "」" + E(A.particle(name, "은/는")) + " 그대로다.</li>"
             + second +
             "<li>관찰 · 가리킨 프레임 · 색 · 입은 사람은 이 항목의 것을 옮긴다. 고른 노드가 이 장면에 이미 있으면 새 항목은 생기지 않는다.</li>"
             f"<li>맞는 노드가 없으면 관리자가 <a href='{A.U('/nodes/new')}?sub={E(urllib.parse.quote(t.get('subclass', '')))}' target='_blank'>"
             "노드 만들기</a>로 근거와 함께 만든 뒤 여기서 고른다(새 창, 돌아와 새로 고침).</li></ul>")
    seen_n = seen if seen.isdigit() else str(st.last_n(key) if st else 0)
    b.append(f"<form method='get' action='{A.U(back + '/replace')}' class='rowform' data-memo-key='{E(iid)}/{k}'>"
             f"<div style='grid-column:span 2'><label>노드 이름으로 찾기(종류를 가리지 않음. 비우면 같은 종류 「{E(subn)}」)</label>"
             f"<input name='q' value='{E(q)}' maxlength='40' autofocus><input type='hidden' name='seen' value='{E(seen_n)}'></div>"
             "<div><button type='submit' class='btn ghost'>찾기</button></div></form>")
    found = search(q, t.get("subclass", ""), e["target"])
    here = {x["target"]: i for i, x in enumerate(items, 1)}
    rows = []
    for x in found[:LIMIT]:
        dup = here.get(x["id"])
        badge = A.status_badge_node({"상태": x.get("status", "")})
        rows.append(f"<li><label><input type='radio' name='to' value='{E(x['id'])}' required> <b>{E(x.get('name', ''))}</b>"
                    + (f" {E(x['hanja'])}" if x.get("hanja") else "")
                    + f" <span class='muted small'>{E(SCHEMA.display_name(x.get('subclass', '')))} · {E(x['id'])}</span>{badge}"
                    + (f" <span class='badge'>이 장면에 이미 있음(항목 {dup})</span>" if dup else "") + "</label></li>")
    head = (f"「{E(q)}」{E(A.particle(q, '이/가'))} 든 노드 {len(found)}개" if q else f"같은 종류 「{E(subn)}」의 노드 {len(found)}개")
    more = f" (앞의 {LIMIT}개만 보인다. 이름으로 좁힌다)" if len(found) > LIMIT else ""
    if not found:
        b.append(f"<p class='muted'>{head}. 다른 이름으로 찾거나, 없으면 노드 만들기로 만든다.</p>")
        return A.page("맞는 노드로 바꾸기", "".join(b))
    b.append(f"<form method='post' action='{A.U(back + '/replace')}'>{A.csrf_field()}"
             f"<input type='hidden' name='source' value='{E(e['source'])}'><input type='hidden' name='relation' value='{E(e['relation'])}'>"
             f"<input type='hidden' name='target' value='{E(e['target'])}'>"
             f"<input type='hidden' name='seen' value='{E(seen_n)}'>"
             f"<h2>{head}{more}</h2><ul class='tight pick'>{''.join(rows)}</ul>"
             f"<p><label>메모(비우면 '맞는 노드: 이름(id)'). 왜 그 노드인지 적어 두면 좋다</label>"
             f"<textarea name='memo' maxlength='{reviews.MEMO_MAX}' data-memo-key='{E(iid)}/{k}'></textarea>"
             "<span class='muted small'>검수 항목 화면에서 적던 메모는 여기로 옮겨 온다.</span></p>"
             "<p class='btns'><button type='submit' class='btn'>이 노드로 바꾸기</button> "
             f"<a class='btn ghost' href='{A.U(back)}'>바꾸지 않고 돌아가기</a></p></form>")
    return A.page("맞는 노드로 바꾸기", "".join(b))


def post_replace(h, iid: str, k: int, f: dict, s):
    app = A._req.app
    c = A.load_cut(iid)
    if c is None or not c["nodes"] or not A.is_current(c):
        return h._notfound()
    items = A.depicts_items(c)
    tgt = f.get("target", "")
    k = next((i for i, x in enumerate(items, 1) if x["target"] == tgt), 0)
    if not k:
        return h._send(409, A.view_message("저장하지 않음", "이 검수 항목이 지금 그래프에 없다(다시 분석해 바뀌었을 수 있다). "
                                           "자료 화면에서 다시 연다.", f"/input/{iid}"))
    e, back = items[k - 1], f"/input/{iid}/item/{k}"
    if f.get("source", e["source"]) != e["source"] or f.get("relation", e["relation"]) != e["relation"]:
        return h._send(409, A.view_message("저장하지 않음", "화면이 오래됐다. 새로 고친 뒤 다시 한다.", back))
    st = A.review_state()
    orig = st.replaced_by(iid, e["source"], tgt) if reviews.is_replaced(e) else None
    old = orig["target"] if orig else tgt   # 바꾼 새 항목을 또 바꾸면 처음 항목의 바꾸기를 고친다
    t_old = c["nodes"].get(old) or A.cons_now().get(old) or {}
    kind = reviews.judged_kind(t_old.get("subclass", ""))
    if kind is None:
        return h._send(400, A.view_message("저장하지 않음", "이 종류는 판정하지 않아 바꾸지 않는다.", back))
    to = (f.get("to") or "").strip()
    cand = A.cons_now().get(to)
    if not re.fullmatch(r"[A-Z]\d{2,}", to) or not choosable(cand):
        return h._send(400, A.view_message("저장하지 않음", "고를 수 있는 노드가 아니다(살아 있는, 판정하는 종류의 노드를 고른다).",
                                           back + "/replace"))
    if to == tgt:
        return h._send(400, A.view_message("저장하지 않음", "지금 노드와 같다. 다른 노드를 고른다.", back + "/replace"))
    if to == old:
        return h._send(400, A.view_message("저장하지 않음", f"처음 노드 {josa('「' + t_old.get('name', old) + '」', '으로/로')} 되돌리려면 그 항목의 판정을 지운다.",
                                           f"/input/{iid}/item/{_item_of(c, items, old) or k}"))
    # 같은 장면에서 이 새 항목(tgt)을 낳은 바꾸기가 여럿이면(두 항목을 같은 노드로 바꿈) 모두 고친다
    others = [ev for ev in st.replacements(iid) if orig and ev["source"] == e["source"] and ev["to"] == tgt and ev["target"] != old]
    if any(ev["target"] == to for ev in others):
        return h._send(400, A.view_message("저장하지 않음", f"「{cand.get('name', to) if cand else to}」 항목을 이 노드로 바꾼 것이 있다. "
                                           "처음 노드로 되돌리려면 그 항목의 판정을 지운다.", back))
    key = (iid, e["source"], e["relation"], old)
    hist = st.judges.get(key, [])
    seen = f.get("seen", "")
    if seen.isdigit() and hist and int(hist[-1].get("n") or 0) != int(seen) and hist[-1].get("by") != s.alias:
        other = hist[-1]
        return h._send(409, A.view_message(
            "저장하지 않음: 그사이 다른 사람이 판정했다",
            f"화면을 연 뒤 {josa(other.get('by', ''), '이/가')} 이 항목을 판정했다"
            f"({reviews.label(kind, other.get('value', '')) or '판정 지움'}). 덮지 않고 멈췄다. 항목을 다시 열어 보고 다시 바꾼다.", back))
    to_name = cand.get("name", to)
    memo = (f.get("memo") or "").strip() or f"맞는 노드: {to_name}({to})"
    before = st.judgment(key)
    if before and before.get("to") == to and before.get("value") == kind_value(kind):
        s.flash = ("이미 그 노드로 바꿨다(다시 저장하지 않음)", None)
        return h._redirect(back)
    try:
        row = app.reviews.judge(s.alias, iid, e["source"], e["relation"], old, kind_value(kind), memo, to=to)
        for ev in others:
            ok_ = reviews.judged_kind((A.cons_now().get(ev["target"]) or {}).get("subclass", ""))
            r2 = app.reviews.judge(s.alias, iid, e["source"], e["relation"], ev["target"], kind_value(ok_), memo, to=to)
            app.changes.add(s.alias, "판정", iid, f"{e['source']} → {A.cons_name(ev['target'])}({ev['target']}): 맞는 노드로 바꿈 → "
                            f"{to_name}({to})(같은 새 항목을 함께 고침)", before=ev, after=r2)
    except reviews.ReviewError as er:
        return h._send(er.code, A.view_message("저장하지 않음", er.msg, back))
    old_name = t_old.get("name", old)
    app.changes.add(s.alias, "판정", iid, f"{e['source']} → {old_name}({old}): 맞는 노드로 바꿈 → {to_name}({to})"
                    + (f" · 메모 {memo[:80]}" if f.get("memo") else ""), before=before, after=row)
    if not app.claims.who(iid) and app.claims.set(s.alias, iid, True):
        app.changes.add(s.alias, "검수 맡음", iid, "판정을 시작해 맡은 것으로 함")
    n = h._queue_rebuild(s)
    h._note(f"판정(바꾸기): {s.alias} {iid} {old} -> {to}")
    c2 = A.load_cut(iid)
    it2 = A.depicts_items(c2) if c2 else items
    k2 = _item_of(c2 or c, it2, to)
    was_there = any(x["target"] == to for x in items)
    msg = (f"「{old_name}」 대신 맞는 노드 「{to_name}」{A.particle(to_name, '으로/로')} 바꿨다"
           + (" · 고른 노드가 이 장면에 이미 있어 새 항목은 생기지 않았다. 그 항목을 판정한다" if was_there else " · 새 항목을 판정한다")
           + f" · {josa(f'작업 {n}', '이/가')} 그래프 파일에 넣는다")
    s.flash = (msg, f"/job/{n}")
    return h._redirect(f"/input/{iid}/item/{k2}" if k2 else back)


def get(h, path: str):
    """이 모듈의 주소면 답하고 True, 아니면 None(app.py가 이어서 찾는다)."""
    m = re.fullmatch(r"/input/([A-Za-z0-9-]+)/item/(\d{1,5})/replace", path)
    if not m:
        return None
    r = view_replace(m.group(1), int(m.group(2)), (A._req.query.get("q") or "").strip()[:40], A._req.query.get("seen") or "")
    h._send(200, r) if r else h._notfound()
    return True


def post(h, path: str, f: dict, s):
    m = re.fullmatch(r"/input/([A-Za-z0-9-]+)/item/(\d{1,5})/replace", path)
    if not m:
        return None
    post_replace(h, m.group(1), int(m.group(2)), f, s)
    return True
