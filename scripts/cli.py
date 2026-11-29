"""Chat with the agent in your terminal: `uv run python scripts/cli.py`."""

from pydantic_monty import Monty
from strands import Agent, tool

from lab.prompts import SYSTEM_PROMPT
from lab.sandbox.basic import run_in_sandbox


def main():
    with Monty() as pool:

        @tool
        def run_python(code: str) -> str:
            """Run Python code in a secure sandbox and return its stdout and result.

            Args:
                code: Python source to execute.
            """
            return run_in_sandbox(pool, code)

        agent = Agent(tools=[run_python], system_prompt=SYSTEM_PROMPT)

        while (question := input("\nYou: ").strip()) not in ("", "exit"):
            agent(question)


if __name__ == "__main__":
    main()
