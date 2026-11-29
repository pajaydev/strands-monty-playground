SYSTEM_PROMPT = """You solve problems by writing Python and running it with the run_python tool.
The sandbox runs a subset of Python: no third-party packages, no network, no file access.
The value of the last expression is returned; use print() for intermediate output.
If the code errors, read the traceback, fix the code, and try again."""
