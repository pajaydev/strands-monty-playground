"""The Hacker News functions' docs and type stubs match what they really return."""

import pytest
from pydantic_monty import Monty, MontyTypingError

from lab import hn

STORY = {"id": 1, "type": "story", "title": "Hi", "url": "https://www.example.com/x", "score": 5,
         "by": "pg", "time": 1_700_000_000, "descendants": 2}
COMMENT = {"id": 2, "type": "comment", "by": "pg", "time": 1_700_000_000, "text": "<p>hello &amp; bye", "parent": 1}


def test_shapes_match_the_stub_keys():
    assert set(hn._shape(STORY)) == {"id", "title", "url", "domain", "score", "by", "time", "comments", "text"}
    assert set(hn._shape(COMMENT)) == {"id", "by", "time", "text", "parent"}  # no "depth" from get_items
    assert hn._shape(STORY)["domain"] == "example.com"
    assert hn._shape(COMMENT)["text"] == "hello & bye"
    assert hn._shape({**STORY, "by": None, "time": None})["time"] is None  # nullable, as the stubs say


def test_deleted_items_are_skipped():
    assert hn._shape({**STORY, "deleted": True}) is None


def test_function_names_match_the_stubs():
    for name in hn.make_functions([]):
        assert f"def {name}(" in hn.TYPE_STUBS
        assert f"- {name}(" in hn.API_DOCS or f", {name}(" in hn.API_DOCS


@pytest.mark.parametrize("code, ok", [
    ('[c["depth"] for c in get_comments(1)]', True),
    ('s = top_stories(3)[0]\ns["title"].upper()', True),
    ('top_stories(limit="ten")', False),
    ('s = top_stories(3)[0]\nlen(s["by"])', False),  # by can be None
    ('get_user("pg")["karam"]', False),
])
def test_type_stubs_catch_mistakes(code, ok):
    with Monty() as pool, pool.checkout(type_check=True, type_check_stubs=hn.TYPE_STUBS) as session:
        if ok:
            session.feed_start(code)
        else:
            with pytest.raises(MontyTypingError):
                session.feed_start(code)
