# QuickRouter for Dify

[Simplified Chinese](readme/README_zh_Hans.md)

[QuickRouter](https://quickrouter.ai) is a model provider for Dify. It connects an LLM node or chat application to the QuickRouter OpenAI-compatible API and supports streaming chat, function tools, image inputs and native JSON Schema on compatible model routes.

## Install and connect

1. In Dify 1.20.0 or later, install [QuickRouter from the Dify Marketplace](https://marketplace.dify.ai/plugin/yunsongmax/quickrouter). For a local build, use **Plugins → Install Plugins → Local Package File** and choose `quickrouter-0.0.1.difypkg` if your workspace permits unsigned packages.
2. Open **Settings → Model Provider → QuickRouter**. Create a key in the [QuickRouter console](https://api.quickrouter.ai/console/token) and paste it into **API Key**. Leave **API Base URL** blank to use `https://api.quickrouter.ai/v1`. The plugin runner needs outbound HTTPS to `api.quickrouter.ai` for inference and can reach `quickrouter.ai` for public prices.
3. Save and choose an available model in a Dify LLM node. Start with a short prompt such as “Reply with exactly PONG”. The QuickRouter API uses your account's billing and quota. Check [current pricing](https://quickrouter.ai/pricing) before enabling automatic workflows.

## Configure a chat node

Start with `claude-sonnet-5-5` if it appears in your key’s model group. Run a short text prompt with tools disabled. Check the returned text and usage in the run details before enabling streaming or a fallback model. For a custom model, copy the ID from the [live catalog](https://quickrouter.ai/models) and check that its route supports Chat Completions.

This plugin uses the OpenAI-compatible base URL `https://api.quickrouter.ai/v1` even for Claude models. A separate Anthropic Messages client uses `https://api.quickrouter.ai` without `/v1` and appends `/v1/messages`. See the [Claude Code migration guide](https://quickrouter.ai/blog/claude-code-anthropic-base-url-migration-guide) for that client.

For an IDE using the same model, follow [QuickRouter Switch setup for 19 clients](https://doc.quickrouter.ai/docs/tutorial-quickstart-tool.html). Configure Dify credentials separately in the workspace.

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

## Retries, fallback, and usage costs

For a worked example, see [Configuring fallback routing in Dify](https://quickrouter.ai/blog/dify-quickrouter-plugin-fallback-routing) (in Chinese).

- **Retries per model** defaults to 2 and accepts 0–3. The plugin retries HTTP 429, 502, 503, 504, and transient connection or incomplete-stream errors before delivering any output. It uses exponential backoff and accepts both forms of `Retry-After`. If the requested delay exceeds the remaining 10-second recovery wait budget, the plugin surfaces the error without replaying early.
- **Fallback model ID** is optional. Choose an ID permitted by the same key that supports the workflow's inputs, tools and output format. On an eligible failure, including HTTP 500, the plugin can send the same request to that model once the primary's retry policy is exhausted. For the fallback it chooses the output-limit field by model ID. Once Dify receives a stream chunk, the plugin surfaces later errors without restarting the stream. Requests that reached the upstream before a timeout may still appear in your account's usage.
- **Pricing group** accepts the exact public group ID configured in the QuickRouter console. If left blank, the plugin selects the published group with a multiplier closest to 1.0 for the successful model. Dify's response usage shows a USD estimate using its reported prompt and completion token counts and the published per-million rates. Unknown models or groups, unavailable prices and missing usage produce zero-valued cost fields when usage is emitted. The estimate covers the successful response and excludes failed attempts, cache-specific rates, and other fees. Use the console for the actual bill.

[Privacy policy](PRIVACY.md) · [Source repository](https://github.com/YunSongMax/quickrouter-dify-plugin)
