"""The playground engine, run against every example and the main edge cases."""

import time

import pytest

from lab import hn
from lab.sandbox.stateful import SLOW_REPR
from lab.sandbox.stepper import Stepper
from lab.ui.examples import EXAMPLES, new_virtual_fs
from tests.conftest import fake_functions

LIMITS = {"max_feed_duration_secs": 0.5, "max_memory": 50_000_000, "max_recursion_depth": 200}
EXAMPLE = {e.label: e for e in EXAMPLES}


def make(pool, channel, type_check=False) -> Stepper:
    return Stepper(pool, fake_functions(channel), hn.NEEDS_APPROVAL, LIMITS,
                   type_check=type_check, type_stubs=hn.TYPE_STUBS if type_check else None)


def step_all(st: Stepper, approve: bool = True, limit: int = 50) -> None:
    for _ in range(limit):
        if st.status != "paused":
            return
        st.resume(approved=approve)
    raise AssertionError("still paused after many steps")


def kinds(st: Stepper) -> list[str]:
    return [e.kind for e in st.events]


def test_hello(pool, channel):
    st = make(pool, channel)
    st.start(EXAMPLE["Hello, sandbox"].code, step=True)
    assert st.status == "done"
    assert st.result == {"python": 6, "rust": 4, "typescript": 10}
    assert {v["name"] for v in st.vars} >= {"langs", "lang", "i"}


def test_pause_and_resume_stops_at_each_host_call(pool, channel):
    st = make(pool, channel)
    st.start(EXAMPLE["Pause & resume"].code, step=True)
    assert st.status == "paused" and st.pause.name == "top_stories" and st.pause.line == 1
    assert st.pause.snippet == "top_stories(limit=3)"
    st.resume()
    assert st.pause.name == "get_user" and st.pause.line == 5
    st.resume()
    assert st.status == "done"
    assert st.result == "Top story by user1 (1,234 karma)"


def test_run_mode_answers_many_calls_without_recursing(pool, channel):
    st = make(pool, channel)
    st.start("t = 0\nfor i in range(1500):\n    t += get_user('pg')['karma']\nt", step=False)
    assert st.status == "done" and st.result == 1500 * 1234


@pytest.mark.parametrize("approve", [True, False])
def test_human_approval(pool, channel, approve):
    st = make(pool, channel)
    st.start(EXAMPLE["Human approval"].code, step=False)  # run mode still stops for approval
    assert st.pause.kind == "approval" and st.pause.name == "post_digest"
    st.resume(approved=approve)
    assert st.status == "done"
    if approve:
        assert st.result == "posted ✅" and len(channel) == 1
    else:
        assert st.result.startswith("not posted: The user denied") and channel == []


def test_escape_attempts_are_all_refused(pool, channel):
    st = make(pool, channel)
    st.start(EXAMPLE["Escape attempts"].code, step=True)
    pauses = []
    while st.status == "paused":
        pauses.append((st.pause.kind, st.pause.name))
        st.resume()
    assert pauses == [("os", "open"), ("os", "os.environ"), ("import", "import"), ("import", "import")]
    assert st.status == "done"
    assert set(st.result) == {"read /etc/passwd", "read a secret env var", "open a socket", "run a shell command"}
    assert "ModuleNotFoundError" in st.result["open a socket"]


def test_virtual_filesystem(pool, channel):
    st = make(pool, channel)
    vfs = new_virtual_fs()
    st.start(EXAMPLE["Virtual files & env"].code, step=False, os_handler=vfs)
    assert st.status == "done", st.error
    assert st.result["notes"][0] == "ship the Monty demo"
    assert st.result["mode"] == "demo" and st.result["secret"] is None
    assert st.result["/etc/passwd"].startswith("not visible")
    assert st.result["files"] == ["/data/notes.txt", "/data/todo.txt"]
    assert any(str(f.path) == "/data/todo.txt" for f in vfs.files)  # the write landed in host memory


@pytest.mark.parametrize("code, error", [
    ("n = 0\nwhile True:\n    n += 1", "TimeoutError"),
    ("big = []\nwhile True:\n    big.append('x' * 1_000_000)", "MemoryError"),
])
def test_limits_restore_the_session(pool, channel, code, error):
    st = make(pool, channel)
    st.start("keep = 42", step=False)
    st.start(code, step=False)
    assert st.status == "error" and error in st.error
    st.start("keep", step=False)  # the session still works, from the state before the bad run
    assert st.status == "done" and st.result == 42


def test_recursion_limit(pool, channel):
    st = make(pool, channel)
    st.start("def dive(d):\n    return dive(d + 1)\ndive(0)", step=False)
    assert st.status == "error" and "RecursionError" in st.error


def test_type_check_rejects_before_running(pool, channel):
    st = make(pool, channel, type_check=True)
    st.start(EXAMPLE["Type checking"].code, step=True)
    assert st.status == "error"
    summary = st.events[-1].detail
    assert "line 1:" in summary and "line 3:" in summary and "titel" in summary
    assert channel == [] and not any(e.kind == "call" for e in st.events)  # nothing ran


def test_snapshot_moves_to_a_new_worker(pool, channel):
    st = make(pool, channel)
    st.start(EXAMPLE["Snapshot & restore"].code, step=True)
    st.resume()  # top_stories
    old_pid, new_pid, size = st.move_to_new_worker()
    assert old_pid != new_pid and size > 0
    step_all(st)
    assert st.status == "done" and st.result == "Read 3 stories"
    assert "moved" in kinds(st)


def test_notebook_state_carries_over(pool, channel):
    st = make(pool, channel)
    st.start(EXAMPLE["Pause & resume"].code, step=False)
    st.start(EXAMPLE["Notebook state"].code, step=False)
    assert st.status == "done", st.error
    assert st.result == "Most discussed: Story 3 (9 comments)"


def test_stop_restores_state_before_the_run(pool, channel):
    st = make(pool, channel)
    st.start("x = 1", step=False)
    st.start("x = 2\ntop_stories(1)", step=True)
    st.stop()
    st.start("x", step=False)
    assert st.result == 1


def test_slow_repr_is_not_retried_every_run(pool, channel):
    st = make(pool, channel)
    st.start("class Slow:\n    def __repr__(self):\n        while True:\n            pass\np = Slow()", step=False)
    assert {"name": "p", "type": "?", "value": SLOW_REPR} in st.vars
    started = time.perf_counter()
    st.start("1 + 1", step=False)
    assert st.result == 2 and time.perf_counter() - started < 0.4  # didn't pay the 0.5 s limit again


def test_host_call_budget(pool, channel):
    st = Stepper(pool, fake_functions(channel), hn.NEEDS_APPROVAL, LIMITS, max_host_calls=5)
    st.start("n = 0\nfor i in range(10):\n    get_user('pg')\n    n += 1", step=False)
    assert st.status == "error" and "host call budget exceeded" in st.error
    assert {"name": "n", "type": "int", "value": "5"} in st.vars


def test_release_when_idle_keeps_state_as_bytes(pool, channel):
    st = Stepper(pool, fake_functions(channel), hn.NEEDS_APPROVAL, LIMITS, release_when_idle=True)
    assert st.worker_pid is None  # nothing held before the first run
    st.start("x = 41", step=False)
    assert st.worker_pid is None and st.last_pid and st.dump_size > 0
    first = st.last_pid
    st.start("top_stories(1)\nx + 1", step=True)
    assert st.status == "paused" and st.worker_pid  # held while paused
    st.resume()
    assert st.result == 42 and st.worker_pid is None and st.last_pid != first


def test_public_mode_detection(monkeypatch):
    import importlib

    from lab import config

    monkeypatch.setenv("MONTY_LAB_PUBLIC", "1")
    assert importlib.reload(config).PUBLIC and config.RUNS_PER_MINUTE
    monkeypatch.setenv("MONTY_LAB_PUBLIC", "0")
    assert not importlib.reload(config).PUBLIC and config.MAX_HOST_CALLS_PER_RUN is None
    monkeypatch.delenv("MONTY_LAB_PUBLIC")
    importlib.reload(config)
