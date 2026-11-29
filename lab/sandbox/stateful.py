import ast
import threading
import time
from dataclasses import dataclass, field

from pydantic_monty import (
    CollectStreams,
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

from lab.sandbox.basic import LIMITS

# max_feed_duration_secs restarts at every run, so one long-lived session can use it directly.
RUN_TIMEOUT_SECS = LIMITS["max_feed_duration_secs"]
# max_suspensions counts every host call over the session's whole life (default 1000), and this
# session lives for a whole conversation. MAX_HOST_CALLS below is the real per-run budget.
SESSION_LIMITS = {**LIMITS, "max_suspensions": 1_000_000}
MAX_REPR = 200
# Host-call time doesn't count toward RUN_TIMEOUT_SECS, so cap host calls separately.
MAX_HOST_CALLS = 200
MAX_HOST_SECS = 60
# Each open conversation keeps one worker checked out, and the pool has at most one worker per CPU.
# Without a timeout, the conversation after that would wait forever for a free worker.
CHECKOUT_TIMEOUT_SECS = 10
SLOW_REPR = "(not shown: repr() hit a sandbox limit)"


def new_pool() -> Monty:
    # request_timeout is a backstop: the sandbox raises TimeoutError itself before this kills the worker.
    return Monty(request_timeout=RUN_TIMEOUT_SECS + 5, checkout_timeout=CHECKOUT_TIMEOUT_SECS)


def hit_limit(e: MontyError) -> bool:
    """True when the run was stopped by a time or memory limit (or the worker died).

    After that, Monty makes no promises about the session's heap: a MemoryError leaves the big list
    in place, so every later run fails too. Go back to the last good dump instead of reusing it.
    """
    if isinstance(e, MontyCrashedError):
        return True
    return isinstance(e, MontyRuntimeError) and isinstance(e.exception(), (TimeoutError, MemoryError))


def read_variables(owner) -> list[dict]:
    """Name, type and repr of each of `owner.names`, read from `owner._session`.

    Reading a variable runs its `__repr__` inside the sandbox, which can itself hit a limit. Such a
    name goes into `owner.slow_names`, so it isn't retried (and paid for) on every later run until
    the code assigns it again, and the session is reopened from the last good dump.
    """
    found = []
    for name in sorted(owner.names):
        if name in owner.slow_names:
            found.append({"name": name, "type": "?", "value": SLOW_REPR})
            continue
        try:
            type_name, value = owner._session.feed_run(
                f"(type({name}).__name__, repr({name}))", skip_type_check=True)
        except MontyError as e:
            if hit_limit(e):
                owner.slow_names.add(name)
                owner._reopen()
                found.append({"name": name, "type": "?", "value": SLOW_REPR})
            continue  # otherwise: deleted, or never bound because the run failed early
        if len(value) > MAX_REPR:
            value = value[:MAX_REPR] + "…"
        found.append({"name": name, "type": type_name, "value": value})
    return found


def source_line(code: str, position) -> int | None:
    """1-based line of a snapshot's position in `code` (positions are UTF-8 byte offsets)."""
    if position is None or not position.filename.startswith("<python-input"):
        return None
    return code.encode()[: position.start].count(b"\n") + 1


class _AssignedNames(ast.NodeVisitor):
    """Collect top-level names a snippet binds, without descending into new scopes."""

    def __init__(self):
        self.names: set[str] = set()

    def visit_Name(self, node):
        if isinstance(node.ctx, ast.Store):
            self.names.add(node.id)

    def visit_FunctionDef(self, node):
        self.names.add(node.name)

    visit_AsyncFunctionDef = visit_FunctionDef
    visit_ClassDef = visit_FunctionDef

    def visit_Import(self, node):
        for alias in node.names:
            self.names.add(alias.asname or alias.name.split(".")[0])

    visit_ImportFrom = visit_Import

    def _skip(self, node):
        pass

    visit_Lambda = visit_ListComp = visit_SetComp = visit_DictComp = visit_GeneratorExp = _skip


def assigned_names(code: str) -> set[str]:
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return set()
    visitor = _AssignedNames()
    visitor.visit(tree)
    return visitor.names


@dataclass
class HostCall:
    name: str
    args: tuple
    kwargs: dict
    ms: float
    requests: int = 0
    error: str | None = None
    approved: bool | None = None  # None: didn't need approval
    returned: str | None = None  # short description of what Monty was resumed with
    line: int | None = None  # line of the agent's code that made the call


def describe(value) -> str:
    if isinstance(value, (list, tuple)):
        return f"a {type(value).__name__} of {len(value)}"
    if isinstance(value, dict):
        return f"a dict with {len(value)} keys"
    text = repr(value)
    return text if len(text) <= 40 else text[:40] + "…"


@dataclass
class PendingApproval:
    """A run paused at a call that needs the user's OK. The Monty session is suspended until resolved."""

    name: str
    args: tuple
    kwargs: dict
    code: str
    snapshot: FunctionSnapshot
    out: CollectStreams
    calls: list[HostCall]
    line: int | None = None
    started: float = field(default_factory=time.perf_counter)


class StatefulSandbox:
    """One long-lived Monty session, like a notebook: variables persist across runs.

    Sandboxed code can call `functions` (host Python functions). Calls named in `needs_approval`
    pause the run until `resolve()` is called with the user's decision.
    """

    def __init__(self, pool: Monty, functions: dict | None = None, needs_approval: set[str] | None = None,
                 count_requests=None, type_stubs: str | None = None):
        self.pool = pool
        # With stubs, Monty type-checks each run before executing it, so a wrong call to a host
        # function comes back as an error the agent can fix, instead of failing halfway through.
        self.type_stubs = type_stubs
        self.slow_names: set[str] = set()
        self.functions = functions or {}
        self.needs_approval = needs_approval or set()
        self.count_requests = count_requests or (lambda: 0)
        self.names: set[str] = set()
        self.last_dump: bytes | None = None
        self.restores = 0
        self.pending: PendingApproval | None = None
        self.last_calls: list[HostCall] = []
        self._vars: list[dict] = []
        self._lock = threading.Lock()  # Strands may run tool calls concurrently
        self._session = self._open()

    def _open(self):
        session = self.pool.checkout(limits=SESSION_LIMITS, type_check=self.type_stubs is not None,
                                     type_check_stubs=self.type_stubs)
        session.__enter__()
        if self.last_dump:
            session.load_session(self.last_dump)
        return session

    def run(self, code: str) -> str:
        with self._lock:
            if self.pending:
                return (
                    "stdout:\n\nerror: the sandbox is paused, waiting for the user to approve "
                    f"{self.pending.name}(). Wait for their decision before running more code."
                )
            out = CollectStreams()
            calls: list[HostCall] = []
            self.last_calls = calls
            return self._execute(
                lambda: self._session.feed_start(code, external_lookup=self.functions, print_callback=out),
                code, out, calls, time.perf_counter(),
            )

    def resolve(self, approved: bool) -> str:
        """Answer the paused call with the user's decision and finish the run. Returns its output."""
        with self._lock:
            p = self.pending
            if p is None:
                raise RuntimeError("nothing is waiting for approval")
            self.pending = None
            self.last_calls = p.calls
            started = time.perf_counter()
            if approved:
                result = self._call_host(p.name, p.args, p.kwargs, p.calls, approved=True, line=p.line)
            else:
                p.calls.append(HostCall(p.name, p.args, p.kwargs, 0.0, approved=False, line=p.line))
                result = {"exception": PermissionError(f"The user denied {p.name}().")}
            return self._execute(lambda: p.snapshot.resume(result), p.code, p.out, p.calls, started)

    def _call_host(self, name, args, kwargs, calls, approved=None, line=None) -> dict:
        started = time.perf_counter()
        self.count_requests()  # reset this thread's HTTP counter
        try:
            value = self.functions[name](*args, **kwargs)
            result, error, returned = {"return_value": value}, None, describe(value)
        except Exception as e:
            # Host errors surface inside the sandbox as ordinary Python exceptions.
            result, error, returned = {"exception": e}, f"{type(e).__name__}: {e}", None
        calls.append(HostCall(name, args, kwargs, (time.perf_counter() - started) * 1000,
                              self.count_requests(), error, approved, returned, line))
        return result

    def _drive(self, snap, code, out, calls, started):
        """Answer host calls until the run completes or pauses. Returns the final value, or None if paused."""
        while not isinstance(snap, MontyComplete):
            if isinstance(snap, NameLookupSnapshot):
                snap = snap.resume_auto()
                continue
            if not isinstance(snap, FunctionSnapshot):
                raise MontyError("async code isn't supported here")
            name = snap.function_name
            line = source_line(code, snap.position)
            if snap.is_os_function:
                snap = snap.resume_not_handled()  # filesystem, env, etc.: Monty's default denial
            elif name not in self.functions:
                snap = snap.resume({"exception": NameError(f"name {name!r} is not defined")})
            elif len(calls) >= MAX_HOST_CALLS or time.perf_counter() - started > MAX_HOST_SECS:
                snap = snap.resume({"exception": RuntimeError(
                    f"host call budget exceeded ({MAX_HOST_CALLS} calls or {MAX_HOST_SECS}s per run)")})
            elif name in self.needs_approval:
                self.pending = PendingApproval(name, snap.args, snap.kwargs, code, snap, out, calls, line)
                return None
            else:
                snap = snap.resume(self._call_host(name, snap.args, snap.kwargs, calls, line=line))
        return snap.output

    def _execute(self, start, code, out, calls, started) -> str:
        crashed = False
        try:
            result = self._drive(start(), code, out, calls, started)
            if self.pending:
                p = self.pending
                args = ", ".join([repr(a) for a in p.args] + [f"{k}={v!r}" for k, v in p.kwargs.items()])
                status = (
                    f"paused: the code called {p.name}({args[:300]}), which needs the user's approval. "
                    "It is shown to them in the UI now. Tell them briefly what you're asking to do, "
                    "and don't run more code until they decide."
                )
            else:
                status = f"result: {result!r}"
        except MontyTypingError as e:
            status = f"error: the type check failed, so none of this code ran:\n{e.display()}"
        except MontyRuntimeError as e:
            status = f"error:\n{e.display()}"
            if hit_limit(e):
                crashed = True
                status += "\nThe sandbox hit a resource limit, so variables were restored to before this run."
        except MontySyntaxError as e:
            status = f"error:\n{e.display()}"
        except MontyCrashedError as e:
            crashed = True
            reason = f"timed out after {RUN_TIMEOUT_SECS}s" if e.timed_out else "crashed"
            status = f"error: the run {reason}; the sandbox was restarted and variables restored to before this run"
        except MontyError as e:
            status = f"error: {e}"
        if crashed:
            self.pending = None
            self.close()
            self._restore()
        elif not self.pending:
            # A failed run can still bind names before it raises, so track them either way.
            assigned = assigned_names(code)
            self.names |= assigned
            self.slow_names -= assigned
            self.last_dump = self._session.dump()
            self._vars = read_variables(self)
        stdout = "".join(text for _, text in out.output)
        return f"stdout:\n{stdout}\n{status}"

    def _restore(self) -> None:
        self._session = self._open()
        self.restores += 1
        self._vars = read_variables(self)

    def _reopen(self) -> None:
        self.close()
        self._session = self._open()

    def variables(self) -> list[dict]:
        """Name, type and repr of every tracked variable, as of the last finished run."""
        return self._vars

    def state_size(self) -> int:
        return len(self.last_dump or b"")

    def close(self) -> None:
        try:
            self._session.__exit__(None, None, None)
        except Exception:
            pass  # worker may already be gone
