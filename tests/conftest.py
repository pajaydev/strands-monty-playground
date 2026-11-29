"""Shared fixtures. The Hacker News functions are faked, so the tests run offline and fast."""

import pytest
from pydantic_monty import Monty

from lab import hn

STORIES = [
    {"id": i, "title": f"Story {i}", "url": f"https://example.com/{i}", "domain": "example.com",
     "score": 100 - i, "by": f"user{i}", "time": "2026-11-29 10:00 UTC", "comments": i * 3, "text": ""}
    for i in range(1, 11)
]


def fake_functions(channel: list) -> dict:
    """Same names and shapes as hn.make_functions(), without the network."""
    real = hn.make_functions(channel)
    return {
        **real,
        "top_stories": lambda limit=30: STORIES[:limit],
        "new_stories": lambda limit=30: STORIES[:limit],
        "best_stories": lambda limit=30: STORIES[:limit],
        "get_user": lambda username: {"id": username, "karma": 1234, "created": "2020-01-01 00:00 UTC", "about": ""},
        "get_items": lambda ids: [s for s in STORIES if s["id"] in ids],
        "get_comments": lambda story_id, limit=50: [],
        "search": lambda query, days=7, limit=20: STORIES[:limit],
    }


@pytest.fixture(scope="session")
def pool():
    # A fresh process per checkout, like the playground, so moving to a new worker changes PID.
    with Monty(request_timeout=15, max_checkouts_per_worker=1, checkout_timeout=10) as p:
        yield p


@pytest.fixture
def channel():
    return []
