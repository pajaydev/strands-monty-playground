"""Monty playground: write Python, step through every pause, and see what the host does at each one."""

import html
import re
import time
from collections import deque
from pathlib import Path

import streamlit as st
from pydantic_monty import MemoryFile

from lab import config, hn
from lab.sandbox.stepper import Stepper
from lab.ui.examples import EXAMPLES, new_virtual_fs
from lab.ui.theme import code_view, hero, inject_css, playground_pool

DEFAULT_LIMITS = {"max_feed_duration_secs": 1.0, "max_memory": 50_000_000, "max_recursion_depth": 200}
EXAMPLE_BY_LABEL = {f"{e.icon} {e.label}": e for e in EXAMPLES}
FIRST = next(iter(EXAMPLE_BY_LABEL))
# The host loop on its own, shown in the sidebar. Skips the module docstring.
BASICS = (Path(__file__).parents[2] / "examples" / "monty_basics.py").read_text().split('"""', 2)[-1].strip()
POOL_BUSY = ("Every Monty worker is in use by other sessions. Close a tab you don't need, or wait a "
             "moment, then reload.")

inject_css()



# ---- state -------------------------------------------------------------------------------------

def new_stepper(type_check: bool) -> None:
    old = st.session_state.pop("pg", None)
    if old:
        old.close()
    st.session_state.pg_channel = []
    st.session_state.pg_vfs = new_virtual_fs()
    try:
        st.session_state.pg = Stepper(
            playground_pool(),
            functions=hn.make_functions(st.session_state.pg_channel),
            needs_approval=hn.NEEDS_APPROVAL,
            limits=st.session_state.pg_limits,
            type_check=type_check,
            type_stubs=hn.TYPE_STUBS if type_check else None,
            max_host_calls=config.MAX_HOST_CALLS_PER_RUN,
            release_when_idle=True,
        )
    except TimeoutError:  # no free worker within the pool's checkout_timeout
        pass  # the page shows POOL_BUSY and tries again on the next rerun


# pg_src, pg_tc and pg_fs are the real values. The editor and toggle aren't drawn while a run is paused, and
# Streamlit forgets widgets it doesn't draw, so they're re-created from these with `value=`. Their keys
# carry pg_rev, which changes whenever the code is replaced, so a new example shows up in the editor.
if "pg_src" not in st.session_state:
    st.session_state.pg_limits = dict(DEFAULT_LIMITS)
    st.session_state.pg_example = FIRST
    st.session_state.pg_src = EXAMPLE_BY_LABEL[FIRST].code
    st.session_state.pg_tc = False
    st.session_state.pg_fs = False
    st.session_state.pg_rev = 0
if "pg" not in st.session_state:
    new_stepper(st.session_state.pg_tc)
if "pg" not in st.session_state:
    st.error(POOL_BUSY)
    st.stop()


def code_key() -> str:
    return f"pg_code_{st.session_state.pg_rev}"


def tc_key() -> str:
    return f"pg_tc_{st.session_state.pg_rev}"


def fs_key() -> str:
    return f"pg_fs_{st.session_state.pg_rev}"


def pick_example() -> None:
    label = st.session_state.pg_example or FIRST
    st.session_state.pg_example = label
    ex = EXAMPLE_BY_LABEL[label]
    pg = st.session_state.get("pg")
    if pg and pg.running:
        pg.stop()
    st.session_state.pg_src = ex.code
    st.session_state.pg_fs = ex.virtual_fs
    st.session_state.pg_rev += 1
    if ex.type_check != st.session_state.pg_tc:
        st.session_state.pg_tc = ex.type_check
        new_stepper(ex.type_check)


def edit_code() -> None:
    st.session_state.pg_src = st.session_state[code_key()]


def toggle_fs() -> None:
    st.session_state.pg_fs = st.session_state[fs_key()]


def toggle_type_check() -> None:
    st.session_state.pg_tc = st.session_state[tc_key()]
    new_stepper(st.session_state.pg_tc)  # a dump carries its type-check setting, so start fresh


def apply_limits() -> None:
    st.session_state.pg_limits = {
        "max_feed_duration_secs": st.session_state.lim_time,
        "max_memory": st.session_state.lim_mem * 1_000_000,
        "max_recursion_depth": st.session_state.lim_rec,
    }
    new_stepper(st.session_state.pg_tc)


def rate_limited() -> bool:
    """At most config.RUNS_PER_MINUTE runs per browser session, when hosted publicly."""
    if config.RUNS_PER_MINUTE is None:
        return False
    starts = st.session_state.setdefault("pg_starts", deque())
    now = time.monotonic()
    while starts and now - starts[0] > 60:
        starts.popleft()
    if len(starts) >= config.RUNS_PER_MINUTE:
        st.session_state.pg_notice = f"That's {config.RUNS_PER_MINUTE} runs in a minute. Take a breath and try again shortly."
        return True
    starts.append(now)
    return False


def run(step: bool) -> None:
    if rate_limited():
        return
    os_handler = st.session_state.pg_vfs if st.session_state.pg_fs else None
    st.session_state.pg.start(st.session_state.pg_src, step=step, os_handler=os_handler)


def resume(approved: bool = True) -> None:
    st.session_state.pg.resume(approved)


def run_to_end() -> None:
    st.session_state.pg.run_to_end()


def move() -> None:
    st.session_state.pg.move_to_new_worker()


def stop() -> None:
    st.session_state.pg.stop()


def reset() -> None:
    new_stepper(st.session_state.pg_tc)


pg: Stepper = st.session_state.pg


# ---- pieces --------------------------------------------------------------------------------------

def esc(text) -> str:
    return html.escape(str(text))


def md_inline(text: str) -> str:
    """Just enough markdown for the example blurbs: `code` and **bold**."""
    text = re.sub(r"`([^`]+)`", r"<code>\1</code>", esc(text))
    return re.sub(r"\*\*([^*]+)\*\*", r"<b>\1</b>", text)


def flow_html(pg: Stepper) -> str:
    """Three boxes (sandbox, your app, the outside world) with the active hand-off highlighted."""
    p = pg.pause
    pid = pg.worker_pid or (f"{pg.last_pid} (released)" if pg.last_pid else "starts on Run")
    sandbox = ("", "idle")
    host = ("", "waiting for a request")
    world = ("", "only your app can reach it")
    left = ("", "", "⇄")
    right = ("", "", "⇄")
    human = False
    if pg.status == "paused" and p:
        at = f"⏸ paused at line {p.line}" if p.line else "⏸ paused"
        sandbox = ("waiting", at)
        if p.kind == "import":
            host, left = ("bad", "no such module"), ("deny", f"imports<br>{esc(p.args[0])}", "→")
        elif p.kind == "os" and pg.os_handler is not None:
            host, left = ("active", "📁 virtual filesystem"), ("on", f"asks for<br>{esc(p.name)}", "→")
        elif p.kind == "os":
            host, left = ("bad", "🛡️ policy: deny"), ("deny", f"asks for<br>{esc(p.name)}", "→")
        elif p.kind == "approval":
            host, left = ("human", "🙋 asks you first"), ("on", f"calls<br>{esc(p.name)}()", "→")
            human = True
        else:
            host, left = ("active", f"will run {esc(p.name)}()"), ("on", f"calls<br>{esc(p.name)}()", "→")
            world, right = ("", "next: HTTP request"), ("on", "on Resume", "⇢")
    elif pg.status == "done":
        sandbox, left = ("ok", "✅ finished"), ("on", "result", "←")
        host = ("ok", f"got a {esc(type(pg.result).__name__)}")
    elif pg.status == "error":
        sandbox = ("bad", "stopped")
        host = ("", "unaffected")
    human_html = ('<div class="sub" style="margin-top:.35rem;color:#1D4ED8;font-weight:700">'
                  '🙋 You decide below</div>' if human else "")
    return f"""
    <div class="flow">
      <div class="node {sandbox[0]}"><div class="icon">🐍</div><div class="name">Monty sandbox</div>
        <div class="sub">worker process {pid}</div><div class="state">{sandbox[1]}</div></div>
      <div class="edge {left[0]}"><div>{left[2]}</div><div class="lbl">{left[1]}</div></div>
      <div class="node {host[0]}"><div class="icon">🖥️</div><div class="name">Your app (host)</div>
        <div class="sub">owns the functions & keys</div><div class="state">{host[1]}</div>{human_html}</div>
      <div class="edge {right[0]}"><div>{right[2]}</div><div class="lbl">{right[1]}</div></div>
      <div class="node {world[0]}"><div class="icon">🌐</div><div class="name">Hacker News API</div>
        <div class="sub">the outside world</div><div class="state">{world[1]}</div></div>
    </div>"""


MOVE_HELP = ("Snapshot the paused program to bytes, shut its worker process down, and restore it in a "
             "brand-new process. It carries on from the same line with the same variables.")

ICONS = {"start": "🚀", "call": "🖥️", "os": "🛡️", "approval": "🙋", "print": "🖨️", "moved": "💾",
         "done": "✅", "error": "❌"}


def trace_html(pg: Stepper) -> str:
    rows = []
    for e in pg.events:
        meta = []
        if e.line:
            meta.append(f'<span class="ln">L{e.line}</span>')
        if e.ms is not None:
            meta.append(f"{e.ms:.0f} ms" if e.ms >= 1 else f"{e.ms:.2f} ms")
        detail_cls = "d out" if e.kind == "print" else "d"
        title = esc(e.title)
        rows.append(f'<div class="ev {e.kind}"><div class="i">{ICONS.get(e.kind, "•")}</div>'
                    f'<div><div class="t">{title}</div><div class="{detail_cls}">{esc(e.detail.rstrip())}</div></div>'
                    f'<div class="m">{" · ".join(meta)}</div></div>')
    if pg.status == "paused" and pg.pause:
        p = pg.pause
        what = {"call": "Waiting for your app to run it", "os": "Waiting for the host's OS policy",
                "import": "Waiting for the host to find the module",
                "approval": "Waiting for your approval"}[p.kind]
        line = f'<span class="ln">L{p.line}</span>' if p.line else ""
        rows.append(f'<div class="ev pending"><div class="i">⏸️</div><div><div class="t">Paused at '
                    f'<code>{esc(p.snippet)}</code></div><div class="d">{what}. The sandbox uses no CPU '
                    f'while paused.</div></div><div class="m">{line}</div></div>')
    return f'<div class="trace">{"".join(rows)}</div>'


def pause_controls(pg: Stepper) -> None:
    p = pg.pause
    if p.kind == "approval":
        st.html(f'<div class="pausecard approval"><div class="h">🙋 The code wants to call '
                f'<code>{esc(p.name)}()</code>, which needs your OK</div>'
                f'<div class="s">Approve and your app runs it. Deny and the code gets a PermissionError.</div></div>')
        if p.name == "post_digest":
            title = p.kwargs.get("title", p.args[0] if p.args else "")
            body = p.kwargs.get("body", p.args[1] if len(p.args) > 1 else "")
            with st.container(border=True):
                st.markdown(f"**{title}**\n\n{body}")
        a, d, m = st.columns(3)
        a.button("✅ Approve", type="primary", on_click=resume, args=(True,), width="stretch")
        d.button("🚫 Deny", on_click=resume, args=(False,), width="stretch")
        m.button("💾 New worker", on_click=move, width="stretch", help=MOVE_HELP)
        return

    if p.kind == "import":
        st.html(f'<div class="pausecard os"><div class="h">📦 The code tried <code>import {esc(p.args[0])}</code>'
                f'</div><div class="s">Monty doesn\'t include that module, so it asks the host, and the host has '
                f'none to offer. The import will raise ModuleNotFoundError.</div></div>')
        label = "▶️ Resume: import fails"
    elif p.kind == "os" and pg.os_handler is not None:
        st.html(f'<div class="pausecard"><div class="h">📁 The code asked the host for <code>{esc(p.snippet)}'
                f'</code></div><div class="s">That\'s an OS call. This host answers it from an in-memory '
                f'<code>OSAccess</code> filesystem, so the real disk and environment stay untouched.</div></div>')
        label = "▶️ Resume: answer from the virtual filesystem"
    elif p.kind == "os":
        st.html(f'<div class="pausecard os"><div class="h">🛡️ The code asked the host for '
                f'<code>{esc(p.snippet)}</code></div><div class="s">That\'s an OS call. Monty never touches '
                f'the real system itself; the host decides, and this one refuses.</div></div>')
        label = "▶️ Resume: host refuses"
    else:
        st.html(f'<div class="pausecard"><div class="h">⏸️ Monty paused at line {p.line or "?"}: '
                f'<code>{esc(p.snippet)}</code></div><div class="s">The function lives in your app, not the '
                f'sandbox. Resume and your app runs <code>{esc(p.name)}()</code> for real, then hands the '
                f'result back.</div></div>')
        label = f"▶️ Resume: run {p.name}()"
    st.button(label, type="primary", on_click=resume, width="stretch")
    e, m, s = st.columns(3)
    e.button("⏩ Run to end", on_click=run_to_end, width="stretch", help="Answer every remaining pause automatically.")
    m.button("💾 New worker", on_click=move, width="stretch", help=MOVE_HELP)
    s.button("⏹ Stop", on_click=stop, width="stretch", help="Abandon this run.")


# ---- sidebar -------------------------------------------------------------------------------------

with st.sidebar:
    st.markdown("### 🛡️ Sandbox limits")
    st.caption("Enforced inside Monty. Changing them starts a fresh session.")
    lim = st.session_state.pg_limits
    st.slider("Time per run (s)", 0.2, config.MAX_TIME_SECS, float(lim["max_feed_duration_secs"]), 0.1,
              key="lim_time", on_change=apply_limits)
    st.slider("Memory (MB)", 5, config.MAX_MEMORY_MB, lim["max_memory"] // 1_000_000, 5, key="lim_mem",
              on_change=apply_limits)
    st.slider("Recursion depth", 20, config.MAX_RECURSION, lim["max_recursion_depth"], 10, key="lim_rec",
              on_change=apply_limits)
    with st.expander("🧰 Host functions the code can call"):
        st.markdown("\n".join(line for line in hn.API_DOCS.splitlines() if line.startswith("- ")))
    with st.expander("📚 What can the sandbox run?"):
        st.markdown(
            "A large subset of Python: functions, classes, dataclasses, comprehensions, f-strings, "
            "`try`/`except`, `async`, and bundled modules such as `json`, `re`, `math`, `datetime`, "
            "`collections`, `random` and `statistics`.\n\nNo third-party packages, and nothing that "
            "reaches the host system unless the host allows it."
        )


# ---- page ----------------------------------------------------------------------------------------

hero("🧪", "Monty Playground",
     "Write Python, run it in a Rust sandbox, and watch every hand-off between the sandbox and your app. "
     "No API key needed.")

st.pills("Examples", list(EXAMPLE_BY_LABEL), key="pg_example", on_change=pick_example,
         label_visibility="collapsed")
if notice := st.session_state.pop("pg_notice", None):
    st.toast(notice, icon="⏳")
example = EXAMPLE_BY_LABEL[st.session_state.pg_example or FIRST]
st.html(f'<div class="blurb">{md_inline(example.blurb)}</div>')

code_col, live_col = st.columns([1, 1.05], gap="large")

with code_col:
    status = {"idle": ("Ready", "gray"), "paused": ("Paused", "orange"), "done": ("Finished", "green"),
              "error": ("Stopped", "red")}[pg.status]
    head, badge = st.columns([3, 1], vertical_alignment="bottom")
    head.markdown("#### 🐍 Code")
    badge.badge(status[0], color=status[1])
    if pg.running:
        kind = pg.pause.kind if pg.pause else "call"
        if kind == "import" or (kind == "os" and pg.os_handler is None):
            kind = "os"  # red: refused
        elif kind == "os":
            kind = "call"
        code_view(pg.code, pg.pause.line if pg.pause else None, kind)
        pause_controls(pg)
    else:
        lines = st.session_state.pg_src.count("\n") + 2
        st.text_area("Code", value=st.session_state.pg_src, key=code_key(), height=max(200, min(24 * lines + 20, 460)),
                     label_visibility="collapsed", on_change=edit_code)
        b1, b2, b3 = st.columns([1.3, 1, 1])
        b1.button("⏭️ Step through", type="primary", on_click=run, args=(True,), width="stretch",
                  help="Pause at every hand-off to the host.")
        b2.button("▶️ Run", on_click=run, args=(False,), width="stretch",
                  help="Only stop where a person has to approve.")
        b3.button("↺ Reset session", on_click=reset, width="stretch", help="Forget all variables.")
        st.toggle("🧠 Type-check before running", value=st.session_state.pg_tc, key=tc_key(),
                  on_change=toggle_type_check,
                  help="Uses Monty's built-in type checker with typed stubs for the host functions. "
                       "Switching starts a fresh session.")
        st.toggle("📁 Give the code a virtual filesystem", value=st.session_state.pg_fs, key=fs_key(),
                  on_change=toggle_fs,
                  help="Answer file and env-var calls from an in-memory OSAccess (one file, /data/notes.txt, "
                       "and APP_MODE=demo) instead of refusing them.")

with live_col:
    st.markdown("#### 🔁 How Monty and your app take turns")
    st.html(flow_html(pg))
    if pg.events:
        st.html(trace_html(pg))
    else:
        st.html('<div class="empty">Pick an example and press <b>Step through</b>. Every time the code '
                'needs something from outside the sandbox, Monty pauses and it shows up here.</div>')
    if pg.status == "done":
        st.markdown("**Result**")
        st.code(repr(pg.result), language="python", wrap_lines=True)
    elif pg.status == "error" and pg.error:
        with st.expander("Error details", expanded=True):
            st.code(pg.error, language="text", wrap_lines=True)

st.divider()
st.markdown("#### 📒 Session")
st.caption("One Monty session lives across runs, like a notebook. Between runs it's just the dump bytes: "
           "the worker goes back to the pool, and the next run restores the session in a fresh process.")
m1, m2, m3, m4 = st.columns(4)
m1.metric("Worker process", pg.worker_pid or "released",
          help=f"Last run used process {pg.last_pid}." if pg.last_pid and not pg.worker_pid else
               "A worker is only held while code runs or is paused.")
m2.metric("Runs", pg.runs)
m3.metric("Variables", len(pg.vars))
m4.metric("Session dump", f"{pg.dump_size / 1024:.1f} KB" if pg.dump_size >= 1024 else f"{pg.dump_size} B")
if pg.vars:
    st.dataframe(
        [{"name": v["name"], "type": v["type"], "value": v["value"]} for v in pg.vars],
        hide_index=True, width="stretch",
        column_config={"name": st.column_config.TextColumn(width="small"),
                       "type": st.column_config.TextColumn(width="small")},
    )
st.divider()
with st.expander("📖 How this works in code: the Monty host loop in ~30 lines", expanded=False):
    st.caption("Everything this page does is this loop, plus bookkeeping. It's "
               "`examples/monty_basics.py`; run it with `uv run python examples/monty_basics.py`.")
    st.code(BASICS, language="python", line_numbers=True)

vfs_files = [f for f in st.session_state.pg_vfs.files if isinstance(f, MemoryFile)]
if st.session_state.pg_fs and vfs_files:
    st.markdown("#### 📁 Virtual filesystem")
    st.caption("Lives in your app's memory. Writes from the sandbox land here, never on disk.")
    st.dataframe([{"path": str(f.path), "bytes": len(f.content), "content": str(f.content)[:120]} for f in vfs_files],
                 hide_index=True, width="stretch")
if st.session_state.pg_channel:
    st.markdown("#### 📬 Team channel")
    for post in reversed(st.session_state.pg_channel):
        with st.expander(f"{post['title']} · {post['time']}"):
            st.markdown(post["body"])
