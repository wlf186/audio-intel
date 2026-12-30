from __future__ import annotations

from copy import deepcopy
from typing import Any

from .model_registry import asr_enhancement_model, asr_models, tts_models
from .asr_enhancement import strength_capabilities
from .optimization_budget import CALL_BUDGET_CAPABILITY


API_DESCRIPTION = r"""
> **项目身份 / Project status**
>
> 本项目是独立、非官方、以非商业方式维护的开源项目，未获得 CD PROJEKT RED、R. Talsorian Games 或任何相关权利方的授权、赞助、认可或背书，与其不存在隶属关系。`Sandevistan` 名称及相关第三方知识产权的权利归各自权利人所有。 / This is an independent, unofficial open-source project maintained on a non-commercial basis. It has not been authorized, sponsored, approved, or endorsed by CD PROJEKT RED, R. Talsorian Games, or any related rights holder, and is not affiliated with them. Rights in the Sandevistan name and related third-party intellectual property remain with their respective owners.

## 文档朗读处理 / Document narration processing

新文档预览接受 `narration_options` JSON 对象，文档任务提交接受同名 JSON 字符串表单字段。默认跳过有证据的 `page_number`、`note_reference`、`note_body`、重复页眉页脚、目录定位符与新版分析识别的网址，原文保留并在预览中区分样式；普通数字和参考文献条目保留。`natural_pauses` 默认开启，段落／章节增加 350／700 ms 静音，普通块间隔仍为 180 ms。API 的 `overrides` 使用原文 Unicode code point `[start,end)` 偏移及 `speak`／`skip`，最多 1000 项，必须绑定当前 `analysis_revision`。预览和提交选项必须一致；过期版本 409，非法范围 422。

New previews accept a `narration_options` JSON object and document submissions accept the same options as a JSON form string. High-confidence page numbers, note references, note bodies, repeated running headers/footers contents locators and visible URLs recognized in v3 analyses are skipped by default while retained in the annotated source preview. Ordinary numbers and bibliography entries remain. Natural pauses add 350/700 ms at paragraphs/chapters; ordinary chunks retain 180 ms. API-only range overrides use Unicode code-point offsets, not UTF-16 or byte offsets, and require the current analysis revision. Options are part of preview identity and idempotency. Capability discovery publishes categories and defaults; text windows return annotations and boundaries.

PDF 解析 v10 按行配对分离的日期、编号和跳转页码。已确认的出处、引注和导读定位分别沿用 `bibliography`、`note_reference`、`toc_locator`。预览 `diagnostics` 列出待核对页码，正文接口的 `pdf_joins` 是当前窗口中可在连续阅读时省略的换行符的绝对 Unicode 码点位置。旧版或其他格式可为 null。

PDF v10 pairs detached labels, dates and linked locators. Source sections, references and page links honor the existing narration options. Review uncertain pages in preview diagnostics. The text endpoint returns optional `pdf_joins` for continuous reading. These are absolute code-point offsets of soft newlines in this window. Keep raw text and offsets unchanged.

旧导入可通过 `POST /api/v1/tts/document-imports/{identifier}/reanalyze`（必需 `Idempotency-Key`）显式重新分析，失败保留旧解析。新任务快照固定处理结果；旧任务、重试检查点和历史音频不自动改写。

Reanalyze retained imports explicitly with `POST /api/v1/tts/document-imports/{identifier}/reanalyze` and an `Idempotency-Key`. Failed reanalysis preserves the last successful parse. New snapshots freeze the narration plan; existing jobs, retry checkpoints and audio are not rewritten.

## ASR 分块输入 / ASR chunk input

ASR 转写和对齐默认按原采样边界读取已保存的 16 kHz 单声道 PCM16 原音或增强音，不再重复生成分块 WAV；音频量化结果、VAD 分块、模型精度和批次规则保持一致。服务端 `AUDIO_INTEL_ASR_CHUNK_INPUT` 未设置或空值使用 `range`；`wav` 恢复旧分块文件路径，其他值启动报错，修改后须按维护流程重启。它不是 HTTP 请求参数，也不改变请求／结果结构。原始上传、归一化音轨、实际增强音及最终产物仍正常保存，分块免落盘不表示任务总写入为零。

ASR transcription and alignment read exact sample intervals from the saved 16 kHz mono PCM16 original or enhanced track, avoiding duplicate chunk WAVs while preserving audio quantization, VAD boundaries, model precision and batching. The server setting `AUDIO_INTEL_ASR_CHUNK_INPUT` defaults to `range` when absent or empty; `wav` restores legacy chunk files. Other values fail startup; restart through the maintenance procedure after changes. This is not an HTTP request field and changes no request/result schema. Uploaded originals, normalized audio, applied enhancement and final artifacts still write normally; eliminating chunk files does not eliminate all task writes.

PCM16 WAV artifact waveforms use one bounded read pass; window peaks use fixed-size blocks with unchanged bins, cache and concurrency limits. / PCM16 WAV 产物波形单遍读取，窗口波形按固定块聚合，分箱、缓存和并发限制不变。

## 执行器异常退出 / Unexpected executor exit

ASR 音轨采用内存优先、按需落盘缓存；缓存上限由服务端 `AUDIO_INTEL_ASR_AUDIO_CACHE_MAX_BYTES` 控制（默认 4 GiB，且不超过任务内存预算的 25%，0 为直接落盘），无需新增请求参数。归一化不重写缓存。

`AsrResourceLimitError` 表示 ASR 主机内存或工作空间不足。真实 CPU 任务在出队后、解码前检查模型预计内存与系统余量，转写和对齐前复查。自动预算考虑模型加载峰值，正数上限 `AUDIO_INTEL_ASR_MEMORY_BUDGET_BYTES` 始终有效。请根据错误提示释放内存或调整上限。原件保留，可完整重试，算法不会自动降级。

`WorkerProcessExit` 表示执行器意外退出。错误详情可含退出码、POSIX 信号或 Windows 十六进制状态；仅 SIGKILL 加任务期间增长的 cgroup OOM 计数会提示“疑似 OOM”，仍需内核日志确认。每次尝试的本地有界诊断保留在任务目录，内存采样不进入列表或 SSE。

ASR uses memory-first audio caching with spill-on-demand. AUDIO_INTEL_ASR_AUDIO_CACHE_MAX_BYTES defaults to 4 GiB, additionally capped at 25% of the task RAM budget; zero selects disk. Normalization does not rewrite cached samples. This is server configuration, not a request field.

`AsrResourceLimitError` indicates insufficient host RAM or workspace. After dequeue, real CPU jobs check estimated model memory against system headroom before decoding and recheck before transcription and alignment. Automatic budgets account for model loading peaks. Positive `AUDIO_INTEL_ASR_MEMORY_BUDGET_BYTES` limits stay fixed. Free memory or adjust the cap as indicated. Original inputs are retained for a complete retry without algorithm downgrades.

`WorkerProcessExit` retains its stable code. Human-readable details may include an exit code, POSIX signal or Windows status. SIGKILL with an increased cgroup OOM counter indicates possible OOM, not proof about a specific PID. Bounded per-attempt diagnostics stay local; memory samples do not affect list/SSE semantics.

```json
{"error_code":"WorkerProcessExit","error_message":"ASR execution process exited unexpectedly (exit_code=-9, signal=SIGKILL; possible system OOM / 疑似系统内存不足，需内核日志确认)"}
```

## 快速开始 / Quick start

本页、`/openapi.json`、Swagger 代码/样式/图标、数据和模型推理均由本机提供；运行期间不访问 CDN、在线校验器或模型云服务。 / This page, its assets, data, and inference stay local at runtime.

推荐使用音频增强总开关 `audio_enhancement=auto|off`，网页音频／视频表单也使用同一总开关。`auto` 自动判断是否需要背景降噪和人声增益，`off` 关闭两项；新任务省略时默认开启。当前默认策略 6 保留已验证的 GTCRN 50% 混合和连续增益，默认处理强度不变；高级参数可独立调整并恢复默认值。全部处理在本地 CPU FP32 运行，保留全部交谈者，不向外部服务发送录音。

Use the recommended combined control `audio_enhancement=auto|off`, also used by the browser audio/video forms. `auto` enables automatic denoising and quiet-speech gain where needed; `off` disables both. Omission enables both for new jobs. Current policy 6 retains the validated GTCRN 50% mix and continuous gain; default strengths stay unchanged and advanced numeric fields can override them. Processing stays local on CPU FP32 and preserves all conversation speakers.

高级参数 `speech_enhancement_strength` 为有限数 0–2（默认 1），`background_denoise_strength` 为有限数 0–1（GTCRN 默认 0.5）。三种 ASR 入口均支持；范围外或非有限数返回 422。每项能力的 `strength: {min,max,step,default,unit}` 公布实际默认值（实验 UL-UNAS 混合默认 1）。0 跳过该项并记录 `strength_zero`；降噪为 0 不加载模型。总开关关闭仍禁用两项。策略 6 保存强度并在逐项结果返回可选 `strength`。重放省略时继承，改变返回 409；历史策略 ≤5 不升级，向历史 key 添加强度返回 409，需用新 key。仅新任务受影响。增益仍受 +24 dB、3 dB/s、−1 dBFS 安全限制；更强可能影响自然度或识别率。网页偏好 v7 即时保存有效值，重置只影响两项力度。

Advanced numeric controls use the same ranges/defaults across native audio, video and compatible transcription. Zero bypasses that operation; master off disables both. Policy 6 snapshots strengths; historical replay/retry remains unchanged and adding strengths to a historical key returns 409. Higher gain/mix may reduce naturalness or ASR accuracy. Default waveforms and automatic decisions remain unchanged.

独立参数 `speech_enhancement=true|false`、`background_denoise=true|false` 继续兼容现有调用，省略时新任务两项均开启；不能与总开关混用（422）。降噪和增益分别恢复，降噪模型缺失不阻断增益。策略 5/6 结果分别记录两项的 `enabled/status/reason`；总状态 `applied` 配合 `partial_fallback` 表示仅部分处理成功，须查看各项状态。`asr.audio_enhancement.available` 反映所选降噪模型可用性；独立能力字段分别公布增益和降噪可用性，基础 ASR 不受缺少降噪模型影响。

Independent `speech_enhancement` and `background_denoise` booleans remain supported for existing clients; new jobs default both to true. Mixing them with the combined control returns 422. Denoising and gain recover independently: a missing denoiser can still leave gain applied. Policy 5 records each operation's enabled/status/reason; aggregate `applied` with `partial_fallback` means only part of processing succeeded. Top-level enhancement availability reflects the selected denoiser; read each operation's capability separately. Missing denoising weights do not disable base ASR.

仅实际增强的结果提供独立、受保护且支持 Range 的增强音，原音保留。`GET /api/v1/jobs/{job_id}/playback?download=true` 下载播放器中的未增强 WAV，音频和视频任务均适用；文件名为任务名加 `-original.wav`。`download` 默认 false，不重新处理或补生成历史音轨；缺失返回 404。原始上传文件仍由 `/source?download=true` 提供。网页将原音／增强音试听切换和两项下载分组。历史请求沿用保存的处理链；缺少增强字段按关闭解释，幂等重放与重试不自动升级。声纹导入和克隆参考分析不启用增强。

Only applied results offer a separate authenticated Range-capable enhanced track; original audio remains available. `GET /api/v1/jobs/{job_id}/playback?download=true` downloads the saved unenhanced WAV for both audio and video jobs, named after the task with `-original.wav`. Download defaults to false and never reprocesses or backfills audio; missing WAV returns 404. `/source?download=true` still serves the uploaded file. The browser groups track selection separately from original/enhanced downloads. Historical requests retain their saved processing path, and a missing enhancement field means off. Replay and retry do not upgrade old requests. Voiceprint imports and clone-reference analysis are excluded.

| 模式／状态 / Mode or status | 行为 / Behavior |
| --- | --- |
| `auto` / `off` | 请求模式；新任务默认自动处理，可明确关闭 / Request modes; new requests default to automatic processing and may opt out |
| `off` | 按保存的请求关闭增强 / Disabled by the persisted request |
| `bypassed` | 无需增强，继续使用原音 / Processing unnecessary; use original audio |
| `applied` | 转写与对齐使用增强音，原音保留给说话人识别和回放 / Enhanced input for ASR/alignment; original retained for diarization/playback |
| `fallback` | 未生成可用增强音，记录原因并使用原音；部分成功为 applied / No usable enhanced audio; record reason and use original. Partial success is applied |

增强始终在 CPU FP32 本地运行，与请求的 ASR CPU/GPU 设备独立。仅 `applied` 提供增强
`playback_url`，使用普通鉴权产物接口并支持 Range；追加 `/waveform` 可读取波形。结果
字段可选，旧任务缺失不表示增强成功。`gain_seconds`、`denoised_seconds` 是处理块覆盖
秒数，`elapsed_seconds` 不含后续 VAD 和其他任务阶段。并非所有任务都有增强产物。
当前策略 6 使用策略 4 引入的连续增益，保留 GTCRN 混合与响度目标，使用 6 秒人声上下文和跨块连续增益，最大变化为
每秒 3 dB，避免逐秒增益切换带动背景声起伏。可选 `processing_version`、`pause_attenuated_seconds`、
`max_pause_attenuation_db` 和 `pause_suppression_reason` 记录实际策略及衰减；
当前策略 6 与历史策略 4 的间隙衰减量为零，原因为 `disabled_for_naturalness`；历史缺失不表示执行过间隙抑制。
`elapsed_seconds` 包含信号处理，不含 VAD。

Enhancement always runs locally on CPU FP32 independently of the requested ASR
device. Only applied results provide enhanced `playback_url`, through the normal
authenticated Range-capable artifact route; append `/waveform` for peaks. The
result field is optional for historical jobs. Block coverage seconds are not
exact voiced duration, and enhancement time excludes subsequent VAD and other
task stages. Model unavailability does not disable base ASR. Background speakers
and severe reverberation may remain; a changed transcript is not an accuracy score.
Current policy 6 uses the continuous gain introduced in policy 4, preserving GTCRN mixing and the loudness target with six-second
speech context and continuous gain bounded to 3 dB/s across blocks. Optional `processing_version`,
`pause_attenuated_seconds`, `max_pause_attenuation_db` and
`pause_suppression_reason` describe actual processing; historical absence does not
imply pause suppression. Current policy 6 and historical policy 4 report zero pause attenuation and
`disabled_for_naturalness`. Signal-processing time excludes VAD.


服务入口自动读取仓库根目录 `.env`，外部已导出的环境变量优先；这不会把配置导出回客户端 shell。Swagger 使用当前访问源和相对 `/openapi.json`。复制到终端的 Bash/Python/JavaScript 示例默认访问 `http://127.0.0.1:20810`；自定义端口或 HTTPS 时，先在客户端设置实际 `AUDIO_INTEL_BASE_URL`（例如 `http://127.0.0.1:20815`），鉴权开启时从原有凭据来源另行提供 `AUDIO_INTEL_API_KEY`。用 `service.sh status` / `service.cmd status` 查看实际运行端点。

Service entrypoints automatically load the project-root `.env`, with exported environment variables taking precedence; this does not export settings back to client shells. Swagger uses the current origin and relative `/openapi.json`. Copied Bash/Python/JavaScript examples default to `http://127.0.0.1:20810`. For a custom port or HTTPS, set the actual `AUDIO_INTEL_BASE_URL` in the client environment (for example `http://127.0.0.1:20815`) and provide `AUDIO_INTEL_API_KEY` separately from your existing credential source when authentication is enabled. Inspect the running endpoint with `service.sh status` / `service.cmd status`.

1. `GET /api/v1/health`：公开健康探针 / public health probe。
2. **Authorize** → `GET /api/v1/capabilities`：鉴权并读取实时能力和默认值 / authenticate and read live capabilities.
3. 长任务使用异步 `/api/v1/asr/jobs` 或 `/api/v1/tts/jobs`；需要一次生成多个独立音频时使用 `/api/v1/tts/sequence-jobs`。复用 `Idempotency-Key` 并通过 SSE 或 `status_url` 跟踪；OpenAI 客户端可使用同步 `/v1/audio/transcriptions`、`/v1/audio/speech`。

## 删除与空闲压缩 / Deletion and idle compaction

删除立即清理文件和记录；压缩延后至空闲窗口。批量响应的 `database_compaction_status` 为
`not_needed`、`scheduled`、`completed` 或 `failed`。`scheduled` 不是删除失败；
`database_compacted` 仅表示响应前已实际完成压缩，释放字节不含预计收益。单项删除成功仍为 204。

Deletion removes files and rows immediately. Compaction runs during idle time;
scheduled maintenance does not fail deletion. Reclaimed bytes are actual savings.
The following example permanently deletes only the explicitly supplied job ID:

```python
import os
import httpx

base = os.environ.get("AUDIO_INTEL_BASE_URL", "http://127.0.0.1:20810")
api_key = os.environ.get("AUDIO_INTEL_API_KEY", "")
job_id = os.environ["JOB_ID"]  # Choose the task to permanently delete.
response = httpx.post(
    base + "/api/v1/jobs/batch-delete",
    headers={"Authorization": "Bearer " + api_key} if api_key else {},
    json={"job_ids": [job_id], "purge": True}, timeout=60,
)
response.raise_for_status()
result = response.json()
print(result["deleted_count"], result["failed"], result["reclaimed_bytes"])
print("Database maintenance:", result["database_compaction_status"])
```

## 声纹分组与脱敏下载 / Voiceprint groups and redacted downloads

`GET /api/v1/voiceprints/groups` 查询分组；新增人员默认“未分组”，删除自建分组将人员移回默认组。批量移动 `/api/v1/voiceprints/people/batch-move` 原子执行，批量删除 `/api/v1/voiceprints/people/batch-delete` 返回逐人结果并要求 `purge=true`。

Audio and compatible submissions accept `voiceprint_group_ids` as JSON-array form text; video takes a JSON array. Omission selects all. Eligible person IDs are fixed on first acceptance; replay and retry preserve the scope. Group moves do not rewrite historical results. Library ZIP v3 includes group membership and shared redaction settings. Import accepts v1/v2 archives and retains the target redaction settings for those versions.

`POST /api/v1/jobs/{job_id}/transcript-export` 支持 HTML/DOCX/JSON/TXT/SRT/VTT，默认 `redact=true`，姓名缩写、备注遮盖居中一半；省略 replacements 时应用资料库共享规则与启用的声纹人名选项；显式数组覆盖本次正文规则。最多 100 对 `{source,target}` 字面关键词替换，每项最多 8000 字，区分大小写、最长优先、不连锁。关闭开关仅停止文字处理，HTML/DOCX 仍遵循画面隐藏设置；任务原数据、音频和画面保持原样。

HTML 和 Word 文内标题使用上传文件名主体，开启脱敏时同样显示。所有转写下载的附件名使用任务名主体加导出扩展名，例如 `Recording_10.m4a` → `Recording_10.html`，脱敏开关不隐藏文件名中的任务名称。ASR transcript.json/txt/srt/vtt 产物下载同样适用，URL 与磁盘产物名不变。浏览器遵循响应头；客户端显式指定输出路径时仍使用该路径。

When a redacted export omits `replacements`, the server applies shared keyword rules and enabled full-name or given-name matching. An explicit array overrides both for this request. A stale optional `X-Redaction-Revision` returns 412 when shared settings apply.

Redacted downloads abbreviate names, mask notes, replace configured transcript keywords and remove auxiliary original identity snapshots from JSON. Turning redact off preserves original text; HTML/DOCX still honor export-hidden pictures with brief notices and retained text. Document generation uses bounded resources; binary downloads use normal authentication and Retry-After recovery. Legacy artifact routes remain available; retired PDF GET/HEAD return 410 and explicit PDF requests return 422. Only export copies change.

HTML and Word document titles use the saved upload basename even with redaction. All transcript attachments use the task basename plus export extension, such as `Recording_10.m4a` → `Recording_10.html`, regardless of redaction. ASR transcript.json/txt/srt/vtt downloads use the same naming; URLs and saved artifacts remain unchanged. Browsers follow Content-Disposition; explicit client output paths still take precedence.

```bash
BASE_URL=${AUDIO_INTEL_BASE_URL:-http://127.0.0.1:20810}
JOB_ID=${JOB_ID:?export the completed ASR job ID first}
curl --fail-with-body -sS -H "Authorization: Bearer $AUDIO_INTEL_API_KEY" \
  -H 'Content-Type: application/json' \
  -d '{"format":"html","redact":true,"replacements":[{"source":"广东移动","target":"gy"}]}' \
  "$BASE_URL/api/v1/jobs/$JOB_ID/transcript-export" -o Recording_10.html
```

<details>
<summary><strong>有序 TTS：提交、等待与下载 / Ordered TTS: submit, wait, and download</strong></summary>

仅支持 `preset` 和 `voiceprint`，各项 ID 必须唯一；整批去除首尾空白后的文本长度之和受 `tts.sequence_jobs.max_total_chars` 限制。preset 项必须提供官方 `speaker`，只有 1.7B 支持可选 `instruct`；voiceprint 项必须提供已有可用 `voiceprint_sample_id`，省略 `speaker` 和 `instruct`。声纹请求示例见下方接口。

Only `preset` and `voiceprint` are supported, with unique item IDs and a total trimmed-text limit from `tts.sequence_jobs.max_total_chars`. Preset items require an official `speaker`; only 1.7B accepts optional `instruct`. Voiceprint items require an existing eligible `voiceprint_sample_id` and omit `speaker` and `instruct`; see the operation's voiceprint example below.

序列占一个 TTS 队列位置，进度按文本分块统计；整批成功后才返回结果。失败或取消后重试会从已保存请求重新生成全部项目，不支持逐项恢复。任务详情中读取 `result.sequence.items`；结果端点直接返回 `sequence.items`，其 `artifact_name` 对应 `artifacts[].name`，不能由调用方项目 ID 推导文件名。

A sequence occupies one TTS queue position and reports text-chunk progress. Results are available after the entire job succeeds; retrying a failed or cancelled job regenerates all items from its saved request, without per-item resume. Read `result.sequence.items` in job detail or `sequence.items` at the result endpoint. Each returned `artifact_name` matches `artifacts[].name`; do not derive filenames from caller item IDs.

以下 CPU 示例需要 `jq`；先检查能力是否支持契约 v1。重试提交时保留同一个 `SEQUENCE_KEY` 和请求体；能力缺失、未支持或版本无法识别时回退单条 TTS。

This CPU example requires `jq` and checks for contract v1. Keep the same `SEQUENCE_KEY` and body when retrying submission. Fall back to single-item TTS when the capability is absent, unsupported, or has an unrecognized contract version.

```bash
BASE_URL=${AUDIO_INTEL_BASE_URL:-http://127.0.0.1:20810}
SEQUENCE_KEY=${SEQUENCE_KEY:-$(python3 -c 'import uuid; print(uuid.uuid4())')}
curl --fail-with-body -sS -H "Authorization: Bearer $AUDIO_INTEL_API_KEY" \
  "$BASE_URL/api/v1/capabilities" | \
  jq -e '.tts.sequence_jobs | .supported == true and .contract_version == 1' >/dev/null || exit 1
JOB_ID=$(curl --fail-with-body -sS \
  -H "Authorization: Bearer $AUDIO_INTEL_API_KEY" -H "Idempotency-Key: $SEQUENCE_KEY" \
  -H 'Content-Type: application/json' \
  -d '{"voice_mode":"preset","language":"English","compute_device":"cpu","items":[{"id":"intro","text":"Welcome.","speaker":"Ryan"},{"id":"reply","text":"Let us begin.","speaker":"Aiden"}]}' \
  "$BASE_URL/api/v1/tts/sequence-jobs" | jq -er '.id') || exit 1
while true; do
  JOB=$(curl --fail-with-body -sS -H "Authorization: Bearer $AUDIO_INTEL_API_KEY" \
    "$BASE_URL/api/v1/jobs/$JOB_ID") || exit 1
  STATE=$(printf '%s' "$JOB" | jq -er '.state') || exit 1
  case "$STATE" in
    succeeded) break ;;
    failed|cancelled) printf '%s\n' "$JOB"; exit 1 ;;
  esac
  sleep "$(printf '%s' "$JOB" | jq -r '.poll_after_seconds // 2')"
done
ARTIFACT_NAME=$(curl --fail-with-body -sS -H "Authorization: Bearer $AUDIO_INTEL_API_KEY" \
  "$BASE_URL/api/v1/jobs/$JOB_ID/result" | jq -er '.sequence.items[0].artifact_name') || exit 1
curl --fail-with-body -sS -H "Authorization: Bearer $AUDIO_INTEL_API_KEY" \
  "$BASE_URL/api/v1/jobs/$JOB_ID/artifacts/$ARTIFACT_NAME" -o first-item.wav
```

</details>

### 音频产物波形 / Audio artifact waveforms

适用于单段文本、有序序列和文档章节音频。 / Available for single-text, ordered-sequence and document-section audio.

每段音频波形可通过 `GET /api/v1/jobs/{job_id}/artifacts/{name}/waveform` 读取，返回 `artifact_name`、`duration` 和最多 240 个 `waveform` 峰值；名称须 URL 编码。新音频预先计算，历史音频首次查看时补算。

Read each audio waveform through `GET /api/v1/jobs/{job_id}/artifacts/{name}/waveform`, using a URL-encoded artifact name. The response contains `artifact_name`, `duration`, and up to 240 `waveform` peaks. New audio is precomputed; historical audio is backfilled on first access.

<details>
<summary><strong>提交契约、默认值与语种 / Submission contract, defaults, and languages</strong></summary>

HTTP 是默认协议；启用 HTTPS 时，把示例中的 `AUDIO_INTEL_BASE_URL` 设为实际 `https://IP:PORT`（默认端口 20810），公开的 `/api/v1/tls/bootstrap` 会返回已配置根 CA 的下载地址和 SHA-256 指纹。 / HTTP is the default; for HTTPS, set `AUDIO_INTEL_BASE_URL` to the actual `https://IP:PORT` (default port 20810), and use public `/api/v1/tls/bootstrap` for the configured root CA download URLs and SHA-256 fingerprint.

原生异步 ASR、单条 TTS、有序 TTS 序列、克隆参考分析和声纹样本上传都强制要求 8–128 字符的 `Idempotency-Key`。首次接受返回 `202`；相同键和相同请求重放返回原任务、`200` 和 `Idempotency-Replayed: true`；相同键用于不同请求返回 `409 idempotency_key_conflict`。队列、提交并发或磁盘保护拒绝时返回 `429`、稳定 `code` 和 `Retry-After`，消费方应保留同一个键稍后重试。

Native asynchronous ASR, single-item TTS, ordered TTS sequences, clone-reference analysis, and voiceprint upload require an 8–128 character `Idempotency-Key`. The first accepted request returns `202`; replaying the same request returns the original job with `200` and `Idempotency-Replayed: true`; changing the request under the same key returns `409 idempotency_key_conflict`. Admission rejection returns `429`, a stable `code`, and `Retry-After`; keep the same key for that retry.

ASR 与 TTS 在默认 full 部署中使用 `compute_device=gpu`，CPU-only 部署则默认 `cpu`；两者均默认启用 `accelerate_single_task`。调用方应读取 `/api/v1/capabilities` 的 `deployment` 与模型级设备能力。TTS 输出语种默认 `Auto`；已知文本语种时建议显式选择，预置音色优先使用能力响应返回的母语映射。一次性克隆参考音频应先调用 `/api/v1/tts/clone-references` 自动转写，再核对参考文本和语种后提交 TTS。

ASR and TTS default to `compute_device=gpu` in the recommended full deployment and to `cpu` in a CPU-only deployment; both enable single-task acceleration by default. Read `deployment` and model-scoped device capabilities from `/api/v1/capabilities`. TTS output language defaults to `Auto`; choose an explicit language when known, and prefer each preset speaker's native language reported by `/api/v1/capabilities`. Analyze one-off clone references first, then review the transcript and reference language before synthesis.

ASR 默认模型为 `qwen3-asr-0.6b`，也可选择 `qwen3-asr-1.7b`。消费方应读取 `asr.models[].compute_devices`，按模型判断设备能力；GPU 门槛使用报告的**总显存**而非当前空闲显存。0.6B/1.7B 的门槛分别为 3840/7936 MiB，因此报告 8151 MiB 的 8 GiB 显卡可选择 1.7B。门槛是准入条件，不保证运行时不会受其他 GPU 进程影响而 OOM。显式 API GPU 请求不可用时返回 `503`，不会自动改为 CPU。

The default ASR model is `qwen3-asr-0.6b`; `qwen3-asr-1.7b` is also available. Read `asr.models[].compute_devices` for model-scoped device eligibility. GPU admission uses reported total memory, not current free memory. The 0.6B/1.7B thresholds are 3840/7936 MiB, so an 8151 MiB 8 GiB GPU is eligible for 1.7B. Admission does not guarantee that unrelated GPU use cannot cause an OOM. An explicit unavailable GPU request returns `503` and never changes to CPU automatically.

两个 ASR 模型都可使用本地热词库。只读系统词表“声纹库人名（全名）”同步已开启“加入热词库”的完整姓名；“声纹库人名（去姓）”用保守的中英文规则生成去姓称呼，无法可靠提取时跳过。两表均需显式选择。一次最多选择 8 个词表；留空禁用已保存词表。服务会规范化并去重词条，把 `Vocabulary: ...` 追加到一次性 `context`/`prompt`，并在提交时保存不可变词表快照。热词是识别提示而非强制词典；克隆参考分析和声纹样本入库不使用热词。

Both ASR models support the local hotword library. The read-only full-name list synchronizes opted-in voiceprint names, while the surname-free list conservatively derives Chinese given names and English first names and skips ambiguous values. Both require explicit selection. Select up to eight lists, or leave the field empty to disable stored lists. The service stores immutable list snapshots at submission. Hotwords are recognition hints; clone-reference analysis and voiceprint imports do not use them.

TTS 默认模型组为 `qwen3-tts-0.6b`，也可选择 `qwen3-tts-1.7b`。逐模型能力位于 `tts.model_capabilities[]`；GPU 总显存门槛同样为 3840/7936 MiB。1.7B 的预置音色支持可选自然语言 `instruct`，`voice_design` 用必填指令描述音色、语速、音调、韵律和情绪；Base 克隆模式不支持指令。官方没有独立数值语速或音高参数，底层采样配置也不公开。消费方必须按所选模型的 `controls` 决定显示和发送哪些字段。

The default TTS model group is `qwen3-tts-0.6b`, with `qwen3-tts-1.7b` also available. Read per-model behavior from `tts.model_capabilities[]`; total-memory GPU thresholds are likewise 3840/7936 MiB. A 1.7B preset voice accepts an optional natural-language `instruct`, while `voice_design` requires an instruction describing timbre, rate, pitch, prosody, and emotion. Base voice-clone modes do not accept instructions. There are no dedicated numeric speaking-rate or pitch parameters, and low-level sampling remains fixed. Send controls only when the selected model capability advertises them.

TTS 文本去除首尾空白后须为 1 至 `limits.max_tts_chars` 个字符；原生单条、整批序列文本总和及 OpenAI 语音接口均执行此限制。序列请求及其 items 拒绝所有未声明字段（422），输出固定为 WAV。

Trimmed TTS text must contain 1 through `limits.max_tts_chars` characters. Native single-item jobs, sequence total text, and OpenAI speech enforce this limit. Sequence requests and items reject undeclared fields with 422 and always output WAV.

批量消费者可使用 `/api/v1/tts/sequence-jobs`，在一次任务中按顺序合成最多 100 条文本并为每条获得独立 WAV。提交前读取 `tts.sequence_jobs`；能力缺失时回退单条 TTS。

Batch consumers can use `/api/v1/tts/sequence-jobs` to synthesize up to 100 ordered texts in one job with one WAV per item. Read `tts.sequence_jobs` before submission and fall back to single-item TTS when the capability is absent.

受保护的 `/api/v1/system` 在 GPU 快照中区分设备范围当前已用、当前空闲和系统保留估算。系统保留值按 `max(total-used-free, 0)` 计算，通常对应驱动或固件保留，不提供进程归属，也不应当作应用残留；GPU 终态 OOM 仍会失败而不会静默回退 CPU，服务会在记录诊断后重建执行器。

The protected `/api/v1/system` GPU snapshot distinguishes device-wide used and free memory from an estimated system-reserved residual calculated as `max(total-used-free, 0)`. The residual typically represents driver or firmware reservation, carries no process attribution, and is not application leakage. A terminal GPU OOM still fails without a silent CPU fallback, and the service rebuilds the executor after recording diagnostics.

ASR 显式语种限 `Chinese、English、Cantonese、French、German、Italian、Japanese、Korean、Portuguese、Russian、Spanish`，这 11 种均支持字词级对齐。`Auto` 可能检测到模型支持的其他语种；识别仍会成功，但 `timestamp_precision` 为 `segment`。清单外的显式值会在创建任务前返回 `422`。

Explicit ASR languages are limited to the 11 word-aligned languages listed by `/api/v1/capabilities`. Auto detection may recognize another model language, in which case transcription still succeeds with `timestamp_precision=segment`. An unsupported explicit value returns `422` before a job is created.

</details>

<details>
<summary><strong>curl：重试失败或取消任务 / Retry a failed or cancelled job</strong></summary>

重试保留任务 ID 和请求快照，并移至同类队列末尾。并发状态冲突返回 `409`；队列、提交并发或磁盘限制返回 `429`，按 `Retry-After` 等待后重试。此接口不要求幂等键。

Retry preserves the job ID and request snapshot and moves it to the queue tail. A concurrent state conflict returns `409`; queue, submission concurrency, or disk limits return `429`. Honor `Retry-After` before retrying. This endpoint does not require an idempotency key.

```bash
BASE_URL=${AUDIO_INTEL_BASE_URL:-http://127.0.0.1:20810}
JOB_ID=${JOB_ID:?Set JOB_ID to an existing failed or cancelled job}
AUTH=(); if [[ -n "${AUDIO_INTEL_API_KEY:-}" ]]; then AUTH=(-H "Authorization: Bearer $AUDIO_INTEL_API_KEY"); fi
curl --fail-with-body -i -X POST "${AUTH[@]}" "$BASE_URL/api/v1/jobs/$JOB_ID/retry"
```
</details>

<details>
<summary><strong>curl：异步 ASR、轮询与结果 / Async ASR, polling, and result</strong></summary>

```bash
set -euo pipefail
BASE_URL=${AUDIO_INTEL_BASE_URL:-http://127.0.0.1:20810}
AUTH=()
if [[ -n "${AUDIO_INTEL_API_KEY:-}" ]]; then AUTH=(-H "Authorization: Bearer $AUDIO_INTEL_API_KEY"); fi
IDEMPOTENCY_KEY=$(python3 -c 'import uuid; print(uuid.uuid4())')
TMP_DIR=$(mktemp -d)
HOTWORD_LIST_ID=
cleanup(){ rm -rf "$TMP_DIR"; if [[ -n "$HOTWORD_LIST_ID" ]]; then curl -sS -X DELETE "${AUTH[@]}" "$BASE_URL/api/v1/asr/hotword-lists/$HOTWORD_LIST_ID" >/dev/null || true; fi; }
trap cleanup EXIT

HOTWORD_LIST_ID=$(curl --fail-with-body -sS "${AUTH[@]}" -H 'Content-Type: application/json' \
  -d "{\"name\":\"API 示例术语 $IDEMPOTENCY_KEY\",\"terms\":[\"Qwen3-ASR\",\"Sandevistan-Audio\"]}" \
  "$BASE_URL/api/v1/asr/hotword-lists" | jq -r .id)

while :; do
  HTTP_STATUS=$(curl -sS -o "$TMP_DIR/job.json" -w '%{http_code}' "${AUTH[@]}" \
    -H "Idempotency-Key: $IDEMPOTENCY_KEY" -F file=@meeting.wav \
    -F model=qwen3-asr-0.6b -F hotword_list_ids="$HOTWORD_LIST_ID" \
    -F language=Auto -F speaker_count=auto -F compute_device=gpu -F audio_enhancement=auto \
    "$BASE_URL/api/v1/asr/jobs")
  [[ "$HTTP_STATUS" == 200 || "$HTTP_STATUS" == 202 ]] && break
  if [[ "$HTTP_STATUS" == 429 ]]; then sleep "$(jq -r '.retry_after_seconds // 1' "$TMP_DIR/job.json")"; continue; fi
  jq . "$TMP_DIR/job.json" >&2; exit 1
done
JOB_ID=$(jq -r .id "$TMP_DIR/job.json")
while :; do
  curl --fail-with-body -sS "${AUTH[@]}" "$BASE_URL/api/v1/jobs/$JOB_ID" -o "$TMP_DIR/job.json"
  STATE=$(jq -r .state "$TMP_DIR/job.json")
  [[ "$STATE" == queued || "$STATE" == running ]] || break
  sleep "$(jq -r '.poll_after_seconds // 2' "$TMP_DIR/job.json")"
done
[[ "$STATE" == succeeded ]] || { jq . "$TMP_DIR/job.json" >&2; exit 1; }
curl --fail-with-body -sS "${AUTH[@]}" "$BASE_URL/api/v1/jobs/$JOB_ID/result" | jq .
# Download the same unenhanced WAV used for original playback, without changing the job.
curl --fail-with-body -sS "${AUTH[@]}" "$BASE_URL/api/v1/jobs/$JOB_ID/playback?download=true" -o original.wav
```
</details>

<details>
<summary><strong>curl：1.7B 预置音色与音色设计 / 1.7B preset and voice design</strong></summary>

```bash
BASE_URL=${AUDIO_INTEL_BASE_URL:-http://127.0.0.1:20810}
AUTH=(); if [[ -n "${AUDIO_INTEL_API_KEY:-}" ]]; then AUTH=(-H "Authorization: Bearer $AUDIO_INTEL_API_KEY"); fi
curl --fail-with-body -sS "${AUTH[@]}" -H "Idempotency-Key: $(python3 -c 'import uuid; print(uuid.uuid4())')" \
  -F text='欢迎使用本地语音服务。' -F model=qwen3-tts-1.7b \
  -F voice_mode=preset -F speaker=Vivian -F language=Chinese \
  -F instruct='语速舒缓，用温柔而开心的语气说。' -F compute_device=cpu \
  "$BASE_URL/api/v1/tts/jobs" | jq .

curl --fail-with-body -sS "${AUTH[@]}" -H "Idempotency-Key: $(python3 -c 'import uuid; print(uuid.uuid4())')" \
  -F text='系统已经准备就绪。' -F model=qwen3-tts-1.7b \
  -F voice_mode=voice_design -F language=Chinese \
  -F instruct='成熟低沉的女性声音，音调略低，语速沉稳，带着克制的喜悦。' \
  -F compute_device=cpu "$BASE_URL/api/v1/tts/jobs" | jq .
```
</details>

<details>
<summary><strong>curl：一次性参考音频克隆 / Clone from a one-off reference</strong></summary>

```bash
set -euo pipefail
BASE_URL=${AUDIO_INTEL_BASE_URL:-http://127.0.0.1:20810}
AUTH=(); if [[ -n "${AUDIO_INTEL_API_KEY:-}" ]]; then AUTH=(-H "Authorization: Bearer $AUDIO_INTEL_API_KEY"); fi
wait_job(){ local id=$1 state; while :; do JOB=$(curl --fail-with-body -sS "${AUTH[@]}" "$BASE_URL/api/v1/jobs/$id"); state=$(jq -r .state <<<"$JOB"); [[ "$state" == queued || "$state" == running ]] || break; sleep "$(jq -r '.poll_after_seconds // 2' <<<"$JOB")"; done; [[ "$state" == succeeded ]] || { jq . <<<"$JOB" >&2; return 1; }; }

REFERENCE_KEY=$(python3 -c 'import uuid; print(uuid.uuid4())')
REFERENCE_JOB=$(curl --fail-with-body -sS "${AUTH[@]}" -H "Idempotency-Key: $REFERENCE_KEY" \
  -F file=@reference.wav "$BASE_URL/api/v1/tts/clone-references")
REFERENCE_JOB_ID=$(jq -r .id <<<"$REFERENCE_JOB")
wait_job "$REFERENCE_JOB_ID"
REFERENCE_RESULT=$(curl --fail-with-body -sS "${AUTH[@]}" "$BASE_URL/api/v1/jobs/$REFERENCE_JOB_ID/result")
REFERENCE_TEXT=$(jq -r .text <<<"$REFERENCE_RESULT") # 提交前核对或修正文本和 language。
TTS_KEY=$(python3 -c 'import uuid; print(uuid.uuid4())')
TTS_JOB=$(curl --fail-with-body -sS "${AUTH[@]}" -H "Idempotency-Key: $TTS_KEY" -F text='这是克隆生成的语音。' -F language=Chinese \
  -F voice_mode=inline_clone -F reference_job_id="$REFERENCE_JOB_ID" \
  -F reference_text="$REFERENCE_TEXT" -F reference_language=Chinese \
  "$BASE_URL/api/v1/tts/jobs")
TTS_JOB_ID=$(jq -r .id <<<"$TTS_JOB")
wait_job "$TTS_JOB_ID"
curl --fail-with-body -sS "${AUTH[@]}" "$BASE_URL/api/v1/jobs/$TTS_JOB_ID/result" | jq .
```

分析任务是普通、可查询的 ASR 任务，会出现在任务记录中。`reference_text` 可用于提交人工修正后的准确文本；不要同时再传 `reference_audio`。

The analysis is a regular visible ASR job. Pass a reviewed or corrected `reference_text`; do not also upload `reference_audio` when using `reference_job_id`.
</details>

<details>
<summary><strong>curl：声纹样本 TTS 克隆 / TTS clone from a voiceprint sample</strong></summary>

```bash
set -euo pipefail
BASE_URL=${AUDIO_INTEL_BASE_URL:-http://127.0.0.1:20810}
AUTH=(); if [[ -n "${AUDIO_INTEL_API_KEY:-}" ]]; then AUTH=(-H "Authorization: Bearer $AUDIO_INTEL_API_KEY"); fi
SAMPLE_ID=$(curl --fail-with-body -sS "${AUTH[@]}" "$BASE_URL/api/v1/voiceprints/people" |
  jq -r '.items[].samples[] | select(.state=="ready" and .tts_eligible) | .id' | head -n1)
[[ -n "$SAMPLE_ID" ]] || { echo '没有可用于 TTS 的声纹样本' >&2; exit 1; }
TTS_KEY=$(python3 -c 'import uuid; print(uuid.uuid4())')
curl --fail-with-body -sS "${AUTH[@]}" -H "Idempotency-Key: $TTS_KEY" -F text='这是克隆生成的语音。' -F language=Chinese \
  -F voice_mode=voiceprint -F voiceprint_sample_id="$SAMPLE_ID" \
  "$BASE_URL/api/v1/tts/jobs"
```

必须传具体的 `voiceprint_sample_id`；只传人员 ID 不会自动选择样本。

A concrete `voiceprint_sample_id` is required; a person ID alone never auto-selects a sample.
</details>

<details>
<summary><strong>Python httpx：提交并等待任务 / Submit and wait for a job</strong></summary>

```python
import os
import time
import uuid
from datetime import datetime
import httpx

base_url = os.getenv("AUDIO_INTEL_BASE_URL", "http://127.0.0.1:20810")
api_key = os.getenv("AUDIO_INTEL_API_KEY")
headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
idempotency_key = str(uuid.uuid4())  # Keep this value until this logical submission succeeds.
with httpx.Client(base_url=base_url, headers=headers, timeout=120) as client:
    with open("meeting.wav", "rb") as audio:
        response = client.post(
            "/api/v1/asr/jobs", headers={"Idempotency-Key": idempotency_key},
            files={"file": audio}, data={"language": "Auto", "audio_enhancement": "auto",
                "source_modified_at": datetime.fromtimestamp(os.fstat(audio.fileno()).st_mtime).astimezone().isoformat(timespec="seconds")},
        )
        response.raise_for_status()
        job = response.json()
    while job["state"] in {"queued", "running"}:
        time.sleep(job.get("poll_after_seconds") or 2)
        response = client.get(job["status_url"])
        response.raise_for_status()
        job = response.json()
    if job["state"] != "succeeded":
        raise RuntimeError(job.get("error_message") or job["state"])
    response = client.get(job["result_url"])
    response.raise_for_status()
    result = response.json()
```
</details>

<details>
<summary><strong>Node 22 fetch：Bearer 客户端 / Bearer client</strong></summary>

```javascript
const baseUrl = process.env.AUDIO_INTEL_BASE_URL || 'http://127.0.0.1:20810'
const apiKey = process.env.AUDIO_INTEL_API_KEY
if (!apiKey) throw new Error('Set AUDIO_INTEL_API_KEY')
const idempotencyKey = crypto.randomUUID() // Retain for retries of this logical submission.
const headers = {Authorization: `Bearer ${apiKey}`, 'Idempotency-Key': idempotencyKey}
const form = new FormData()
form.set('text', '这是本地生成的语音。')
form.set('voice_mode', 'preset')
form.set('speaker', 'Vivian')
let response = await fetch(`${baseUrl}/api/v1/tts/jobs`, {method: 'POST', headers, body: form})
if (!response.ok) throw new Error(`submission failed: ${response.status} ${await response.text()}`)
let job = await response.json()
while (job.state === 'queued' || job.state === 'running') {
  await new Promise(resolve => setTimeout(resolve, (job.poll_after_seconds || 2) * 1000))
  response = await fetch(`${baseUrl}${job.status_url}`, {headers})
  if (!response.ok) throw new Error(`status polling failed: ${response.status}`)
  job = await response.json()
}
if (job.state !== 'succeeded') throw new Error(job.error_message || job.state)
response = await fetch(`${baseUrl}${job.result_url}`, {headers})
if (!response.ok) throw new Error(`result failed: ${response.status}`)
console.log(await response.json())
```

Node 或其他服务端客户端持有 Bearer 密钥。遇到 `429` 时读取 `Retry-After`，等待后使用原 `idempotencyKey` 和完全相同的表单重试。
</details>

<details>
<summary><strong>同源浏览器 fetch：HttpOnly 会话 / Same-origin browser session</strong></summary>

```javascript
function createIdempotencyKey() {
  const cryptoApi = globalThis.crypto
  if (!cryptoApi?.getRandomValues) throw new Error('Web Crypto is required')
  if (typeof cryptoApi.randomUUID === 'function') return cryptoApi.randomUUID()
  const bytes = cryptoApi.getRandomValues(new Uint8Array(16))
  bytes[6] = (bytes[6] & 0x0f) | 0x40
  bytes[8] = (bytes[8] & 0x3f) | 0x80
  const hex = Array.from(bytes, byte => byte.toString(16).padStart(2, '0')).join('')
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`
}

const form = new FormData()
form.set('text', '这是本地生成的语音。')
form.set('voice_mode', 'preset')
form.set('speaker', 'Vivian')
const response = await fetch('/api/v1/tts/jobs', {
  method: 'POST', credentials: 'same-origin',
  headers: {'Idempotency-Key': createIdempotencyKey()}, body: form,
})
if (!response.ok) throw new Error(`submission failed: ${response.status} ${await response.text()}`)
const job = await response.json()
const events = new EventSource(`/api/v1/jobs/${job.id}/events`)
events.addEventListener('job', event => {
  const snapshot = JSON.parse(event.data)
  if (!['queued', 'running'].includes(snapshot.state)) events.close()
})
```

浏览器跨域调用默认不开放 CORS；应使用同源页面、同源会话 Cookie，或由后端/Node 客户端持有 Bearer 密钥。

Cross-origin browser calls are not enabled by default. Use same-origin browser sessions or keep Bearer keys in a backend/Node client.
</details>

<details>
<summary><strong>SSE：全局摘要增量 / Stream global summary deltas</strong></summary>

```javascript
const jobs = new Map()
const events = new EventSource('/api/v1/events')
events.addEventListener('snapshot', event => {
  jobs.clear()
  for (const job of JSON.parse(event.data).jobs) jobs.set(job.id, job)
})
events.addEventListener('update', event => {
  const delta = JSON.parse(event.data)
  for (const id of delta.removed_job_ids) jobs.delete(id)
  for (const job of delta.jobs) jobs.set(job.id, job)
})
```

全局事件只含任务摘要；打开某个成功任务时再请求 `/api/v1/jobs/{job_id}`。`heartbeat` 的数据恒为 `{}`，不应触发列表或详情刷新。

Global events contain summaries only. Fetch `/api/v1/jobs/{job_id}` when opening a completed task. A `heartbeat` always contains `{}` and must not trigger list or detail refreshes.
</details>

<details>
<summary><strong>SSE：跟踪单个任务 / Stream one job</strong></summary>

```bash
set -euo pipefail
BASE_URL=${AUDIO_INTEL_BASE_URL:-http://127.0.0.1:20810}
JOB_ID=${JOB_ID:?export the submitted job ID first}
AUTH=(); if [[ -n "${AUDIO_INTEL_API_KEY:-}" ]]; then AUTH=(-H "Authorization: Bearer $AUDIO_INTEL_API_KEY"); fi
curl --fail-with-body -N "${AUTH[@]}" "$BASE_URL/api/v1/jobs/$JOB_ID/events"
```

服务会立即发送 `event: job`，任务变化时继续发送，终态后关闭连接。SSE 没有历史重放；断线后重新连接，并以首个任务快照校准。浏览器原生 `EventSource` 不能设置自定义 Authorization Header，因此同源页面应使用 HttpOnly 会话 Cookie；外部服务端客户端可直接发送 Bearer Header。

The stream immediately emits `event: job`, continues on changes, and closes at a terminal state. There is no history replay. Reconnect and reconcile from the first snapshot. Native browser `EventSource` cannot set a custom Authorization header, so same-origin pages should use the HttpOnly session cookie; server-side clients may send Bearer directly.
</details>

<details>
<summary><strong>任务状态、进度与重要注意事项 / Lifecycle, progress, and important notes</strong></summary>

## 任务状态 / Job lifecycle

- `state`: `queued → running → succeeded|failed|cancelled`。ASR 与 TTS 使用独立的 FIFO 队列。
- 排队任务的 `queue.position` 从 1 开始，表示同类 FIFO 队列中的位置；任务运行后该字段为 `null`。`GET /api/v1/queue` 返回容量、准入预留和磁盘余量。ASR/TTS 队列彼此独立。
- `progress` 是单调的 `0–1` 最佳整体进度；`progress_detail.stage_code` 是稳定阶段。`basis=estimated` 表示阶段百分比包含估算，`current/total/unit` 是已确认阶段单元，`activity` 是当前模型加载、codec 帧、输出 token 或模型层活动。模型实际提供细粒度活动时约每 0.5 秒最多持久化一次；`model_load` 只报告加载开始/完成边界，阻塞加载期间不保证心跳，所有进度都不能作为 SLA。
- `estimate` 使用相同设备、模型、模式和任务特征的本机历史；ASR/TTS 的 0.6B/1.7B 分别热身。少于 5 个有效样本时为 `warming_up`；可用后返回区间、样本数和置信度，不能作为 SLA。
- 全局 SSE `/api/v1/events` 首帧为摘要 `snapshot`，随后只发送语义 `update`（变更任务、`removed_job_ids`、当前 worker）和空闲 `heartbeat`；单任务 `/api/v1/jobs/{job_id}/events` 保持完整任务契约。两者都没有事件 ID或历史重放。
- `GET /api/v1/jobs` 只返回摘要，不含 `request`/`result`；`count` 是本页数量，不是任务总数。完整详情按需读取 `GET /api/v1/jobs/{job_id}`。
- 运行任务请求取消后仍保持 `state=running`，但 `stage=cancelling`；只有完整执行进程树退出后才进入终态 `cancelled`。结果接口在任务成功前返回 `409`。

- ASR and TTS have separate FIFO queues. Queue positions are one-based within each kind. Progress is monotonic and best-effort. Fine-grained activity is persisted at most about every 0.5 seconds when the model exposes it; `model_load` reports start/end boundaries only and does not promise a heartbeat during a blocking load.
- Progress is monotonic and best-effort. Inspect `progress_detail.basis` before presenting it as exact; `activity` describes the current model call and may itself have an estimated total. ETA ranges are advisory local-history estimates, never an SLA. SSE has no replay; reconnect and reconcile through the ETag-enabled status endpoint.

## 重要注意事项 / Important notes

- `compute_device=gpu` 不可用时返回 `503`，不会静默回退 CPU。ASR 使用 `asr.models[]`，TTS 使用 `tts.model_capabilities[]` 判断所选模型；`minimum_memory_mib` 与 `total_memory_mib` 都是总显存口径。
- `hotword_list_ids` 是逗号分隔的本地词表 ID；系统词表也必须显式选择。未知 ID、空系统词表或合并后超限返回 `422`。提交后的词表内容是不可变快照。
- 声纹人员名字必填，备注选填且最多 20 字。“加入热词库”默认开启，只控制名字是否进入系统人名词表，不影响声纹匹配或 TTS。新 ASR 匹配把名字和备注快照保存为“名字（备注）”。
- ASR 消费方应从 `GET /api/v1/capabilities` 返回的 `asr.languages` 读取可提交语种；不要把模型的全部识别语种误认为全部支持字词级时间戳。
- 删除操作要求 `purge=true` 且不可恢复；运行中任务必须先取消并等待终态。
- 声纹克隆只能使用 `state=ready` 且 `tts_eligible=true` 的样本。OpenAI 兼容 TTS 目前仅支持预置音色和兼容 voice profile。
- TTS 的 `language` 控制输出文本语种，`reference_language` 控制一次性克隆参考的转写/对齐语种；两者不是同一个参数。已知语种时显式填写可减少自动判断歧义。
- 0.6B TTS 不接受自然语言指令；1.7B 仅在 preset 和 voice_design 模式接受，后者必填。克隆模式、独立 speed/pitch 和底层采样参数均不支持，发送时返回 `422` 而非静默忽略。
- `429` 的稳定 `code` 为 `submission_concurrency_limited`、`queue_capacity_reached` 或 `insufficient_queue_storage`。按 `Retry-After` 等待并复用原 `Idempotency-Key`，不要为同一次逻辑提交生成新键。
- 输入和结果默认保留。受保护媒体支持 Bearer 或同源会话 Cookie；ASR 源文件支持 HTTP Range。
- 安装阶段可以下载固定版本依赖和模型；服务启动后的模型加载强制使用本地 revision，不存在云端回退。

</details>


## 视频续传与简洁导出 / Video uploads and concise exports

音频任务表单和视频任务 JSON 可选传 `source_created_at`、`source_modified_at`（ISO 8601，含时区）。HTML 和复制原文按录制元数据、文件创建、文件修改、任务提交的顺序显示一项并注明来源。Optional original file timestamps require a UTC offset. HTML and Copy original show the recording time, falling back to file creation, modification or job submission.

音频默认 4 GiB，视频通过独立接口默认 25 GiB。读取 `asr.audio_formats`、`asr.video` 获取格式、大小和分片限制。新建视频上传：`POST /api/v1/asr/video-uploads`（Idempotency-Key，JSON name/size_bytes）；顺序 PATCH `/api/v1/asr/video-uploads/{upload_id}`（Upload-Offset、Upload-Checksum，原始分片）；完成后 POST `/api/v1/asr/video-jobs`（独立 Idempotency-Key，JSON upload_id 与转写设置）。首次任务提交 202，幂等重放 200，冲突 409，队列/磁盘限制 429。

Audio defaults to 4 GiB; the video API defaults to 25 GiB. Capabilities publish formats, chunk size and limits. Create a resumable upload, append exact-size checksummed chunks, then submit the complete upload to the shared ASR queue. GET the upload to verify persisted hashes before resuming. Unfinished uploads expire after 24 idle hours or 7 days total; DELETE immediately discards them. Submitted uploads follow task deletion.

`GET /api/v1/jobs/{job_id}/video-scenes` 返回画面与合并发言；PATCH 同路径携带 revision，支持 merge_next / split / boundary / frame / restore / apply_detection / set_export_visibility；冲突后重新读取。通过 POST transcript-export 下载离线 HTML；旧 PDF GET/HEAD 返回 410。

GET video-scenes for images/paragraphs; PATCH with revision for edits, reloading on conflicts. Concise HTML/DOCX preserves words and combines adjacent same-speaker speech and time ranges; video adds representative images. Detailed audio formats remain available. HTML/DOCX generation is bounded; timestamp image previews do not write files. Picture-detection previews retain temporary images until expiry. Busy operations return 429. Images are heuristic presentation representatives, not codec I-frames; adjust changed-area and duration settings to tune detection.

新视频默认自动模式 presentation-v7。video_scene_detail 可选 concise（完整页）、balanced（讲解步骤，默认）、detailed（逐项细节）。video_scene_mode=custom 或旧式数字参数启用 v3。预览接受 mode、time_range=[起始秒,结束秒]，仅整片可应用。自定义画面检测参数来自 `asr.video.scene_detection`：最小变化比例默认 3%（0.5–50%），最短保持时间默认 1 秒（0.5–5 秒）。视频提交可传 `video_scene_detection`。结果页使用 POST `/api/v1/jobs/{job_id}/video-scene-previews`（Idempotency-Key，revision、settings）创建 CPU 预览；GET 同路径加 preview_id 轮询进度，DELETE 取消。ready 后 PATCH video-scenes，传 action=apply_detection、preview_id、revision 应用。首次 202、同 key 重放 200、冲突 409、繁忙 429、过期 410；最多一个计算、八份预览，30 分钟或重启后失效。最近自动分段保存在 automatic_scenes，首次 original_scenes 保留。只重算画面，不重新运行 ASR。

New uploads default to presentation-v7 auto with optional video_scene_detail: concise (complete pages), balanced (key steps, default), or detailed (individual content changes). Select video_scene_mode=custom or send legacy numeric settings for v3. Preview mode and optional time_range=[start,end] use media seconds. Only full previews can be applied. Custom picture detection settings come from `asr.video.scene_detection`: changed area defaults to 3% (0.5–50), new-picture duration to 1 second (0.5–5). Video submissions accept `video_scene_detection`. POST `/api/v1/jobs/{job_id}/video-scene-previews` with Idempotency-Key, revision and settings; GET with preview_id polls and DELETE cancels. Apply a ready preview by PATCHing video-scenes with action=apply_detection, preview_id and revision. First acceptance 202, replay 200, conflict 409, busy 429, expiry 410. One active calculation, eight previews, 30-minute lifetime, invalidated on restart. Latest automatic sections are automatic_scenes; original_scenes retains the initial snapshot. ASR is not rerun. Export-hidden picture IDs persist in video.export_hidden_scene_ids. PATCH video-scenes with action=set_export_visibility, revision and the complete export_hidden_scene_ids list; an empty list restores all. HTML/DOCX uses brief notices while keeping text; JSON includes the markers. Text redaction does not disable picture hiding. Applying changed detection settings clears markers; unchanged settings retain only identical pictures. The browser exposes detection and export visibility, while manual section editing remains API-only.

presentation-v3 将分段和截图确认分开：截图需要在同一分段内连续稳定达到用户配置的 `min_stable_seconds`，与音频、句子时长无关。截图使用独立的降噪容差（显著颜色变化面积低于 0.4%），小通知不能因低于分段面积阈值而绕过确认。多个合格区间采用最后一个区间的首个实际采样帧；短暂变化不覆盖已确认截图。无合格画面时 `image`、`frame_time` 和预览 `preview_url` 为 null，阅读界面与 HTML/DOCX 保留独立的文字和时间段，不显示大幅缺图占位；画面目录只列保留截图，缺图空文字段默认省略展示，检测明细仍可查看“无稳定画面”；这不是加载错误或导出隐藏。分段范围与截图时刻分别显示。

保持时间范围仍为 0.5–5 秒，输入步进 0.1 秒（如 0.6）；约每 0.5 秒抽样，按实际时间跨度确认，不提前、跨分段或在片尾补足时长，因此非抽样间隔整数倍的设置可能等到下一个抽样点。检测仍是有容差的视觉启发式，不进行 OCR/通知语义识别。自动截图遵守此规则；明确手工指定截图的 API 保留原有语义。

Presentation-v3 separates sections from screenshot confirmation. Automatic pictures require a continuous sampled stable interval inside one section lasting at least the configured `min_stable_seconds`, independently of audio or sentence length. A separate noise tolerance (significant RGB changes over less than 0.4% of pixels) prevents section-area settings from bypassing screenshot confirmation. The first actual sample of the latest qualifying interval represents the section; brief changes cannot overwrite it. Without a qualifying picture, `image`, `frame_time` and preview `preview_url` are null. The reader and HTML/DOCX preserve unillustrated prose without large placeholders or picture headings; empty content blocks are omitted. The picture directory numbers retained pictures only, while detection details can still show No stable picture; this is distinct from loading failure and export hiding. Section ranges and capture times are labeled separately.

Duration remains 0.5–5 seconds with a 0.1-second input step, including 0.6. Sampling remains about 0.5 seconds. Confirmation uses observed elapsed time without early acceptance, crossing sections or padding EOF; fractional settings may wait until the next sample. This remains a noise-tolerant visual heuristic without OCR or notification recognition. Explicit manual frame selection retains its API semantics.

New video results/applied previews use contract_version=2 with paired nullable image/frame_time (and nullable preview_url). Historical version 1 remains readable; v1/v2 retries preserve the saved detector. Preview responses publish contract_version=2 and the selecting progress phase. / 新任务和显式应用预览升级契约；不自动改写历史结果。



## 声纹人员与样本名称 / Voiceprint identities and sample names

### 转写任务中的说话人 / Speakers within transcription jobs

`PATCH /api/v1/jobs/{job_id}/speakers/{speaker_id}` 支持 `selection` 精确改名，示例 `{"name":"甲","note":null,"selection":{"display_id":"person:abc","segment_ids":[3],"revision":0,"whole":false}}`。路径使用所点片段 speaker，display_id 取 person: 加片段匹配的 person_id，否则取 speaker。revision 取 speaker_revision（缺省 0），whole 为真须列出该身份所有非空片段。范围冲突或局部匹配未指定 selection 返回 409。旧版分组操作接受必填 `name` 和可选 `note`。姓名去首尾空白后必须非空，完整保留，不按 80 字截断。备注规范化后最多 20 字；省略保留已有备注，null、空字符串或纯空白清除备注。结果的 `speakers[]` 新增当前 `name`、`note`，`label` 显示为“姓名（备注）”；旧结果可能没有新字段。

提交前可查 `asr.voiceprint_version` 和人员样本的 `matching_status`，unknown 表示待评估。任务详情中的 `request.voiceprint_groups` 固定提交范围。`result.voiceprint_library` 记录版本、选中人数和实际索引样本数。`coverage` 包括实际比对人数、样本总数、排除原因计数及前 100 项明细。空人员按人计，其余按样本计。历史字段缺失表示未记录。
Preview the policy with `asr.voiceprint_version` and sample `matching_status` (unknown means pending). Task details retain submitted groups and report selected people and indexed samples. Optional coverage includes indexed people, sample totals, exclusion counts and up to 100 details. Empty counts people without samples. Other reasons count samples. Missing historical fields are unknown.

服务端试用 `AUDIO_INTEL_SPEAKER_VERIFICATION_V2=1` 时，证据不足的 Speaker 保留编号。详情中可选的 `speakers[].verification` 记录自动判断原因、复核片段数和是否使用增强音。样本的 `verification_quality` 为上次参评时的提示，unknown 表示尚未评估。相似度不是概率。

With the server's opt-in speaker verification v2, uncertain speakers retain their IDs. Optional `speakers[].verification` records the original decision reason, clip count and enhanced-track use. Sample `verification_quality` reflects the last evaluation and may be unknown. Scores are cosine similarities.

```bash
BASE_URL=${AUDIO_INTEL_BASE_URL:-http://127.0.0.1:20810}
JOB_ID=${JOB_ID:?export an ASR job ID}
AUTH=(); if [[ -n "${AUDIO_INTEL_API_KEY:-}" ]]; then AUTH=(-H "Authorization: Bearer $AUDIO_INTEL_API_KEY"); fi
curl -fsS "${AUTH[@]}" "$BASE_URL/api/v1/jobs/$JOB_ID" | jq '{groups: .request.voiceprint_groups, match: .result.voiceprint_library, speakers: [.result.speakers[] | {id, verification}]}'
```

网页重命名弹窗支持从声纹库选择已有人员，自动填入姓名和备注，并允许继续手动修改。选择没有备注的人员会清空原备注。保存使用当前输入的姓名、备注快照；人员列表加载或失败时仍可手动填写，加载失败支持重试。API 客户端同样可从 `GET /api/v1/voiceprints/people` 取得人员资料，将其 `name` 和 `note` 作为 PATCH 请求提交。

网页默认仅修改当前发言，也可选择整场该人的所有发言，包含被搜索隐藏的发言。保存前核对数量。手工指定的相同姓名及备注在任务内复用人工身份。识别结果以片段的 speaker_label 为准。一个 speaker 下可能有不同人员，筛选、改名及入库按显示身份区分。只有旧式无 selection 的请求使用整组改名。筛选不影响全文导出。

保存返回完整更新结果，并同步 JSON、TXT、SRT、VTT 导出。客户端应使用返回的说话人 ID；已合并移除的 ID 返回 404。保存失败返回 503，可重试。声纹库和既有入库样本不随任务编辑改变。其他历史任务只在显式保存时合并，不在读取或启动时批量改写。

PATCH accepts required `name` and optional `note` (at most 20 normalized characters). Names must be nonempty after trimming and are retained in full without 80-character truncation. Omission preserves the note; null or blank clears it. Speaker results add active `name` and `note` while retaining `label`; historical results may lack these fields. The browser rename dialog can copy a library person's name and note into editable fields; a person without a note clears the previous note. Manual entry remains available while the library loads or fails, with retry on failure. API clients can copy `name` and `note` from `GET /api/v1/voiceprints/people` into the PATCH body. Saves snapshot the current inputs. The reader edits the current utterance by default. Supply selection.segment_ids and selection.display_id (person: followed by the segment match person_id, otherwise the speaker ID). Set selection.revision to speaker_revision or zero if missing. For selection.whole=true include every nonempty segment of this identity. Conflicts return 409. Only unscoped legacy edits apply to a group. Read speaker_label per segment. Exports always include the full transcript. Use the returned IDs; removed IDs return 404. Exports are refreshed, while voiceprint-library data and other historical jobs retain their snapshots. A save failure returns 503 and can be retried.

```bash
set -euo pipefail
BASE_URL=${AUDIO_INTEL_BASE_URL:-http://127.0.0.1:20810}
JOB_ID=${JOB_ID:?export the completed ASR job ID first}
SEGMENT_ID=${SEGMENT_ID:?export the segment number from the job JSON}
AUTH=(); if [[ -n "${AUDIO_INTEL_API_KEY:-}" ]]; then AUTH=(-H "Authorization: Bearer $AUDIO_INTEL_API_KEY"); fi
JOB=$(curl -fsS "${AUTH[@]}" "$BASE_URL/api/v1/jobs/$JOB_ID")
ROW=$(jq -ce --argjson id "$SEGMENT_ID" '.result.segments[] | select(.id==$id)' <<<"$JOB")
SPEAKER_ID=$(jq -r '.speaker' <<<"$ROW")
BODY=$(jq -c --argjson row "$ROW" '{name:"张三",note:"研发一部",selection:{segment_ids:[$row.id],whole:false,revision:(.result.speaker_revision // 0),display_id:(if $row.voiceprint_match.person_id then "person:"+$row.voiceprint_match.person_id else $row.speaker end)}}' <<<"$JOB")
curl --fail-with-body "${AUTH[@]}" -X PATCH "$BASE_URL/api/v1/jobs/$JOB_ID/speakers/$SPEAKER_ID" --json "$BODY"
```

人员按规范化的“姓名＋备注”组合判重，ID 保持稳定。规范化采用 NFKC、空白折叠和大小写折叠；备注选填、最多 20 字，null、空字符串和纯空白等价。同名且备注不同可以共存，组合重复返回 409。系统全名与去姓热词表按词去重，备注不进入热词；只要仍有同名人员开启同步，对应姓名就保留。自定义词表名称仍唯一。

People are unique by normalized name plus note, while IDs remain stable. Normalization uses NFKC, whitespace folding, and case folding. Notes are optional, limited to 20 characters, and null equals blank. Duplicate combinations return 409. System name hotwords are deduplicated; notes never become hotwords, and a name remains while any matching person opts in. Custom hotword-list names remain unique.

所有样本响应包含持久化 `name`。上传可传可选 `name` 基名，省略时使用文件名（不含扩展名）；录音界面传录制时间名称，ASR 导入使用任务名与段落号。新建时遇到重名自动追加 ` (2)` 等序号。手动修改使用 `PATCH /api/v1/voiceprints/people/{person_id}/samples/{sample_id}`，JSON 为 `{"name":"会议室录音"}`；规范化后 1–80 字，同一人员内唯一，冲突返回 409、非法名称或额外字段返回 422、人员/样本不匹配返回 404。待分析、可用和失败样本均可重命名，不会重新分析或修改音频。

All sample responses include persistent `name`. Upload accepts an optional name base, defaulting to the filename without extension; the recording UI supplies its recording time, and ASR imports use task name plus segment number. Creation adds ` (2)` etc. on collisions. PATCH the sample with `{"name":"Meeting room recording"}` to rename it in any state. Names contain 1–80 normalized characters, unique within each person: duplicate 409, invalid name or extra fields 422, missing/mismatched person or sample 404. Renaming never reruns analysis or changes audio.

TTS 使用稳定样本 ID，提交时保存人员姓名、备注和样本名称快照。库改名不会改写历史或导致同请求幂等重放冲突，失败/取消后重试仍使用保存的请求。有序序列结果继续使用契约 v1。旧 `POST /api/v1/tts/voices` 按姓名找到多人时返回 409；改用上述声纹 API 明确指定人员 ID。

TTS uses stable sample IDs and snapshots person names, notes, and sample names at submission. Later renames preserve history and same-request idempotent replay; retries use the persisted request. Ordered results remain contract v1. Legacy `POST /api/v1/tts/voices` returns 409 when a name matches multiple people; use the voiceprint API with an explicit person ID instead.

自动克隆参考上限读取 `limits.max_clone_reference_seconds`（当前 15 秒）。超长参考保留开头至上限以内的最后一个完整字词边界，原样本保持完整；提交前显示上限，不承诺精确使用时长。单条克隆完成后 `reference_duration_original` 和 `reference_duration_used` 为实际测得时长，`reference_truncated` 表示是否截取；历史结果缺少字段时不推测时长。

Read `limits.max_clone_reference_seconds` (currently 15) for automatic selection only. Manual library ranges are advertised separately by `tts.model_capabilities[].controls.reference_range`; the original sample remains intact. Missing historical duration/range values are never inferred.

## 手动声纹参考区间 / Manual voiceprint reference ranges

单条和文档提交使用成对表单字段 `reference_start_seconds` / `reference_end_seconds`；序列在每个 `items[]` 内提供。仅支持 `voice_mode=voiceprint`，区间可从原样本任意位置开始，长度 3–30 秒。省略两端时仍自动使用最多前 15 秒；浏览器记忆不会成为 API 默认值。不完整、重复、非有限、越界区间或不支持的模式返回 `422`（区间业务校验使用 `invalid_reference_range`）。

Single/document jobs accept paired form endpoints; sequences accept endpoints per item. Only library voiceprint mode supports a manual interval, 3–30 seconds long anywhere in the original sample. Omit both for automatic selection of at most the first 15 seconds. Invalid pairs, duplicate form fields, non-finite/out-of-bounds values or unsupported modes return 422. The interval is part of idempotent request identity: same input replays with 200, changed interval with the same key returns 409.

音频与文字向内对齐到完整词，实际区间仍需至少 3 秒；缺失或无效对齐在独立离线 aligner 中重新计算一次，仍无效则任务明确失败。任务使用提交快照，不修改原样本。结果的 `reference_start_seconds_used`、`reference_end_seconds_used`、`reference_text_used` 回显实际范围；序列在对应 item 回显。

Audio and text are cropped together to complete aligned words; effective manual duration must remain at least 3 seconds. Missing/invalid alignment is recomputed once offline, then fails explicitly if still invalid. Result fields above report the actual original-sample interval and text, per item for sequences. Retries retain submission snapshots.

```bash
set -euo pipefail
BASE_URL=${AUDIO_INTEL_BASE_URL:-http://127.0.0.1:20810}
SAMPLE_ID=${SAMPLE_ID:?export a ready voiceprint sample ID first}
TTS_KEY=${TTS_KEY:-$(python3 -c 'import uuid; print(uuid.uuid4())')}
AUTH=(); if [[ -n "${AUDIO_INTEL_API_KEY:-}" ]]; then AUTH=(-H "Authorization: Bearer $AUDIO_INTEL_API_KEY"); fi
curl --fail-with-body -sS "${AUTH[@]}" -H "Idempotency-Key: $TTS_KEY" \
  -F 'text=这次使用样本中间的声音。' -F voice_mode=voiceprint \
  -F "voiceprint_sample_id=$SAMPLE_ID" -F compute_device=cpu \
  -F reference_start_seconds=10 -F reference_end_seconds=40 \
  "$BASE_URL/api/v1/tts/jobs"
```

示例要求样本至少 40 秒且选区含充分完整语音；相同提交重试复用 `TTS_KEY`。/ This example requires a sample of at least 40 seconds with sufficient complete speech; retain `TTS_KEY` for retries.

`GET /api/v1/voiceprints/samples/{sample_id}/audio/waveform` 返回 `{artifact_name,duration,waveform}`，最多 240 个时间均匀峰值，需鉴权；繁忙时遵循 429/Retry-After，读取期间删除返回 409。 / This authenticated waveform endpoint returns up to 240 timed peaks; honor busy 429/Retry-After responses and retry deletion after an active reader releases its lease (409).

## 文档分段与专辑 / Document segmentation and albums

`auto` 优先结构，目标字数仅用于无可靠结构的正文或章前内容；完整结构章节不受目标限制。`length` 按目标字数寻找自然边界。`basis` 表示结构来源或文本边界，不是另一个模式参数。批量移除由客户端逐项调用既有 DELETE，分别报告成功/失败，不是原子批量接口。

Structural `auto` uses the character target only as a fallback for unstructured text/prefaces; `length` applies the target throughout. Section basis identifies structural sources or text boundaries. Bulk removal uses individual DELETE calls with per-entry outcomes, not an atomic bulk endpoint.

新文档任务保存服务端只读 `request.document.audio_metadata`，专辑由文档标题、音色/人员姓名及 UTC 创建时间组成；分段按选择顺序写入曲序。单段、ZIP、完整 MP3 使用相同专辑，完整音频无分段曲序。下载按需流式重封装；旧任务不自动补写。

New document jobs snapshot server-owned album metadata. Section, ZIP and complete MP3 exports share the document/voice/UTC-time album; selected sections have track order, complete audio has no section track number. Downloads stream on demand without stored complete exports. Historical jobs are not automatically retagged.

章节列表通过 `missing_chunks` 标出需要补生成的块（从 1 开始编号）。重试复用已验证的块。通过鉴权接口 `GET /api/v1/jobs/{job_id}/document/sections/{section_id}/audio` 可获取已完成章节，支持 Range。任务成功后，整书下载的 `complete` 和 `html_complete` 模式支持 `quality=compact`，按需输出 32 kbps 音频。

Section status reports one-based `missing_chunks` when gaps are recorded. Retry reuses verified chunks. The authenticated section audio endpoint above supports MP3 byte ranges for completed chapters. After job success, complete MP3 and HTML downloads accept `quality=compact` to stream 32 kbps audio.

## 语音生成保护 / TTS generation guard

单条、文档、序列及兼容 TTS 默认按内部文本块限制异常生成；8192 是生成上限，不是文档分段字数。未自然结束、空音频或非有限波形触发局部重试，每原始块最多额外 3 次；只在重试时清理符合条件的目录点线。重试次数通过日志跨文档资源恢复保留；手动任务重试开启新预算，序列仍完整重跑保存请求。

Generation protection covers single, document, sequence and compatible TTS. Only invalid original chunks receive up to three extra singleton calls, with the same voice/reference and existing sampling parameters. Normal rows are preserved. Durable journals preserve the allowance through resource recovery. User-initiated retries start a new attempt. Sequences replay the complete saved request. If gaps remain at the end of a document job, `TtsGenerationGuardError` leaves completed sections and verified chunks available for retry.

`tts_chunk_retry` 阶段以 `current/total`、`unit=attempt` 表示额外尝试，整体进度不倒退。详情/结果可选 `generation_guard` 包含 `version`、`checked_chunks`、`retried_chunks`、`retry_attempts`、`recovered_chunks`；不计历史复用段，字段缺失表示未记录，不能视为已检查。全局列表/SSE 仍仅摘要。

The retry stage reports attempts while overall progress remains monotonic. Optional detail/result counters describe checked original chunks in this attempt, excluding historical sections reused without generation. Missing counters do not imply coverage; global lists/SSE remain summary-only. Natural EOS and finite audio do not certify pronunciation, absence of repetition, or listening quality. No public sampling controls are added.

"""


OPENAPI_TAGS = [
    {"name": "Service / 服务", "description": "公开健康探针、能力和受保护系统状态。 / Health, capabilities, and system status."},
    {"name": "Authentication / 鉴权", "description": "Bearer API key 与同源 HttpOnly 浏览器会话。 / Bearer API key and same-origin browser sessions."},
    {"name": "ASR / 语音识别", "description": "原生异步 ASR 任务。 / Native asynchronous transcription jobs."},
    {"name": "TTS / 语音合成", "description": "预置音色、声音克隆与 1.7B 音色设计。 / Preset voices, voice cloning, and 1.7B voice design."},
    {"name": "Voiceprints / 声纹库", "description": "人员、样本、入库和受保护音频。 / People, samples, imports, and protected audio."},
    {"name": "Library / 资料库", "description": "声纹、热词及脱敏规则完整迁移、预览、合并、替换和备份。 / Complete voiceprint, hotword and redaction settings transfer, preview, merge, replacement, and backup."},
    {"name": "Jobs / 任务", "description": "状态、进度、结果、取消、重试、文件和 SSE。 / Status, progress, results, cancellation, retry, media, and SSE."},
    {"name": "OpenAI compatibility / OpenAI 兼容", "description": "同步兼容接口；长任务优先使用原生异步 API。 / Synchronous compatibility endpoints; prefer native jobs for long work."},
]


def bilingual(chinese: str, english: str) -> str:
    return f"{chinese}\n\n**English:** {english}"


def problem_response(description: str, status: int) -> dict[str, Any]:
    return {
        "description": description,
        "content": {
            "application/problem+json": {
                "schema": {"$ref": "#/components/schemas/ProblemDetail"},
                "example": {
                    "type": "about:blank", "title": description, "status": status,
                    "code": f"http_{status}", "detail": description,
                },
            }
        },
    }


def problem_examples_response(
    description: str,
    status: int,
    examples: dict[str, dict[str, Any]],
    schema: str = "ProblemDetail",
    headers: dict[str, Any] | None = None,
) -> dict[str, Any]:
    response: dict[str, Any] = {
        "description": description,
        "content": {
            "application/problem+json": {
                "schema": {"$ref": f"#/components/schemas/{schema}"},
                "examples": {
                    key: {
                        "summary": value["detail"],
                        "value": {
                            "type": "about:blank", "title": value["detail"],
                            "status": status, **value,
                        },
                    }
                    for key, value in examples.items()
                },
            }
        },
    }
    if headers:
        response["headers"] = headers
    return response


def idempotency_replay_response(schema: str) -> dict[int, dict[str, Any]]:
    return {
        200: {
            "description": "同一请求的幂等重放 / Idempotent replay of the same request",
            "headers": {
                "Idempotency-Replayed": {
                    "description": "幂等重放时固定为 true / Always true for an idempotent replay",
                    "schema": {"type": "string", "enum": ["true"]},
                }
            },
            "content": {
                "application/json": {
                    "schema": {"$ref": f"#/components/schemas/{schema}"},
                }
            },
        }
    }


def conditional_job_responses() -> dict[int, dict[str, Any]]:
    etag_header = {
        "description": "任务与同类队列上下文版本 / Version of the job and same-kind queue context",
        "schema": {"type": "string"},
    }
    cache_header = {
        "description": "要求客户端重新校验 / Requires client revalidation",
        "schema": {"type": "string", "example": "no-cache"},
    }
    return {
        200: {
            "description": "当前任务快照 / Current job snapshot",
            "headers": {"ETag": etag_header, "Cache-Control": cache_header},
            "content": {
                "application/json": {
                    "schema": {"$ref": "#/components/schemas/JobResponse"},
                }
            },
        },
        304: {
            "description": "If-None-Match 仍匹配；无响应体 / If-None-Match still matches; no response body",
            "headers": {"ETag": etag_header, "Cache-Control": cache_header},
        },
    }


def sse_response(event: str, schema: str, example: str) -> dict[str, Any]:
    return {
        "description": "Server-Sent Events",
        "content": {
            "text/event-stream": {
                "schema": {"type": "string"},
                "example": f"event: {event}\\ndata: {example}\\n\\n",
            }
        },
        "x-event-data-schema": {"$ref": f"#/components/schemas/{schema}"},
    }


AUTH_RESPONSES = {
    401: problem_response("缺少或无效的 Bearer 密钥 / Missing or invalid Bearer key", 401),
    403: problem_response("浏览器 Cookie 写入不是同源请求 / Cookie-authenticated write is not same-origin", 403),
}

NOT_FOUND_RESPONSE = {404: problem_response("资源不存在 / Resource not found", 404)}
CONFLICT_RESPONSE = {409: problem_response("资源状态冲突 / Resource state conflict", 409)}
SERVICE_RESPONSE = {503: problem_response("服务或请求的计算设备不可用 / Service or requested compute device unavailable", 503)}
VALIDATION_RESPONSE = {
    422: {
        "description": "参数或业务校验失败 / Parameter or business validation failed",
        "content": {
            "application/problem+json": {"schema": {"$ref": "#/components/schemas/ProblemDetail"}},
            "application/json": {"schema": {"$ref": "#/components/schemas/HTTPValidationError"}},
        },
    }
}
ASR_VALIDATION_RESPONSE = {
    422: {
        "description": "ASR 模型、热词或参数校验失败 / ASR model, hotword, or parameter validation failed",
        "content": {
            "application/problem+json": {
                "schema": {"$ref": "#/components/schemas/ProblemDetail"},
                "examples": {
                    "unknown_asr_model": {
                        "summary": "未知 ASR 模型 / Unknown ASR model",
                        "value": {
                            "type": "about:blank", "title": "Unknown ASR model", "status": 422,
                            "code": "unknown_asr_model", "detail": "Unknown ASR model",
                        },
                    },
                    "unknown_hotword_list": {
                        "summary": "未知热词词表 / Unknown hotword list",
                        "value": {
                            "type": "about:blank", "title": "Unknown hotword list IDs: hotwords_missing", "status": 422,
                            "code": "http_422", "detail": "Unknown hotword list IDs: hotwords_missing",
                        },
                    },
                    "hotword_selection_limit": {
                        "summary": "选择词表过多 / Too many selected hotword lists",
                        "value": {
                            "type": "about:blank", "title": "No more than 8 hotword lists may be selected", "status": 422,
                            "code": "http_422", "detail": "No more than 8 hotword lists may be selected",
                        },
                    },
                },
            },
            "application/json": {"schema": {"$ref": "#/components/schemas/HTTPValidationError"}},
        },
    }
}
ASR_SERVICE_RESPONSE = {
    503: problem_examples_response(
        "ASR 模型或请求的 GPU 不可用 / ASR model or requested GPU unavailable",
        503,
        {
            "asr_model_unavailable": {
                "code": "asr_model_unavailable",
                "detail": "The selected ASR model is not installed at the pinned revision",
            },
            "gpu_unavailable": {
                "code": "gpu_unavailable",
                "detail": "GPU compute is unavailable; select CPU or check NVIDIA runtime",
            },
            "gpu_runtime_not_installed": {
                "code": "gpu_runtime_not_installed",
                "detail": "GPU compute is unavailable because this deployment uses CPU-only inference runtimes; reinstall with --profile full to enable GPU compute",
            },
            "insufficient_gpu_memory": {
                "code": "insufficient_gpu_memory",
                "detail": "Qwen3-ASR-1.7B requires at least 7936 MiB total GPU memory; detected 4096 MiB",
            },
        },
    )
}
TTS_CONTROL_VALIDATION_RESPONSE = {
    422: {
        "description": "参数、业务或不支持的 TTS 控制参数 / Parameter, business, or unsupported TTS control validation failure",
        "content": {
            "application/problem+json": {
                "schema": {"$ref": "#/components/schemas/ProblemDetail"},
                "examples": {
                    name: {
                        "summary": summary,
                        "value": {"type": "about:blank", "title": detail, "status": 422, "code": code, "detail": detail},
                    }
                    for name, summary, code, detail in (
                        ("invalid_text", "文本为空或超限 / Empty or overlong text", "http_422", "Text must contain 1-50000 characters"),
                        ("unknown_tts_model", "未知 TTS 模型 / Unknown TTS model", "unknown_tts_model", "Unknown TTS model"),
                        ("unsupported_voice_mode", "模型不支持该音色模式 / Voice mode unsupported by model", "unsupported_tts_voice_mode", "The selected TTS model does not support this voice mode"),
                        ("unsupported_instruction", "模型或模式不支持指令 / Instructions unsupported by model or mode", "unsupported_tts_control", "Natural-language instructions are not supported by this model and voice mode"),
                        ("instruction_required", "VoiceDesign 缺少指令 / VoiceDesign instruction required", "tts_instruction_required", "A voice-design instruction is required"),
                        ("invalid_instruction", "指令过长 / Instruction too long", "invalid_tts_instruction", "instruct must not exceed 1000 characters"),
                    )
                },
            },
            "application/json": {"schema": {"$ref": "#/components/schemas/HTTPValidationError"}},
        },
    }
}
# Preserve the shared validation schema while documenting sequence-only failures.
TTS_SEQUENCE_VALIDATION_RESPONSE = deepcopy(TTS_CONTROL_VALIDATION_RESPONSE)
_sequence_error_examples = TTS_SEQUENCE_VALIDATION_RESPONSE[422]["content"]["application/problem+json"]["examples"]
# VoiceDesign and form-only instruction validation do not apply to sequence JSON.
for _name in ("instruction_required", "invalid_instruction", "invalid_text"):
    _sequence_error_examples.pop(_name)
_sequence_error_examples.update({
    code: {
        "summary": summary,
        "value": {"type": "about:blank", "title": detail, "status": 422, "code": code, "detail": detail},
    }
    for code, summary, detail in (
        ("duplicate_tts_sequence_item", "项目 ID 重复 / Duplicate item IDs", "Sequence item IDs must be unique"),
        ("invalid_tts_sequence_text", "空白文本 / Blank item text", "Every sequence item must contain text"),
        ("tts_sequence_too_large", "整批文本超限 / Total text exceeds the configured limit", "Sequence text must not exceed 50000 characters in total"),
        ("unknown_tts_speaker", "未知预置音色 / Unknown preset speaker", "Unknown preset speaker for item turn_0001"),
        ("invalid_tts_sequence_item", "音色模式字段冲突或缺失 / Conflicting or missing voice-mode fields", "voiceprint items require voiceprint_sample_id"),
        ("voiceprint_sample_unavailable", "声纹参考不可用 / Voiceprint reference unavailable", "Voiceprint sample sample_0123456789abcdef is not ready for TTS cloning"),
    )
})

TTS_SEQUENCE_VALIDATION_RESPONSE[422]["content"]["application/json"]["examples"] = {
    "unknown_request_field": {
        "summary": "不支持的请求字段 / Unsupported request field",
        "value": {"detail": [{"type": "extra_forbidden", "loc": ["body", "speed"], "msg": "Extra inputs are not permitted", "input": 0.5}]},
    },
    "unknown_item_field": {
        "summary": "不支持的项目字段 / Unsupported item field",
        "value": {"detail": [{"type": "extra_forbidden", "loc": ["body", "items", 0, "response_format"], "msg": "Extra inputs are not permitted", "input": "mp3"}]},
    },
}

TTS_SERVICE_RESPONSE = {
    503: problem_examples_response(
        "TTS 模型或请求的 GPU 不可用 / TTS model or requested GPU unavailable",
        503,
        {
            "tts_model_unavailable": {
                "code": "tts_model_unavailable",
                "detail": "The selected TTS checkpoint is not installed at the pinned revision",
            },
            "gpu_unavailable": {
                "code": "gpu_unavailable",
                "detail": "GPU compute is unavailable; select CPU or check NVIDIA runtime",
            },
            "gpu_runtime_not_installed": {
                "code": "gpu_runtime_not_installed",
                "detail": "GPU compute is unavailable because this deployment uses CPU-only inference runtimes; reinstall with --profile full to enable GPU compute",
            },
            "insufficient_gpu_memory": {
                "code": "insufficient_gpu_memory",
                "detail": "Qwen3-TTS-1.7B requires at least 7936 MiB total GPU memory; detected 4096 MiB",
            },
        },
    )
}
TOO_LARGE_RESPONSE = {413: problem_response("上传文件超过服务限制 / Uploaded file exceeds the service limit", 413)}
IDEMPOTENCY_RESPONSES = {
    400: problem_examples_response(
        "缺少或无效的 Idempotency-Key / Missing or invalid Idempotency-Key",
        400,
        {
            "required": {
                "code": "idempotency_key_required",
                "detail": "Idempotency-Key is required",
            },
            "invalid": {
                "code": "invalid_idempotency_key",
                "detail": "Idempotency-Key must contain 8-128 HTTP token characters",
            },
        },
    ),
    409: problem_examples_response(
        "幂等键对应的请求不一致 / Idempotency-Key request conflict",
        409,
        {
            "conflict": {
                "code": "idempotency_key_conflict",
                "detail": "Idempotency-Key was already used with a different request",
            },
        },
    ),
}
OPTIONAL_IDEMPOTENCY_RESPONSES = {
    400: problem_examples_response(
        "无效的可选 Idempotency-Key / Invalid optional Idempotency-Key",
        400,
        {
            "invalid": {
                "code": "invalid_idempotency_key",
                "detail": "Idempotency-Key must contain 8-128 HTTP token characters",
            },
        },
    ),
    409: IDEMPOTENCY_RESPONSES[409],
}
ADMISSION_RESPONSE = {
    429: problem_examples_response(
        "本地队列、提交并发或磁盘保护拒绝 / Local queue, submission, or storage admission rejected",
        429,
        {
            "submission_concurrency_limited": {
                "code": "submission_concurrency_limited",
                "detail": "Too many submissions are being persisted; retry shortly",
                "retry_after_seconds": 1,
                "queue": {"kind": "asr", "depth": 2, "capacity": 5},
                "storage": {"free_bytes": 10737418240, "minimum_free_bytes": 5368709120},
            },
            "queue_capacity_reached": {
                "code": "queue_capacity_reached",
                "detail": "The ASR queue has reached its configured capacity",
                "retry_after_seconds": 30,
                "queue": {"kind": "asr", "depth": 5, "capacity": 5},
                "storage": {"free_bytes": 10737418240, "minimum_free_bytes": 5368709120},
            },
            "insufficient_queue_storage": {
                "code": "insufficient_queue_storage",
                "detail": "The local data volume does not have enough reserved free space",
                "retry_after_seconds": 300,
                "queue": {"kind": "tts", "depth": 0, "capacity": 5},
                "storage": {"free_bytes": 4294967296, "minimum_free_bytes": 5368709120},
            },
        },
        schema="AdmissionProblemDetail",
        headers={
            "Retry-After": {
                "description": "建议等待秒数 / Suggested delay in seconds",
                "schema": {"type": "integer", "minimum": 1},
            }
        },
    )
}

BINARY_SCHEMA = {"type": "string", "format": "binary"}


FIELD_DESCRIPTIONS = {
    "id": "资源的稳定本地标识 / Stable local resource identifier",
    "name": "资源名称 / Resource name",
    "kind": "任务类型 / Job kind",
    "state": "当前状态 / Current state",
    "status": "服务或请求状态 / Service or request status",
    "version": "服务版本 / Service version",
    "progress": "任务整体进度 0–1 / Overall job progress from 0 to 1",
    "stage": "当前处理阶段 / Current processing stage",
    "display_name": "面向用户的任务名称 / User-facing job name",
    "request": "创建任务时保存的请求快照 / Request snapshot stored when the job was created",
    "result": "成功任务的结果；未完成时为 null / Successful result; null before completion",
    "error_code": "稳定错误代码 / Stable error code",
    "error_message": "可读错误详情；WorkerProcessExit 可含退出码、平台信号和疑似 OOM 提示，不作为机器判断依据 / Human-readable error detail; WorkerProcessExit may include exit code, platform signal and possible OOM evidence; clients must use error_code",
    "created_at": "创建时间（ISO 8601） / Creation time in ISO 8601 format",
    "updated_at": "最后更新时间（ISO 8601） / Last update time in ISO 8601 format",
    "started_at": "开始处理时间（ISO 8601） / Processing start time in ISO 8601 format",
    "finished_at": "终态时间（ISO 8601） / Terminal time in ISO 8601 format",
    "heartbeat_at": "worker 最近心跳时间（ISO 8601），空闲时约每 15 秒刷新 / Latest worker heartbeat in ISO 8601 format, refreshed about every 15 seconds when idle",
    "processing_as_of": "累计处理耗时的基准时间 / Reference time for accumulated processing duration",
    "processing_seconds": "累计实际处理秒数，不含排队 / Accumulated processing seconds excluding queue wait",
    "duration": "音频时长，单位秒 / Audio duration in seconds",
    "start": "片段或字词开始时间，单位秒 / Segment or word start time in seconds",
    "end": "片段或字词结束时间，单位秒 / Segment or word end time in seconds",
    "text": "转写文本或待合成文本 / Transcript or text to synthesize",
    "language": "语种；可用值以 capabilities 为准 / Language; read supported values from capabilities",
    "compute_device": "计算设备 cpu 或 gpu / Compute device: cpu or gpu",
    "compute_device_name": "提交或执行时记录的具体设备名称 / Concrete device name recorded at submission or execution",
    "items": "返回的资源条目 / Returned resource items",
    "count": "当前响应中的条目数量 / Number of items in this response",
    "total": "当前筛选条件下的总数 / Total matching the current filters",
    "limit": "当前分页上限 / Current page-size limit",
    "offset": "当前分页偏移 / Current page offset",
    "has_more": "是否还有后续分页 / Whether another page is available",
    "status_url": "任务状态与进度轮询地址 / Job status and progress polling URL",
    "result_url": "成功后读取结果的地址 / Result URL available after success",
    "source_url": "受保护的 ASR 原始音源地址 / Protected ASR source-media URL",
    "playback_url": "与 ASR 时间戳一致的受保护 WAV 播放地址；历史任务可能缺失 / Protected WAV on the ASR timeline; may be absent in historical jobs",
    "poll_after_seconds": "建议轮询间隔秒数 / Suggested polling interval in seconds",
    "artifacts": "可通过受保护 URL 下载的任务产物 / Job artifacts available through protected URLs",
    "waveform": "归一化波形采样值 / Normalized waveform samples",
    "segments": "带时间范围的转写片段 / Timestamped transcription segments",
    "speakers": "任务完成时保存的说话人快照 / Speaker snapshots stored at completion",
    "sample_rate": "音频采样率，单位 Hz / Audio sample rate in Hz",
    "format": "输出文件格式 / Output file format",
    "voice_mode": "TTS 音色来源模式 / TTS voice-source mode",
    "model_name": "实际加载的固定版本模型名称 / Pinned checkpoint name loaded for execution",
    "model_capabilities": "按公共模型 ID 列出的设备、音色模式与控制能力 / Device, voice-mode, and control capabilities by public model ID",
    "checkpoints": "该模型组按音色模式使用的固定版本检查点 / Pinned checkpoints used by this model group and voice mode",
    "instruct": "模型原生自然语言音色与表达指令 / Native natural-language voice and expression instruction",
    "precision": "模型执行精度 / Model execution precision",
    "quantized": "是否使用量化模型 / Whether a quantized model was used",
}

DATETIME_FIELDS = {
    "created_at", "updated_at", "started_at", "finished_at", "heartbeat_at",
    "processing_as_of", "earliest", "latest",
}

REQUEST_EXAMPLES: dict[tuple[str, str], dict[str, dict[str, Any]]] = {
    ("/api/v1/jobs/storage", "post"): {
        "selected_jobs": {"summary": "测量任务文件 / Measure owned job files", "value": {"job_ids": ["asr_example"], "refresh": False}},
    },
    ("/api/v1/jobs/{job_id}/speakers/{speaker_id}", "patch"): {
        "one_utterance": {"summary": "修改一条发言 / Edit one utterance", "value": {"name": "张三", "note": None, "selection": {"segment_ids": [3], "display_id": "Speaker_1", "revision": 0, "whole": False}}},
        "name_and_note": {"summary": "更新姓名与备注，合并相同人员 / Update name and note, merging matching identities", "value": {"name": "张三", "note": "研发一部"}},
        "preserve_note": {"summary": "只修改姓名，保留备注 / Rename while preserving the note", "value": {"name": "李四"}},
        "clear_note": {"summary": "清除备注 / Clear the note", "value": {"name": "张三", "note": None}},
        "long_name": {"summary": "完整保留较长人员姓名 / Retain a longer person name in full", "value": {"name": "会议人员" * 24, "note": "研发一部"}},
    },
    ("/api/v1/asr/jobs", "post"): {
        "meeting": {"summary": "默认模型会议转写 / Meeting transcription with the default model", "value": {"file": "meeting.wav", "source_modified_at": "2025-04-03T14:15:16+08:00", "model": "qwen3-asr-0.6b", "language": "Auto", "speaker_count": "auto", "diarize": True, "align": True, "compute_device": "gpu", "accelerate_single_task": True}},
        "large_model_hotwords": {"summary": "1.7B CPU 与场景热词 / 1.7B CPU with scenario hotwords", "value": {"file": "meeting.wav", "model": "qwen3-asr-1.7b", "language": "Chinese", "context": "项目会议", "hotword_list_ids": "hotwords_0123456789abcdef", "speaker_count": "auto", "compute_device": "cpu", "accelerate_single_task": True}},
    },
    ("/api/v1/asr/hotword-lists", "post"): {
        "project_terms": {"summary": "创建项目词表 / Create a project vocabulary", "value": {"name": "项目代号", "terms": ["Sandevistan-Audio", "Qwen3-ASR"]}},
    },
    ("/api/v1/asr/hotword-lists/{item_id}", "patch"): {
        "replace_terms": {"summary": "完整替换词条 / Replace all terms", "value": {"terms": ["Qwen3-ASR", "ForcedAligner"]}},
    },
    ("/api/v1/voiceprints/people", "post"): {
        "person_with_note": {"summary": "创建带备注的人员 / Create a person with a note", "value": {"name": "张三", "note": "研发一部", "include_in_hotword_library": True}},
    },
    ("/api/v1/voiceprints/people/{person_id}/samples/{sample_id}", "patch"): {
        "rename_sample": {"summary": "按用途命名 / Name by purpose", "value": {"name": "会议室录音"}},
    },
    ("/api/v1/voiceprints/people/{person_id}/samples/upload", "post"): {
        "named_recording": {"summary": "上传带名称的参考样本 / Upload a named reference", "value": {"name": "录音 2026-09-09 12:00:00 UTC", "model": "qwen3-asr-0.6b", "compute_device": "cpu", "language": "Chinese"}},
    },
    ("/api/v1/voiceprints/people/{person_id}", "patch"): {
        "disable_name_hotword": {"summary": "更新备注并停止人名同步 / Update note and disable name sync", "value": {"note": "13800000000", "include_in_hotword_library": False}},
    },
    ("/v1/audio/transcriptions", "post"): {
        "hotwords": {"summary": "兼容转写与本地热词 / Compatible transcription with local hotwords", "value": {"file": "meeting.wav", "model": "qwen3-asr-1.7b", "prompt": "项目会议", "hotword_list_ids": "hotwords_0123456789abcdef", "language": "Auto", "response_format": "verbose_json", "compute_device": "cpu"}},
    },
    ("/api/v1/tts/jobs", "post"): {
        "preset": {"summary": "默认 0.6B 预置音色 / Default 0.6B preset voice", "value": {"text": "你好，这是本地语音。", "model": "qwen3-tts-0.6b", "language": "Chinese", "voice_mode": "preset", "speaker": "Vivian", "response_format": "wav", "compute_device": "gpu"}},
        "preset_1_7b": {"summary": "1.7B 预置音色与自然语言表达指令 / 1.7B preset with expression instruction", "value": {"text": "别担心，我们一步一步来。", "model": "qwen3-tts-1.7b", "language": "Chinese", "voice_mode": "preset", "speaker": "Vivian", "instruct": "温柔、安心地说，语速稍慢，音调自然。", "response_format": "wav", "compute_device": "cpu"}},
        "voice_design": {"summary": "1.7B 音色设计 / 1.7B voice design", "value": {"text": "欢迎收听今天的节目。", "model": "qwen3-tts-1.7b", "language": "Chinese", "voice_mode": "voice_design", "instruct": "成熟清晰的女性播音声线，语速中等，情绪沉稳而友好。", "response_format": "wav", "compute_device": "cpu"}},
        "inline_clone": {"summary": "分析任务克隆 / Clone from analyzed reference", "value": {"text": "这是克隆语音。", "model": "qwen3-tts-1.7b", "language": "Chinese", "voice_mode": "inline_clone", "reference_job_id": "0123456789abcdef0123456789abcdef", "reference_text": "与参考音频一致的文本", "reference_language": "Chinese"}},
        "voiceprint": {"summary": "声纹样本克隆 / Voiceprint sample clone", "value": {"text": "这是克隆语音。", "model": "qwen3-tts-1.7b", "language": "Chinese", "voice_mode": "voiceprint", "voiceprint_sample_id": "sample_0123456789abcdef"}},
    },
    ("/api/v1/tts/sequence-jobs", "post"): {
        "podcast_turns": {
            "summary": "有序的预置音色片段 / Ordered preset-voice segments",
            "value": {
                "model": "qwen3-tts-0.6b", "language": "Chinese", "voice_mode": "preset",
                "compute_device": "gpu", "accelerate_single_task": True,
                "display_name": "Podcast Act 1",
                "items": [
                    {"id": "turn_0001", "text": "欢迎收听今天的节目。", "speaker": "Vivian"},
                    {"id": "turn_0002", "text": "我们先从核心问题开始。", "speaker": "Dylan"},
                ],
            },
        },
        "voiceprint": {
            "summary": "已有声纹样本的有序片段 / Ordered segments from existing voiceprint samples",
            "value": {
                "model": "qwen3-tts-0.6b", "language": "Chinese", "voice_mode": "voiceprint",
                "compute_device": "cpu",
                "items": [
                    {"id": "turn_0001", "text": "欢迎收听今天的节目。", "voiceprint_sample_id": "sample_0123456789abcdef"},
                    {"id": "turn_0002", "text": "我们先从核心问题开始。", "voiceprint_sample_id": "sample_fedcba9876543210"},
                ],
            },
        },
    },
}

# Both modes are explicit executable request examples; omitted-field examples remain
# to document the default and legacy compatibility paths.
for _path in ("/api/v1/asr/jobs", "/v1/audio/transcriptions"):
    for _gain, _noise in ((False, False), (True, False), (False, True), (True, True)):
        REQUEST_EXAMPLES[(_path, "post")][f"audio_controls_{int(_gain)}_{int(_noise)}"] = {
            "summary": f"人声增强 {_gain} / 背景降噪 {_noise} / Independent audio controls",
            "value": {"file": "meeting.wav", "compute_device": "cpu",
                      "speech_enhancement": _gain, "background_denoise": _noise},
        }
    for _mode in ("auto", "off"):
        REQUEST_EXAMPLES[(_path, "post")][f"enhancement_{_mode}"] = {
            "summary": f"人声增强模式 / Speech enhancement: {_mode}",
            "value": {"file": "meeting.wav", "model": "qwen3-asr-0.6b",
                      "compute_device": "cpu", "audio_enhancement": _mode},
        }


JOB_EXAMPLES = {
    "queued": {"summary": "排队 / Queued", "value": {"id": "0123456789abcdef0123456789abcdef", "kind": "tts", "state": "queued", "progress": 0, "stage": "queued", "display_name": "语音合成", "request": {"text": "你好", "compute_device": "gpu"}, "created_at": "2026-08-27T12:00:00+00:00", "compute_device": "gpu", "compute_device_name": "NVIDIA GPU", "status_url": "/api/v1/jobs/0123456789abcdef0123456789abcdef", "queue": {"scope": "tts", "position": 2, "depth": 4, "capacity": 5, "waiting_for": "worker"}, "poll_after_seconds": 2}},
    "running": {"summary": "运行与细粒度进度 / Running with fine progress", "value": {"id": "0123456789abcdef0123456789abcdef", "kind": "tts", "state": "running", "progress": 0.53, "stage": "synthesis", "display_name": "语音合成", "request": {"text": "你好", "compute_device": "gpu"}, "created_at": "2026-08-27T12:00:00+00:00", "started_at": "2026-08-27T12:00:02+00:00", "compute_device": "gpu", "compute_device_name": "NVIDIA GPU", "progress_detail": {"stage_code": "synthesis", "stage_progress": 0.4, "basis": "estimated", "current": 1, "total": 3, "unit": "text_chunk", "activity": {"sequence": 2, "current": 41, "total": 90, "unit": "codec_frame", "basis": "estimated", "updated_at": "2026-08-27T12:00:10+00:00"}}, "poll_after_seconds": 1}},
    "succeeded": {"summary": "成功 / Succeeded", "value": {"id": "0123456789abcdef0123456789abcdef", "kind": "tts", "state": "succeeded", "progress": 1, "stage": "completed", "display_name": "语音合成", "request": {"text": "你好", "compute_device": "gpu"}, "result": {"duration": 1.8, "format": "wav", "speaker": "Vivian", "artifacts": []}, "created_at": "2026-08-27T12:00:00+00:00", "finished_at": "2026-08-27T12:00:12+00:00", "compute_device": "gpu", "compute_device_name": "NVIDIA GPU", "result_url": "/api/v1/jobs/0123456789abcdef0123456789abcdef/result"}},
}

RESULT_EXAMPLES = {
    "asr": {"summary": "ASR 结果 / ASR result", "value": {"voiceprint_library": {"enabled": True, "version": 2, "pipeline": "r11", "selected_people": 2, "indexed_samples": 1, "coverage": {"indexed_people": 1, "total_samples": 2, "reason_counts": {"duration": 1}, "excluded": [{"person": "李四", "sample": "片段", "reason": "duration"}]}}, "text": "欢迎使用本地转写。", "language": "Chinese", "duration": 3.2, "timestamp_precision": "word_or_character", "model": "qwen3-asr-1.7b", "model_name": "Qwen3-ASR-1.7B", "model_revision": "7278e1e70fe206f11671096ffdd38061171dd6e5", "hotword_context": {"enabled": True, "list_ids": ["hotwords_voiceprint_people", "hotwords_voiceprint_people_short"], "list_names": ["声纹库人名（全名）", "声纹库人名（去姓）"], "term_count": 2}, "segments": [{"id": 0, "start": 0, "end": 3.2, "speaker": "Speaker_0", "speaker_label": "张三（研发一部）", "voiceprint_match": {"person_id": "voice_0123456789abcdef", "name": "张三", "note": "研发一部", "score": 0.82}, "text": "欢迎使用本地转写。", "words": []}], "speakers": [{"id": "Speaker_0", "label": "张三（研发一部）", "name": "张三", "note": "研发一部", "label_source": "voiceprint", "verification": {"reason": "accepted", "clips": 4, "enhanced": True}, "voiceprint_match": {"person_id": "voice_0123456789abcdef", "name": "张三", "note": "研发一部", "score": 0.82}}], "artifacts": []}},
    "tts": {"summary": "TTS 结果 / TTS result", "value": {"duration": 1.8, "format": "wav", "sample_rate": 24000, "voice_mode": "preset", "speaker": "Vivian", "model": "qwen3-tts-1.7b", "model_name": "Qwen3-TTS-12Hz-1.7B-CustomVoice", "model_revision": "0c0e3051f131929182e2c023b9537f8b1c68adfe", "instruct": "温柔、安心地说，语速稍慢。", "compute_device": "gpu", "precision": "BF16", "quantized": False, "artifacts": []}},
}


RESULT_EXAMPLES["asr"]["value"]["playback_url"] = "/api/v1/jobs/asr_example/playback"

for _status, _reason, _mode in (
    ("off", "disabled", "off"), ("bypassed", "clean", "auto"),
    ("applied", "noise_and_gain", "auto"), ("fallback", "resource_unavailable", "auto"),
):
    _enhancement = {"mode": _mode, "status": _status, "reason": _reason, "processing_version": 6,
                    "speech_enhancement": {"strength": 1.0, "enabled": _mode == "auto", "status": _status,
                        "reason": "quiet_speech" if _status == "applied" else "audible_speech" if _status == "bypassed" else _reason},
                    "background_denoise": {"strength": 0.5, "enabled": _mode == "auto", "status": _status,
                        "reason": "noise" if _status == "applied" else _reason}}
    if _status in {"applied", "fallback"}:
        _definition = asr_enhancement_model()
        _enhancement.update(model=_definition["name"], model_revision=_definition["revision"], compute_device="cpu")
        _enhancement["background_denoise"].update(model=_definition["name"], model_revision=_definition["revision"], wet_ratio=0.5)
    _result = deepcopy(RESULT_EXAMPLES["asr"]["value"])
    _result["audio_enhancement"] = _enhancement
    if _status == "applied":
        _enhancement.update(max_gain_db=12.0, denoised_seconds=3.2, gain_seconds=3.2,
                            wet_ratio=0.5, elapsed_seconds=0.2, input_samples=51200,
                            pause_attenuated_seconds=0.0,
                            max_pause_attenuation_db=0.0, pause_suppression_reason="disabled_for_naturalness",
                            playback_url="/api/v1/jobs/asr_example/artifacts/enhanced.wav",
                            waveform=[0.1, 0.4, 0.2])
        _enhancement["speech_enhancement"]["max_gain_db"] = 12.0
        _result["artifacts"] = [{"name": "enhanced.wav", "path": "data/jobs/asr_example/output/enhanced.wav",
                                 "mime_type": "audio/wav", "size_bytes": 102444}]
    RESULT_EXAMPLES[f"asr_enhancement_{_status}"] = {
        "summary": f"音频增强状态 / Audio enhancement: {_status}", "value": _result,
    }

_zero = deepcopy(RESULT_EXAMPLES["asr"]["value"])
_zero["audio_enhancement"] = {"mode": "auto", "status": "bypassed", "reason": "strength_zero",
    "processing_version": 6, "compute_device": "cpu",
    **{key: {"enabled": True, "strength": 0.0, "status": "bypassed", "reason": "strength_zero"}
       for key in ("speech_enhancement", "background_denoise")}}
RESULT_EXAMPLES["asr_enhancement_strength_zero"] = {
    "summary": "力度为零，跳过两项 / Zero strengths bypass both operations", "value": _zero}

_legacy = deepcopy(RESULT_EXAMPLES["asr_enhancement_applied"]["value"])
_policy5 = deepcopy(RESULT_EXAMPLES["asr_enhancement_applied"]["value"])
_policy5["audio_enhancement"]["processing_version"] = 5
for _control in ("speech_enhancement", "background_denoise"):
    _policy5["audio_enhancement"][_control].pop("strength")
RESULT_EXAMPLES["asr_enhancement_policy5_legacy"] = {
    "summary": "历史策略 5，固定默认强度 / Historical policy 5, fixed default strengths", "value": _policy5}
_legacy["audio_enhancement"].update(processing_version=4)
for _control in ("speech_enhancement", "background_denoise"):
    _legacy["audio_enhancement"].pop(_control)
RESULT_EXAMPLES["asr_enhancement_policy4_legacy"] = {
    "summary": "历史策略 4，不代表新任务默认 / Historical policy 4, not the new-task default", "value": _legacy}

_partial = deepcopy(RESULT_EXAMPLES["asr_enhancement_applied"]["value"])
_partial["audio_enhancement"].update(processing_version=6, reason="partial_fallback",
    denoised_seconds=0.0,
    speech_enhancement={"strength": 1.0, "enabled": True, "status": "applied", "reason": "quiet_speech", "max_gain_db": 12.0},
    background_denoise={**_partial["audio_enhancement"]["background_denoise"],
                       "status": "fallback", "reason": "model_unavailable"})
RESULT_EXAMPLES["asr_independent_partial"] = {
    "summary": "增益成功、降噪回退 / Gain applied, denoising unavailable", "value": _partial}

RESULT_EXAMPLES["tts"]["value"]["generation_guard"] = {
    "version": 1, "checked_chunks": 1, "retried_chunks": 0,
    "retry_attempts": 0, "recovered_chunks": 0,
}
RESULT_EXAMPLES["tts_recovered"] = {
    "summary": "异常块局部恢复 / Locally recovered TTS chunk",
    "value": {**RESULT_EXAMPLES["tts"]["value"], "generation_guard": {
        "version": 1, "checked_chunks": 8, "retried_chunks": 1,
        "retry_attempts": 2, "recovered_chunks": 1,
    }},
}
JOB_EXAMPLES["tts_chunk_retry"] = {
    "summary": "异常音频局部重试 / Local recovery of abnormal audio",
    "value": {**JOB_EXAMPLES["running"]["value"], "stage": "tts_chunk_retry", "progress_detail": {
        "stage_code": "tts_chunk_retry", "basis": "observed", "current": 1, "total": 3,
        "unit": "attempt", "activity": {"sequence": 3, "current": 80, "unit": "codec_frame",
        "basis": "observed", "updated_at": "2026-08-27T12:00:10+00:00"},
    }},
}


RESULT_EXAMPLES["tts_sequence"] = {
    "summary": "有序 TTS 结果与产物映射 / Ordered TTS result and artifact mapping",
    "value": {
        "duration": 3.0, "format": "wav", "sample_rate": 24000,
        "language": "Chinese", "voice_mode": "preset", "model": "qwen3-tts-0.6b",
        "compute_device": "cpu", "precision": "FP32", "quantized": False,
        "sequence": {
            "contract_version": 1,
            "items": [
                {"id": "turn_0001", "artifact_name": "item-0000.wav", "duration": 1.5, "sample_rate": 24000},
                {"id": "turn_0002", "artifact_name": "item-0001.wav", "duration": 1.5, "sample_rate": 24000},
            ],
        },
        "artifacts": [
            {"name": f"item-{index:04d}.wav", "path": f"data/jobs/0123456789abcdef0123456789abcdef/output/item-{index:04d}.wav", "mime_type": "audio/wav", "size_bytes": 72044}
            for index in range(2)
        ],
    },
}
JOB_EXAMPLES["tts_sequence_succeeded"] = {
    "summary": "有序 TTS 任务成功 / Ordered TTS job succeeded",
    "value": {
        **JOB_EXAMPLES["succeeded"]["value"],
        "display_name": "Podcast Act 1",
        "request": {
            "purpose": "tts_sequence", "sequence_contract_version": 1,
            "model": "qwen3-tts-0.6b", "language": "Chinese", "voice_mode": "preset",
            "compute_device": "cpu", "accelerate_single_task": True,
            "sequence_items": REQUEST_EXAMPLES[("/api/v1/tts/sequence-jobs", "post")]["podcast_turns"]["value"]["items"],
        },
        "compute_device": "cpu", "compute_device_name": "CPU",
        "result": RESULT_EXAMPLES["tts_sequence"]["value"],
    },
}


def _device_examples(minimum_memory_mib: int) -> list[dict[str, Any]]:
    return [
        {"id": "cpu", "precision": "FP32", "available": True, "default": False, "quantized": False},
        {
            "id": "gpu", "precision": "BF16", "available": True, "default": True, "quantized": False,
            "minimum_memory_mib": minimum_memory_mib, "total_memory_mib": 8151,
        },
    ]


def _capabilities_example() -> dict[str, Any]:
    from .video_detection import capability as scene_detection_capability
    asr_entries = []
    for model in asr_models():
        asr_entries.append({
            "id": model["public_id"], "name": model["name"], "revision": model["revision"],
            "installed": True, "installation_state": "ready", "default": bool(model.get("default")),
            "compute_devices": _device_examples(int(model["minimum_gpu_memory_mib"])),
        })

    empty_controls = {
        "instruction_voice_modes": [], "instruction_required_voice_modes": [],
        "max_instruction_chars": 1000, "speaking_rate_parameter": False,
        "pitch_parameter": False, "sampling_parameters": False,
        "reference_range": {"voice_modes": ["voiceprint"], "min_seconds": 3, "max_seconds": 30, "default_max_seconds": 15},
    }
    tts_entries = []
    physical_models = []
    for model in tts_models():
        is_large = model["public_id"] == "qwen3-tts-1.7b"
        controls = dict(empty_controls)
        if is_large:
            controls.update({
                "instruction_voice_modes": ["preset", "voice_design"],
                "instruction_required_voice_modes": ["voice_design"],
            })
        checkpoints = []
        for variant, checkpoint in model["checkpoints"].items():
            physical_models.append(checkpoint["name"])
            checkpoints.append({
                "variant": variant, "name": checkpoint["name"], "revision": checkpoint["revision"],
                "installed": True, "installation_state": "ready",
            })
        voice_modes = ["preset", "profile", "inline_clone", "voiceprint"]
        if is_large:
            voice_modes.append("voice_design")
        tts_entries.append({
            "id": model["public_id"], "name": model["name"], "default": bool(model["default"]),
            "installed": True, "installation_state": "ready", "voice_modes": voice_modes,
            "compute_devices": _device_examples(int(model["minimum_gpu_memory_mib"])),
            "controls": controls, "checkpoints": checkpoints,
        })

    enhancer = asr_enhancement_model()
    default_asr = next(item for item in asr_entries if item["default"])
    default_tts = next(item for item in tts_entries if item["default"])
    return {
        "services": ["asr", "tts"], "offline": True,
        "deployment": {"profile": "full", "default_compute_device": "gpu", "gpu_runtime_installed": True},
        "asr": {
            "transcript_guide": {"supported": True, "after_transcription": True},
            "transcript_optimization": {
                "supported": True, "provider": "openai_chat_completions", "minimum_context": 16384, "output_tokens": 4096, "batching": {"supported": True, "enabled": True, "max_items": 48, "reason": "joint_generation", "eligible_models": [], "model_independent": True, "packet_version": 1, "retains_fine_insights": True, "independent_prose_review": True}, "call_budget": CALL_BUDGET_CAPABILITY,
                "text_versions": ["original", "optimized", "comparison"],
                "rewrite_modes": ["polish", "rewrite", "editorial"], "after_transcription": True, "default_rewrite_mode": "rewrite",
                "summaries": {"version": 2, "automatic_fallback": True, "max_model_calls_per_node": 3,
                    "node_timeout_seconds": 60, "group_sentences": 2, "continuous_script_chars": 50,
                    "word_script_words": 30, "scene_title_chars": 20, "scene_title_words": 10, "retry_missing": True},
            },
            "audio_enhancement": {"supported": True, "available": True, "default": "auto",
                "modes": ["auto", "off"], "model": enhancer["name"], "model_revision": enhancer["revision"],
                "compute_device": "cpu", "preserves_all_speakers": True, "enhanced_playback": True,
                "speech_enhancement": {"supported": True, "available": True, "default": True,
                    "model": None, "model_revision": None, "strength": strength_capabilities("gtcrn")["speech_enhancement"]},
                "background_denoise": {"supported": True, "available": True, "default": True,
                    "model": enhancer["name"], "model_revision": enhancer["revision"], "strength": strength_capabilities("gtcrn")["background_denoise"]}},
            "audio_formats": ["wav", "mp3", "flac", "m4a", "aac", "ogg", "opus", "aiff"], "concise_pdf": False,
            "transcript_export": {"formats": ["html", "docx", "json", "txt", "srt", "vtt"], "redact_default": True, "max_replacements": 100},
            "video": {"supported": True, "formats": ["mp4", "m4v", "mov", "mkv", "webm", "avi", "mpeg", "mpg", "ts"],
                      "max_upload_bytes": 26843545600, "chunk_bytes": 33554432, "upload_idle_seconds": 86400,
                      "upload_lifetime_seconds": 604800, "max_scenes": 2000, "scene_editing": True, "scene_detection": scene_detection_capability()},
            "model": default_asr["name"], "default_model": default_asr["id"], "models": asr_entries,
            "diarization": "CAM++ single-active-speaker", "speaker_count": {"min": 1, "max": 15, "default": "auto"},
            "voiceprint_library": True, "voiceprint_version": 1, "languages": ["Auto", "Chinese", "English"], "default_language": "Auto",
            "timestamp_precisions": ["segment", "word_or_character"], "aligner_languages": ["Chinese", "English"],
            "exports": ["json", "srt", "vtt", "txt"], "compute_devices": default_asr["compute_devices"],
            "single_task_acceleration": {"supported": True, "default": True},
            "hotword_library": {
                "supported": True, "max_lists": 100, "max_terms_per_list": 200, "max_selected_lists": 8,
                "max_selected_terms": 500, "max_prompt_chars": 8000, "max_name_chars": 80, "max_term_chars": 64,
            },
        },
        "tts": {
            "models": physical_models, "default_model": default_tts["id"], "model_capabilities": tts_entries,
            "voice_modes": ["preset", "profile", "inline_clone", "voiceprint", "voice_design"],
            "preset_speakers": ["Vivian"], "preset_speaker_native_languages": {"Vivian": "Chinese"},
            "languages": ["Auto", "Chinese", "English"], "default_language": "Auto", "formats": ["wav", "flac", "mp3"],
            "compute_devices": default_tts["compute_devices"],
            "single_task_acceleration": {"supported": True, "default": True},
            "sequence_jobs": {
                "supported": True, "contract_version": 1,
                "endpoint": "/api/v1/tts/sequence-jobs",
                "voice_modes": ["preset", "voiceprint"],
                "artifact_mode": "per_item", "format": "wav",
                "max_items": 100, "max_total_chars": 10000,
            },
            "controls": default_tts["controls"],
        },
        "limits": {
            "max_upload_bytes": 1073741824, "max_tts_chars": 10000, "max_clone_reference_seconds": 15,
            "max_queued_asr": 5, "max_queued_tts": 5, "max_concurrent_submissions": 2,
            "min_free_disk_bytes": 5368709120,
        },
        "events": {
            "sse": True, "global_url": "/api/v1/events", "per_job_url_template": "/api/v1/jobs/{job_id}/events",
            "heartbeat_seconds": 15, "history_replay": False, "global_mode": "summary_delta",
        },
    }


CAPABILITIES_EXAMPLE = _capabilities_example()


VIDEO_UPLOAD_EXAMPLE = {
    "id": "0123456789abcdef0123456789abcdef", "name": "lecture.mp4",
    "size_bytes": 33554432, "offset": 0, "expires_at": 1791676800.0,
    "job_id": None, "chunk_bytes": 33554432, "chunks": [],
}
VIDEO_SCENE_EXAMPLE = {"id": "scene_1", "start": 0.0, "end": 3.2, "frame_time": 1.0, "image": "scene_1.jpg"}
VIDEO_SCENES_EXAMPLE = {"revision": 1, "scenes": [{**VIDEO_SCENE_EXAMPLE, "paragraphs": [
    {"speaker": "Speaker 0", "speaker_label": "讲者", "start": 0.0, "end": 3.2,
     "text": "欢迎使用本地转写。", "segment_ids": [0]},
]}, {"id": "scene_2", "start": 3.2, "end": 4.0, "frame_time": None, "image": None, "paragraphs": []}]}
REQUEST_EXAMPLES.update({
    ("/api/v1/jobs/{job_id}/transcript-export", "post"): {
        "offline_html": {"summary": "离线阅读 / Offline HTML", "value": {"format": "html", "redact": True}},
        "editable_docx": {"summary": "可编辑 Word / Editable Word", "value": {"format": "docx", "redact": True, "replacements": []}},
        "guide_overview": {"summary": "使用已发布导读 ID 导出速览 / Export the overview with a published guide ID",
                           "value": {"format": "docx", "guide_id": "0123456789abcdef0123456789abcdef", "guide_view": "overview"}},
    },
    ("/api/v1/jobs/{job_id}/video-scene-previews", "post"): {
        "default": {"summary": "整片自动均衡预览 / Automatic Balanced whole-video preview",
                    "value": {"revision": 1}},
        "custom": {"summary": "自定义画面检测 / Custom picture detection",
                    "value": {"revision": 1, "settings": {"min_change_percent": 3, "min_stable_seconds": 1}}},
        "auto_range": {"summary": "自动检测局部试算 / Automatic interval preview",
                       "value": {"revision": 1, "mode": "auto", "video_scene_detail": "concise", "time_range": [30, 90]}},
        "decimal_duration": {"summary": "自定义小数保持时间 / Custom fractional stable duration",
                             "value": {"revision": 1, "settings": {"min_change_percent": 3, "min_stable_seconds": .6}}},
    },
    ("/api/v1/voiceprints/people/{person_id}/samples/from-asr", "post"): {
        "video_sentences": {"summary": "视频原始语句入库 / Import original video sentences",
                            "value": {"job_id": "video_example", "segment_ids": [0, 2]}},
    },
    ("/api/v1/asr/video-uploads", "post"): {"lecture": {"summary": "创建上传 / Create upload", "value": {"name": "lecture.mp4", "size_bytes": 33554432}}},
    ("/api/v1/asr/video-jobs", "post"): {"lecture": {"summary": "替换为已完成上传的 ID / Replace with a completed upload ID", "value": {
        "upload_id": VIDEO_UPLOAD_EXAMPLE["id"], "source_created_at": "2025-04-03T14:15:16+08:00", "language": "Auto", "compute_device": "cpu", "hotword_list_ids": [], "audio_enhancement": "auto",
        "video_roi": {"x": 0.0, "y": 0.0, "width": 0.8, "height": 1.0},
    }}},
    ("/api/v1/jobs/{job_id}/video-scenes", "patch"): {
        action: {"summary": label, "value": {"revision": 1, **({"scene_id": "scene_1"} if action != "restore" else {}),
            "action": action, **({"time": 1.5} if action in {"split", "boundary", "frame"} else {})}}
        for action, label in [("merge_next", "合并下一段 / Merge next"), ("split", "拆分 / Split"),
                              ("boundary", "调整结束时间 / Move boundary"), ("frame", "更换截图 / Replace frame"), ("restore", "恢复自动分段 / Restore automatic sections")]
    },
})
REQUEST_EXAMPLES[("/api/v1/jobs/{job_id}/video-scenes", "patch")]["set_export_visibility"] = {
    "summary": "设置导出时隐藏的画面，空列表恢复全部 / Set export-hidden pictures; empty restores all",
    "value": {"revision": 1, "action": "set_export_visibility", "export_hidden_scene_ids": ["scene_1"]},
}
REQUEST_EXAMPLES[("/api/v1/jobs/{job_id}/video-scenes", "patch")]["apply_detection"] = {
    "summary": "应用 ready 状态的预览 / Apply a ready preview",
    "value": {"revision": 1, "action": "apply_detection", "preview_id": "0123456789abcdef0123456789abcdef"},
}
REQUEST_EXAMPLES[("/api/v1/asr/video-jobs", "post")]["enhancement_off"] = {
    "summary": "关闭视频人声增强 / Disable video speech enhancement",
    "value": {**REQUEST_EXAMPLES[("/api/v1/asr/video-jobs", "post")]["lecture"]["value"],
              "audio_enhancement": "off"},
}
REQUEST_EXAMPLES[("/api/v1/asr/jobs", "post")]["optimize_after"] = {
    "summary": "转写后润色并分析议题 / Polish and analyze topics after transcription",
    "value": {"file": "meeting.wav", "optimization_after_transcription": '{"rewrite_mode":"polish","analyze_topics":true}'},
}
REQUEST_EXAMPLES[("/api/v1/asr/video-jobs", "post")]["optimize_after"] = {
    "summary": "精简截图并预约润色 / Concise pictures and scheduled polishing",
    "value": {"upload_id": VIDEO_UPLOAD_EXAMPLE["id"], "video_scene_detail": "concise",
              "optimization_after_transcription": {"rewrite_mode": "polish", "analyze_topics": True}},
}
REQUEST_EXAMPLES[("/api/v1/asr/jobs", "post")]["guide_after"] = {
    "summary": "音频转写后自动提炼导读 / Generate a guide after audio transcription",
    "value": {"file": "meeting.wav", "guide_after_transcription": '{"max_llm_calls":12}'},
}
REQUEST_EXAMPLES[("/api/v1/asr/video-jobs", "post")]["guide_after"] = {
    "summary": "视频转写后自动提炼导读 / Generate a guide after video transcription",
    "value": {"upload_id": VIDEO_UPLOAD_EXAMPLE["id"], "guide_after_transcription": {"max_llm_calls": 12}},
}
REQUEST_EXAMPLES[("/api/v1/jobs/{job_id}/transcript-guide", "post")] = {
    "default_model": {"summary": "以默认模型生成 / Generate with the default model",
                      "value": {"max_llm_calls": 12}},
}
REQUEST_EXAMPLES[("/api/v1/jobs/{job_id}/transcript-guide/estimate", "post")] = {
    "default_model": {"summary": "按默认模型预估 / Estimate for the default model", "value": {}},
}
REQUEST_EXAMPLES[("/api/v1/jobs/{job_id}/transcript-guide/resume", "post")] = {
    "raise_limit": {"summary": "以当前运行 ID 提高总上限 / Raise the total limit for the current run ID",
                    "value": {"run_id": "0123456789abcdef0123456789abcdef", "max_llm_calls": 16}},
}
for _gain, _noise in ((False, False), (True, False), (False, True), (True, True)):
    REQUEST_EXAMPLES[("/api/v1/asr/video-jobs", "post")][f"audio_controls_{int(_gain)}_{int(_noise)}"] = {
        "summary": f"人声增强 {_gain} / 背景降噪 {_noise} / Independent audio controls",
        "value": {"upload_id": VIDEO_UPLOAD_EXAMPLE["id"], "compute_device": "cpu",
                  "speech_enhancement": _gain, "background_denoise": _noise},
    }
for _path in ("/api/v1/asr/jobs", "/api/v1/asr/video-jobs", "/v1/audio/transcriptions"):
    REQUEST_EXAMPLES[(_path, "post")]["enhancement_strengths"] = {
        "summary": "自定义增强强度 / Custom enhancement strengths",
        "value": {**({"upload_id": VIDEO_UPLOAD_EXAMPLE["id"]} if "video-jobs" in _path else {"file": "meeting.wav"}),
                  "compute_device": "cpu", "audio_enhancement": "auto",
                  "speech_enhancement_strength": 1.5, "background_denoise_strength": 0.75}}


RESULT_EXAMPLES["asr_video"] = {"summary": "视频图文转写 / Illustrated video transcript", "value": {
    **RESULT_EXAMPLES["asr"]["value"], "video": {"contract_version": 2, "revision": 1, "duration": 4.0,
        "time_origin": 0.0, "roi": None,
        "detector": CAPABILITIES_EXAMPLE["asr"]["video"]["scene_detection"]["detector"],
        "scene_detection_mode": "auto", "video_scene_detail": "balanced", "scene_detection": None,
        "scenes": [{k:v for k,v in s.items() if k != 'paragraphs'} for s in VIDEO_SCENES_EXAMPLE['scenes']],
        "original_scenes": [{k:v for k,v in s.items() if k != 'paragraphs'} for s in VIDEO_SCENES_EXAMPLE['scenes']]},
}}
JOB_EXAMPLES["video_queued"] = {"summary": "视频任务排队 / Queued video task", "value": {
    **JOB_EXAMPLES["queued"]["value"], "kind": "asr", "purpose": "video_transcription", "display_name": "lecture.mp4",
    "request": REQUEST_EXAMPLES[("/api/v1/asr/video-jobs", "post")]["lecture"]["value"],
    "compute_device": "cpu", "compute_device_name": "CPU", "queue": {"scope": "asr", "position": 1, "depth": 1, "capacity": 5, "waiting_for": "worker"},
}}


API_DESCRIPTION += '''

## 合并正文与细分小结 / Merged prose and fine insights

以下字段用于兼容历史稿。 / These fields describe compatible historical drafts.

历史联合生成流程保持来源的说话人和画面归属。
结果中 group_summary.subgroups 按来源顺序提供 id、start、end、小结和交付方式；
小结轻量接口的 groups 仍使用正文 ordinal，并增加 d: 前缀的细分来源键。
适用的历史版本在同一请求中生成正文、标题和小结，对高风险正文另行复核。更早的稿件可省略 subgroups。
所有请求、自动修复和失败尝试仍计入同一运行的预算；暂停继续使用原来源和请求计划。

The historical joint workflow used a source-bound planner across all three modes.
group_summary.subgroups carries ordered source IDs, times and insight metadata.
The lightweight groups map adds d: prefixed fine IDs alongside body ordinals.
Applicable historical versions requested prose, titles and summaries together and reviewed risky edits separately.
All attempts still consume the same durable run allowance.

历史稿可在段落上记录检查方式 review_details.method。
local_check 表示本地规则检查，independent_model 表示独立模型复核，
source_restored 表示部分或全部正文使用原句。完成独立模型复核时可另记 independent_model=true。
independent_verdict 记录独立模型的原判（pass、fact 或 uncertain）；本地来源检查可另有判断。
restored_spans 按 original_text 的 Unicode 码点给出左闭右开区间，candidate_outcome 表示恢复前的候选判断。
restoration_reason 区分复核时间不足（deadline）、调用额度不足（call_budget）、无有效判断（missing_verdict）、候选存疑（uncertain）或事实差异（fact）。
restored_elapsed_ms 表示从创建本次运行到记录恢复原文的实际经过毫秒数。
单个句群或整段可恢复原话，段内其他改动仍可保留。已发布历史记录保留原字段，缺失的检查方式视为未知。

Published paragraphs in all three rewrite modes can report review_details.method as
local_check, independent_model or source_restored. The last value can cover part or all of a paragraph.
When recorded, independent_model=true identifies a valid independent review, restored_spans
indexes original_text in half-open Unicode code-point ranges, and candidate_outcome describes the candidate
before restoration. independent_verdict records the model's own verdict before local source checks.
restoration_reason distinguishes review time and call limits, missing verdicts, uncertainty and factual differences.
restored_elapsed_ms measures wall-clock milliseconds since the run was created. Missing historical fields indicate unknown provenance.

```python
import os
import httpx

api_key = os.environ.get("AUDIO_INTEL_API_KEY", "")
headers = {"Authorization": "Bearer " + api_key} if api_key else {}
job_id = os.environ["OPTIMIZATION_JOB_ID"]
run_id = os.environ["OPTIMIZATION_RUN_ID"]
with httpx.Client(base_url=os.environ["AUDIO_INTEL_BASE_URL"], headers=headers) as client:
    response = client.get(f"/api/v1/jobs/{job_id}/transcript-optimization/result",
                          params={"run_id": run_id})
    response.raise_for_status()
    for paragraph in response.json()["paragraphs"]:
        review = paragraph.get("review_details") or {}
        if review.get("method"):
            print(paragraph["id"], review["method"], review.get("restored_spans", []))
        for detail in (paragraph.get("group_summary") or {}).get("subgroups", []):
            print(detail["id"], detail["start"], detail["end"], detail["sentences"])
```
'''

_OPTIMIZATION_CONNECTION = {'base_url': 'http://localhost:11434/v1', 'use_proxy': False,
    'model': 'qwen3.5:9b', 'context_length': 16384, 'extra_body': {'reasoning_effort': 'none'}}
_OPTIMIZATION_VERIFIED = {**_OPTIMIZATION_CONNECTION, 'protocol': 'openai_chat_completions',
    'has_api_key': False, 'enabled': True, 'max_output_tokens': 4096, 'structured_output_mode': 'json_schema',
    'verified_at': '2026-11-03T00:00:00+00:00', 'prompt_version': 7,
    'model_context_length': None, 'observed_context_length': None, 'model_digest': None}
_OPTIMIZATION_SETTINGS_PATH = '/api/v1/settings/transcript-optimization'
REQUEST_EXAMPLES.update({
    (_OPTIMIZATION_SETTINGS_PATH + '/discover', 'post'): {
        'local_ollama': {'summary': '可选发现本地模型 / Optional local discovery', 'value': {'base_url': _OPTIMIZATION_CONNECTION['base_url'], 'use_proxy': False}},
        'compatible_cloud': {'summary': '替换为实际服务地址和密钥 / Replace with the real service URL and key', 'value': {'base_url': 'https://model.example.test/v1', 'use_proxy': False, 'api_key': 'replace-with-model-service-key'}}},
    (_OPTIMIZATION_SETTINGS_PATH + '/verify', 'post'): {
        'local_ollama': {'summary': '验证已安装模型 / Verify an installed model', 'value': deepcopy(_OPTIMIZATION_CONNECTION)}},
    (_OPTIMIZATION_SETTINGS_PATH, 'put'): {
        'verified_connection': {'summary': '使用本次验证返回的真实凭证 / Use the live token returned by verification', 'value': {**_OPTIMIZATION_CONNECTION, 'enabled': True, 'max_output_tokens': 4096, 'verification_token': 'replace-with-verification-response-token'}}},
})


def _optimization_connection_examples() -> dict[str, dict[str, Any]]:
    return {
        'Connection': {'base_url': _OPTIMIZATION_CONNECTION['base_url'], 'use_proxy': False},
        'ModelConnection': deepcopy(_OPTIMIZATION_CONNECTION),
        'SaveConfiguration': deepcopy(REQUEST_EXAMPLES[(_OPTIMIZATION_SETTINGS_PATH, 'put')]['verified_connection']['value']),
        'ConfigurationResponse': deepcopy(_OPTIMIZATION_VERIFIED),
        'ConfigurationResponseWithToken': {**_OPTIMIZATION_VERIFIED, 'enabled': False, 'verification_token': 'replace-with-verification-response-token'},
        'OptimizationModel': {'name': 'qwen3.5:9b'},
        'OptimizationModelsResponse': {'models': [{'name': 'qwen3.5:9b'}, {'name': 'qwen3.5:4b'}]},
    }


def _optimization_examples() -> dict[str, dict[str, Any]]:
    """Synthetic, consistent v2 examples shared by schemas and HTTP responses."""
    run_id, job_id, scene_id = 'a' * 32, 'b' * 32, 'scene_1'
    methods = ['model', 'model_repair', 'model_keywords', 'source_excerpt', None]
    sources = ['营销部周三前完成方案提交，否则300万预算撤销。', '技术部周五前完成数据脱敏，否则不能上线。',
               '预算为15万元，尚待财务确认。', '历史单据保留原审批记录；回滚只恢复代码版本。', '谢谢。']
    texts = [['营销部须周三前提交方案，否则300万预算撤销。'], ['技术部周五前须完成数据脱敏，否则不能上线。'],
             ['预算 · 15万元'], ['历史单据保留原审批记录'], []]
    groups, paragraphs = {}, []
    for i, (source, sentences, method) in enumerate(zip(sources, texts, methods)):
        groups[str(i)] = {'state': 'ready' if method else 'not_applicable', 'sentences': sentences, 'error': None,
            'generation_method': method, 'attempt_count': [1, 2, 3, 3, 0][i],
            'quality_notice': {'model_keywords': 'keywords', 'source_excerpt': 'source_excerpt'}.get(method),
            'skip_reason': None if method else 'no_substantive_content'}
        paragraphs.append({'id': f'group_{i}', 'ordinal': i, 'speaker': f's{i % 2}', 'speaker_label': f'Speaker {i % 2 + 1}',
            'start': i * 2., 'end': (i + 1) * 2., 'original_text': source, 'text': source, 'omitted': False,
            'generation_method': 'model', 'review_outcome': 'pass', 'review_status': 'accepted', 'review_reason': None,
            'review_details': {'stage': 'review', 'issues': [], 'diagnostic': None}, 'candidate_text': None,
            'scene_ids': [scene_id], 'merged_source_count': 1, 'segment_ids': [i],
            'sources': [{'segment_id': i, 'text': source, 'start_offset': 0, 'end_offset': len(source), 'start': i * 2., 'end': (i + 1) * 2.}],
            'group_summary': groups[str(i)]})
    scene = {'state': 'ready', 'title': '方案提交 · 数据脱敏', 'error': None, 'generation_method': 'model_keywords',
             'attempt_count': 3, 'quality_notice': 'keywords', 'skip_reason': None}
    counts = {'group': {'total': 5, 'processed': 5, 'ready': 4, 'skipped': 1, 'failed': 0, 'model_ready': 1,
                       'repaired_ready': 1, 'keyword_ready': 1, 'extractive_ready': 1, 'fallback_ready': 2},
              'scene': {'total': 1, 'processed': 1, 'ready': 1, 'skipped': 0, 'failed': 0, 'model_ready': 0,
                       'repaired_ready': 0, 'keyword_ready': 1, 'extractive_ready': 0, 'fallback_ready': 1}}
    status = {'version': 2, 'state': 'completed', 'revision': 9, 'counts': counts}
    total_chars = sum(map(len, sources))
    published = {'id': run_id, 'job_id': job_id, 'state': 'succeeded', 'published': True, 'phase': 'complete',
        'reviewed_parts': 5, 'total_parts': 5, 'requires_regeneration': False, 'model': 'qwen3.5:9b',
        'rewrite_mode': 'rewrite', 'total_chars': total_chars, 'completed_chars': total_chars,
        'completed_units': 5, 'total_units': 5, 'activity_chars': 0, 'progress': 1., 'revision': 20,
        'review_state': 'completed', 'reviewed_units': 5, 'review_total_units': 5,
        'error': None, 'created_at': '2026-10-30T00:00:00+00:00', 'updated_at': '2026-10-30T00:01:00+00:00',
        'summary_status': status}
    queued = deepcopy(published)
    queued.update(state='queued', published=False, phase='generation', reviewed_parts=0, completed_chars=0,
                  completed_units=0, progress=0., review_state='queued', reviewed_units=0)
    queued['summary_status'].update(state='pending', revision=1)
    for bucket in queued['summary_status']['counts'].values():
        for field in bucket:
            if field != 'total':
                bucket[field] = 0
    paused = deepcopy(queued)
    paused['state'] = 'paused'
    paused['summary_status']['state'] = 'paused'
    auxiliary = deepcopy(published)
    auxiliary['summary_status']['state'] = 'queued'
    bucket = auxiliary['summary_status']['counts']['group']
    bucket.update(ready=3, processed=4, extractive_ready=0, fallback_ready=1)
    auxiliary_paused = deepcopy(auxiliary)
    auxiliary_paused['summary_status']['state'] = 'paused'
    return {
        'SummaryCounts': counts['group'], 'SummaryStatus': status, 'GroupSummary': groups['2'],
        'GroupInsight': groups['2'], 'GroupDetail': {**groups['2'], 'id': 'd:g3', 'start': 4., 'end': 6.},
        'SceneSummary': scene,
        'ReviewDetails': {'stage': 'review', 'method': 'source_restored', 'independent_model': True, 'independent_verdict': 'uncertain',
            'restored_spans': [{'start': 0, 'end': len(sources[0])}], 'candidate_outcome': 'uncertain', 'restoration_reason': 'uncertain', 'issues': []},
        'OptimizationSummary': published, 'OptimizationStatus': {'enabled': True, 'published': published, 'candidate': None},
        '_queued': {'enabled': True, 'published': None, 'candidate': queued},
        '_paused': {'enabled': True, 'published': None, 'candidate': paused},
        '_auxiliary_queued': {'enabled': True, 'published': auxiliary, 'candidate': None},
        '_auxiliary_paused': {'enabled': True, 'published': auxiliary_paused, 'candidate': None},
        'SummariesResponse': {'run_id': run_id, 'summary_status': status, 'groups': groups, 'scenes': {scene_id: scene}},
        'OptimizedResult': {'run_id': run_id, 'complete': True, 'model': 'qwen3.5:9b', 'prompt_version': 7,
            'rewrite_mode': 'rewrite', 'summary_status': status, 'paragraphs': paragraphs, 'needs_review_units': 0,
            'review_state': 'completed', 'reviewed_units': 5, 'review_total_units': 5, 'uncertain_units': 0,
            'unavailable_units': 0, 'basic_cleanup_units': 0,
            'scenes': [{'id': scene_id, 'start': 0., 'end': 10., 'frame_time': None, 'image': None,
                        'title_summary': scene, 'paragraphs': paragraphs}]},
    }


def _example_for_schema(value: dict[str, Any], schemas: dict[str, Any], seen: set[str] | None = None) -> Any:
    seen = set() if seen is None else seen
    if "example" in value:
        return value["example"]
    if "const" in value:
        return value["const"]
    if "default" in value:
        return value["default"]
    if value.get("enum"):
        return value["enum"][0]
    if "$ref" in value:
        name = value["$ref"].rsplit("/", 1)[-1]
        if name in seen:
            return {}
        return _example_for_schema(schemas.get(name, {}), schemas, seen | {name})
    for key in ("allOf", "anyOf", "oneOf"):
        choices = [item for item in value.get(key, []) if item.get("type") != "null"]
        if choices:
            return _example_for_schema(choices[0], schemas, seen)
    value_type = value.get("type")
    if value_type == "object" or "properties" in value:
        return {
            name: _example_for_schema(prop, schemas, seen)
            for name, prop in value.get("properties", {}).items()
            if not prop.get("writeOnly")
        }
    if value_type == "array":
        return [_example_for_schema(value.get("items", {}), schemas, seen)]
    if value_type == "integer":
        return max(1, int(value.get("minimum", 1)))
    if value_type == "number":
        return max(0.5, float(value.get("minimum", 0.5)))
    if value_type == "boolean":
        return True
    if value.get("format") == "date-time":
        return "2026-08-27T12:00:00+00:00"
    if value.get("format") == "binary":
        return "audio.wav"
    return "string"


def enrich_openapi_schema(schema: dict[str, Any]) -> dict[str, Any]:
    """Add documentation-only descriptions and examples without changing wire models."""
    schemas = schema.setdefault("components", {}).setdefault("schemas", {})
    optimization_examples = {**_optimization_examples(), **_optimization_connection_examples()}
    for name, example in {"VideoUploadResponse": VIDEO_UPLOAD_EXAMPLE, "VideoScenesResponse": VIDEO_SCENES_EXAMPLE,
                          'AsrCapability': CAPABILITIES_EXAMPLE['asr'], **optimization_examples}.items():
        if name in schemas:
            schemas[name]["example"] = deepcopy(example)
    for schema_name, definition in schemas.items():
        if schema_name in {"HTTPValidationError", "ValidationError"}:
            continue
        for field_name, prop in definition.get("properties", {}).items():
            prop.setdefault(
                "description",
                FIELD_DESCRIPTIONS.get(
                    field_name,
                    f"{field_name} 字段；具体语义见所属接口 / {field_name} field; see the owning operation for semantics",
                ),
            )
            if field_name in DATETIME_FIELDS:
                targets = prop.get("anyOf", [prop])
                for target in targets:
                    if target.get("type") == "string":
                        target.setdefault("format", "date-time")
        if definition.get("properties") and "example" not in definition:
            definition["example"] = _example_for_schema(definition, schemas, {schema_name})

    if "CapabilitiesResponse" in schemas:
        schemas["CapabilitiesResponse"]["example"] = CAPABILITIES_EXAMPLE

    for path, methods in schema.get("paths", {}).items():
        for method, operation in methods.items():
            if method not in {"get", "head", "post", "put", "patch", "delete"}:
                continue
            if operation.get("operationId") == "importLibrary":
                for parameter in operation.get("parameters", []):
                    if parameter["name"] == "Idempotency-Key":
                        parameter["required"] = True
                        parameter["schema"] = {"type": "string", "minLength": 8, "maxLength": 128}
                        parameter["description"] = "每次逻辑上传生成一个键，重试时复用 / One key per logical upload; reuse on retries"
            request_body = operation.get("requestBody", {})
            for media in request_body.get("content", {}).values():
                if media.get("schema", {}).get("format") == "binary":
                    continue
                if "examples" not in media:
                    custom = REQUEST_EXAMPLES.get((path, method))
                    media["examples"] = custom or {
                        "default": {
                            "summary": "请求示例 / Request example",
                            "value": _example_for_schema(media.get("schema", {}), schemas),
                        }
                    }
            for status, response in operation.get("responses", {}).items():
                if not str(status).startswith("2"):
                    continue
                for content_type, media in response.get("content", {}).items():
                    if content_type in {"text/event-stream", "application/octet-stream", "text/html", "application/zip"} or content_type.startswith(("audio/", "video/", "image/")):
                        continue
                    response_schema = media.get("schema", {})
                    ref_name = response_schema.get("$ref", "").rsplit("/", 1)[-1]
                    if "example" not in media and "examples" not in media:
                        if ref_name == 'OptimizationStatus' and method == 'post':
                            key = ('_auxiliary_paused' if path.endswith('/summaries/pause') else
                                   '_auxiliary_queued' if path.endswith('/summaries/retry') else
                                   '_paused' if path.endswith('/pause') else '_queued')
                            media['example'] = deepcopy(optimization_examples[key])
                        elif ref_name in {"JobResponse", "EventJobResponse"}:
                            media["examples"] = JOB_EXAMPLES
                        elif ref_name == "JobResultResponse":
                            media["examples"] = RESULT_EXAMPLES
                        else:
                            media["example"] = _example_for_schema(response_schema, schemas)
    return schema


API_DESCRIPTION += r"""
## 上下文配置示例 / Context configuration example

上下文预算包含输入与输出，最低16K；不设置或证明服务端窗口，修改后需重新验证。/ The client budget includes input and output (minimum 16K); it neither sets nor proves server context allocation. Reverify after editing.

```python
import os
import json
import httpx

base = os.environ['AUDIO_INTEL_BASE_URL'].rstrip('/')
api_key = os.getenv('AUDIO_INTEL_API_KEY', '')
headers = {'Authorization': 'Bearer ' + api_key} if api_key else {}
settings = '/api/v1/settings/transcript-optimization'
connection = {'base_url': os.environ['OPTIMIZATION_BASE_URL'],
              'extra_body': json.loads(os.getenv('OPTIMIZATION_EXTRA_BODY', '{}')),
              'model': os.environ['OPTIMIZATION_MODEL'], 'use_proxy': False,
              'context_length': 16384}
# Omission retains a same-endpoint saved key; an explicit empty value clears it.
if 'OPTIMIZATION_API_KEY' in os.environ:
    connection['api_key'] = os.environ['OPTIMIZATION_API_KEY']
with httpx.Client(base_url=base, headers=headers, timeout=360) as client:
    response = client.post(settings + '/verify', json=connection)
    response.raise_for_status()
    verified = response.json()
    response = client.put(settings, json={**connection, 'enabled': True,
                          'verification_token': verified['verification_token']})
    response.raise_for_status()
    print(response.json())
```

主流程的预检、正文生成或正文复核发现窗口／容量故障时暂停并保留检查点；v2小结阶段可改用受长度限制的原文要点。恢复沿用原窗口。 / Main-workflow preflight, prose generation and prose review pause on context/capacity failures and preserve checkpoints. V2 insight generation can instead use bounded excerpts. Resumed runs retain their original window.

## 分组小结与画面标题 / Group summaries and scene titles

本节适用于兼容的历史稿。 / This section applies to compatible historical drafts.

正文策略 v7、小结策略 v2 与 SQLite v22 是独立版本。新建／重新优化先完成正文及复核，再生成小结与标题及必要的自动兜底，最后发布。旧 v1 小结保持原策略；用户暂停或服务重启后需显式继续。

V2 gives each insight/reduction node at most three model requests and 60 seconds including transport retries: generate, repair explicit abnormalities, then extract literal keywords. Accepted source-matched, length-compliant keywords finish the item. Only if no usable keywords remain does local extraction select a bounded clause/phrase; a short group may fit in full. Long-scene fallback may select from saved reduction notes. Chinese summary/title limits remain 50/20 characters; word-separated languages use 30/10 words, and mixed scripts use proportional budgets.

`ready` 包括有用的关键词与原文要点，页面与 HTML/Word 分别标记。`generation_method` 为 model/model_repair/model_keywords/source_excerpt；它属于小结，区别于正文的同名字段。`attempt_count` 包括已结束的连接失败尝试，不计程序摘取；长画面累计各节点，可能大于3。目录、介绍、引用、操作过程仍是有效输入，仅纯空内容／问候等可跳过。

Counts are separate for group and scene: `processed = ready + skipped + failed`; `fallback_ready = keyword_ready + extractive_ready` is already included in ready. V2's four known method counters sum to ready; legacy unknown methods cannot be inferred. Delivery rate is `ready/(total-skipped)`, not applicable for a zero denominator, and is distinct from factual accuracy. Global job lists/SSE remain metadata-only.

使用 `GET /api/v1/jobs/{job_id}/transcript-optimization/summaries?run_id=...` 轻量读取小结，支持 ETag；无需为普通模型异常反复补试。以下示例只查询和统计，密钥为可选环境变量。

```python
import os
import httpx

base_url = os.getenv("AUDIO_INTEL_BASE_URL", "http://127.0.0.1:20810")
job_id = os.environ["JOB_ID"]
run_id = os.environ["OPTIMIZATION_ID"]
api_key = os.getenv("AUDIO_INTEL_API_KEY")
headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
with httpx.Client(base_url=base_url, headers=headers, timeout=30) as client:
    response = client.get(f"/api/v1/jobs/{job_id}/transcript-optimization/summaries", params={"run_id": run_id})
    response.raise_for_status()
    insights = response.json()
    for kind, counts in insights["summary_status"]["counts"].items():
        eligible = counts["total"] - counts["skipped"]
        rate = counts["ready"] / eligible if eligible else None
        print(kind, rate, counts.get("fallback_ready", 0))
    for group in insights["groups"].values():
        print(group["state"], group.get("generation_method"), group["sentences"])
```

`POST .../summaries/retry` 仅用于已发布稿的暂停／遗留缺项，保留成功项及正文；携带 `{run_id}` 和 `Idempotency-Key`，首次入队202、重放或无工作200、冲突或无小结的旧稿409、队列／磁盘限制429。`POST .../summaries/pause` 暂停已发布稿的辅助工作；未发布稿仍用整个工作流的 pause/resume。恢复沿用原连接、模型 ID、参数、预算和来源快照；凭据通过引用读取，不进行远端模型摘要校验。

English: Explicit summary retry preserves prose and ready items using the original connection/model/context/source snapshots. It requires Idempotency-Key and returns 202 queued, 200 replay/no work, 409 conflict/legacy, or 429 admission/disk limits. Pause auxiliary work separately only for a published draft; unpublished work uses workflow pause/resume. No model switching or autonomous restart is implied.

## 优化与入库示例 / Optimization and enrollment examples

先在系统状态配置、验证并启用 Chat Completions。以下脚本创建优化、等待整体发布并导出 TXT；环境变量 `JOB_ID` 指向已完成的普通音视频任务。保存 `OPTIMIZATION_KEY` 并在同一次提交重试时复用，429 按 Retry-After 稍后重试；故障或暂停不会无限轮询。Bearer 密钥仅从环境变量读取。

Configure and enable a verified Chat Completions model first. Supply a completed audio/video job ID and retain the same optimization key for submission retries. The example waits for publication before exporting; paused/failed work requires explicit action.

```python
import os
import time
from pathlib import Path
import httpx

base_url = os.getenv("AUDIO_INTEL_BASE_URL", "http://127.0.0.1:20810")
job_id = os.environ["JOB_ID"]
key = os.environ["OPTIMIZATION_KEY"]  # Reuse this key for the same request.
api_key = os.getenv("AUDIO_INTEL_API_KEY")
headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
root = f"/api/v1/jobs/{job_id}/transcript-optimization"
with httpx.Client(base_url=base_url, headers=headers, timeout=120) as client:
    response = client.post(root + "/estimate", json={"rewrite_mode": "rewrite"})
    response.raise_for_status()
    estimate = response.json()
    submission = {"rewrite_mode": "rewrite", "estimate_fingerprint": estimate["fingerprint"]}
    # Omit max_llm_calls to use the recommendation, or choose a limit for this run.
    if (override := os.getenv("OPTIMIZATION_CALL_LIMIT")) is not None:
        limit = int(override)
        if limit < estimate["minimum_limit"]:
            raise SystemExit(f"Review suggested limit {estimate['recommended_limit']} and set OPTIMIZATION_CALL_LIMIT")
        submission["max_llm_calls"] = limit
    response = client.post(root, headers={"Idempotency-Key": key}, json=submission)
    response.raise_for_status()
    status = response.json()
    run = status["candidate"] or status["published"]
    run_id = run["id"]
    deadline = time.monotonic() + 7200
    while not (status["published"] and status["published"]["id"] == run_id):
        candidate = status["candidate"]
        if not candidate or candidate["id"] != run_id or candidate["state"] in {"paused", "failed", "deleting"}:
            raise RuntimeError("Optimization requires attention; inspect status before resuming")
        if time.monotonic() >= deadline:
            raise TimeoutError("Client wait ended; server work continues")
        time.sleep(2)
        response = client.get(root)
        response.raise_for_status()
        status = response.json()
    response = client.get(root + "/result", params={"run_id": run_id})
    response.raise_for_status()
    assert response.json()["complete"]
    response = client.get(root + "/usage", params={"run_id": run_id})
    response.raise_for_status()
    print(response.json())
    response = client.post(f"/api/v1/jobs/{job_id}/transcript-export",
                           json={"format": "txt", "text_version": "optimized",
                                 "optimization_id": run_id, "redact": True})
    response.raise_for_status()
    Path("optimized.txt").write_bytes(response.content)
```

暂停／继续使用 `POST .../pause` 或 `.../resume`，正文 `{"run_id":"已接受的运行 ID","phase":"workflow"}`；恢复保留原档位。优化稿支持 HTML/DOCX/TXT，对照支持 HTML/DOCX；新候选未完成返回 409。增强音入库示例：

```python
import os
import httpx

base_url = os.getenv("AUDIO_INTEL_BASE_URL", "http://127.0.0.1:20810")
api_key = os.getenv("AUDIO_INTEL_API_KEY")
headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
with httpx.Client(base_url=base_url, headers=headers, timeout=120) as client:
    response = client.post(
        f"/api/v1/voiceprints/people/{os.environ['PERSON_ID']}/samples/from-asr",
        json={"job_id": os.environ["JOB_ID"], "segment_ids": [0, 2], "audio_track": "enhanced"},
    )
    response.raise_for_status()
    print(response.json())
```

段落 ID 必须替换为任务中同一说话人且未入库的原始段落 ID；增强音缺失 404，不自动回退，重复来源 409，非法音轨 422。省略 audio_track 使用原音。此同步入库接口不要求 Idempotency-Key。

Use actual original segment IDs belonging to one speaker. Missing enhanced audio returns 404 without fallback, duplicates 409, and invalid tracks 422. Omitting audio_track selects original. This synchronous enrollment endpoint does not require an Idempotency-Key.
"""

API_DESCRIPTION += """

## 转写导读 / Transcript guide

在「系统 → 外接模型」启用已验证的连接后，使用 `/api/v1/jobs/{job_id}/transcript-guide` 为完成的转写提炼章节和小节。仅发送原稿文字及定位标记。`POST /estimate` 本地预估次数；`GET /activity` 返回阶段、用量及运行 ID。原生提交可指定 `guide_after_transcription`，音频使用 JSON 字符串，视频使用 JSON 对象。同传旧预约字段返回 422。

Enable a verified connection in System → External models. Generate a guide for a completed transcript with `POST /api/v1/jobs/{job_id}/transcript-guide`, or pass `guide_after_transcription` as a JSON string in audio multipart or an object in video JSON. Optional fields select `profile_id`, `expected_service` (`base_url` and `model`) and the total `max_llm_calls`.

Use `POST /estimate` for local `estimated` and `recommended` counts and `GET /activity` for the run ID, phase, charged calls and nullable provider token totals. Generation and `POST /resume` require `Idempotency-Key` and return 202 on acceptance and 200 on replay. An exhausted run needs a higher total `max_llm_calls` on resume. An eligible failed run can resume with its existing limit and checkpoints. To retry a published source excerpt, also send `section` with `guide_id`, `anchor` and `level` (1 or 2). A failed replacement preserves the published guide.

导出 HTML 或 Word 时同时传入当前 `guide_id` 和 `guide_view`。`full` 包含原稿与可导出画面，`overview` 仅含标题和小结。过时 ID 返回 409。

For chronological HTML or Word exports, pass the current `guide_id` and `guide_view=full|overview` together. A stale ID returns 409. Model connections and synthetic image/video modality checks are under `/api/v1/settings/external-models`. Online and offline audiobook HTML for document TTS embed retained EPUB and PDF illustrations in reading order.

## 兼容接口的章节对照稿 / Legacy chapter manuscript API

旧表达优化 API 按时间章节生成对照稿，三档共用章界，章标题与可选议题随正文生成。结果存疑时，相关时间范围保留原话。

Legacy API clients creating optimization runs use chronological chapters. Published results include `reading_plan_version=3` and `chapters[]`, with paragraph and scene IDs referring to the same result. Optional `topics[].chapters` holds chapter start anchors. The same chapters appear in HTML and Word comparisons. Published legacy drafts retain their saved formats.

## 模型配置与调用预算 / Model profiles and LLM call budget

在 `/api/v1/settings/transcript-optimization` 下，`GET /profiles` 返回配置和默认 ID，`PUT /profiles/{profile_id}/default` 设置已验证的默认项，`DELETE /profiles/{profile_id}` 归档非默认项。发现、验证和保存支持查询参数 `profile_id`，新建用 `new`，保存可传 `name`。预估、创建和音视频预约支持可选的 `profile_id`。省略时选择默认项，继续时使用原快照。

`POST .../estimate` 不调用模型。章节稿返回计划调用数 `estimated_calls`、按原文长度计算的 `hard_limit` 和实际生效的 `max_llm_calls`。失败、自动重试和继续共用本稿额度。预算不足返回 409 和新的预估，准入不足返回 429。通过 `GET .../usage?run_id=...` 查询用量。

List, select and archive saved profiles through the settings routes above. Estimate, create and upload follow-ups accept an optional `profile_id`. A resume uses the saved profile. Preflight is local and reports `estimated_calls` and a source-length `hard_limit`. An explicit `max_llm_calls` can lower the effective limit. Failed calls, retries and continuation share the run allowance. Context includes input, output and safety room, with a default output cap of 4096 tokens. The UI uses K tokens (1K = 1024).

```python
import os
import httpx

api_key = os.environ.get("AUDIO_INTEL_API_KEY", "")
headers = {"Authorization": "Bearer " + api_key} if api_key else {}
job_id = os.environ["JOB_ID"]
profile_id = os.environ.get("OPTIMIZATION_PROFILE_ID")
options = {"profile_id": profile_id} if profile_id else {}
with httpx.Client(base_url=os.environ["AUDIO_INTEL_BASE_URL"], headers=headers) as client:
    response = client.post(f"/api/v1/jobs/{job_id}/transcript-optimization/estimate",
                           json=options)
    estimate = response.raise_for_status().json()
    print(estimate["estimated_calls"], estimate["hard_limit"], estimate["max_llm_calls"])
```

"""


API_DESCRIPTION += """

## 全片议题 / Recording topics

章节稿使用 `analyze_topics:true` 随正文生成可选议题，发布结果的 `topics[].chapters` 指向章节锚点。以下为历史 v2 契约，在正文前识别议题并冻结讲述片段。`GET .../result` 增加 `reading_plan_version`、`reading_blocks`，段落带 `reading_block_id`、`reading_topic_id`、`occurrence_id`；`GET .../summaries` 的 `blocks` 返回片段标题。画面仍是父任务中的关联资料，不增加视觉模型调用。

GET `.../transcript-optimization/topics?run_id=...&include_outline=true&outline_version=2` 返回来源偏移、时间精度、片段/段落ID与关联画面编号；`groups` 保留每次议题出现的位置，`merged_groups` 是显式合并投影。省略 `outline_version` 保持v1；ETag包含该选项。未发布内容不公开。

HTML/Word的 `organization:topic` 要求同任务已发布的 `optimization_id`，支持原文、优化稿、对照稿。新界面显式传 `merge_repeated_topics:false` 保持讲述顺序，`true` 把后续重复内容并至首次出现的位置；省略该字段保留旧导出组织方式。读取、切换、定位及导出均不调用模型。

新阅读计划拒绝狭义 `/topics` 写入、预估、暂停、继续并返回409。需要更改议题时，对整个表达优化流程预估，再提交 `regenerate:true, analyze_topics:true`；旧成功稿保留到新稿发布。兼容的旧阅读计划仍支持 `/topics/estimate`、`/topics`、`/topics/pause`、`/topics/resume`；创建与继续要求Idempotency-Key，保留202/200/409/429语义和原预算。`summary_method:source_excerpt` 标记原文小结。`title_method:source_excerpt` 独立标记摘自所属原文的议题标题，历史记录保留原有字段。`usage.token_usage`缺失表示未知，字节数不是tokens。

Current chapter manuscripts link optional topics to chapter anchors in the published result. In historical v2 workflows, topic discovery precedes freezing source-offset reading blocks and generating prose. Opt into outline_version=2 for chronological occurrences plus an explicit merged_groups projection; omitted versions remain v1. Result paragraphs carry stable reading block/topic/occurrence IDs; summaries.blocks contains their titles. HTML/Word accept merge_repeated_topics=false for source order or true to consolidate recurrences; omission preserves legacy organization. Images remain associated resources. Narrow topic operations return409 for source-bound plans: explicitly estimate and regenerate the complete draft. Previous successful drafts remain readable until publication. Compatible legacy workflows retain their auxiliary topic endpoints and idempotent submission contracts. Topic titles drawn verbatim from their assigned sources carry `title_method:source_excerpt`, independently of `summary_method`. Historical catalogues retain their original fields. Reads and exports make no model calls; unknown provider token counts remain null.

Executable example: `python3 scripts/optimize_transcript.py --url http://localhost:20815 --job JOB_ID --analyze-topics`
"""

# Topic outline and export organization are also documented by the typed operation schemas.


API_DESCRIPTION += """
### 声纹样本裁剪 / Trim voiceprint samples

`POST /api/v1/voiceprints/people/{person_id}/samples/{sample_id}/trim` 使用 `Idempotency-Key` 和最新的 `audio_revision`。
`copy` 另存，`replace` 永久替换。跨词或没有时间戳时传入核对过的 `transcript`。
单条和文档合成可传 `voiceprint_audio_revision`，版本冲突时刷新选区。

Send start_seconds and end_seconds with the current audio_revision and a unique Idempotency-Key.
Copy returns 201. Replacement and replay return 200. Supply verified text for unaligned cuts.
Refresh on revision conflicts (409). Single and document voiceprint jobs accept optional voiceprint_audio_revision.
"""
