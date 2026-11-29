"""Local vs public settings.

Run locally, the app has both pages and generous limits. Hosted for anyone to use (Streamlit
Community Cloud, or MONTY_LAB_PUBLIC=1), it shows only the playground, which needs no API keys,
and caps what one visitor can use. Set MONTY_LAB_PUBLIC=0 to force local mode.
"""

import os
from pathlib import Path

REPO_URL = "https://github.com/pajaydev/strands-monty-app"

_flag = os.environ.get("MONTY_LAB_PUBLIC")
# Community Cloud checks apps out under /mount/src/, so a deploy is public even if the flag is forgotten.
PUBLIC = _flag == "1" or (_flag != "0" and Path(__file__).resolve().as_posix().startswith("/mount/src/"))

# Playground slider maximums.
MAX_TIME_SECS = 2.0 if PUBLIC else 5.0
MAX_MEMORY_MB = 100 if PUBLIC else 200
MAX_RECURSION = 500 if PUBLIC else 1000

# Worker processes shared by every visitor (None: one per CPU).
MAX_WORKERS = 4 if PUBLIC else None
# Per browser session: runs started per minute, and host calls (e.g. Hacker News requests) per run.
RUNS_PER_MINUTE = 20 if PUBLIC else None
MAX_HOST_CALLS_PER_RUN = 100 if PUBLIC else None
