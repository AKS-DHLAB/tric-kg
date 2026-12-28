"""노드에 그림을 잇는 화면."""
from __future__ import annotations

import re

from pipeline import images as IMG
from pipeline.common import josa, source_meta

from . import app as A


def E(x) -> str:
    return A.E(str(x if x is not None else ""))


def admin() -> bool:
    s = A.session()
    return bool(s) and A.can_make(s.alias)


def thumb(x: dict) -> str:
    return A.img_url(x["input"], "input/" + x["file"])


def ship_badge(x: dict) -> str:
    cls = {IMG.IN_BUNDLE: "b-일치", IMG.URL_ONLY: "b-prop"}.get(x.get("ship", ""), "b-old")
    tip = {IMG.IN_BUNDLE: "재배포가 허락된 그림. 꾸러미에 실물로 들어갑니다",
           IMG.URL_ONLY: "재배포가 허락되지 않은 그림. 꾸러미에는 원 기관의 주소만 둡니다",
           IMG.NOT_SHIPPED: "재배포가 허락되지 않았고 주소도 없는 그림. 꾸러미의 그림목록.csv에만 적습니다"}.get(x.get("ship", ""), "")
    return f"<span class='badge {cls}' title='{E(tip)}'>꾸러미에 {E(x.get('ship', ''))}</span>"


def figure(x: dict, extra: str = "") -> str:
    src = x.get("page") or x.get("url")
    cap = (f"<a href='{A.U('/input/' + x['input'])}'>{E(x['input'])}</a> ‘{E(x['title'])}’ {ship_badge(x)}"
           + (f" · <a href='{A.H(src)}' target='_blank' rel='noopener noreferrer'>출처</a>" if src else "")
           + f"<br><span class='small'>{E(x['license'] or '이용 조건 적지 않음')}</span>" + extra)
    return (f"<figure><a href='{thumb(x)}' target='_blank'><img src='{thumb(x)}' loading='lazy' alt='{E(x['title'])}'></a>"
            f"<figcaption>{cap}</figcaption></figure>")


def node_section(nid: str) -> str:
    c = A.cons_now().get(nid)
    if not c or not (IMG.can_have(c) or c.get("images")):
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
                figs.append(f"<figure><figcaption>{E(x['input'])} {E(x['file'])}: <b>없어짐</b>(자료나 파일이 지워져 꾸러미에 싣지 않음){who}"
                            f" {drop}</figcaption></figure>")
            else:
                figs.append(figure(x, who + (" " + drop if drop else "")))
        b.append("<div class='imgs'>" + "".join(figs) + "</div>")
        b.append("<p class='small muted'>내려받기 꾸러미에는 재배포가 허락된 그림(공공누리)만 실물로 들어가고, "
                 "그 밖의 그림은 주소만 둡니다.</p>")
    else:
        b.append("<p class='muted small'>이은 그림 없음</p>")
    if not IMG.can_have(c):
        b.append("<p class='small muted'>그만 쓴 노드라 그림을 더 이을 수 없고 꾸러미에도 싣지 않습니다. 합친 노드에 그림이 필요하면 그 노드에 다시 이으세요.</p>")
        return "".join(b)
    if not admin():
        if not linked:
            b.append("<p class='small muted'>그림은 관리자가 회화, 유물 사진, 문헌 쪽 같은 근거 자료의 그림에서 골라 잇습니다.</p>")
        return "".join(b)
    pool = IMG.candidates()
    have = {(x.get("input"), x.get("file")) for x in linked}
    pool = [x for x in pool if (x["input"], x["file"]) not in have]
    same = IMG.matching(c.get("name", ""), pool)
    rest = [x for x in pool if x not in same]

    def opt(x: dict) -> str:
        return (f"<option value='{E(x['input'])}|{E(x['file'])}'>{E(x['input'])} ‘{E(x['title'])}’ {E(x['file'].split('/')[-1])}"
                f" · 꾸러미에 {E(x['ship'])}</option>")
    if not pool:
        b.append("<p class='small muted'>이을 수 있는 그림이 없습니다. 회화, 유물 사진, 문헌 쪽 같은 근거 자료를 올리면 여기서 고를 수 있습니다.</p>")
        return "".join(b)
    groups = ""
    if same:
        groups += "<optgroup label='이름이 같은 자료(제목 · 다루는 요소)'>" + "".join(opt(x) for x in same) + "</optgroup>"
    if rest:
        groups += "<optgroup label='그 밖의 근거 자료'>" + "".join(opt(x) for x in rest) + "</optgroup>"
    if same:
        b.append("<p class='small'>이름이 같은 자료의 그림 " + str(len(same)) + "장: " + " · ".join(
            f"<a href='{thumb(x)}' target='_blank'>{E(x['input'])} {E(x['file'].split('/')[-1])}</a>" for x in same)
            + ". 그 대상이 그림에 실제로 보이는지 열어 본 뒤 이으세요.</p>")
    b.append(f"<form method='post' action='{A.U(f'/id/{nid}/images')}' class='rowform'>{A.csrf_field()}"
             f"<div style='grid-column:span 2'><label>그림 잇기(관리자)</label><select name='pick' required>"
             f"<option value=''>고르기…</option>{groups}</select></div>"
             "<div><button type='submit' class='btn ghost'>잇기</button></div></form>")
    return "".join(b)


def post_images(h, nid: str, f: dict, s):
    back = f"/id/{nid}"
    if not admin():
        return h._send(403, A.view_message("거절", "그림 잇기와 떼기는 관리자만 할 수 있습니다.", back))
    remove = f.get("remove") == "1"
    if remove:
        iid, file = f.get("input", ""), f.get("file", "")
    else:
        iid, _, file = (f.get("pick") or "").partition("|")
    if not iid or not file:
        return h._send(400, A.view_message("저장하지 않음", "그림을 고르세요.", back))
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
    s.flash = (f"‘{name}’{'에서 그림을 뗐습니다' if remove else '에 그림을 이었습니다'}. {josa(f'작업 {job}', '이/가')} 그래프와 꾸러미에 반영합니다.",
               f"/job/{job}")
    return h._redirect(back)


def item_photos(nid: str, name: str) -> list[dict]:
    c = A.cons_now().get(nid) or {}
    out = [x for x in IMG.of_node(c) if not x.get("missing")] if c.get("images") else []
    seen = {(x["input"], x["file"]) for x in out}
    for x in IMG.matching(name, [y for y in IMG.candidates() if y["kind"] == "E2"]):
        if (x["input"], x["file"]) not in seen:
            out.append({**x, "by_name": True})
            seen.add((x["input"], x["file"]))
    return out[:8]


def ship_summary(iid: str) -> str:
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
    return sum(1 for c in A.cons_now().values() if any(x.get("input") == iid for x in c.get("images") or []))


def serve(h, path: str):
    m = re.fullmatch(r"/images/([A-Za-z0-9-]{1,40})/([^\x00]{1,200})", path)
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
    if m:
        h._redirect(f"/id/{m.group(1)}#pictures")
        return True
    return None


def post(h, path: str, f: dict, s):
    m = re.fullmatch(r"/id/([A-Z]\d{2,})/images", path)
    if not m:
        return None
    post_images(h, m.group(1), f, s)
    return True
