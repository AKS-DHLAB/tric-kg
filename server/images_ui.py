"""노드에 그림 잇기(v0.6.0, B-0018 · D-0004의 2 · D-0005의 1, 개발/v0.6.0-계획.md 2절). 이용 조건 · 꾸러미 판단은 pipeline/images.py.

- 노드 화면의 "그림" 칸: 이은 그림(작은 그림 · 자료 · 이용 조건 · 꾸러미에 실물인지 주소만인지). 관리자는 잇기 · 떼기.
  등록부의 images 칸만 잠금 안에서 고친다. 고친 뒤 판정 반영(5단계)이 그래프 · 꾸러미에 넣는다.
- /images/<자료 id>/<파일>: kg.ttl의 상대 주소(images/…)를 웹의 SPARQL이 이 주소로 풀므로, 그 주소로 그림을 보인다(로그인한 사람만).
- 검수 항목 화면의 비교 사진: 그 노드에 이은 그림이 먼저, 이름이 같은 사진(지금까지의 것)이 뒤에.

app.py의 도우미를 함수 안에서만 부른다(exemplar_ui와 같은 까닭).
"""
from __future__ import annotations

import re

from pipeline import images as IMG
from pipeline.common import josa, source_meta

from . import app as A


def E(x) -> str:
    return A.E(str(x if x is not None else ""))


def admin() -> bool:
    """노드에 그림을 잇고 떼는 사람: 관리자, 열린 사이트(견본, v0.8.4)의 손님(app.can_make)."""
    s = A.session()
    return bool(s) and A.can_make(s.alias)


def thumb(x: dict) -> str:
    return A.img_url(x["input"], "input/" + x["file"])


def ship_badge(x: dict) -> str:
    cls = {IMG.IN_BUNDLE: "b-일치", IMG.URL_ONLY: "b-prop"}.get(x.get("ship", ""), "b-old")
    tip = {IMG.IN_BUNDLE: "재배포가 허락된 그림: 꾸러미의 images/에 실물로 들고 그래프가 상대 경로로 가리킨다",
           IMG.URL_ONLY: "재배포가 허락되지 않은 그림: 꾸러미에는 원 기관의 주소만 둔다",
           IMG.NOT_SHIPPED: "재배포가 허락되지 않았고 주소도 없다: 꾸러미의 그림목록.csv에만 적는다"}.get(x.get("ship", ""), "")
    return f"<span class='badge {cls}' title='{E(tip)}'>꾸러미에 {E(x.get('ship', ''))}</span>"


def figure(x: dict, extra: str = "") -> str:
    src = x.get("page") or x.get("url")
    cap = (f"<a href='{A.U('/input/' + x['input'])}'>{E(x['input'])}</a> 「{E(x['title'])}」 {ship_badge(x)}"
           + (f" · <a href='{A.H(src)}' target='_blank' rel='noopener noreferrer'>출처</a>" if src else "")
           + f"<br><span class='small'>{E(x['license'] or '이용 조건 적지 않음')}</span>" + extra)
    return (f"<figure><a href='{thumb(x)}' target='_blank'><img src='{thumb(x)}' loading='lazy' alt='{E(x['title'])}'></a>"
            f"<figcaption>{cap}</figcaption></figure>")


def node_section(nid: str) -> str:
    """노드 화면의 그림 칸."""
    c = A.cons_now().get(nid)
    if not c or not (IMG.can_have(c) or c.get("images")):  # 그만 쓴 노드는 이은 그림이 있으면 떼기만
        return ""
    linked = IMG.of_node(c)
    b = [f"<h2 id='pictures'>그림 ({len(linked)})</h2>"]
    if linked:
        figs = []
        for x in linked:
            drop = ""
            if admin():
                drop = (f"<form method='post' action='{A.U(f'/id/{nid}/images')}' class='inline'>{A.csrf_field()}"
                        f"<input type='hidden' name='input' value='{E(x['input'])}'><input type='hidden' name='file' value='{E(x['file'])}'>"
                        "<button type='submit' name='remove' value='1' class='quiet'>떼기</button></form>")
            who = f"<br><span class='small muted'>{E(x.get('by', ''))} · {E((x.get('at') or '')[:16].replace('T', ' '))}에 이음</span>"
            if x.get("missing"):
                figs.append(f"<figure><figcaption>{E(x['input'])} {E(x['file'])}: <b>없어짐</b>(자료나 파일이 지워짐. 꾸러미에 싣지 않음){who}"
                            f" {drop}</figcaption></figure>")
            else:
                figs.append(figure(x, who + (" " + drop if drop else "")))
        b.append("<div class='imgs'>" + "".join(figs) + "</div>")
        b.append("<p class='small muted'>꾸러미(지식그래프 › 내려받기)에는 재배포가 허락된 그림(공공누리)만 실물로 들어가고, "
                 "nodes.csv의 그림 칸과 kg.ttl이 꾸러미 안의 상대 경로로 가리킨다. 그 밖의 그림은 주소만 둔다.</p>")
    else:
        b.append("<p class='muted small'>이은 그림이 없다.</p>")
    if not IMG.can_have(c):
        b.append("<p class='small muted'>그만 쓴 노드라 그림을 더 잇지 않고 꾸러미에도 싣지 않는다. 합친 곳에 그림이 필요하면 그 노드에 다시 잇는다.</p>")
        return "".join(b)
    if not admin():
        if not linked:
            b.append("<p class='small muted'>그림은 관리자가 근거 자료(회화 · 유물 사진 · 문헌 쪽)의 그림에서 골라 잇는다.</p>")
        return "".join(b)
    pool = IMG.candidates()
    have = {(x.get("input"), x.get("file")) for x in linked}
    pool = [x for x in pool if (x["input"], x["file"]) not in have]
    same = IMG.matching(c.get("name", ""), pool)
    rest = [x for x in pool if x not in same]

    def opt(x: dict) -> str:
        return (f"<option value='{E(x['input'])}|{E(x['file'])}'>{E(x['input'])} 「{E(x['title'])}」 {E(x['file'].split('/')[-1])}"
                f" · 꾸러미에 {E(x['ship'])}</option>")
    if not pool:
        b.append("<p class='small muted'>이을 수 있는 그림이 없다. 근거 자료(회화 · 유물 사진 · 문헌 쪽)를 올리면 여기서 고른다.</p>")
        return "".join(b)
    groups = ""
    if same:
        groups += "<optgroup label='이름이 같은 자료(제목 · 다루는 요소)'>" + "".join(opt(x) for x in same) + "</optgroup>"
    if rest:
        groups += "<optgroup label='그 밖의 근거 자료'>" + "".join(opt(x) for x in rest) + "</optgroup>"
    if same:
        b.append("<p class='small'>이름이 같은 자료의 그림 " + str(len(same)) + "장: " + " · ".join(
            f"<a href='{thumb(x)}' target='_blank'>{E(x['input'])} {E(x['file'].split('/')[-1])}</a>" for x in same)
            + ". 그 대상이 그림에 실제로 보이는지 열어 보고 잇는다.</p>")
    b.append(f"<form method='post' action='{A.U(f'/id/{nid}/images')}' class='rowform'>{A.csrf_field()}"
             f"<div style='grid-column:span 2'><label>그림 잇기(관리자)</label><select name='pick' required>"
             f"<option value=''>고르기…</option>{groups}</select></div>"
             "<div><button type='submit' class='btn ghost'>잇기</button></div></form>")
    return "".join(b)


def post_images(h, nid: str, f: dict, s):
    back = f"/id/{nid}"
    if not admin():
        return h._send(403, A.view_message("거절", "그림 잇기 · 떼기는 관리자만 한다.", back))
    # 등록부의 images 칸 하나만 잠금 안에서 읽고 고친다(분석 작업도 등록부를 잠금 안에서 다시 읽어 쓰므로 기다리지 않는다)
    remove = f.get("remove") == "1"
    if remove:
        iid, file = f.get("input", ""), f.get("file", "")
    else:
        iid, _, file = (f.get("pick") or "").partition("|")
    if not iid or not file:
        return h._send(400, A.view_message("저장하지 않음", "그림을 고른다.", back))
    try:
        b4, af = IMG.link(nid, iid, file, s.alias, remove=remove)
    except IMG.ImageError as e:
        return h._send(400, A.view_message("저장하지 않음", str(e), back))
    job = h._queue_rebuild(s)
    name = A.cons_name(nid) or nid
    x = IMG.info(iid, file) or {"ship": ""}
    A._req.app.changes.add(s.alias, "그림 뗌" if remove else "그림 이음", iid,
                           f"노드 {name}({nid}){'에서 뗌' if remove else '에 이음'}: {iid} {file}"
                           + ("" if remove else f" · 꾸러미에 {x['ship']}"), before=b4, after=af, job=job)
    s.flash = (f"「{name}」: 그림 {'뗌' if remove else '이음'} · {josa(f'작업 {job}', '이/가')} 그래프와 꾸러미에 넣는다", f"/job/{job}")
    return h._redirect(back)  # 위의 알림(작업 번호)이 보이게 맨 위로. 그림 칸은 정보 표 바로 아래


def item_photos(nid: str, name: str) -> list[dict]:
    """검수 항목 화면에 보일 비교 사진: 그 노드에 이은 그림 먼저, 이름이 같은 사진(유물 사진 E2)이 뒤에."""
    c = A.cons_now().get(nid) or {}
    out = [x for x in IMG.of_node(c) if not x.get("missing")] if c.get("images") else []
    seen = {(x["input"], x["file"]) for x in out}
    for x in IMG.matching(name, [y for y in IMG.candidates() if y["kind"] == "E2"]):
        if (x["input"], x["file"]) not in seen:
            out.append({**x, "by_name": True})
            seen.add((x["input"], x["file"]))
    return out[:8]


def ship_summary(iid: str) -> str:
    """근거 자료 목록의 등록 · 확인 결과: 노드에 이으면 그 그림이 꾸러미에 어떻게 드는가(실물 · 주소만 · 싣지 않음)."""
    meta = source_meta(iid) or {}
    got: dict[str, int] = {}
    for f in meta.get("files") or []:
        x = IMG.info(iid, f.get("file", ""), meta)
        if x:
            got[x["ship"]] = got.get(x["ship"], 0) + 1
    if not got:
        return ""
    lab = {IMG.IN_BUNDLE: "꾸러미에 실물", IMG.URL_ONLY: "주소만", IMG.NOT_SHIPPED: "싣지 않음"}
    return " · 노드에 이으면 " + " · ".join(f"{lab.get(k, k)} {n}장" for k, n in got.items())


def linked_count(iid: str) -> int:
    """그 근거 자료의 그림을 이은 노드 수(근거 자료 목록의 쓰인 곳)."""
    return sum(1 for c in A.cons_now().values() if any(x.get("input") == iid for x in c.get("images") or []))


def serve(h, path: str):
    """/images/<자료 id>/<파일>: kg.ttl의 상대 주소를 웹 주소로 푼 것. 근거 자료의 그림 파일만."""
    m = re.fullmatch(r"/images/([A-Za-z0-9-]{1,40})/([^\x00]{1,200})", path)  # 경로는 풀어 둔 것(빈칸 · 한글). meta의 파일과 같을 때만
    if not m:
        return None
    iid, rest = m.groups()
    meta_files = [x for x in IMG.candidates() if x["input"] == iid]
    x = next((y for y in meta_files if y["path"] == f"{IMG.FOLDER}/{iid}/{rest}"), None)
    p = IMG.local_file(iid, x["file"]) if x else None
    h._file(p) if p else h._notfound()
    return True


def get(h, path: str):
    if path.startswith("/images/"):
        return serve(h, path)
    m = re.fullmatch(r"/id/([A-Z]\d{2,})/images", path)
    if m:  # 폼이 보내는 곳(POST만)을 그냥 열면 노드 화면으로
        h._redirect(f"/id/{m.group(1)}#pictures")
        return True
    return None


def post(h, path: str, f: dict, s):
    m = re.fullmatch(r"/id/([A-Z]\d{2,})/images", path)
    if not m:
        return None
    post_images(h, m.group(1), f, s)
    return True
