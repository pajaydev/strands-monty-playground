from pydantic_monty import (
    CollectStreams,
    Monty,
    MontyError,
    MontyRuntimeError,
    MontyError,
    MontyRuntimeError,
    MontyError,
    MontyRuntimeError,
    MontySyntaxError,
  )

LIMITS = {"max_duration_secs": 2, "max_memory": 50_000_000}

def run_in_sandbox(pool: Monty, code: str) -> str:
    out = CollectStreams()
    try:
        with pool.checkout(limits=LIMITS) as session:
            result = session.feed_run(code, print_callback=out)
            print(f"resulttt: {result}")
            status = f"result: {result!r}"
    except (MontySyntaxError, MontyRuntimeError) as e:
        status = f"error:\n{e.display()}"
    except MontyError as e:
        status = f"error: {e}"
    stdout = "".join(text for _, text in out.output)
    return f"stdout:\n{stdout}\n{status}"
