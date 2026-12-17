from types import SimpleNamespace as NS

import pytest

from agents import research


class FakeClient:
    def __init__(self, replies):
        self.replies = list(replies)
        self.seen = []
        self.messages = self

    def create(self, **kwargs):
        self.seen.append(list(kwargs["messages"]))
        return self.replies.pop(0)


def text(value):
    return NS(stop_reason="end_turn", content=[NS(type="text", text=value)])


def search(query="refunds"):
    block = NS(type="tool_use", id="t1", name="search", input={"query": query})
    return NS(stop_reason="tool_use", content=[block])


def test_tool_result_reaches_the_model():
    client = FakeClient([search(), text("five days")])
    assert research.answer(client, "How long do refunds take?") == "five days"
    assert "within five days" in client.seen[1][-1]["content"][0]["content"]


def test_stops_at_the_turn_limit():
    client = FakeClient([search() for _ in range(research.MAX_TURNS + 1)])
    with pytest.raises(research.AgentStopped, match="no answer"):
        research.answer(client, "?")
    assert len(client.seen) == research.MAX_TURNS


def test_cut_off_reply_is_an_error():
    cut = NS(stop_reason="max_tokens", content=[NS(type="text", text="five")])
    with pytest.raises(research.AgentStopped, match="max_tokens"):
        research.answer(FakeClient([cut]), "?")
