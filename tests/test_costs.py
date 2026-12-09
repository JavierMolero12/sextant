from types import SimpleNamespace

import pytest

from sextant.costs import ScanUsage


def response(model="claude-sonnet-5-5", inp=0, out=0, write=0, read=0):
    usage = SimpleNamespace(
        input_tokens=inp,
        output_tokens=out,
        cache_creation_input_tokens=write,
        cache_read_input_tokens=read,
    )
    return SimpleNamespace(model=model, usage=usage)


def test_tokens_add_up_across_the_responses_of_a_scan():
    usage = ScanUsage()
    usage.add(response(inp=1000, out=200, write=3000))
    usage.add(response(inp=500, out=100, read=3000))

    assert usage.to_dict()["input_tokens"] == 1500
    assert usage.to_dict()["output_tokens"] == 300
    assert usage.to_dict()["cache_write_tokens"] == 3000
    assert usage.to_dict()["cache_read_tokens"] == 3000
    assert usage.to_dict()["requests"] == 2


def test_cost_uses_the_price_of_the_model_that_answered():
    # Sonnet 5.5: 2 USD in, 10 out, 0.10 cache read, cache write 1.25 x input (per 1M tokens).
    usage = ScanUsage()
    usage.add(response(inp=1_000_000, out=1_000_000, write=1_000_000, read=1_000_000))

    assert usage.to_dict()["cost_usd"] == pytest.approx(2 + 10 + 2.5 + 0.10)
    assert usage.to_dict()["models"] == ["claude-sonnet-5-5"]


def test_a_fallback_model_is_priced_at_its_own_rate():
    usage = ScanUsage()
    usage.add(response(model="claude-sonnet-5-5", inp=1_000_000))
    usage.add(response(model="claude-opus-5-5", inp=1_000_000))

    assert usage.to_dict()["cost_usd"] == pytest.approx(2 + 4)
    assert usage.to_dict()["models"] == ["claude-sonnet-5-5", "claude-opus-5-5"]


def test_an_unknown_model_gives_an_unknown_cost_not_a_guess():
    usage = ScanUsage()
    usage.add(response(model="claude-futuro-9", inp=1000))

    assert usage.to_dict()["cost_usd"] is None
    assert usage.to_dict()["input_tokens"] == 1000


def test_a_response_without_usage_counts_the_request_only():
    usage = ScanUsage()
    usage.add(SimpleNamespace(model="claude-sonnet-5-5"))

    assert usage.to_dict()["requests"] == 1
    assert usage.to_dict()["input_tokens"] == 0
    assert usage.to_dict()["cost_usd"] == 0
