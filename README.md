# Strands + Monty Lab

An interactive look at [Monty](https://github.com/pydantic/monty), a minimal, secure Python interpreter written in Rust, and at how a [Strands](https://github.com/strands-agents/sdk-python) agent can use it to run the code it writes.

![Stepping through code in the Monty playground: each host call pauses the sandbox, file and env access is refused, a virtual filesystem is granted instead, a paused program moves to a new worker process, and a post waits for human approval](docs/demo.gif)

There are two pages:

- **🧪 Playground.** Write Python and step through it. Every time the code needs something from outside the sandbox, Monty pauses and the page shows the hand-off. No API key needed.
- **🤖 Agent.** An LLM explores Hacker News by writing Python that runs in Monty. The Hacker News functions it calls are the only way its code can reach the outside world.

## Run

```bash
uv sync
uv run streamlit run app.py
```

Open http://localhost:8501. The playground works straight away.

New to Monty? Start with [`examples/monty_basics.py`](examples/monty_basics.py): the whole host loop (start code, answer each pause, resume, save and restore the session) in about 30 lines, with no UI.

```bash
uv run python examples/monty_basics.py
```

The app only listens on localhost (see `.streamlit/config.toml`), because anyone who can reach it can run the agent on your API keys and AWS credentials. Don't expose it on a network without putting authentication in front of it.

## The playground

Pick an example, press **⏭️ Step through**, and watch the diagram and trace on the right.

| Example | What it shows |
|---|---|
| 👋 Hello, sandbox | Plain Python in a separate worker process. `print()` streams back; the last expression is the result. |
| ⏸️ Pause & resume | `top_stories()` doesn't exist in the sandbox. Calling it **pauses** Monty at that line; your app runs the real function and resumes it with the result. |
| 🙋 Human approval | `post_digest()` waits, with no compute used, until you approve. Deny it and the code gets a `PermissionError`. |
| 🔒 Escape attempts | `open()` and `os.environ` pause and ask the host, which refuses. `socket` and `subprocess` don't exist in Monty, so those imports just fail. |
| ⏱️ Resource limits | Infinite loops, memory bombs and deep recursion are stopped inside the sandbox. Tune the limits in the sidebar. |
| 🧠 Type checking | Typed stubs for the host functions let Monty reject a bad call **before** any code runs. |
| 💾 Snapshot & restore | While paused, **💾 New worker** dumps the paused program to bytes, shuts its process down, and restores it in a new process that carries on from the same line. |
| 📁 Virtual files & env | The host can also grant access safely: an in-memory `OSAccess` filesystem and environment. Reads and writes work; the real disk and environment stay out of reach. |
| 📒 Notebook state | Variables persist across runs, and the whole session can be dumped and reloaded. |

## The agent

The agent page starts with Anthropic. Paste your key in the sidebar and click **Apply**, or pick another provider.

| Provider | What you need |
|---|---|
| **Anthropic** (Claude, default) | An Anthropic API key, pasted in the sidebar or set as `ANTHROPIC_API_KEY` |
| **OpenAI** | An OpenAI API key, pasted in the sidebar or set as `OPENAI_API_KEY` |
| **Amazon Bedrock** | AWS credentials with Bedrock model access, e.g. start with `AWS_PROFILE=<your-profile>` |

Keys pasted in the sidebar stay in browser-session memory only. You can also type any model ID the provider offers.

- **Type checking.** Each run is type-checked against stubs for the Hacker News functions before it executes, so a bad call comes back as an error the agent can fix, before anything runs.
- **Code mode.** Instead of one tool call per story, the agent writes one script that fetches and combines everything. Each run lists the host functions it called, the line that called them, and how many HTTP requests they made.
- **Approval.** `post_digest()` pauses the code mid-run. Approve and the call happens; deny and the code gets a `PermissionError`.
- **Safety.** The sandboxed code has no network or file access. Each run gets 2 s of compute, 50 MB of memory and 200 host calls.
- **State.** Variables persist across runs, like a notebook. They're saved with `dump()` and restored after a timeout or a resource-limit error.

## Code mode vs tool calling

`bench.py` asks the same read-only questions two ways and compares LLM calls, tool calls, tokens and time:

- **tools**: each Hacker News function is its own Strands tool, so every result passes through the LLM.
- **code**: one `run_python` tool. The agent writes a script that calls the functions inside Monty, and only the script's output goes back to the LLM.

```bash
uv run python scripts/bench.py                 # all questions, default Anthropic model
uv run python scripts/bench.py --provider Bedrock -n 2
```

It prints a markdown table. Each run makes real model calls, so it costs a little.

## Hosting it publicly

The playground needs no API keys, so it can be shared. When the app runs on [Streamlit Community Cloud](https://share.streamlit.io) (or with `MONTY_LAB_PUBLIC=1`), it switches to public mode:

- only the playground is shown; the agent page, which would spend the server's API keys, is left out
- lower limits: at most 2 s and 100 MB per run, 100 host calls per run, 20 runs per minute per visitor
- at most 4 Monty worker processes, and a worker is only held while code runs or is paused

To deploy on Community Cloud: **Create app** → this repo, branch `main`, main file `app.py`, Python 3.12. Don't add any API keys as secrets. Set `MONTY_LAB_PUBLIC=0` locally if you want to force local mode.

## Files

```
app.py                     Streamlit entry point: `uv run streamlit run app.py`
examples/monty_basics.py   The Monty host loop on its own. Read this first.
lab/
  config.py                Local vs public-hosting settings
  hn.py                    Hacker News functions the sandboxed code can call, plus their type stubs
  models.py                Anthropic, OpenAI or Bedrock models for the agent
  prompts.py               The agent's system prompt
  sandbox/
    basic.py               Sandbox limits, and one-off runs
    stateful.py            The agent's sandbox: answers host calls, pauses for approval, restores after limits
    stepper.py             The playground's engine: runs code one pause at a time and records each hand-off
  ui/
    playground.py          The playground page
    examples.py            The playground's example programs
    agent.py               The agent chat page
    theme.py               Shared styles, code view and Monty worker pools
scripts/
  cli.py                   Chat with the agent in your terminal
  bench.py                 Code mode vs tool calling benchmark
tests/                     `uv run pytest`: offline tests with fake Hacker News functions
```

## Limits

Monty runs a subset of Python. Many standard-library modules are bundled (`json`, `re`, `math`, `datetime`, `collections`, `random`, `statistics` and more), but third-party packages like pandas won't import.

Requires `pydantic-monty` 1.7 or later.
