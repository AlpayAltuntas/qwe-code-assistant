import pytest

from router import cascade


@pytest.fixture(autouse=True)
def no_models(monkeypatch):
    """Any test that reaches a later stage must stub it explicitly."""

    def unexpected(*args):
        raise AssertionError("escalated further than expected")

    monkeypatch.setattr(cascade, "_stage1", unexpected)
    monkeypatch.setattr(cascade, "_stage2", unexpected)


@pytest.mark.parametrize(
    "message",
    ["what does BGM+380 mean?", "explain ZUGFeRD", "ST*810*0001", "<ubl:Invoice xmlns='x'>", "e-Fatura nedir?"],
)
def test_strong_signal_activates_without_a_model(message):
    decision = cascade.route(message)
    assert (decision.activated, decision.domain, decision.stage) == (True, "edi", 1)


@pytest.mark.parametrize("message", ["edit this file immediately", "make it public", "sort a list"])
def test_unrelated_messages_stay_general(message):
    assert not cascade.route(message).activated


def test_weak_signal_uses_similarity(monkeypatch):
    monkeypatch.setattr(cascade, "_stage1", lambda *a: (0.8, ["c1"]))
    decision = cascade.route("help with edi")
    assert (decision.activated, decision.stage) == (True, 2)


@pytest.mark.parametrize(
    "reply, activated",
    [(("edi", 0.9, []), True), (("edi", 0.1, []), False), (("general", 0.9, []), False)],
)
def test_ambiguous_signal_falls_back_to_classifier(monkeypatch, reply, activated):
    monkeypatch.setattr(cascade, "_stage1", lambda *a: (0.1, []))
    monkeypatch.setattr(cascade, "_stage2", lambda *a: reply)
    assert cascade.route("help with edi").activated is activated


def test_override_wins():
    assert cascade.route("sort a list", override="edi").activated
    assert not cascade.route("explain ZUGFeRD", override="general").activated
    with pytest.raises(ValueError):
        cascade.route("x", override="other")
