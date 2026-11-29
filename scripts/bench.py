"""Compare code mode with classic tool calling on the same Hacker News questions.

Tool mode: each HN function is its own Strands tool, so every result goes through the LLM.
Code mode: one run_python tool; the agent writes a script that calls the HN functions inside Monty,
and only the script's output goes back to the LLM.

    uv run python scripts/bench.py [--provider Anthropic] [--model MODEL_ID] [-n 5]
"""

import argparse
import time

from strands import Agent, tool

from lab import hn
from lab.models import DEFAULT_MODELS, build_model
from lab.prompts import SYSTEM_PROMPT
from lab.sandbox.stateful import StatefulSandbox, new_pool

# Read-only questions, so both modes can answer them without the approval step.
QUESTIONS = [
    "Get the top 30 stories on Hacker News. Which domains appear most, and what's the average score per domain?",
    "Find the most-discussed story on the front page right now and summarise the main opinions in its comments.",
    "Search Hacker News for stories about AI agents from the last 7 days. Which got the most points and comments?",
    "Look up the authors of the top 10 stories. Who has the most karma, and how long have they been on HN?",
    "Of the top 30 stories, which 5 have the highest ratio of comments to points?",
]

TOOLS_PROMPT = "You answer questions about Hacker News using the tools you have."


@tool
def top_stories(limit: int = 30) -> list:
    """Stories on the front page, in rank order.

    Args:
        limit: How many stories to return (max 100).
    """
    return hn.top_stories(limit)


@tool
def new_stories(limit: int = 30) -> list:
    """The newest stories.

    Args:
        limit: How many stories to return (max 100).
    """
    return hn.new_stories(limit)


@tool
def best_stories(limit: int = 30) -> list:
    """The best recent stories.

    Args:
        limit: How many stories to return (max 100).
    """
    return hn.best_stories(limit)


@tool
def get_items(ids: list[int]) -> list:
    """Stories or comments by id.

    Args:
        ids: Up to 100 item ids.
    """
    return hn.get_items(ids)


@tool
def get_comments(story_id: int, limit: int = 50) -> list:
    """A story's comments as a flat list (depth 0 = top-level).

    Args:
        story_id: The story's id.
        limit: How many comments to return (max 200).
    """
    return hn.get_comments(story_id, limit)


@tool
def get_user(username: str) -> dict:
    """A user's id, karma, creation date and about text.

    Args:
        username: The HN username.
    """
    return hn.get_user(username)


@tool
def search(query: str, days: int = 7, limit: int = 20) -> list:
    """Stories matching the text from the last N days, best match first.

    Args:
        query: Text to search for.
        days: How many days back to search.
        limit: How many stories to return (max 100).
    """
    return hn.search(query, days, limit)


HN_TOOLS = [top_stories, new_stories, best_stories, get_items, get_comments, get_user, search]


def run_question(pool, mode: str, question: str, provider: str, model_id: str) -> dict:
    hn._cache.clear()  # neither mode gets the other's cached HN responses
    model = build_model(provider, model_id=model_id)
    sandbox = None
    if mode == "tools":
        agent = Agent(model=model, tools=HN_TOOLS, system_prompt=TOOLS_PROMPT, callback_handler=None)
    else:
        sandbox = StatefulSandbox(pool, functions=hn.make_functions([]), needs_approval=hn.NEEDS_APPROVAL)

        @tool
        def run_python(code: str) -> str:
            """Run Python code in a secure sandbox and return its stdout and result.

            Args:
                code: Python source to execute.
            """
            return sandbox.run(code)

        agent = Agent(model=model, tools=[run_python], system_prompt=SYSTEM_PROMPT + "\n\n" + hn.API_DOCS,
                      callback_handler=None)

    started = time.perf_counter()
    try:
        metrics = agent(question).metrics
    except Exception as e:
        return {"error": f"{type(e).__name__}: {e}"}
    finally:
        if sandbox:
            sandbox.close()
    usage = metrics.accumulated_usage
    return {
        "llm_calls": metrics.cycle_count,
        "tool_calls": sum(m.call_count for m in metrics.tool_metrics.values()),
        "input": usage["inputTokens"],
        "output": usage["outputTokens"],
        "secs": time.perf_counter() - started,
    }


def row(label: str, mode: str, r: dict) -> str:
    if "error" in r:
        return f"| {label} | {mode} | ❌ {r['error'][:60]} | | | | |"
    return (f"| {label} | {mode} | {r['llm_calls']} | {r['tool_calls']} | {r['input']:,} | {r['output']:,} "
            f"| {r['secs']:.1f} s |")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--provider", choices=list(DEFAULT_MODELS), default=next(iter(DEFAULT_MODELS)))
    parser.add_argument("--model", default="", help="model ID (default: the provider's default in models.py)")
    parser.add_argument("-n", type=int, default=len(QUESTIONS), help="how many questions to run")
    args = parser.parse_args()

    print("| Q | Mode | LLM calls | Tool calls | Input tokens | Output tokens | Time |")
    print("|---|---|---|---|---|---|---|")
    totals = {"tools": 0, "code": 0}
    with new_pool() as pool:
        for i, question in enumerate(QUESTIONS[: args.n], 1):
            results = {mode: run_question(pool, mode, question, args.provider, args.model)
                       for mode in ("tools", "code")}
            for mode, r in results.items():
                print(row(f"Q{i}", mode, r), flush=True)
            # Only compare questions both modes answered.
            if not any("error" in r for r in results.values()):
                for mode, r in results.items():
                    totals[mode] += r["input"] + r["output"]

    if totals["code"]:
        print(f"\nTotal tokens: tools {totals['tools']:,}, code {totals['code']:,} "
              f"(tools / code = {totals['tools'] / totals['code']:.1f}×)")
    print("\nQuestions:")
    for i, question in enumerate(QUESTIONS[: args.n], 1):
        print(f"- Q{i}: {question}")


if __name__ == "__main__":
    main()
