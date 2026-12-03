# QuickRouter for Dify

[Simplified Chinese](readme/README_zh_Hans.md)

QuickRouter is a model provider for Dify. It connects an LLM node or chat application to the QuickRouter OpenAI-compatible API and supports streaming chat, function tools, image inputs and native JSON Schema on compatible model routes.

## Install and connect

1. In Dify 1.20.0 or later, open **Plugins → Install Plugins → Local Package File** and select `quickrouter-0.0.1.difypkg`. Local package installation depends on your workspace and signing policy. A development build is unsigned until accepted and signed through the Marketplace.
2. Open **Settings → Model Provider → QuickRouter**. Create a key in the [QuickRouter console](https://api.quickrouter.ai/console/token) and paste it into **API Key**. Leave **API Base URL** blank to use `https://api.quickrouter.ai/v1`. The plugin runner needs outbound HTTPS to `api.quickrouter.ai`.
3. Save and choose an available model in a Dify LLM node. Start with a short prompt such as “Reply with exactly PONG”. The QuickRouter API uses your account's billing and quota. Check [current pricing](https://quickrouter.ai/pricing) before enabling automatic workflows.

## Models

| Family | Preset model ID | Additional preset features |
| --- | --- | --- |
| GPT | `gpt-6.2-astra`, `gpt-6.2-sol`, `gpt-6.1-terra` | Image input and native JSON Schema |
| Claude | `claude-opus-5-5`, `claude-fable-5-2`, `claude-sonnet-5-5`, `claude-haiku-5-5` | Tools and image input |
| Gemini | `gemini-4-carbon`, `gemini-4-hydrogen`, `gemini-4-neon` | Tools, image input, and native JSON Schema |
| DeepSeek | `deepseek-v4.1-flash`, `deepseek-v4-pro` | Tools |
| Grok | `grok-4.7` | Tools and image input |

The 13 preset IDs come from the QuickRouter public model catalog. Context sizes are based on upstream documentation. Each preset exposes a conservative 8,192-token output limit in Dify. Access, supported parameters and billing depend on the API key's model group and route. Provider credentials are checked with `GET /v1/models`, which does not generate a completion.

To use another model, open **Add Model**, enter the exact ID listed for your key, and set the context and output limits. Enable Vision, tool calling, or native JSON Schema only where the selected route supports it. **Auto** uses `max_completion_tokens` for GPT-5 and GPT-6 IDs and `max_tokens` for other IDs. A custom model can explicitly select the field its route accepts.

## Use the model in a workflow

- **Streaming:** Run the workflow using streaming output. Prompt and completion token counts come from the API when the endpoint includes usage.
- **Tools:** Select a compatible model and declare a function in Dify. QuickRouter forwards the definitions and returns the function name, call ID and arguments. Dify controls tool execution. The three GPT presets require the [Responses API for function calling](https://developers.openai.com/api/docs/guides/deployment-checklist). This plugin uses Chat Completions, so choose a tool-capable Claude, Gemini, DeepSeek, or Grok preset for these workflows.
- **Vision:** Attach a PNG, JPEG, WebP or GIF in the LLM node. The runner must deliver image bytes as inline Base64. The provider does not download URL-only attachments.
- **Structured output:** On a compatible route, set the response format to `json_schema` and supply an object schema. For example, use `{"type":"object","properties":{"status":{"type":"string"}},"required":["status"],"additionalProperties":false}`. The provider forwards the schema in the native API request.

A 401 points to an invalid or inactive key. For 403, check the key's access policy and model group in the console. For 429, check request limits and quota. The base URL field accepts only the official QuickRouter HTTPS origin or its `/v1` URL.

[Privacy policy](PRIVACY.md) · [Source repository](https://github.com/YunSongMax/quickrouter-dify-plugin)
