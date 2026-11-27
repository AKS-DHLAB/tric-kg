"""EKC 1.1에서 EKC 2025 [v2025.1.17]로 저장된 값을 옮긴다(v0.10.0, D-0020, 스키마 판 5).

옮기는 것:
- 노드의 상위 클래스(class)를 스키마 판 5의 표대로: 복장 · 복식 Clothing, 의궤 · 회화 · 문헌 Record, 건축 요소 Architecture,
  저작 Work, 씬 Scene, 프레임 Frame. 노드가 든 곳은 등록부 · 1단계 기록(01_register.json) · 장면별 노드(05_nodes.csv) · 바뀐 기록.
- 건축 요소의 id: 접두어 L에서 A로(옛 L 번호 차례대로 A01부터). 결정 46("id는 바꾸지 않는다")의 한 번뿐인 예외라, 옛 번호는
  등록부의 retired_ids에 남겨 다시 쓰지 않고(pipeline/common.new_node_id), 옮긴 짝은 등록부의 id_moves에 남긴다.
- 관계 이름: tric:within -> ekc:isLocatedIn, skos:broader -> ekc:isKindOf, tric:heldIn -> ekc:isPerformedAt,
  edm:isNextInSequence -> edm:isNextInSequenceTo(schema.RENAMED_RELS).
- 고치는 파일: out/registry.json · out/evidence_nodes.json, data/<id>/의 01 · 03 · 04 · 05 · 06(LLM 응답 llm/은 보낸 그대로 둔다),
  올린입력 · 표준입력과 data/<id>/input/의 meta.json, var/reviews · var/changes · var/exemplars의 기록. out/의 나머지(그래프 파일 ·
  꾸러미)는 5단계가 다시 쓴다.

두 번 돌려도 같다(옮길 것이 없으면 아무것도 쓰지 않는다). 다 옮기면 등록부에 ekc 표지를 둔다(needed()가 본다).
옛 판의 백업을 되살리면 표지가 없으므로, 되살리기와 서버가 뜰 때 ensure()가 이것을 한 번 돌린다.
"""
from __future__ import annotations

import csv
import io
import json
import os
import re
from pathlib import Path

from . import schema as SCHEMA
from .common import DATA, INPUTS, OUT, REGISTRY_FILE, SUBCLASS, UPLOADS, now, read_json, registry_lock, var_dir, write_json

MARK = SCHEMA.ekc_info().get("release") or "EKC 2025 [v2025.1.17]"
WHAT = "EKC 2025로 옮김"                 # 바뀐 기록의 갈래(이 줄은 다시 옮기지 않는다: 옛 id를 적어 둔 기록이라)
KEEP_KEYS = ("id_moves", "retired_ids")  # 등록부에서 옛 id를 그대로 두는 칸
MOVE_SUBCLASS = "건축 요소"            # 접두어를 옮기는 하위 클래스(L -> A)
_REL_RE = re.compile(r"(?<![A-Za-z:])(" + "|".join(re.escape(k) for k in SCHEMA.RENAMED_RELS) + r")(?![A-Za-z])")


def needed() -> bool:
    """등록부에 EKC 2025 표지가 없으면 옮겨야 한다(빈 사이트도 표지만 둔다)."""
    reg = read_json(REGISTRY_FILE)
    return not reg or reg.get("ekc") != MARK


class _Swap:
    """id(옛 L -> A) · 관계 이름 · 상위 클래스를 JSON 값과 CSV 칸에서 바꾼다. 바꾼 수를 센다."""

    def __init__(self, ids: dict[str, str]):
        self.ids = ids
        self.id_re = re.compile(r"(?<![A-Za-z0-9])(" + "|".join(map(re.escape, sorted(ids, key=len, reverse=True)))
                                + r")(?![0-9])") if ids else None
        self.n = {"id": 0, "rel": 0, "class": 0}

    def text(self, s: str) -> str:
        if s.startswith(("http://", "https://")):
            return s
        if self.id_re is not None:
            s, k = self.id_re.subn(lambda m: self.ids[m.group(1)], s)
            self.n["id"] += k
        s, k = _REL_RE.subn(lambda m: SCHEMA.RENAMED_RELS[m.group(1)], s)
        self.n["rel"] += k
        return s

    def value(self, x):
        if isinstance(x, str):
            return self.text(x)
        if isinstance(x, list):
            return [self.value(v) for v in x]
        if isinstance(x, dict):
            out = {(self.text(k) if isinstance(k, str) else k): self.value(v) for k, v in x.items()}
            self.fix_class(out)
            return out
        return x

    def fix_class(self, row: dict) -> None:
        """노드 꼴(subclass와 class가 함께 있는 것)이면 상위 클래스를 스키마 표대로."""
        sub, cls = row.get("subclass"), row.get("class")
        if isinstance(sub, str) and isinstance(cls, str) and sub in SUBCLASS and cls and cls != SUBCLASS[sub][0]:
            row["class"] = SUBCLASS[sub][0]
            self.n["class"] += 1


def _json_files() -> list[Path]:
    fs = [REGISTRY_FILE, OUT / "evidence_nodes.json"]
    for d in sorted(DATA.glob("*")):
        if d.is_dir():
            fs += [d / n for n in ("01_register.json", "03_match.json", "04_evidence.json", "06_norm.json", "04_verify.json")]
            fs.append(d / "input" / "meta.json")
    for root in (UPLOADS, INPUTS):
        fs += sorted(root.glob("*/meta.json"))
    return [p for p in fs if p.exists()]


def _jsonl_files() -> list[Path]:
    v = var_dir()
    return [p for p in (v / "reviews" / "events.jsonl", v / "changes" / "events.jsonl", v / "exemplars" / "events.jsonl")
            if p.exists()]


def _csv_files() -> list[Path]:
    return sorted(p for n in ("05_nodes.csv", "05_edges.csv") for p in DATA.glob(f"*/{n}"))


def _write_text(p: Path, text: str) -> None:
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, p)


def _registry(reg: dict, sw: "_Swap", moves: dict[str, str]) -> dict:
    """등록부 하나를 옮긴 것(옛 id를 적어 둔 칸은 그대로, 옮긴 짝 · 다시 쓰지 않을 번호 · 표지를 더함)."""
    keep = {k: reg[k] for k in KEEP_KEYS if k in reg}
    out = sw.value({k: v for k, v in reg.items() if k not in KEEP_KEYS})
    out.update(keep)
    if moves:
        out["id_moves"] = {**(reg.get("id_moves") or {}), **moves}
        out["retired_ids"] = sorted(set(reg.get("retired_ids") or []) | set(moves))
    out["ekc"] = MARK
    return out


def _plan_ids(cons: dict) -> dict[str, str]:
    """옮길 건축 요소의 id: 옛 L 번호 차례대로, 이미 있는 A 번호 다음부터."""
    olds = sorted((nid for nid, c in cons.items() if c.get("subclass") == MOVE_SUBCLASS and nid[:1] != SUBCLASS[MOVE_SUBCLASS][1]),
                  key=lambda i: (i[:1], int(i[1:]) if i[1:].isdigit() else 0, i))
    pre = SUBCLASS[MOVE_SUBCLASS][1]
    nums = [int(i[1:]) for i in cons if i[:1] == pre and i[1:].isdigit()]
    start = max(nums) + 1 if nums else 1
    return {old: f"{pre}{start + k:02d}" for k, old in enumerate(olds)}


def run(dry: bool = False, by: str = "명령줄", backup: bool = True) -> list[str]:
    """옮긴다. dry면 무엇을 옮길지만 보인다. backup이면 쓰기 전에 전체 백업을 뜬다(옮길 것이 있을 때만)."""
    log: list[str] = []
    reg = read_json(REGISTRY_FILE) or {"videos": {}, "cuts": {}, "concepts": {}}
    cons = reg.get("concepts") or {}
    new_ids = _plan_ids(cons)
    ids = {**(reg.get("id_moves") or {}), **new_ids}   # 앞서 옮긴 짝도 다시 건다(도중에 멈췄던 파일을 마저 옮기게)
    sw = _Swap(ids)

    # 바꿀 파일을 먼저 모두 메모리에서 짓는다(쓰기는 맨 뒤에 한꺼번에)
    changed: dict[Path, str] = {}
    for p in _json_files():
        if p == REGISTRY_FILE:
            continue
        raw = p.read_text(encoding="utf-8")
        try:
            data = json.loads(raw)
        except ValueError:
            log.append(f"읽지 못해 건너뜀: {p.relative_to(p.parents[2]) if len(p.parents) > 2 else p}")
            continue
        new = sw.value(data)
        if new != data:
            changed[p] = json.dumps(new, ensure_ascii=False, indent=2) + "\n"
    for p in _jsonl_files():
        lines, touched = [], False
        for line in p.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                lines.append(line)
                continue
            try:
                row = json.loads(line)
            except ValueError:
                lines.append(line)
                continue
            new = row if isinstance(row, dict) and row.get("what") == WHAT else sw.value(row)
            if new != row:
                touched = True
                lines.append(json.dumps(new, ensure_ascii=False))
            else:
                lines.append(line)
        if touched:
            changed[p] = "\n".join(lines) + "\n"
    for p in _csv_files():
        with open(p, encoding="utf-8-sig", newline="") as f:
            rows = list(csv.reader(f))
        if not rows:
            continue
        head = rows[0]
        out_rows = [head]
        for r in rows[1:]:
            r2 = [sw.text(c) for c in r]
            d = dict(zip(head, r2))
            before = d.get("class")
            sw.fix_class(d)
            if d.get("class") != before:
                r2[head.index("class")] = d["class"]
            out_rows.append(r2)
        if out_rows != rows:
            buf = io.StringIO()
            csv.writer(buf, lineterminator="\r\n").writerows(out_rows)
            changed[p] = "﻿" + buf.getvalue()

    reg_changed = _registry(reg, sw, new_ids) != reg

    for old, new in new_ids.items():
        log.append(f"건축 요소 id: {old} -> {new} {cons[old].get('name', '')}")
    log.append(f"바꾼 값: 상위 클래스 {sw.n['class']} · 건축 요소 id {sw.n['id']} · 관계 이름 {sw.n['rel']} · 파일 "
               f"{len(changed) + (1 if reg_changed else 0)}")
    if dry:
        log.insert(0, "(시험: 쓰지 않음)")
        for p in sorted(changed):
            log.append(f"  고칠 파일: {_rel(p)}")
        return log
    if not changed and not reg_changed:
        log.append("옮길 것이 없다(이미 EKC 2025)")
        return log
    real = bool(changed) or bool(new_ids) or sw.n["class"] or sw.n["rel"]
    if backup and real:
        from . import backup as BK
        row = BK.make(by, "EKC 2025로 옮기기 전(v0.10.0)", kind="manual")
        log.append(f"옮기기 전 백업: {row['file']}")
    with registry_lock() as cur:   # 등록부는 잠그고 다시 읽어 옮긴다(그사이 바뀐 것을 덮지 않게)
        moves = _plan_ids(cur.get("concepts") or {})
        done = _registry(cur, _Swap({**(cur.get("id_moves") or {}), **moves}), moves)
        cur.clear()
        cur.update(done)
    for p, text in changed.items():
        _write_text(p, text)
    if real:
        try:
            from server.changes import Changes
            Changes(var_dir()).add(by, WHAT, detail=(
                f"상위 클래스 {sw.n['class']} · 관계 이름 {sw.n['rel']} · 건축 요소 id "
                + (", ".join(f"{o} → {n}" for o, n in new_ids.items()) or "없음")), after={"id_moves": new_ids, "at": now()})
        except Exception as e:  # 바뀐 기록을 못 남겨도 옮긴 것은 그대로(까닭만 알림)
            log.append(f"바뀐 기록에 남기지 못함: {e}")
    log.append("다 옮김. 그래프 파일은 5단계가 다시 쓴다(uv run tric stage 5)")
    return log


def _rel(p: Path) -> str:
    for base in (DATA.parent,):
        try:
            return str(p.relative_to(base))
        except ValueError:
            pass
    return str(p)


def ensure(by: str = "서버", backup: bool = True) -> list[str]:
    """표지가 없으면 옮긴다(되살리기 · 서버가 뜰 때). 옮길 것이 없으면 표지만 둔다."""
    if not needed():
        return []
    return run(by=by, backup=backup)
