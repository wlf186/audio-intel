# Documentation · 文档导航

[English home](../README.md) · [中文首页](../README_CN.md) · [Releases / 版本](https://github.com/wlf186/audio-intel/releases)

## Start here · 快速开始

- **[Use the workbench](QUICKSTART.md#english) · [使用工作台](QUICKSTART.md#简体中文)** — Install locally and export your first subtitles. 在本机安装并导出第一份字幕。
- **[Connect your app · 接入 API](API_QUICKSTART.md)** — Generate a WAV, transcribe it and download SRT using Python. 用 Python 完成合成、转写和字幕下载。

For a new installation, start with [Ubuntu](QUICKSTART.md#ubuntu) or [Windows 11](QUICKSTART.md#windows-11). For an existing deployment, read the [upgrade guide](UPGRADE.md) first.

新用户先按系统选择安装步骤。已有数据时先看[升级与备份](UPGRADE.md#upgrade-backup-scope)。完整安装和维护指南以中文为主，两个入门教程均含中英文操作说明。

## Workbench · 用户指南

| Goal / 目标 | Guide / 指南 |
| --- | --- |
| Meetings and interviews / 会议与访谈 | [First transcript / 首次转写](QUICKSTART.md#first-transcript) · [Audio enhancement / 音频增强](ASR_ENHANCEMENT.md) · [Speaker names / 说话人姓名](API.md#asr-speaker-names-and-notes) |
| Recorded lessons / 课程视频 | [Video uploads, slides and illustrated exports / 续传、画面与图文导出](VIDEO_TRANSCRIPTION.md) · [Timeline and reading / 时间轴与阅读](WORKSPACES.md) |
| Chapters and summaries / 标题和小结 | [Transcript guide / 转写导读](WORKSPACES.md#转写导读--transcript-guide) · [External model settings and data sent / 外接模型与发送内容](API.md#转写导读--transcript-guide) |
| Voices and privacy / 声音与隐私 | [Voice cloning / 声音克隆](QUICKSTART.md#try-another-workflow) · [Reference ranges / 参考区间](API.md#manual-voiceprint-reference-ranges) · [Voiceprints, hotwords and redaction / 声纹、热词和脱敏](LIBRARY.md) |
| Reading aloud / 文档朗读 | [Import and select chapters / 导入与选章](DOCUMENT_TTS.md) · [Review PDF narration / 核对 PDF 朗读](DOCUMENT_TTS.md#pdf-解析-v10--pdf-extraction-v10) · [Skipped text / 正文跳读排查](TROUBLESHOOTING.md#pdf-朗读跳过正文或顺序不对) |
| Audiobooks / 图文有声书 | [Choose sections / 选段下载](DOCUMENT_TTS.md#整本下载与选段--whole-book-downloads) · [Covers / 原书封面](DOCUMENT_TTS.md#有声书-html) · [Offline playback / 离线续听](DOCUMENT_TTS.md#手机离线连播与续听--mobile-offline-playback) · [Update older books / 更新旧书](UPGRADE.md#audiobook-upgrade) |

## Developers · 开发者指南

- [OpenAI-compatible audio / 兼容音频接口](API.md#openai-compatible-audio) · [Native submissions and idempotency / 原生任务与幂等](API.md#native-asynchronous-lifecycle)
- [Polling, SSE and results / 进度与结果](API.md#polling-sse-and-results) · [Errors / 错误处理](API.md#error-handling) · [Redacted exports / 脱敏导出](API.md#on-demand-redacted-transcript-export--按需脱敏导出)
- [Document TTS / 文档合成](API.md#document-tts) · [Estimate and download selected sections / 选段估算与下载](API.md#选段下载--download-selected-sections)
- [API reference / 完整参考](API.md) · [Interactive examples / 本机交互示例](http://127.0.0.1:20810/docs) · [OpenAPI schema / 本机接口定义](http://127.0.0.1:20810/openapi.json)

The last two links require a running default installation. For a custom host, port or HTTPS, use the address printed by `status`. 本机链接需先启动服务，自定义地址请按实际配置替换。

## Operations · 部署与维护

- [Ubuntu](INSTALL.md) · [Windows 11](WINDOWS.md) · [HTTPS and microphone access / 局域网与录音](HTTPS.md)
- [Troubleshooting / 故障排查](TROUBLESHOOTING.md) · [Upgrade and recovery / 升级与恢复](UPGRADE.md)
- [Architecture / 架构](ARCHITECTURE.md) · [Dependencies / 依赖](DEPENDENCIES.md) · [Model notices / 模型许可](../THIRD_PARTY_NOTICES.md)
- [Contributing / 参与开发](../CONTRIBUTING.md) · [Workbench design / 界面设计](UI_DESIGN.md) · [Brand and project status / 项目身份](../BRAND_NOTICE.md)

<details>
<summary>Validation reports and historical interfaces · 验证报告和历史接口</summary>

Measurements apply to the environment and version in each report. 以下结果以报告中的版本和硬件为准。

- [Speaker recognition decision and evaluation / 说话人识别选型与复盘](SPEAKER_FINAL.md)
- [Performance / 性能](PERFORMANCE_VALIDATION.md) · [Video detection / 画面检测](VIDEO_DETECTION_VALIDATION.md) · [Document TTS / 文档合成](DOCUMENT_TTS_VALIDATION.md)
- [Legacy expression optimization API / 旧版表达优化接口](EXPRESSION_OPTIMIZATION.md) · [Validation / 验证](EXPRESSION_OPTIMIZATION_VALIDATION.md) · [Batching / 分包](EXPRESSION_OPTIMIZATION_PACKETS_VALIDATION.md) · [Modes / 模式](EXPRESSION_OPTIMIZATION_THREE_MODE_VALIDATION.md)

</details>
