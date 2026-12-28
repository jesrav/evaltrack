"""Each block builder gives the stored form of its block, and refuses what no
page could draw."""

import pytest

from evaltrack.views import View, blocks


def test_markdown() -> None:
    assert blocks.markdown("**hi**") == {"type": "markdown", "text": "**hi**"}


def test_key_value_keeps_the_order_of_its_pairs() -> None:
    block = blocks.key_value({"Plan": "pro", "Age": 3})
    assert block == {
        "type": "key_value",
        "items": [{"label": "Plan", "value": "pro"}, {"label": "Age", "value": 3}],
    }


def test_table() -> None:
    block = blocks.table(["field", "value"], rows=[("a", 1), ("b", 2)])
    assert block == {
        "type": "table",
        "columns": ["field", "value"],
        "rows": [["a", 1], ["b", 2]],
    }


def test_table_refuses_a_row_of_the_wrong_length() -> None:
    with pytest.raises(ValueError, match="row 1 has 1 cells, and the table has 2"):
        blocks.table(["a", "b"], rows=[(1, 2), (3,)])


def test_code_carries_a_language_only_when_given() -> None:
    assert blocks.code("select 1") == {"type": "code", "text": "select 1"}
    assert blocks.code("select 1", language="sql")["language"] == "sql"


def test_chat_keeps_the_role_and_content_of_each_message() -> None:
    block = blocks.chat([{"role": "user", "content": "hi", "timestamp": 1}])
    assert block == {"type": "chat", "messages": [{"role": "user", "content": "hi"}]}


def test_chat_refuses_a_message_without_a_role() -> None:
    with pytest.raises(ValueError, match="message 0 needs a 'role' and a 'content'"):
        blocks.chat([{"content": "hi"}])


def test_badge_defaults_to_a_neutral_tone() -> None:
    assert blocks.badge("refund") == {
        "type": "badge",
        "text": "refund",
        "tone": "neutral",
    }


def test_badge_refuses_an_unknown_tone() -> None:
    with pytest.raises(ValueError, match="not 'loud'"):
        blocks.badge("refund", tone="loud")  # pyright: ignore[reportArgumentType]


def test_section_holds_blocks_and_can_start_folded() -> None:
    block = blocks.section("Trace", blocks=[blocks.markdown("x")], collapsed=True)
    assert block == {
        "type": "section",
        "title": "Trace",
        "blocks": [{"type": "markdown", "text": "x"}],
        "collapsed": True,
    }


def test_text_that_is_not_a_str_is_refused() -> None:
    with pytest.raises(TypeError, match="markdown text must be a str, not int"):
        blocks.markdown(3)  # pyright: ignore[reportArgumentType]


def test_steps_hold_each_step_with_what_is_known_of_it() -> None:
    block = blocks.steps(
        [
            blocks.step("tool_call", title="search(q)", tokens=58, collapsed=True),
            blocks.step("model", title="Model", blocks=[blocks.markdown("hi")]),
        ]
    )
    assert block == {
        "type": "steps",
        "steps": [
            {
                "kind": "tool_call",
                "title": "search(q)",
                "blocks": [],
                "collapsed": True,
                "tokens": 58,
            },
            {
                "kind": "model",
                "title": "Model",
                "blocks": [{"type": "markdown", "text": "hi"}],
                "collapsed": False,
            },
        ],
    }


def test_steps_refuse_a_step_without_a_title() -> None:
    with pytest.raises(ValueError, match="step 0 needs a 'kind' and a 'title'"):
        blocks.steps([{"kind": "model"}])


def test_a_table_cell_can_be_a_badge() -> None:
    status = blocks.badge("exceeds", tone="warn")
    view = View(blocks=[blocks.table(["status", "rule"], rows=[[status, "2.5 m"]])])
    assert view.model_dump(mode="json")["blocks"][0]["rows"] == [
        [{"type": "badge", "text": "exceeds", "tone": "warn"}, "2.5 m"]
    ]
