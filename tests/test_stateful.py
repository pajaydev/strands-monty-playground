"""The agent's sandbox: host calls, approval, limits, type checking."""

import time

from pydantic_monty import Monty

from lab import hn
from lab.sandbox import stateful
from lab.sandbox.stateful import SLOW_REPR, StatefulSandbox
from tests.conftest import fake_functions


def make(pool, channel, **kw) -> StatefulSandbox:
    return StatefulSandbox(pool, functions=fake_functions(channel), needs_approval=hn.NEEDS_APPROVAL, **kw)


def test_host_calls_are_logged_with_their_line(pool, channel):
    sb = make(pool, channel)
    out = sb.run("s = top_stories(limit=2)\nu = get_user(s[0]['by'])\nu['karma']")
    assert out.endswith("result: 1234")
    assert [(h.name, h.line) for h in sb.last_calls] == [("top_stories", 1), ("get_user", 2)]


def test_variables_persist_like_a_notebook(pool, channel):
    sb = make(pool, channel)
    sb.run("x = 21")
    assert sb.run("x * 2").endswith("result: 42")
    assert {"name": "x", "type": "int", "value": "21"} in sb.variables()


def test_approval_pauses_then_resumes(pool, channel):
    sb = make(pool, channel)
    out = sb.run("post_digest('T', 'body')\n'done'")
    assert "paused:" in out and sb.pending.name == "post_digest" and sb.pending.line == 1
    assert "sandbox is paused" in sb.run("1")  # no new code while waiting
    assert sb.resolve(True).endswith("result: 'done'") and len(channel) == 1


def test_denied_approval_raises_permission_error(pool, channel):
    sb = make(pool, channel)
    sb.run("post_digest('T', 'body')")
    assert "PermissionError" in sb.resolve(False) and channel == []


def test_memory_error_restores_last_good_state(pool, channel):
    sb = make(pool, channel)
    sb.run("keep = 'me'")
    out = sb.run("big = []\nwhile True:\n    big.append('x' * 1_000_000)")
    assert "MemoryError" in out and "restored" in out
    assert sb.run("keep").endswith("result: 'me'") and sb.restores == 1


def test_type_errors_come_back_before_anything_runs(pool, channel):
    sb = make(pool, channel, type_stubs=hn.TYPE_STUBS)
    out = sb.run("post_digest(title=1, body=2)")
    assert "type check failed" in out and channel == [] and sb.pending is None
    assert sb.run("len(top_stories(limit=3))").endswith("result: 3")


def test_host_call_budget(pool, channel):
    sb = make(pool, channel)
    out = sb.run(f"for i in range({stateful.MAX_HOST_CALLS + 5}):\n    get_user('pg')")
    assert "host call budget exceeded" in out


def test_slow_repr_does_not_slow_later_runs(channel, monkeypatch):
    monkeypatch.setitem(stateful.SESSION_LIMITS, "max_feed_duration_secs", 0.3)
    with Monty(request_timeout=10, checkout_timeout=10) as pool:
        sb = make(pool, channel)
        sb.run("class Slow:\n    def __repr__(self):\n        while True:\n            pass\np = Slow()")
        assert {"name": "p", "type": "?", "value": SLOW_REPR} in sb.variables()
        started = time.perf_counter()
        assert sb.run("1 + 1").endswith("result: 2")
        assert time.perf_counter() - started < 0.25
        sb.run("p = 5")  # reassigned, so it's shown again
        assert {"name": "p", "type": "int", "value": "5"} in sb.variables()
        sb.close()
