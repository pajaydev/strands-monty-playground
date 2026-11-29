"""The whole Monty host loop, without any UI. Run it: `uv run python examples/monty_basics.py`

Sandboxed code can't reach anything by itself. When it calls a function it doesn't have, or touches
a file, Monty pauses and gives the host a snapshot. The host answers it and resumes. That's all the
playground and the agent do, plus bookkeeping.
"""

from pydantic_monty import FunctionSnapshot, Monty, MontyComplete

CODE = """
weather = get_weather("Lisbon")          # not defined in the sandbox: Monty pauses here
print("Lisbon is", weather["temp_c"], "C")
weather["temp_c"] * 9 / 5 + 32           # the last expression is the result
"""


def get_weather(city: str) -> dict:  # a host function: runs in your process, with your network and keys
    return {"city": city, "temp_c": 21}


HOST_FUNCTIONS = {"get_weather": get_weather}

with Monty() as pool:  # a pool of sandbox worker processes
    with pool.checkout(limits={"max_feed_duration_secs": 1, "max_memory": 10_000_000}) as session:
        # print() inside the sandbox streams back through this callback.
        snapshot = session.feed_start(CODE, print_callback=lambda stream, text: print("sandbox:", text, end=""))
        while not isinstance(snapshot, MontyComplete):
            if isinstance(snapshot, FunctionSnapshot) and snapshot.function_name in HOST_FUNCTIONS:
                print(f"host: sandbox paused at {snapshot.function_name}{snapshot.args}")
                value = HOST_FUNCTIONS[snapshot.function_name](*snapshot.args, **snapshot.kwargs)
                snapshot = snapshot.resume({"return_value": value})
            else:
                snapshot = snapshot.resume_not_handled()  # files, env vars, other OS calls: refuse
        print("result:", snapshot.output)

        # Sessions keep their variables between runs, and can be saved to bytes and restored elsewhere.
        state = session.dump()
    with pool.checkout() as fresh:
        fresh.load_session(state)
        print("restored in a new worker, weather =", fresh.feed_run("weather"))
