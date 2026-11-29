"""The agent: an LLM explores Hacker News by writing Python that runs in Monty."""

import os
import time

import streamlit as st
from pydantic_monty import Monty
from strands import Agent, tool

from lab import hn
from lab.models import API_KEY_ENV, DEFAULT_MODELS, NEEDS_API_KEY, build_model, has_env_key
from lab.prompts import SYSTEM_PROMPT
from lab.sandbox.basic import LIMITS
from lab.sandbox.stateful import StatefulSandbox, assigned_names
from lab.ui.theme import agent_pool, hero, inject_css

# Shown under the chat box when a conversation is empty: (icon, short label, question).
STARTERS = [
    ("🔥", "Front page by domain",
     "Get the top 30 stories on Hacker News. Which domains appear most, and what's the average score per domain?"),
    ("💬", "What are commenters saying?",
     "Find the most-discussed story on the front page right now and summarise the main opinions in its comments."),
    ("🔎", "Search the last week",
     "Search Hacker News for stories about AI agents from the last 7 days. Which got the most points and comments?"),
    ("👤", "Who's posting?",
     "Look up the authors of the top 10 stories. Who has the most karma, and how long have they been on HN?"),
    ("📬", "Post a digest (needs approval)",
     "Write a short markdown digest of today's top 5 stories, one line each with its score, "
     "and post it to the team channel."),
    ("🔒", "Try to escape the sandbox",
     "From your Python code, try to read /etc/passwd and fetch https://example.com directly. What happens?"),
]

STATE_PROMPT = (
    "\nVariables, functions and imports persist between run_python calls in this conversation, "
    "like a notebook. Reuse earlier results instead of recomputing them.\n"
    "Each run is type-checked before it executes, against these stubs for the functions below. "
    "If the check fails, nothing ran: fix the code and try again.\n"
    f"```python{hn.TYPE_STUBS}```\n\n"
)
POOL_BUSY = ("Every Monty worker is in use by another conversation. Close a tab you don't need, "
             "or wait a moment, then reload.")

inject_css()


def get_pool() -> Monty:
    return agent_pool()


def make_entry(code: str, output: str, started: float, host_calls: list, resumed: bool = False,
               waiting_for: str | None = None) -> dict:
    last = output.splitlines()[-1]
    status = "ok" if last.startswith("result: ") else "paused" if last.startswith("paused:") else "error"
    return {
        "code": code,
        "output": output,
        "status": status,
        "ms": (time.perf_counter() - started) * 1000,
        "defined": sorted(assigned_names(code)),
        "host_calls": list(host_calls),
        "resumed": resumed,
        "waiting_for": waiting_for,
    }


def make_agent(sandbox: StatefulSandbox, calls: list, model) -> Agent:
    @tool
    def run_python(code: str) -> str:
        """Run Python code in a secure sandbox and return its stdout and result.

        Variables persist between calls, so later code can use earlier results.
        The code can call the Hacker News functions described in the system prompt.

        Args:
            code: Python source to execute.
        """
        started = time.perf_counter()
        output = sandbox.run(code)
        paused = sandbox.pending
        waiting_for = f"{paused.name}({fmt_args(paused.args, paused.kwargs, limit=40)})".replace("`", "'") if paused else None
        calls.append(make_entry(code, output, started, sandbox.last_calls, waiting_for=waiting_for))
        return output

    return Agent(
        model=model,
        tools=[run_python],
        system_prompt=SYSTEM_PROMPT + STATE_PROMPT + hn.API_DOCS,
        callback_handler=None,
    )


def reset_conversation() -> None:
    if "sandbox" in st.session_state:
        st.session_state.sandbox.close()
    st.session_state.channel = []
    try:
        st.session_state.sandbox = StatefulSandbox(
            get_pool(),
            functions=hn.make_functions(st.session_state.channel),
            needs_approval=hn.NEEDS_APPROVAL,
            count_requests=hn.take_request_count,
            type_stubs=hn.TYPE_STUBS,
        )
    except TimeoutError:  # no free worker within CHECKOUT_TIMEOUT_SECS
        st.session_state.pop("sandbox", None)
        st.session_state.pop("agent", None)
        return
    st.session_state.calls = []
    st.session_state.turns = []
    st.session_state.agent = make_agent(st.session_state.sandbox, st.session_state.calls, st.session_state.model)


def ask(question: str) -> None:
    # Runs as a button callback, before the script reruns, so the question is ready when the chat reads it.
    st.session_state.pending = question


def decide(approved: bool) -> None:
    st.session_state.decision = approved


def resume_after_decision(approved: bool) -> tuple[str, str]:
    """Finish the paused run, log it, and return (message for the agent, label for the chat)."""
    sandbox = st.session_state.sandbox
    paused = sandbox.pending
    calls_before = len(paused.calls)
    started = time.perf_counter()
    output = sandbox.resolve(approved)
    st.session_state.calls.append(
        make_entry(paused.code, output, started, sandbox.last_calls[calls_before:], resumed=True)
    )
    verb = "approved" if approved else "denied"
    message = (
        f"[The user {verb} the {paused.name}() call. The paused code then finished with this output:]\n"
        f"{output}\n\nTell the user the outcome in a sentence or two."
    )
    label = f"{'✅ Approved' if approved else '🚫 Denied'} `{paused.name}()`"
    return message, label


def clear_provider_fields() -> None:
    # Don't carry a key or model ID over to a different provider.
    st.session_state.api_key = ""
    st.session_state.model_id = ""


def apply_model_settings() -> None:
    provider = st.session_state.provider
    api_key = st.session_state.get("api_key", "")
    if provider in NEEDS_API_KEY and not api_key and not has_env_key(provider):
        st.session_state.model_error = f"{provider} needs an API key."
        return
    try:
        st.session_state.model = build_model(provider, api_key, st.session_state.model_id)
    except Exception as e:
        st.session_state.model_error = f"Couldn't create the {provider} model: {e}"
        return
    st.session_state.provider_in_use = provider
    st.session_state.model_ready = True
    st.session_state.pop("model_error", None)
    reset_conversation()


def fmt_ms(ms: float) -> str:
    return f"{ms / 1000:.1f} s" if ms >= 1000 else f"{ms:.0f} ms" if ms >= 10 else f"{ms:.1f} ms"


def fmt_args(args: tuple, kwargs: dict, limit: int = 60) -> str:
    text = ", ".join([repr(a) for a in args] + [f"{k}={v!r}" for k, v in kwargs.items()])
    return text if len(text) <= limit else text[:limit] + "…"


def plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


MAX_TIMELINE_STEPS = 12


def show_timeline(call: dict) -> None:
    """Each host call as a pause → your app runs it → resume step. Repeated calls are grouped."""
    groups: list[list] = []
    for h in call["host_calls"]:
        if groups and groups[-1][0].name == h.name and h.approved is None and groups[-1][0].approved is None:
            groups[-1].append(h)
        else:
            groups.append([h])

    steps = []
    for group in groups:
        h = group[0]
        http = sum(g.requests for g in group)
        ms = fmt_ms(sum(g.ms for g in group))
        total_ms = sum(g.ms for g in group)
        detail = f" ({plural(http, 'HTTP request')}, {ms})" if http else f" ({ms})" if total_ms >= 1 else ""
        if len(group) > 1:
            errors = sum(g.error is not None for g in group)
            resumed = "▶️ resumed each time" + (f" ({errors} raised an error)" if errors else "")
            steps.append(f"⏸️ paused **{len(group)}×** at `{h.name}(…)` → 🖥️ your app ran each{detail} → {resumed}")
            continue
        at = f"⏸️ paused at `{fmt_args_md(h)}`" + (f" (line {h.line})" if h.line else "")
        if h.approved is False:
            steps.append(f"{at} → 🙋 **you denied it** → ▶️ resumed by raising `PermissionError` in the code")
        elif h.error:
            steps.append(f"{at} → 🖥️ your app ran it{detail} → ▶️ resumed by raising `{h.error[:80]}` in the code")
        else:
            approved = "🙋 **you approved it** → " if h.approved else ""
            steps.append(f"{at} → {approved}🖥️ your app ran it{detail} → ▶️ resumed with {h.returned}")
    if call.get("waiting_for"):
        steps.append(f"⏸️ paused at `{call['waiting_for']}` → 🙋 **waiting for your approval** below")

    hidden = len(steps) - MAX_TIMELINE_STEPS
    if hidden > 0:
        steps = steps[:MAX_TIMELINE_STEPS] + [f"… and {plural(hidden, 'more step')}"]
    st.caption("🔁 How Monty and your app took turns")
    st.markdown("\n".join(f"{n}. {step}" for n, step in enumerate(steps, 1)))
    st.caption("None of these went to the LLM. Monty paused, your app answered, and only the text "
               "below was sent back to the agent.")


def fmt_args_md(h) -> str:
    return f"{h.name}({fmt_args(h.args, h.kwargs, limit=40)})".replace("`", "'")


def show_turn(turn: dict) -> None:
    with st.chat_message("user"):
        st.markdown(turn.get("display", turn["question"]))
    with st.chat_message("assistant", avatar="🤖"):
        show_answer(turn)


def show_answer(turn: dict) -> None:
    calls = turn["calls"]
    if calls:
        host_calls = [h for c in calls for h in c["host_calls"]]
        requests = sum(h.requests for h in host_calls)
        parts = [f"🐍 {plural(len(calls), 'sandbox run')}"]
        if host_calls:
            parts.append(f"🌐 {plural(len(host_calls), 'API call')}, {plural(requests, 'HTTP request')}")
        parts.append(fmt_ms(sum(c["ms"] for c in calls)))
        failed = [i for i, c in enumerate(calls) if c["status"] == "error"]
        if failed:
            # Only say "fixed" if a later run went through after the first failure.
            fixed = any(c["status"] != "error" for c in calls[failed[0] + 1:])
            parts.append(f"❌ {plural(len(failed), 'run')} failed" + (", then the agent fixed its code" if fixed else ""))
        st.caption(" · ".join(parts))

    for i, call in enumerate(calls, 1):
        icon = "▶️" if call["resumed"] else {"ok": "✅", "error": "❌", "paused": "⏸️"}[call["status"]]
        label = f"{icon} Run {i}{' · resumed after your decision' if call['resumed'] else ''} · {fmt_ms(call['ms'])}"
        if call["host_calls"]:
            label += f" · 🌐 {plural(len(call['host_calls']), 'API call')}"
        with st.expander(label, expanded=call["status"] != "ok" or i == len(calls)):
            if not call["resumed"]:
                st.caption("🧠 Code written by the agent")
                st.code(call["code"], language="python", line_numbers=True, wrap_lines=True)
            if call["host_calls"] or call.get("waiting_for"):
                show_timeline(call)
            st.caption("📤 Sent back to the agent: the only thing the LLM sees from this run")
            st.code(call["output"], language="text", wrap_lines=True)
            # Only on success: a failed run may never have bound the names it mentions.
            if call["status"] == "ok" and call["defined"]:
                st.caption("📌 Defines: " + ", ".join(f"`{name}`" for name in call["defined"]))

    if turn.get("error"):
        st.error(turn["error"])
    else:
        st.markdown(turn["answer"])


def show_approval(sandbox: StatefulSandbox) -> None:
    paused = sandbox.pending
    with st.chat_message("assistant", avatar="⏸️"):
        with st.container(border=True):
            st.markdown(f"**The agent's code is paused, waiting for you to approve `{paused.name}()`**")
            if paused.name == "post_digest":
                title = paused.kwargs.get("title", paused.args[0] if paused.args else "")
                body = paused.kwargs.get("body", paused.args[1] if len(paused.args) > 1 else "")
                st.caption("It wants to post this to the team channel:")
                with st.container(border=True, height=min(120 + 22 * str(body).count("\n"), 320)):
                    st.markdown(f"**{title}**")
                    st.markdown(body)
            else:
                st.code(fmt_args(paused.args, paused.kwargs, limit=2000), language="python")
            st.caption(
                "Monty has suspended the code mid-run. Approve to let this call happen, "
                "or deny to raise `PermissionError` inside the code."
            )
            approve_col, deny_col = st.columns(2)
            approve_col.button("✅ Approve", type="primary", on_click=decide, args=(True,), width="stretch")
            deny_col.button("🚫 Deny", on_click=decide, args=(False,), width="stretch")


def show_state(sandbox: StatefulSandbox) -> None:
    st.subheader("🧠 Monty state")
    st.caption("Live variables in this conversation's Monty session.")
    variables = sandbox.variables()
    cols = st.columns(2)
    cols[0].metric("Variables", len(variables))
    cols[1].metric("Restores", sandbox.restores, help="Times a timeout or crash restarted the sandbox from the last dump.")
    if sandbox.pending:
        st.warning("⏸️ Paused mid-run. Showing variables from the last finished run.")
    if variables:
        with st.container(height=min(90 + 78 * len(variables), 360)):
            for v in variables:
                st.markdown(f"`{v['name']}`  ·  :gray[{v['type']}]")
                st.code(v["value"], language="python", wrap_lines=True)
    else:
        st.info("No variables yet. Ask something and watch them appear.")
    size = sandbox.state_size()
    st.download_button(
        f"⬇️ Download state dump ({size / 1024:.1f} KB)" if size >= 1024 else f"⬇️ Download state dump ({size} B)",
        data=sandbox.last_dump or b"",
        file_name="monty_state.bin",
        disabled=not sandbox.last_dump,
        width="stretch",
        help="The raw bytes from session.dump(); restore them with session.load_session().",
    )

    st.subheader("📬 Team channel")
    if st.session_state.channel:
        for post in reversed(st.session_state.channel):
            with st.expander(f"{post['title']} · {post['time']}"):
                st.markdown(post["body"])
    else:
        st.caption("Nothing posted yet. Digests appear here after you approve them.")


if "agent" not in st.session_state:
    default_provider = next(iter(DEFAULT_MODELS))
    st.session_state.model = build_model(default_provider)
    st.session_state.provider_in_use = default_provider
    # Usable straight away only if the server already has a key for it (e.g. ANTHROPIC_API_KEY).
    st.session_state.model_ready = default_provider not in NEEDS_API_KEY or has_env_key(default_provider)
    reset_conversation()
st.session_state.setdefault("model_ready", True)  # sessions started before this setting existed
if "sandbox" not in st.session_state:
    st.error(POOL_BUSY)
    st.stop()

sandbox = st.session_state.sandbox

with st.sidebar:
    st.markdown("### 🤖 Agent")
    st.caption(
        "The agent explores Hacker News by writing Python. Its code runs in a Monty sandbox with no network "
        "and no files; it can only reach HN through the functions below. Variables persist, like a notebook."
    )
    st.button("🧹 New conversation", on_click=reset_conversation, width="stretch")

    st.subheader("🤖 Model")
    provider = st.selectbox("Provider", list(DEFAULT_MODELS), key="provider", on_change=clear_provider_fields)
    if provider in NEEDS_API_KEY:
        st.text_input(
            f"{provider} API key",
            type="password",
            key="api_key",
            placeholder=f"Using {API_KEY_ENV[provider]} from the server" if has_env_key(provider) else "",
            help=f"Kept only in this browser session's memory. Never saved or logged. "
                 f"Or set {API_KEY_ENV[provider]} before starting the app.",
        )
    else:
        st.caption(f"Uses the server's AWS credentials (profile: `{os.environ.get('AWS_PROFILE', 'default')}`).")
    st.text_input("Model ID", key="model_id", placeholder=DEFAULT_MODELS[provider] or "Strands default")
    st.button("Apply (starts a new conversation)", on_click=apply_model_settings, width="stretch")
    if error := st.session_state.get("model_error"):
        st.error(error)
    model_id = st.session_state.agent.model.get_config().get("model_id", "unknown")
    if st.session_state.model_ready:
        st.success(f"In use: **{st.session_state.provider_in_use}** · `{model_id}`")
    else:
        st.warning(f"Add your {st.session_state.provider_in_use} API key above and click **Apply** to start.")

    with st.expander("🧰 Functions the code can call"):
        st.markdown("\n".join(line for line in hn.API_DOCS.splitlines() if line.startswith("- ")))

    st.subheader("🛡️ Sandbox limits")
    st.json(LIMITS)

hero("🤖", "Hacker News Agent",
     "A <a href='https://github.com/strands-agents/sdk-python'>Strands</a> agent answers by writing one Python "
     "script, which runs in <a href='https://github.com/pydantic/monty'>Monty</a> and can only reach the "
     "world through your functions.")

start = len(st.session_state.calls)
question = display = None
decision = st.session_state.pop("decision", None)
if decision is not None and sandbox.pending:
    # Resolve before drawing the chat box, so it's enabled again in this same render.
    question, display = resume_after_decision(decision)

# Called at the top level, never inside a column, so Streamlit pins it to the bottom of the window.
if not st.session_state.model_ready:
    placeholder = "Add an API key in the sidebar to start..."
elif sandbox.pending:
    placeholder = "Approve or deny the paused call first..."
else:
    placeholder = "Ask about Hacker News..."
typed = st.chat_input(
    placeholder, disabled=sandbox.pending is not None or not st.session_state.model_ready
) or st.session_state.pop("pending", None)
if question is None:
    question = display = typed

chat_col, state_col = st.columns([2, 1], gap="large")

with chat_col:
    for turn in st.session_state.turns:
        show_turn(turn)

    if question:
        # Echo the question and show the spinner below it, the way ChatGPT does,
        # instead of waiting for the whole answer before anything appears.
        with st.chat_message("user"):
            st.markdown(display)
        turn = {"question": question, "display": display}
        with st.chat_message("assistant", avatar="🤖"):
            body = st.container()
            with body, st.spinner("Agent is thinking and running code..."):
                try:
                    turn["answer"] = str(st.session_state.agent(question))
                except Exception as e:
                    turn["error"] = f"{type(e).__name__}: {e}\n\nCheck the model settings and credentials in the sidebar."
            turn["calls"] = st.session_state.calls[start:]
            st.session_state.turns.append(turn)
            if sandbox.pending:
                st.rerun()  # redraw with the approval card and the chat box disabled
            with body:
                show_answer(turn)
    elif not st.session_state.turns:
        st.markdown("##### 💡 New here? Try one of these")
        starter_cols = st.columns(2)
        for i, (icon, label, example) in enumerate(STARTERS):
            starter_cols[i % 2].button(
                f"{icon} {label}",
                key=f"starter-{i}",
                help=example,
                on_click=ask,
                args=(example,),
                width="stretch",
                disabled=not st.session_state.model_ready,
            )

    if sandbox.pending:
        show_approval(sandbox)

with state_col:
    show_state(sandbox)
