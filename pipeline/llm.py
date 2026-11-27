"""LLM을 부르는 얇은 층. 단계 스크립트는 이것만 거쳐 LLM을 부른다(설계 명세 6절).

길 둘:
- subscription: `claude -p`(사용자의 구독). 훅 · CLAUDE.md가 끼어들지 않게 --safe-mode로 부르고,
  도구는 열지 않는다(이미지는 메시지에 바로 싣는다). 빈 임시 폴더에서 부른다.
- key: 파이썬 SDK(Anthropic) + 키 파일. 키는 파일 한 곳에서만 읽고, 어디에도 적지 않는다.

키 파일은 회사마다 하나씩 <루트>/keys/<회사> 에 둔다(keys/anthropic, 나중에 keys/deepseek, 결정 41).
자리를 바꾸려면 config.toml의 그 길 칸에 key_file을 적는다. 옛 자리 <루트>/key도 읽는다(anthropic만).
새 회사를 더할 때는 [llm.<길>] 칸(model · key_file)과 _call_<길> 함수 하나를 더하고 route_and_model이 받게 한다.

두 길 모두 같은 JSON(스키마)을 돌려준다. 응답은 파일로 남기고(data/<id>/llm/<이름>.json),
같은 요청 · 같은 길 · 같은 모델이면 다시 부르지 않는다. 길이나 모델이 바뀌면 새로 부른다.

호출마다 out/llm_calls.jsonl에 한 줄(때 · 별칭 · 작업 · 길 · 모델 · 입력 · 토큰 · 달러, 결정 43). 별칭과 작업 번호는
웹의 작업이 환경 변수 TRIC_ALIAS · TRIC_JOB으로 넘긴다. TRIC_NO_LLM=1이면 캐시에 없는 호출을 막는다(돈이 들지 않아야
하는 작업: 사람 칸 고치기 · 갈래 빼기). config [llm] off = true인 사이트(견본, v0.8.4)는 캐시에 없는 호출을 언제나 막고,
어림(estimate.py · scout.py)이 돌리지 않는다고 답한다(화면의 단추가 꺼지고 서버가 받지 않음).
"""
from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

from PIL import Image

from .common import OUT, ROOT, append_jsonl, config, now, read_json, write_json

KEYS_DIR = ROOT / "keys"
KEY_FILE = ROOT / "key"   # 옛 자리(anthropic)
MAX_EDGE = 1568  # Claude가 이미지를 줄이지 않고 보는 긴 변의 크기


class LLMError(RuntimeError):
    """billed: 응답은 왔으나(돈이 들었으나) 쓸 수 없던 때의 {model_used, cost_usd, usage}. 비용 기록에 남긴다."""

    def __init__(self, msg: str = "", billed: dict | None = None):
        super().__init__(msg)
        self.billed = billed


class NoLLM(LLMError):
    """TRIC_NO_LLM=1이거나 LLM을 부르지 않는 사이트(off)인데 캐시에 없는 호출을 하려 함."""


OFF_WHY = "이 사이트(견본)는 LLM을 부르지 않습니다"


def off() -> bool:
    """LLM을 부르지 않는 사이트(견본, config [llm] off = true, v0.8.4). 캐시에 있는 응답은 돈이 들지 않으므로 그대로 쓴다."""
    return config()["llm"].get("off") is True


# 키 길의 정가(달러 / 100만 토큰). config.toml [llm.prices."<모델>"]이 있으면 그것이 먼저다.
PRICES = {
    "claude-sonnet-5-5": {"input": 2.0, "output": 10.0, "cache_read": 0.10, "cache_write": 2.5},
    "claude-opus-5-5": {"input": 4.0, "output": 20.0, "cache_read": 0.20, "cache_write": 5.0},
    "claude-sonnet-5": {"input": 2.0, "output": 10.0, "cache_read": 0.20, "cache_write": 2.5},
}


def price_usd(model: str, usage: dict | None) -> float | None:
    if not usage:
        return None
    pr = (config()["llm"].get("prices") or {}).get(model) or PRICES.get(model)
    if not pr:
        return None
    u = lambda k: float(usage.get(k) or 0)
    return round((u("input_tokens") * pr["input"] + u("output_tokens") * pr["output"]
                  + u("cache_read_input_tokens") * pr.get("cache_read", pr["input"])
                  + u("cache_creation_input_tokens") * pr.get("cache_write", pr["input"])) / 1e6, 6)


def _input_of(label: str) -> str:
    """'2 요소 식별 S1-01' -> 'S1-01'."""
    last = (label or "").split()[-1:] or [""]
    return last[0] if any(ch.isdigit() for ch in last[0]) else ""


def image_block(path: Path) -> tuple[dict, str]:
    """이미지를 긴 변 MAX_EDGE 이하의 JPEG로 바꿔 메시지 블록과 해시를 돌려준다."""
    with Image.open(path) as im:
        im = im.convert("RGB")
        if max(im.size) > MAX_EDGE:
            r = MAX_EDGE / max(im.size)
            im = im.resize((round(im.width * r), round(im.height * r)), Image.LANCZOS)
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=88)
    data = buf.getvalue()
    block = {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                         "data": base64.b64encode(data).decode()}}
    return block, hashlib.sha256(data).hexdigest()


_IMG_HASH: dict[tuple, str] = {}


def image_hash(path: Path) -> str:
    """image_block의 해시만(어림이 화면을 열 때마다 프레임을 다시 풀지 않게, 파일의 크기 · 고친 때로 기억)."""
    st = path.stat()
    k = (str(path), st.st_mtime_ns, st.st_size)
    if k not in _IMG_HASH:
        _IMG_HASH[k] = image_block(path)[1]
    return _IMG_HASH[k]


def _request_hash(system: str, blocks: list[dict], img_hashes: list[str], schema: dict) -> str:
    h = hashlib.sha256()
    h.update(system.encode())
    for b in blocks:
        if b["type"] == "text":
            h.update(b["text"].encode())
    for x in img_hashes:
        h.update(x.encode())
    h.update(json.dumps(schema, sort_keys=True, ensure_ascii=False).encode())
    return h.hexdigest()


def route_and_model() -> tuple[str, str]:
    c = config()["llm"]
    route = c["route"]
    if route not in ("subscription", "key"):
        raise LLMError(f"config.toml [llm] route는 subscription 또는 key여야 합니다: {route!r}")
    return route, c[route]["model"]


def call(cache_file: Path, system: str, text: str, images: list[Path], schema: dict,
         label: str = "", cache_identity: str | None = None) -> dict:
    """LLM을 한 번 부르고 스키마에 맞는 dict를 돌려준다. 응답은 cache_file에 남긴다.

    cache_identity: 응답을 다시 쓸지 가를 때 프롬프트 대신 볼 글. 프롬프트에 다른 컷의 상태(등록부)가 들어가는
    단계(3단계)는 그 컷 자신의 입력만 여기에 넣는다. 그래야 다른 컷을 돌린 뒤 이 컷을 다시 돌려도 다시 부르지 않는다.
    """
    route, model = route_and_model()
    blocks: list[dict] = [{"type": "text", "text": text}]
    img_hashes = []
    for p in images:
        b, hsh = image_block(p)
        blocks.append(b)
        img_hashes.append(hsh)
    ident = [{"type": "text", "text": cache_identity}] if cache_identity is not None else blocks
    req = _request_hash(system, ident, img_hashes, schema)

    cached = read_json(cache_file)
    if cached and cached.get("route") == route and cached.get("model_requested") == model \
            and cached.get("request_hash") == req and cached.get("result") is not None:
        _log({"at": now(), "label": label, "route": route, "model": model, "cached": True})
        return cached["result"]
    if os.environ.get("TRIC_NO_LLM") == "1":
        raise NoLLM(f"{label}: 캐시에 없는 LLM 호출이라 멈춥니다(이 작업은 돈이 들지 않아야 합니다)")
    if off():
        raise NoLLM(f"{label}: {OFF_WHY}")

    retries = int(config()["llm"].get("retries", 2))
    last = None
    for attempt in range(retries + 1):
        try:
            t0 = time.time()
            if route == "subscription":
                result, meta = _call_subscription(model, system, blocks, schema)
            else:
                result, meta = _call_key(model, system, blocks, schema)
            meta["seconds"] = round(time.time() - t0, 1)
            break
        except LLMError as e:
            last = e
            print(f"  LLM 호출 실패({attempt + 1}/{retries + 1}): {e}", file=sys.stderr)
            if e.billed:  # 잘림 · 거절 · JSON 아님: 돈은 들었다. 누적 · 작업의 실제 비용에 들게 남긴다
                u = e.billed.get("usage") or {}
                _log({"at": now(), "label": label, "route": route, "model": e.billed.get("model_used", model),
                      "cached": False, "ok": False, "error": str(e)[:200], "cost_usd": e.billed.get("cost_usd"),
                      "input_tokens": u.get("input_tokens"), "output_tokens": u.get("output_tokens")})
            time.sleep(5 * (attempt + 1))
    else:
        raise LLMError(f"{label}: LLM 호출이 {retries + 1}번 모두 실패했습니다: {last}")

    record = {
        "at": now(), "label": label, "route": route, "model_requested": model,
        "model_used": meta.get("model_used", model), "request_hash": req,
        "effort": config()["llm"].get(route, {}).get("effort", ""),
        "images": [str(p.relative_to(ROOT)) if p.is_relative_to(ROOT) else p.name for p in images],
        "system": system, "prompt": text, "schema": schema,
        "cost_usd": meta.get("cost_usd"), "usage": meta.get("usage"), "seconds": meta.get("seconds"),
        "result": result,
    }
    write_json(cache_file, record)
    usage = meta.get("usage") or {}
    _log({"at": record["at"], "label": label, "route": route, "model": record["model_used"],
          "cached": False, "cost_usd": record["cost_usd"], "seconds": record["seconds"],
          "input_tokens": usage.get("input_tokens"), "output_tokens": usage.get("output_tokens"),
          "cache_read_tokens": usage.get("cache_read_input_tokens"),
          "price_basis": meta.get("price_basis", ""),
          "weekly_utilization": meta.get("weekly_utilization")})
    return result


def cache_hit(cache_file: Path, system: str, text: str, images: list[Path], schema: dict,
              cache_identity: str | None = None) -> bool:
    """call()이 이 요청을 캐시로 돌려줄지(부르지 않고 본다). 어림에 쓴다."""
    route, model = route_and_model()
    cached = read_json(cache_file)
    if not cached or cached.get("route") != route or cached.get("model_requested") != model \
            or cached.get("result") is None:
        return False
    blocks = [{"type": "text", "text": text}]
    hashes = [image_hash(p) for p in images]
    ident = [{"type": "text", "text": cache_identity}] if cache_identity is not None else blocks
    return cached.get("request_hash") == _request_hash(system, ident, hashes, schema)


def _log(row: dict) -> None:
    row = {"at": row.pop("at"), "alias": os.environ.get("TRIC_ALIAS", ""), "job": os.environ.get("TRIC_JOB", ""),
           "input": _input_of(row.get("label", "")), **row}
    append_jsonl(OUT / "llm_calls.jsonl", row)


# ---------- 구독 길: claude -p ----------

def _call_subscription(model: str, system: str, blocks: list[dict], schema: dict) -> tuple[dict, dict]:
    c = config()["llm"]
    msg = {"type": "user", "message": {"role": "user", "content": blocks}}
    exe = shutil.which("claude") or str(Path.home() / ".local" / "bin" / "claude")
    cmd = [
        exe, "-p",
        "--safe-mode",                 # 훅 · CLAUDE.md · MCP · 스킬이 끼어들지 않게
        "--model", model,
        "--tools", "",                 # 도구를 열지 않는다(이미지는 메시지에 실음)
        "--system-prompt", system,
        "--input-format", "stream-json",
        "--output-format", "stream-json", "--verbose",
        "--json-schema", json.dumps(schema, ensure_ascii=False),
        "--no-session-persistence",
        "--max-budget-usd", str(c["subscription"].get("max_budget_usd", 3.0)),
    ]
    if c["subscription"].get("effort"):
        cmd += ["--effort", c["subscription"]["effort"]]
    env = {k: v for k, v in os.environ.items() if not k.startswith("ANTHROPIC_")}
    # 빈 폴더에서 부른다. 작업 폴더 안에 둔다(서버에서는 작업 폴더 하나 안에서만 작업하기를 권고 · 설계 명세 2절)
    cwd = ROOT / ".cache" / "llm-cwd"
    cwd.mkdir(parents=True, exist_ok=True)
    try:
        p = subprocess.run(cmd, input=json.dumps(msg, ensure_ascii=False) + "\n", cwd=cwd, env=env,
                           capture_output=True, text=True, timeout=int(c.get("timeout_sec", 900)))
    except subprocess.TimeoutExpired:
        raise LLMError("claude -p 시간이 초과되었습니다")
    except FileNotFoundError:
        raise LLMError("claude 명령을 찾지 못했습니다(PATH)")
    events = []
    for line in p.stdout.splitlines():
        line = line.strip()
        if line.startswith("{"):
            try:
                events.append(json.loads(line))
            except json.JSONDecodeError:
                pass
    results = [e for e in events if e.get("type") == "result"]
    if not results:
        raise LLMError(f"claude -p 결과가 없습니다(코드 {p.returncode}): {p.stderr.strip()[:300]}")
    r = results[-1]
    billed = {"model_used": model, "cost_usd": r.get("total_cost_usd"), "usage": r.get("usage")} \
        if r.get("total_cost_usd") else None
    if r.get("is_error") or r.get("subtype") != "success":
        raise LLMError(f"claude -p 오류: {r.get('subtype')} {str(r.get('result'))[:300]}", billed)
    out = r.get("structured_output")
    if out is None:
        try:
            out = json.loads(r.get("result") or "")
        except json.JSONDecodeError:
            raise LLMError("구조화된 출력이 없습니다", billed)
    used = [m for m in (r.get("modelUsage") or {}) if "haiku" not in m] or list(r.get("modelUsage") or {})
    weekly = None
    for e in events:
        if e.get("type") == "rate_limit_event":
            info = e.get("rate_limit_info") or {}
            if info.get("rateLimitType") == "seven_day":
                weekly = info.get("utilization")
    return out, {"model_used": used[0] if used else model, "cost_usd": r.get("total_cost_usd"),
                 "usage": r.get("usage"), "weekly_utilization": weekly, "price_basis": "구독(정가 환산, claude -p)"}


# ---------- 키 길: 파이썬 SDK + key 파일 ----------

def key_file(route: str = "key", provider: str = "anthropic") -> Path:
    """키 파일의 자리: config.toml [llm.<길>] key_file(사용자가 정함), 없으면 <루트>/keys/<회사>.
    anthropic은 keys/anthropic이 없거나 비었고 옛 자리 <루트>/key가 있으면 그것."""
    p = config()["llm"].get(route, {}).get("key_file")
    if p:
        q = Path(p).expanduser()
        return q if q.is_absolute() else ROOT / q
    q = KEYS_DIR / provider
    if provider == "anthropic" and (not q.exists() or q.stat().st_size == 0) and KEY_FILE.exists():
        return KEY_FILE
    return q


def _load_key(route: str = "key", provider: str = "anthropic") -> str:
    kf = key_file(route, provider)
    if not kf.exists() or kf.stat().st_size == 0:
        raise LLMError(f"키 파일이 없거나 비어 있습니다: {kf.relative_to(ROOT) if kf.is_relative_to(ROOT) else kf.name}"
                       f"(사용자가 직접 두세요. config.toml [llm.{route}] key_file)")
    text = kf.read_text().strip()
    return text.split("=", 1)[1].strip().strip("'\"") if "=" in text else text


def strict_schema(schema: dict) -> dict:
    """구조화된 출력(output_config.format)에 맞게: 모든 object에 additionalProperties false."""
    def walk(x):
        if isinstance(x, dict):
            y = {k: walk(v) for k, v in x.items()}
            if y.get("type") == "object":
                y["additionalProperties"] = False
            return y
        if isinstance(x, list):
            return [walk(v) for v in x]
        return x
    return walk(schema)


def _call_key(model: str, system: str, blocks: list[dict], schema: dict) -> tuple[dict, dict]:
    """키 길: Messages API + 구조화된 출력. Sonnet 5.5 · Opus 5.5는 강제 tool_choice를 받지 않으므로
    output_config.format(json_schema)로 JSON을 받는다. 거절(refusal)에는 서버 쪽 대체(fallbacks: default)를 켠다."""
    import anthropic

    key = _load_key()
    # SDK는 api_key를 넘겨도 ANTHROPIC_* 환경 변수를 따로 읽는다. 키 파일만 쓰도록 지운다.
    for name in [n for n in os.environ if n.startswith("ANTHROPIC_")]:
        del os.environ[name]
    client = anthropic.Anthropic(api_key=key, max_retries=2)
    del key
    kc = config()["llm"]["key"]
    oc = {"format": {"type": "json_schema", "schema": strict_schema(schema)}}
    if kc.get("effort"):
        oc["effort"] = kc["effort"]
    args = dict(model=model, max_tokens=int(kc.get("max_tokens", 16000)), system=system,
                messages=[{"role": "user", "content": blocks}], output_config=oc)
    try:
        try:
            resp = client.beta.messages.create(betas=["server-side-fallback-2026-07-01"], fallbacks="default", **args)
        except TypeError:  # SDK가 fallbacks를 모르면 그냥 부른다
            resp = client.messages.create(**args)
    except anthropic.BadRequestError as e:  # 키는 메시지에 들어가지 않는다
        raise LLMError(f"API 요청 오류(400): {e.message}")
    except anthropic.RateLimitError as e:
        raise LLMError(f"API 한도(429): {e.message}")
    except anthropic.APIStatusError as e:
        raise LLMError(f"API 오류({e.status_code}): {e.message}")
    except anthropic.APIConnectionError as e:
        raise LLMError(f"연결에 실패했습니다: {e}")
    usage = resp.usage.model_dump() if hasattr(resp.usage, "model_dump") else dict(resp.usage)
    usage = {k: v for k, v in usage.items() if isinstance(v, (int, float, str)) or v is None}
    billed = {"model_used": resp.model, "cost_usd": price_usd(resp.model, usage), "usage": usage}
    if resp.stop_reason == "refusal":
        raise LLMError(f"모델이 거절했습니다(refusal: {getattr(resp.stop_details, 'category', None)})", billed)
    if resp.stop_reason == "max_tokens":
        raise LLMError("max_tokens에 닿아 응답이 잘렸습니다(config.toml [llm.key] max_tokens를 늘리세요)", billed)
    text = next((b.text for b in resp.content if getattr(b, "type", "") == "text"), None)
    if text is None:
        raise LLMError(f"글 응답이 없습니다(stop_reason={resp.stop_reason})", billed)
    try:
        out = json.loads(text)
    except json.JSONDecodeError:
        raise LLMError("응답이 JSON이 아닙니다", billed)
    return out, {"model_used": resp.model, "cost_usd": price_usd(resp.model, usage), "usage": usage,
                 "price_basis": "키(정가표로 계산)"}
