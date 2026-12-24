from types import SimpleNamespace

import pytest

from payments import checkout, gateway

ORDER = checkout.Order(id=41, customer_id="cus_9", total_cents=1250)


def answer(status, body):
    return SimpleNamespace(status_code=status, json=lambda: body)


class ScriptedHttp:
    """Plays back one scripted outcome per request and records what was sent."""

    def __init__(self, *outcomes):
        self.outcomes = list(outcomes)
        self.sent = []

    def post(self, path, json, headers, timeout):
        self.sent.append({"path": path, "json": json, "headers": headers})
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    pauses = []
    monkeypatch.setattr(checkout.time, "sleep", pauses.append)
    return pauses


def test_a_charge_that_succeeds_is_made_once():
    http = ScriptedHttp(answer(200, {"id": "ch_1"}))
    assert checkout.pay(http, ORDER) == "ch_1"
    assert [s["json"] for s in http.sent] == [
        {"customer": "cus_9", "amount": 1250, "currency": "eur"}
    ]


def test_a_processor_error_is_tried_again(no_sleep):
    http = ScriptedHttp(answer(503, {}), TimeoutError(), answer(200, {"id": "ch_2"}))
    assert checkout.pay(http, ORDER) == "ch_2"
    assert len(http.sent) == 3
    assert no_sleep == [0.5, 1.0]


def test_every_attempt_carries_the_orders_key():
    http = ScriptedHttp(TimeoutError(), answer(502, {}), answer(200, {"id": "ch_3"}))
    checkout.pay(http, ORDER)
    assert [s["headers"] for s in http.sent] == [{"Idempotency-Key": "order-41"}] * 3


def test_it_gives_up_after_three_attempts():
    http = ScriptedHttp(answer(500, {}), answer(500, {}), answer(500, {}))
    with pytest.raises(gateway.GatewayError, match="processor error 500"):
        checkout.pay(http, ORDER)
    assert len(http.sent) == 3


def test_a_declined_charge_is_not_tried_again(no_sleep):
    http = ScriptedHttp(answer(402, {"reason": "insufficient_funds"}))
    with pytest.raises(gateway.Declined, match="insufficient_funds"):
        checkout.pay(http, ORDER)
    assert len(http.sent) == 1
    assert no_sleep == []
