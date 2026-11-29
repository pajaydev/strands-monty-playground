from pydantic_monty import CollectStreams, Monty, MontyError, MontyRuntimeError, MontySyntaxError

# Monty >= 1.0 limit names. The feed clock only runs while sandboxed code executes,
# never while it's paused waiting for the host (or for a human to approve a call).
LIMITS = {"max_feed_duration_secs": 2, "max_memory": 50_000_000}


def run_in_sandbox(pool: Monty, code: str) -> str:
    out = CollectStreams()
    try:
        with pool.checkout(limits=LIMITS) as session:
            result = session.feed_run(code, print_callback=out)
            status = f"result: {result!r}"
    except (MontySyntaxError, MontyRuntimeError) as e:
        status = f"error:\n{e.display()}"
    except MontyError as e:
        status = f"error: {e}"
    stdout = "".join(text for _, text in out.output)
    return f"stdout:\n{stdout}\n{status}"
