"""돌리기 전 어림(결정 43): 입력마다 LLM을 몇 번 부를지, 얼마가 들지, 남은 돈으로 돌려도 되는지.

- 2단계(요소 식별): 등록이 있고 그 요청이 캐시에 있으면 0회, 아니면 1회.
- 3단계(개념 매칭): 많아야 2회(1차 + 낱말로 다시 찾아 한 번 더). 2단계가 캐시이고 3단계 응답 파일이 있으면 적게는 0회.
- OCR(E3): 응답이 없으면 1회.
- 규범 관계(E4, 결정 70): 많아야 1회.
회당 값(unit_costs)은 지난 기록(out/llm_calls.jsonl)에서 같은 길 · 같은 단계의 호출로 둘을 낸다: 하한에는 평균, 상한에는
가장 비쌌던 호출(v0.12.2, B-0043: 상한도 평균으로 잡아 실제가 상한을 넘었다). 기록이 없으면 둘 다 아래 기본값.
남은 돈: 키 길은 config [llm.budget] key_limit_usd(기본 40) - 지금까지 쓴 것, 구독 길은 주간 한도의 남은 몫
(최근 호출이 알려 준 주간 사용률 x weekly_usd, 기본 1100달러 = 1%에 11달러). 어림 상한의 1.5배가 남은 돈보다 크면 막는다.
"""
from __future__ import annotations

import json

from . import llm
from .common import DATA, OUT, config, cut_dir, read_json, read_jsonl

DEFAULT_USD = {"2 요소 식별": 0.16, "3 개념 매칭": 0.08, "OCR": 0.05, "6 규범 관계": 0.05}
# 자료 분석이 아닌 호출의 이름(비용 화면의 단계별 표가 알아보게). 영상에서 씬 찾기(결정 45)의 어림은 pipeline/scout.py가 한다
OTHER_STAGES = ("0 씬 훑기", "0 씬 고르기")


def history() -> list[dict]:
    p = OUT / "llm_calls.jsonl"
    return [r for r in read_jsonl(p) if isinstance(r, dict)]


def stage_of(label: str) -> str:
    for k in (*DEFAULT_USD, *OTHER_STAGES):
        if (label or "").startswith(k):
            return k
    return (label or "").split(" ")[0]


def unit_costs(rows: list[dict] | None = None, defaults: dict[str, float] | None = None) -> tuple[dict[str, float], dict[str, float]]:
    """단계별 회당 값 둘(평균, 가장 비쌌던 호출). 같은 길(route)의 호출만 보고, 캐시 · 쓸 수 없던 호출(ok false)은 뺀다.
    defaults: 단계와 기록이 없을 때의 값(자료 분석은 DEFAULT_USD, 씬 찾기는 pipeline/scout.py의 UNIT_USD)."""
    rows = history() if rows is None else rows
    defaults = DEFAULT_USD if defaults is None else defaults
    route, _ = llm.route_and_model()
    mean, high = dict(defaults), dict(defaults)
    for k in defaults:
        xs = [r["cost_usd"] for r in rows if not r.get("cached") and r.get("ok", True) and r.get("cost_usd") and stage_of(r.get("label", "")) == k
              and r.get("route") == route]
        if xs:
            mean[k], high[k] = round(sum(xs) / len(xs), 4), round(max(xs), 4)
    return mean, high


def spent(rows: list[dict] | None = None) -> dict:
    rows = history() if rows is None else rows
    key = sum(r.get("cost_usd") or 0 for r in rows if r.get("route") == "key" and not r.get("cached"))
    sub = sum(r.get("cost_usd") or 0 for r in rows if r.get("route") == "subscription" and not r.get("cached"))
    weekly = next((r["weekly_utilization"] for r in reversed(rows) if r.get("weekly_utilization") is not None), None)
    return {"key_usd": round(key, 4), "subscription_usd": round(sub, 4), "weekly_utilization": weekly}


def remaining() -> tuple[float | None, str]:
    route, _ = llm.route_and_model()
    b = config()["llm"].get("budget") or {}
    sp = spent()
    if route == "key":
        lim = float(b.get("key_limit_usd", 40))
        return round(lim - sp["key_usd"], 4), f"API 키 {sp['key_usd']:.2f} / {lim:.0f}달러"
    w = sp["weekly_utilization"]
    if w is None:
        return None, "구독: 주간 사용률을 아직 모름"
    usd = float(b.get("weekly_usd", 1100))
    return round((1 - float(w)) * usd, 2), f"구독: 주간 사용률 {float(w) * 100:.0f}%(최근 호출 기준)"


def for_input(iid: str, target: bool, kind: str) -> dict:
    """입력 하나의 호출 수(적게 · 많게)."""
    d = cut_dir(iid)
    calls = {k: (0, 0) for k in DEFAULT_USD}
    if target:
        s2_hit = False
        reg = read_json(d / "01_register.json")
        if reg and reg.get("graph"):
            try:
                from . import s2_identify as s2
                paths = [d / im["file"] for im in reg["images"]]
                s2_hit = llm.cache_hit(d / "llm" / "02_identify.json", s2.SYSTEM, s2.build_prompt(reg), paths,
                                       s2.RESP_SCHEMA)
            except Exception:  # noqa: BLE001 - 어림은 실패해도 많게 잡는다
                s2_hit = False
        calls["2 요소 식별"] = (0, 0) if s2_hit else (1, 1)
        low = 0 if (s2_hit and (d / "llm" / "03_match.json").exists()) else 1
        calls["3 개념 매칭"] = (low, 2)
    elif kind == "E3" and not (d / "02_ocr.json").exists():
        calls["OCR"] = (1, 1)
    elif kind == "E4":  # 글에서 규범 관계(결정 70). 응답이 있어도 등록부가 바뀌면 다시 부를 수 있다
        calls["6 규범 관계"] = (0 if (d / "llm" / "06_norm.json").exists() else 1, 1)
    return calls


def estimate(items: list[tuple[str, bool, str]], reserved_usd: float = 0.0) -> dict:
    """items: (입력 id, 대상인가, 종류). 돌려줌: 입력마다 · 합 · 남은 돈 · 돌려도 되나.
    reserved_usd: 이미 줄 선(승인 대기 · 기다림 · 도는 중) 돈 드는 작업의 어림 상한 합. 남은 돈에서 뺀 뒤 1.5배 규칙을 본다."""
    unit, high = unit_costs()
    route, model = llm.route_and_model()
    per, lo, hi, clo, chi = [], 0.0, 0.0, 0, 0
    for iid, target, kind in items:
        c = for_input(iid, target, kind)
        a = sum(unit[k] * v[0] for k, v in c.items())
        b = sum(high[k] * v[1] for k, v in c.items())
        n0, n1 = sum(v[0] for v in c.values()), sum(v[1] for v in c.values())
        per.append({"input": iid, "calls_min": n0, "calls_max": n1, "usd_min": round(a, 3), "usd_max": round(b, 3),
                    "detail": {k: v for k, v in c.items() if v[1]}})
        lo, hi, clo, chi = lo + a, hi + b, clo + n0, chi + n1
    rem, rem_text = remaining()
    reserved = round(max(0.0, float(reserved_usd or 0)), 3)
    free = None if rem is None else rem - reserved
    ok = free is None or hi * 1.5 <= free
    why = "" if ok else (f"남은 돈이 모자랍니다. 예상 비용 상한의 1.5배는 {hi * 1.5:.2f}달러이고, 남은 돈은 {free:.2f}달러입니다"
                         + (f"(대기 중인 작업의 예상 비용 상한 {reserved:.2f}달러를 뺀 값)" if reserved else "")
                         + ".")
    if llm.off() and chi:   # LLM을 부르지 않는 사이트(견본, v0.8.4): 캐시로 다 되는 것(0회)만 돈다
        ok, why = False, llm.OFF_WHY
    return {"route": route, "model": model, "unit_usd": unit, "unit_high_usd": high, "inputs": per, "calls_min": clo, "calls_max": chi,
            "usd_min": round(lo, 3), "usd_max": round(hi, 3), "remaining_usd": rem, "remaining_text": rem_text,
            "reserved_usd": reserved, "allowed": ok, "why": why}


if __name__ == "__main__":
    import sys

    from .s1_register import is_target
    ids = sys.argv[1:] or sorted(p.name for p in DATA.iterdir() if (p / "input" / "meta.json").exists())
    items = []
    for i in ids:
        m = read_json(DATA / i / "input" / "meta.json") or {}
        items.append((i, is_target(m), m.get("kind", "")))
    print(json.dumps(estimate(items), ensure_ascii=False, indent=2))
