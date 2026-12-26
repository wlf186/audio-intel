# API 快速开始 / API quick start

[工作台与安装 / Setup](QUICKSTART.md) · [完整 API / Reference](API.md) · [文档目录 / All guides](README.md)

用一句话生成 WAV，再转写为字幕。两个示例都在你部署的服务上运行，无需 OpenAI 账号。短请求可用[同步接口](#openai-compatible-audio)，长录音建议用[异步任务](#native-asynchronous-jobs)。

Generate a WAV from one sentence, then turn speech into subtitles. Both examples call your own deployment. No OpenAI account is needed. Use [synchronous audio](#openai-compatible-audio) for short clips or [native jobs](#native-asynchronous-jobs) for long recordings.

## 准备 / Before you start

1. 启动 API、ASR 和 TTS。在服务地址打开 `/docs` 查看交互示例，`/openapi.json` 提供字段定义。两个示例都显式选择 CPU，适用于 full 和 CPU-only。
2. 在**客户端**设置 `AUDIO_INTEL_BASE_URL`，默认 `http://127.0.0.1:20810`。启用鉴权时，通过已有密钥管理方式设置 `AUDIO_INTEL_API_KEY`。服务端 `.env` 不会填充客户端变量。使用 HTTPS 时先[信任本地 CA](HTTPS.md)。
3. 将代码分别保存到空的可写目录，使用带有 `httpx` 的 Python 运行。项目 API 环境已包含此依赖。示例会创建真实任务并写入当前目录，请为重复运行另选输出文件名。

Start the API and both workers. Visit `/docs` on the server for interactive examples and `/openapi.json` for schemas. Both examples select CPU explicitly on either profile. In the **client** environment, set `AUDIO_INTEL_BASE_URL` if the server differs from `http://127.0.0.1:20810`. Supply `AUDIO_INTEL_API_KEY` from your credential source if required. The service's `.env` does not set these variables in a client shell. [Trust your local CA](HTTPS.md) for HTTPS.

Save each block as a Python file in an empty writable directory. Run it with Python and `httpx`, already included in the API runtime. These create real jobs. Choose new output names for repeat runs.

| 环境 / Environment | 运行示例 / Run a saved example |
| --- | --- |
| Linux | `/path/to/audio-intel/.runtime/api/bin/python speech.py` |
| Windows PowerShell | `& 'C:\ai\audio-intel\.runtime\api\Scripts\python.exe' .\speech.py` |

## OpenAI-compatible audio

**同步合成和转写** · 将以下代码保存为 `speech.py`。先下载 `speech.wav`，再把它发给本地转写接口，终端会显示识别文本。只有 TTS 服务时，可省略最后的转写步骤。

Save as `speech.py`. The first request downloads `speech.wav`. The second prints its transcription. Omit the second request for a TTS-only setup. Use `GET /v1/models` for local model IDs.

```python
import os
import httpx

base = os.getenv("AUDIO_INTEL_BASE_URL", "http://127.0.0.1:20810")
key = os.getenv("AUDIO_INTEL_API_KEY")
headers = {"Authorization": f"Bearer {key}"} if key else {}

with httpx.Client(base_url=base, headers=headers, timeout=600) as client:
    speech = {
        "model": "qwen3-tts-0.6b", "voice": "Ryan", "language": "English",
        "input": "The meeting starts at nine.", "response_format": "wav",
        "compute_device": "cpu",
    }
    with client.stream("POST", "/v1/audio/speech", json=speech) as response:
        response.raise_for_status()
        with open("speech.wav", "xb") as output:
            for chunk in response.iter_bytes():
                output.write(chunk)

    with open("speech.wav", "rb") as audio:
        response = client.post("/v1/audio/transcriptions", files={"file": audio},
            data={"model": "qwen3-asr-0.6b", "compute_device": "cpu"})
    print(response.raise_for_status().json()["text"])
```

## Native asynchronous jobs

**异步转写和字幕下载** · 将以下代码保存为 `subtitles.py`。使用上一步的 `speech.wav`，也可换成自己的录音。提交后记录幂等键和任务地址。轮询时若收到 304，继续等待。成功后按结果中的实际文件名下载 `speech.srt`。

Save as `subtitles.py`. Use the previous WAV or substitute your own recording. Keep the submission key and status URL. A 304 means nothing changed. After success, use the returned artifact name for the download URL. The local filename can differ.

> 原始字幕附件不应用网页导出的脱敏规则。分享前请检查内容，或使用[按需脱敏导出](API.md#on-demand-redacted-transcript-export--按需脱敏导出)。
>
> The raw subtitle artifact bypasses the Web UI's export redaction. Review it before sharing or use the [redacted export endpoint](API.md#on-demand-redacted-transcript-export--按需脱敏导出).

```python
import os
import time
import uuid
from urllib.parse import quote
import httpx

base = os.getenv("AUDIO_INTEL_BASE_URL", "http://127.0.0.1:20810")
key = os.getenv("AUDIO_INTEL_API_KEY")
headers = {"Authorization": f"Bearer {key}"} if key else {}
request_key = uuid.uuid4().hex  # Reuse this value when retrying this same upload.
print("Idempotency-Key", request_key, flush=True)

with httpx.Client(base_url=base, headers=headers, timeout=120) as client:
    with open("speech.wav", "rb") as audio:
        response = client.post("/api/v1/asr/jobs", files={"file": audio},
            headers={"Idempotency-Key": request_key},
            data={"model": "qwen3-asr-0.6b", "compute_device": "cpu", "export_formats": "srt"})
    job = response.raise_for_status().json()
    status_url = job["status_url"]
    print(status_url, flush=True)
    deadline = time.monotonic() + 3600
    poll_headers = {}
    while job["state"] in {"queued", "running"}:
        if time.monotonic() >= deadline:
            raise TimeoutError(f"Resume polling {status_url}")
        time.sleep(job["poll_after_seconds"])
        response = client.get(status_url, headers=poll_headers)
        if response.status_code == 304:
            continue
        job = response.raise_for_status().json()
        poll_headers = {"If-None-Match": response.headers["ETag"]}
    if job["state"] != "succeeded":
        raise RuntimeError(job.get("error_message") or job["state"])

    result = client.get(job["result_url"]).raise_for_status().json()
    name = next(a["name"] for a in result["artifacts"] if a["name"].endswith(".srt"))
    url = f"{status_url}/artifacts/{quote(name, safe='')}"
    with client.stream("GET", url) as response:
        response.raise_for_status()
        with open("speech.srt", "xb") as output:
            for chunk in response.iter_bytes():
                output.write(chunk)
```

首次提交返回 202，相同请求携原键重放返回 200。脚本每次运行都会创建新键。上传中断时请将 `request_key` 改为首次打印的值，重试同一份文件和参数。已有任务地址时直接继续轮询。客户端超时不会取消服务端任务。

First acceptance returns 202. Replaying the same request with its key returns 200. Each run generates a fresh key. After a lost submission response, set `request_key` to the printed value and reuse the identical file and fields. If you know the status URL, resume polling instead. A client timeout leaves the job on the server.

## 排错 / Troubleshooting

| HTTP | 处理方式 | Action |
| --- | --- | --- |
| 400 | 检查原生提交的幂等键 | Supply an 8–128 character `Idempotency-Key` for native submissions. |
| 401 | 在客户端设置正确的密钥 | Check the client's Bearer key. |
| 409 | 检查原请求和任务状态 | Verify replay inputs and wait for success before reading results. |
| 422 | 核对模型、音色和输入字段 | Inspect `GET /api/v1/capabilities` and the response details. |
| 429 | 按响应建议等待并复用原键 | Honor `Retry-After` and reuse the key for the same submission. |
| 503 | 检查模型及设备可用性 | Check available models and devices. An unavailable GPU never silently switches to CPU. |

[异步合成 / Native TTS](API.md#submit-preset-tts) · [批量合成 / Ordered sequences](API.md#submit-an-ordered-tts-sequence) · [实时进度 / SSE](API.md#polling-sse-and-results) · [视频 / Video](VIDEO_TRANSCRIPTION.md) · [文档合成 / Documents](DOCUMENT_TTS.md)
