"""분석하기 전에 LLM 호출 수와 비용을 어림한다."""
from __future__ import annotations

import json

from . import llm
from .common import DATA, OUT, config, cut_dir, read_json, read_jsonl

DEFAULT_USD = {"2 요소 식별": 0.16, "3 개념 매칭": 0.08, "OCR": 0.05, "6 글에서 읽은 관계": 0.05}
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
    d = cut_dir(iid)
    calls = {k: (0, 0) for k in DEFAULT_USD}
    if target:
        s2_hit = False
        reg = read_json(d / "01_register.json")
        if reg and reg.get("graph"):
            try:
                from . import s2_identify as s2
                meta = read_json(d / "input" / "meta.json") or {}
                if reg.get("passages"):
                    s2_hit = meta.get("elements") is not None or (d / "input" / "elements.json").is_file() or \
                        llm.cache_hit(d / "llm" / "02_identify.json", s2.TEXT_SYSTEM, s2.text_prompt(reg), [],
                                      s2.RESP_SCHEMA)
                else:
                    paths = [d / im["file"] for im in reg["images"]]
                    s2_hit = llm.cache_hit(d / "llm" / "02_identify.json", s2.SYSTEM, s2.build_prompt(reg), paths,
                                           s2.RESP_SCHEMA)
            except Exception:
                s2_hit = False
        calls["2 요소 식별"] = (0, 0) if s2_hit else (1, 1)
        low = 0 if (s2_hit and (d / "llm" / "03_match.json").exists()) else 1
        calls["3 개념 매칭"] = (low, 2)
    elif kind == "E3" and not (d / "02_ocr.json").exists():
        calls["OCR"] = (1, 1)
    elif kind == "E4":
        calls["6 글에서 읽은 관계"] = (0 if (d / "llm" / "06_read.json").exists() else 1, 1)
    return calls


def estimate(items: list[tuple[str, bool, str]], reserved_usd: float = 0.0) -> dict:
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
    if llm.off() and chi:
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
