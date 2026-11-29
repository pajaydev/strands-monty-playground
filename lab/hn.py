"""Hacker News host functions the sandboxed code can call.

They run in the app's own process (Monty pauses the sandbox at each call), so they can use the
network even though the sandboxed code cannot.
"""

import html
import json
import re
import threading
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

FIREBASE = "https://hacker-news.firebaseio.com/v0"
ALGOLIA = "https://hn.algolia.com/api/v1"
TIMEOUT_SECS = 10
MAX_BATCH = 100
MAX_TEXT = 600
CACHE_SECS = 300  # HN changes constantly; reuse responses for 5 minutes, then fetch again

API_DOCS = """\
You can call these Hacker News functions from your Python code. They return plain dicts and lists.
- top_stories(limit=30) -> list of stories on the front page, in rank order
- new_stories(limit=30), best_stories(limit=30) -> same shape
- get_items(ids) -> list of stories or comments for up to 100 ids (fetched in parallel); deleted items are skipped
- get_comments(story_id, limit=50) -> flat list of comments, each with a "depth" (0 = top-level), oldest threads first
- get_user(username) -> {"id", "karma", "created", "about"}
- search(query, days=7, limit=20) -> stories matching the text from the last N days, best match first
- post_digest(title, body) -> posts a markdown digest to the team channel. When asked to post, call it
  directly from your code: the app pauses the code and asks the user to approve, so don't ask for confirmation
  in chat first. If they deny it, the call raises PermissionError.
A story looks like {"id", "title", "url", "domain", "score", "by", "time", "comments", "text"}.
A comment looks like {"id", "by", "time", "text", "parent"}, plus "depth" when it comes from get_comments().
"url", "domain", "by" and "time" can be None.
Prefer one script that fetches and combines everything, over many small runs."""

_cache: dict[str, tuple[float, object]] = {}  # url -> (expires_at, data)
_cache_lock = threading.Lock()
_pool = ThreadPoolExecutor(max_workers=16)
_requests = threading.local()


def _fetch(url: str) -> tuple[object, bool]:
    """Return (data, came_from_network). Safe to call from worker threads."""
    now = time.monotonic()
    with _cache_lock:
        hit = _cache.get(url)
        if hit and hit[0] > now:
            return hit[1], False
    req = urllib.request.Request(url, headers={"User-Agent": "strands-monty-playground"})
    with urllib.request.urlopen(req, timeout=TIMEOUT_SECS) as resp:
        data = json.load(resp)
    with _cache_lock:
        if len(_cache) > 20_000:  # keep a long-running server's memory bounded
            _cache.clear()
        _cache[url] = (now + CACHE_SECS, data)
    return data, True


def _count(n: int) -> None:
    _requests.count = getattr(_requests, "count", 0) + n


def _get_json(url: str):
    data, fetched = _fetch(url)
    _count(fetched)
    return data


def take_request_count() -> int:
    """HTTP requests made on this thread since the last call (cache hits don't count)."""
    count = getattr(_requests, "count", 0)
    _requests.count = 0
    return count


def _iso(ts: int | None) -> str | None:
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%d %H:%M UTC") if ts else None


def _clean(text: str | None) -> str:
    if not text:
        return ""
    text = re.sub(r"<p>", "\n\n", text)
    text = html.unescape(re.sub(r"<[^>]+>", "", text)).strip()
    return text if len(text) <= MAX_TEXT else text[:MAX_TEXT] + "…"


def _domain(url: str | None) -> str | None:
    if not url:
        return None
    host = urllib.parse.urlparse(url).netloc.lower()
    return host.removeprefix("www.") or None


def _shape(item: dict | None) -> dict | None:
    if not item or item.get("deleted") or item.get("dead"):
        return None
    if item.get("type") == "comment":
        return {
            "id": item["id"],
            "by": item.get("by"),
            "time": _iso(item.get("time")),
            "text": _clean(item.get("text")),
            "parent": item.get("parent"),
        }
    return {
        "id": item["id"],
        "title": item.get("title"),
        "url": item.get("url"),
        "domain": _domain(item.get("url")),
        "score": item.get("score", 0),
        "by": item.get("by"),
        "time": _iso(item.get("time")),
        "comments": item.get("descendants", 0),
        "text": _clean(item.get("text")),
    }


def _fetch_raw(ids: list[int]) -> list[dict | None]:
    results = list(_pool.map(lambda i: _fetch(f"{FIREBASE}/item/{int(i)}.json"), ids))
    _count(sum(fetched for _, fetched in results))  # counted here: worker threads have their own locals
    return [item for item, _ in results]


def get_items(ids: list[int]) -> list[dict]:
    ids = list(ids)[:MAX_BATCH]
    return [shaped for shaped in map(_shape, _fetch_raw(ids)) if shaped]


def _story_list(feed: str, limit: int) -> list[dict]:
    ids = _get_json(f"{FIREBASE}/{feed}.json")[: max(1, min(int(limit), MAX_BATCH))]
    return get_items(ids)


def top_stories(limit: int = 30) -> list[dict]:
    return _story_list("topstories", limit)


def new_stories(limit: int = 30) -> list[dict]:
    return _story_list("newstories", limit)


def best_stories(limit: int = 30) -> list[dict]:
    return _story_list("beststories", limit)


def get_comments(story_id: int, limit: int = 50) -> list[dict]:
    limit = max(1, min(int(limit), 200))
    story = _get_json(f"{FIREBASE}/item/{int(story_id)}.json") or {}
    comments: list[dict] = []
    level, depth = list(story.get("kids", [])), 0
    while level and len(comments) < limit:
        next_level = []
        for raw in _fetch_raw(level[: limit - len(comments)]):
            shaped = _shape(raw)
            if shaped:
                comments.append({**shaped, "depth": depth})
                next_level.extend(raw.get("kids", []))
        level, depth = next_level, depth + 1
    return comments


def get_user(username: str) -> dict:
    user = _get_json(f"{FIREBASE}/user/{urllib.parse.quote(str(username))}.json")
    if not user:
        raise LookupError(f"no Hacker News user named {username!r}")
    return {
        "id": user["id"],
        "karma": user.get("karma", 0),
        "created": _iso(user.get("created")),
        "about": _clean(user.get("about")),
    }


def search(query: str, days: int = 7, limit: int = 20) -> list[dict]:
    since = int(time.time()) - int(days) * 86400
    params = urllib.parse.urlencode(
        {
            "query": query,
            "tags": "story",
            "numericFilters": f"created_at_i>{since}",
            "hitsPerPage": max(1, min(int(limit), 100)),
        }
    )
    hits = _get_json(f"{ALGOLIA}/search?{params}")["hits"]
    return [
        {
            "id": int(hit["objectID"]),
            "title": hit.get("title"),
            "url": hit.get("url"),
            "domain": _domain(hit.get("url")),
            "score": hit.get("points", 0),
            "by": hit.get("author"),
            "time": _iso(hit.get("created_at_i")),
            "comments": hit.get("num_comments", 0),
            "text": _clean(hit.get("story_text")),
        }
        for hit in hits
    ]


def make_functions(channel: list[dict]) -> dict:
    """Host functions for one conversation. post_digest appends to that conversation's channel."""

    def post_digest(title: str, body: str) -> str:
        channel.append({"title": str(title), "body": str(body), "time": _iso(int(time.time()))})
        return f"Posted {title!r} to the team channel."

    return {
        "top_stories": top_stories,
        "new_stories": new_stories,
        "best_stories": best_stories,
        "get_items": get_items,
        "get_comments": get_comments,
        "get_user": get_user,
        "search": search,
        "post_digest": post_digest,
    }


# Calls that pause the sandbox until the user approves or denies them in the UI.
NEEDS_APPROVAL = {"post_digest"}


# Type stubs for Monty's type checker, so code that calls these functions wrongly is rejected before it runs.
TYPE_STUBS = '''
from typing import TypedDict

class Story(TypedDict):
    id: int
    title: str
    url: str | None
    domain: str | None
    score: int
    by: str | None
    time: str | None
    comments: int
    text: str

class Comment(TypedDict):
    id: int
    by: str | None
    time: str | None
    text: str
    parent: int

class ThreadComment(Comment):
    depth: int

class User(TypedDict):
    id: str
    karma: int
    created: str | None
    about: str

def top_stories(limit: int = 30) -> list[Story]: ...
def new_stories(limit: int = 30) -> list[Story]: ...
def best_stories(limit: int = 30) -> list[Story]: ...
def get_items(ids: list[int]) -> list[Story | Comment]: ...
def get_comments(story_id: int, limit: int = 50) -> list[ThreadComment]: ...
def get_user(username: str) -> User: ...
def search(query: str, days: int = 7, limit: int = 20) -> list[Story]: ...
def post_digest(title: str, body: str) -> str: ...
'''
