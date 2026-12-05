# QuickRouter for Dify

[English](../README.md)

在 Dify 的 LLM 节点或聊天应用中使用 QuickRouter 的 OpenAI 兼容接口。选用对应能力的模型线路，即可使用流式输出、函数调用、图片输入和原生 JSON Schema。

## 安装和配置

1. 在 Dify 1.20.0 或更新版本中，打开 **插件 → 安装插件 → 本地插件包**，选择 `quickrouter-0.0.1.difypkg`。本地安装受实例签名策略和工作区权限约束。
2. 在 **设置 → 模型供应商 → QuickRouter** 中粘贴从 [QuickRouter 控制台](https://api.quickrouter.ai/console/token) 创建的 API Key。基础地址留空即可，默认使用 `https://api.quickrouter.ai/v1`。Dify 插件运行器需要能通过 HTTPS 访问 `api.quickrouter.ai`。
3. 保存后，在 LLM 节点选择一个可用模型。先用“只回复 PONG”做短请求，再接入工作流。调用按账户的模型组、额度和 [当前价格](https://quickrouter.ai/pricing) 计费。

## 13 个预置模型

| 家族 | 模型 ID | 插件启用的额外能力 |
| --- | --- | --- |
| GPT | `gpt-6.2-astra`、`gpt-6.2-sol`、`gpt-6.1-terra` | 图片输入、原生 JSON Schema |
| Claude | `claude-opus-5-5`、`claude-fable-5-2`、`claude-sonnet-5-5`、`claude-haiku-5-5` | 工具调用、图片输入 |
| Gemini | `gemini-4-carbon`、`gemini-4-hydrogen`、`gemini-4-neon` | 工具调用、图片输入、原生 JSON Schema |
| DeepSeek | `deepseek-v4.1-flash`、`deepseek-v4-pro` | 工具调用 |
| Grok | `grok-4.7` | 工具调用、图片输入 |

上下文长度参考原厂文档，预置的 Dify 输出上限保守设为 8,192 tokens。具体参数及可用能力以 Key 所在的模型分组为准。新模型可以在 **添加模型** 中填入模型列表里的完整 ID，再配置上下文、输出与能力。GPT-5 和 GPT-6 默认使用 `max_completion_tokens`，其他模型默认使用 `max_tokens`。自定义模型可显式选择。

## 常见操作

- 凭证校验读取 `GET /v1/models`。401 时检查 Key 是否有效。403 时核对模型组和权限。自定义模型还须出现在该 Key 的列表中。
- 函数调用回传工具名、调用 ID 和参数，由 Dify 工作流执行。三个 GPT 预置的工具调用需走 Responses，插件当前使用 Chat Completions。需要工具调用时，请选择表中启用了此能力的型号。[OpenAI 接入说明](https://developers.openai.com/api/docs/guides/deployment-checklist)
- 图片节点须将 PNG、JPEG、WebP 或 GIF 以内联 Base64 传给插件。仅提供文件 URL 时，请调整 Dify 的多模态传输设置。
- 在支持原生结构化输出的模型线路上，选 `json_schema` 并填写对象 Schema。请在工作流中检查返回值是否达到任务要求。

## 重试、备用模型与费用

- **每个模型重试次数**默认 2 次，可设为 0–3 次。收到 429、502、503、504 或遇到临时连接故障时，插件在输出第一块前使用指数退避重试，并遵守 `Retry-After`。超过剩余的等待预算时会返回原错误。
- **备用模型 ID**可留空。开启后请选同一 Key 下兼容当前输入、工具和输出格式的模型。主模型遇到可恢复错误且无法继续重试时，插件才切换。已发出流式内容时会返回错误，避免把两次输出拼在一起。
- **计价分组**可填控制台中的完整分组 ID。留空时取成功模型公开分组中倍率最接近 1.0 的价格。Dify 用接口上报的输入、输出 token 展示美元费用估算。目录不可用或找不到价格时，费用字段回填 0，模型调用结果仍正常返回。估算只覆盖成功响应，实际账单以 QuickRouter 控制台为准。

[数据与隐私](../PRIVACY.md) · [源码仓库](https://github.com/YunSongMax/quickrouter-dify-plugin)
