"""현황 > 데이터(v0.7.0, D-0007): 전체 백업 · 백업 되살리기 · 전체 초기화, 그리고 목록에서 골라 지우기.

- 백업(pipeline/backup.py): 웹의 자료를 서버의 `보관/백업/<때>.tar.gz` 하나로 묶는다. 접근 키는 넣지 않는다. 관리자만.
- 전체 초기화: 먼저 백업하고 웹의 자료를 비운다. 접근 키 · 로그인 · 건의함 · LLM 비용 장부 · AKS 캐시는 남는다. 번호는 1부터 다시.
  확인 칸에 '초기화'를 적어야 한다. 관리자만.
- 되살리기: 지금 것을 먼저 백업하고 고른 백업으로 되돌린다. 확인 칸에 백업 파일 이름을 적어야 한다. 관리자만.
- 골라 지우기: 자료 > 모두(표) · 사료 기준 목록에서 체크한 것을 한 번에 보관으로 옮긴다(하나씩 지우기와 같은 권한 · 막음 · 기록).
  그래프는 돈 없는 작업 하나가 다시 짓는다.

app.py의 도우미를 함수 안에서만 부른다(exemplar_ui와 같은 까닭).
"""
from __future__ import annotations

import re
import urllib.parse

from pipeline import backup as B
from pipeline.common import josa

from . import app as A
from . import exemplar_ui as XUI

RESET_WORD = "초기화"
MAX_PICK = 200


def E(x) -> str:
    return A.E(str(x if x is not None else ""))


def admin() -> bool:
    s = A.session()
    return bool(s) and A.is_admin(s.alias)


def running_job() -> bool:
    return any(j["state"] == "도는 중" for j in A._req.app.jobs.all())


def _cnt(cnt: dict | None) -> dict:
    """수 표의 열쇠를 화면 이름으로(v0.8.2 앞의 백업은 '모범 예시'로 적었다)."""
    return {("사료 기준" if k == "모범 예시" else k): v for k, v in (cnt or {}).items()}


def counts_table(cnt: dict) -> str:
    cnt = _cnt(cnt)
    return ("<table><tr>" + "".join(f"<th>{E(k)}</th>" for k in cnt) + "</tr><tr>"
            + "".join(f"<td>{v:,}</td>" for v in cnt.values()) + "</tr></table>")


def counts_line(cnt: dict) -> str:
    return " · ".join(f"{k} {v:,}" for k, v in _cnt(cnt).items() if v)


# ---------- 현황 > 데이터 ----------

def view_data() -> bytes:
    app = A._req.app
    cnt = B.counts(app.root, app.var)
    rows = B.listing(app.root)
    b = ["<h1>데이터</h1><p class='lead'>웹에 쌓인 자료를 백업하고, 고른 것을 지우거나 모두 비운다. 단추는 관리자만 누른다.</p>",
         "<h2>지금 있는 것</h2>", counts_table(cnt),
         "<p class='muted small'>건의는 비우지 않고 쌓이기만 한다. 노드에는 장소 · 의례 나무의 곳과 사람이 만든 노드가 함께 든다.</p>",
         "<h2>백업</h2>",
         "<p class='small'>백업은 서버의 <code>보관/백업/</code>에 파일 하나(tar.gz)로 남는다. 담는 것: 자료(표준 입력 · 올린 것) · 분석 결과 · "
         "그래프 · 판정 · 사료 기준 · 작업과 바뀐 기록 · 건의 · 지운 자료의 보관. 접근 키는 넣지 않는다. 전체 초기화와 되살리기는 "
         "하기 전에 스스로 백업한다.</p>"]
    if admin():
        b.append(f"<form method='post' action='{A.U('/data/backup')}' class='btns'>{A.csrf_field()}"
                 "<input name='why' size=40 maxlength=200 placeholder='까닭(아무렇게나, 예: 시연 전)'> "
                 "<button type='submit'>지금 백업하기</button></form>")
    if not rows:
        b.append("<p class='muted'>아직 백업이 없다.</p>")
    else:
        b.append("<table><tr><th>때</th><th>누가</th><th>까닭</th><th>담긴 것</th><th>크기</th><th>파일</th><th></th></tr>")
        for r in rows:
            act = ("<span class='muted small'>파일 없음</span>" if r["missing"] else
                   f"<a class='small' href='{A.U('/data/restore/' + r['file'])}'>되살리기</a>" if admin() else "")
            b.append(f"<tr><td class='small' style='white-space:nowrap'>{E(r.get('at', '')[:16].replace('T', ' '))}</td>"
                     f"<td style='white-space:nowrap'>{E(r.get('by', ''))}</td>"
                     f"<td class='small'>{E(r.get('why', ''))}</td><td class='small'>{E(counts_line(r.get('counts')))}</td>"
                     f"<td class='small' style='white-space:nowrap'>{E(B.human_size(int(r.get('bytes') or 0)))}</td>"
                     f"<td class='small' style='white-space:nowrap'><code>{E(r['file'])}</code></td><td style='white-space:nowrap'>{act}</td></tr>")
        b.append("</table>")
    b.append("<h2>골라 지우기</h2><p class='small'>"
             f"<a href='{A.U('/inputs/all')}'>자료 &gt; 모두(표)</a>와 <a href='{A.U('/exemplars')}'>사료 기준</a> 목록에서 체크하고 "
             "'고른 것 지우기'를 누른다. 지운 것은 보관으로 옮겨지고, 하나씩 지울 때와 같이 판정 · 비용 기록은 남는다.</p>")
    b.append("<h2>전체 초기화</h2><p class='small'>웹의 자료를 모두 비우고 처음부터 시작한다. 먼저 백업하므로 되살릴 수 있다.</p>")
    if admin():
        b.append(f"<p><a class='btn ghost' href='{A.U('/data/reset')}'>전체 초기화…</a></p>")
    return A.page("데이터", "".join(b))


def _kept_cleared() -> str:
    return ("<div class='kv'><div>지우는 것</div><div><ul>" + "".join(f"<li>{E(x)}</li>" for x in B.CLEAR_TEXT) + "</ul></div>"
            "<div>남는 것</div><div><ul>" + "".join(f"<li>{E(x)}</li>" for x in B.KEEP_TEXT) + "</ul></div></div>")


def view_reset(err: str = "") -> bytes:
    app = A._req.app
    cnt = B.counts(app.root, app.var)
    b = [f"<p class='small'><a href='{A.U('/data')}'>데이터</a> › 전체 초기화</p><h1>전체 초기화</h1>",
         "<h2>지금 있는 것</h2>", counts_table(cnt), "<h2>무엇이 일어나나</h2>",
         "<ol><li>지금 것을 모두 <b>백업</b>한다(서버의 <code>보관/백업/</code>).</li><li>아래 '지우는 것'을 비운다.</li>"
         "<li>돈이 들지 않는 작업이 빈 그래프를 짓는다.</li></ol>", _kept_cleared(),
         "<p class='small'>번호는 1부터 다시 쓴다(자료 S1-01, 노드 F01, 작업 1). 옛 번호는 백업 안에서만 뜻이 있다. "
         "로그인은 끊기지 않는다. 되돌리려면 데이터 화면의 백업 목록에서 이 백업을 되살린다.</p>"]
    if err:
        b.append(f"<p class='err'>{E(err)}</p>")
    if not admin():
        b.append("<p class='err'>전체 초기화는 관리자만 한다.</p>")
    elif running_job():
        b.append("<p class='err'>지금 도는 작업이 있다. 그 작업이 끝난 뒤에 한다(보통 몇 초에서 몇 분).</p>")
    else:
        b.append(f"<div class='danger'><form method='post' action='{A.U('/data/reset')}' class='btns'>{A.csrf_field()}"
                 f"<label>확인: 아래 칸에 <b>{RESET_WORD}</b>라고 적는다 <input name='confirm' size=8 autocomplete='off' required></label> "
                 "<button type='submit' class='bad'>백업하고 모두 비우기</button> "
                 f"<a class='btn ghost' href='{A.U('/data')}'>그만두기</a></form></div>")
    return A.page("전체 초기화", "".join(b))


def view_restore(name: str, err: str = "") -> bytes | None:
    app = A._req.app
    r = B.find(name, app.root)
    if r is None:
        return None
    b = [f"<p class='small'><a href='{A.U('/data')}'>데이터</a> › 되살리기</p><h1>백업 되살리기: <code>{E(name)}</code></h1>",
         "<div class='kv'>"
         f"<div>백업한 때 · 누가</div><div>{E(r.get('at', '')[:16].replace('T', ' '))} · {E(r.get('by', ''))}</div>"
         f"<div>까닭</div><div>{E(r.get('why', ''))}</div><div>판</div><div>{E(r.get('version', ''))}</div></div>",
         "<h2>그 백업에 든 것</h2>", counts_table(r.get("counts") or {}),
         "<h2>지금 있는 것</h2>", counts_table(B.counts(app.root, app.var)),
         "<h2>무엇이 일어나나</h2><ol><li>지금 것을 먼저 <b>백업</b>한다.</li><li>전체 초기화처럼 비운다.</li>"
         "<li>이 백업을 풀어 그때로 되돌리고, 돈이 들지 않는 작업이 그래프를 다시 짓는다.</li></ol>"
         "<p class='small'>지금 것을 그대로 두는 것: 접근 키와 로그인, 건의함, LLM 비용 장부(그 뒤에 쓴 돈을 잃지 않게), AKS 응답 캐시. "
         "그때 기다리던 작업은 취소로 남는다(다시 돌지 않는다).</p>"]
    if err:
        b.append(f"<p class='err'>{E(err)}</p>")
    if not admin():
        b.append("<p class='err'>되살리기는 관리자만 한다.</p>")
    elif running_job():
        b.append("<p class='err'>지금 도는 작업이 있다. 그 작업이 끝난 뒤에 한다.</p>")
    else:
        b.append(f"<div class='danger'><form method='post' action='{A.U('/data/restore/' + name)}' class='btns'>{A.csrf_field()}"
                 f"<label>확인: 백업 파일 이름 <b>{E(name)}</b>을 적는다 <input name='confirm' size=24 autocomplete='off' required></label> "
                 "<button type='submit' class='bad'>지금 것을 백업하고 되살리기</button> "
                 f"<a class='btn ghost' href='{A.U('/data')}'>그만두기</a></form></div>")
    return A.page("백업 되살리기", "".join(b))


# ---------- 골라 지우기 ----------

def _picked(ids: list[str]) -> list[dict]:
    """고른 id마다 무엇이고 지울 수 있는지. 자료(분석 대상 · 근거 자료)와 사료 기준(M1)."""
    sts = A.input_states()
    xst = XUI.store()
    out, seen = [], set()
    for iid in ids:
        if iid in seen or not re.fullmatch(r"[A-Z]\d-\d{2,4}(-\d{1,2})?", iid or ""):
            continue
        seen.add(iid)
        if iid.startswith("M1-"):
            ex = xst.get(iid)
            if not ex:
                out.append({"id": iid, "kind": "사료 기준", "title": "", "by": "", "why": "없는 사료 기준이다(이미 지웠을 수 있다)."})
                continue
            out.append({"id": iid, "kind": "사료 기준", "title": ex.get("title", ""), "by": ex.get("added_by", ""),
                        "why": XUI.delete_blocked(), "exemplar": True})
            continue
        st = sts.get(iid)
        if st is None:
            out.append({"id": iid, "kind": "자료", "title": "", "by": "", "why": "없는 자료다(이미 지웠을 수 있다)."})
            continue
        m = st["x"]["meta"]
        kn = A.inputs.KINDS.get(m.get("kind", ""), {}).get("name", m.get("kind_name", ""))
        out.append({"id": iid, "kind": kn, "title": m.get("title", ""), "by": m.get("added_by", "") or st["x"]["where"],
                    "why": A.delete_blocked(st["x"]), "x": st["x"]})
    return out


def view_pick(ids: list[str]) -> bytes:
    rows = _picked(ids[:MAX_PICK])
    ok = [r for r in rows if not r["why"]]
    b = [f"<p class='small'><a href='{A.U('/inputs/all')}'>자료</a> › 고른 것 지우기</p><h1>고른 것 지우기 ({len(rows)})</h1>"]
    if len(ids) > MAX_PICK:
        b.append(f"<p class='err'>한 번에 {MAX_PICK}개까지 지운다. 고른 {len(ids)}개 가운데 앞의 {MAX_PICK}개만 보인다.</p>")
    if not rows:
        b.append(f"<p class='muted'>고른 것이 없다. <a href='{A.U('/inputs/all')}'>자료 &gt; 모두(표)</a>나 "
                 f"<a href='{A.U('/exemplars')}'>사료 기준</a>에서 체크한 뒤 누른다.</p>")
        return A.page("고른 것 지우기", "".join(b))
    b.append("<table><tr><th>id</th><th>종류</th><th>제목</th><th>올린 사람</th><th>지우나</th></tr>")
    for r in rows:
        state = "<span class='badge b-old'>지움</span>" if not r["why"] else f"<span class='err small'>지우지 않음: {E(r['why'])}</span>"
        href = ("/exemplar/" if r.get("exemplar") else "/input/") + r["id"]
        b.append(f"<tr><td><a href='{A.U(href)}'>{E(r['id'])}</a></td><td class='small'>{E(r['kind'])}</td><td>{E(r['title'])}</td>"
                 f"<td class='small'>{E(r['by'])}</td><td>{state}</td></tr>")
    b.append("</table>")
    if not ok:
        b.append(f"<p class='err'>지울 수 있는 것이 없다.</p><p><a href='{A.U('/inputs/all')}'>자료로 돌아가기</a></p>")
        return A.page("고른 것 지우기", "".join(b))
    li = ["지우는 것이 아니라 <b>보관으로 옮긴다</b>. 화면과 그래프에서 사라지지만 파일은 남아 관리자가 명령줄로 되살릴 수 있다.",
          "그 자료에서 나온 결과(씬 · 프레임 · 관계)와 사료 기준의 노드 · 관계는 그래프에서 빠진다. 다른 자료에도 나오는 요소는 남는다. "
          "그래프는 돈이 들지 않는 작업 하나가 곧바로 다시 짓는다.",
          "판정 · 비용 · 작성과 승인 기록은 지우지 않는다. 번호는 다시 쓰지 않는다. 누가 언제 지웠는지 바뀐 기록에 남는다."]
    b.append("<div class='danger'><ul>" + "".join(f"<li>{x}</li>" for x in li) + "</ul>"
             f"<form method='post' action='{A.U('/inputs/delete')}' class='btns'>{A.csrf_field()}"
             f"<input type='hidden' name='ids' value='{E(','.join(r['id'] for r in ok))}'><input type='hidden' name='confirm' value='1'>"
             f"<button type='submit' class='bad'>{len(ok)}개 지우기(보관으로 옮김)</button> "
             f"<a class='btn ghost' href='{A.U('/inputs/all')}'>그만두기</a></form></div>")
    return A.page("고른 것 지우기", "".join(b))


def post_pick(h, f: dict, s):
    app = A._req.app
    ids = [x for x in (f.get("ids") or "").split(",") if x][:MAX_PICK]
    if f.get("confirm") != "1" or not ids:
        return h._send(400, A.view_message("지우지 않음", "확인 화면에서 지우기를 누른다.", "/inputs/all"))
    done, skipped = [], []
    try:
        _remove_each(app, ids, s, done, skipped)
    finally:
        n = h._queue_rebuild(s) if done else None   # 중간에 예외가 나도 이미 옮긴 것은 그래프에 반영한다
    if not done:
        return h._send(409, A.view_message("지우지 않음", " / ".join(skipped) or "지울 것이 없다.", "/inputs/all"))
    h._note(f"골라 지움: {s.alias} {','.join(done)}")
    s.flash = (f"{len(done)}개를 지웠다(보관으로 옮김): {', '.join(done)}." + (f" 지우지 않은 것: {' / '.join(skipped)}." if skipped else "")
               + f" {josa(f'작업 {n}', '이/가')} 그래프를 다시 짓는다", f"/job/{n}")
    return h._redirect("/inputs/all")


def _remove_each(app, ids: list[str], s, done: list, skipped: list) -> None:
    for r in _picked(ids):   # 확인 화면을 연 뒤 바뀌었을 수 있으므로 하나씩 다시 본다
        if r["why"]:
            skipped.append(f"{r['id']}: {r['why']}")
            continue
        try:
            if r.get("exemplar"):
                ex = XUI.store().get(r["id"]) or {}
                with XUI.store().lock:
                    row = app.inputs.remove(r["id"], s.alias, exemplar=True)
                app.changes.add(s.alias, "모범 예시 지움", r["id"], f"「{ex.get('title', '')}」 · 판 {ex.get('version', 1)} · "
                                f"보관 {row['to']} · 골라 지우기", before=ex)
            else:
                meta = r["x"]["meta"]
                row = app.inputs.remove(r["id"], s.alias)
                if app.claims.who(r["id"]):
                    app.claims.set(app.claims.who(r["id"]), r["id"], False)
                app.changes.add(s.alias, "자료 지움", r["id"], f"{meta.get('kind_name', '')} 「{meta.get('title', '')}」 · "
                                f"보관 {row['to']} · 골라 지우기", before=meta)
            done.append(r["id"])
        except A.inputs.InputError as e:
            skipped.append(f"{r['id']}: {e.msg}")


# ---------- 주소 ----------

def get(h, path: str):
    if path == "/data":
        h._send(200, view_data())
        return True
    if path == "/data/reset":
        h._send(200, view_reset())
        return True
    m = re.fullmatch(r"/data/restore/([0-9-]{13,16}\.tar\.gz)", path)
    if m:
        r = view_restore(m.group(1))
        h._send(200, r) if r else h._notfound()
        return True
    if path == "/inputs/delete":
        q = urllib.parse.parse_qsl(urllib.parse.urlsplit(h.path).query)
        h._send(200, view_pick([v for k, v in q if k == "id"]))
        return True
    return None


def post(h, path: str, f: dict, s):
    app = A._req.app
    if path == "/inputs/delete":
        post_pick(h, f, s)
        return True
    if not (path in ("/data/backup", "/data/reset") or re.fullmatch(r"/data/restore/[0-9-]{13,16}\.tar\.gz", path)):
        return None
    if not A.is_admin(s.alias):
        h._send(403, A.view_message("관리자만", "백업 · 초기화 · 되살리기는 관리자만 한다.", "/data"))
        return True
    try:
        if path == "/data/backup":
            row = app.snapshot(s.alias, (f.get("why") or "").strip()[:200])
            app.changes.add(s.alias, "백업함", "", f"{row['file']} · {B.human_size(row['bytes'])} · {counts_line(row['counts'])}")
            s.flash = (f"백업했다: {row['file']}({B.human_size(row['bytes'])}, 파일 {row['files']:,}개)", None)
        elif path == "/data/reset":
            if (f.get("confirm") or "").strip() != RESET_WORD:
                h._send(400, view_reset(f"확인 칸에 '{RESET_WORD}'라고 적어야 비운다."))
                return True
            row, n = app.reset(s.alias)
            h._note(f"전체 초기화: {s.alias} 백업 {row['file']}")
            s.flash = (f"모두 비웠다. 그 전 것은 백업 {row['file']}에 있다. {josa(f'작업 {n}', '이/가')} 빈 그래프를 짓는다", f"/job/{n}")
        else:
            name = path.rsplit("/", 1)[1]
            if (f.get("confirm") or "").strip() != name:
                r = view_restore(name, "확인 칸에 백업 파일 이름을 그대로 적어야 되살린다.")
                h._send(400, r) if r else h._notfound()
                return True
            src, before, n = app.restore(name, s.alias)
            h._note(f"되살림: {s.alias} {name}")
            s.flash = (f"백업 {name}을 되살렸다. 그 전 것은 백업 {before['file']}에 있다. {josa(f'작업 {n}', '이/가')} 그래프를 다시 짓는다",
                       f"/job/{n}")
    except B.BackupError as e:
        h._send(e.code, A.view_message("하지 않음", e.msg, "/data"))
        return True
    h._redirect("/data")
    return True
