"""Run sandboxed code one Monty suspension at a time, so the playground can show each pause.

Monty never runs host code itself. Whenever the sandboxed program needs something from outside
(a host function, a file, an environment variable, an import it doesn't bundle), the worker
suspends and hands the host a snapshot. The host decides what happens and resumes it. The
`Stepper` records every one of those hand-offs as an `Event`, and can stop at each one.
"""

import re
import time
from dataclasses import dataclass

from pydantic_monty import (
    NOT_HANDLED,
    FunctionSnapshot,
    Monty,
    MontyComplete,
    MontyCrashedError,
    MontyError,
    MontyRuntimeError,
    MontySyntaxError,
    MontyTypingError,
    NameLookupSnapshot,
)

from lab.sandbox.stateful import assigned_names, describe, hit_limit, read_variables, source_line


def fmt_call(name: str, args: tuple, kwargs: dict, limit: int = 80) -> str:
    text = ", ".join([repr(a) for a in args] + [f"{k}={v!r}" for k, v in kwargs.items()])
    if len(text) > limit:
        text = text[:limit] + "…"
    return f"{name}({text})"


def type_errors(report: str) -> str:
    """One line per diagnostic in a type-check report: 'line 3: Unknown key "titel" for TypedDict `Story`'."""
    found, message = [], None
    for raw in report.splitlines():
        line = raw.strip()
        if m := re.match(r"(?:error|warning)\[[\w-]+\]: (.*)", line):
            message = m.group(1)
        elif message and (m := re.match(r"--> [^:]+:(\d+):\d+", line)):
            found.append(f"line {m.group(1)}: {message}")
            message = None
    return "\n".join(found) or report.strip().splitlines()[0]


@dataclass
class Event:
    kind: str  # start | call | os | approval | print | moved | done | error
    title: str
    detail: str = ""
    line: int | None = None
    ms: float | None = None


@dataclass
class Pause:
    """Where the program is suspended right now, and what the host would do next."""

    kind: str  # call | approval | os (files, env vars...) | import (a module Monty doesn't bundle)
    name: str
    args: tuple
    kwargs: dict
    line: int | None
    snippet: str  # the exact source text of the call


class Stepper:
    def __init__(self, pool: Monty, functions: dict, needs_approval: set[str], limits: dict,
                 type_check: bool = False, type_stubs: str | None = None, max_host_calls: int | None = None,
                 release_when_idle: bool = False):
        """`release_when_idle` gives the worker back to the pool after every run and keeps the
        session as dump bytes until the next one, so an idle visitor doesn't hold a process."""
        self.pool = pool
        self.max_host_calls = max_host_calls
        self.release_when_idle = release_when_idle
        self.host_calls = 0
        self.last_pid: int | None = None
        self.functions = functions
        self.needs_approval = needs_approval
        self.limits = {**limits, "max_suspensions": 1_000_000}
        self.type_check = type_check
        self.type_stubs = type_stubs
        self.names: set[str] = set()
        self.slow_names: set[str] = set()  # variables whose repr() hit a limit; see read_variables
        self.os_handler = None  # answers OS calls (e.g. an OSAccess virtual filesystem); None refuses them
        self.last_dump: bytes | None = None
        self.events: list[Event] = []
        self.code = ""
        self.snap = None
        self.pause: Pause | None = None
        self.status = "idle"  # idle | paused | done | error
        self.result = None
        self.error: str | None = None
        self.step = True
        self.runs = 0
        self.moves = 0
        self.vars: list[dict] = []
        self._started = 0.0
        self._session = None if release_when_idle else self._open()

    # ---- session lifecycle ------------------------------------------------------------------

    def _checkout(self):
        session = self.pool.checkout(
            limits=self.limits, type_check=self.type_check, type_check_stubs=self.type_stubs
        )
        session.__enter__()
        return session

    def _open(self):
        session = self._checkout()
        if self.last_dump:
            session.load_session(self.last_dump)
        return session

    def _reopen(self) -> None:
        """Throw the current worker away and continue from the last good dump."""
        self.close()
        self._session = self._open()

    def close(self) -> None:
        if self._session is None:
            return
        self.last_pid = self._session.worker_pid or self.last_pid
        try:
            self._session.__exit__(None, None, None)
        except Exception:
            pass  # the worker may already be gone
        self._session = None

    def _release(self) -> None:
        if self.release_when_idle and self.status != "paused":
            self.close()

    @property
    def worker_pid(self) -> int | None:
        return self._session.worker_pid if self._session else None

    @property
    def running(self) -> bool:
        return self.status == "paused"

    # ---- running ----------------------------------------------------------------------------

    def start(self, code: str, step: bool, os_handler=None) -> None:
        """Start `code`. With `step`, stop at every hand-off; otherwise only where a person must approve.

        `os_handler` answers the code's OS calls (files, environment variables). Without one, the
        host refuses them all, which is what Monty does by default.
        """
        self.code, self.step, self.os_handler = code, step, os_handler
        self.events, self.result, self.error, self.pause = [], None, None, None
        self.host_calls = 0
        if self._session is None:
            self._session = self._open()  # restores the session from its last dump
        self.runs += 1
        self._started = time.perf_counter()
        self._log("start", f"Monty worker {self.worker_pid} starts running your code",
                  "No host code runs until the sandbox asks for something.")
        self._guard(lambda: self._session.feed_start(
            code, external_lookup=self.functions, print_callback=self._print))

    def resume(self, approved: bool = True) -> None:
        """Answer the current pause the way the host would, then keep going."""
        snap, pause = self.snap, self.pause
        self._guard(lambda: self._answer(snap, pause, approved))

    def run_to_end(self) -> None:
        self.step = False
        if self.pause and self.pause.kind != "approval":
            self.resume()

    def move_to_new_worker(self) -> tuple[int | None, int | None, int]:
        """Dump the paused program to bytes, kill its worker, and restore it in a fresh one."""
        old_pid = self.worker_pid
        blob = self.snap.dump()
        self.close()
        self._session = self._checkout()
        self.snap = self._session.load_snapshot(blob, print_callback=self._print, external_lookup=self.functions)
        self.moves += 1
        new_pid = self.worker_pid
        self._log("moved", f"Snapshot moved from worker {old_pid} to worker {new_pid}",
                  f"The paused program ({len(blob):,} bytes) was dumped, its process shut down, and a new "
                  "process restored it. It resumes at the same line with the same variables.", self.pause.line)
        return old_pid, new_pid, len(blob)

    def stop(self) -> None:
        """Abandon a paused run. The session goes back to its state before the run."""
        self._reopen()
        self.snap, self.pause, self.status = None, None, "idle"
        self._log("error", "Run stopped", "The session was restored to before this run.")
        self._release()

    # ---- internals --------------------------------------------------------------------------

    def _call_host(self, pause: Pause) -> dict:
        self.host_calls += 1
        if self.max_host_calls is not None and self.host_calls > self.max_host_calls:
            self._log("error", f"Host call budget used up: {pause.snippet}",
                      f"This run may make {self.max_host_calls} host calls, so the call raises RuntimeError.",
                      pause.line)
            return {"exception": RuntimeError(f"host call budget exceeded ({self.max_host_calls} per run)")}
        started = time.perf_counter()
        try:
            value = self.functions[pause.name](*pause.args, **pause.kwargs)
            result, detail = {"return_value": value}, f"Resumed Monty with {describe(value)}."
        except Exception as e:
            result, detail = {"exception": e}, f"Raised {type(e).__name__}: {e} inside the code."
        ms = (time.perf_counter() - started) * 1000
        who = "You approved it and your app ran" if pause.kind == "approval" else "Your app ran"
        self._log("call", f"{who} {pause.snippet}", detail, pause.line, ms)
        return result

    def _answer(self, snap, pause: Pause, approved: bool = True):
        """Resume `snap` the way the host answers `pause`. Returns the next snapshot."""
        self.pause = None
        if pause.kind == "import":
            self._log("os", f"No module named {pause.args[0]!r}",
                      "Monty doesn't include this module and the host has none to offer, so the import "
                      "raises ModuleNotFoundError. There is no socket or subprocess module to escape with.",
                      pause.line)
            return snap.resume_not_handled()
        if pause.kind == "os":
            return self._answer_os(snap, pause)
        if pause.kind == "approval" and not approved:
            self._log("approval", f"You denied {pause.name}()",
                      "Resumed by raising PermissionError inside the code.", pause.line)
            return snap.resume({"exception": PermissionError(f"The user denied {pause.name}().")})
        return snap.resume(self._call_host(pause))

    def _answer_os(self, snap, pause: Pause):
        if self.os_handler is None:
            self._log("os", f"Host refused {pause.snippet}",
                      "OS access is off unless the host provides it, so the code sees an exception.", pause.line)
            return snap.resume_not_handled()
        started = time.perf_counter()
        try:
            value = self.os_handler(name=pause.name, args=pause.args, kwargs=pause.kwargs, is_async=False)
        except Exception as e:
            self._log("os", f"Virtual filesystem raised {type(e).__name__} for {pause.snippet}", str(e),
                      pause.line, (time.perf_counter() - started) * 1000)
            return snap.resume({"exception": e})
        if value is NOT_HANDLED:
            self._log("os", f"Virtual filesystem doesn't handle {pause.snippet}",
                      "So Monty raises its default error inside the code.", pause.line)
            return snap.resume_not_handled()
        self._log("call", f"Virtual filesystem answered {pause.snippet}",
                  f"Resumed Monty with {describe(value)}.",
                  pause.line, (time.perf_counter() - started) * 1000)
        return snap.resume({"return_value": value})

    def _guard(self, step) -> None:
        """Run one Monty step, then advance to the next pause (or the end), handling every error."""
        crashed = False
        try:
            self.snap = step()
            self._advance()
        except MontyTypingError as e:
            self._fail("Type check failed, so nothing ran", e.display(), type_errors(e.display()))
        except MontySyntaxError as e:
            self._fail("Syntax error", e.display())
        except MontyRuntimeError as e:
            exc = e.exception()
            if hit_limit(e):
                crashed = True
                self._fail(f"Stopped by a resource limit: {type(exc).__name__}", e.display(),
                           "The host is safe. The session was restored to before this run.")
            else:
                self._fail(f"The code raised {type(exc).__name__}", e.display())
        except MontyCrashedError as e:
            crashed = True
            self._fail("The worker was killed" + (" (timed out)" if e.timed_out else ""), str(e),
                       "The pool replaced the process. The session was restored to before this run.")
        except MontyError as e:
            self._fail("Monty error", str(e))
        if crashed:
            self._reopen()
        elif self.status == "error":
            # A run that raised can still have bound names before it failed, like a notebook cell.
            self._remember_names()
            self.last_dump = self._session.dump()
        if self.status in ("done", "error"):
            self.snap = None
            self._refresh_variables()
            self._release()

    def _advance(self) -> None:
        snap = self.snap
        while True:
            if isinstance(snap, MontyComplete):
                self.result = snap.output
                self.status = "done"
                self._remember_names()
                self.last_dump = self._session.dump()
                self._log("done", "Finished", f"Result: {describe(self.result)}",
                          ms=(time.perf_counter() - self._started) * 1000)
                return
            if isinstance(snap, NameLookupSnapshot):
                snap = self.snap = snap.resume_auto()  # e.g. reading a host value by name
                continue
            if not isinstance(snap, FunctionSnapshot):
                raise MontyError("async code isn't supported in the playground")

            name = str(snap.function_name)
            line = source_line(self.code, snap.position)
            snippet = self._snippet(snap) or fmt_call(name, snap.args, snap.kwargs)
            if snap.is_os_function:
                kind = "import" if name == "import" else "os"
            elif name in self.needs_approval:
                kind = "approval"
            elif name in self.functions:
                kind = "call"
            else:
                snap = self.snap = snap.resume({"exception": NameError(f"name {name!r} is not defined")})
                continue
            self.pause = Pause(kind, name, snap.args, snap.kwargs, line, snippet)
            self.status = "paused"
            if kind == "approval" or self.step:
                return
            snap = self.snap = self._answer(snap, self.pause)  # run mode: answer straight away

    def _snippet(self, snap) -> str | None:
        pos = snap.position
        if not pos.filename.startswith("<python-input") or pos.end <= pos.start:
            return None
        text = self.code.encode()[pos.start:pos.end].decode(errors="replace")
        text = " ".join(text.split())
        return text if len(text) <= 90 else text[:90] + "…"

    def _fail(self, title: str, detail: str, note: str = "") -> None:
        self.status, self.pause = "error", None
        self.error = detail
        self._log("error", title, note or detail.strip().splitlines()[-1])

    def _print(self, stream: str, text: str) -> None:
        if self.events and self.events[-1].kind == "print":
            self.events[-1].detail += text
        else:
            self._log("print", "Printed", text)

    def _log(self, kind, title, detail="", line=None, ms=None) -> None:
        self.events.append(Event(kind, title, detail, line, ms))

    def _remember_names(self) -> None:
        assigned = assigned_names(self.code)
        self.names |= assigned
        self.slow_names -= assigned  # reassigned, so worth trying to show again

    def _refresh_variables(self) -> None:
        self.vars = read_variables(self)

    @property
    def dump_size(self) -> int:
        return len(self.last_dump or b"")
