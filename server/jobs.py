"""작업(결정 17 · 40 · 43 · 47): 웹에서 시작한 파이프라인 실행을 차례로 돌린다.

- 작업 하나 = `tric` 명령 몇 줄(예: ["run", "올린입력/S1-09"]). 서버 안의 일꾼 스레드 하나가 하나씩 돌린다
  (동시에 바꾸면 차례로 처리). 명령은 하위 프로세스로 돈다(서버가 죽지 않게, 로그를 따로 남기게).
- 돈이 드는 작업(LLM)은 어림을 보이고 시작한다. 관리자가 아니면 "승인 대기"로 두고 관리자가 시작한다
  (config.toml [server] run_by = "admins"가 기본. "all"이면 누구나).
- 돈이 들지 않아야 하는 작업(사람 칸 고치기 · 갈래 빼기)은 TRIC_NO_LLM=1로 돌린다(캐시에 없는 호출은 멈춤).
- 상태: 승인 대기 · 기다림 · 도는 중 · 끝 · 실패 · 취소. 기록은 var/jobs/jobs.jsonl(사건을 덧붙임), 로그는 var/jobs/<n>.log.
"""
from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
from pathlib import Path

from pipeline.common import ROOT, append_jsonl, josa, read_jsonl

STATES = ("승인 대기", "기다림", "도는 중", "끝", "실패", "취소")


def iso(t: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S+09:00", time.localtime(t))


class Jobs:
    def __init__(self, var: Path, clock=time.time, runner=None, autostart: bool = True,
                 on_done=None):
        self.dir = Path(var) / "jobs"
        self.file = self.dir / "jobs.jsonl"
        self.clock = clock
        self.runner = runner or self._run_subprocess
        self.lock = threading.Lock()
        self.wake = threading.Event()
        self.on_done = on_done
        self.paused = False   # 전체 백업 · 초기화 · 되살리기 동안 새 작업을 꺼내지 않는다(v0.7.0)
        self._thread = None
        self._jobs = self._load()
        # 서버가 다시 뜨면 도는 중이던 작업은 실패로(하위 프로세스는 함께 끝났다)
        for j in self._jobs.values():
            if j["state"] == "도는 중":
                self._event(j["id"], state="실패", note="서버가 다시 떠서 끊김")
        if autostart:
            self.start()

    # ----- 기록 -----

    def _load(self) -> dict[int, dict]:
        jobs: dict[int, dict] = {}
        if self.file.exists():
            for ev in read_jsonl(self.file):
                if not isinstance(ev, dict) or "id" not in ev:
                    continue
                if ev.get("ev") == "new":
                    jobs[ev["id"]] = {**ev["job"], "events": [ev]}
                elif ev["id"] in jobs:
                    jobs[ev["id"]].update({k: v for k, v in ev.items() if k not in ("ev", "id", "t")})
                    jobs[ev["id"]]["events"].append(ev)
        return jobs

    def reload(self) -> None:
        """전체 초기화 · 되살리기(v0.7.0) 뒤 기록 파일에서 다시 읽는다. 부르는 쪽이 self.lock을 쥔다.
        되살린 기록에서 끝나지 않은 작업은 지금 도는 것이 아니므로 닫는다(옛 명령이 다시 돌지 않게)."""
        self._jobs = self._load()
        for j in list(self._jobs.values()):
            if j["state"] == "도는 중":
                self._event(j["id"], state="실패", note="되살린 기록: 그때 도는 중이던 작업")
            elif j["state"] in ("승인 대기", "기다림"):
                self._event(j["id"], state="취소", note="되살린 기록: 그때 기다리던 작업")

    def _append(self, ev: dict) -> None:
        append_jsonl(self.file, ev)

    def _event(self, n: int, **kw) -> None:
        ev = {"ev": "update", "id": n, "t": iso(self.clock()), **kw}
        self._append(ev)
        self._jobs[n].update(kw)
        self._jobs[n]["events"].append(ev)

    # ----- 묻기 -----

    def all(self) -> list[dict]:
        with self.lock:
            return sorted((dict(j) for j in self._jobs.values()), key=lambda j: -j["id"])

    def get(self, n: int) -> dict | None:
        with self.lock:
            j = self._jobs.get(n)
            return dict(j) if j else None

    def log(self, n: int, tail: int = 20000) -> str:
        p = self.dir / f"{n}.log"
        if not p.exists():
            return ""
        t = p.read_text(encoding="utf-8", errors="replace")
        return t[-tail:]

    def busy_inputs(self) -> set[str]:
        return {i for j in self.all() if j["state"] in ("승인 대기", "기다림", "도는 중") for i in j.get("inputs", [])}

    # ----- 넣기 · 바꾸기 -----

    def submit(self, title: str, commands: list[list[str]], by: str, inputs: list[str], estimate: dict | None,
               no_llm: bool, approved: bool) -> int:
        with self.lock:
            n = max(self._jobs, default=0) + 1
            job = {"id": n, "title": title, "commands": commands, "by": by, "inputs": inputs, "estimate": estimate,
                   "no_llm": no_llm, "state": "기다림" if approved else "승인 대기", "at": iso(self.clock()),
                   "approved_by": by if approved else "", "started": "", "ended": "", "note": "", "actual_usd": None}
            ev = {"ev": "new", "id": n, "t": job["at"], "job": job}
            self._append(ev)
            self._jobs[n] = {**job, "events": [ev]}
        self.wake.set()
        return n

    def approve(self, n: int, by: str) -> None:
        with self.lock:
            j = self._jobs.get(n)
            if not j or j["state"] != "승인 대기":
                raise ValueError("승인 대기인 작업만 시작할 수 있다")
            self._event(n, state="기다림", approved_by=by)
        self.wake.set()

    def cancel(self, n: int, by: str) -> None:
        with self.lock:
            j = self._jobs.get(n)
            if not j or j["state"] not in ("승인 대기", "기다림"):
                raise ValueError("기다리는 작업만 취소할 수 있다(도는 작업은 끝까지 간다)")
            self._event(n, state="취소", note=f"{josa(by, '이/가')} 취소")

    # ----- 일꾼 -----

    def start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._loop, name="tric-jobs", daemon=True)
            self._thread.start()

    def _next(self) -> dict | None:
        with self.lock:
            if self.paused:
                return None
            ws = sorted((j for j in self._jobs.values() if j["state"] == "기다림"), key=lambda j: j["id"])
            if not ws:
                return None
            j = ws[0]
            self._event(j["id"], state="도는 중", started=iso(self.clock()))
            return dict(j)

    def _loop(self) -> None:
        while True:
            j = self._next()
            if j is None:
                self.wake.wait(timeout=5)
                self.wake.clear()
                continue
            ok, note = False, ""
            try:
                ok, note = self.runner(j, self.dir / f"{j['id']}.log")
            except Exception as e:  # noqa: BLE001
                ok, note = False, f"{type(e).__name__}: {e}"
            with self.lock:
                self._event(j["id"], state="끝" if ok else "실패", ended=iso(self.clock()), note=note,
                            actual_usd=self.actual_usd(j["id"], j.get("started", "")))
            if self.on_done:
                try:
                    self.on_done(self.get(j["id"]))
                except Exception:  # noqa: BLE001
                    pass

    @staticmethod
    def actual_usd(n: int, started: str = "") -> float | None:
        """그 작업이 쓴 돈: 비용 장부에서 작업 번호가 같고 그 작업이 시작한 뒤에 적힌 줄. 장부는 전체 초기화에도 남고 작업 번호는
        1부터 다시 쓰므로(D-0007), 번호만으로 세면 옛 세계의 같은 번호 작업이 쓴 돈이 섞인다."""
        p = ROOT / "out" / "llm_calls.jsonl"
        if not p.exists():
            return None
        tot, seen = 0.0, False
        for r in read_jsonl(p):
            if isinstance(r, dict) and str(r.get("job")) == str(n) and str(r.get("at", "")) >= started:
                seen = True
                tot += r.get("cost_usd") or 0
        return round(tot, 4) if seen else 0.0

    @staticmethod
    def _run_subprocess(j: dict, logfile: Path) -> tuple[bool, str]:
        env = dict(os.environ)
        env["TRIC_ALIAS"], env["TRIC_JOB"] = j["by"], str(j["id"])
        env["TRIC_VAR"] = str(logfile.resolve().parent.parent)  # 5단계가 서버와 같은 검수 판정 기록(var/reviews)을 읽게
        env["PATH"] = env.get("PATH", "") + os.pathsep + str(Path.home() / ".local" / "bin")
        if j.get("no_llm"):
            env["TRIC_NO_LLM"] = "1"
        logfile.parent.mkdir(parents=True, exist_ok=True)
        with open(logfile, "a", encoding="utf-8") as log:
            for cmd in j["commands"]:
                log.write(f"\n$ tric {' '.join(cmd)}\n")
                log.flush()
                p = subprocess.run([sys.executable, "-m", "pipeline.cli", *cmd], cwd=ROOT, env=env,
                                   stdout=log, stderr=subprocess.STDOUT, timeout=6 * 3600)
                if p.returncode != 0:
                    return False, f"tric {' '.join(cmd)}: 끝 코드 {p.returncode}"
        return True, ""
