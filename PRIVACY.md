# QuickRouter for Dify privacy notice

## Data collection and processing

The plugin receives the QuickRouter API Key and model settings from Dify. It sends the key as a Bearer authorization header over HTTPS to `api.quickrouter.ai`. The credential check uses `GET /v1/models`. A chat request sends the selected model ID, prompts and relevant conversation history, enabled image inputs, parameters, and any tool definitions or results included by the workflow, to `POST /v1/chat/completions`. Responses can contain text, tool requests and usage fields.

## Storage, retention and logging

The plugin does not persist the API Key, prompts, images, or responses, and does not print or log them. Error messages omit response bodies and credentials. Dify's credential storage, workflow history, and runtime logging are governed by the Dify workspace's settings and operator. QuickRouter and the relevant upstream service handle data under their applicable policies. This plugin does not control those services' retention.

## Sharing and user choices

The plugin has no independent analytics or tracking and only sends requests to the fixed QuickRouter API host. QuickRouter may route inference requests to upstream model services as described in the [QuickRouter privacy policy](https://quickrouter.ai/privacy). Decide what data to include before enabling a workflow. Remove the provider credential in Dify and revoke the key in the QuickRouter console to stop future use. Privacy requests can be made through the channels listed in the linked policy.

## 中文说明

插件通过 HTTPS 将 API Key、模型配置和凭证校验请求发送给 `api.quickrouter.ai`。模型调用会传输工作流提供的提示、对话历史、图片、工具定义及工具结果等。插件自身不保存或打印密钥及这些输入输出，没有独立统计功能。Dify 的凭证存储与运行记录由工作区管理。QuickRouter 及上游模型服务按其适用政策处理数据，详见 [QuickRouter 隐私政策](https://quickrouter.ai/privacy)。
