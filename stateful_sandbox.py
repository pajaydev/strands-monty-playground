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
    NameLookupSnapshot,
)

from sandbox import LIMITS

# Monty's max_duration_secs counts total time over a session's whole life (dumps carry it too),
# so a long-lived session uses the pool's per-call request_timeout instead.
RUN_TIMEOUT_SECS = LIMITS["max_duration_secs"]
SESSION_LIMITS = {k: v for k, v in LIMITS.items() if k != "max_duration_secs"}
MAX_REPR = 200
# Host-call time doesn't count toward RUN_TIMEOUT_SECS, so cap host calls separately.
MAX_HOST_CALLS = 200
MAX_HOST_SECS = 60


def new_pool() -> Monty:
    return Monty(request_timeout=RUN_TIMEOUT_SECS)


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
    started: float = field(default_factory=time.perf_counter)


class StatefulSandbox:
    """One long-lived Monty session, like a notebook: variables persist across runs.

    Sandboxed code can call `functions` (host Python functions). Calls named in `needs_approval`
    pause the run until `resolve()` is called with the user's decision.
    """

    def __init__(self, pool: Monty, functions: dict | None = None, needs_approval: set[str] | None = None,
                 count_requests=None):
        self.pool = pool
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
        session = self.pool.checkout(limits=SESSION_LIMITS)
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
                result = self._call_host(p.name, p.args, p.kwargs, p.calls, approved=True)
            else:
                p.calls.append(HostCall(p.name, p.args, p.kwargs, 0.0, approved=False))
                result = {"exception": PermissionError(f"The user denied {p.name}().")}
            return self._execute(lambda: p.snapshot.resume(result), p.code, p.out, p.calls, started)

    def _call_host(self, name, args, kwargs, calls, approved=None) -> dict:
        started = time.perf_counter()
        self.count_requests()  # reset this thread's HTTP counter
        try:
            value = self.functions[name](*args, **kwargs)
            result, error, returned = {"return_value": value}, None, describe(value)
        except Exception as e:
            # Host errors surface inside the sandbox as ordinary Python exceptions.
            result, error, returned = {"exception": e}, f"{type(e).__name__}: {e}", None
        calls.append(HostCall(name, args, kwargs, (time.perf_counter() - started) * 1000,
                              self.count_requests(), error, approved, returned))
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
            if snap.is_os_function:
                snap = snap.resume_not_handled()  # filesystem, env, etc.: Monty's default denial
            elif name not in self.functions:
                snap = snap.resume({"exception": NameError(f"name {name!r} is not defined")})
            elif len(calls) >= MAX_HOST_CALLS or time.perf_counter() - started > MAX_HOST_SECS:
                snap = snap.resume({"exception": RuntimeError(
                    f"host call budget exceeded ({MAX_HOST_CALLS} calls or {MAX_HOST_SECS}s per run)")})
            elif name in self.needs_approval:
                self.pending = PendingApproval(name, snap.args, snap.kwargs, code, snap, out, calls)
                return None
            else:
                snap = snap.resume(self._call_host(name, snap.args, snap.kwargs, calls))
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
        except (MontySyntaxError, MontyRuntimeError) as e:
            status = f"error:\n{e.display()}"
        except MontyCrashedError as e:
            crashed = True
            reason = f"timed out after {RUN_TIMEOUT_SECS}s" if e.timed_out else "crashed"
            status = f"error: the run {reason}; the sandbox was restarted and variables restored to before this run"
        except MontyError as e:
            status = f"error: {e}"
        if crashed:
            self.pending = None
            self._restore()
        elif not self.pending:
            # A failed run can still bind names before it raises, so track them either way.
            self.names |= assigned_names(code)
            self.last_dump = self._session.dump()
            self._vars = self._read_variables()
        stdout = "".join(text for _, text in out.output)
        return f"stdout:\n{stdout}\n{status}"

    def _restore(self) -> None:
        self._session = self._open()
        self.restores += 1
        self._vars = self._read_variables()

    def variables(self) -> list[dict]:
        """Name, type and repr of every tracked variable, as of the last finished run."""
        return self._vars

    def _read_variables(self) -> list[dict]:
        found = []
        for name in sorted(self.names):
            try:
                type_name, value = self._session.feed_run(f"(type({name}).__name__, repr({name}))")
            except MontyCrashedError:
                self._session = self._open()  # e.g. repr of a huge object timed out
                break
            except MontyError:
                continue  # deleted, or never bound because the run failed early
            if len(value) > MAX_REPR:
                value = value[:MAX_REPR] + "…"
            found.append({"name": name, "type": type_name, "value": value})
        return found

    def state_size(self) -> int:
        return len(self.last_dump or b"")

    def close(self) -> None:
        try:
            self._session.__exit__(None, None, None)
        except Exception:
            pass  # worker may already be gone
