# Hacker News Explorer

An AI agent explores Hacker News by writing Python. Its code runs in [Monty](https://github.com/pydantic/monty), a sandboxed Python interpreter written in Rust, and can only reach the outside world through functions you give it. The agent is built with [Strands](https://github.com/strands-agents/sdk-python).

## Run

```bash
uv sync
uv run streamlit run app.py
```

Open http://localhost:8501 and click a starter question, or type your own. No Hacker News API key is needed.

## Choose a model

The app starts with Anthropic. Paste your key in the sidebar and click **Apply**, or pick another provider.

| Provider | What you need |
|---|---|
| **Anthropic** (Claude, default) | An Anthropic API key, pasted in the sidebar or set as `ANTHROPIC_API_KEY` |
| **OpenAI** | An OpenAI API key, pasted in the sidebar or set as `OPENAI_API_KEY` |
| **Amazon Bedrock** | AWS credentials with Bedrock model access, e.g. start with `AWS_PROFILE=<your-profile>` |

Keys pasted in the sidebar stay in browser-session memory only. You can also type any model ID the provider offers.

## What it shows

- **Code mode.** Instead of one tool call per story, the agent writes one script that fetches and combines everything. Each run lists the host functions it called and how many HTTP requests they made.
- **Approval.** `post_digest()` pauses the code mid-run. Approve and the call happens; deny and the code gets a `PermissionError`.
- **Safety.** The sandboxed code has no network or file access. Each run gets 2 s of compute, 50 MB of memory and 200 host calls.
- **State.** Variables persist across runs, like a notebook. They're saved with `dump()` and restored after a timeout.

## Files

| File | What it does |
|---|---|
| `app.py` | Streamlit UI |
| `hn.py` | Hacker News functions the code can call |
| `stateful_sandbox.py` | Runs code in Monty, answers host calls, pauses for approval |
| `models.py` | Bedrock, Anthropic or OpenAI models |
| `sandbox.py`, `main.py` | Sandbox limits, system prompt, terminal version |

## Limits

Monty runs a subset of Python. Only a few standard-library modules are available, and packages like pandas won't import.
