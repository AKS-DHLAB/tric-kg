"""2차 판정의 목록과 대상 화면."""
from __future__ import annotations

import json
import re
import urllib.parse

from pipeline import acts, golden
from pipeline import criteria as CRIT
from pipeline import parts as P
from pipeline import rights as RIGHTS
from pipeline import second as SECOND
from pipeline.common import josa
from pipeline.store import loads
from pipeline.view import build, edges_of_stmt, scene_unmet

from . import site as S
from . import weave_ui as UW

E, U, H = S.E, S.U, S.H
STATE_CLS = {SECOND.YET: "", SECOND.AGREE: "b-ok", SECOND.REVIEW: "b-doubt", SECOND.ASKED: "b-wait", SECOND.FIX: "b-ok", SECOND.SUGGEST: "b-no", SECOND.HOLD: "b-wait", SECOND.AGAIN: "b-prop"}
STATE_MEAN = {SECOND.YET: "아직 2차 판정하지 않음", SECOND.AGREE: "1차 판정이 맞다고 봄(끝남)",
              SECOND.REVIEW: "지금 자료로는 정할 수 없어 라벨과 사유를 골든 셋에 남김(끝남)", SECOND.ASKED: "{이} 어떻게 고칠지 적었고 아직 값에 반영하지 않음",
              SECOND.FIX: "{의} 뜻대로 값을 고침(끝남)", SECOND.SUGGEST: "고쳐야 한다고 적어 1차 판정한 사람이나 {의} 답을 기다림",
              SECOND.HOLD: "더 알아볼 것이 있어 미룸(연구진이 미룬 것은 {이} 봄)", SECOND.AGAIN: "재판정했거나, 그 뒤 값이 바뀌었거나, {의} 의견을 옮겨 적은 것이라 다시 볼 것"}
LEFT = "남은 것"
ASK = {"db": "이 DB의 이용 조건을 바르게 정했습니까?",
       "source": "이 자료의 종류와 시기를 바르게 정했습니까?",
       "node": "이 노드(사람, 물건, 장소, 의례 같은 대상 하나)의 범주와 이름, 시기를 바르게 정했습니까?",
       "xstmt": "이 줄은 그날 있었던 일을 의궤에서 옮긴 것입니다. 근거 원문이 이 말을 합니까? 관계와 층도 맞습니까?",
       "stmt": "두 대상을 잇는 이 문장을 근거 원문이 말합니까? 관계와 층도 맞습니까?",
       "sstmt": "글 씬이 그린 이 요소가 근거와 맞습니까? 고른 판정 값이 맞습니까?",
       "clash": "두 근거의 말이 다른지를 바르게 정했습니까?",
       "exemplar": "이 사료 기준(그날의 일을 의궤에서 한 줄씩 적은 정답지)의 때와 승인이 맞습니까?",
       "scene": "이 글 씬 묘사의 출처, 누락, 장면칸과 승인이 맞습니까?"}
RULE_ROWS = {"db": ("A1",), "source": ("A2", "C3"), "node": ("B1", "B3", "C3"), "xstmt": ("C1", "C2"), "stmt": ("C1", "C2"),
             "sstmt": ("D1",), "clash": ("D2",), "exemplar": ("B4", "C3"), "scene": ("B5", "D4", "E1")}
HINT_ROWS = {"db": ("A1",), "source": ("A2",), "node": ("B1", "B3"), "xstmt": ("C1",), "stmt": ("C1",), "sstmt": ("D1", "C1"),
             "clash": ("D2",), "exemplar": ("줄", "B4"), "scene": ("B5", "D4", "E1")}
VALUE_MEAN = {SECOND.AGREE: "지금 값이 맞습니다. 메모는 비워도 됩니다. 이 대상은 끝납니다.",
              SECOND.REVIEW: "지금 자료로는 맞는지 정할 수 없습니다. 값은 그대로 두고 사유를 꼭 적습니다. {나감} 이 대상은 끝납니다.",
              SECOND.ASKED: "값을 고쳐야 합니다. 어떻게 고칠지 글로 적으면 에이전트가 그대로 값을 고치고, 고친 뒤에 이 대상이 끝납니다. 적은 글은 웹에만 남습니다.",
              SECOND.SUGGEST: "고쳐야 한다고 적으면 1차 판정한 사람이 다시 정합니다. 까닭을 꼭 적습니다. 지금 값과 승인은 그대로이고, 답이 오면 내가 낸 제안에 보입니다."}
FIX_NAME = SECOND.FIX
EDIT_SAY = " <span class='small'>글만 고치려면 되돌리지 않고 아래 칸에서 고쳐 저장합니다.</span>"
FIX_ASK = "어떻게 고칠지(꼭 적습니다. 무엇을 무엇으로 바꾸는지)"
FIX_HINT = {"db": "예: 이용 조건을 수집으로 바꿉니다", "source": "예: 시기를 1701으로 바꿉니다", "node": "예: 범주를 시설로 바꿉니다",
            "clash": "예: 어긋나지 않음으로 바꿉니다", "exemplar": "예: 때를 1701-02로 바꿉니다", "scene": "예: 누락에서 하나를 뺍니다"}


def fix_hint(i: dict) -> str:
    return FIX_HINT.get(i["kind"], "예: 관계를 쓰임으로 바꿉니다")


def review_out(t: str) -> str:
    if t.startswith("db:"):
        return "라벨과 사유는 웹에만 남습니다(골든 셋에 줄이 없는 대상)."
    return "라벨과 사유가 골든 셋에 들어갑니다." if S.expert_held(t) else "지금은 골든 셋에 없는 대상이라, 나중에 들어가면 라벨과 사유도 함께 들어갑니다."


def left_note(t: str) -> str:
    marks = [m for m in acts.expert_marks(S.app().st.q).get(t, []) if not (S.app().st.val("SELECT key FROM doubt WHERE id = ?", m["id"], default="") or "").startswith(acts.SECOND_KEY)]
    return (f"<p class='small'>연구진이 남긴 '{SECOND.REVIEW}' 라벨이 이미 있습니다. {SECOND.AGREE}해도 그 라벨과 까닭은 남습니다. "
            f"사유를 더하려면 '{SECOND.REVIEW}'를 고릅니다.</p>") if marks else ""


SUG_HOW = "지금 값이 맞으면 동의하고, 제안대로 고치려면 직접 수정에 적습니다."


def ask_of(i: dict) -> str:
    if i["kind"] == "node" and i["value"]["상태"] == "버림":
        return "이 노드를 버린 것(쓰지 않기로 한 것)이 맞습니까?"
    if i["kind"] == "node" and i["value"]["상태"] == "합쳐짐":
        return "이 노드를 다른 노드와 같은 것으로 보아 합친 것이 맞습니까?"
    if i["kind"] == "node" and any((r["row"] or "") == "B3" for r in i["recs"]):
        return "이 노드(사람, 물건, 장소, 의례 같은 대상 하나)를 정식으로 받은 것이 맞습니까? 범주와 이름, 시기, 이은 사전도 맞습니까?"
    return ASK[i["kind"]]


def href(t: str, qs: str = "") -> str:
    return "/second/" + urllib.parse.quote(t, safe=":@") + (f"?{qs}" if qs else "")


def judge_as(tail: str, who: str | None = None) -> str:
    if SECOND.is_judge(S.me() if who is None else who):
        return {"이/가": "내가", "에게": "내게", "의": "내"}[tail]
    return SECOND.judge_word(tail) if "/" in tail else SECOND.judge_word() + tail


def passed(who: str | None = None) -> str:
    return f"{judge_as('에게', who)} 넘김"


def state_mean(state: str) -> str:
    return STATE_MEAN[state].replace("{이}", judge_as("이/가")).replace("{의}", judge_as("의"))


def why_text(i: dict, who: str | None = None) -> str:
    return (i.get("why") or "").replace(SECOND.OPINION, f"{judge_as('의', who)} 의견")


def to_judge(i: dict) -> bool:
    return i["state"] == SECOND.SUGGEST and SECOND.to_judge(i.get("named"), i["last"]["by"])


def copied(i: dict) -> bool:
    return SECOND.copied(i.get("named"), i["last"])


def copied_line(i: dict, who: str | None = None) -> str:
    me = S.me() if who is None else who
    see = "" if SECOND.among(me, [i["named"]["who"]]) else f"{i['named']['who']}님이 "
    return f"{judge_as('의', me)} 의견을 옮겨 적은 값입니다. 맞게 옮겼는지 {see}봅니다."


def badge_of(state: str) -> str:
    return f"<span class='badge {STATE_CLS[state]}' title='{E(state_mean(state))}'>{E(state)}</span>"


def stmt_html(sid: int) -> str:
    r = S.app().st.one("SELECT * FROM stmt WHERE id = ?", sid)
    if r is None:
        return f"진술 {sid}"
    note = r["aspect"] or (_element(r) if r["rel"] == "ekc:depicts" else "")
    return S.rel_sentence(r["rel"], S.nchip(r["s"]), S.nchip(r["o"])) + (f" <span class='small'>({E(note)})</span>" if note else "")


def _element(r) -> str:
    from pipeline.goldset import observed_element
    return observed_element({"relation": r["rel"], "층": r["layer"], "관찰": (loads(r["extra"], {}) or {}).get("obs", "")}, r["note"] or "")


def name_html(i: dict) -> str:
    st = S.app().st
    k, _, t = i["t"].partition(":")
    if k == "stmt":
        return stmt_html(int(t)) + f" <span class='small'>진술 {E(t)}</span>"
    if k == "node":
        return S.nchip(t)
    if k == "clash":
        ids = i["value"]["진술"]
        return "<br>".join(stmt_html(x) + f" <span class='small'>진술 {x}</span>" for x in ids)
    tag = S.badge("구절", "b-same") + " " if k == "source" and P.parent_of(st.val("SELECT extra FROM source WHERE key = ?", t, default="")) else ""
    return tag + E(S.target_title(i["t"]))


def name_text(i: dict) -> str:
    return S.target_title(i["t"])


def val_text(label: str, x) -> str:
    st = S.app().st
    if x in (None, "", [], {}):
        return "<span class='small'>빈칸</span>"
    if label in ("주어", "목적어", "의례", "합친 곳"):
        return S.nchip(str(x))
    if label == "관계":
        return E(S.REL_NAME.get(x, x))
    if label == "갈래":
        return E(S.class_name(x))
    if label == "근거":
        return "<br>".join(f"{E(st.val('SELECT title FROM source WHERE key = ?', a, default='') or a)} {E(b.split(':')[-1] + '면' if b else '')}"
                           f"{' 「' + E(c[:60]) + ('…' if len(c) > 60 else '') + '」' if c else ''}{'' if d == '근거' else ' (' + E(d) + ')'}" for a, b, c, d in x)
    if label in ("사료", "사전 연결"):
        return ", ".join(E(st.val("SELECT title FROM source WHERE key = ?", k, default="") or k) for k in x)
    if label == "진술":
        return ", ".join(f"진술 {E(str(k))}" for k in x)
    if label == "엮음":
        return "<br>".join(UW.val_line(y) for y in x)
    if label == "묘사":
        return "<br>".join(E(str(y)) for y in x)
    if label == "누락":
        return "<br>".join(E(str(y)) for y in x)
    if label == "장면칸":
        return ", ".join(f"{E(c)} {E(s)}" for c, s in x.items())
    if isinstance(x, list):
        return ", ".join(E(str(y)) for y in x)
    return E(str(x))


def now_short(i: dict, v: dict) -> str:
    x, k = i["value"], i["kind"]
    if k == "db":
        return E(x["이용 조건"] or "정하지 않음")
    if k == "source":
        return f"{E(x['자료 종류'] or '없음')}" + (f"({E(x['종류 덧붙임'])})" if x.get("종류 덧붙임") else "") + f", 시기 {E(x['시기'] or '빈칸')}"
    if k == "node":
        return E(S.class_name(x["갈래"])) + (f", {E(x['상태'])}" if x["상태"] != "정식" else "") + (f", 시기 {E(x['시기'])}" if x["시기"] else "")
    if k in ("xstmt", "stmt", "sstmt"):
        g = (edges_of_stmt(v).get(int(i["t"].partition(":")[2])) or {}).get("근거_등급", "")
        j = x["판정"] if x["판정"] and x["맞음과 틀림"] == "맞음" else x["맞음과 틀림"]
        return f"{E(j)}, {E(x['층'] or '층 없음')} 층" + (f" <span class='mono small'>{E(g)}</span>" if g else "") \
            + (" <span class='small'>일부만</span>" if x["일부만"] else "")
    if k == "clash":
        return E(x["상태"]) + (f" ({E(x['종류'])})" if x["종류"] else "")
    if k == "exemplar":
        return f"때 {E(x['때'] or '미상')}, {E(x['승인'])}"
    return f"{E(x['묘사의 출처'] or '출처 없음')}, 누락 {len(x['누락'])}개, {E(x['승인'])}"


def _list_diff(label: str, a: list, b: list) -> tuple[str, str]:
    def one(x, on, tag):
        h = val_text(label, [x])
        return f"<{tag}>{h}</{tag}>" if on else h
    return ("<br>".join(one(x, x not in b, "s") for x in a) or "<span class='small'>빈칸</span>",
            "<br>".join(one(x, x not in a, "b") for x in b) or "<span class='small'>빈칸</span>")


def change_line(k: str, a, b) -> str:
    if isinstance(a, dict) and isinstance(b, dict):
        return f"{E(CRIT.key_name(k))}: " + ", ".join(f"{E(x)} {E(str(a.get(x, '빈칸')))} → {E(str(b.get(x, '빈칸')))}" for x in dict.fromkeys([*a, *b]) if a.get(x) != b.get(x))
    if a and b and isinstance(a, list) and isinstance(b, list):
        cut, put = [x for x in a if x not in b], [x for x in b if x not in a]
        if cut or put:
            return "<br>".join(f"{E(CRIT.key_name(k))}에서 {w}: {val_text(k, [x])}" for w, xs in (("뺌", cut), ("더함", put)) for x in xs)
    return f"{E(CRIT.key_name(k))}: {val_text(k, a)} → {val_text(k, b)}"


def value_table(old: dict | None, new: dict, only: bool = False, heads: tuple[str, str] = ("판정할 때의 값", "지금 값")) -> str:
    if old is None:
        skip = ("요소", "합친 곳") + (() if new.get("층") == "층3" else ("판정", "일부만"))
        return ("<table style='width:auto'>" + "".join(f"<tr><th style='white-space:nowrap'>{E(CRIT.key_name(k))}</th><td>{val_text(k, x)}</td></tr>" for k, x in new.items() if x or k not in skip)
                + "</table>")
    ch = SECOND.changes(old, new)
    ks = list(ch) if only else list(dict.fromkeys([*old, *new]))

    def pair(k: str) -> tuple[str, str]:
        a, b = old.get(k), new.get(k)
        if k in ch and (isinstance(a, list) or isinstance(b, list)):
            return _list_diff(k, a or [], b or [])
        return val_text(k, a), f"<b>{val_text(k, b)}</b>" if k in ch else val_text(k, b)
    return (f"<table><tr><th></th><th>{E(heads[0])}</th><th>{E(heads[1])}</th></tr>" + "".join(
        f"<tr><th style='white-space:nowrap'>{E(CRIT.key_name(k))}</th><td>{a}</td><td>{b}</td></tr>" for k, (a, b) in ((k, pair(k)) for k in ks)) + "</table>")


def rec_change(r) -> str:
    b, a = loads(r["before"], {}), loads(r["after"], {})
    if not isinstance(a, dict):
        return ""
    b = b if isinstance(b, dict) else {}
    if (r["row"] or "") == UW.W.ROW:
        return UW.change_text(b, a)
    node = (r["target"] or "").startswith("node:")

    def nm(k) -> str:
        return CRIT.key_name(k) if node or k != "갈래" else k

    def sh(x) -> str:
        if x in (None, "", [], {}):
            return "빈칸"
        if isinstance(x, dict):
            x = ", ".join(f"{k} {y}" for k, y in x.items() if not isinstance(y, (dict, list))) or ", ".join(map(str, x))
        elif isinstance(x, list):
            x = ", ".join(str(y) if not isinstance(y, (dict, list)) else
                          next((str(z) for z in (y.values() if isinstance(y, dict) else y) if z and not isinstance(z, (dict, list))), "") for y in x)
        x = str(x)
        return x[:120] + ("…" if len(x) > 120 else "")
    out = []
    for k, x in a.items():
        if k in b and b[k] == x:
            continue
        o = b.get(k)
        if o and x and isinstance(o, list) and isinstance(x, list) and all(isinstance(y, str) for y in (*o, *x)):
            d = [f"{E(nm(k))}에서 {w}: {E(sh(ys))}" for w, ys in (("뺌", [y for y in o if y not in x]), ("더함", [y for y in x if y not in o])) if ys]
            if d:
                out += d
                continue
        out.append(f"{E(nm(k))}: " + (f"{E(sh(b[k]))} → " if k in b else "") + E(sh(x)))
    return "<br>".join(out)


def filters() -> tuple[str, str]:
    s, k = S.q("state"), S.q("kind")
    return (s if s in (*SECOND.STATES, LEFT) else ""), (k if k in SECOND.KINDS else "")


def fq(state: str, kind: str) -> str:
    return urllib.parse.urlencode([(a, b) for a, b in (("state", state), ("kind", kind)) if b])


def is_left(i: dict) -> bool:
    return i["state"] not in SECOND.DONE


def picked(bd: list[dict], state: str, kind: str) -> list[dict]:
    return [i for i in bd if (not kind or i["kind"] == kind) and (not state or (is_left(i) if state == LEFT else i["state"] == state))]


def progress(bd: list[dict]) -> str:
    c = SECOND.counts(i["state"] for i in bd)
    return f"전체 <b>{len(bd)}</b> 가운데 끝난 것 <b>{sum(c[s] for s in SECOND.DONE)}</b>"


PROG_CSS = """<style>#second-prog{line-height:1.4;padding:5px 12px}#second-prog .sp-who{list-style:none;margin:0 0 2px;padding:0;max-width:720px;display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:4px 24px;font-size:14px}
#second-prog li{margin:0;min-width:0;overflow-wrap:anywhere}#second-prog .sp-bar{display:block;height:4px;margin-top:1px;border-radius:2px;background:#d3dfec;overflow:hidden}#second-prog .sp-bar i{display:block;height:100%;background:var(--acc)}
@media(max-width:600px){#second-prog .sp-who{grid-template-columns:minmax(0,1fr)}}</style>"""


def prog_html(full: list[dict], v: dict) -> str:
    rows = SECOND.tally(full)
    n, m = sum(r["all"] for r in rows), sum(r["done"] for r in rows)
    fin = SECOND.final(full, v)
    end = ("아직 대상이 없습니다." if not n else "끝난 것은 동의, 전문가 검수 필요, 직접 수정(값에 반영한 것)이고, 모두 끝나면 골든 셋이 최종본이 됩니다." if not fin
           else "모두 끝나 골든 셋이 최종본입니다." if fin == SECOND.FINAL else f"모두 끝났으나 {fin} 아직 최종본이 아닙니다.")

    def li(r: dict) -> str:
        nm = E(r["who"] or "정해지지 않음")
        return (f"<li>{f'<b>{nm}</b>' if SECOND.among(S.me(), [r['who']]) else nm} {r['done']}/{r['all']}" + (f" <span class='small'>답할 제안 {r['ask']}</span>" if r["ask"] else "")
                + (f" <a class='small' href='{U('/second?' + fq(SECOND.ASKED, '') + '#all')}'>반영 전 {r['wait']}</a>" if r["wait"] else "")
                + f"<span class='sp-bar' aria-hidden='true'><i style='width:{100 * r['done'] / r['all'] if r['all'] else 0:.1f}%'></i></span></li>")
    return (f"<div class='xprog' id='second-prog' data-rev='{v.get('_rev', 0)}'><div>전체 <b>{m}/{n}</b></div>"
            + (f"<ul class='sp-who'>{''.join(map(li, rows))}</ul>" if n else "") + f"<div class='small'>{E(end)}</div></div>")


def kg_line(v: dict) -> str:
    full = SECOND.board(S.app().st, v)
    bd = SECOND.live(full)
    if not bd:
        return ""
    c, fin = SECOND.counts(i["state"] for i in bd), SECOND.final(full, v)
    return (f"<p id='second-line'>2차 판정: {progress(bd)} <span class='small'>({E(SECOND.count_text(c))})</span>"
            + {"": "", SECOND.FINAL: ". 모두 끝나 최종본입니다"}.get(fin, f". 모두 끝났으나 {E(fin)} 아직 최종본이 아닙니다") + f". <a href='{U('/second')}'>2차 판정 보기</a></p>")


def who_what(i: dict) -> str:
    last: dict[str, dict[str, str]] = {}
    for r in i["recs"]:
        if not SECOND.is_judge(r["by"]):
            mine = last.pop(r["by"], {})
            key = (r["row"] or "") if i["kind"] == "source" else ""
            mine.pop(key, None)
            last[r["by"]] = {**mine, key: CRIT.said(r["what"], r["target"] or "")}
    return "<br>".join(f"{E(b)}: <span class='small'>{E(', '.join(S.short_text(x, 44) for x in xs.values()))}</span>" for b, xs in last.items()) \
        or "<span class='small'>없음</span>"


def cards():
    from . import second_cards as CARDS
    return CARDS


def side():
    from . import second_side as SIDE
    return SIDE


LIST = "/second"
CARD = "/second/card/"


def num_link(i: dict, qs: str = "") -> str:
    return f"<a class='btn' style='padding:2px 10px' href='{U(href(i['t'], qs))}' title='이 대상을 자세히 봅니다'>{i['n']}</a>"


def see_html(xs: list[dict], v: dict) -> str:
    if not xs:
        return ""
    return (f"<section id='see'><h2>내가 볼 것 <span class='badge b-wait' id='see-n' data-sc-left='all'>{len(xs)}</span></h2>"
            f"{side().wrap(cards().deck(xs, v, S.me()))}</section>")


def came_html(xs: list[dict]) -> str:
    rows = ""
    for i in xs:
        last = i["last"]
        ab = last["extra"].get("무엇에 대한") or ""
        keep = ("<p class='small'>승인에 대한 제안이라, 승인을 되돌린 뒤 서로 다른 두 사람이 다시 승인하거나 거부합니다.</p>" if ab == SECOND.APPROVE else
                f"<details><summary>그대로 둠</summary><form method='post' action='{U('/act')}'>{S.hidden('second_keep', LIST, i['t'])}"
                f"<input type='hidden' name='target' value='{E(i['t'])}'><label>지금 값이 맞다고 보는 까닭(꼭)</label>{S.gold_memo()}"
                "<textarea name='memo' style='min-height:50px'></textarea><button>그대로 둠</button></form></details>")
        rows += (f"<tr><td>{num_link(i)}</td><td>{name_html(i)}</td><td>{about_line(last)}<div class='small'>{_line(last)}</div></td>"
                 f"<td><a class='btn pri' href='{U(rejudge_href(i['t'], ab))}'>고치러 가기</a>{keep}</td></tr>")
    return (f"<section id='came'><h2>내게 온 제안 <span class='badge b-wait'>{len(xs)}</span></h2>"
            "<p class='small'>내가 1차 판정한 것을 고치자는 제안입니다. 고치거나, 지금 값이 맞으면 까닭을 적고 그대로 둡니다. 그러면 제안한 사람이 확인합니다.</p>"
            f"<div style='overflow-x:auto'><table><tr><th style='width:5%'>번호</th><th style='width:30%'>대상</th><th>제안과 까닭</th><th style='width:26%'>할 것</th></tr>{rows}</table></div></section>") if xs else ""


def _my_last_sug(i: dict, who: str) -> tuple[dict, list[dict]]:
    k = max(n for n, r in enumerate(i["hist"]) if r["value"] == SECOND.SUGGEST and SECOND.among(who, [r["by"]]))
    re_ = []
    for r in i["hist"][k + 1:]:
        if r["value"] != SECOND.REJUDGE:
            break
        re_.append(r)
    return i["hist"][k], re_


def undo_form(i: dict, nxt: str, label: str = "되돌리기") -> str:
    rid = SECOND.can_undo(i, S.me())
    return (f"<form method='post' action='{U('/act')}' style='display:inline'>{S.hidden('second_undo', nxt)}<input type='hidden' name='target' value='{E(i['t'])}'>"
            f"<input type='hidden' name='id' value='{rid}'><button class='sm'>{E(label)}</button></form>") if rid else ""


def _answer_forms(i: dict) -> str:
    hid = f"{S.hidden('second_save', LIST)}<input type='hidden' name='target' value='{E(i['t'])}'><input type='hidden' name='seen' value='{E(i['digest'])}'>"
    out = f"<form method='post' action='{U('/act')}'>{hid}<input type='hidden' name='value' value='{SECOND.AGREE}'><button class='pri'>동의</button></form>"
    if SECOND.is_judge(S.me()):
        return out + f"<p><a href='{U(href(i['t']))}'>자세히 보고 판정</a></p>"
    return out + (f"<details><summary>{E(passed())}</summary><form method='post' action='{U('/act')}'>{hid}<input type='hidden' name='value' value='{SECOND.HOLD}'>"
                  f"<input type='hidden' name='over' value='1'><label>넘기는 까닭(꼭)</label>{S.gold_memo()}<textarea name='why' style='min-height:50px'></textarea>"
                  f"<button>{E(passed())}</button></form></details>")


def sent_html(xs: list[dict]) -> str:
    if not xs:
        return ""
    who = S.me()
    rows, ended = {SECOND.ANSWERED: "", SECOND.WAITING: ""}, []
    for i in xs:
        w = SECOND.sug_state(i, who)
        sug, re_ = _my_last_sug(i, who)
        if w not in rows:
            ended.append(f"<tr><td>{num_link(i)}</td><td>{name_html(i)}</td><td>{about_line(sug)}</td><td>{badge_of(i['state'])} <span class='small'>{_line(i['last'])}</span></td></tr>")
            continue
        old = sug["extra"].get("값") or {}
        diff = value_table(old, i["value"], only=True, heads=("전", "후")) if SECOND.changes(old, i["value"]) else "<span class='small'>값은 그대로</span>"
        said = "".join(f"<div><span style='white-space:pre-wrap'>{E(x['why'] or '적지 않음(값을 고침)')}</span> <span class='small'>{_line(x)}</span></div>" for x in re_)
        act = _answer_forms(i) if w == SECOND.ANSWERED else f"{S.badge(w, 'b-wait')} <span class='small'>{E(', '.join(i['who']))}</span> {undo_form(i, LIST)}"
        if w == SECOND.WAITING and i["open"]:
            act = f"{S.badge(w, 'b-wait')} <span class='small'>{E(i['open'])}</span>"
        rows[w] += f"<tr><td>{num_link(i)}</td><td>{name_html(i)}</td><td>{about_line(sug)}</td><td>{diff}</td><td>{said or '<span class=small>아직 없음</span>'}</td><td>{act}</td></tr>"
    n = sum(SECOND.sug_state(i, who) == SECOND.ANSWERED for i in xs)
    tab = "".join(rows.values())
    return (f"<section id='sent'><h2>내가 낸 제안{f' <span class=' + chr(39) + 'badge b-wait' + chr(39) + f'>답이 온 것 {n}</span>' if n else ''}</h2>"
            + (("<p class='small'>답을 보고 맞으면 동의합니다."
                + ("" if SECOND.is_judge(who) else f" 그래도 다르게 보면 까닭을 적어 {E(judge_as('에게'))} 넘깁니다(제안은 한 번만 오갑니다).") + "</p>"
                f"<div style='overflow-x:auto'><table style='min-width:760px'><tr><th style='width:5%'>번호</th><th style='width:20%'>대상</th><th style='width:20%'>내 제안과 까닭</th>"
                f"<th style='width:20%'>전 → 후</th><th>상대의 까닭</th><th style='width:17%'>할 것</th></tr>{tab}</table></div>") if tab else "")
            + (f"<details id='ended'><summary class='small'>끝났거나 넘긴 제안 {len(ended)}개</summary><table><tr><th style='width:5%'>번호</th><th style='width:32%'>대상</th>"
               f"<th>내 제안과 까닭</th><th style='width:24%'>지금</th></tr>{''.join(ended)}</table></details>" if ended else "") + "</section>")


def who_html(i: dict) -> str:
    if not is_left(i):
        return f"<span class='small'>{E(i['last']['by'])} (봄)</span>"
    return E(", ".join(i["who"])) + (" <span class='small'>재판정</span>" if i["state"] == SECOND.SUGGEST and not to_judge(i) else "") + (f"<div class='small'>{E(why_text(i))}</div>" if i["why"] else "")


def lead(bd: list[dict]) -> str:
    team = [f"{x}님" for x in (bd[0]["team"] if bd else [])]
    rest = (f"나머지 가운데 {josa(team[0], '이/가')} 판정한 것은 {josa(team[1], '이/가')}, {josa(team[1], '이/가')} 판정한 것은 {josa(team[0], '이/가')} 봅니다."
            if len(team) == 2 else "나머지는 1차 판정하지 않은 사람이 봅니다.")
    return f"1차 판정한 것을 다른 사람이 하나씩 다시 봅니다. 표시한 것은 {SECOND.judge_word('이/가')} 봅니다. {rest}"


def view_list() -> bytes:
    v = build(S.app().st)
    full = SECOND.board(S.app().st, v)
    bd = SECOND.live(full)
    my = SECOND.mine(full, S.me())
    top = see_html(my["볼_것"], v) + came_html(my["온_제안"]) + sent_html(my["낸_제안"])
    n_ans = sum(SECOND.sug_state(i, S.me()) == SECOND.ANSWERED for i in my["낸_제안"])
    jump = [f"<a href='#{a}'>{t}</a> <b{" data-sc-left='all'" if a == 'see' else ''}>{n}</b>" for a, t, n in (("see", "내가 볼 것", len(my["볼_것"])), ("came", "내게 온 제안", len(my["온_제안"])), ("sent", "답이 온 내 제안", n_ans)) if n]
    if len(jump) > 1:
        top = f"<p id='jump'>{', '.join(jump)}</p>" + top
    unset = "" if SECOND.judge_name() else "<p class='flash f-warn'>2차 판정 담당자가 아직 정해지지 않아 아무도 저장할 수 없습니다(설정 파일의 [site] second_judge).</p>"
    state, kind = filters()
    body = (f"<h1>2차 판정</h1>{unset}<p class='lead'>{E(lead(full))}</p>"
            + PROG_CSS + prog_html(full, v)
            + (top or "<p id='none'>지금 내가 볼 것이 없습니다.</p>")
            + f"<details id='all'{' open' if state or kind or S.q('all') else ''}><summary><b>전체 표</b> {len(bd)}개</summary>{table_html(bd, v, state, kind)}{fold_html(full, v)}{gone_html(full)}</details>"
            "<script>(function(){function o(){var h=location.hash,d=document.getElementById('all'),x=/^#s\\d+$/.test(h)&&document.getElementById(h.slice(1));"
            "if(x&&d&&!d.open){d.open=true;x.scrollIntoView({block:'center'});}}o();window.addEventListener('hashchange',o);})();</script>")
    return S.page("2차 판정", body, "second")


def view_card(target: str) -> bytes | None:
    st = S.app().st
    v = build(st)
    target = SECOND.canon_of(st, target)
    full = SECOND.board(st, v)
    i = next((x for x in full if x["t"] == target), None)
    if i is None:
        return None
    h = cards().card(i, v, S.me(), LIST, S.q("err")) + prog_html(full, v)
    try:
        h = S.gloss().html(h)
    except Exception:
        pass
    return h.encode("utf-8")


def table_html(bd: list[dict], v: dict, state: str, kind: str) -> str:
    marks = acts.expert_marks(S.app().st.q)

    def link(s: str, k: str, text: str, n: int, on: bool) -> str:
        return f"<a class='badge{' b-same' if on else ''}' href='{U('/second?' + (fq(s, k) or 'all=1') + '#all')}'>{'✓ ' if on else ''}{E(text)} {n}</a>"
    sbase, kbase = picked(bd, "", kind), picked(bd, state, "")
    sline = " ".join([link("", kind, "모두", len(sbase), not state), link(LEFT, kind, LEFT, sum(map(is_left, sbase)), state == LEFT)]
                     + [link(s, kind, s, sum(1 for i in sbase if i["state"] == s), state == s) for s in SECOND.STATES])
    kline = " ".join([link(state, "", "모두", len(kbase), not kind)]
                     + [link(state, k, t, sum(1 for i in kbase if i["kind"] == k), kind == k) for k, t in SECOND.KINDS.items()])
    rows, grp = [], None
    sel = picked(bd, state, kind)
    for i in sel:
        if i["kind"] != grp:
            grp = i["kind"]
            rows.append(f"<tr class='grp'><th colspan='7'>{E(SECOND.KINDS[grp])} <span class='small' style='font-weight:400'>"
                        f"{sum(1 for x in sel if x['kind'] == grp)}개</span></th></tr>")
        ab = (i["last"] or {}).get("extra", {}).get("무엇에 대한") if i["state"] in (SECOND.SUGGEST, SECOND.AGAIN) else ""
        rows.append(f"<tr id='s{i['n']}'><td>{num_link(i, fq(state, kind))}</td><td>{E(SECOND.KINDS[i['kind']])}</td>"
                    f"<td>{name_html(i)}{(' ' + S.badge(S.EXPERT_LAB, 'b-doubt')) if marks.get(i['t']) else ''}</td><td>{now_short(i, v)}</td>"
                    f"<td>{who_what(i)}</td><td>{who_html(i)}</td><td>{badge_of(i['state'])}{(' <span class=small>' + E(CRIT.key_name(ab)) + '</span>') if ab else ''}"
                    + (f"<div><a href='{U(href(i['t'], fq(state, kind)))}#judge' title='적은 글이 채워진 칸이 열립니다'>고치기</a></div>" if SECOND.can_edit(i, S.me()) else "") + "</td></tr>")
    return (f"<p class='small'>번호를 누르면 그 대상의 지금 값, 1차 판정과 메모, 근거 원문이 한 화면에 열립니다. 누구나 볼 수 있고, 저장은 {E(SECOND.judge_word('과/와'))}, 그것을 1차 판정하지 않은 사람만 됩니다.</p>"
            "<details><summary class='small'>상태의 뜻</summary><ul class='tight small'>"
            + "".join(f"<li>{badge_of(s)} {E(state_mean(s))}</li>" for s in SECOND.STATES) + "</ul></details>"
            f"<p class='small' style='line-height:2'>상태: {sline}<br>종류: {kline}</p>"
            + (f"<div style='overflow-x:auto'><table style='min-width:760px'><tr><th style='width:5%'>번호</th><th style='width:9%'>종류</th><th style='width:28%'>이름</th><th style='width:16%'>지금 값</th>"
               f"<th style='width:18%'>1차 판정</th><th style='width:13%'>볼 사람</th><th style='width:11%'>2차 판정</th></tr>{''.join(rows)}</table></div>" if rows else
               "<p>거르기에 맞는 대상이 없습니다.</p>" if bd else "<p>아직 1차 판정한 것이 없습니다. 할 일에서 판정하면 여기에 저절로 나옵니다.</p>"))


def fold_html(bd: list[dict], v: dict) -> str:
    xs = [i for i in bd if i["fold"]]
    if not xs:
        return ""
    head = "곧 바뀔 씬의 판정" if any(i["fold"] == UW.W.WAITING for i in xs) else "바뀐 씬의 판정"
    return (f"<details id='fold'><summary><b>{head}</b> {len(xs)}개 <span class='small'>(새 씬이 대신할 옛 씬과 그 씬만 가진 줄이라 남은 수와 최종본에 세지 않습니다. 판정하지 않아도 됩니다)</span></summary>"
            "<table><tr><th style='width:5%'>번호</th><th style='width:12%'>종류</th><th>이름</th><th style='width:20%'>지금 값</th><th style='width:13%'>2차 판정</th></tr>"
            + "".join(f"<tr><td><a class='btn' style='padding:2px 10px' href='{U(href(i['t']))}'>{i['n']}</a></td><td>{E(SECOND.KINDS[i['kind']])}</td><td>{name_html(i)}</td>"
                      f"<td>{now_short(i, v)}</td><td>{badge_of(i['state'])}</td></tr>" for i in xs) + "</table></details>")


def gone_html(bd: list[dict]) -> str:
    rows = SECOND.gone(S.app().st, bd)
    if not rows:
        return ""
    return (f"<details id='gone'><summary class='small'>없어진 대상 {len(rows)}개(2차 판정을 적은 뒤 거두거나 지운 것. 세지 않음)</summary><table>"
            "<tr><th style='width:30%'>대상</th><th style='width:20%'>마지막에 적은 것</th><th>적은 글</th></tr>"
            + "".join(f"<tr><td class='mono small' style='overflow-wrap:anywhere'>{E(r['target'])}</td><td>{E(r['value'])} <span class='small'>{_line(r)}</span></td>"
                      f"<td>{about_line(r)}</td></tr>" for r in rows) + "</table></details>")


def view_target(target: str) -> bytes | None:
    st = S.app().st
    v = build(st)
    target = SECOND.canon_of(st, target)
    bd = SECOND.board(st, v)
    i = next((x for x in bd if x["t"] == target), None)
    if i is None:
        return None
    state, kind = filters()
    qs = fq(state, kind)
    bd = SECOND.live(bd)
    seq = picked(bd, state, kind)
    prev = next((x for x in reversed(seq) if x["n"] < i["n"]), None)
    nxt = next((x for x in seq if x["n"] > i["n"]), None)
    lst = "/second" + (f"?{qs}" if qs else "") + f"#s{i['n']}"
    nav = " ".join(([f"<a href='{U(href(prev['t'], qs))}'>← 앞({prev['n']})</a>"] if prev else [])
                   + ([f"<a href='{U(href(nxt['t'], qs))}'>다음({nxt['n']}) →</a>"] if nxt else []))
    flt = ", ".join(x for x in (state, SECOND.KINDS.get(kind, "")) if x)
    S._req.sub = (f"<div class='crumb'><a href='{U(lst)}'>2차 판정</a> › {E(SECOND.KINDS[i['kind']])} › <b>{E(name_text(i))}</b> "
                  f"<span class='small'>{i['n']}번째 / 전체 {len(bd)}{(', 거르기: ' + E(flt)) if flt else ''}</span> {nav}</div>")
    hist = SECOND.history(st, target)
    here = href(target, qs)
    no = SECOND.can_save(i, S.me())
    form = judge_form(i, v, here) if not no else (
        f"<div class='card' id='judge'><h3 style='margin-top:0'>2차 판정</h3><p>보기만 할 수 있습니다. {E(no)}. "
        "1차 판정을 고칠 때는 할 일이나 아래 고리의 화면에서 합니다.</p></div>")
    turn = f"<div class='small'>볼 사람: {who_html(i)}</div>" if is_left(i) and not i["fold"] and i["state"] != SECOND.ASKED else ""
    undo = undo_form(i, here)
    orig = S.doubt_target(target, v)[2]
    body = (f"<div class='ask'><div class='small'>2차 판정: {E(SECOND.KINDS[i['kind']])} {badge_of(i['state'])}</div><div class='q'>{E(ask_of(i))}</div>"
            f"<div style='margin-top:6px'>{subject(i, v)}</div>{turn}</div>"
            + ("<p class='flash f-warn'>다른 씬으로 바뀔(또는 바뀐) 씬에만 걸린 것이라 남은 수와 최종본에 세지 않습니다. 판정하지 않아도 됩니다.</p>" if i["fold"] else "")
            + experts(i)
            + (S.paired_box(int(target[5:])) if target.startswith("stmt:") else "")
            + again_box(i) + f"<h3>지금 값</h3>{value_table(None, shown(i))}{grade_line(i, v)}"
            + f"<h3>1차 판정</h3>{people(i)}"
            + f"<h3>근거</h3>{evidence(i, v)}{note_box(i)}"
            + rules(i) + doubts(i) + hints(i)
            + f"<h3>앞선 2차 판정</h3>{past(hist)}{f'<p>내가 마지막에 적은 것 {undo}{EDIT_SAY if SECOND.can_edit(i, S.me()) else ''}</p>' if undo else ''}" + form
            + f"<p class='small'>{nav} <a href='{U(lst)}'>목록으로</a>"
            + (f" / <a href='{U(orig)}'>1차 판정하던 화면 보기</a>" if orig else "") + "</p>")
    return S.page("2차 판정: " + SECOND.KINDS[i["kind"]], body, "second")


def note_box(i: dict) -> str:
    t = SECOND.note_of(S.app().st, i)
    return f"<div class='draft'><b>에이전트 의견</b> <span class='small'>틀릴 수 있음</span><br>{E(t)}</div>" if t else ""


def shown(i: dict) -> dict:
    return {k: "정하지 않음" if k == "맞음과 틀림" and i["open"] else x
            for k, x in i["value"].items() if not (k == "근거" and i["t"].startswith("stmt:"))}


def subject(i: dict, v: dict) -> str:
    k, _, t = i["t"].partition(":")
    st = S.app().st
    if k == "stmt":
        r = st.one("SELECT owner FROM stmt WHERE id = ?", int(t))
        ow = S.owner_label(r["owner"] or "") if r["owner"] else ""
        return stmt_html(int(t)) + f" <span class='small'>진술 {E(t)}{(', ' + ow) if ow else ''}</span>"
    if k == "node":
        return S.nlink(t)
    if k == "exemplar":
        return f"<a href='{U('/x/' + t)}'>{E(name_text(i))}</a>"
    return name_html(i) + (f" <span class='mono small'>{E(t)}</span>" if k == "source" else "")


def grade_line(i: dict, v: dict) -> str:
    if not i["t"].startswith("stmt:"):
        return ""
    g = (edges_of_stmt(v).get(int(i["t"][5:])) or {}).get("근거_등급", "")
    return f"<p class='small'>근거 등급: {S.grade_html(g)}</p>" if g else ""


def _line(row: dict) -> str:
    return f"{E(S._when(row['at']))} {E(row['by'] or '')}"


def about_line(row: dict) -> str:
    if row["value"] == SECOND.ASKED:
        return f"<div><b>어떻게 고칠지</b> <span style='white-space:pre-wrap'>{E(row['fix'])}</span></div>"
    if row["value"] == SECOND.REVIEW:
        return f"<div><b>사유</b> <span style='white-space:pre-wrap'>{E(row['why'])}</span></div>"
    ab = row["extra"].get("무엇에 대한")
    return ((f"<div><b>무엇에 대한 제안</b> {E(CRIT.key_name(ab))}</div>" if ab else "")
            + (f"<div><b>고칠 값</b> <span style='white-space:pre-wrap'>{E(row['fix'])}</span></div>" if row["fix"] else "")
            + f"<div><b>까닭</b> <span style='white-space:pre-wrap'>{E(row['why'] or '적지 않음')}</span></div>")


def again_box(i: dict) -> str:
    last = i["last"]
    if i["open"] and i["state"] in (SECOND.YET, SECOND.AGAIN):
        was = f"<p class='small' style='margin:2px 0'>앞 판정 <b>{E(last['value'])}</b> {_line(last)}</p>{about_line(last)}" if last else ""
        return (f"<div class='card' id='again'><h3 style='margin-top:0'>1차에서 다시 정해야 할 값입니다</h3>"
                f"<p style='margin:4px 0'>{E(i['open'])}. 1차 판정을 되돌렸거나 아직 정하지 않았습니다. 다시 정하면 동의할 수 있습니다.</p>{was}</div>")
    if last is None:
        return ""
    old = last["extra"].get("값") or {}
    if i["state"] == SECOND.ASKED:
        ch = value_table(old, i["value"], only=True, heads=("적을 때의 값", "지금 값")) if SECOND.changes(old, i["value"]) else ""
        return (f"<div class='card' id='again'><h3 style='margin-top:0'>직접 수정: 값에 반영하기를 기다립니다</h3><p class='small' style='margin:2px 0'>{_line(last)}</p>{about_line(last)}"
                + (f"<p style='margin:10px 0 2px'><b>적은 뒤에 바뀐 값</b></p>{ch}" if ch else "")
                + "<p class='small'>에이전트가 이 글대로 값을 고치면 끝납니다. 그 전에는 적은 사람이 되돌리거나 다시 적을 수 있습니다.</p></div>")
    diff = value_table(old, i["value"], only=True) if SECOND.changes(old, i["value"]) else "<p class='small'>값은 판정할 때와 같습니다.</p>"
    if i["state"] == SECOND.AGAIN and last["value"] == SECOND.SUGGEST:
        return (f"<div class='card' id='again'><h3 style='margin-top:0'>다시 확인: 수정 제안을 재판정했습니다</h3>"
                f"<p style='margin:4px 0'><b>수정 제안</b> <span class='small'>{_line(last)}</span></p>{about_line(last)}"
                + "".join(f"<p style='margin:10px 0 2px'><b>재판정</b> <span class='small'>{_line(r)}</span></p>"
                          f"<div><b>까닭</b> <span style='white-space:pre-wrap'>{E(r['why'] or '적지 않음(값을 고침)')}</span></div>" for r in i["re"])
                + f"<p style='margin:10px 0 2px'><b>제안할 때의 값과 지금 값</b></p>{diff}"
                f"<p class='small'>지금 값이 맞으면 동의를 고릅니다."
                + (" 더 고쳐야 하면 직접 수정에 적습니다." if SECOND.is_judge(last["by"]) or SECOND.is_judge(S.me()) else f" 그래도 다르게 보면 {E(judge_as('에게'))} 넘깁니다.") + "</p></div>")
    if i["state"] == SECOND.AGAIN and copied(i):
        did = "".join(f"<li>{change_line(k, a, b)}</li>" for k, (a, b) in (last["extra"].get("바뀐 값") or {}).items())
        return (f"<div class='card' id='again'><h3 style='margin-top:0'>다시 확인: {E(copied_line(i))}</h3>"
                f"<p style='margin:4px 0'><b>옮겨 적은 판정</b> {E(last['value'])} <span class='small'>{_line(last)}</span></p>{about_line(last)}"
                + (f"<div><b>그때 고친 값</b><ul class='tight'>{did}</ul></div>" if did else "")
                + (f"<p style='margin:10px 0 2px'><b>그 뒤에 바뀐 값</b></p>{diff}" if SECOND.changes(old, i["value"]) else "<p class='small'>그 뒤로 값은 그대로입니다.</p>") + "</div>")
    if i["state"] == SECOND.AGAIN:
        return (f"<div class='card' id='again'><h3 style='margin-top:0'>다시 확인: 2차 판정 뒤 값이 바뀌었습니다</h3>"
                f"<p style='margin:4px 0'>앞 판정 <b>{E(last['value'])}</b> <span class='small'>{_line(last)}</span></p>{about_line(last) if last['value'] == SECOND.REVIEW else ''}{diff}"
                f"<p class='small'>지금 값을 다시 보고 고릅니다.</p></div>")
    if i["state"] == SECOND.SUGGEST:
        rip = SECOND.changes(old, i["value"])
        if rip and last["extra"].get("무엇에 대한") == SECOND.APPROVE and i["value"].get("승인") == SECOND.golden.WAIT:
            return (f"<div class='card' id='again'><h3 style='margin-top:0'>수정 제안: 재판정을 기다립니다</h3>"
                    f"<p class='small' style='margin:2px 0'>{_line(last)}</p>{about_line(last)}"
                    f"<p style='margin:10px 0 2px'>승인을 다시 열었습니다. 서로 다른 두 사람이 다시 승인하거나 거부하면 재판정이 끝납니다.</p></div>")
        head = (f"{judge_as('의')} 의견에 대한 것이라 {judge_as('이/가')} 정합니다" if to_judge(i) else "재판정을 기다립니다")
        return (f"<div class='card' id='again'><h3 style='margin-top:0'>수정 제안: {E(head)}</h3>"
                f"<p class='small' style='margin:2px 0'>{_line(last)}</p>{about_line(last)}"
                + (f"<p style='margin:10px 0 2px'>다른 것을 고친 여파로 값이 바뀌었습니다. {'제안에 대한 답' if to_judge(i) else '재판정'}은 아직입니다.</p>{diff}" if rip else "")
                + (f"<p class='small'>{SUG_HOW}</p>" if to_judge(i) and SECOND.is_judge(S.me()) else "") + "</div>")
    if i["state"] == SECOND.HOLD:
        return (f"<div class='card' id='again'><h3 style='margin-top:0'>{E(judge_as('에게')) + ' 넘겼습니다' if last['extra'].get(SECOND.OVER) else '보류해 두었습니다'}</h3>"
                f"<p class='small' style='margin:2px 0'>{_line(last)}</p>{about_line(last)}</div>")
    return ""


def people(i: dict) -> str:
    rows = "".join(
        f"<tr><td class='small' style='white-space:nowrap'>{E(S._when(r['at'] or ''))}</td><td style='white-space:nowrap'>{E(r['by'])}"
        f"{(' ' + S.badge('2차 판정 담당자', 'b-same')) if SECOND.is_judge(r['by']) else ''}</td><td>{E(CRIT.said(r['what'], r['target'] or ''))}</td>"
        f"<td class='small' style='overflow-wrap:anywhere'>{rec_change(r)}</td><td style='white-space:pre-wrap;overflow-wrap:anywhere'>{E(r['memo'] or '')}</td></tr>" for r in i["recs"])
    if not rows:
        return "<p class='small'>1차 판정의 기록이 없습니다.</p>"
    return ("<div style='overflow-x:auto'><table style='min-width:640px'><tr><th style='width:12%'>때</th><th style='width:10%'>누가</th><th style='width:20%'>무엇을</th>"
            f"<th style='width:28%'>바뀐 값</th><th>메모</th></tr>{rows}</table></div>")


def past(hist: list[dict]) -> str:
    if not hist:
        return "<p class='small'>아직 없습니다.</p>"
    out, live_ = [], {r["id"] for r in SECOND.effective(hist)}
    for r in hist:
        if r["value"] == SECOND.UNDO:
            out.append(f"<tr><td class='small' style='white-space:nowrap'>{E(S._when(r['at']))}</td><td style='white-space:nowrap'>{E(r['by'] or '')}</td>"
                       f"<td>{S.badge(SECOND.UNDO, 'b-off')}</td><td class='small'>앞의 것을 되돌림</td></tr>")
            continue
        ch, kept, back = (r["extra"].get(k) for k in ("바뀐 값", "승인 유지", "승인 대기로"))
        st = S.app().st
        val = badge_of(r["value"]) if r["value"] in SECOND.VALUES else S.badge("재판정", "b-same")
        val += (f" {S.badge(passed(), 'b-wait')}" if r["extra"].get(SECOND.OVER) else "") + ("" if r["id"] in live_ else " <span class='small'>(되돌림)</span>")
        more = "".join(f"<div class='small'>{change_line(k, a, b)}</div>" for k, (a, b) in (ch or {}).items())
        more += f"<div class='small'>승인을 유지함: {E(', '.join(SECOND.title_of(st, k) for k in kept))}</div>" if kept else ""
        more += f"<div class='small'>승인 대기로 돌림: {E(', '.join(SECOND.title_of(st, k) for k in back))}</div>" if back else ""
        out.append(f"<tr><td class='small' style='white-space:nowrap'>{E(S._when(r['at']))}</td><td style='white-space:nowrap'>{E(r['by'] or '')}</td>"
                   f"<td>{val}</td><td>{about_line(r)}{more}</td></tr>")
    return (f"<table id='past'><tr><th style='width:12%'>때</th><th style='width:10%'>누가</th><th style='width:12%'>값</th><th>적은 것</th></tr>"
            f"{''.join(out)}</table>")


def rules(i: dict) -> str:
    out = ""
    for k in RULE_ROWS[i["kind"]]:
        r = S.app().rules.get(k)
        if r and r.get("규칙"):
            out += (f"<p style='margin:8px 0 2px'><b>{E(k)}. {E(r.get('판정 항목', ''))}</b></p><p class='small' style='margin:0'>값: {E(r.get('값', ''))}</p>"
                    f"<p style='margin:2px 0'>{E(r.get('규칙', ''))}</p>")
    return f"<details id='rule'><summary>규칙 보기</summary>{out}</details>" if out else ""


def experts(i: dict) -> str:
    return S.expert_html(i["t"])


def doubts(i: dict) -> str:
    st = S.app().st
    k, _, t = i["t"].partition(":")
    ts = [i["t"]]
    if k == "node":
        ts += [f"node:{r['id']}" for r in st.q("SELECT id FROM node WHERE replaced_by = ?", t)]
    elif k == "scene":
        ts += [f"cell:{t}/{c}" for c in golden.CELLS]
    rows = st.q(f"SELECT * FROM doubt WHERE target IN ({','.join('?' * len(ts))}) AND COALESCE(key, '') NOT LIKE ? ORDER BY id", *ts, acts.SECOND_KEY + "%")
    if not rows:
        return ""
    lis = "".join(f"<li style='margin:8px 0'>{S.badge(r['state'], 'b-ok' if r['state'] == '풂' else 'b-doubt')} {E(r['text'])} <span class='small'>({E(r['by'] or '')})</span>"
                  f"{S.quotes_tr(r['text'])}" + (f"<div><b>{'남긴 까닭' if r['state'] == acts.DOUBT_LEFT else '답'}</b> <span style='white-space:pre-wrap'>{E(r['answer'])}</span> <span class='small'>({E(r['answered_by'] or '')})</span></div>"
                                                if r["answer"] else "") + "</li>" for r in rows)
    return f"<details id='doubts'><summary>여기 걸린 의심과 그 답 {len(rows)}개(참고)</summary><ul class='tight'>{lis}</ul></details>"


def hints(i: dict) -> str:
    rows = [r for r in HINT_ROWS[i["kind"]] if S.hint_of(i["t"], r) is not None or S.paper_hint_of(i["t"], r) is not None]
    return "".join((f"<p class='small' style='margin:10px 0 -6px'>{E(S.ROWS[r][0])}의 힌트</p>" if len(rows) > 1 else "") + S.hint_box(i["t"], (r,)) for r in rows)


def evidence(i: dict, v: dict) -> str:
    st = S.app().st
    k, _, t = i["t"].partition(":")
    if k == "stmt":
        return stmt_evidence(int(t), v)
    if k == "clash":
        memo = st.val("SELECT memo FROM clash WHERE id = ?", int(t), default="") or ""
        return ((f"<div class='doubt'>{E(memo)}{S.quotes_tr(memo)}</div>" if memo else "")
                + "".join(f"<h4>{stmt_html(x)} <a class='small' href='{U(href(f'stmt:{x}'))}'>진술 {x}</a> <span class='small'>층 "
                          f"{E(st.val('SELECT layer FROM stmt WHERE id = ?', x, default='') or '')}</span></h4>{S.ev_list(x)}{S.passages_of_stmt(x)}"
                          for x in i["value"]["진술"]))
    if k == "node":
        n = st.one("SELECT * FROM node WHERE id = ?", t)
        dl = "".join(f"<li><a href='{H(d.get('url', ''))}' target='_blank' rel='noopener'>{E(d.get('db', ''))} {E(d.get('title', ''))}</a> "
                     f"<span class='mono small'>{E(d.get('key', ''))}</span></li>" for d in (loads(n["dict"], []) or []))
        used = st.q("SELECT id FROM stmt WHERE (s = ? OR o = ?) AND state != '거부' ORDER BY id", t, t)
        return (f"<p style='margin:4px 0'><b>이은 사전</b></p><ul class='tight'>{dl or '<li class=small>없음</li>'}</ul>{S.passages_of_node(n)}"
                f"<details><summary class='small'>이 노드를 쓰는 진술 {len(used)}개</summary><ul class='tight'>"
                + "".join(f"<li>{stmt_html(r['id'])} <span class='small'>진술 {r['id']}</span></li>" for r in used[:60]) + "</ul></details>")
    if k == "source":
        return source_evidence(t, v)
    if k == "db":
        d = st.one("SELECT * FROM dbinfo WHERE db = ?", t)
        n, alone = RIGHTS.impact(st, t)
        return (f"<ul class='tight'><li>라이선스: {E(d['license'] or '모름')}</li><li>기계가 라이선스로 고른 값: {E(d['rights_default'] or '없음')}</li>"
                f"<li>근거목록에 든 이 DB의 자료 {st.val('SELECT COUNT(*) FROM source WHERE db = ?', t, default=0):,}건</li>"
                f"<li>이 DB를 근거로 든 진술 {n}개(그 가운데 다른 근거가 없는 것 {alone}개)</li></ul>")
    if k == "exemplar":
        return exemplar_evidence(t, v)
    return scene_evidence(t, v)


def stmt_evidence(sid: int, v: dict) -> str:
    st = S.app().st
    r = st.one("SELECT * FROM stmt WHERE id = ?", sid)
    own = f"<h4>이 줄에 붙은 근거</h4>{S.ev_list(sid)}"
    srow = next((s for s in v["scenes"].values() if s["code"] == (r["owner"] or "")), None) if r["owner"] else None
    if r["rel"] != "ekc:depicts" or srow is None:
        return own + S.passages_of_stmt(sid)
    desc, miss = S.desc_quotes(sid, srow)
    spages = S.scene_pages(srow)
    xs = loads(srow["exemplar"], []) or []
    rows = st.q(f"SELECT * FROM stmt WHERE owner IN ({','.join('?' * len(xs)) or 'NULL'}) AND (s = ? OR o = ?) AND state != '거부'", *xs, r["o"], r["o"])
    norm = st.q("SELECT * FROM stmt WHERE layer = '층2' AND (s = ? OR o = ?) AND state != '거부' ORDER BY rel, id", r["o"], r["o"])
    dpg = {x["pid"] for x in desc}
    exd = RIGHTS.excluded(st)
    evq = [(e["passage"], e["quote"]) for y in (*rows, *norm, r)
           for e in st.q("SELECT src, passage, quote FROM stmt_ev WHERE stmt = ? AND passage != ''", y["id"]) if RIGHTS.src_db(e["src"]) not in exd]
    ecol = ("<div class='card ecol'><h3 style='margin-top:0'>비교할 근거</h3><h4>이 일의 기록 정리(사료 기준)</h4>"
            + (S.cmp_html(v, rows, dpg) if rows else "<p class='small'>이 요소를 말하는 줄이 없습니다.</p>")
            + "<h4>층2</h4>" + (S.cmp_html(v, norm, dpg) if norm else "<p class='small'>이 요소를 말하는 줄이 없습니다.</p>") + "</div>")
    return (own + f"<div class='two dj'>{S.desc_col(sid, srow, desc, miss, (loads(r['extra'], {}) or {}).get('obs', ''))}{ecol}</div>"
            + S.d1_pages(sid, desc, evq, spages))


def source_evidence(key: str, v: dict) -> str:
    st = S.app().st
    r = st.one("SELECT * FROM source WHERE key = ?", key)
    ex = loads(r["extra"], {}) or {}
    par = P.parent_of(ex)
    links = ([f"<a class='btn' href='{U(S.source_text_href(key))}' target='_blank'>원문 면 열기(새 탭)</a>"] if S.source_text_href(key) else []) \
        + ([f"<a href='{H(r['url'])}' target='_blank' rel='noopener'>AKS DB에서 열기</a>"] if r["url"] else [])
    span = "" if par else P.page_span(st, key)
    out = f"<p>{' '.join(links)}{f' <span>이 자료의 범위: 원문 {E(span)}</span>' if span else ''}</p>" if links else ""
    if par:
        rng = ex.get(P.RANGE) or {}
        try:
            txt = S.part_preview(P.resolve(st, par, rng.get("시작_면", ""), rng.get("시작_글", ""), rng.get("끝_면", ""), rng.get("끝_글", "")))
        except P.PartError as e_:
            txt = f"<p class='small'>범위의 글을 지금 원문에서 찾지 못했습니다: {E(str(e_))}</p>"
        out += (f"<p style='margin:4px 0'>위 자료 <a href='{U(href('source:' + par))}'>{E(st.val('SELECT title FROM source WHERE key = ?', par, default='') or par)}</a>의 "
                f"한 대목(구절), 범위 <b>{E(P.range_label(rng))}</b></p><details open><summary class='small'>범위의 글</summary>{txt}</details>")
    else:
        art = re.fullmatch(r"장서각센터:(JSK_WA_K\w+)", key)
        p0 = st.one("SELECT * FROM passage WHERE article = ? ORDER BY ord LIMIT 1", art.group(1)) if art else None
        if p0:
            rec, a = p0["record"].replace("JSK_WA_", ""), p0["article"].replace("JSK_WA_", "")
            out += f"<details><summary>원문 첫 면 보기</summary>{S.passage_card(p0, rec, a, S.trans_of(p0['id']))}</details>"
        hj = (ex.get("해제") or ex.get("definition") or "").strip()
        out += f"<details><summary class='small'>DB가 붙인 설명(앞 600자)</summary><p class='small pre'>{E(hj[:600])}</p></details>" if hj else ""
    em = edges_of_stmt(v)
    rows = "".join(f"<tr><td>{stmt_html(x['stmt'])} <span class='small'>진술 {x['stmt']}</span></td><td>{E(x['page'] or '면 없음')}</td>"
                   f"<td>{f'「{E(x["quote"][:120])}{"…" if len(x["quote"]) > 120 else ""}」' if x['quote'] else S.NOQ_BADGE}{S.tr_line(x['passage'], x['quote']) if x['passage'] and x['quote'] else ''}</td>"
                   f"<td class='mono small' style='white-space:nowrap'>{E((em.get(x['stmt']) or {}).get('근거_등급', ''))}</td></tr>"
                   for x in acts.part_lines(st, key)[:40] if x["state"] != "거부")
    return out + (f"<h4>이 자료를 근거로 든 줄(앞 40개)</h4><table><tr><th>진술</th><th>면</th><th>인용</th><th>등급</th></tr>{rows}</table>" if rows else
                  "<p class='small'>이 자료를 근거로 든 진술이 없습니다.</p>")


def exemplar_evidence(xid: str, v: dict) -> str:
    st = S.app().st
    x = v["exemplars"][xid]
    src = "".join(f"<li>사료 {E(str(s.get('no', '')))} {E(s.get('title', ''))} "
                  + " ".join(S.page_link(p) for p in s.get("passages") or []) + (f" 「{E(s['quote'])}」" if s.get("quote") else "") + "</li>"
                  for s in loads(x["sources"], []) or [])
    rows = st.q("SELECT * FROM stmt WHERE owner = ? AND state != '거부' ORDER BY rel, id", xid)
    return (f"<p>{S.dbl_badge('exemplar', xid)}</p><p style='margin:4px 0'><b>사료</b></p><ul class='tight'>{src or '<li class=small>없음</li>'}</ul>"
            f"<details open><summary>이 사료 기준의 줄 {len(rows)}개</summary>{S.x_view_table(v, rows)}</details>")


def scene_evidence(sid: str, v: dict) -> str:
    s = v["scenes"][sid]
    ex = loads(s["extra"], {}) or {}
    if sid in v["weaves"]:
        return (f"<p>{S.dbl_badge('scene', sid)}{UW.seat_badge(v, sid)}</p>{UW.block(v, sid)}<h4>장면칸</h4>{S.cells_html(v, sid)}"
                f"<p class='small'>받아들임 조건: {E(' / '.join(scene_unmet(v, sid)) or '모두 채움')}. 엮은 진술마다의 판정은 목록의 그 진술에서 봅니다.</p>")
    tl = ""
    for t in loads(s["texts"], []) or []:
        ps = t.get("passages") or []
        tl += (f"<details><summary>{E(t.get('label') or '씬의 글')} {E(ps[0].split(':')[-1] + '~' + ps[-1].split(':')[-1] + '면') if ps else ''}</summary>"
               f"<div class='two'><div class='txt ev-box'>{E(t.get('text') or '')}</div><div>{S.pages_trans(ps)}</div></div></details>")
    miss, mev = loads(s["missing"], []) or [], ex.get("missing_ev") or {}
    unmet = scene_unmet(v, sid)
    return (f"<p>{S.dbl_badge('scene', sid)}</p>" + (f"<p>요약: {E(s['summary'])}</p>" if s["summary"] else "") + tl
            + f"<h4>장면칸</h4>{S.cells_html(v, sid)}"
            f"<h4>누락(있어야 하는데 묘사에 없는 것)</h4><ul class='tight'>"
            + ("".join(f"<li>{E(m)}{S.miss_ev_html(mev.get(m))}</li>" for m in miss) or "<li class='small'>없음</li>") + "</ul>"
            f"<p class='small'>받아들임 조건: {E(' / '.join(unmet)) if unmet else '모두 채움'}. 이 씬의 줄마다의 판정은 목록의 '층3 줄'에서 봅니다.</p>")


def judge_form(i: dict, v: dict, here: str) -> str:
    st = S.app().st
    t = i["t"]
    err = f"<p class='flash f-err'>{E(S.q('err'))}</p>" if S.q("err") else ""
    vals, expert = SECOND.choices(i, S.me()), SECOND.is_judge(S.me())
    over = not expert and SECOND.SUGGEST not in vals
    mine = i["last"] if i["last"] and i["state"] in (SECOND.REVIEW, SECOND.ASKED) and SECOND.among(S.me(), [i["last"]["by"]]) else None

    def mean(x: str) -> tuple[str, str]:
        if x == SECOND.HOLD:
            return (passed(), f"답을 보아도 다르게 봅니다. 까닭을 꼭 적습니다. {judge_as('이/가')} 정합니다.") if over else (x, f"지금은 정할 수 없습니다. 까닭을 꼭 적습니다. {judge_as('이/가')} 이어서 봅니다.")
        if x == SECOND.SUGGEST and SECOND.to_judge(i["named"], S.me()):
            return x, VALUE_MEAN[x].replace("1차 판정한 사람이", judge_as("이/가"))
        return FIX_NAME if x == SECOND.ASKED else x, VALUE_MEAN[x].replace("{나감}", review_out(t))
    radios = "".join(f"<label style='color:inherit;font-size:15px;margin:6px 0'><input type='radio' name='value' value='{E(x)}'{' checked' if mine and mine['value'] == x else ''}> <b>{E(mean(x)[0])}</b> "
                     f"<span class='small'>{E(mean(x)[1])}</span></label>" for x in vals)
    pick = json.dumps(", ".join(mean(x)[0] for x in vals) + " 가운데 하나를 고릅니다.", ensure_ascii=False).replace("</", "<\\/")
    ch = SECOND.about_choices(st, t)
    ab = (f"<label>무엇에 대한 제안입니까(꼭)</label><select name='about'><option value=''>고르세요</option>"
          + "".join(_opt(x, CRIT.key_name(x), False) for x in ch) + "</select>"
          + ("<p class='small' style='margin:2px 0'>승인을 고르면 서로 다른 두 사람이 승인을 다시 열고 다시 승인해야 합니다. 그동안 승인 대기가 됩니다.</p>"
             if SECOND.APPROVE in ch else "")) if ch else ""
    nodate = ("<p class='small'>이 노드의 시기는 사료 기준의 때를 따릅니다. 시기에 대한 것은 그 사료 기준의 화면에서 적습니다.</p>"
              if t.startswith("node:") and "시기" not in ch else "")
    hid = "".join(f"<input type='hidden' name='{k}' value='{E(x)}'>" for k, x in (("target", t), ("seen", i["digest"])))
    js = ("<script>(function(){var f=document.getElementById('sf');if(!f)return;var n=document.getElementById('sneed'),w=f.querySelector('[name=why]'),x=f.querySelector('[name=fix]'),"
          f"wl=document.getElementById('whyl'),RV='{SECOND.REVIEW}',AF='{SECOND.ASKED}';function cur(){{var r=f.querySelector('input[name=value]:checked');return r?r.value:'';}}"
          "function up(){var v=cur();f.querySelectorAll('[data-v]').forEach(function(d){d.style.display=d.getAttribute('data-v').split('|').indexOf(v)>=0?'':'none';});"
          "wl.textContent=v==='동의'?'메모(비워도 됩니다)':v===RV?'사유(꼭 적습니다)':'까닭(꼭 적습니다)';"
          "var d=w.defaultValue;if(d&&v){if(v===RV){if(!w.value)w.value=d;}else if(w.value===d)w.value='';}}"
          "f.addEventListener('change',function(){n.style.display='none';up();});"
          "var sent=0;window.addEventListener('pageshow',function(){sent=0;});"
          "f.addEventListener('submit',function(e){var v=cur(),m='';if(!v)m=" + pick + ";"
          "else if(v===AF){if(!x.value.trim())m='어떻게 고칠지 꼭 적습니다.';}"
          "else if(v!=='동의'&&!w.value.trim())m=v+(v===RV?'에는 사유를 꼭 적습니다.':'에는 까닭을 꼭 적습니다.');"
          "else if(v==='수정 제안'&&f.about&&!f.about.value)m='무엇에 대한 제안인지 고릅니다.';"
          "if(m){e.preventDefault();n.textContent=m;n.style.display='block';return;}"
          "if(sent){e.preventDefault();return;}sent=1;});up();})();</script>")
    why_of = [x for x in vals if x != SECOND.ASKED]
    marks = "".join(f"<div data-v='{x}'>{S.expert_memo(t) if x == SECOND.REVIEW else S.gold_memo(pre=f'<b>{E(mean(x)[0])}</b>의 {'메모' if x == SECOND.AGREE else '까닭'}: ')}</div>" for x in why_of)
    lab = "메모(동의) 또는 사유(전문가 검수 필요면 꼭 적습니다)" if expert else "까닭(동의가 아니면 꼭 적습니다)"
    return (f"<form method='post' action='{U('/act')}' id='sf'>{S.hidden('second_save', here + '#judge')}{hid}"
            f"<div class='card' id='judge' style='scroll-margin-top:80px;border-left:4px solid var(--acc)'><h3 style='margin-top:0'>2차 판정</h3>{err}{left_note(t) if expert else ''}{radios}"
            + (f"<div data-v='{SECOND.SUGGEST}'>{ab}{nodate}<label>고칠 값(비워도 됩니다. 무엇이 어떻게 되어야 하는지)</label>{S.gold_memo()}<textarea name='fix'></textarea></div>"
               if SECOND.SUGGEST in vals else "")
            + (f"<div data-v='{SECOND.ASKED}'><label>{FIX_ASK}</label>{S.gold_memo()}<textarea name='fix' maxlength='{SECOND.LIMIT}' placeholder='{E(fix_hint(i))}'>{E(mine['fix'] if mine else '')}</textarea></div>"
               if SECOND.ASKED in vals else "")
            + f"<div data-v='{'|'.join(why_of)}'><label id='whyl'>{lab}</label>{marks}<textarea name='why'>{E(mine['why'] if mine else '')}</textarea></div>"
            f"<p class='flash f-err' id='sneed' style='display:none'></p><div class='btns'><button class='pri'>저장하고 다음 남은 대상으로</button></div></div></form>{js}")


def _opt(v: str, text: str, on: bool, more: str = "") -> str:
    return f"<option value='{E(v)}'{' selected' if on else ''}{more}>{E(text)}</option>"


def info_text(info: dict) -> str:
    st = S.app().st
    return ". ".join(x for x in (
        f"승인은 그대로 두었습니다({', '.join(SECOND.title_of(st, k) for k in info['승인 유지'])})" if info.get("승인 유지") else "",
        f"승인 조건이 깨져 {', '.join(SECOND.title_of(st, k) for k in info['승인 대기로'])}을(를) 승인 대기로 돌렸습니다" if info.get("승인 대기로") else "") if x)


def is_card(f) -> bool:
    return urllib.parse.unquote(f.get("next") or "").startswith(CARD)


def do_save(f) -> str:
    st = S.app().st
    t, val = f.get("target", ""), f.get("value", "")
    SECOND.save(st, t, val, S.me(), f.get("why", ""), f.get("fix", ""), f.get("about", ""), f.get("seen", ""), f.get("over") == "1")
    nx = urllib.parse.urlsplit((f.get("next") or "").partition("#")[0])
    fl = dict(urllib.parse.parse_qsl(nx.query))
    state = fl.get("state", "") if fl.get("state") in (*SECOND.STATES, LEFT) else ""
    kind = fl.get("kind", "") if fl.get("kind") in SECOND.KINDS else ""
    bd = SECOND.live(SECOND.board(st, build(st)))
    n = next((i["n"] for i in bd if i["t"] == t), 0)
    word = passed() if next((i["last"]["extra"].get(SECOND.OVER) for i in bd if i["t"] == t and i["last"]), False) else val
    msg = (f"{n}번에 어떻게 고칠지 적었습니다. 값에 반영하면 끝납니다" if val == SECOND.ASKED else f"{n}번을 '{word}'{josa(word, '으로/로')[len(word):]} 적었습니다")
    if is_card(f) or nx.path == LIST:
        return S._with(f["next"], "ok", msg)
    left = [i for i in picked(SECOND.mine(bd, S.me())["볼_것"], state, kind) if i["t"] != t]
    to = next((i for i in left if i["n"] > n), left[0] if left else None)
    qs = fq(state, kind)
    return S._with(href(to["t"], qs) if to else LIST + (f"?{qs}" if qs else ""), "ok", msg + ("" if to else ". 이 거르기에 내가 볼 대상이 더 없습니다" if qs else ". 내가 볼 대상이 더 없습니다"))


def do_undo(f) -> str:
    st = S.app().st
    t, rid = f.get("target", ""), S.num(f.get("id"))
    if rid is None:
        raise acts.ActError("되돌릴 것을 다시 고릅니다")
    val = SECOND.undo(st, t, rid, S.me())
    val = FIX_NAME if val == SECOND.ASKED else val
    was = SECOND.last_of(SECOND.effective(SECOND.history(st, t)))[0]
    more = ""
    if was and SECOND.among(S.me(), [was["by"]]) and was["value"] != SECOND.FIX:
        w = FIX_NAME if was["value"] == SECOND.ASKED else was["value"]
        more = f". 지금은 앞서 적은 '{w}'{josa(w, '이/가')[len(w):]} 남아 있습니다. 그것도 없애려면 한 번 더 되돌립니다"
    return S._with(f.get("next") or href(t), "ok", f"'{val}'{josa(val, '을/를')[len(val):]} 되돌렸습니다{more}")


def rejudge_href(target: str, about: str | None = None) -> str:
    st = S.app().st
    k, _, t = target.partition(":")
    if about is None:
        w = SECOND.waiting(st, target)
        about = (w[0]["extra"].get("무엇에 대한") or "") if w else ""
    if k == "stmt" and t.isdigit():
        return f"/d/{'D1' if st.val('SELECT rel FROM stmt WHERE id = ?', int(t)) == 'ekc:depicts' else 'C1'}/{target}"
    if k == "node":
        if about in ("갈래", SECOND.MERGE):
            b3 = about != "갈래" and st.val("SELECT state FROM node WHERE id = ?", t) != "합쳐짐"
            return f"/d/{'B3' if b3 else 'B1'}/{target}"
        return "/n/" + urllib.parse.quote(t) + ("?fix=period#period-fix" if about == "시기" else "")
    if k == "exemplar":
        return f"/d/B4/{target}" + ("?fix=when#when-fix" if about == "때" else "")
    if k == "scene":
        if about == SECOND.WOVEN:
            return UW.href(t)
        return f"/d/{ {'묘사의 출처': 'B5', '누락': 'D4'}.get(about, 'E1') }/{target}"
    if k == "clash" and t.isdigit():
        r = st.one("SELECT a, b, kind FROM clash WHERE id = ?", int(t))
        return f"/d/D2/pair:{r['a']}-{r['b']}" if r and r["kind"] != "사람" else f"/d/D2/{target}"
    return f"/d/{'A1' if k == 'db' else 'A2'}/{urllib.parse.quote(target, safe=':@')}"


def todo_item(i: dict) -> dict:
    ab = i["last"]["extra"].get("무엇에 대한") or ""
    sc = ""
    if i["kind"] == "sstmt":
        st = S.app().st
        sc = st.val("SELECT c.id FROM scene c JOIN stmt s ON s.owner = c.code WHERE s.id = ?", int(i["t"][5:]), default="") or ""
    elif i["kind"] == "scene":
        sc = i["t"][6:]
    return {"t": i["t"], "title": name_text(i), "html": name_html(i), "scene": sc, "who": i["who"], "about": ab, "href": rejudge_href(i["t"], ab),
            "note": SECOND.KINDS[i["kind"]] + (f", {CRIT.key_name(ab)}에 대한 제안" if ab else "")}


def my_n() -> int:
    st = S.app().st
    return SECOND.my_count(SECOND.board(st, build(st)), S.me())


def may_rejudge(item: dict) -> bool:
    return SECOND.among(S.me(), item["who"]) and not SECOND.is_judge(S.me())


def todo_note(items: dict, row: str) -> str:
    n = sum(map(may_rejudge, items.get("2차") or []))
    if not n or row == "2차":
        return ""
    return (f"<p class='flash f-warn' id='second-note'>내가 1차 판정한 것에 수정 제안이 <b>{n}개</b> 왔습니다. "
            f"<a href='{U('/second#came')}'><b>내게 온 제안 보기 →</b></a></p>")


def flow_row(v: dict, n_re: int) -> str:
    bd = SECOND.live(SECOND.board(S.app().st, v))
    if not bd:
        return ""
    left = sum(map(is_left, bd))
    state = "<span class='badge b-ok'>✓ 끝남</span>" if not left else "<span class='badge b-wait'>◀ 지금</span>"
    re_ = (f", <a href='{U('/todo?row=' + urllib.parse.quote('2차'))}' title='{E(S.ROW_GUIDE['2차'][0])}'>재판정</a> {n_re}")
    return (f"<tr id='flow-second'><td style='white-space:nowrap'><b>2차 판정</b></td><td>1차 판정한 것을 다른 사람이 다시 보아도 맞나</td>"
            f"<td><a href='{U('/second')}'>2차 판정</a> {left - n_re}{re_}</td><td style='white-space:nowrap'><b>{left}</b> "
            f"<span class='small'>(끝냄 {len(bd) - left})</span></td><td style='white-space:nowrap'>{state}</td></tr>")


def rejudge_msg(info: dict) -> str:
    out = []
    if info.get("없어짐"):
        out.append("수정 제안이 걸린 대상을 거뒀으므로 재판정은 끝났습니다. 2차 판정 목록 아래의 없어진 대상에 남습니다")
    if info.get("재판정"):
        out.append("재판정으로 적었습니다. 제안한 사람이 다시 확인합니다")
    if info_text(info):
        out.append(info_text(info))
    return ". ".join(out)


def approve_memo(target: str, other: str) -> str:
    k, _, oid = target.partition(":")
    w = SECOND.waiting(S.app().st, target)
    if w is None or w[0]["extra"].get("무엇에 대한") != SECOND.APPROVE or SECOND.is_judge(S.me()) or not S.dbl_state(k, oid)["c1"]:
        return other
    return "까닭(꼭: 수정 제안이 걸려 있어, 두 번째로 승인하거나 거부할 때 모두 적습니다)"


def _kept_for(ab: str) -> str:
    return f"제안이 걸린 값({E(CRIT.key_name(ab))})을" if ab else "이 대상을"


def rejudge_box(target: str, nxt: str) -> str:
    st = S.app().st
    t = SECOND.canon_of(st, target)
    w = SECOND.waiting(st, t) if t else None
    if w is None:
        return ""
    sug, re_ = w
    v = build(st)
    cur = SECOND.value(st, t, v)
    if cur is None:
        return ""
    ab = sug["extra"].get("무엇에 대한") or ""
    see = f"<a href='{U(href(t))}'>2차 판정 화면에서 보기</a>"
    old = sug["extra"].get("값") or {}
    ch = SECOND.changes(old, cur)
    diff = value_table(old, cur, only=True, heads=("제안할 때의 값", "지금 값")) if ch else ""
    wrap = "<div class='doubt' id='rejudge'>"
    who, jd = SECOND.rejudge_who(st, t, sug["by"]), SECOND.sug_to_judge(st, t, sug["by"])
    if SECOND.state_of(sug, re_, SECOND.digest(cur)) != SECOND.SUGGEST:
        return (f"{wrap}<b>재판정을 마쳤습니다</b> <span class='small'>({_line(re_[-1])})</span>. 제안한 사람이 다시 확인합니다. {see}"
                f"<details><summary class='small'>수정 제안과 바뀐 값</summary>{about_line(sug)}{diff}</details>"
                + (f"<p class='small' style='margin:4px 0 0'>제안한 사람이 확인하기 전에 {_kept_for(ab)} 더 고쳐도 승인은 유지됩니다.</p>"
                   if ab != SECOND.APPROVE and SECOND.among(S.me(), who) else "") + "</div>")
    head = (f"{wrap}<b>{'수정 제안' if jd else '재판정: 수정 제안'}</b> <span class='small'>({_line(sug)})</span> {see}{about_line(sug)}"
            + (f"<p class='small' style='margin:6px 0 2px'>다른 것을 고친 여파로 값이 바뀌었습니다. {'제안에 대한 답' if jd else '재판정'}은 아직입니다.</p>{diff}" if ch and ab != SECOND.APPROVE else ""))
    if jd:
        S._req.no_undo = True
        return head + (f"<p style='margin:6px 0 0'>이 값은 {E(judge_as('의'))} 의견을 옮겨 적은 것이라 {E(judge_as('이/가'))} 2차 판정 화면에서 정합니다. "
                       + ("답을 기다립니다." if SECOND.among(S.me(), [sug["by"]]) else SUG_HOW if SECOND.is_judge(S.me()) else "여기서는 고치지 않습니다.") + "</p></div>")
    if SECOND.is_judge(S.me()):
        return head + ("<p style='margin:6px 0 0'>재판정은 1차 판정한 사람이 합니다. 고칠 것은 2차 판정 화면의 '직접 수정'에 적습니다.</p></div>")
    if ab == SECOND.APPROVE:
        k, _, oid = t.partition(":")
        scene = k == "scene"
        used = ", ".join(f"'{s['title']}'" for s in v["scenes"].values() if oid in (loads(s["exemplar"], []) or []))
        if cur["승인"] == golden.OK:
            how = ("<p style='margin:6px 0'>승인에 대한 제안이라, 두 사람이 다시 승인하는 것이 재판정입니다. 지금 승인은 그대로 남아 있습니다. "
                   "한 사람이 아래 '되돌리기(승인 대기로)'를 누르면 승인이 풀리고, 그 뒤 서로 다른 두 사람이 다시 승인하거나 한 사람이 거부합니다. "
                   "같은 값(승인)으로 다시 정할 때 두 번째 사람은 까닭을 꼭 적습니다.</p>"
                   "<p class='flash f-warn' style='margin:6px 0'>" + (
                       "승인을 풀면 이 씬이 골든 셋에서 빠집니다. 다시 승인할 때까지 그만큼(씬이 하나뿐이면 골든 셋 전체가) 빕니다."
                       if scene else f"승인을 풀면 이 사료 기준을 쓰는 씬({E(used) or '없음'})의 받아들임 조건 하나가 다시 승인할 때까지 비어, 그동안 내보낸 골든 셋을 최종본으로 쓸 수 없습니다.") + "</p>")
        else:
            how = ("<p style='margin:6px 0'>승인이 풀려 있습니다. 서로 다른 두 사람이 아래에서 다시 승인하거나 한 사람이 거부하면 재판정이 끝납니다. "
                   "두 번째로 승인하는 사람은 까닭을 꼭 적습니다.</p>")
        return head + how + "</div>"
    S._req.no_undo = True
    if not SECOND.among(S.me(), who):
        return head + (f"<p style='margin:6px 0 0'>재판정은 1차 판정한 사람({E(', '.join(who) or '없음')})이 합니다."
                       + (" 내가 낸 제안이라 답을 기다립니다." if SECOND.among(S.me(), [sug["by"]]) else "") + "</p></div>")
    force = S.q("force") if re.fullmatch(r"[0-9a-f]{16}", S.q("force")) else ""
    fbox = ("<div class='flash f-warn' id='force'><label style='color:inherit;font-size:15px'><input type='checkbox' id='fgo'> "
            "<b>그래도 저장</b>: 깨지는 승인을 승인 대기로 돌리고 저장합니다. 표시한 뒤 고친 칸의 저장 단추를 다시 누릅니다.</label></div>"
            "<script>document.addEventListener('submit',function(e){var b=document.getElementById('fgo'),f=e.target;if(!b||!b.checked||f.method.toLowerCase()!=='post')return;"
            f"var h=document.createElement('input');h.type='hidden';h.name='force';h.value='{E(force)}';f.appendChild(h);}});</script>") if force else ""
    where = f"값을 고치려면 아래 이 화면의 칸에서 고쳐 저장합니다({_kept_for(ab)} 고칠 때만 승인이 유지됩니다)." if ab else \
        "값을 고치려면 아래 이 화면의 칸에서 고쳐 저장합니다(승인은 유지됩니다)."
    if ab == "장면칸":
        where = ("값을 고치려면 그 칸의 화면에서 고칩니다(승인은 유지됩니다): "
                 + ", ".join(f"<a href='{U('/d/장면칸/cell:' + t[6:] + '/' + c)}'>{E(c)}</a>" for c in SECOND.golden.CELLS) + ".")
    if t.partition(":")[0] in S.GM_NOUN:
        where += " " + S.GM_OLD
    if ab == "의례와 사료":
        where = "이 값을 바꾸는 칸은 웹에 없습니다. 바꿔야 하면 먼저 오른쪽 아래 '건의'에 무엇으로 바꿀지 적어 에이전트가 고치게 하고, 고쳐진 뒤 여기서 재판정합니다."
    return (head + fbox + f"<p style='margin:6px 0'>지금 값과 승인은 그대로 남아 있습니다. 제안을 보고 다시 정합니다. {where}"
            " 다시 봐도 지금 값이 맞으면 여기에 까닭을 적고 저장합니다.</p>"
            f"<form method='post' action='{U('/act')}'>{S.hidden('second_keep', nxt, t)}<input type='hidden' name='target' value='{E(t)}'>"
            f"<label>지금 값이 맞다고 보는 까닭(꼭)</label>{S.gold_memo()}<textarea name='memo' style='min-height:50px'></textarea>"
            f"<button>지금 값 그대로 재판정</button></form></div>")
