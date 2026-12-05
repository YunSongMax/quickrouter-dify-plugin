# QuickRouter for Dify privacy notice

## Data collection and processing

The plugin receives the QuickRouter API Key and model settings from Dify. It sends the key as a Bearer authorization header over HTTPS to `api.quickrouter.ai`. The credential check uses `GET /v1/models`. A chat request sends the selected model ID, prompts and relevant conversation history, enabled image inputs, parameters, and any tool definitions or results included by the workflow, to `POST /v1/chat/completions`. If recovery applies, the plugin may resend this data on the same key to the original model or the configured fallback model. Responses can contain text, tool requests and usage fields. A separate HTTPS GET to `https://quickrouter.ai/api/model-pricing` retrieves public rates without sending a key, prompt, model ID, or group.

## Storage, retention and logging

The plugin does not persist the API Key, prompts, images, or responses, and does not print or log them. Error messages omit response bodies and credentials. Dify's credential storage, workflow history, and runtime logging are governed by the Dify workspace's settings and operator. QuickRouter and the relevant upstream service handle data under their applicable policies. This plugin does not control those services' retention.

## Sharing and user choices

The plugin keeps public prices in process memory for up to five minutes. The plugin has no independent analytics or tracking. QuickRouter may route inference requests to upstream model services as described in the [QuickRouter privacy policy](https://quickrouter.ai/privacy). Decide what data to include before enabling a workflow or fallback model. Remove the provider credential in Dify and revoke the key in the QuickRouter console to stop future use. Privacy requests can be made through the channels listed in the linked policy.

## 中文说明

插件通过 HTTPS 将 API Key 和工作流请求发送给 `api.quickrouter.ai`。重试或切换到已配置的备用模型时，可能重新发送提示、历史、图片、工具定义及工具结果。另向 `quickrouter.ai` 获取公开价格，该请求不带密钥、模型、分组或工作流内容。公开价格在内存中最多缓存五分钟。插件自身不保存或打印密钥和工作流输入输出，没有独立统计功能。Dify 的凭证存储与运行记录由工作区管理。QuickRouter 及上游模型服务按其适用政策处理数据，详见 [QuickRouter 隐私政策](https://quickrouter.ai/privacy)。
