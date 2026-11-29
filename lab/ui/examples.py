"""Starter programs for the playground. Each one shows a different part of how Monty works."""

from dataclasses import dataclass

from pydantic_monty import MemoryFile, OSAccess


def new_virtual_fs() -> OSAccess:
    """What the "virtual filesystem" grants: one in-memory file and one env var. Nothing real."""
    notes = "ship the Monty demo\nreview the sandbox limits\nwrite the blog post\n"
    return OSAccess([MemoryFile("/data/notes.txt", notes)], environ={"APP_MODE": "demo"})


@dataclass(frozen=True)
class Example:
    icon: str
    label: str
    blurb: str
    code: str
    type_check: bool = False
    virtual_fs: bool = False  # give the code an in-memory filesystem and environment (OSAccess)


EXAMPLES = [
    Example(
        "👋", "Hello, sandbox",
        "Plain Python running inside Monty, a Python interpreter written in Rust. It runs in its own "
        "worker process. `print()` output streams back to the host, and the last expression is the result.",
        '''\
langs = ["python", "rust", "typescript"]
for i, lang in enumerate(langs, 1):
    print(f"{i}. {lang}")

{lang: len(lang) for lang in langs}
''',
    ),
    Example(
        "⏸️", "Pause & resume",
        "`top_stories()` and `get_user()` don't exist inside the sandbox. Each call **pauses** Monty and "
        "hands the call to your app (the host), which runs the real function and resumes Monty with "
        "the result. Click **Step through** and watch each hand-off.",
        '''\
stories = top_stories(limit=3)
for s in stories:
    print(f"{s['score']:>4}  {s['title']}")

author = get_user(stories[0]["by"])
f"Top story by {author['id']} ({author['karma']:,} karma)"
''',
    ),
    Example(
        "🙋", "Human approval",
        "`post_digest()` needs a person's OK. Monty stays paused for as long as it takes, with no compute "
        "used, until you approve or deny. Deny it and the code gets a `PermissionError` it can handle.",
        '''\
stories = top_stories(limit=3)
body = "\\n".join(f"- {s['title']} ({s['score']} pts)" for s in stories)

try:
    post_digest("Today's top 3", body)
    outcome = "posted ✅"
except PermissionError as e:
    outcome = f"not posted: {e}"
outcome
''',
    ),
    Example(
        "🔒", "Escape attempts",
        "Monty never touches the real system. Reading a file or an environment variable pauses the "
        "code and asks the host, and by default the host says no. `socket` and `subprocess` don't "
        "exist in Monty at all, so there's nothing to grant.",
        '''\
attempts = {}

try:
    open("/etc/passwd").read()
except Exception as e:
    attempts["read /etc/passwd"] = repr(e)

try:
    import os
    os.environ["AWS_SECRET_ACCESS_KEY"]
except Exception as e:
    attempts["read a secret env var"] = repr(e)

try:
    import socket
except Exception as e:
    attempts["open a socket"] = repr(e)

try:
    import subprocess
except Exception as e:
    attempts["run a shell command"] = repr(e)

attempts
''',
    ),
    Example(
        "⏱️", "Resource limits",
        "Runaway code can't hurt the host. This loop is stopped by the time limit; uncomment the other "
        "blocks to hit the memory and recursion limits. Change the limits in the sidebar.",
        '''\
# ⏱️ Time limit
n = 0
while True:
    n += 1

# 💾 Memory limit
# big = []
# while True:
#     big.append("x" * 1_000_000)

# 🔁 Recursion limit
# def dive(depth):
#     return dive(depth + 1)
# dive(0)
''',
    ),
    Example(
        "🧠", "Type checking",
        "Monty can type-check code **before** running it. The host functions come with typed stubs, "
        "so a wrong argument or a misspelled key is rejected and nothing runs. Fix the two bugs and run again.",
        '''\
stories = top_stories(limit="ten")
for s in stories:
    print(s["titel"])
''',
        type_check=True,
    ),
    Example(
        "💾", "Snapshot & restore",
        "A paused program is just bytes. Step through, and while it's paused click "
        "**💾 New worker**: the interpreter state (variables, call stack, the exact line) is "
        "dumped, its process is shut down, and a brand-new process carries on from that line.",
        '''\
seen = 0
for story in top_stories(limit=3):
    seen += 1
    user = get_user(story["by"])
    print(f"{seen}. {story['title'][:50]}  (by {user['id']}, {user['karma']:,} karma)")

f"Read {seen} stories"
''',
    ),
    Example(
        "📁", "Virtual files & env",
        "The host can grant access safely. Here it hands Monty an `OSAccess` virtual filesystem with one "
        "file and one environment variable, all in memory. Reads and writes work; the real disk and "
        "the real environment stay out of reach.",
        '''\
from pathlib import Path
import os

notes = Path("/data/notes.txt").read_text().splitlines()
Path("/data/todo.txt").write_text("\\n".join(f"[ ] {n}" for n in notes))

# APP_MODE is in the virtual environment; the real AWS key isn't, so it's None
mode = os.getenv("APP_MODE")
secret = os.getenv("AWS_SECRET_ACCESS_KEY")

try:
    Path("/etc/passwd").read_text()
except FileNotFoundError as e:
    outside = f"not visible: {e}"

{
    "notes": notes,
    "mode": mode,
    "secret": secret,
    "/etc/passwd": outside,
    "files": sorted(str(p) for p in Path("/data").iterdir()),
}
''',
        virtual_fs=True,
    ),
    Example(
        "📒", "Notebook state",
        "Variables live on between runs, like a notebook. Run **Pause & resume** first, then this: "
        "`stories` and `author` are still in the session. The whole session can be dumped and "
        "restored later.",
        '''\
most_discussed = max(stories, key=lambda s: s["comments"])
print("Still have", len(stories), "stories and", author["id"], "from earlier")
f"Most discussed: {most_discussed['title']} ({most_discussed['comments']} comments)"
''',
    ),
]
