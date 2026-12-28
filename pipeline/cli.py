"""명령줄(uv run tric)."""
from __future__ import annotations

import argparse
import json
import sys
import traceback
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .common import DATA, INPUTS, ROOT, cut_dir, read_json

STAGES: dict = {}


def _load_stages() -> None:
    global s1_register, s2_identify, s3_match, s4_evidence, s5_output, s6_read
    from . import s1_register, s2_identify, s3_match, s4_evidence, s5_output, s6_read
    STAGES.update({1: s1_register.run, 2: s2_identify.run, 3: s3_match.run, 4: s4_evidence.run})


def _resolve_input(arg: str) -> Path:
    p = Path(arg)
    if not p.is_absolute():
        p = (Path.cwd() / p) if (Path.cwd() / p).exists() else ROOT / arg
    if not (p / "meta.json").exists() and (INPUTS / arg / "meta.json").exists():
        p = INPUTS / arg
    if not (p / "meta.json").exists():
        raise SystemExit(f"입력 폴더가 아니다(meta.json 없음): {arg}")
    return p


def run_one(src: Path, final: bool = True, keep: bool = False) -> str:
    _load_stages()
    iid = s1_register.stage_input(src)
    reg = s1_register.run(iid)
    if not reg["graph"]:
        s4_evidence.run(iid)
        if reg["kind"] == "E3":
            s2_identify.run(iid)
        if reg["kind"] == "E4":
            s6_read.run(iid)
            if final:
                _final(s5_output.run())
        return iid
    if keep and s3_match.can_keep(iid):
        s3_match.run(iid, keep_elements=True)
        s4_evidence.run(iid)
    else:
        for n in (2, 3, 4):
            STAGES[n](iid)
    if final:
        _final(s5_output.run(iid))
    return iid


def _final(report: dict) -> None:
    if not report.get("ok", True):
        print("막는 점검에 오류가 있다(out/check.txt). 그래프 파일은 썼다.", file=sys.stderr)
        raise SystemExit(2)


def run_all(folders: list[Path], jobs: int) -> int:
    _load_stages()
    srcs = sorted((p.parent for folder in folders for p in folder.glob("*/meta.json")
                   if not p.parent.name.startswith(("_", "."))), key=lambda p: p.name)
    metas = {p: read_json(p / "meta.json") for p in srcs}
    srcs = [p for p in srcs if (metas[p] or {}).get("kind") != "M1"]
    evid = [p for p in srcs if not s1_register.is_target(metas[p])]
    scenes = [p for p in srcs if s1_register.is_target(metas[p])]
    failed = []
    def safe1(fn, x):
        try:
            return True, fn(x)
        except BaseException as e:
            traceback.print_exc()
            failed.append(f"{getattr(x, 'name', x)}: {getattr(fn, '__module__', '')} - {e}")
            return False, None

    ids = []
    for p in evid:
        ok, iid = safe1(s1_register.stage_input, p)
        if ok and safe1(s1_register.run, iid)[0]:
            ids.append(iid)
            safe1(s4_evidence.run, iid)
    sids = []
    for p in scenes:
        ok, iid = safe1(s1_register.stage_input, p)
        if ok and safe1(s1_register.run, iid)[0]:
            sids.append(iid)
    e3 = [i for i in ids if (read_json(cut_dir(i) / "01_register.json") or {}).get("kind") == "E3"]

    def safe(fn, iid):
        try:
            fn(iid)
            return None
        except BaseException as e:
            traceback.print_exc()
            return f"{iid}: {fn.__module__} - {e}"

    with ThreadPoolExecutor(max_workers=jobs) as ex:
        for r in ex.map(lambda i: safe(s2_identify.run, i), sids + e3):
            if r:
                failed.append(r)
    bad = {f.split(":")[0] for f in failed}
    for iid in sids:
        if iid in bad:
            continue
        for fn in (s3_match.run, s4_evidence.run):
            r = safe(fn, iid)
            if r:
                failed.append(r)
                break
    try:
        s6_read.run()
    except BaseException as e:
        traceback.print_exc()
        failed.append(f"글에서 읽은 관계: {e}")
    if not s5_output.run()["ok"]:
        failed.append("5단계: 막는 점검에 오류가 있다(out/check.txt)")
    if failed:
        print("\n실패한 입력:\n" + "\n".join(f"  {f}" for f in failed), file=sys.stderr)
        return 1
    return 0


def status() -> None:
    files = ["01_register.json", "02_elements.json", "03_match.json", "04_evidence.json", "05_nodes.csv"]
    alt = {"02_elements.json": "02_ocr.json", "04_evidence.json": "04_verify.json"}
    print(f"{'입력':8} {'종류':4} 1 2 3 4 5")
    for d in sorted(p for p in DATA.iterdir() if p.is_dir()) if DATA.exists() else []:
        reg = read_json(d / "01_register.json") or {}
        marks = []
        for f in files:
            if not reg.get("graph", True) and f in alt:
                f = alt[f]
            marks.append("o" if (d / f).exists() else ".")
        print(f"{d.name:8} {reg.get('kind', '?'):4} {' '.join(marks)}")


def _approvers() -> list[str]:
    from .common import config
    a = (config().get("server") or {}).get("exemplar_approvers", [])
    return [str(x) for x in a] if isinstance(a, list) else []


def _basis_from(args) -> dict:
    from .s4_evidence import Web, fetch_record
    if args.url:
        return {"kind": "aks", "rec": fetch_record(Web.fresh(), args.url)}
    if args.input:
        return {"kind": "input", "id": args.input}
    if args.exemplar:
        return {"kind": "exemplar", "id": args.exemplar, "no": args.no}
    raise SystemExit("근거를 준다: --url(AKS 레코드) · --input(근거 자료) · --exemplar와 --no(사료 기준의 사료)")


def v050_cmd(args) -> int:
    import json

    from . import exemplar, nodes
    if args.cmd == "migrate" and args.what == "ekc2025":
        from . import migrate_ekc2025
        print("\n".join(migrate_ekc2025.run(dry=args.dry, by=args.by)))
        return 0
    if args.cmd == "migrate":
        try:
            log = nodes.migrate_v050(dry=args.dry)
        except nodes._DryRun as d:
            log = ["(시험: 쓰지 않음)"] + d.log
        print("\n".join(log))
        return 0
    if args.cmd == "seed":
        data = json.loads(Path(args.file).read_text(encoding="utf-8"))
        fn = nodes.seed_places if args.what == "places" else nodes.seed_rituals
        try:
            log = fn(data, by=args.by, dry=args.dry)
        except nodes._DryRun as d:
            log = ["(시험: 쓰지 않음)"] + d.log
        print("\n".join(log))
        return 0
    if args.cmd == "node":
        try:
            if args.what == "add":
                nid, c = nodes.create(args.by, args.name or "", args.sub or "", _basis_from(args), hanja=args.hanja,
                                      within=args.within, type_=args.type, broader=args.broader, period=args.period)
                print(f"만듦: {nodes.summary_line(c)} · 근거 {c['source'].get('url') or c['source'].get('db_label')}")
            elif args.what == "promote":
                if not args.args:
                    raise SystemExit("제안 노드 id를 준다")
                b4, af = nodes.promote_with_basis(args.args[0], args.by, _basis_from(args))
                print(f"정식으로: {nodes.summary_line(af)} · {af['status_note']}")
            else:
                if len(args.args) != 3:
                    raise SystemExit("node link <노드 id> <관계: ekc:isLocatedIn · dcterms:type · ekc:isKindOf · dcterms:hasPart> <끝 id>")
                nodes.edit_links(args.args[0], args.args[1], args.args[2], args.by, remove=args.remove, basis=(args.url or "").strip())
                print("고침")
        except nodes.NodeError as e:
            raise SystemExit(str(e))
        return 0
    st = exemplar.default()
    try:
        if args.what in ("add", "edit"):
            if not args.args:
                raise SystemExit("글 파일(JSON: 화면의 칸과 같은 꼴)을 준다")
            data = json.loads(Path(args.args[-1]).read_text(encoding="utf-8"))
            exemplar.check_sources(data)
            xid, old, new = st.save(args.by, data, _approvers(), xid=args.args[0] if args.what == "edit" else None)
            print(f"{'고침' if old else '넣음'}: {xid} 「{new['title']}」 · 노드 {new['node_id']} · 판 {new['version']} · {st.state(xid)}")
            bad = [s for s in new["exemplar"]["sources"] if s.get("url") and not (s.get("checked") or {}).get("opened")]
            for s in bad:
                print(f"  사료 {s['no']}의 주소가 열리지 않았다: {s['url']}", file=sys.stderr)
        elif args.what == "list":
            states = st.states()
            for m in st.all():
                print(f"{m['id']} {m.get('node_id', '')} [{states.get(m['id'], exemplar.WAIT)}] {m['exemplar']['genre']} 「{m['title']}」")
        elif args.what == "show":
            m = st.get(args.args[0] if args.args else "")
            if not m:
                raise SystemExit("없는 사료 기준")
            print(json.dumps(m, ensure_ascii=False, indent=2))
            for ev in st.events(m["id"]):
                print(exemplar.history_line(ev))
        else:
            if len(args.args) != 2:
                raise SystemExit("exemplar link <장면 입력 id> <사료 기준 id> [--conf 추정] [--remove]")
            old, new = exemplar.set_link(args.args[0], args.args[1], args.by, args.conf, args.note, remove=args.remove)
            print(("뗌" if args.remove else "이음") + f": {args.args[0]} -> {args.args[1]}. 그래프에 넣으려면 tric stage 5")
    except exemplar.ExemplarError as e:
        raise SystemExit(e.msg)
    return 0


def scout_cmd(args) -> int:
    import os

    from . import scout
    store = scout.Store()
    n = args.n
    if args.url:
        vid = scout.video_id(args.url)
        if not vid:
            raise SystemExit("유튜브 영상 주소가 아니다")
        try:
            meta = scout.fetch_meta(vid)
            span = scout.check_span(meta["duration"], args.start, args.end)
        except scout.ScoutError as e:
            raise SystemExit(str(e))
        n = store.create(os.environ.get("TRIC_ALIAS") or "명령줄", vid, meta)
        topic = [t.strip() for t in args.topic.split(",") if t.strip()]
        store.update(n, lambda s: s.update({"span": list(span), "topic": topic, "hint": args.hint.strip()[:300]}))
        e = scout.estimate()
        print(f"{scout.tag(n)} 「{meta['title']}」 {scout.tc(meta['duration'])} · 볼 구간 {scout.tc(span[0])}~{scout.tc(span[1])}")
        print(f"어림: LLM {e['calls_min']}~{e['calls_max']}회 · {e['usd_min']:.2f}~{e['usd_max']:.2f}달러 · {e['remaining_text']}")
        if not e["allowed"]:
            raise SystemExit(e["why"])
    if n is None:
        raise SystemExit("찾기 번호나 --url이 필요하다")
    st = scout.run(n, store)
    for sc in st["scenes"]:
        print(f"K{sc['k']:02d} {scout.tc(sc['start'])}~{scout.tc(sc['end'])} {sc['title']}: "
              + ", ".join(scout.tc(f["t"]) for f in sc["frames"]))
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="tric", description="TRIC 지식그래프 파이프라인")
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("run", help="입력 폴더 하나를 1~5단계 끝까지")
    a.add_argument("input")
    a.add_argument("--keep", action="store_true",
                   help="사람 칸 · 쓰임만 고친 때: 2 · 3단계 결과가 있으면 요소를 다시 식별하지 않음(LLM 없음)")
    a = sub.add_parser("all", help="폴더 안의 모든 입력(기본: 표준입력/ + 올린입력/)")
    a.add_argument("folder", nargs="?")
    a.add_argument("--jobs", type=int, default=4, help="2단계(LLM)를 나란히 돌릴 수")
    a = sub.add_parser("stage", help="한 단계만")
    a.add_argument("n", type=int, choices=[1, 2, 3, 4, 5])
    a.add_argument("input_id", nargs="?")
    sub.add_parser("status", help="입력마다 어느 단계까지 했나")
    a = sub.add_parser("norm", help="근거에서 글에서 읽은 관계 짓기(반차도 덤프 + E4 글). 5단계는 따로")
    a.add_argument("input_id", nargs="?", help="E4 입력 하나만")
    a = sub.add_parser("scout", help="영상에서 씬 찾기. 번호를 주면 웹에서 넣은 찾기를, --url을 주면 새로")
    a.add_argument("n", nargs="?", type=int)
    a.add_argument("--url")
    a.add_argument("--topic", default="", help="주제(쉼표로 여럿)")
    a.add_argument("--start", default="")
    a.add_argument("--end", default="")
    a.add_argument("--hint", default="", help="짚은 지점 · 메모")
    a = sub.add_parser("serve", help="로컬 서버")
    a.add_argument("--port", type=int)
    a = sub.add_parser("key", help="접근 키 발급(터미널에서만) · 목록 · 폐기")
    a.add_argument("name", nargs="?", help="받는 사람의 이름(시스템 안의 별칭)")
    a.add_argument("--replace", action="store_true", help="같은 별칭이 있으면 새 키로 바꾼다(옛 키는 무효)")
    g = a.add_mutually_exclusive_group()
    g.add_argument("--list", action="store_true", help="별칭과 만든 때만 보인다")
    g.add_argument("--revoke", metavar="이름", help="그 별칭의 키를 없앤다")
    sub.add_parser("index", help="덤프 검색 색인 짓기(index/search.sqlite)")
    a = sub.add_parser("search", help="덤프 표제어 + 기존 노드 찾기")
    a.add_argument("q")
    a.add_argument("--db")
    a.add_argument("--limit", type=int, default=10)
    a.add_argument("--json", action="store_true")
    a = sub.add_parser("search-server", help="덤프 검색 HTTP API(127.0.0.1, 읽기만)")
    a.add_argument("--port", type=int, default=8762)
    a = sub.add_parser("exemplar", help="사료 기준: add · list · show · link")
    a.add_argument("what", choices=["add", "edit", "list", "show", "link"])
    a.add_argument("args", nargs="*")
    a.add_argument("--by", default="Claude", help="기록에 남는 이름")
    a.add_argument("--conf", default="추정", help="잇기의 확신도")
    a.add_argument("--note", default="")
    a.add_argument("--remove", action="store_true")
    a = sub.add_parser("node", help="사람이 노드 만들기(add) · 제안을 근거로 정식으로(promote) · 잇기(link)")
    a.add_argument("what", choices=["add", "promote", "link"])
    a.add_argument("args", nargs="*")
    a.add_argument("--name")
    a.add_argument("--sub")
    a.add_argument("--hanja", default="")
    a.add_argument("--url", help="AKS 레코드 주소(열어서 표제어를 확인)")
    a.add_argument("--input", help="근거 자료 id")
    a.add_argument("--exemplar", help="사료 기준 id(--no와 함께: 사료 번호)")
    a.add_argument("--no", type=int)
    a.add_argument("--within", default="")
    a.add_argument("--type", default="")
    a.add_argument("--broader", default="")
    a.add_argument("--period", default="")
    a.add_argument("--by", default="Claude")
    a.add_argument("--remove", action="store_true", help="link에서 잇기를 뗀다")
    a = sub.add_parser("seed", help="씨앗 넣기(공간 · 의례 나무)")
    a.add_argument("what", choices=["places", "rituals"])
    a.add_argument("file")
    a.add_argument("--dry", action="store_true")
    a.add_argument("--by", default="Claude")
    a = sub.add_parser("backup", help="전체 백업(v0.7.0) · backup list")
    a.add_argument("what", nargs="?", choices=["make", "list"], default="make")
    a.add_argument("--why", default="")
    a.add_argument("--by", default="명령줄")
    a = sub.add_parser("reset", help="전체 초기화(먼저 백업, v0.7.0)")
    a.add_argument("--yes", action="store_true")
    a.add_argument("--by", default="명령줄")
    a = sub.add_parser("restore", help="백업으로 되돌리기(지금 것을 먼저 백업, v0.7.0)")
    a.add_argument("name")
    a.add_argument("--yes", action="store_true")
    a.add_argument("--no-backup", action="store_true", help="되살리기 전 백업을 뜨지 않는다(견본의 매일 되살리기, v0.9.2: 지금 것은 버림)")
    a.add_argument("--by", default="명령줄")
    a = sub.add_parser("agent-tasks", help="에이전트 답을 기다리는 LLM 할 일 목록(TRIC_LLM_TASKS=1로 돌린 뒤)")
    a.add_argument("input_id", nargs="?")
    a = sub.add_parser("agent-answer", help="에이전트가 지은 답을 스키마로 검사해 LLM 캐시(길 agent)에 넣기")
    a.add_argument("task", help="할 일 파일(data/<입력>/llm/tasks/<이름>.json)")
    a.add_argument("answer", help="답 JSON 파일(- 이면 표준 입력)")
    a.add_argument("--by", default="agent", help="답을 지은 이(장부의 모델 칸)")
    a = sub.add_parser("migrate", help="자료를 새 스키마 꼴로 옮기기")
    a.add_argument("what", choices=["v050", "ekc2025"])
    a.add_argument("--dry", action="store_true")
    a.add_argument("--by", default="명령줄")
    a = sub.add_parser("site", help="새 웹 서버(tric-kg-2)")
    a.add_argument("--port", type=int)
    a = sub.add_parser("load", help="덤프를 저장에 넣기(의궤 글귀 · AKS 표지 · 근거목록)")
    a.add_argument("--dumps")
    a = sub.add_parser("batch", help="올림 묶음(JSONL)을 저장에 넣기")
    a.add_argument("file")
    a.add_argument("--by", required=True)
    a.add_argument("--dry", action="store_true")
    a = sub.add_parser("archive", help="옛 사이트의 자료를 보관에 넣기")
    a.add_argument("old")
    a = sub.add_parser("clear", help="지식그래프를 보관에 옮기고 비우기(걷어내기)")
    a.add_argument("--label", required=True, help="보관 이름")
    a.add_argument("--targets", help="대상 의궤 레코드 id(쉼표로 이음), meta targets를 이 값으로")
    a.add_argument("--dry", action="store_true", help="바꾸지 않고 셈만 본다")
    sub.add_parser("export", help="저장에서 그래프 파일 · 꾸러미 뽑기")
    args = ap.parse_args(argv)

    if args.cmd == "site":
        if args.port:
            import os
            os.environ["TRIC_PORT"] = str(args.port)
        from server.site import serve as serve2
        serve2(args.port)
        return 0
    if args.cmd == "load":
        from . import load as LOAD
        from .common import config
        from .store import get as store_get
        d = Path(args.dumps) if args.dumps else Path((config().get("site") or {}).get("dumps") or (ROOT / "dumps"))
        print(json.dumps(LOAD.load(store_get(), d), ensure_ascii=False, indent=1))
        return 0
    if args.cmd == "batch":
        from . import batch as BATCH
        res = BATCH.run(Path(args.file), args.by, args.dry)
        print(json.dumps(res, ensure_ascii=False, indent=1))
        return 1 if res["counts"]["오류"] else 0
    if args.cmd == "archive":
        from . import archive as ARCH
        print(json.dumps(ARCH.run(Path(args.old)), ensure_ascii=False))
        return 0
    if args.cmd == "clear":
        from . import clear as CLEAR
        argv_ = ["--label", args.label] + (["--targets", args.targets] if args.targets is not None else []) \
            + (["--dry"] if args.dry else [])
        return CLEAR.main(argv_)
    if args.cmd == "export":
        from . import export as EXP
        print(json.dumps(EXP.run(), ensure_ascii=False))
        return 0

    if args.cmd == "run":
        run_one(_resolve_input(args.input), keep=args.keep)
    elif args.cmd == "all":
        folders = [Path(args.folder)] if args.folder else [INPUTS, ROOT / "올린입력"]
        return run_all([f for f in folders if f.exists()], args.jobs)
    elif args.cmd == "stage":
        _load_stages()
        if args.n == 5:
            if not s5_output.run(args.input_id)["ok"]:
                print("막는 점검에 오류가 있다(out/check.txt). 그래프 파일은 썼다.", file=sys.stderr)
                return 2
        else:
            if not args.input_id:
                raise SystemExit("입력 id가 필요하다(예: S1-01)")
            if args.n == 1 and not (cut_dir(args.input_id) / "input").exists():
                s1_register.stage_input(_resolve_input(args.input_id))
            elif args.n != 1 and not (cut_dir(args.input_id) / "01_register.json").exists():
                raise SystemExit(f"등록되지 않은 입력이다: {args.input_id}(먼저 1단계)")
            STAGES[args.n](args.input_id)
    elif args.cmd == "status":
        status()
    elif args.cmd == "norm":
        _load_stages()
        s6_read.run(args.input_id)
    elif args.cmd == "scout":
        return scout_cmd(args)
    elif args.cmd == "serve":
        if args.port:
            import os
            os.environ["TRIC_PORT"] = str(args.port)
        from server.app import serve
        serve(args.port)
    elif args.cmd == "key":
        from server.auth import cli_key
        return cli_key(args.name, replace=args.replace, list_=args.list, revoke=args.revoke)
    elif args.cmd == "agent-tasks":
        base = DATA / args.input_id if args.input_id else DATA
        tasks = sorted(base.glob("**/llm/tasks/*.json"))
        for t in tasks:
            c = t.parent.parent / t.name
            done = (read_json(c) or {}).get("request_hash") == (read_json(t) or {}).get("request_hash")
            print(("[답 있음] " if done else "[기다림] ") + str(t.relative_to(ROOT)))
        print(f"합계 {len(tasks)}")
    elif args.cmd == "agent-answer":
        from . import llm
        raw = sys.stdin.read() if args.answer == "-" else Path(args.answer).read_text(encoding="utf-8")
        try:
            ans = json.loads(raw)
        except json.JSONDecodeError as e:
            raise SystemExit(f"답이 JSON이 아니다: {e}")
        try:
            out = llm.agent_answer(Path(args.task), ans, by=args.by)
        except llm.LLMError as e:
            raise SystemExit(str(e))
        print(f"넣음: {out}")
    elif args.cmd in ("exemplar", "node", "seed", "migrate"):
        return v050_cmd(args)
    elif args.cmd in ("backup", "reset", "restore"):
        return backup_cmd(args)
    elif args.cmd in ("index", "search", "search-server"):
        from . import search as dsearch
        if args.cmd == "index":
            return dsearch.cli(["index"])
        if args.cmd == "search":
            return dsearch.cli(["search", args.q, "--limit", str(args.limit)]
                               + (["--db", args.db] if args.db else []) + (["--json"] if args.json else []))
        return dsearch.cli(["serve", "--port", str(args.port)])
    return 0


def backup_cmd(args) -> int:
    from . import backup as B
    try:
        if args.cmd == "backup" and args.what == "list":
            for r in B.listing():
                print(f"{r['file']}  {r.get('at', '')[:16]}  {r.get('by', '')}  {B.human_size(r.get('bytes', 0))}  "
                      f"{r.get('why', '')}{'  (파일 없음)' if r['missing'] else ''}")
            return 0
        if args.cmd == "backup":
            r = B.make(args.by, args.why)
            print(f"백업: {B.backup_dir() / r['file']} · 파일 {r['files']}개 · {B.human_size(r['bytes'])} · {r['counts']}")
            return 0
        if not args.yes:
            raise SystemExit("되돌릴 수 없는 일이라 --yes를 붙여야 한다(먼저 백업은 한다)")
        import socket
        from .common import config
        port = int(config()["server"].get("port", 8760))
        with socket.socket() as so:
            so.settimeout(1)
            if so.connect_ex(("127.0.0.1", port)) == 0:
                raise SystemExit(f"서버가 떠 있다(127.0.0.1:{port}). 웹의 현황 > 데이터에서 하거나, 서버를 멈춘 뒤 다시 한다"
                                 "(systemd로 띄웠으면 systemctl --user stop <단위 이름>)")
        from server.changes import Changes
        from .common import var_dir
        if args.cmd == "reset":
            r = B.reset(args.by)
            Changes(var_dir()).add(args.by, "전체 초기화", "", f"백업 {r['file']} · 명령줄 · "
                                   + " · ".join(f"{k} {v}" for k, v in r["counts"].items()))
            print(f"초기화했다. 백업: {B.backup_dir() / r['file']}. 다음: uv run tric stage 5(빈 그래프) · 서버를 다시 띄운다")
        else:
            src, before = B.restore(args.name, args.by, keep_before=not args.no_backup)
            was = f"그 전 것은 백업 {before['file']}" if before else "그 전 것은 백업하지 않음(--no-backup)"
            Changes(var_dir()).add(args.by, "백업 되살림", "", f"{src['file']} · 명령줄 · {was}")
            print(f"되살렸다: {src['file']}({was}). 다음: uv run tric stage 5 · 서버를 다시 띄운다")
        return 0
    except B.BackupError as e:
        print(e.msg, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
