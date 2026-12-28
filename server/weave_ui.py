"""진술을 엮은 씬의 화면."""
from __future__ import annotations

import re

from pipeline import acts, golden, grade
from pipeline import weave as W
from pipeline.store import loads
from pipeline.view import build, edges_of_stmt, scene_unmet

from . import site as S

E, U = S.E, S.U
RULE = "엮을 수 있는 것은 이 씬이 잇는 사료 기준의 진술입니다."


def href(sid: str, frag: str = "") -> str:
    return f"/w/{sid}" + (f"#{frag}" if frag else "")


def num_link(n: int, here: bool = True) -> str:
    return f"<a href='#ws-{n}'>{n}</a>" if here else f"<a href='{U(f'/d/C1/stmt:{n}')}' title='진술 {n}의 근거 원문과 확인 화면'>{n}</a>"


def seat_badge(v: dict, sid: str) -> str:
    old = W.soon(v["scenes"].values())
    if sid in old:
        how, new = old[sid]
        return " " + S.badge("곧 바뀔 씬" if how == W.WAITING else "다른 씬으로 바뀐 씬", "b-wait") + f" <span class='small'><a href='{U(href(new))}'>새 씬 보기</a></span>"
    frm = next((o for o, (_, n) in old.items() if n == sid), "")
    if not frm:
        return ""
    how = old[frm][0]
    return " " + (S.badge("옛 씬을 바꿀 씬: 아직 골든 셋에 들지 않음", "b-wait") if how == W.WAITING else S.badge("옛 씬을 바꾼 씬", "b-ok")) \
        + f" <span class='small'><a href='{U('/d/E1/scene:' + frm)}'>옛 씬 보기</a></span>"


def stmt_line(v: dict, n: int) -> str:
    e = edges_of_stmt(v).get(n)
    return S.rel_sentence(e["relation"], S.nchip(e["source"]), S.nchip(e["target"])) if e else f"진술 {n}(거부했거나 없음)"


def _why_input(sid: str, label: str = "까닭(꼭)") -> str:
    return f"{S.gold_memo('scene:' + sid)}<input type='text' name='memo' required placeholder='{E(label)}'>"


def _form(act: str, nxt: str, sid: str, inner: str) -> str:
    return (f"<form method='post' action='{U('/act')}'>{S.hidden(act, nxt, f'scene:{sid}')}<input type='hidden' name='scene' value='{E(sid)}'>{inner}</form>")


def sentences(v: dict, sid: str, edit: bool, nxt: str) -> str:
    w = v["weaves"][sid]
    used = {x["stmt"] for x in w["줄"]}
    li = []
    for k, t in enumerate(w["문장"], 1):
        ref = " ".join(num_link(n) for n in t["stmts"] if n in used) or S.badge("엮은 진술 없음", "b-no")
        li.append(f"<li id='wt-{k}' style='margin:8px 0'>{E(t['text'])} <span class='small'>[진술 {ref}]</span>"
                  + (f"<details><summary class='small'>이 문장 고치기</summary>{_sent_form(sid, k, t, nxt)}</details>" if edit else "") + "</li>")
    more = (f"<details><summary class='small'>문장 더하기</summary>{_sent_form(sid, len(w['문장']) + 1, {'text': '', 'stmts': []}, nxt)}</details>" if edit else "")
    return f"<ol id='sents'>{''.join(li) or '<li class=small>아직 문장이 없습니다.</li>'}</ol>{more}"


def _sent_form(sid: str, k: int, t: dict, nxt: str) -> str:
    new = not t["text"]
    return _form("weave_text", nxt, sid, f"<input type='hidden' name='k' value='{k}'>"
                 f"<label>문장 <span class='small'>엮은 진술이 말하는 것만 적습니다.{'' if new else ' 비우면 이 문장을 지웁니다.'}</span></label>"
                 f"<textarea name='sent'>{E(t['text'])}</textarea><label>이 문장이 말하는 진술의 번호 <span class='small'>(쉼표로 나눔, 이 씬에 엮은 진술만)</span></label>"
                 f"<input type='text' name='stmts' value='{E(', '.join(str(n) for n in t['stmts']))}'><label>까닭(꼭)</label>{_why_input(sid)}"
                 f"<div class='btns'><button>{'문장 더하기' if new else '이 문장 저장'}</button></div>")


def lines_table(v: dict, sid: str, edit: bool, nxt: str) -> str:
    w = v["weaves"][sid]
    em = edges_of_stmt(v)
    by: dict[int, list[dict]] = {}
    for x in w["줄"]:
        by.setdefault(x["stmt"], []).append(x)
    rows = []
    for n, xs in by.items():
        e = em.get(n)
        cut = ("<details><summary class='small'>빼기</summary>" + _form("weave_drop", nxt, sid, f"<input type='hidden' name='stmt' value='{n}'>{_why_input(sid)}"
               "<button class='warn sm'>이 진술 빼기</button>") + "</details>") if edit else ""
        if e is None:
            rows.append(f"<tr id='ws-{n}' class='x-no'><td>{num_link(n, False)}</td><td colspan='4'>거부했거나 없는 진술입니다. 빼야 받아들임 조건이 찹니다.</td><td>{cut}</td></tr>")
            continue
        els = ", ".join(S.nchip(x) for x in dict.fromkeys(x["el"] for x in xs))
        asp = ", ".join(x["aspect"] for x in xs if x["aspect"])
        g = e.get("근거_등급", "")
        mine = g
        warn = ("" if e["검증"] == "사람 확인" else f"<div>{S.badge('사람 확인 전', 'b-wait')} <a class='small' href='{U(f'/d/C1/stmt:{n}')}'>확인하러 가기</a></div>") \
            + (f"<div>{S.badge('엮을 수 없는 진술', 'b-no')}</div>" if n in w["못 엮음"] else "") \
            + (f"<div class='small'>어느 문장에도 적히지 않음</div>" if n in w["안_적힘"] else "")
        rows.append(f"<tr id='ws-{n}'><td>{num_link(n, False)}</td><td>{stmt_line(v, n)}</td><td>{els}{(' <span class=small>(' + E(asp) + ')</span>') if asp else ''}</td>"
                    f"<td>{E(e['층'])}<div class='small'>진술 <span class='mono'>{E(g or '없음')}</span>, 이 씬 <span class='mono'>{E(mine or '없음')}</span> {E(S.golden_label(mine))}</div></td>"
                    f"<td>{S.ev_list(n, compact=True)}</td><td>{S.badge('사람 확인', 'b-ok') if e['검증'] == '사람 확인' else ''}{warn}{cut}</td></tr>")
    return ("<table id='woven'><tr><th style='width:5%'>진술</th><th style='width:24%'>엮은 진술</th><th style='width:12%'>씬이 그리는 것</th><th style='width:13%'>층과 등급</th>"
            f"<th>근거(면과 인용)</th><th style='width:16%'>확인</th></tr>{''.join(rows) or '<tr><td colspan=6>아직 엮은 진술이 없습니다.</td></tr>'}</table>")


def add_form(v: dict, sid: str, nxt: str) -> str:
    w = v["weaves"][sid]
    used = {x["stmt"] for x in w["줄"]}
    rest = [n for n in w["pool"] if n not in used]
    cand = {c["stmt"] for c in w["후보"]}
    opts = "".join(f"<option value='{n}'>{n}: {E(W.stmt_text(v, n))} ({E(w['pool'][n])}{(', ' + E(w['칸'][n]) + ' 칸') if w['칸'].get(n) else ''})</option>"
                   for n in sorted(rest, key=lambda n: (n not in cand, n)))
    sel = "<option value=''>문장에 달지 않음</option>" + "".join(f"<option value='{k}'>{k}번째: {E(S.short_text(t['text'], 40))}</option>" for k, t in enumerate(w["문장"], 1))
    if not rest:
        return "<p class='small'>더 엮을 수 있는 진술이 없습니다.</p>"
    return _form("weave_add", nxt, sid, f"<label>엮을 진술</label><select name='stmt' required><option value=''>고르세요</option>{opts}</select>"
                 "<label>이 진술이 말하는 것 <span class='small'>(고르지 않아도 됩니다)</span></label>"
                 "<label class='inl'><input type='checkbox' name='asp1' value='측면1'> 측면1</label> <label class='inl'><input type='checkbox' name='asp2' value='측면2'> 측면2</label>"
                 "<label>씬이 그리는 노드의 번호 <span class='small'>(비우면 보통 그리는 쪽: 차림은 옷, 자리와 참여와 쓰임은 주어)</span></label><input type='text' name='el'>"
                 f"<label>이 진술을 적은 문장</label><select name='k'>{sel}</select><label>까닭(꼭)</label>{_why_input(sid)}<div class='btns'><button>이 진술 엮기</button></div>")


def block(v: dict, sid: str, edit: bool = False, nxt: str = "") -> str:
    w = v["weaves"][sid]
    nxt = nxt or href(sid)
    last = W.edits(S.app().st.q, sid) if edit else []
    un = (_form("weave_undo", nxt, sid, f"<p class='small'>마지막 고침: {E(last[-1]['what'])} ({E(last[-1]['by'])}, {E(S._when(last[-1]['at']))}). 누를 때마다 한 번씩 앞으로 돌아갑니다. "
                "그 고침에 적은 까닭도 골든 셋에서 빠집니다.</p><button class='warn'>마지막 고침 되돌리기</button>") if last and not getattr(S._req, "no_undo", False) else "")
    return (f"<div class='card' id='weave'><h3 style='margin-top:0'>묘사 문장 {len(w['문장'])}개 <span class='small' style='font-weight:400'>번호는 그 문장이 말하는 엮은 진술</span></h3>"
            f"{sentences(v, sid, edit, nxt)}<h3>엮은 진술 {len({x['stmt'] for x in w['줄']})}개</h3><p class='small'>{RULE}</p>{lines_table(v, sid, edit, nxt)}"
            + (f"<details id='add'><summary><b>진술 넣기</b></summary>{add_form(v, sid, nxt)}</details>{un}"
               "<p class='small'>고치면 결정 기록에 남고, 승인되었거나 첫 확인을 받은 씬은 승인 대기로 돌아가 다시 두 사람이 확인합니다.</p>"
               if edit else f"<p><a class='btn' href='{U(href(sid))}'>진술을 빼거나 넣고 문장 고치기</a></p>") + "</div>")


def swap_box(v: dict, sid: str, nxt: str) -> str:
    st = S.app().st
    old, how = W.old_of(st, sid)
    if not old:
        return ""
    name = f"<a href='{U('/d/E1/scene:' + old)}'>{E(S.target_title('scene:' + old))}</a> <span class='mono small'>{E(old)}</span>"
    if how == W.REPLACED:
        d = (loads(v["scenes"][old]["extra"], {}) or {}).get(W.SWAPPED) or {}
        return (f"<div class='card' id='swap'><h3 style='margin-top:0'>옛 씬을 이 씬으로 바꿨습니다</h3><p>옛 씬 {name}은 골든 셋과 할 일에서 빠졌습니다. "
                f"{E(d.get('by', ''))} {E(S._when(d.get('at', '')))}, 까닭: {E(d.get('why', ''))}</p>"
                + _form("scene_swap_undo", nxt, sid, f"<label>메모(되돌리는 까닭)</label>{S.gold_memo()}<input type='text' name='memo'><div class='btns'><button class='warn'>되돌리기(옛 씬을 다시 골든 셋에)</button></div>")
                + "</div>")
    unmet = scene_unmet(v, sid)
    ready = (v["scenes"][sid]["approval"] or "") == golden.OK and not unmet
    return (f"<div class='card' id='swap'><h3 style='margin-top:0'>두 번째 단계: 이 씬으로 바꿈</h3><p>이 씬은 옛 씬 {name}을 대신하려고 만든 것입니다. "
            "바꾸기 전에는 이 씬이 승인되어도 골든 셋에는 옛 씬만 듭니다. 바꾸면 옛 씬은 골든 셋과 할 일에서 빠지고 이 씬이 들어갑니다. 되돌릴 수 있습니다.</p>"
            + (_form("scene_swap", nxt, sid, f"<label>바꾸는 까닭(꼭)</label>{_why_input(sid)}<div class='btns'><button class='pri'>이 씬으로 바꿈</button></div>") if ready else
               "<p class='small'>서로 다른 두 사람이 이 씬을 승인하고 받아들임 조건이 모두 찬 뒤에 바꿀 수 있습니다.</p>") + "</div>")


def todo_note(v: dict) -> str:
    out = ""
    for old, (how, new) in sorted(W.soon(v["scenes"].values()).items()):
        if how == W.WAITING and (v["scenes"][new]["approval"] or "") == golden.OK:
            out += (f"<p class='flash f-warn' id='swap-note'>새 씬 '{E(v['scenes'][new]['title'] or new)}'이 승인되어 옛 씬과 바꿀 차례입니다. "
                    f"<a href='{U(href(new, 'swap'))}'><b>이 씬으로 바꾸러 가기 →</b></a></p>")
    return out


def drop_retired(items: dict[str, list[dict]], v: dict) -> None:
    gone = {sid for sid, how in v["seats"].items() if how == W.REPLACED}
    if not gone:
        return
    off = {t for t, how in W.folded(S.app().st).items() if how == W.REPLACED}

    def out(i: dict) -> bool:
        t = i.get("target") or i["t"]
        return t in off or (t.startswith("cell:") and t[5:].partition("/")[0] in gone)
    for k in items:
        items[k] = [i for i in items[k] if not out(i)]


def view_scene(sid: str):
    v = build(S.app().st)
    s = v["scenes"].get(sid)
    if s is None:
        return None
    if sid not in v["weaves"]:
        return "redirect", f"/d/E1/scene:{sid}"
    from . import second_ui as U2
    S._req.of = f"scene:{sid}"
    S._req.donebox = U2.rejudge_box(f"scene:{sid}", href(sid))
    xs = loads(s["exemplar"], []) or []
    unmet = scene_unmet(v, sid)
    left = W.missing_left(v, sid)
    n_c = len(v["weaves"][sid]["후보"])
    body = (f"<h1>{E(s['title'])} <span class='small mono'>{E(sid)}</span></h1><p class='lead'>확인한 진술을 엮어 만든 씬입니다. 사료 기준: "
            + ", ".join(f"<a href='{U('/x/' + x)}'>{E(v['exemplars'][x]['title'])}</a>" for x in xs if x in v["exemplars"])
            + f". {E(S.RN('E1'))} {S.dbl_badge('scene', sid)}{seat_badge(v, sid)} <a href='{U('/d/E1/scene:' + sid)}'>골든 셋 채택 화면</a></p>"
            + S.doubts_html(f"scene:{sid}") + S.cells_html(v, sid)
            + f"<p class='small'>받아들임 조건: {E(' / '.join(unmet)) if unmet else '모두 채움'}. 누락 후보 {n_c}개, 아직 보지 않은 것 {len(left)}개 "
            f"(<a href='{U('/d/D4/scene:' + sid)}'>누락 요소 화면</a>)</p>{block(v, sid, True)}{swap_box(v, sid, href(sid, 'swap'))}")
    return S.enter_guard(S.page(s["title"] or sid, body, "home").decode("utf-8")).encode("utf-8")


def card(v: dict, sid: str, claim: str) -> str:
    s = v["scenes"][sid]
    unmet = scene_unmet(v, sid)
    miss = loads(s["missing"], []) or []
    ok = s["missing_state"] == "확인"
    return (f"<div class='card'><h2 style='margin-top:0'>진술을 엮은 씬: {E(s['title'])} <span class='small mono'>{E(sid)}</span>{seat_badge(v, sid)}</h2>"
            f"<p>{E(S.RN('E1'))} {S.dbl_badge('scene', sid)} {claim} <a href='{U('/d/E1/scene:' + sid)}'>골든 셋 채택 화면</a></p>{S.cells_html(v, sid)}"
            f"<p class='small'>받아들임 조건: {E(' / '.join(unmet)) if unmet else '모두 채움'}</p>{S.doubts_html('scene:' + sid)}{block(v, sid)}"
            f"<h3>누락 {S.badge('확인' if ok else '확인 전', 'b-ok' if ok else 'b-wait')}</h3><ul class='tight'>{''.join('<li>' + E(m) + '</li>' for m in miss) or '<li class=small>없음</li>'}</ul>"
            f"<a href='{U('/d/D4/scene:' + sid)}'>누락 요소 화면</a></div>")


def _subj(v: dict, sid: str) -> str:
    s = v["scenes"][sid]
    return f"진술을 엮은 씬: <a href='{U(href(sid))}'>{E(s['title'])}</a>{seat_badge(v, sid)}"


def b5(v: dict, sid: str, nxt: str, back: str) -> bytes:
    s = v["scenes"][sid]
    dc = (loads(s["extra"], {}) or {}).get("desc_check")
    here = f"/d/B5/scene:{sid}"
    state = S.badge(f"사람이 확인함: {dc.get('by', '')}, {S._when(dc.get('at', ''))}", "b-ok") if dc else S.badge("사람 확인 전", "b-wait")
    form = (_form("desc_source", nxt, sid, f"<input type='hidden' name='value' value='{E(golden.WOVEN)}'><div class='card'><h3 style='margin-top:0'>문장이 엮은 진술이 말하는 것만 말합니까</h3>"
                  "<p class='small'>이 씬의 묘사는 글에서가 아니라 확인한 진술을 엮어 쓴 문장입니다. 문장마다 번호의 진술과 비교해, 진술에 없는 말이 있으면 위에서 문장을 고치거나 진술을 넣은 뒤 누릅니다.</p>"
                  f"<label>메모</label>{S.gold_memo('scene:' + sid)}<input type='text' name='memo'><div class='btns'><button class='pri'>엮은 진술대로 쓴 묘사로 확인</button></div></div>"))
    un = S.undo_box("desc_reopen", {"scene": sid}, "되돌리기(사람 확인 전으로)", "사람의 확인을 거두고 할 일에 다시 둡니다. 엮음과 문장은 그대로 둡니다.", nxt) if dc else ""
    body = (S.ask_box("B5", f"{_subj(v, sid)} 씬 묘사의 출처 <b>{E(golden.WOVEN)}</b> {state}", g="엮음B5") + S.doubts_html(f"scene:{sid}") + S.hint_box(f"scene:{sid}", ("B5",), _hint(s))
            + block(v, sid, True, here) + form + un + back)
    return S.page(S.ROWS["B5"][0], body, "todo")


def _hint(s) -> dict:
    dr = loads(s["draft"], {}) or {}
    return {"answer": "", "why": dr.get("why") or ""}


def d4(v: dict, sid: str, nxt: str, back: str) -> bytes:
    s, w = v["scenes"][sid], v["weaves"][sid]
    ex = loads(s["extra"], {}) or {}
    got = ex.get(W.MISS) or {}
    ok = s["missing_state"] == "확인"
    left = set(W.missing_left(v, sid))
    dr = loads(s["draft"], {}) or {}
    em = edges_of_stmt(v)
    rows = []
    for c in w["후보"]:
        n = c["stmt"]
        p = next((got[str(k)] for k in (n, *c["같은 말"]) if str(k) in got), {})
        same = f"<div class='small'>같은 말을 하는 진술: {', '.join(num_link(k, False) for k in c['같은 말'])}</div>" if c["같은 말"] else ""
        rad = "".join(f"<label class='inl'><input type='radio' name='c{n}' value='{x}' required{' checked' if p.get('값') == x else ''}> {E(t)}</label><br>" for x, t in W.MISS_KO.items())
        rows.append(f"<tr id='ms-{n}'><td>{num_link(n, False)}</td><td>{stmt_line(v, n)}{same}{' ' + S.badge('확인 뒤 새로 생긴 후보', 'b-wait') if ok and n in left else ''}</td>"
                    f"<td>{E(c['칸'])}</td><td>{E(em[n]['층'])} <span class='mono small'>{E(em[n].get('근거_등급', ''))}</span></td><td>{S.ev_list(n, compact=True)}</td>"
                    f"<td>{rad}<input type='text' name='w{n}' value='{E(p.get('까닭', ''))}' placeholder='엮지 않은 까닭(꼭)'></td></tr>")
    sk = dr.get("엮지_않음") or []
    hint = {"answer": f"엮지 않은 진술 {len(sk)}개" if sk else "", "why": "\n".join(f"진술 {x['stmt']}: {x['why']}" for x in sk)}
    form = _form("weave_missing", nxt, sid, f"<div class='card'><h3 style='margin-top:0'>누락 후보 {len(rows)}개</h3><p class='small'>엮을 수 있는데 이 씬에 엮지 않은 진술입니다. "
                 f"이 씬에 넣어야 하면 여기서 고르지 말고 <a href='{U(href(sid, 'add'))}'>그 진술을 엮습니다</a>.</p>"
                 + (("<table><tr><th style='width:5%'>진술</th><th style='width:24%'>후보</th><th style='width:7%'>칸</th><th style='width:9%'>층과 등급</th><th>근거</th><th style='width:24%'>누락인가, 왜 엮지 않았나</th></tr>"
                     + "".join(rows) + f"</table>{S.gold_memo(pre='<b>후보마다 적는 까닭</b>: ')}<label>까닭이 모두 같으면 여기에 한 번만 <span class='small'>(위에서 비운 칸에 이 까닭이 들어감)</span></label><input type='text' name='same'>") if rows else
                    "<p>엮지 않은 후보가 없습니다. 그대로 저장하면 이 씬은 누락 없음으로 저장됩니다.</p>")
                 + f"<label>메모</label>{S.gold_memo('scene:' + sid)}<input type='text' name='memo'><div class='btns'><button class='pri'>고른 대로 저장</button></div></div>")
    un = S.undo_box("missing_reopen", {"scene": sid}, "되돌리기(누락 요소 확인 전으로)", "누락 요소의 확인을 거두고 할 일에 다시 둡니다. 고른 값과 까닭은 지우지 않고 남깁니다.", nxt) if ok else ""
    body = (S.ask_box("D4", _subj(v, sid), g="엮음D4") + S.doubts_html(f"scene:{sid}") + S.hint_box(f"scene:{sid}", ("D4",), hint) + block(v, sid) + form + un + back)
    return S.page(S.ROWS["D4"][0], body, "todo")


def b5_line(s) -> str:
    dc = (loads(s["extra"], {}) or {}).get("desc_check")
    return (f"<p class='small'>씬 묘사의 출처: <b>{E(golden.WOVEN)}</b> ({('사람이 확인함: ' + E(dc.get('by', ''))) if dc else '사람 확인 전'}, "
            f"<a href='{U('/d/B5/scene:' + s['id'])}'>씬 묘사의 출처에서 보기</a>)</p>")


def change_text(before: dict, after: dict) -> str:
    out = []
    for k in (W.LINES, W.SENTS):
        a, b = ([x.get("글", "") for x in d.get(k) or []] for d in (before, after))
        out += [f"{E(k)}에서 {w}: {E(x)}" for w, xs in (("뺌", [x for x in a if x not in b]), ("더함", [x for x in b if x not in a])) for x in xs]
    return "<br>".join(out)


def val_line(x: list) -> str:
    n, el, asp = x
    return f"{num_link(n, False)} {stmt_line(build(S.app().st), n)} <span class='small'>그리는 것 {S.nchip(el)}{(', ' + E(asp)) if asp else ''}</span>"


def _nums(text: str) -> list[int]:
    xs = [x for x in re.split(r"[,;\s]+", str(text or "")) if x]
    if any(S.num(x) is None for x in xs):
        raise acts.ActError("진술의 번호를 쉼표로 나누어 적습니다")
    return [int(x) for x in xs]


def do(act: str, f: dict, who: str) -> str:
    st, sid, memo = S.app().st, f.get("scene", ""), f.get("memo", "")

    def i(k: str) -> int:
        if S.num(f.get(k)) is None:
            raise acts.ActError("진술이나 문장을 골라 주세요")
        return int(f[k])
    if act == "weave_drop":
        W.drop(st, sid, i("stmt"), who, memo)
        return f"진술 {i('stmt')}을 뺐습니다. 이 진술을 적던 문장의 글은 그대로이니 함께 고칩니다"
    if act == "weave_add":
        W.add(st, sid, i("stmt"), f.get("el", "").strip(), [f.get("asp1", ""), f.get("asp2", "")], who, memo, i("k") if f.get("k") else None)
        return f"진술 {i('stmt')}을 엮었습니다"
    if act == "weave_text":
        W.set_sentence(st, sid, i("k"), f.get("sent", ""), _nums(f.get("stmts", "")), who, memo)
        return "문장을 저장했습니다"
    if act == "weave_undo":
        return f"되돌렸습니다: {W.undo(st, sid, who)}"
    if act == "weave_missing":
        same = f.get("same", "")
        picks = {int(k[1:]): (x, f.get("w" + k[1:], "").strip() or same) for k, x in f.items() if re.fullmatch(r"c[0-9]{1,15}", k)}
        n = W.set_missing(st, sid, picks, who, memo)
        return f"누락을 확인했습니다(누락 {n}개)"
    if act == "scene_swap":
        old = W.swap(st, sid, who, memo, scene_unmet(build(st), sid))
        return f"이 씬으로 바꿨습니다. 옛 씬 {old}은 골든 셋과 할 일에서 빠졌습니다"
    if act == "scene_swap_undo":
        old = W.swap_undo(st, sid, who, memo)
        return f"바꾼 것을 되돌렸습니다. 옛 씬 {old}이 골든 셋과 할 일로 돌아왔습니다"
    raise acts.ActError(f"모르는 동작: {act}")
