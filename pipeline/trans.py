"""원문 면의 번역."""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime
from pathlib import Path

KINDS = ("기계 번역", "기존 국역")
EDGES = ("없음", "앞 면에서 이어짐", "다음 면으로 넘어감", "둘 다")
_STRIP = re.compile(r"[\s　，。、：；「」『』？！,.:;?!·\"'“”‘’()（）]")


def bare(s: str) -> str:
    return _STRIP.sub("", s or "")


def map_spans(original: str, punct: str, spans: list[tuple[int, int]]) -> list[tuple[int, int]]:
    co = [i for i, ch in enumerate(original or "") if not _STRIP.match(ch)]
    cp = [j for j, ch in enumerate(punct or "") if not _STRIP.match(ch)]
    if len(co) != len(cp) or any(original[i] != punct[j] for i, j in zip(co, cp)):
        return []
    pos = {i: k for k, i in enumerate(co)}
    out = []
    for a, b in spans:
        ks = [pos[i] for i in range(a, b) if i in pos]
        if ks:
            out.append((cp[ks[0]], cp[ks[-1]] + 1))
    return out


def check_line(d: dict, original: str | None) -> list[str]:
    bad = []
    if not isinstance(d, dict):
        return ["JSON 객체가 아님"]
    if original is None:
        return [f"모르는 면: {d.get('passage')}"]
    for k in ("구두", "번역"):
        if not isinstance(d.get(k), str):
            bad.append(f"{k}: 글이 아님")
    for k in ("주", "불확실"):
        if not isinstance(d.get(k, []), list) or not all(isinstance(x, str) for x in d.get(k, [])):
            bad.append(f"{k}: 글의 목록이 아님")
    if d.get("경계", "없음") not in EDGES:
        bad.append(f"경계: {EDGES} 가운데 하나여야 함")
    if isinstance(d.get("구두"), str) and bare(d["구두"]) != bare(original):
        a, b = bare(d["구두"]), bare(original)
        i = next((i for i in range(min(len(a), len(b))) if a[i] != b[i]), min(len(a), len(b)))
        bad.append(f"구두: 문장 부호와 빈칸을 뺀 글이 원문과 다름(앞에서 {i}번째 글자, 원문 「{b[max(0, i - 5):i + 5]}」, 구두 「{a[max(0, i - 5):i + 5]}」)")
    if isinstance(d.get("번역"), str) and bare(original) and not d["번역"].strip():
        bad.append("번역: 비었음")
    return bad


def read_jsonl(p: Path) -> list:
    out = []
    for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
        if line.strip():
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError as e:
                out.append({"_err": f"{n}째 줄 JSON 아님: {e}"})
    return out


def check(batch: Path, answer: Path) -> dict:
    b = json.loads(batch.read_text(encoding="utf-8"))
    orig = {p["passage"]: p["원문"] for p in b["면"]}
    rows = read_jsonl(answer) if answer.exists() else []
    errs, seen = {}, set()
    for d in rows:
        if "_err" in d:
            errs.setdefault("(줄)", []).append(d["_err"])
            continue
        pid = d.get("passage")
        if pid in seen:
            errs.setdefault(pid, []).append("같은 면이 두 번 나옴")
        seen.add(pid)
        e = check_line(d, orig.get(pid))
        if e:
            errs[pid] = errs.get(pid, []) + e
    missing = [p for p in orig if p not in seen]
    return {"묶음": b.get("묶음"), "면": len(orig), "답": len(rows), "빠진 면": missing, "잘못": errs,
            "통과": not missing and not errs}


def load(st, files: list[Path], model: str, ctx: str, by: str, kind: str = "기계 번역", made: str = "") -> dict:
    made = made or datetime.now().astimezone().isoformat(timespec="seconds")
    n_ok, bad = 0, {}
    with st.tx(bump=False) as c:
        for f in files:
            for d in read_jsonl(f):
                pid = d.get("passage")
                row = c.execute("SELECT text FROM passage WHERE id = ?", (pid,)).fetchone()
                e = ["JSON 아님"] if "_err" in d else check_line(d, row[0] if row else None)
                if e:
                    bad[str(pid)] = e
                    continue
                c.execute("INSERT OR REPLACE INTO trans(passage, kind, punct, text, notes, doubts, edge, model, ctx, made, by, src) "
                          "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                          (pid, kind, d["구두"], d["번역"], json.dumps(d.get("주", []), ensure_ascii=False),
                           json.dumps(d.get("불확실", []), ensure_ascii=False), d.get("경계", "없음"), model, ctx, made, by,
                           d.get("출처", "")))
                n_ok += 1
    return {"넣음": n_ok, "버림": bad}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m pipeline.trans")
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("check")
    a.add_argument("batch")
    a.add_argument("answer")
    a = sub.add_parser("load")
    a.add_argument("files", nargs="+")
    a.add_argument("--model", required=True)
    a.add_argument("--ctx", required=True)
    a.add_argument("--by", required=True)
    a.add_argument("--kind", default="기계 번역", choices=KINDS)
    a.add_argument("--made", default="")
    args = ap.parse_args(argv)
    if args.cmd == "check":
        r = check(Path(args.batch), Path(args.answer))
        print(json.dumps(r, ensure_ascii=False, indent=1))
        return 0 if r["통과"] else 1
    from .store import get
    r = load(get(), [Path(f) for f in args.files], args.model, args.ctx, args.by, args.kind, args.made)
    print(json.dumps(r, ensure_ascii=False, indent=1))
    return 0 if not r["버림"] else 1


if __name__ == "__main__":
    sys.exit(main())
