<p align="center"><img src="https://gcore.jsdelivr.net/gh/wlf186/audio-intel@1cd27eca229e5ec1ba3e64acfaecc70912665085/frontend/public/sandevistan-audio.svg" width="76" alt="Sandevistan Audio"></p>

<h1 align="center">Sandevistan Audio</h1>

<p align="center"><strong>在 Windows 和 Linux 上本地转写音视频、克隆声音、制作有声书</strong></p>

<p align="center">
  把多人会议整理成带姓名的文字稿，把录播课变成图文笔记，或让电子书读给你听。<br>
  安装后，Qwen3-ASR 与 Qwen3-TTS 可离线运行，支持中英文工作台和 OpenAI 兼容音频 API。
</p>

<p align="center">
  <strong><a href="docs/QUICKSTART.md#简体中文">使用工作台</a>　·　<a href="docs/API_QUICKSTART.md">接入 API</a></strong><br>
  <a href="README.md">English</a> ·
  <a href="#兼容性与硬件">硬件要求</a> ·
  <a href="#快速开始">安装</a> ·
  <a href="docs/README.md">文档导航</a> ·
  <a href="https://github.com/wlf186/audio-intel/releases">版本发布</a>
</p>

<p align="center">
  <a href="https://github.com/wlf186/audio-intel/actions/workflows/linux.yml"><img alt="Linux 测试" src="https://github.com/wlf186/audio-intel/actions/workflows/linux.yml/badge.svg"></a>
  <a href="https://github.com/wlf186/audio-intel/actions/workflows/windows.yml"><img alt="Windows 测试" src="https://github.com/wlf186/audio-intel/actions/workflows/windows.yml/badge.svg"></a>
  <a href="https://github.com/wlf186/audio-intel/releases"><img alt="最新版本" src="https://img.shields.io/github/v/release/wlf186/audio-intel"></a>
  <a href="LICENSE"><img alt="自有代码许可证 Apache 2.0" src="https://img.shields.io/badge/code%20license-Apache--2.0-blue"></a>
</p>

<a name="界面预览"></a>

图片未显示？[查看原图](docs/assets/readme/zh-CN) · [下载源码 ZIP](https://github.com/wlf186/audio-intel/archive/refs/heads/main.zip)，解压后打开 `docs/assets/readme/index.html` 浏览离线图册。

[![山间观月课的图文转写，按时间对应幻灯片和师生对话，可点击时间轴回听](https://gcore.jsdelivr.net/gh/wlf186/audio-intel@1cd27eca229e5ec1ba3e64acfaecc70912665085/docs/assets/readme/zh-CN/video-reading.webp)](docs/assets/readme/zh-CN/video-reading.webp)

*[视频图文转写](docs/VIDEO_TRANSCRIPTION.md)中，选中画面就能回到对应的讨论，还可把图片和文字一起导出为 Word 或离线 HTML。本文截图使用虚构素材和模拟语音处理结果。*

<a name="典型用途"></a>

## 主要能力

| 手头的素材 | 可以得到什么 |
| --- | --- |
| [会议或访谈录音](docs/QUICKSTART.md#完成第一次转写) | 区分说话人、标注姓名、按字词回听，导出 SRT/VTT 字幕、文本、JSON、HTML 或 DOCX。一个“音频增强”总开关控制本地降噪和轻声增益。 |
| [课程或演示视频](docs/VIDEO_TRANSCRIPTION.md) | 断点续传视频，自动检测幻灯片变化，预览后选择哪些画面放进图文稿。默认单个视频上限 25 GiB，音频 4 GiB。 |
| [电子书或办公文档](docs/DOCUMENT_TTS.md) | 导入 EPUB、文本型 PDF、DOCX、XLSX、PPTX、Markdown 或 TXT，预览并选择章节，中断后可复用已合成章节。下载带专辑标签的 MP3 或 [HTML 有声书](docs/DOCUMENT_TTS.md#有声书-html)，支持离线播放、全文搜索、断点续听和保留 EPUB/PDF 插图。 |
| [一段文字和一个声音](docs/QUICKSTART.md#再试一个场景) | 选择预置音色，经本人同意后用录音或声纹样本克隆声音，或用 1.7B VoiceDesign 描述想要的音色。可保存为 WAV、FLAC 或 MP3。 |

**[离线有声书](docs/DOCUMENT_TTS.md#有声书-html)** · 跟随高亮文字阅读，下次打开可断点续听。[v0.1.53 起](docs/UPGRADE.md#audiobook-upgrade)还支持[下载时选段](docs/DOCUMENT_TTS.md#整本下载与选段--whole-book-downloads)，去掉目录无需重新合成。能可靠识别原封面时，整本 HTML 和 MP3 都会保留封面。

[![《湖对岸的灯火》离线有声书，包含章节目录、插图、段落高亮和续听控件](https://gcore.jsdelivr.net/gh/wlf186/audio-intel@1cd27eca229e5ec1ba3e64acfaecc70912665085/docs/assets/readme/zh-CN/audiobook.webp)](docs/assets/readme/zh-CN/audiobook.webp)

<details>
<summary>展开查看会议转写、声音克隆、合成试听和任务记录</summary>

默认使用 V1 按说话人匹配姓名。录音里有陌生人或抢话时，请回听关键发言。[识别方案与局限](docs/SPEAKER_FINAL.md)

[声纹库和热词](docs/LIBRARY.md)帮助识别常见发言人及专业词汇。可以[单独修正一份转写中的姓名](docs/API.md#asr-speaker-names-and-notes)，其他历史任务不受影响。

[![两人对话的姓名、时间戳和分段回听](https://gcore.jsdelivr.net/gh/wlf186/audio-intel@1cd27eca229e5ec1ba3e64acfaecc70912665085/docs/assets/readme/zh-CN/asr-workspace.webp)](docs/assets/readme/zh-CN/asr-workspace.webp)

克隆前可对照参考音频校正识别文本。声纹库样本支持[选择 3–30 秒参考区间](docs/API.md#manual-voiceprint-reference-ranges)。

[![一次性声音克隆，显示参考音频和可编辑的识别文本](https://gcore.jsdelivr.net/gh/wlf186/audio-intel@1cd27eca229e5ec1ba3e64acfaecc70912665085/docs/assets/readme/zh-CN/voice-clone.webp)](docs/assets/readme/zh-CN/voice-clone.webp)

[![语音合成结果，含波形、试听和 WAV 下载](https://gcore.jsdelivr.net/gh/wlf186/audio-intel@1cd27eca229e5ec1ba3e64acfaecc70912665085/docs/assets/readme/zh-CN/tts-workspace.webp)](docs/assets/readme/zh-CN/tts-workspace.webp)

[![任务记录，显示状态、耗时和存储占用](https://gcore.jsdelivr.net/gh/wlf186/audio-intel@1cd27eca229e5ec1ba3e64acfaecc70912665085/docs/assets/readme/zh-CN/job-history.webp)](docs/assets/readme/zh-CN/job-history.webp)

</details>

## 兼容性与硬件

支持 **Ubuntu 22.04/24.04 x86_64** 和 **原生 Windows 11 x64**。内存 16 GB 起步，建议 32 GB。16 GB 的机器优先试用 0.6B 模型。

| 安装方式 | 计算设备 | 可用磁盘空间 |
| --- | --- | --- |
| 默认且推荐的 **full 全量配置** | API 提交默认使用 NVIDIA GPU（BF16），可指定 CPU（FP32） | 至少 55 GiB，建议 70 GiB |
| CPU-only | 同一套模型，默认使用 CPU（FP32），推理较慢 | Linux 至少 40 GiB，建议 50 GiB |

Linux CPU-only 的模型和项目运行时合计约 29 GiB，下载/安装缓存和任务数据另计。Windows 可能需要更多缓存空间。

GPU 推理需要兼容 CUDA 13 的 NVIDIA 驱动。0.6B 和 1.7B 模型要求显卡总显存分别达到 **3,840 MiB** 和 **7,936 MiB**。其他程序仍可能占满可用显存。显式请求不可用的 GPU 会返回 `503`，可在工作台选择 CPU 或传入 `compute_device=cpu`。

Windows CI 覆盖服务启停和模拟任务。Windows GPU 真实模型推理、macOS 和 ARM 尚未验证。目前没有官方容器镜像。

## 快速开始

**首次启动前**请注意，服务默认监听所有 IPv4 网卡，鉴权默认关闭。[工作台教程](docs/QUICKSTART.md#简体中文)将全新安装限制在本机 `127.0.0.1`。如需局域网访问，请先配置 API 密钥和 [HTTPS](docs/HTTPS.md)。

1. 安装 Git 和 Node.js 24 LTS（最低 22.20）。Ubuntu 还需系统 `python3`、curl、tar 和 Corepack。安装时会联网下载项目运行时和模型。
2. 按 [Ubuntu](docs/QUICKSTART.md#ubuntu) 或 [Windows 11](docs/QUICKSTART.md#windows-11) 教程克隆并配置项目。如需仅 CPU 运行，请在执行前替换教程中的全量安装命令。

   - <a name="ubuntu-2204--2404-x86_64"></a>**Ubuntu** — 全量安装用 `./service.sh setup all`，仅 CPU 用 `./service.sh setup all --profile cpu`，再执行 `./service.sh start all`。
   - <a name="原生-windows-11-x64"></a>**Windows** — 全量安装用 `.\service.cmd setup all`，仅 CPU 用 `.\service.cmd setup all --profile cpu`，再执行 `.\service.cmd start all`。

3. 打开默认端口的[本地工作台](http://127.0.0.1:20810)。转写页有「新建音频转写 / 新建视频转写 / 任务与结果」三个页签。先提交一段短录音，再到结果页[导出第一份字幕](docs/QUICKSTART.md#完成第一次转写)。

已有部署请先阅读[升级指南](docs/UPGRADE.md)，再切换配置或更新服务。

## API 与集成

跟着 [Python 示例](docs/API_QUICKSTART.md)把一句话合成为 WAV，再将它转写并下载带时间戳的字幕。两个示例都能使用 CPU，无需外部账号。

- **OpenAI 兼容音频接口**适合短请求。用 `POST /v1/audio/speech` 合成、`POST /v1/audio/transcriptions` 转写。用 `GET /v1/models` 查看本机模型。
- **原生异步任务**适合长录音和批量处理。提交到 `POST /api/v1/asr/jobs` 或 `POST /api/v1/tts/jobs`，通过轮询或 SSE 跟踪进度。[八个原生异步提交端点](docs/API.md#native-asynchronous-lifecycle)都需要 `Idempotency-Key`。只在重试相同请求时复用原键。
- **能力查询**使用 `GET /api/v1/capabilities`。提交前可检查可用设备、音色模式和模型支持的控制项。

<details>
<summary>预览本地双语 API 指南</summary>

打开[本机 Swagger](http://127.0.0.1:20810/docs) 或访问服务的 `/openapi.json`。Swagger 资源随项目提供。启用鉴权后，客户端发送 `Authorization: Bearer <key>`。服务端 `.env` 不会将配置传回客户端终端。

[![本地 Swagger 中的快速开始](https://gcore.jsdelivr.net/gh/wlf186/audio-intel@1cd27eca229e5ec1ba3e64acfaecc70912665085/docs/assets/readme/api-docs.webp)](docs/assets/readme/api-docs.webp)

</details>

## 安全与数据归属

模型安装后，核心语音推理可离线运行。任务、源文件和结果默认保留在本机，直到主动清理。工作台默认对转写下载启用脱敏。[API 原始产物](docs/API.md#on-demand-redacted-transcript-export--按需脱敏导出)可能包含未脱敏的姓名与正文。

可选的[转写导读](docs/WORKSPACES.md#转写导读--transcript-guide)会将原稿文字发送到用户配置的 Chat Completions 服务（包括本机 Ollama），一并发送定位标记。导读按时间顺序提炼标题和小结，提供完整原稿和速览两种阅读与导出方式。无需此步骤时保持关闭即可。

<a name="与普通模型演示的区别"></a>

## 工作原理

ASR 和 TTS 分别从持久化 SQLite 队列取任务，共享 GPU 使用权，支持进度、取消和重试。音频缓存设有上限，重复更新会合并写入，减少 SSD 磨损。详见[架构与存储](docs/ARCHITECTURE.md#persistence-and-cleanup)。

## 文档

[全部指南](docs/README.md) · [Ubuntu](docs/INSTALL.md) · [Windows](docs/WINDOWS.md) · [API 参考](docs/API.md) · [故障排查](docs/TROUBLESHOOTING.md)

## 支持与贡献

[反馈问题](https://github.com/wlf186/audio-intel/issues)时请附版本、平台和复现步骤，先移除隐私内容及凭据。参见[贡献指南](CONTRIBUTING.md)。

## 许可证

自有代码采用 [Apache 2.0](LICENSE) 许可。[模型权重和第三方材料](THIRD_PARTY_NOTICES.md)沿用各自许可。

本项目独立、非官方，以非商业方式维护，未获得 CD PROJEKT RED、R. Talsorian Games 或任何相关权利方的授权、赞助、认可或背书。详见[品牌与项目身份声明](BRAND_NOTICE.md)。
