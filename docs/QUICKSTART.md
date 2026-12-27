# Use the workbench · 使用工作台

[English](#english) · [简体中文](#简体中文) · [Documentation / 文档导航](README.md) · [API quick start / 接入 API](API_QUICKSTART.md)

## English

Start with a short recording or a few lines of text. A first run loads the model into memory and can take longer than the next task. After setup, the core speech tools can run offline.

### Install on one computer

- Use Ubuntu 22.04/24.04 x86_64 or native Windows 11 x64. Plan for **16 GB RAM** at minimum, preferably 32 GB. With 16 GB, start with a 0.6B model.
- For CPU and NVIDIA GPU support choose **full** (default). Leave at least 55 GiB free, preferably 70 GiB. For GPU inference, check `nvidia-smi` and CUDA 13 driver support. The 0.6B and 1.7B models require 3,840 and 7,936 MiB of total VRAM respectively. Other applications can still exhaust free VRAM.
- **CPU-only** includes the same models with slower inference. Allow at least 40 GiB on Linux, preferably 50 GiB or more. Windows may need additional cache space. Replace `setup all` with `setup all --profile cpu` **before installing**.
- Install [Node.js](https://nodejs.org/) 24 LTS (minimum 22.20) and Git. Setup needs internet access to download Python runtimes, packages and model weights. No separate Python environment management is needed.

**Use a fresh folder** and follow the [Ubuntu](#ubuntu) or [Windows](#windows-11) commands below. Already running a copy? See [Upgrading](UPGRADE.md). The commands restrict access to this computer because the service defaults to all IPv4 interfaces with authentication off. Exported variables override `.env`. Check that `doctor` reports `listener.host` as `127.0.0.1` before starting. For LAN access, configure a strong `AUDIO_INTEL_API_KEY` and [HTTPS](HTTPS.md) before changing the bind address.

### First transcript

1. When the final health check returns `status` of `ok`, open [the local workbench](http://127.0.0.1:20810). Select **New audio transcription** under **Transcribe** (also labeled **Transcription** or **ASR** depending on width). Drop in a short WAV or MP3 containing speech.
2. Leave **Speaker count** on **Auto**. Pick a 0.6B model and select **CPU** if GPU is unavailable. On a phone, expand **Transcription settings → Advanced settings** to find these controls. Choose **Start transcription**.
3. Open **View submitted task** or **Tasks & results**. When the transcript appears, play a segment to check the words and rename speakers as needed.
4. Choose **Export transcript → SRT → Download** for timed subtitles. Open the file and check that it contains timestamps and speech. For a document you can edit, choose **Word (DOCX)**.

### Try another workflow

- **Slides and discussion.** In **New video transcription**, select a narrated MP4. Keep automatic picture detection and start transcription. Check the pictures next to the transcript, then use **Export transcript** to download HTML or Word. Review sensitive slides separately. Text redaction leaves pictures intact. [Video guide](VIDEO_TRANSCRIPTION.md)
- **Read text aloud.** Under **Synthesize → Text**, enter “The afternoon train leaves at four.” Choose **Preset voice**, select a voice and click **Generate speech**. Open **View submitted task** to listen and download.
- **Use your own voice.** Choose **Voice clone → One-time reference** in the synthesis settings. Upload a clear recording of yourself or a consenting speaker. Wait for automatic recognition, correct the reference transcript to match the audio, then generate speech from the new text. For reuse, select a person and sample under **Voiceprint library**. [Reference ranges](API.md#manual-voiceprint-reference-ranges)
- **Make an audiobook.** In **Synthesize → Document**, select **Upload new document**. Start with a short EPUB or text-based PDF. Check **Preview text**, select one section to try, choose a preset and generate speech. On success, click **Open audiobook**. For a portable copy, use **Download book → Read-along page (HTML)**. The file includes the audio. [Document guide](DOCUMENT_TTS.md)

  For a longer book on [`main` after v0.1.52](UPGRADE.md#audiobook-upgrade), click **Choose sections** next to **Download book**. All synthesized sections start selected. Uncheck the table of contents, keep at least one track and click **Apply selection**. [Download MP3 or offline HTML](DOCUMENT_TTS.md#整本下载与选段--whole-book-downloads) without synthesizing again.

**Privacy.** Inputs and results persist on the service machine until removed. Removing a document import leaves submitted tasks intact. Optional [transcript guides](API.md#转写导读--transcript-guide) send original transcript text and position markers to your configured model service. Leave automatic guides off and skip **Generate titles and summaries** to avoid sending that text.

[Service controls](#service-controls--服务管理) · [Troubleshooting](TROUBLESHOOTING.md) · [Project home](../README.md)

## 简体中文

第一次可以用一段短录音或几行文字试试。首次任务需要加载模型，耗时可能比后续任务长。安装完成后，核心语音功能可离线使用。

### 在一台电脑上安装

- 支持 Ubuntu 22.04/24.04 x86_64 和原生 Windows 11 x64。内存至少 **16 GB**，推荐 32 GB。16 GB 机器建议从 0.6B 模型开始。
- 默认 **full 全量配置** 支持 CPU 和 NVIDIA GPU。磁盘至少留出 55 GiB，推荐 70 GiB。使用 GPU 时先检查 `nvidia-smi` 和 CUDA 13 驱动支持。0.6B、1.7B 模型分别要求总显存达到 3840、7936 MiB，运行时仍可能因其他程序占用显存而失败。
- **CPU-only** 保留全部模型，推理较慢。Linux 至少预留 40 GiB，建议 50 GiB 以上，Windows 可能需要额外缓存空间。请在安装前把 `setup all` 换成 `setup all --profile cpu`。
- 先安装 [Node.js](https://nodejs.org/) 24 LTS（最低 22.20）和 Git。首次安装需联网下载 Python 运行时、依赖和模型权重，无需自行管理虚拟环境。

在**全新目录**执行下方 [Ubuntu](#ubuntu) 或 [Windows](#windows-11) 命令。已有部署请看[升级指南](UPGRADE.md)。服务默认监听所有 IPv4 网卡，未开启鉴权，示例将访问范围限制在本机。外部环境变量优先于 `.env`，启动前确认 `doctor` 报告的 `listener.host` 为 `127.0.0.1`。开放局域网访问前先配置强随机 `AUDIO_INTEL_API_KEY` 和 [HTTPS](HTTPS.md)，再调整监听地址。

### 完成第一次转写

1. 最后一条健康检查命令返回的 `status` 为 `ok` 后，打开[本地工作台](http://127.0.0.1:20810)，在「转写」中选择「新建音频转写」，拖入一段有人说话的 WAV 或 MP3。
2. 「说话人数」保留「自动」。选择 0.6B 模型，没有可用 GPU 时选 CPU。手机上先展开「转写设置 → 高级设置」即可找到模型和设备选项。点击「开始转写」。
3. 点击「查看本次任务」或进入「任务与结果」。结果出现后播放一个片段，核对文字，按需重命名说话人。
4. 选择「导出转写 → SRT → 下载」，打开字幕文件检查时间戳和发言内容。需要继续编辑可选 Word（DOCX）。

### 再试一个场景

- **视频转图文稿**。在「新建视频转写」选择带讲解的 MP4，保留自动画面检测，开始转写。对照正文检查画面，再从「导出转写」下载 HTML 或 Word。文字脱敏不会遮盖图片，分享前请单独检查敏感画面。[音视频转写指南](VIDEO_TRANSCRIPTION.md)
- **朗读短文本**。在「合成 → 文本合成」输入“下午四点的列车就要出发了。”，选择「预置音色」和具体音色，点击「生成语音」。点击「查看本次任务」即可试听和下载。
- **使用自己的声音**。在合成设置中选择「声音克隆 → 一次性参考」，上传本人或已取得说话人许可的清晰录音。等待自动识别，修正参考文本使其与录音吻合，再用新文本生成语音。已有样本可从「声纹库」选择人员和样本。[参考区间](API.md#manual-voiceprint-reference-ranges)
- **制作有声书**。进入「语音合成 → 文档合成」，点击「上传新文档」，先试一本短篇 EPUB 或文字版 PDF。「预览正文」后选一段，选择预置音色并生成语音。任务成功后点击「打开有声书」，也可从「整本下载 → 听读网页（HTML）」下载内含音频的离线文件。[文档合成指南](DOCUMENT_TTS.md)

  合成多段后，使用 [v0.1.52 之后的 `main` 版本](UPGRADE.md#audiobook-upgrade)可在「整本下载」旁点击「选择分段」。默认全选已合成的分段。取消目录等不需要的部分，至少保留一段音频，点「应用选择」后[下载 MP3 或离线 HTML](DOCUMENT_TTS.md#整本下载与选段--whole-book-downloads)，无需重新合成。

**隐私提示**。任务输入和结果持续保存在服务所在电脑，直至主动删除。移除已导入文档不会删除已提交的任务。可选的[转写导读](API.md#转写导读--transcript-guide)会向自行配置的模型服务发送原稿文字和定位标记。如需避免发送，保持自动导读关闭，也不要手动点击「提炼标题与小结」。

[服务管理](#service-controls--服务管理) · [故障排查](TROUBLESHOOTING.md) · [中文首页](../README_CN.md)

## Ubuntu

Review [requirements](#install-on-one-computer) first. Check that Corepack is available. The system Python runs `doctor`. Run each line in order and stop on errors. Missing models before setup are expected.

先检查[安装要求](#在一台电脑上安装)并确认 Corepack 可用。系统 Python 用于运行 `doctor`。逐行执行，报错时停下排查。安装前提示缺少模型属于正常现象。

```bash
sudo apt-get update
sudo apt-get install -y git curl tar coreutils python3
node --version
corepack --version
git clone https://github.com/wlf186/audio-intel.git
cd audio-intel
(set -C; printf '%s\n' 'AUDIO_INTEL_HOST=127.0.0.1' > .env)
./service.sh doctor
./service.sh setup all
./service.sh start all
curl -fsS http://127.0.0.1:20810/api/v1/health
```

[First transcript](#first-transcript) · [完成第一次转写](#完成第一次转写) · [Linux setup / 详细安装](INSTALL.md)

## Windows 11

Review [requirements](#install-on-one-computer) first. Use PowerShell, Git for Windows, Node.js with npm/npx and a short local NTFS path. Run each line in order and stop on errors. Missing models before setup are expected.

先检查[安装要求](#在一台电脑上安装)，使用 PowerShell、Git for Windows、带 npm/npx 的 Node.js 和本地 NTFS 短路径。逐行执行，报错时停下排查。安装前提示缺少模型属于正常现象。

```powershell
node --version
npm.cmd --version
New-Item -ItemType Directory -Path C:\ai -Force | Out-Null
Set-Location C:\ai
git clone https://github.com/wlf186/audio-intel.git
Set-Location audio-intel
New-Item -Path .env -ItemType File -Value 'AUDIO_INTEL_HOST=127.0.0.1'
.\service.cmd doctor
.\service.cmd setup all
.\service.cmd start all
Invoke-RestMethod http://127.0.0.1:20810/api/v1/health
```

[First transcript](#first-transcript) · [完成第一次转写](#完成第一次转写) · [Windows setup / 详细安装](WINDOWS.md)

## Service controls / 服务管理

Run these commands from the repository root. The service keeps running when the terminal closes. Finish or cancel active tasks before stopping.

在仓库根目录运行以下命令。关闭终端后服务仍在后台运行，停服前先等任务结束或取消完成。

| Action / 操作 | Ubuntu | Windows |
| --- | --- | --- |
| Check status / 查看状态 | `./service.sh status` | `.\service.cmd status` |
| Inspect logs / 查看日志 | `./service.sh logs all` | `.\service.cmd logs all` |
| Stop / 停止 | `./service.sh stop all` | `.\service.cmd stop all` |
| Start again / 再次启动 | `./service.sh start all` | `.\service.cmd start all` |
| Apply a new port or API key / 应用新端口或密钥 | `./service.sh restart all` | `.\service.cmd restart all` |
