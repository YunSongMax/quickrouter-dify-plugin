import json
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree

import httpx
import yaml
from dify_plugin import DifyPluginEnv
from dify_plugin.core.plugin_registration import PluginRegistration
from dify_plugin.entities.model import ModelType
from dify_plugin.entities.model.message import (
    AssistantPromptMessage, ImagePromptMessageContent, PromptMessageTool,
    TextPromptMessageContent, ToolPromptMessage, UserPromptMessage,
)
from dify_plugin.errors.model import CredentialsValidateFailedError, InvokeAuthorizationError

import quickrouter_api as api
from models import pricing
from models.llm.llm import response_format


ROOT = Path(__file__).resolve().parents[1]
KEY = "unit-test-fixture"
CREDENTIALS = {"api_key": KEY}
MODEL = "gpt-6.2-sol"
TOOL_MODEL = "gemini-4-carbon"
EXAMPLE_SCHEMA = {
    "type": "object", "properties": {"status": {"type": "string"}},
    "required": ["status"], "additionalProperties": False,
}
GPT_PRESETS = ("gpt-6.2-astra", MODEL, "gpt-6.1-terra")
CLAUDE_PRESETS = ("claude-opus-5-5", "claude-fable-5-2", "claude-sonnet-5-5", "claude-haiku-5-5")
GEMINI_PRESETS = (TOOL_MODEL, "gemini-4-hydrogen", "gemini-4-neon")
DEEPSEEK_PRESETS = ("deepseek-v4.1-flash", "deepseek-v4-pro")
GROK_PRESETS = ("grok-4.7",)
PRESETS = GPT_PRESETS + CLAUDE_PRESETS + GEMINI_PRESETS + DEEPSEEK_PRESETS + GROK_PRESETS
CLIENT = httpx.Client


@contextmanager
def mock_http(handler, pricing_handler=None):
    def dispatch(request):
        if str(request.url) == pricing.CATALOG_URL:
            assert "authorization" not in request.headers
            assert request.method == "GET" and not request.content
            return pricing_handler(request) if pricing_handler else httpx.Response(503)
        return handler(request)

    with patch.object(api.httpx, "Client", side_effect=lambda **kw: CLIENT(
        **kw, transport=httpx.MockTransport(dispatch),
    )), patch.object(pricing, "catalog", pricing.PricingCatalog()):
        yield


def yaml_at(relative):
    return yaml.safe_load((ROOT / relative).read_text())


def sse(*frames, done=True):
    lines = "".join("data: " + json.dumps(frame, ensure_ascii=False) + "\n\n" for frame in frames)
    if done:
        lines += "data: [DONE]\n\n"
    return httpx.Response(200, text=": heartbeat\n\n" + lines, headers={"Content-Type": "text/event-stream; charset=utf-8"})


def frame(delta, reason=None, *, model=MODEL):
    return {"model": model, "choices": [{"index": 0, "delta": delta, "finish_reason": reason}]}


class ProviderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.registration = PluginRegistration(DifyPluginEnv())
        cls.provider = cls.registration.models_mapping["quickrouter"][1]

    def test_manifest_and_sdk_registration(self):
        manifest = yaml_at("manifest.yaml")
        self.assertEqual((manifest["type"], manifest["author"], manifest["name"]), ("plugin", "yunsongmax", "quickrouter"))
        self.assertEqual(manifest["version"], "0.0.1")
        self.assertEqual(manifest["meta"]["runner"]["version"], "3.12")
        for field in ("label", "description"):
            self.assertEqual(set(manifest[field]), {"en_US", "zh_Hans"})
        self.assertTrue((ROOT / manifest["privacy"]).is_file())
        icon = ElementTree.parse(ROOT / "_assets" / manifest["icon"]).getroot()
        self.assertEqual(icon.attrib["viewBox"], "0 0 192 192")
        self.assertTrue(all(element.tag.split("}")[-1] in {"svg", "path", "title"} for element in icon.iter()))
        self.assertEqual(manifest["network"]["domains"], [api.HOST, "quickrouter.ai"])
        provider = yaml_at(manifest["plugins"]["models"][0])
        self.assertEqual(set(provider["configurate_methods"]), {"predefined-model", "customizable-model"})
        credential = {field["variable"]: field for field in provider["provider_credential_schema"]["credential_form_schemas"]}
        self.assertTrue(credential["api_key"]["required"])
        self.assertEqual(credential["api_key"]["type"], "secret-input")
        self.assertFalse(credential["endpoint_url"]["required"])
        self.assertEqual(credential["endpoint_url"]["default"], api.BASE_URL)
        self.assertEqual(provider["help"]["url"]["en_US"], "https://api.quickrouter.ai/console/token")

    def test_all_13_presets_load_with_expected_capabilities(self):
        self.assertEqual(tuple(yaml_at("models/llm/_position.yaml")), PRESETS)
        paths = list((ROOT / "models/llm").glob("[!_]*.yaml"))
        self.assertCountEqual([path.stem for path in paths], PRESETS)
        self.assertCountEqual([yaml_at(path.relative_to(ROOT))["model"] for path in paths], PRESETS)
        factory = self.registration.models_mapping["quickrouter"][2]
        model = factory.get_instance(ModelType.LLM)
        self.assertCountEqual([item.model for item in model.predefined_models()], PRESETS)
        contexts = dict.fromkeys(GPT_PRESETS, 1050000) | dict.fromkeys(CLAUDE_PRESETS, 1000000)
        contexts |= dict.fromkeys(GEMINI_PRESETS + DEEPSEEK_PRESETS, 1048576) | dict.fromkeys(GROK_PRESETS, 500000)
        extended_tool_models = {TOOL_MODEL, "claude-opus-5-5", "deepseek-v4.1-flash", "grok-4.7"}
        for name in PRESETS:
            with self.subTest(model=name):
                schema = model.get_model_schema(name).model_dump(mode="json")
                self.assertEqual(schema["fetch_from"], "predefined-model")
                self.assertTrue(schema["label"]["en_US"])
                self.assertTrue(schema["label"]["zh_Hans"])
                self.assertEqual(schema["model_properties"], {"mode": "chat", "context_size": contexts[name]})
                expected = set()
                if name not in GPT_PRESETS:
                    expected.add("tool-call")
                if name in extended_tool_models:
                    expected.update(("stream-tool-call", "multi-tool-call"))
                if name not in DEEPSEEK_PRESETS:
                    expected.add("vision")
                if name in GPT_PRESETS + GEMINI_PRESETS:
                    expected.add("structured-output")
                self.assertEqual(set(schema["features"]), expected)
                rules = {rule["name"]: rule for rule in schema["parameter_rules"]}
                self.assertEqual(rules["max_tokens"]["max"], 8192)
                self.assertLessEqual(rules["max_tokens"]["default"], rules["max_tokens"]["max"])
                self.assertEqual("json_schema" in rules, "structured-output" in expected)
                self.assertEqual("response_format" in rules, "structured-output" in expected)
                self.assertEqual(rules["fallback_model"]["type"], "string")
                self.assertEqual(
                    tuple(rules["max_retries"][key] for key in ("min", "default", "max")), (0, 2, 3),
                )

    def test_provider_accepts_valid_models_list(self):
        def handler(request):
            self.assertEqual((request.method, str(request.url)), ("GET", api.BASE_URL + "/models"))
            self.assertEqual(request.headers["authorization"], "Bearer " + KEY)
            return httpx.Response(200, json={"data": [{"id": MODEL}]})

        with mock_http(handler):
            self.provider.validate_provider_credentials(CREDENTIALS)

    def test_provider_401_and_403_messages_do_not_leak(self):
        for code, detail in [(401, "active"), (403, "permissions")]:
            with self.subTest(code=code), mock_http(
                lambda _: httpx.Response(code, json={"error": KEY + " raw response"}),
            ):
                with self.assertRaisesRegex(CredentialsValidateFailedError, f"{code}.*{detail}") as error:
                    self.provider.validate_provider_credentials(CREDENTIALS)
                self.assertNotIn(KEY, str(error.exception))
                self.assertNotIn("raw response", str(error.exception))

    def test_redirect_is_never_followed(self):
        requests = []

        def handler(request):
            requests.append(str(request.url))
            return httpx.Response(307, headers={"Location": "https://untrusted.invalid/v1/models"})

        with mock_http(handler):
            with self.assertRaisesRegex(CredentialsValidateFailedError, "redirect"):
                self.provider.validate_provider_credentials(CREDENTIALS)
        self.assertEqual(requests, [api.BASE_URL + "/models"])

    def test_locked_endpoint_and_missing_key(self):
        for value in ("http://api.quickrouter.ai", "https://api.quickrouter.ai:8443", "https://other.invalid/v1",
                      "https://api.quickrouter.ai@other.invalid/v1", "https://api.quickrouter.ai/v1?x=1",
                      "https://other.invalid@api.quickrouter.ai", "https://api.quickrouter.ai/v2"):
            with self.subTest(value=value), self.assertRaises(api.RequestError):
                api.base_url(value)
        for value in ("", "  ", "https://api.quickrouter.ai", "https://api.quickrouter.ai:443/v1/"):
            self.assertEqual(api.base_url(value), api.BASE_URL)
        with mock_http(lambda _: self.fail("Invalid credentials made a request")):
            with self.assertRaisesRegex(CredentialsValidateFailedError, "API Key"):
                self.provider.validate_provider_credentials({"api_key": "bad\nkey"})


class InferenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        registration = PluginRegistration(DifyPluginEnv())
        cls.factory = registration.models_mapping["quickrouter"][2]

    def setUp(self):
        self.model = self.factory.get_instance(ModelType.LLM)
        self.prompt = [UserPromptMessage(content="Reply PONG")]

    def invoke(self, *, stream=False, model=MODEL, parameters=None, messages=None, tools=None, credentials=None):
        return self.model.invoke(
            model, credentials or CREDENTIALS, messages or self.prompt,
            model_parameters=parameters or {}, tools=tools, stream=stream,
        )

    def test_non_stream_with_usage_and_selected_request_fields(self):
        def handler(request):
            self.assertEqual(str(request.url), api.BASE_URL + "/chat/completions")
            data = json.loads(request.content)
            self.assertEqual(data["model"], MODEL)
            self.assertEqual(data["messages"], [{"role": "user", "content": "Reply PONG"}])
            self.assertEqual(data["max_completion_tokens"], 50)
            self.assertNotIn("unsupported_param", data)
            self.assertFalse(data["stream"])
            return httpx.Response(200, json={
                "model": MODEL, "choices": [{"message": {"content": "PONG"}}],
                "usage": {"prompt_tokens": 8, "completion_tokens": 2, "total_tokens": 10},
            })

        with mock_http(handler):
            result = next(self.invoke(parameters={"max_tokens": 50, "unsupported_param": True})).delta
        self.assertEqual(result.message.content, "PONG")
        self.assertEqual(result.usage.total_tokens, 10)

    def test_streaming_text_and_usage_only_final_frame(self):
        def handler(request):
            self.assertEqual(json.loads(request.content)["stream_options"], {"include_usage": True})
            return sse(frame({"role": "assistant"}), frame({"content": "你"}), frame({"content": "好"}, "stop"),
                       {"choices": [], "usage": {"prompt_tokens": 9, "completion_tokens": 2, "total_tokens": 11}})

        with mock_http(handler):
            result = list(self.invoke(stream=True))
        self.assertEqual("".join(chunk.delta.message.content for chunk in result), "你好")
        self.assertEqual(result[-1].delta.usage.total_tokens, 11)
        self.assertEqual(result[-1].delta.finish_reason, "stop")

    def test_all_presets_use_chat_completions_and_correct_token_field(self):
        def handler(request):
            self.assertEqual(str(request.url), api.BASE_URL + "/chat/completions")
            body = json.loads(request.content)
            name = body["model"]
            field = "max_completion_tokens" if name in GPT_PRESETS else "max_tokens"
            self.assertEqual({key: body[key] for key in ("max_tokens", "max_completion_tokens") if key in body}, {field: 128})
            return httpx.Response(200, json={"model": name, "choices": [{"message": {"content": "PONG"}}]})

        with mock_http(handler):
            for name in PRESETS:
                with self.subTest(model=name):
                    result = next(self.invoke(model=name, parameters={"max_tokens": 128}))
                    self.assertEqual(result.model, name)
                    self.assertEqual(result.delta.message.content, "PONG")

    def test_stream_tool_calls_are_interleaved_and_emitted_once(self):
        with mock_http(lambda _: sse(
            frame({"tool_calls": [
                {"index": 1, "id": "call_b", "function": {"name": "count", "arguments": '{"x":'}},
                {"index": 0, "id": "call_a", "function": {"name": "look", "arguments": '{"id":'}},
            ]}, model=TOOL_MODEL),
            frame({"tool_calls": [
                {"index": 0, "function": {"name": "up", "arguments": '"a"}'}},
                {"index": 1, "function": {"arguments": "2}"}},
            ]}, "tool_calls", model=TOOL_MODEL),
        )):
            chunks = list(self.invoke(stream=True, model=TOOL_MODEL))
        calls = [call for chunk in chunks for call in chunk.delta.message.tool_calls]
        self.assertEqual([(call.id, call.function.name, call.function.arguments) for call in calls], [
            ("call_a", "lookup", '{"id":"a"}'), ("call_b", "count", '{"x":2}'),
        ])
        self.assertEqual(chunks[-1].delta.finish_reason, "tool_calls")

    def test_non_stream_tool_definition_and_result_keep_ids(self):
        tool = PromptMessageTool(name="lookup", description="Read sample status", parameters=EXAMPLE_SCHEMA)
        call = {"id": "call_t", "type": "function", "function": {"name": "lookup", "arguments": '{"status":"ok"}'}}
        messages = [
            *self.prompt, AssistantPromptMessage(content=None, tool_calls=[call]),
            ToolPromptMessage(content="found", tool_call_id="call_t"),
        ]

        def handler(request):
            body = json.loads(request.content)
            self.assertEqual(body["tools"], [{"type": "function", "function": tool.model_dump()}])
            self.assertEqual(body["messages"][1]["tool_calls"], [call])
            self.assertEqual(body["messages"][2]["tool_call_id"], "call_t")
            return httpx.Response(200, json={"choices": [{"message": {"content": None, "tool_calls": [call]}}]})

        with mock_http(handler):
            result = next(self.invoke(model=TOOL_MODEL, tools=[tool], messages=messages)).delta
        self.assertEqual(result.message.tool_calls[0].model_dump(), call)

    def test_vision_inline_and_native_json_schema_request(self):
        image = ImagePromptMessageContent(format="png", mime_type="image/png", base64_data="AA==")
        messages = [UserPromptMessage(content=[TextPromptMessageContent(data="Inspect"), image])]

        def handler(request):
            body = json.loads(request.content)
            self.assertEqual(body["messages"][0]["content"], [
                {"type": "text", "text": "Inspect"},
                {"type": "image_url", "image_url": {"url": "data:image/png;base64,AA==", "detail": "low"}},
            ])
            self.assertEqual(body["response_format"], {"type": "json_schema", "json_schema": {
                "name": "check_status", "strict": True, "schema": EXAMPLE_SCHEMA,
            }})
            return httpx.Response(200, json={"choices": [{"message": {"content": '{"status":"ok"}'}}]})

        with mock_http(handler):
            result = next(self.invoke(messages=messages, parameters={
                "response_format": "json_schema",
                "json_schema": json.dumps({"name": "check_status", "schema": EXAMPLE_SCHEMA}),
            })).delta
        self.assertEqual(json.loads(result.message.content), {"status": "ok"})

    def test_url_only_picture_and_invalid_schema_are_rejected(self):
        picture = ImagePromptMessageContent(format="png", mime_type="image/png", url="https://example.invalid/test.png")
        with mock_http(lambda _: self.fail("URL-only image should be rejected before requests")):
            with self.assertRaisesRegex(api.RequestError, "inline"):
                self.model._invoke(MODEL, CREDENTIALS, [UserPromptMessage(content=[picture])], {}, stream=False)
        self.assertEqual(response_format({"response_format": "json_object"}), {"type": "json_object"})
        for parameters in ({"response_format": "json_schema"}, {"json_schema": "{broken"}, {"json_schema": {"type": "array"}}):
            with self.subTest(parameters=parameters), self.assertRaises(api.RequestError):
                response_format(parameters)

    def test_custom_model_parameters_and_model_list(self):
        custom = "vendor/new-model@v2"
        credentials = {
            **CREDENTIALS, "context_size": "24000", "max_output_tokens": "3000",
            "vision_support": "enabled", "tool_support": "enabled", "schema_support": "enabled", "token_parameter": "max_tokens",
        }
        def handler(request):
            if request.method == "GET":
                return httpx.Response(200, json={"data": [{"id": custom}]})
            body = json.loads(request.content)
            self.assertEqual(body["model"], custom)
            self.assertEqual(body["max_tokens"], 99)
            self.assertNotIn("max_completion_tokens", body)
            return httpx.Response(200, json={"choices": [{"message": {"content": "custom"}}]})

        with mock_http(handler):
            self.model.validate_credentials(custom, credentials)
            with self.assertRaisesRegex(CredentialsValidateFailedError, "absent"):
                self.model.validate_credentials("vendor/absent", credentials)
            self.assertEqual(next(self.invoke(model=custom, parameters={"max_tokens": 99}, credentials=credentials)).delta.message.content, "custom")
        schema = self.model.get_customizable_model_schema(custom, credentials)
        self.assertEqual(schema.model_dump(mode="json")["model_properties"]["context_size"], 24000)
        self.assertEqual({feature.value for feature in schema.features}, {
            "vision", "tool-call", "multi-tool-call", "stream-tool-call", "structured-output",
        })
        self.assertEqual(schema.parameter_rules[0].max, 3000)
        self.assertEqual(
            {rule.name for rule in schema.parameter_rules},
            {"max_tokens", "fallback_model", "max_retries", "response_format", "json_schema"},
        )
        with self.assertRaisesRegex(api.RequestError, "Max output tokens"):
            self.model.get_customizable_model_schema(custom, {**credentials, "max_output_tokens": "24001"})

    def test_truncated_stream_and_bad_tool_arguments_raise(self):
        with mock_http(lambda _: sse(frame({"content": "Partial"}), done=False)):
            chunks = self.model._invoke(MODEL, CREDENTIALS, self.prompt, {}, stream=True)
            self.assertEqual(next(chunks).delta.message.content, "Partial")
            with self.assertRaisesRegex(api.ServiceError, "complete"):
                next(chunks)
        with mock_http(lambda _: sse(frame({"tool_calls": [
            {"index": 0, "id": "x", "function": {"name": "lookup", "arguments": "["}},
        ]}, "tool_calls"))):
            with self.assertRaisesRegex(api.ServiceError, "incomplete tool argument"):
                list(self.model._invoke(MODEL, CREDENTIALS, self.prompt, {}, stream=True))

    def test_public_sdk_invoke_maps_http_auth_error(self):
        with mock_http(lambda _: httpx.Response(401, json={"error": "untrusted text"})):
            with self.assertRaisesRegex(InvokeAuthorizationError, "Incorrect model credentials"):
                list(self.invoke())
