<p align="center"><img src="https://gcore.jsdelivr.net/gh/wlf186/audio-intel@1cd27eca229e5ec1ba3e64acfaecc70912665085/frontend/public/sandevistan-audio.svg" width="76" alt="Sandevistan Audio"></p>

<h1 align="center">Sandevistan Audio</h1>

<p align="center"><strong>Local transcription, voice cloning and audiobooks on Windows and Linux</strong></p>

<p align="center">
  Turn meetings into speaker-labeled transcripts, lectures into illustrated notes and books into audio.
  After setup, Qwen3-ASR and Qwen3-TTS run offline through a bilingual Web UI or an OpenAI-compatible audio API.
</p>

<p align="center">
  <strong><a href="docs/QUICKSTART.md#english">Use the workbench</a>　·　<a href="docs/API_QUICKSTART.md">Connect via API</a></strong><br>
  <a href="README_CN.md">简体中文</a> ·
  <a href="#compatibility-and-hardware">Hardware</a> ·
  <a href="#quick-start">Install</a> ·
  <a href="docs/README.md">Documentation</a> ·
  <a href="https://github.com/wlf186/audio-intel/releases">Releases</a>
</p>

<p align="center">
  <a href="https://github.com/wlf186/audio-intel/actions/workflows/linux.yml"><img alt="Linux CI" src="https://github.com/wlf186/audio-intel/actions/workflows/linux.yml/badge.svg"></a>
  <a href="https://github.com/wlf186/audio-intel/actions/workflows/windows.yml"><img alt="Windows CI" src="https://github.com/wlf186/audio-intel/actions/workflows/windows.yml/badge.svg"></a>
  <a href="https://github.com/wlf186/audio-intel/releases"><img alt="Latest release" src="https://img.shields.io/github/v/release/wlf186/audio-intel"></a>
  <a href="LICENSE"><img alt="Code license: Apache 2.0" src="https://img.shields.io/badge/code%20license-Apache--2.0-blue"></a>
</p>

<a name="interface-preview"></a>

Images missing? [View originals](docs/assets/readme/en-US) or [download the source ZIP](https://github.com/wlf186/audio-intel/archive/refs/heads/main.zip), unzip and open `docs/assets/readme/index.html` for the offline gallery.

[![Illustrated video transcript of a moonrise lesson, with a seekable timeline, slides and two speakers](https://gcore.jsdelivr.net/gh/wlf186/audio-intel@1cd27eca229e5ec1ba3e64acfaecc70912665085/docs/assets/readme/en-US/video-reading.webp)](docs/assets/readme/en-US/video-reading.webp)

*[Select a video frame](docs/VIDEO_TRANSCRIPTION.md) to revisit the discussion, then export the slides and text to Word or offline HTML. Screenshots use fictional examples and simulated speech processing.*

<a name="typical-uses"></a>

## What it does

| Start with | What you can do |
| --- | --- |
| [A meeting or interview](docs/QUICKSTART.md#first-transcript) | Separate speakers, name them, replay individual words and export subtitles (SRT/VTT), text, JSON, HTML or DOCX. One Audio enhancement switch controls local noise reduction and quiet-speech gain. |
| [A recorded class](docs/VIDEO_TRANSCRIPTION.md) | Resume interrupted video uploads, detect slide changes, review pictures and choose which to include in the illustrated transcript. Default upload limits are 25 GiB for video and 4 GiB for audio. |
| [A book or document](docs/DOCUMENT_TTS.md) | Preview chapters from EPUB, text PDF, DOCX, XLSX, PPTX, Markdown or TXT. Select chapters, resume synthesis after interruptions and download album-tagged MP3 or searchable [HTML audiobooks](docs/DOCUMENT_TTS.md#有声书-html) with offline playback, position saving and EPUB/PDF illustrations. |
| [Text and a voice](docs/QUICKSTART.md#try-another-workflow) | Use preset voices, clone a consenting speaker from a recording or a saved sample, or describe a new voice with 1.7B VoiceDesign. Save WAV, FLAC or MP3. |

**[Offline audiobook](docs/DOCUMENT_TTS.md#有声书-html)** · Follow the highlighted passage and resume where you stopped. On [v0.1.53 and later](docs/UPGRADE.md#audiobook-upgrade), [choose sections at download](docs/DOCUMENT_TTS.md#整本下载与选段--whole-book-downloads) to leave out the table of contents without generating audio again. Whole-book HTML and MP3 keep the original cover when reliably identified.

[![The Light Across the Lake in the offline reader with chapter navigation, illustration and playback controls](https://gcore.jsdelivr.net/gh/wlf186/audio-intel@1cd27eca229e5ec1ba3e64acfaecc70912665085/docs/assets/readme/en-US/audiobook.webp)](docs/assets/readme/en-US/audiobook.webp)

<details>
<summary>Explore the meeting transcript, voice reference editor, audio player and task history</summary>

V1 matches voices by speaker by default. Replay important passages when voices overlap or guests are unknown. [Speaker evaluation and limitations](docs/SPEAKER_FINAL.md)

[Voiceprints and hotwords](docs/LIBRARY.md) help recognize recurring speakers and specialized vocabulary. You can [correct a name](docs/API.md#asr-speaker-names-and-notes) in a single transcript without rewriting other jobs.

[![Two named speakers with timestamps and segment replay](https://gcore.jsdelivr.net/gh/wlf186/audio-intel@1cd27eca229e5ec1ba3e64acfaecc70912665085/docs/assets/readme/en-US/asr-workspace.webp)](docs/assets/readme/en-US/asr-workspace.webp)

Check the recognized words against the reference before generating speech. Library samples support [3–30 second ranges](docs/API.md#manual-voiceprint-reference-ranges).

[![One-time voice clone with a reference recording and editable transcript](https://gcore.jsdelivr.net/gh/wlf186/audio-intel@1cd27eca229e5ec1ba3e64acfaecc70912665085/docs/assets/readme/en-US/voice-clone.webp)](docs/assets/readme/en-US/voice-clone.webp)

[![Synthesized speech with a waveform and WAV download](https://gcore.jsdelivr.net/gh/wlf186/audio-intel@1cd27eca229e5ec1ba3e64acfaecc70912665085/docs/assets/readme/en-US/tts-workspace.webp)](docs/assets/readme/en-US/tts-workspace.webp)

[![Task history with status, elapsed time and storage use](https://gcore.jsdelivr.net/gh/wlf186/audio-intel@1cd27eca229e5ec1ba3e64acfaecc70912665085/docs/assets/readme/en-US/job-history.webp)](docs/assets/readme/en-US/job-history.webp)

</details>

## Compatibility and hardware

Use **Ubuntu 22.04/24.04 x86_64** or **native Windows 11 x64**. Start with 16 GB of RAM and a 0.6B model. We recommend 32 GB, especially for larger models.

| Installation | Compute | Free disk space |
| --- | --- | --- |
| The recommended **full** profile | NVIDIA GPU (BF16) by default for API submissions, CPU (FP32) available | 55 GiB minimum, 70 GiB recommended |
| CPU-only | Same models, CPU (FP32) by default, slower inference | 40 GiB minimum, 50 GiB recommended on Linux |

Allow room for downloads and recordings. The Linux CPU-only installation uses about 29 GiB for models plus project runtimes before caches and task data. Windows caches can be larger.

GPU inference needs a CUDA 13 compatible NVIDIA driver and at least **3,840 MiB** total VRAM for 0.6B or **7,936 MiB** for 1.7B. Other applications can still exhaust free memory. Explicit requests for an unavailable GPU return `503`. Choose CPU in the workbench or pass `compute_device=cpu`.

Windows CI covers service lifecycle and simulated tasks. Windows GPU inference with real models, macOS and ARM remain unverified. There is no official container image.

## Quick Start

**Before starting**, note that the service defaults to all IPv4 interfaces with authentication off. The [workbench tutorial](docs/QUICKSTART.md#english) binds a fresh installation to `127.0.0.1`. Configure an API key and [HTTPS](docs/HTTPS.md) before enabling LAN access.

1. Install Git and Node.js 24 LTS (minimum 22.20). Ubuntu also needs system `python3`, curl, tar and Corepack. Setup downloads the project runtimes and models.
2. Follow the commands for [Ubuntu](docs/QUICKSTART.md#ubuntu) or [Windows 11](docs/QUICKSTART.md#windows-11). For CPU-only, replace the full setup command in the tutorial before running it.

   - <a name="ubuntu-2204--2404-x86_64"></a>**Ubuntu** — Run `./service.sh setup all` or `./service.sh setup all --profile cpu`, then `./service.sh start all`.
   - <a name="native-windows-11-x64"></a>**Windows** — Run `.\service.cmd setup all` or `.\service.cmd setup all --profile cpu`, then `.\service.cmd start all`.

3. Visit [the local workbench](http://127.0.0.1:20810) at the default port. Choose **New audio transcription** or **New video transcription**, submit a short recording and open **Tasks & results**. [Export your first subtitles](docs/QUICKSTART.md#first-transcript).

Already installed? [Check the upgrade steps](docs/UPGRADE.md) before changing profiles or updating the service.

## API and integrations

[Run the Python examples](docs/API_QUICKSTART.md) to turn one sentence into a WAV file, transcribe it and download timed subtitles. Both examples work on CPU. No external account is required.

- **OpenAI-compatible audio** for short requests. Use `POST /v1/audio/speech` and `POST /v1/audio/transcriptions`. Discover local models at `GET /v1/models`.
- **Native jobs** for longer work. Submit to `POST /api/v1/asr/jobs` or `POST /api/v1/tts/jobs` and track progress with polling or SSE. The [eight native asynchronous submission endpoints](docs/API.md#native-asynchronous-lifecycle) require an `Idempotency-Key`. Reuse it only for retries of the same submission.
- **Discovery** via `GET /api/v1/capabilities`. Check available devices, voice modes and supported model controls before constructing requests.

<details>
<summary>Preview the bilingual API guide</summary>

Open [local Swagger](http://127.0.0.1:20810/docs) or fetch `/openapi.json` on your server. All Swagger assets are hosted locally. Authenticated clients send `Authorization: Bearer <key>`. Client shells do not inherit service settings from `.env`.

[![Quick start in the locally hosted Swagger guide](https://gcore.jsdelivr.net/gh/wlf186/audio-intel@1cd27eca229e5ec1ba3e64acfaecc70912665085/docs/assets/readme/api-docs.webp)](docs/assets/readme/api-docs.webp)

</details>

## Security and data ownership

After setup, core speech inference runs offline. Tasks, source files and results persist locally by default until deleted. The Web UI enables transcript redaction by default. [Raw API artifacts](docs/API.md#on-demand-redacted-transcript-export--按需脱敏导出) can include unredacted names and text.

Optional [transcript guides](docs/WORKSPACES.md#转写导读--transcript-guide) use original transcript text sent to your configured Chat Completions service (including local Ollama) along with location markers. They add chronological titles and summaries for full-source and overview reading and export. Leave guides off to avoid sending this text.

<a name="why-it-is-different"></a>

## How it works

Separate ASR and TTS workers run jobs from persistent SQLite queues. They share GPU access, report progress and support cancellation and retries. Bounded audio caches and batched updates reduce SSD wear. [Architecture and storage](docs/ARCHITECTURE.md#persistence-and-cleanup)

## Documentation

[All guides](docs/README.md) · [Ubuntu](docs/INSTALL.md) · [Windows](docs/WINDOWS.md) · [API reference](docs/API.md) · [Troubleshooting](docs/TROUBLESHOOTING.md)

## Support and contributing

[Report a problem](https://github.com/wlf186/audio-intel/issues) with the version, platform and steps to reproduce. Remove private content and credentials first. [Contribution guide](CONTRIBUTING.md)

## License

[Apache 2.0](LICENSE) covers project-owned code. [Model weights and third-party materials](THIRD_PARTY_NOTICES.md) retain their own licenses.

This independent, unofficial project is maintained on a non-commercial basis. It has not been authorized, sponsored, approved, or endorsed by CD PROJEKT RED, R. Talsorian Games or any related rights holder. [Brand and project status](BRAND_NOTICE.md)
