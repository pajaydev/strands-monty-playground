from pydantic_monty import Monty
from strands import Agent, tool

from sandbox import run_in_sandbox

SYSTEM_PROMPT = """You solve problems by writing Python and running it with the run_python tool.
The sandbox runs a subset of Python: no third-party packages, no network, no file access.
The value of the last expression is returned; use print() for intermediate output.
If the code errors, read the traceback, fix the code, and try again."""

def main():
  with Monty() as pool:

    @tool
    def run_python(code: str) -> str:
        """Run Python code in a secure sandbox and return its stdout and result.

          Args:
              code: Python source to execute.
          """
        print(f"codeee: {code}")
        return run_in_sandbox(pool, code)
    
    agent = Agent(tools=[run_python], system_prompt=SYSTEM_PROMPT)

    while (question := input("\nYou: ").strip()) not in ("", "exit"):
        agent(question)


if __name__ == "__main__":
    main()
