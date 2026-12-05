import json
import re
from collections.abc import Generator, Mapping
from contextlib import closing
from time import monotonic

from dify_plugin import LargeLanguageModel
from dify_plugin.entities.model.llm import LLMResult, LLMResultChunk, LLMResultChunkDelta, LLMUsage
from dify_plugin.entities.model.message import (
    AssistantPromptMessage, ImagePromptMessageContent, PromptMessage, PromptMessageTool,
    TextPromptMessageContent, ToolPromptMessage,
)
from dify_plugin.entities.model.schema import AIModelEntity
from dify_plugin.errors.model import (
    CredentialsValidateFailedError, InvokeAuthorizationError, InvokeBadRequestError,
    InvokeConnectionError, InvokeRateLimitError, InvokeServerUnavailableError,
)

import quickrouter_api as api
from models import pricing


ToolCall = AssistantPromptMessage.ToolCall
FEATURES = {
    "vision_support": ["vision"],
    "tool_support": ["tool-call", "multi-tool-call", "stream-tool-call"],
    "schema_support": ["structured-output"],
}
RESPONSE_RULES = [
    {"name": "response_format", "type": "string", "options": ["text", "json_object", "json_schema"], "required": False},
    {"name": "json_schema", "use_template": "json_schema"},
]
RECOVERY_RULES = [
    {
        "name": "fallback_model", "type": "string",
        "label": {"en_US": "Fallback model ID", "zh_Hans": "备用模型 ID"},
        "help": {"en_US": "Use a compatible model on the same key. Leave blank to disable.", "zh_Hans": "填写同一密钥下的兼容模型，留空关闭。"},
    },
    {
        "name": "max_retries", "type": "int", "default": 2, "min": 0, "max": 3,
        "label": {"en_US": "Retries per model", "zh_Hans": "每个模型重试次数"},
    },
]
FORWARDED_PARAMETERS = {
    "temperature", "top_p", "presence_penalty", "frequency_penalty", "seed", "reasoning_effort",
}
IMAGE_TYPES = {"image/png", "image/jpeg", "image/webp", "image/gif"}


def content_parts(content):
    if not isinstance(content, list):
        return content
    parts = []
    for item in content:
        if isinstance(item, TextPromptMessageContent):
            parts.append({"type": "text", "text": item.data})
        elif isinstance(item, ImagePromptMessageContent):
            if item.mime_type not in IMAGE_TYPES or not item.base64_data:
                raise api.RequestError("Images must be inline PNG, JPEG, WebP or GIF. Configure Dify to send images as Base64.")
            parts.append({"type": "image_url", "image_url": {
                "url": f"data:{item.mime_type};base64,{item.base64_data}",
                "detail": item.detail.value,
            }})
        else:
            raise api.RequestError("QuickRouter accepts text and image inputs in this plugin.")
    return parts


def message_body(message: PromptMessage) -> dict:
    body = {"role": message.role.value, "content": content_parts(message.content)}
    if message.name:
        body["name"] = message.name
    if isinstance(message, ToolPromptMessage):
        body["tool_call_id"] = message.tool_call_id
    if isinstance(message, AssistantPromptMessage) and message.tool_calls:
        body["tool_calls"] = [call.model_dump() for call in message.tool_calls]
    return body


def tool_body(tool: PromptMessageTool) -> dict:
    return {"type": "function", "function": tool.model_dump()}


def response_format(parameters: dict) -> dict | None:
    mode = parameters.get("response_format")
    raw_schema = parameters.get("json_schema")
    if mode is None and raw_schema is not None:
        mode = "json_schema"
    if mode in (None, "text"):
        return None
    if mode == "json_object":
        return {"type": "json_object"}
    if mode != "json_schema":
        raise api.RequestError("Choose text, json_object or json_schema as the response format.")
    if isinstance(raw_schema, str):
        try:
            raw_schema = json.loads(raw_schema)
        except ValueError:
            raise api.RequestError("The structured-output schema must be valid JSON.") from None
    if not isinstance(raw_schema, dict):
        raise api.RequestError("Provide a JSON Schema for structured output.")
    wrapped = "schema" in raw_schema
    schema = raw_schema["schema"] if wrapped else raw_schema
    name = raw_schema.get("name", "dify_response") if wrapped else "dify_response"
    strict = raw_schema.get("strict", True) if wrapped else True
    if (not isinstance(schema, dict) or schema.get("type") != "object"
        or not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", name)
        or not isinstance(strict, bool)):
        raise api.RequestError("Provide an object JSON Schema, a valid schema name and a boolean strict flag.")
    return {"type": "json_schema", "json_schema": {"name": name, "strict": strict, "schema": schema}}


def integer(value, field: str, maximum: int) -> int:
    if isinstance(value, str) and value.isascii() and value.isdecimal() and len(value) < 10:
        value = int(value)
    if type(value) is not int or not 1 <= value <= maximum:
        raise api.RequestError(f"{field} must be a whole number between 1 and {maximum}.")
    return value


def request_body(model, messages, parameters, tools, stop, stream, token_parameter):
    body = {"model": api.model_id(model), "messages": [message_body(message) for message in messages], "stream": stream}
    body.update({key: parameters[key] for key in FORWARDED_PARAMETERS & parameters.keys() if parameters[key] is not None})
    if "max_tokens" in parameters and parameters["max_tokens"] is not None:
        body[token_parameter] = integer(parameters["max_tokens"], "Max output tokens", 1_048_576)
    if tools:
        body["tools"] = [tool_body(tool) for tool in tools]
    if stop:
        body["stop"] = stop
    if stream:
        body["stream_options"] = {"include_usage": True}
    fmt = response_format(parameters)
    if fmt:
        body["response_format"] = fmt
    return {key: value for key, value in body.items() if value is not None}


def usage_of(raw, started, model, pricing_group):
    raw = raw if isinstance(raw, dict) else {}

    def count(key, fallback=0):
        value = raw.get(key)
        return value if type(value) is int and value >= 0 else fallback

    prompt, completion = count("prompt_tokens"), count("completion_tokens")
    return LLMUsage.empty_usage().model_copy(update={
        "prompt_tokens": prompt, "completion_tokens": completion,
        "total_tokens": count("total_tokens", prompt + completion), "latency": monotonic() - started,
        **pricing.usage_prices(model, pricing_group, prompt, completion),
    })


def output_text(message):
    text = message.get("content") or message.get("refusal") or ""
    if not isinstance(text, str):
        raise api.ServiceError("QuickRouter returned an unsupported chat response content format.")
    return text


def complete_tool_calls(raw):
    if not isinstance(raw, list):
        raise api.ServiceError("QuickRouter returned invalid tool calls.")
    calls, seen = [], set()
    for item in raw:
        entry = item.get("function") if isinstance(item, dict) else None
        if not isinstance(entry, dict) or not all(isinstance(entry.get(key), str) for key in ("name", "arguments")):
            raise api.ServiceError("QuickRouter returned incomplete tool calls.")
        call_id = item.get("id")
        if not isinstance(call_id, str) or not call_id or call_id in seen or not entry["name"]:
            raise api.ServiceError("QuickRouter returned missing or duplicate tool call identifiers.")
        try:
            arguments = json.loads(entry["arguments"])
        except ValueError:
            raise api.ServiceError("QuickRouter returned an incomplete tool argument object.") from None
        if not isinstance(arguments, dict):
            raise api.ServiceError("QuickRouter returned non-object tool arguments.")
        seen.add(call_id)
        calls.append(ToolCall(id=call_id, type="function", function=ToolCall.ToolCallFunction(**entry)))
    return calls


def collect_tool_fragments(fragments, accumulator):
    if not isinstance(fragments, list):
        raise api.ServiceError("QuickRouter returned invalid stream tool data.")
    for part in fragments:
        if not isinstance(part, dict) or type(part.get("index")) is not int or part["index"] < 0:
            raise api.ServiceError("QuickRouter returned a stream tool call without a valid index.")
        call = accumulator.setdefault(part["index"], {"id": "", "function": {"name": "", "arguments": ""}})
        if value := part.get("id"):
            if not isinstance(value, str) or call["id"] and call["id"] != value:
                raise api.ServiceError("QuickRouter returned conflicting stream tool call identifiers.")
            call["id"] = value
        fields = part.get("function") or {}
        if not isinstance(fields, dict):
            raise api.ServiceError("QuickRouter returned invalid stream function fields.")
        for key in ("name", "arguments"):
            value = fields.get(key)
            if value is not None:
                if not isinstance(value, str):
                    raise api.ServiceError("QuickRouter returned invalid stream function fragments.")
                call["function"][key] += value


def stream_results(model, lines, started, pricing_group) -> Generator[LLMResultChunk, None, None]:
    accumulated_calls = {}
    last_usage = None
    finish_reason = None
    model_name = model
    fingerprint = None
    saw_done = False
    saw_choice = False
    for event in api.events(lines):
        if event.strip() == "[DONE]":
            saw_done = True
            break
        data = api.decode_json(event)
        model_name = data.get("model") or model_name
        fingerprint = data.get("system_fingerprint") or fingerprint
        if isinstance(data.get("usage"), dict):
            last_usage = data["usage"]
        choices = data.get("choices") or []
        if not choices:
            continue
        if not isinstance(choices, list) or not isinstance(choices[0], dict):
            raise api.ServiceError("QuickRouter returned an invalid stream choice.")
        saw_choice = True
        choice = choices[0]
        finish_reason = choice.get("finish_reason") or finish_reason
        delta = choice.get("delta") or {}
        if not isinstance(delta, dict):
            raise api.ServiceError("QuickRouter returned an invalid chat delta.")
        text = output_text(delta)
        if delta.get("tool_calls"):
            collect_tool_fragments(delta["tool_calls"], accumulated_calls)
        if text:
            yield LLMResultChunk(model=model_name, system_fingerprint=fingerprint, delta=LLMResultChunkDelta(
                index=0, message=AssistantPromptMessage(content=text),
            ))
    if not saw_choice or not (saw_done or finish_reason):
        raise api.IncompleteStreamError("QuickRouter's stream ended without a complete chat response.")
    calls = complete_tool_calls([accumulated_calls[i] for i in sorted(accumulated_calls)])
    yield LLMResultChunk(model=model_name, system_fingerprint=fingerprint, delta=LLMResultChunkDelta(
        index=0, message=AssistantPromptMessage(content="", tool_calls=calls),
        usage=usage_of(last_usage, started, model, pricing_group) if last_usage is not None else None,
        finish_reason=finish_reason,
    ))


class QuickRouterLargeLanguageModel(LargeLanguageModel):
    @property
    def _invoke_error_mapping(self):
        return {
            InvokeAuthorizationError: [api.AuthenticationError],
            InvokeConnectionError: [api.ConnectionError],
            InvokeRateLimitError: [api.RateLimitError],
            InvokeServerUnavailableError: [api.ServiceError],
            InvokeBadRequestError: [api.RequestError],
        }

    def validate_credentials(self, model: str, credentials: dict) -> None:
        try:
            api.validate_credentials(credentials, model)
            self._token_parameter(model, credentials)
            if self.get_customizable_model_schema(model, credentials) is None:
                raise api.RequestError("Could not construct a model schema.")
        except api.QuickRouterError as error:
            raise CredentialsValidateFailedError(str(error)) from None

    def get_customizable_model_schema(self, model: str, credentials: Mapping) -> AIModelEntity:
        model = api.model_id(model)
        context = integer(credentials.get("context_size") or "8192", "Context size", 8_388_608)
        output = integer(credentials.get("max_output_tokens") or "4096", "Max output tokens", context)
        features = [feature for option, flags in FEATURES.items() if credentials.get(option) == "enabled" for feature in flags]
        rules = [{"name": "max_tokens", "use_template": "max_tokens", "min": 1, "max": output}]
        rules.extend(RECOVERY_RULES)
        if "structured-output" in features:
            rules.extend(RESPONSE_RULES)
        return AIModelEntity.model_validate({
            "model": model, "model_type": "llm", "fetch_from": "customizable-model",
            "model_properties": {"mode": "chat", "context_size": context},
            "features": features, "parameter_rules": rules,
        })

    def _token_parameter(self, model, credentials):
        value = credentials.get("token_parameter") or "auto"
        if value == "auto":
            return "max_completion_tokens" if api.model_id(model).startswith(("gpt-5", "gpt-6")) else "max_tokens"
        if value not in ("max_tokens", "max_completion_tokens"):
            raise api.RequestError("Choose a supported output token parameter.")
        return value

    def get_num_tokens(self, model, credentials, prompt_messages, tools=None):
        text_items = [message.get_text_content() for message in prompt_messages]
        text_items += [json.dumps(tool_body(tool), ensure_ascii=False) for tool in tools or []]
        # Local budgeting estimate. QuickRouter usage is used for the actual counts.
        return sum((len(text) + 3) // 4 + sum(not c.isascii() for c in text) for text in text_items) + 4 * len(prompt_messages)

    def _invoke(self, model, credentials, prompt_messages, model_parameters, tools=None, stop=None, stream=True, user=None):
        primary = api.model_id(model)
        fallback = model_parameters.get("fallback_model")
        if fallback is None or isinstance(fallback, str) and not fallback.strip():
            fallback = None
        else:
            fallback = api.model_id(fallback)
            if fallback == primary:
                fallback = None
        retries = model_parameters.get("max_retries", 2)
        if type(retries) is not int or not 0 <= retries <= 3:
            raise api.RequestError("Retries per model must be a whole number from 0 to 3.")
        started = monotonic()

        def attempt(selected):
            token_parameter = self._token_parameter(selected, credentials if selected == primary else {})
            payload = request_body(selected, prompt_messages, model_parameters, tools, stop, stream, token_parameter)
            return self._completion_attempt(selected, credentials, payload, started)

        results = api.route_completion(primary, fallback, retries, attempt)
        if stream:
            return results
        with closing(results):
            return next(results)

    def _completion_attempt(self, model, credentials, payload, started):
        pricing_group = credentials.get("pricing_group")
        if payload["stream"]:
            with api.client(credentials) as client, client.stream("POST", "chat/completions", json=payload) as response:
                api.check(response)
                if response.headers.get("content-type", "").split(";", 1)[0].strip().lower() != "text/event-stream":
                    raise api.ServiceError("QuickRouter did not return an SSE response for this streaming request.")
                yield from stream_results(model, response.iter_lines(), started, pricing_group)
            return
        with api.client(credentials) as client:
            response = client.post("chat/completions", json=payload)
            api.check(response)
            data = api.decode_json(response.text)
        choices = data.get("choices")
        if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
            raise api.ServiceError("QuickRouter returned no chat completion choice.")
        message = choices[0].get("message")
        if not isinstance(message, dict):
            raise api.ServiceError("QuickRouter returned an invalid chat completion message.")
        yield LLMResult(
            model=data.get("model") or model, system_fingerprint=data.get("system_fingerprint"),
            message=AssistantPromptMessage(content=output_text(message), tool_calls=complete_tool_calls(message.get("tool_calls") or [])),
            usage=usage_of(data.get("usage"), started, model, pricing_group),
        )
