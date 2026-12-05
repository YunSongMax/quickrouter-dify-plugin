import json
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from email.utils import format_datetime
from unittest.mock import patch

import httpx
import pytest
from dify_plugin import DifyPluginEnv
from dify_plugin.core.plugin_registration import PluginRegistration
from dify_plugin.entities.model import ModelType
from dify_plugin.entities.model.message import UserPromptMessage
from dify_plugin.errors.model import InvokeAuthorizationError, InvokeBadRequestError, InvokeRateLimitError

import quickrouter_api as api
from models import pricing
from test_provider import CREDENTIALS, MODEL, TOOL_MODEL, frame, mock_http, sse


FALLBACK = TOOL_MODEL
COUNTS = {"prompt_tokens": 1500, "completion_tokens": 250, "total_tokens": 1750}


def rates(*entries):
    return [
        {"group": name, "ratio": ratio, "inputUsd": incoming, "outputUsd": outgoing}
        for name, ratio, incoming, outgoing in entries
    ]


CATALOG = {"success": True, "catalog": [
    {"id": MODEL, "groups": rates(("primary", 1, 20, 40))},
    {"id": FALLBACK, "groups": rates(("value", 0.6, 1, 3), ("standard", 1.05, 2, 6))},
]}


def reply(model, *, stream=False):
    if stream:
        return sse(frame({"content": "OK"}, "stop", model=model), {"choices": [], "usage": COUNTS, "model": model})
    return httpx.Response(200, json={"choices": [{"message": {"content": "OK"}}], "usage": COUNTS})


@pytest.fixture(scope="module")
def model():
    registration = PluginRegistration(DifyPluginEnv())
    return registration.models_mapping["quickrouter"][2].get_instance(ModelType.LLM)


def invoke(model, stream=False, params=None, pricing_group=None):
    return model.invoke(MODEL, {**CREDENTIALS, "pricing_group": pricing_group}, [
        UserPromptMessage(content="Reply OK"),
    ], model_parameters=params, stream=stream)


def test_rate_limit_uses_retry_after_and_never_forwards_local_options(model):
    requests = []

    def handler(request):
        body = json.loads(request.content)
        assert {"fallback_model", "max_retries", "pricing_group"}.isdisjoint(body)
        requests.append(body["model"])
        if len(requests) == 1:
            return httpx.Response(429, headers={"Retry-After": "2"})
        return reply(body["model"])

    with mock_http(handler), patch.object(api, "sleep") as sleep:
        assert list(invoke(model, params={"max_retries": 1, "fallback_model": FALLBACK}))[-1].delta.message.content == "OK"
    assert requests == [MODEL, MODEL]
    sleep.assert_called_once_with(2.0)


@pytest.mark.parametrize("status,error", [(400, InvokeBadRequestError), (401, InvokeAuthorizationError), (403, InvokeAuthorizationError)])
def test_permanent_errors_never_retry_or_fall_back(model, status, error):
    requests = []

    def handler(request):
        requests.append(json.loads(request.content)["model"])
        return httpx.Response(status, headers={"Retry-After": "2"})

    with mock_http(handler), patch.object(api, "sleep") as sleep, pytest.raises(error):
        list(invoke(model, params={"fallback_model": FALLBACK}))
    assert requests == [MODEL]
    sleep.assert_not_called()


@pytest.mark.parametrize("stream", [False, True])
def test_primary_503_recovers_on_fallback_after_default_retries(model, stream):
    requests = []

    def handler(request):
        body = json.loads(request.content)
        requests.append(body["model"])
        if body["model"] == MODEL:
            assert body["max_completion_tokens"] == 32
            return httpx.Response(503)
        assert body["max_tokens"] == 32
        assert "max_completion_tokens" not in body
        return reply(body["model"], stream=stream)

    with mock_http(handler, lambda _: httpx.Response(200, json=CATALOG)), patch.object(api, "sleep") as sleep:
        chunks = list(invoke(model, stream=stream, params={"max_tokens": 32, "fallback_model": FALLBACK}, pricing_group="value"))
    assert requests == [MODEL, MODEL, MODEL, FALLBACK]
    assert [call.args[0] for call in sleep.call_args_list] == [0.5, 1.0]
    assert {chunk.model for chunk in chunks} == {FALLBACK}
    assert "".join(chunk.delta.message.content for chunk in chunks) == "OK"
    usage = chunks[-1].delta.usage
    assert (usage.prompt_unit_price, usage.completion_unit_price) == (Decimal("1"), Decimal("3"))
    assert usage.total_price == Decimal("0.00225")


def test_http_500_falls_back_without_retrying_primary(model):
    requests = []

    def handler(request):
        selected = json.loads(request.content)["model"]
        requests.append(selected)
        return httpx.Response(500) if selected == MODEL else reply(selected)

    with mock_http(handler), patch.object(api, "sleep") as sleep:
        assert list(invoke(model, params={"fallback_model": FALLBACK}))[-1].model == FALLBACK
    assert requests == [MODEL, FALLBACK]
    sleep.assert_not_called()


def test_connect_timeout_is_retried_then_falls_back(model):
    requests = []

    def handler(request):
        selected = json.loads(request.content)["model"]
        requests.append(selected)
        if selected == MODEL:
            raise httpx.ConnectTimeout("untrusted detail")
        return reply(selected)

    with mock_http(handler), patch.object(api, "sleep"):
        assert list(invoke(model, params={"max_retries": 1, "fallback_model": FALLBACK}))[-1].model == FALLBACK
    assert requests == [MODEL, MODEL, FALLBACK]


@pytest.mark.parametrize("partial", [False, True])
def test_stream_disconnect_only_recovers_before_a_chunk(model, partial):
    requests = []
    closed = []

    class Interrupted(httpx.SyncByteStream):
        def __iter__(self):
            delta = {"content": "partial"} if partial else {"role": "assistant"}
            yield ("data: " + json.dumps(frame(delta)) + "\n\n").encode()
            raise httpx.ReadTimeout("untrusted detail")

        def close(self):
            closed.append(True)

    def handler(request):
        selected = json.loads(request.content)["model"]
        requests.append(selected)
        if selected == MODEL:
            return httpx.Response(200, headers={"content-type": "text/event-stream"}, stream=Interrupted())
        assert closed == [True]
        return reply(selected, stream=True)

    with mock_http(handler), patch.object(api, "sleep") as sleep:
        chunks = model._invoke(MODEL, CREDENTIALS, [UserPromptMessage(content="OK")],
                               {"fallback_model": FALLBACK, "max_retries": int(partial)}, stream=True)
        if partial:
            assert next(chunks).delta.message.content == "partial"
            with pytest.raises(api.ConnectionError, match="interrupted") as error:
                next(chunks)
            assert "untrusted detail" not in str(error.value)
        else:
            assert list(chunks)[-1].model == FALLBACK
    sleep.assert_not_called()
    assert requests == ([MODEL] if partial else [MODEL, FALLBACK])
    assert closed == [True]


def test_retry_after_outside_wait_budget_prevents_gateway_replay(model):
    requests = []

    def handler(request):
        requests.append(json.loads(request.content)["model"])
        return httpx.Response(429, headers={"Retry-After": "30"})

    with mock_http(handler), patch.object(api, "sleep") as sleep, pytest.raises(InvokeRateLimitError):
        list(invoke(model, params={"fallback_model": FALLBACK}))
    assert requests == [MODEL]
    sleep.assert_not_called()


def test_retry_after_supports_http_date_and_invalid_values():
    now = datetime(2026, 12, 5, tzinfo=timezone.utc)
    with patch.object(api, "datetime") as clock:
        clock.now.return_value = now
        assert api.retry_after_seconds(format_datetime(now + timedelta(seconds=4), usegmt=True)) == 4
        assert api.retry_after_seconds(format_datetime(now - timedelta(seconds=1), usegmt=True)) == 0
    assert api.retry_after_seconds("invalid") == 0


def test_disabled_and_same_model_fallback_do_not_replay(model):
    with mock_http(lambda _: httpx.Response(429)), patch.object(api, "sleep") as sleep:
        for fallback in (" ", MODEL):
            with pytest.raises(InvokeRateLimitError):
                list(invoke(model, params={"fallback_model": fallback, "max_retries": 0}))
    sleep.assert_not_called()


@pytest.mark.parametrize("retries", [-1, 4, True, 1.5])
def test_invalid_retry_parameters_fail_before_network(model, retries):
    with mock_http(lambda _: pytest.fail("Unexpected request")), pytest.raises(api.RequestError):
        model._invoke(MODEL, CREDENTIALS, [], {"max_retries": retries}, stream=False)


def test_catalog_parses_public_rates_and_reloads_after_ttl():
    timestamp = [100.0]
    catalog_requests = []

    def published(request):
        catalog_requests.append(str(request.url))
        return httpx.Response(200, json=CATALOG)

    with mock_http(lambda _: pytest.fail("Unexpected chat request"), published), patch.object(
        pricing, "monotonic", side_effect=lambda: timestamp[0],
    ):
        assert pricing.catalog.rates(FALLBACK) == (Decimal(2), Decimal(6))
        assert pricing.catalog.rates(FALLBACK, " value ") == (Decimal(1), Decimal(3))
        assert pricing.catalog.rates(FALLBACK, "unknown") is None
        assert pricing.catalog.rates("unknown") is None
        timestamp[0] += 299
        assert pricing.catalog.rates(FALLBACK) == (Decimal(2), Decimal(6))
        assert len(catalog_requests) == 1
        timestamp[0] += 1
        assert pricing.catalog.rates(FALLBACK) == (Decimal(2), Decimal(6))
        assert len(catalog_requests) == 2


def test_catalog_skips_malformed_and_nonfinite_groups():
    invalid = {"id": MODEL, "groups": rates(("bad", 1, "NaN", 1), ("negative", -1, 1, 1), ("overflow", 1, "1e99999999", 1))}
    assert pricing.parse_catalog({"success": True, "catalog": [None, invalid]}) == {}
    assert pricing.parse_catalog({"success": False, "catalog": CATALOG["catalog"]}) == {}


def test_usage_from_public_catalog_sets_dify_usd_fields(model):
    with mock_http(lambda _: reply(MODEL), lambda _: httpx.Response(200, json=CATALOG)):
        usage = list(invoke(model))[-1].delta.usage
    assert usage.currency == "USD"
    assert usage.total_tokens == 1750
    assert usage.prompt_unit_price == Decimal(20)
    assert usage.completion_unit_price == Decimal(40)
    assert usage.prompt_price_unit == usage.completion_price_unit == Decimal("0.000001")
    assert usage.prompt_price == Decimal("0.03")
    assert usage.completion_price == Decimal("0.01")
    assert usage.total_price == Decimal("0.04")


@pytest.mark.parametrize("stream", [False, True])
def test_pricing_timeout_degrades_to_zero_usd_without_losing_output(model, stream):
    attempts = []

    def timed_out(request):
        attempts.append(str(request.url))
        raise httpx.ReadTimeout("untrusted detail")

    with mock_http(lambda _: reply(MODEL, stream=stream), timed_out):
        for _ in range(2):
            chunks = list(invoke(model, stream=stream))
            assert "".join(chunk.delta.message.content for chunk in chunks) == "OK"
            usage = chunks[-1].delta.usage
            assert usage.prompt_tokens == 1500 and usage.completion_tokens == 250
            assert usage.currency == "USD"
            assert usage.prompt_unit_price == usage.completion_unit_price == usage.total_price == Decimal(0)
    assert attempts == [pricing.CATALOG_URL]
