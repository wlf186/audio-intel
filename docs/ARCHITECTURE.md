# Architecture and Capabilities

This document describes the runtime boundaries and behavioral contracts behind the compact overview in the README. The generated `/openapi.json` remains authoritative for HTTP schemas, and `audio_intel/model_manifest.json` is the only source of model identity and revision.

## Runtime boundaries

`service.sh` (Linux) and `service.cmd` (native Windows) are the supported lifecycle entrypoints. They load the project-root `.env` before resolving directories and TLS, then pass the effective environment to the API and workers. Exported variables take precedence over file values; missing settings use their existing defaults. Only `.env` is automatic, while `.env.local-deploy` is an explicitly selected maintenance snapshot. `AUDIO_INTEL_LOAD_ENV=0` skips the file. Loading does not modify the caller's shell or configure independent API clients, and direct Python module invocations do not load `.env`. See the [configuration rules](INSTALL.md#4-代理与配置).

The project deliberately uses four Python environments:

| Boundary | Responsibility |
| --- | --- |
| `api` | FastAPI gateway, React assets, SQLite queues, admission, SSE, capabilities, and cleanup |
| `asr` | VAD, CPU speech enhancement, speaker diarization, Qwen3-ASR, and ASR worker execution |
| `tts` | Qwen3-TTS preset, clone, and VoiceDesign execution |
| `aligner` | Internal forced alignment for automatic and manual TTS reference ranges |

Qwen ASR and Qwen TTS require incompatible Transformers versions and must never be installed into the same environment. The aligner is an internal TTS dependency, not a public worker or service target; `setup tts` owns both TTS environments.

The recommended `full` deployment installs CUDA-capable inference environments that can run either CPU or GPU work. The opt-in `cpu` deployment installs CPU-only Torch environments without CUDA, NVIDIA, or Triton packages. The selected profile is persisted in `.runtime/deployment-profile`; setup chooses matching hashed locks, and service startup rejects mixed or mismatched ASR, TTS, and aligner environments. Profile changes require a stopped service, no nonterminal jobs, and `setup all --profile full|cpu`.

The API is the only HTTP process. ASR and TTS each have a persistent FIFO queue and one supervisor. A supervisor owns one reusable same-kind executor at a time.

```text
FastAPI + Web UI
    │
    ├── SQLite WAL ASR queue ── ASR supervisor ── ASR executor ── stage children
    │
    └── SQLite WAL TTS queue ── TTS supervisor ── TTS executor ── optional aligner
```

## Queue and executor lifecycle

- Jobs and queue sequence numbers are durable in SQLite; admission reservations are process-local. Retrying a failed or cancelled job reserves capacity just like a new submission; its state is rechecked inside the SQLite write transaction before it moves to the queue tail.
- The supported service topology uses one API process. Multiple API workers would require shared durable admission coordination.
- Each supervisor processes its queue in FIFO order and survives individual executor recycling.
- A used executor can stay warm after its queue drains. A new same-kind job cancels the idle timer and reuses it.
- After the configured idle window, the supervisor waits for the complete executor process tree to exit before starting a clean replacement.
- `AUDIO_INTEL_EXECUTOR_IDLE_SECONDS` defaults to 60; `0` recycles immediately after the queue drains.

Cancellation first offers a short cooperative exit window. If required, the worker terminates the current task process and all descendants. The job becomes terminally cancelled only after the process tree has exited, GPU/file locks are released, and task temporary files are cleaned. The next queued job proceeds without restarting the supervisor.

## ASR pipeline

```text
audio input
  → FSMN-VAD on CPU
  → optional GTCRN denoising + quiet-speech gain on CPU
  → union of original and enhanced VAD regions
  ├─ original audio → CAM++ speaker embeddings and clustering on CPU
  └─ enhanced audio when applied, otherwise original
       → Qwen3-ASR 0.6B or 1.7B on CPU/GPU
       → ForcedAligner on the ASR device when supported
  → speaker turns + JSON/SRT/VTT/TXT
```

### Speech enhancement

The browser and recommended API use one `audio_enhancement=auto|off` control.
Policy 6 retains compatible independent `speech_enhancement` and `background_denoise`
booleans, both on by default. It executes denoising before continuous gain and
recovers each operation independently. Gain-only skips model loading. Results
record both outcomes; aggregate `applied` can include a `partial_fallback`.
Submission snapshots include effective controls, numeric strengths, policy and manifest-selected
backend; policy-6 ETA cohorts distinguish strengths while historical cohorts retain their keys. Historical requests without
these controls retain the legacy path and fingerprints. The original audio still
supplies speaker clustering and voiceprints. Browser preferences migrate to v7 with server-default strengths; v6 master values survive, and v5 migrates by combining either enabled control into `auto` while preserving both-off as
`off`, storage lifetime and paused-upload snapshots. There is no database migration.

The validated default remains GTCRN 50%. A pinned CPU FP32 UL-UNAS candidate
has an independent optional manifest role and uses existing Torch/NumPy. Both
UL-UNAS mix candidates failed public CER validation and are experimental; the
administrator backend override does not modify persisted requests. Both denoisers
are optional for base ASR readiness, with exact revision/checksum availability
reported separately. No runtime network download or user model path is accepted.


New audio, video and compatible transcription submissions default to
`audio_enhancement=auto`; `off` preserves the former recognition input. The pinned
GTCRN-DNS3 checkpoint runs in a separate CPU FP32 stage child within the existing
ASR process tree, using bounded blocks and context. It uses the ASR environment,
with no additional worker or package. Each operation reports its outcome:
unavailable denoising does not block gain. Partial success produces an enhanced
track with `applied` / `partial_fallback`; only no usable enhanced output falls
back to original audio. Inspect both operation statuses.

Default automatic processing retains 50% original signal and smooths upward gain for quiet
speech. Clean, audible blocks bypass processing. The VAD union uses existing chunk
rules; original audio supplies CAM++ and voiceprints. Sample count, video time
origin and ASR model/precision are preserved. Clone-reference analysis and
voiceprint imports are excluded.

Current policy 6 retains the continuous gain introduced by historical policy 4,
separating GTCRN mix (default 0.5, configurable 0–1) from file-wide dB gain
(default multiplier 1, configurable 0–2). Zero skips the operation; master off disables both.
The gain multiplier precedes fixed peak/slope limits. Default signal output is unchanged.
Historical policies ≤5 keep their snapshots; adding strengths to their idempotency keys
conflicts. Per-operation results add optional strength; global summaries do not.
Six-second centred speech RMS estimates, a soft activation knee and peak-safe
forward/backward limits bound gain changes to 3 dB/s. Short gaps hold estimates;
long gaps release gently to unity. Compact 20 ms statistics and tiled quantiles
avoid full-waveform or full-spectrogram buffering. The two WAV passes preflight
temporary space and clean all intermediates on success, failure or cancellation.
Policy 3 removed policy 2's pause gate but retained per-second gain decisions.
The second VAD union for ASR remains. A second-VAD failure
retains base enhancement and original speech regions. Adjacent processed blocks
crossfade over 50 ms. The final
waveform is generated after all signal changes. Optional policy/attenuation
diagnostics report zero pause attenuation and `disabled_for_naturalness`; historical
policy-2/3 results stay readable. Global summaries and SSE stay unchanged.

Applied results declare a separate authenticated `enhanced.wav` and waveform.
Original playback remains the default; track switching preserves position and play
state. Entirely bypassed tasks retain no additional WAV. Historical requests
without the field remain off on replay/retry; existing media/results are not
rewritten. See the [enhancement contract](ASR_ENHANCEMENT.md).

### Languages and timestamps

The public explicit-language list is `Auto` plus Chinese, English, Cantonese, French, German, Italian, Japanese, Korean, Portuguese, Russian, and Spanish. These eleven explicit languages support forced word/character alignment.

`Auto` can detect another Qwen-supported language. The task still succeeds, but returns sentence/segment timestamps without fabricated word alignment. Explicit unsupported language input returns `422`.

ASR merges VAD speech regions into roughly 20–60 second chunks. When word timestamps are available, large chunks are split into continuous speaker turns. Multi-speaker tasks may align internally even when the caller requests sentence-level output, then hide the word detail in the public result.

### Diarization and voiceprints

V1 is the production baseline. Set `AUDIO_INTEL_SPEAKER_VERIFICATION_V2=0` and `AUDIO_INTEL_SPEAKER_PIPELINE=legacy` together. For voiceprint-enabled jobs verify `voiceprint_library.version=1` with no meeting pipeline. The registry resolves meeting assets separately from verification, so leaving a meeting selector active can still require those assets. The standard V1 path needs neither the meeting runtime nor the two meeting checkpoints.

V2, R10, R11 and R15 are retained for research. A historical meeting result may identify only some segments of a cluster. Resolve a segment match by its person ID and otherwise use the speaker ID. Never propagate one local label across an entire cluster. See the [decision and evaluation record](SPEAKER_FINAL.md).

Short audio bypasses the upstream low-window single-speaker fallback. A known speaker count uses KMeans; automatic count uses conservative short-audio cosine clustering and an additional whole-segment review for weak candidate splits. CAM++ operates in single-active-speaker mode, so true overlapping speech is still assigned to one speaker.

The voiceprint library runs after diarization. By default each speaker independently selects its best person match above the fixed cosine threshold, allowing multiple clusters to match one person. Result assembly then merges named speakers by normalized name plus note, keeping the first ID in the speaker list and remapping segment and word speaker references. Clustering, segment boundaries, text and timestamps are preserved. Different notes and unnamed default speakers stay separate. Names and notes are task snapshots: later library edits do not rewrite them.

ASR selects supported nonempty chunks for alignment individually. Empty leading detections cannot disable subsequent alignment. Mixed unsupported text keeps public segment precision while supported chunks may still split at word boundaries.

The experimental `AUDIO_INTEL_SPEAKER_VERIFICATION_V2=1` policy reviews diffuse long-recording clusters with separate time folds. The subsequent open-set check uses up to 12 disjoint clips per speaker, requiring agreement on the original and existing enhanced track when available. A failed or inconclusive review leaves anonymous speakers. Similarities are uncalibrated. SQLite v33 stores one derived analysis per sample (about 1.2 KiB plus SQLite overhead), keyed by CAM++ revision, policy and audio revision. Unchanged analyses skip writes. Trimming clears the cache. The quality hint includes comparison with the most recently selected cohort and should be checked by listening. No per-window embeddings or additional WAV files are persisted. The TTS sample and library archive remain unchanged.

Run `scripts/benchmark_diarization.py synthesize` in the TTS environment, then `evaluate` and `verify` in ASR with the same output directory. Verification uses separate utterances, leave-one-person-out controls and synthetic noise. Three synthetic voices are smoke coverage only. Before default rollout require independent session-disjoint labeled recordings with ≥98% correct among named speakers, ≤1% false acceptance for unknown speakers and ≤5 percentage points of clean recall loss against the previous pipeline.
For private identity tests, use `verify --recordings DIR` with `enroll/<speaker>/<session>.wav` and `probe/<speaker>/<session>.wav`. Use disjoint recording sessions, mono 16 kHz solo excerpts (≥3 seconds for enrollment, ≥6 seconds for probes), and include both enrolled and unknown speaker IDs in probes. Output contains aggregate decision metrics. This isolates verification from diarization and enhancement. Keep calibration and final test directories separate and private.

The ASR and video group picker previews the active version using existing library data. Search includes out-of-scope people and never changes the selection. A ready sample without a current vector or known exclusion remains pending. The preview can change as imports complete or samples change. Job details retain the submitted groups and person IDs. The worker checks only those IDs and records the actual coverage in the result once, without a second library scan or a separate file. The counters cover every selected person still available at processing time. Missing IDs are separate. Empty counts people with no samples. Duration, speech, embedding and unavailable count excluded samples. Only the first 100 exclusions include labels. These labels stay out of transcript exports, job summaries and events. Historical jobs can lack coverage. The UI never reconstructs historical decisions from the current library.

Run the following in the ASR environment with the same private directory layout to compare short enrollment strategies.

```sh
.runtime/asr/bin/python scripts/benchmark_short_voiceprints.py --recordings /private/evaluation --calibration /private/calibration
```

Keep the same speaker and session identifiers across partitions so the optional calibration check can detect overlap. Use distinct session filenames across enrollment and probes and include unknown speakers. The script rejects identical files within a corpus. Supply two enrollment sessions per identity and at least 30 seconds per file for the full matrix. Use 12 seconds or more for probes. The benchmark takes real contiguous 1, 1.5, 2, 3, 4, 6, 10 and 15 second excerpts, with single references, two non-overlapping references from one recording, or two recordings. It skips incomplete enrollment sets and undersized probe files. A 1.5 second query tests rejection, a 6 second query provides two clips, and four clips test repeated evidence. Only the original track is evaluated. Background conditions are clean, matched or different noise spectra, simulated distant speech with reflections, and additive noise. To include music, supply an authorized local mono 16 kHz background WAV of at least 12 seconds via `--music PATH`.

Baseline uses the v2 minimum. The experimental quality policy checks activity, clipping, noise floor and similarity between disjoint halves of short references. Auxiliary use additionally requires three or more agreeing probe clips with a minimum score and runner-up margin on every clip. These experimental policies run only in the benchmark. JSON on stdout reports precision, known-speaker recall, unknown false acceptance and rejection by condition. Undefined rates are null. Repeated transformations of the same voices are correlated. Use independent labeled recordings for rollout decisions.

Completed ASR results support explicit task-local name/note editing. The browser can copy an existing library person's name and note into editable fields, reusing the authenticated library resource and its loading/error states. Selection is dialog-local; only the current name/note inputs are submitted as a task snapshot. Names are trimmed and retained in full. An omitted note preserves the snapshot, while null or blank clears it; notes follow the library's 20-character normalized limit. Manual saves merge all duplicate named identities within that task and update every segment of the merged person. Exports are staged before replacement and SQLite commit, with file and database rollback on save failure; saves are serialized per job in the single API process and hold a lease against task deletion. Historical results remain readable without new fields and are normalized only on explicit save. Existing voiceprint samples retain their original source-speaker snapshots; enrollment uniqueness continues to use job plus segment ID.

### Hotwords

Custom scenario lists and the two system-generated voiceprint-name lists are selected per normal ASR task. They are converted into a Qwen vocabulary context and stored as an immutable request snapshot. Hotwords never apply to clone-reference analysis or voiceprint sample imports.

ASR result waveforms retain ceil-width legacy bins and four-decimal peaks. Reduction reads at most 65,536 samples per block; temporary memory does not scale with recording length. The separately versioned waveform sidecar uses its existing uniform-bin contract. Recoverable preview errors yield an empty optional waveform, preserving exports.

Executor crash diagnostics sample only executor RSS at the existing heartbeat, reset for each dispatch, and remain outside worker details/job revisions/SSE. Unexpected exits record platform status and best-effort cgroup-v2 OOM counter changes in bounded per-attempt local files. OOM attribution remains tentative. Diagnostic failures never change queue recovery or cancellation ordering.

## TTS pipeline

| Model group | Preset / CustomVoice | Clone / Base | VoiceDesign |
| --- | --- | --- | --- |
| Qwen3-TTS 0.6B | Supported; no natural-language instruction | Supported; no instruction | Not available |
| Qwen3-TTS 1.7B | Supported; optional `instruct` | Supported; no instruction | Supported; `instruct` required |

Preset voices load the selected CustomVoice checkpoint. Voice cloning uses the Base ICL path with `x_vector_only_mode=False` and requires clean reference audio plus accurate reference text. Automatic selection uses at most the first 15 seconds on complete word boundaries. Library voiceprint samples may instead specify a 3–30 second interval anywhere in the original recording. Audio and transcript are cropped together from immutable submission snapshots; absent or invalid alignment is recomputed once in the separate offline aligner, then fails explicitly if still invalid. Manual ranges require at least 3 seconds after inward word-boundary alignment; automatic short references retain their existing behavior. The original library audio and alignment are not rewritten.

On CPU and GPU, both Base models use `tts.clone.create_prompt` to reduce the chance that the final sound of the reference carries into the start of a generated chunk. The helper preserves the original speaker embedding and reference codes. It encodes a copy of the selected audio with 160 ms of trailing silence in memory and appends only the last two codec frames to the original codes. Generation and decoding share this extended reference so the model sees the boundary when predicting the first sound. The decoder removes the entire reference prefix, including the two frames. This leaves configured pauses unchanged and avoids trimming speech or filtering interjections. The new conditioning can change pacing and duration.

VoiceDesign is native to the 1.7B checkpoint and accepts a natural-language description of voice, pace, pitch, prosody, and emotion. The project does not expose separate numeric speed/pitch controls or public sampling controls because the pinned upstream public interfaces do not support those contracts consistently.

The output language defaults to `Auto` and supports Chinese, English, Japanese, Korean, German, French, Russian, Portuguese, Spanish, and Italian. Prefer the preset speaker's native language reported by `GET /api/v1/capabilities` when possible.

A CPU TTS executor can retain one checkpoint during its warm window. Switching checkpoints or moving to GPU clears the old CPU checkpoint first. GPU checkpoints are released after each task.

Ordered sequence jobs reuse one loaded checkpoint across all items, preserve item and chunk order, and emit one WAV artifact per input item. They deliberately require a single model, device, language, and voice mode so execution and retry semantics stay deterministic; per-item preset speakers/instructions or voiceprint samples remain supported. The capability contract is additive under `tts.sequence_jobs`, allowing older clients to continue submitting single-item jobs.

A sequence occupies one position in the existing TTS queue. Submission copies each distinct voiceprint reference into the job input and snapshots its transcript and metadata; subsequent library edits do not change that accepted request. Synthesis progress counts text chunks across the sequence, not completed item downloads. Results become available only after the whole job succeeds. Retrying a failed or cancelled sequence requeues its complete persisted request and regenerates all items; there is no per-item resume.

Run `scripts/benchmark_tts_sequence.py` against a real service to compare the same ordered script as sequential single-item jobs and one sequence job. It performs a warm-up, alternates execution order across two repetitions, validates every WAV, reports median timings and the provider's actual generation batch size, and exits nonzero unless the sequence path is at least 15% faster. Pass `--items-json` with a JSON list of `{id,text,speaker}` objects for a representative script; benchmark jobs are purged by default.

## Devices and GPU coordination

ASR and TTS default to GPU at submission time in the recommended full deployment and default to CPU in the CPU-only deployment. Every full-deployment path can explicitly select CPU:

- CPU uses FP32.
- GPU uses BF16 without quantization.
- ASR VAD, GTCRN enhancement and CAM++ always remain on CPU; the main ASR model and ForcedAligner follow the selected device.

GPU qualification is model-scoped and based on total memory reported by `nvidia-smi`, with a 256 MiB tolerance for nominal hardware/driver reserve:

| Model size | Admission threshold |
| --- | --- |
| 0.6B | 3840 MiB total VRAM |
| 1.7B | 7936 MiB total VRAM |

Admission does not guarantee current free memory. External GPU processes can still produce a runtime OOM. Explicit API GPU requests that fail capability checks return `503`; they never silently fall back to CPU. A CPU-only deployment reports `gpu_runtime_installed=false`, removes GPU from every model-scoped capability, and returns `503 gpu_runtime_not_installed` for an explicit GPU request before accepting a job or upload. Physical GPU telemetry may still be visible under `/api/v1/system` and does not imply that a GPU inference runtime is installed.

ASR and TTS share a project-local GPU file lock, so only one service task loads a large GPU model at a time. The lock coordinates this project only and cannot prevent external CUDA use.

## Single-task acceleration

`accelerate_single_task` is supported by native and OpenAI-compatible ASR/TTS submissions and defaults to `true`. It changes only internal batch sizing:

- GPU hardware tiers target batches `2/4/6/8/12/16` for `<8/8/12/16/24/32+ GB`.
- CPU tiers target `2/4/6/8` when physical cores and available memory meet the paired thresholds.
- 1.7B ASR and TTS models apply a two-step model penalty to the hardware target.
- Disabling acceleration fixes all stages at batch 1.
- OOM retry follows `16 → 12 → 8 → 6 → 4 → 2 → 1` within the same task.

Acceleration does not change model identity, precision, ASR chunking, diarization semantics, or the TTS decoder's sequential block order. Task results record the model-adjusted targets, effective stage batches, hardware diagnostics, penalty steps, and OOM fallback count.

Batch OOM recovery only reduces the effective batch within the same task. For ordinary ASR, single-item TTS and ordered sequences, a model-load OOM or an OOM that remains at batch 1 is terminal: the task fails without CPU fallback or automatic retry, captures before/after memory and visible-GPU-process diagnostics, and the supervisor waits for the complete executor process tree to exit before starting a clean replacement.

## Progress, ETA, and events

Job state is durable. Progress snapshots are monotonic and best effort:

- Model loading publishes start and completion boundaries only.
- Fine-grained ASR/TTS activity is persisted at a limited cadence when the backend exposes real units.
- Estimated totals are labelled through `progress_detail.basis`; they are not precise remaining-work commitments.
- Stage-child ASR progress uses immutable, monotonically numbered snapshot files so Windows readers never replace an open file.

ETA uses local historical tasks with the same model, device, mode, and similar task features. It starts returning an interval after at least five suitable samples. 0.6B and 1.7B histories warm independently, and the estimate is guidance rather than an SLA.

The global job list and global SSE stream are summary-only. They never read or serialize full result JSON. Consumers fetch full request and result data through a per-job detail surface only when needed.

## Persistence and cleanup

Minimizing unnecessary disk writes and SSD wear is a core design principle. Reuse artifacts, stream large outputs, keep caches within memory budgets and spill only as needed. Prefer incremental updates to repeated full serialization. Coalesce unchanged state between required checkpoints. Bound temporary files, logs and disk caches by size and lifetime. Preserve SQLite durability, recovery checkpoints, idempotency, backups, incident evidence and inference quality.

尽量减少不必要的磁盘写入和 SSD 磨损是核心设计原则。优先复用已有文件、流式处理大数据，在内存预算内缓存，必要时落盘。优先增量更新，合并两次必要检查点之间的重复写入。限制临时文件、日志和磁盘缓存的大小及保留时间。保障 SQLite 持久性、故障恢复、幂等性、备份、故障诊断和推理质量。

Default project-local runtime state:

```text
models/       pinned model weights
data/         SQLite, task inputs/results, voices, and voiceprints
tmp/          per-task temporary files
cache/        uv, pip, Hugging Face, ModelScope, and Torch caches
logs/         API, ASR, and TTS logs
run/          supervisor PIDs, executor identities, and GPU lock
.runtime/     deployment profile and isolated api/asr/tts/aligner Python environments
```

Inputs and results persist by default. Permanent deletion applies path-containment checks, rejects unsafe active imports, removes files and database rows, then performs database cleanup. Before migrations, choose the database/file backup scope using the [upgrade guide](UPGRADE.md#upgrade-backup-scope). Before manual recovery, preserve the affected state; use a full data backup when the impact is uncertain.

Model installation, doctor, readiness, and health checks require each `.complete` file to contain the exact revision declared in `audio_intel/model_manifest.json`; file existence alone is insufficient. Runtime model loading is offline and never accepts user-supplied repositories, configs, or checkpoints.


## Voiceprint metadata compatibility

Schema v10 identifies people by stable IDs with a unique normalized `(name_key, note_key)` pair; absent notes map to the empty key. Sample IDs and media paths remain stable, with unique `(person_id, name_key)` sample names. Source-derived names are allocated under a write transaction; manual renames fail on collisions. Existing samples retain the library numbering seen at migration, persisted as names. The parent-table migration disables foreign-key actions outside its transaction, preserves children and aliases, validates foreign keys, and commits the schema version only on success.

System full-name and surname-free lists deduplicate names independently of people. One person's removal or opt-out cannot remove another opted-in person's shared term. Neither notes nor sample names become ASR hotwords.

TTS requests snapshot person names, notes, and sample names with reference audio. Same-request replays compare normalized caller parameters and sample IDs against the accepted request, including older idempotency records, instead of mutable library names or `updated_at`. Renaming changes metadata only; it neither modifies the audio pipeline nor rewrites historical jobs or sequence contract v1 results.


## TTS generation protection

A document section, an internal model text chunk, and a generated codec step are different units. A section may contain many internal calls. The internal budget is `min(8192, max(750, ceil(13.5 * target_text_tokens)))`; tokenizer failures use explicitly recorded character counts. The 8192 ceiling is a generation limit, not the document character target or an input-context diagnosis. Budgets are conservative limits, not exact duration predictions.

The guard observes natural EOS before padding on each batch row and decodes valid rows sequentially. Missing EOS, empty audio and non-finite waveforms cause singleton recovery of that row only, up to three additional calls with the same voice/reference and existing sampling parameters. Recovery changes the random trajectory while preserving the surrounding RNG state. Clearly identified TOC dot leaders may be removed only during recovery; normal input splitting and sampling defaults remain intact. Naturally ended speech can still repeat or mispronounce content.

Per-chunk journals under each job’s `diagnostics/tts-generation/<attempt>/` retain retry allowances through document resource recovery. Exhaustion raises `TtsGenerationGuardError`; document cleanup removes the incomplete section, retaining verified completed sections. A user-initiated job retry starts a new attempt; sequences replay the complete persisted request. Optional `generation_guard` counters describe checked original chunks in this attempt, excluding reused historical sections. Missing counters do not imply coverage. `tts_chunk_retry` reports attempts while overall progress stays monotonic; global lists/SSE stay summary-only. Journals and failure diagnostics are local task data, purged with the task.

## Document imports and long TTS

Schema v11 adds `document_imports` and `document_sections` without replacing historical task, library or idempotency data. The API runtime owns a serial, offline parser child with a time/RSS limit; its five queued/running slots include uploads still being received. Authentication, idempotency validation, shared submission concurrency and cumulative disk reservations run before receiving new uploads. Files stream to a caller-owned partial source on the data volume and are atomically renamed. Identical replays hash without another file or parser slot. Source archives have independent expanded-size and member limits; Office dependencies stay in the API environment.

A ready import holds canonical text and structural metadata. Versioned previews partition it without dropping characters; blank-only intervals merge into adjacent spoken text. Snapshot copies serialize with import deletion. Document jobs enter the normal TTS queue with independent source/text/section snapshots and one common voice configuration. Incremental MP3 encoding bounds waveform memory; per-section hashes and checkpoints preserve completed work across cancellation and retry. The existing executor process-tree retirement contract remains authoritative. Document jobs additionally allow two resource-recovery waits (30 and 120 seconds) after retiring the executor; they retain their queue position and reuse verified sections. Cancellation, disk exhaustion, invalid input and missing models do not trigger this automatic retry.

PDF extraction uses page geometry to order numbered lines, columns, full-width passages and page furniture. The API parser stores bounded, re-encoded EPUB and PDF images in a private bundle keyed to canonical text positions and its checksum. Preview pages, search locations and image URLs refer to the current import revision.

PDF v10 stores soft line breaks and margin placements as offsets in the existing parse and job snapshot. These fields together used 6.5 KiB per compact JSON copy in a 126-page test. Readers apply the offsets in memory and keep the original text available for corrections. The [corpus check](DOCUMENT_TTS.md#开发回归--regression-checks) deduplicates sources by content and streams encoded image bundles to a byte counter, avoiding temporary ZIP files.

Job submission snapshots the canonical text, section and narration plan, and available image bundle. Online and offline readers stream the relevant illustrations and use the saved audio and cue times. When the retained source reproduces the task's text checksum, verified reading metadata and optional reading attachments can supplement the HTML. Historical playback takes its skipped ranges and timing from the submission snapshot. See [document TTS](DOCUMENT_TTS.md#有声书-html) for backfill procedures.

The results page holds download choices in memory until the user changes jobs or reloads. [Selected estimates and downloads](API.md#选段下载--download-selected-sections) use the same section IDs from the completed job. The server orders tracks by the book and includes saved read-only sections in HTML unless excluded. Original and compact downloads share these rules. The selection leaves the synthesis draft, online reader, single-section exports and ZIPs untouched.

Cover lookup is independent of track selection. It validates the image bundle's cover record against the text and image checksums. For older jobs without a cover record it can inspect the retained EPUB or PDF. A verified cover appears once before the title in the online reader and whole-book HTML, supplies the tab icon and becomes the whole-book MP3's ID3v2.3 front cover (APIC). Without a reliable match, HTML starts at the title and MP3 omits the cover.

Global job lists and SSE expose summaries. Typed per-document APIs expose paginated stable section metadata and lazy text. Imports are retained until manual deletion. Browser `sessionStorage` stores a versioned selection draft, including explicit empty selections and hashes of selected section text. It survives language changes. When the preview revision changes, uniquely matching speakable sections carry over and the user confirms the selection before submitting. The import manager supports filename, state and format filters, import reuse, parser retry and cross-page bulk selection. Removal calls the single-import DELETE sequentially, reports each outcome, and retains failed selections for retry. Active imports reject deletion. Reader display modes and bulk selections are dialog-local memory. Continuous reading presents the same canonical text and offsets.

ZIP_STORED ZIP64 export and packet-remuxed complete MP3 run on demand with bounded chunks and backpressure. Export files are not persisted. New document requests snapshot immutable album metadata inside the submission transaction: document title, voice/person name and UTC creation time, with a short suffix for collisions. Selected sections receive ID3v2.3 track order and the same album; complete MP3 carries that album without a section track number. Updating tags on a saved historical task uses the offline single-job tagging tool. Download leases limit concurrency and exclude task purge; disconnects close iterators and release leases. Native browser downloads use same-origin hidden frames so structured pre-stream failures stay in the app; a begun transfer is owned by the browser download manager. No complete-file Blob is created.

## Audio artifact waveforms

Single-item, ordered-sequence and document TTS prepare up to 240 uniformly timed normalized peaks after encoding. Optional waveform preparation must not fail synthesis. Historical audio is decoded in bounded blocks on first access through the authenticated artifact waveform endpoint; only declared artifacts of successful jobs are eligible. Existing request/result snapshots and legacy inline peaks remain compatible.

Each job owns `waveforms/<sha256(artifact_name)>.json` sidecars containing a cache version, source size/mtime fingerprint and waveform response. Atomic replacement prevents partial JSON reads; stale fingerprints trigger regeneration. These few-KB files contain no duplicate audio and are removed with the job. Same-file computations coalesce, with at most two cold computations in the API process; saturation returns 429 with Retry-After. A reader lease prevents purge during waveform reads/computation without consuming the separate batch-download slots. Interrupted temporary waveform files are removed during task cleanup.

## Browser workspaces and state

ASR uses fixed create/results tabs; TTS uses fixed text/document/results tabs. Opening results selects a task explicitly and loads successful-job details lazily with separate loading, error and retry states. Background completions do not replace the selected task; recent lists retain an explicitly selected older task. Full history and management remain on the global Tasks page. Leaving results pauses playback.

ASR file objects live only in page memory: tab switches retain them, successful submission clears them, and refresh or leaving the ASR page discards them. Existing ASR/TTS parameter preferences keep their localStorage lifetime; document selection drafts retain sessionStorage semantics. Workspace navigation and expansion state are page-local. Returning to the same ASR result preserves search, speaker filters and reading position; changing tasks resets them.

The [audiobook reader](DOCUMENT_TTS.md#手机离线连播与续听--mobile-offline-playback) keeps the original job-based resume key for a full book. A subset of tracks or removal of available read-only material adds a digest of ordered track IDs and the read-only flag. Audio quality does not enter the key. Browsers can isolate local files by path. Explicit jumps save the requested position immediately and use it until the seek settles. Playback saves changed state to `localStorage` about every five seconds (roughly 720 periodic writes per hour), with additional saves on pause, preference changes, backgrounding, page exit and completion. Identical serialized records are skipped.

Waveforms are fetched only for visible players. The browser limits the shared cache to 64 memory entries, clears it on logout and adds no persistent storage. Loading or failing to fetch a waveform does not block audio playback or download. Result-detail caching remains separate from the summary-only job list and SSE.

Library reference ranges use `audio-intel:tts-reference-ranges:v1` localStorage, keyed by sample ID, surviving refresh, navigation and logout. Applying stores the interval; cancelling does not. Automatic selection and Restore defaults clear only the current sample’s saved interval. These browser preferences never become defaults for independent API clients. Sample waveforms use the authenticated sample endpoint, the same bounded peak computation and reader leases, and are removed with the sample.


## Video transcription and reading exports

Video uploads use durable sequential offsets and chunk hashes (schema v12), with one append-only input file and same-filesystem rename on submission. Unfinished upload reservations reduce shared disk admission; they expire independently of completed tasks. `purpose=video_transcription` runs in the existing ASR supervisor/executor, preserving cancellation and queue ownership. Video PTS and audio PTS share a time origin. Sampled frames stay in memory; only representative JPEGs are retained, alongside the original normalized playback WAV and a separate enhanced WAV only when applied. Manual scene revisions and speaker edits share the task's edit lock and reader lease. Full scene/result data never enters global job summaries or SSE.

Offline HTML and DOCX are protected, on-demand API exports with bounded rendering. DOCX uses a bounded in-memory cache. It uses the same paragraph/scene mapping as the browser's illustrated reading view. See [video contracts, resource limits and storage lifetime](VIDEO_TRANSCRIPTION.md).

### Transcription recovery and binary contracts

Picture-detection and export-visibility operations snapshot their opening revision independently of refreshed job details; conflicts require explicit reload. Manual scene editing remains API-only. Server revision checks remain authoritative. The browser verifies confirmed upload chunks with a separate `verifying` progress phase before resuming network transfer. HTML/DOCX export uses a cancellable single POST with normal session handling and Retry-After feedback; successful binary responses are represented accurately in OpenAPI, and HEAD describes headers only.

The executable video client atomically persists the accepted job ID in its existing UTF-8 journal and resumes polling/download without another submission. A requested HTML document is written to a sibling temporary file, closed and atomically replaced before journal removal; a failed download preserves any complete destination. This is client-local recovery, with no database or historical-result migration. Browser sessionStorage/localStorage lifetimes remain unchanged.

## Voiceprint grouping and export copies

SQLite v14 adds independent group and single-membership tables, with a default-membership trigger covering normal creation, legacy voice creation and archive imports. Existing person rows and historical jobs remain unchanged. Batch movement validates all identities inside one immediate transaction; group deletion moves members before deleting the group. Portable ZIP v3 snapshots groups, membership and shared redaction settings. Imports accept v1/v2 packages and retain the target redaction settings for those versions.

ASR first acceptance snapshots selected groups and eligible person IDs. Workers read only eligible surviving IDs; names/ready samples remain execution-time data. Idempotency compares caller selection while excluding derived membership snapshots, and retries preserve the persisted request. Legacy jobs keep their former matching semantics. Group snapshots never enter global summaries/SSE.

Synchronous transcript export holds the task reader and speaker-update lock, transforms a copy and formats it without writing persistent artifacts. Uppercase name initials share one collision map across formats; note masking counts Unicode characters. Escaped literal rules apply longest-first in one pass and merge matched timed-word spans. Redacted JSON whitelists transcript/timing/model fields and omits auxiliary original identities and paths. HTML is rendered directly from the current export copy within byte and concurrency limits. This is text redaction, with original audio/video pixels unchanged. SQLite schema v29 stores shared redaction settings. When a redacted export omits replacements, the API reads the rules and opted-in system name lists in one transaction. The browser stores the export toggle, text version and format preferences.

Temporary upgrade backups have a recorded purpose and exact path. Scope follows migration impact, never schema number alone; complete local acceptance precedes mandatory exact-directory cleanup. Separate daily/library backups are not part of upgrade cleanup.

## On-demand job metadata and video navigation

Job-owned storage uses an authenticated batch POST separate from summary queries and SSE. It selects only ID/state/update metadata, never `result_json`, scans owned job/temp paths without following symlinks or Windows reparse points, and reports per-item unknown states separately from real zero. A bounded 512-entry cache retains active measurements for 5 seconds and terminal measurements for 30 seconds; at most two scans run concurrently. Shared libraries, models and SQLite are excluded, so deletion's reclaimed space is a separate measurement.

Video navigation uses one revision-aware scenes resource for both the illustrated reader and the timeline. Existing representative frames form a proportional scene track, with visible tiles loaded lazily and a keyboard-accessible scene selector for dense timelines. The waveform is the seek control; zoom/pan browse the time window, with debounced reads and stale-response cancellation. Playback ticks only update the playhead. The window waveform endpoint seeks saved mono PCM16 WAV in bounded blocks, caches up to 128 windows in memory, and shares the existing two-calculation budget and purge reader leases. It does not create sidecars or backfill media; the older artifact endpoint remains capped at 240 peaks. Enhancement summaries use persisted outcomes/strengths and keep fallback visible without changing processing.

### Result-side picture detection / 结果页画面检测

Video presentation-v2 separates low-resolution feature sampling, temporal candidate confirmation and representative JPEG generation. Chunked XOR/ZIP feature caches are versioned and bound to source size/mtime, ROI and sampling shape. They are job-owned optional state (512 MiB budget), streamed in bounded chunks and rebuilt on mismatch/corruption. Initial ASR/video decoding preserves the existing audio path; legacy retry uses presentation-v1.

视频 v2 将特征抽样、候选持续时间判断和正式截图分离；分块差分压缩缓存绑定源文件、ROI 和特征版本，按块读取，失配或损坏时重建。缓存可选且计入任务空间，旧任务重试保留 v1，音轨解码路径不变。

Automatic presentation-v7 compares local colour/foreground changes at 960×540, discounts recurring movement, groups additions and records observed stable runs in a bounded seekable index. A matching automatic index supplies all three timelines on a detail change. Existing JPEGs can be reused by timestamp, and missing images require source decoding. Historical jobs with their source can preview the current detector. Custom presentation-v3 reuses v2 boundaries and lossless 0.5-second features. Its streaming selector buffers samples from an unconfirmed boundary until their section is known. Its fixed reference, independent 0.4% significant-change tolerance and observed timestamp span enforce the configured hold duration without EOF padding or section crossing. The latest qualified run supplies its first real sampled frame; otherwise paired nullable picture fields produce a normal no-picture placeholder. Cache corruption resets the complete selection and falls back to streaming source samples. Version 2 video results and nullable preview URLs are supported throughout reads, edits, visibility, cleanup and exports. Historical retries use the detector saved at submission, including v4, v5 and v6. Index formats 2, 3 and 4 distinguish v5, v6 and v7 timelines; only explicit preview application upgrades an existing result. Audio decoding is unchanged.

API-managed disposable previews use one bounded CPU subprocess, immutable progress snapshots and complete process-tree cleanup. Preview receipts/images are temporary and expire on restart; successful feature caches survive. Reader leases protect active source/cache access from deletion. Applying a ready preview uses the existing speaker/result lock plus revision and updated_at checks, installs images before committing the new video section metadata, and preserves transcript and first-section snapshots. The ASR/TTS queues, job summary/SSE contract and SQLite schema are unchanged.

预览由 API 管理独立 CPU 子进程，使用不可变进度文件和完整进程树回收；重启丢弃未应用预览、保留完整缓存。读取租约阻止处理中删除任务；应用使用结果锁及修订检查，先准备图片再提交分段元数据。队列、任务摘要/SSE 和数据库结构保持兼容。


Video export visibility is optional task-result metadata (`video.export_hidden_scene_ids`) with no schema migration or historical backfill. Revision-checked writes share the job result lock and deletion lease. Automatic/original scene snapshots and media files remain intact. Applying changed detection settings clears markers; otherwise markers are matched by interval, frame time and image, never by reused scene ID alone. HTML and DOCX render placeholders without opening hidden image files, and the DOCX cache identity includes the markers. JSON exports carry the metadata; illustrated reading shows source pictures with export-hidden badges, while the timeline continues to show source pictures.

中文：视频导出隐藏状态仅记录任务结果中的画面 ID，不迁移数据库、不回填历史任务。修订锁和读取租约保护写入。参数变化后应用清空标记，否则通过时间范围、截图时间与图片匹配继承，不能仅凭重用的编号继承。HTML/DOCX 不读取隐藏图片，DOCX 缓存包含标记；JSON 携带标记，图文阅读显示原图及导出隐藏标记，时间轴继续显示原图。

DOCX concise exports reuse `python-docx` and the shared transcript paragraph/scene grouping and export-policy transform. A separate bounded renderer/cache emits editable text, inline pictures and non-image placeholders for export-hidden scenes; it never reads hidden frame files or rewrites job artifacts. DOCX is available through the existing POST export contract and capabilities, with no new runtime boundary or schema migration.

## Transcript guides

The API background manager processes guides outside the ASR/TTS queues. A guide sends source text and anchor IDs to the selected, verified Chat Completions connection. It records chapter and subsection positions against the source and publishes a complete guide. Full reading and export place titles and summaries at their anchors. Overview shows the guide by itself. Source edits invalidate a published guide when its source fingerprint changes.

SQLite records the run, batch checkpoints and call usage. Before contacting the provider, the manager charges the attempt against the run's total limit, including failed calls and repairs. On restart, interrupted calls remain charged and running guides are queued again. A guide paused for budget resumes from the recorded checkpoints after the caller confirms a higher cap. Publication can include labelled source excerpts. A successful excerpt replacement publishes a new guide ID for export; a failed replacement preserves the existing version. See the [API contract](API.md#转写导读--transcript-guide) and [migration notes](UPGRADE.md#转写导读二级目录sqlite-v31).

## Optional transcript optimization

The following describes the legacy API retained for compatibility. The reading workspace uses transcript guides.

The API process owns one independent remote-I/O optimization worker and a durable SQLite queue (at most five queued runs). It does not execute in the ASR/TTS supervisors or participate in their GPU lock. The explicitly configured Chat Completions endpoint receives source text, task hotword snapshots and review candidates, never media. Core speech inference remains local; there is no cloud fallback.

Reading units retain speaker ownership and immutable source offsets. The service publishes the complete chapter draft atomically after all ranges have a recorded result. Regeneration keeps the previous published draft readable until its replacement is ready. Restart pauses unfinished work for explicit resume. Applying scene boundaries invalidates optimization transactionally. Deleting an optimization or its parent cancels work and removes checkpoints and export caches.

Historical prose and insight policies are versioned separately from SQLite. For compatible non-packet runs, insight policy v2 generates insights once, repairs explicit abnormalities once and then attempts literal keyword extraction, sharing at most three requests and 60 seconds per item/reduction node with transmission retries. Accepted keywords finish the item; otherwise rule-selected excerpts supply a bounded fallback. These methods have separate counters and reader/HTML/Word labels. No-content skips exclude only genuinely non-substantive input; ready means usable delivery, not factual certification. Long scenes process all owned text through checkpointed reduction. Global lists/SSE remain metadata-only.

The historical pre-v19→v19 migration clears old optimization data once. V19→v20→v21→v22→v23→v24→v25 migrations are additive: existing drafts and v1 insight checkpoints remain, according to the saved historical contracts. There is no autonomous continuation after a user pause or service restart. Follow the [upgrade guide](UPGRADE.md) before startup. See [expression optimization](EXPRESSION_OPTIMIZATION.md) for contracts and quality limitations.

Chat Completions connections use an explicit base URL, optional server-stored API key and manual model ID. Discovery is optional. Synthetic verification negotiates JSON Schema, JSON Object or prompt JSON; real outputs still pass local structure/evidence checks. The context field is a conservative client budget, not an observed or configured server allocation. New verification returns null for legacy native context/digest fields and does not verify remote model bytes. Credentials are stored separately from run snapshots; same-connection rotation updates the referenced key without rewriting request/source snapshots. The v22 migration disables legacy Ollama settings until re-verification and pauses unfinished optimization while retaining checkpoints.

New optimization runs, including upload follow-ups and regenerations, freeze the selected verified model profile, source spans and a chronological chapter plan (reading plan v3). Multiple chapters can share a request. Long chapters can span several requests within the configured context and output ceilings. Chapter titles and optional recording topics are generated with the body. Marked source wording fills ranges that cannot be safely edited. Published legacy drafts retain their original projections and export formats, and obsolete unfinished workflows require regeneration.

Each completed batch is checkpointed independently. A long run can overlap two batches after a slow first response, then return to serial execution on a transient provider error. Publication orders checkpoints by source time. The model-free estimate reports planned calls and a source-length hard limit shared by failed attempts, retries and continuation. The [paired chapter trials](EXPRESSION_OPTIMIZATION_THREE_MODE_VALIDATION.md#双模型章节成稿与调用上限验收2026-12-07) and [historical packet benchmarks](EXPRESSION_OPTIMIZATION_PACKETS_VALIDATION.md) describe their respective workloads and quality limits.

Saved model profiles have separate credential references. Upgrading from a single saved connection seeds the default profile in SQLite. Runs and upload reservations retain their submission snapshots. The default context budget is 16K tokens including input, output and safety room, with a separate 4K output cap. The UI uses K tokens (1K = 1024), and the API uses integer tokens.

## ASR resource budgets / ASR 资源预算

所有 ASR 队列任务（音频、视频、兼容转写、参考分析和声纹入库）使用内存优先的 float32 音轨缓存和有界读取；缓存保留未量化采样供既有 VAD、说话人和波形分析使用，转写与对齐则沿用 PCM16 音频量化结果。缓存最多占任务内存预算的 25%，并受 `AUDIO_INTEL_ASR_AUDIO_CACHE_MAX_BYTES` 限制（默认 4 GiB，0 为直接落盘）。超过额度或出现内存压力时仅淘汰需要释放的块，每个采样最多落盘一次；归一化在读取副本上计算，不重写缓存。视频补静音使用逻辑区间，仍按完整时间轴核算 PCM16 文件和 WAV 容量。波形提前计算，最后一个音频读取者结束后释放缓存。区间读取允许浮点秒端点换算产生的一个采样余量，保持旧切片内容。解码/归一化每块最多 65,536 采样，VAD 保持原有 60 秒边界、缓存和末尾刷新；说话人窗口与有效批量不变。全局聚类、增强统计和结果元数据仍需要内存，缓存额度不是恒定总内存保证。

`AUDIO_INTEL_ASR_MEMORY_BUDGET_BYTES` 限制每次任务相对执行器起始进程树 RSS 新增的主机内存。`AUDIO_INTEL_ASR_WORK_BUDGET_BYTES` 限制工作文件和生成产物，不含上传原件。0 表示自动计算，正整数表示管理员上限。任务出队时确定预算，运行期间持续检查实际余量。Linux 上可读取的 cgroup v2 限额和余量也参与计算。

- 系统预留为有效总内存的 10%，至少 1 GiB。可用内存扣除预留后，默认取剩余量的一半。
- 真实 CPU 转写还会考虑模型清单中的 FP32 任务峰值估计。0.6B 预计需 8 GiB，1.7B 预计需 15 GiB。自动预算取估计值与上述一半中的较大值，最多用到扣除预留后的余量。GPU 和模拟任务仍取一半。管理员设定的正数上限不会自动提高。
- CPU 任务在解码前检查预计需求。启动转写和对齐子进程前，分别按对应模型复查可用内存，扣除任务已经使用的部分。估计值包含预处理和加载开销，无法保证所有输入都能完成。其他应用或并发 TTS 仍可能占用内存。
- 自动空间额度为磁盘空闲减去未完成上传预留和磁盘安全水位后的一半。不同盘符分别受实际剩余空间约束。建议临时目录与数据目录在同一文件系统。

清单的 `cpu_memory_estimate_mib` 取完整 CPU 任务进程树 RSS 新增峰值，加 512 MiB 后向上取整到 GiB。Linux full 环境用固定版本模型、冷启动执行器和 23.82 秒带噪语音，开启自动增强、说话人分离、对齐和单任务加速，每 10 ms 从进程外采样。0.6B 和 1.7B 分别观测到约 7.10 GiB 和 13.58 GiB。对齐在转写进程退出后启动，按对齐模型单独复查，不叠加两个峰值。修改模型或加载方式后需要重新测量。配置示例见[资源预算排查](TROUBLESHOOTING.md#asr-resource-budgets--asr-资源预算)。

资源不足时任务以 `AsrResourceLimitError` 失败，上传原件保留。释放资源后可以完整重试，也可另选较小模型重新提交。有效延迟和静音不裁剪，大时间戳间隙在写入前核算容量，原 PCM16 WAV 容量限制继续生效，不自动改用 RF64。必需步骤不降级算法、不跳过说话人、不自动重试。

每次尝试的 `diagnostics/attempt-N-resource-budget.json` 最多 16 KiB，仅本地保存。失败时由监督进程在执行进程树退出后统一写入。`source` 标明采样进程，`phase` 区分预检、模型加载和推理，`trigger` 保存触发失败的采样。峰值是各阶段实际观察到的最大值，可能和触发值不同。RSS 求和会保守计入共享页，周期采样无法捕获所有瞬时峰值。原始采样不进入列表或 SSE。

All ASR queue paths use a bounded float32 audio cache capped at 25% of the task RAM budget and `AUDIO_INTEL_ASR_AUDIO_CACHE_MAX_BYTES` (4 GiB by default, zero selects disk). Normalization preserves cached samples and eviction writes each sample at most once. Transcription and alignment retain PCM16 quantization.

With `AUDIO_INTEL_ASR_MEMORY_BUDGET_BYTES=0`, reserve the greater of 1 GiB and 10% of effective RAM, including readable Linux cgroup v2 limits. GPU and mock jobs get half the remaining available RAM. Real CPU jobs get the larger of that half and the manifest estimate (8 GiB for 0.6B, 15 GiB for 1.7B), capped by the remaining capacity. A positive administrator limit stays fixed. CPU jobs check both limits before decoding and recheck live headroom before transcription and alignment, accounting for memory already used. The automatic workspace budget is half the space left after upload reservations and the disk safety margin.

For calibration, sample the executor tree every 10 ms throughout a cold CPU job. Subtract the initial tree RSS, add 512 MiB to the observed peak growth and round up to whole GiB. With the pinned full Linux runtime, 23.82 seconds of noisy speech, enhancement, diarization, alignment and acceleration enabled, peak growth was about 7.10 GiB for 0.6B and 13.58 GiB for 1.7B. The alignment process starts after transcription exits, so its memory check is independent. Recalibrate after changes to models or loading.

On `AsrResourceLimitError` the supervisor records the triggering sample and its source in a local per-attempt diagnostic after the process tree exits. Sampled peak RSS may count shared pages more than once and can miss short spikes. Free memory or adjust the configured cap and retry the entire job. Model identity, precision and batching are preserved.

缓存诊断在既有本地 attempt 文件中记录峰值缓存、累计浮点写入和淘汰原因。内存足够时浮点缓存写入为零；这不表示原有 PCM16、增强文件或任务总写入为零，也不等于 SSD NAND 实测写入量。可用 ASR 环境运行 `scripts/benchmark_asr_storage.py --source <media> --output-dir <new-directory>` 计量；测试应隔离运行目录并设置 `AUDIO_INTEL_LOAD_ENV=0`。

English: Existing local attempt diagnostics record peak cache allocation, cumulative float-cache writes and eviction reasons. A RAM-resident task writes no float cache, while its existing PCM16/enhancement outputs still write normally. These counters measure logical payload writes, not SSD NAND writes. Run `scripts/benchmark_asr_storage.py --source <media> --output-dir <new-directory>` with the ASR interpreter and `AUDIO_INTEL_LOAD_ENV=0`; keep test state isolated.

## ASR chunk input / ASR 分块输入

ASR 转写和对齐默认按原采样边界读取已保存的 16 kHz 单声道 PCM16 原音或增强音，不再重复生成分块 WAV；音频量化结果、VAD 分块、模型精度和批次规则保持一致。服务端 `AUDIO_INTEL_ASR_CHUNK_INPUT` 未设置或空值使用 `range`；`wav` 恢复旧分块文件路径，其他值启动报错，修改后须按维护流程重启。它不是 HTTP 请求参数，也不改变请求／结果结构。原始上传、归一化音轨、实际增强音及最终产物仍正常保存，分块免落盘不表示任务总写入为零。

ASR transcription and alignment read exact sample intervals from the saved 16 kHz mono PCM16 original or enhanced track, avoiding duplicate chunk WAVs while preserving audio quantization, VAD boundaries, model precision and batching. The server setting `AUDIO_INTEL_ASR_CHUNK_INPUT` defaults to `range` when absent or empty; `wav` restores legacy chunk files. Other values fail startup; restart through the maintenance procedure after changes. This is not an HTTP request field and changes no request/result schema. Uploaded originals, normalized audio, applied enhancement and final artifacts still write normally; eliminating chunk files does not eliminate all task writes.

### Bounded media I/O / 有界媒体 I/O

- Resource checks reuse workspace snapshots within the existing 0.5-second window; allocations of at least 64 MiB refresh memory independently without postponing disk refresh. Forced checks and one-second supervisor sampling remain. Directory entries use non-following metadata reads, and free-space queries are coalesced per volume within a snapshot. Upload reservations and cache growth/spill accounting still apply; sampling is not an OS hard limit.
- ASR stages and scene-detection previews publish compact, immutable numbered JSON snapshots in dedicated `.progress` directories. ASR suppresses identical states; readers coalesce to the latest valid state and retry locked-file cleanup. The parent drains after child exit. Progress is best effort; task input and final output remain strict. Preview first updates, phase transitions and actual completions bypass the 0.25-second ordinary-update throttle; duplicate states are suppressed. Normal and catchable error exits flush the latest observed state without inventing completion. Failed publication remains retryable. Polling consumers may still coalesce short phases. Existing ASR activity throttles and model-load start/end boundaries remain, without synthetic heartbeats.
- Representative-image materialization opens one container for missing targets, deduplicates repeated times and reuses existing images. Each target still uses backward seek and the existing timestamp/EOF rule; ROI, rotation, JPEG encoding and scene selection remain unchanged.
- PCM16 WAV artifact waveforms use exact header frame counts and one bounded read pass. Other encodings retain the existing decoder. Timeline windows read blocks of at most 8192 frames and aggregate the original integer bins. Peak rounding, cache fingerprints, two calculation slots and reader leases remain unchanged; no new persistent waveform cache is introduced.

中文：资源检查复用 0.5 秒窗口内的磁盘快照，大内存预检单独刷新内存，强制检查和每秒监督检查保持有效；目录不跟随链接，同卷空间查询合并。ASR 与画面检测预览使用独立进度目录、不可变编号和紧凑 JSON，合并最新有效状态，退出后最终排空，文件占用时重试清理；进度失败不影响推理。代表帧每次物化复用一个容器并去重目标，逐目标 seek 及图片内容规则不变。PCM16 WAV 波形单遍读取，时间窗口按最多 8192 帧的块聚合，峰值、缓存和并发规则不变。

Synthetic-only paired measurements and reproduction instructions: [performance validation](PERFORMANCE_VALIDATION.md).

Result reading uses shared controls with a compact timeline modal at ≤850 CSS px height or ≤700 CSS px width. Paragraph-local comparison is component state keyed by optimization run and paragraph identity; it does not invoke whole-document mode switching or bookmark transfer. Its original column is excluded from optimized-only search hits. Backend result snapshots, export contracts and browser-storage lifetimes are unchanged by this presentation change.

### Voiceprint sample edits

SQLite v32 stores the audio revision, cumulative start offset and trim receipts linked to the output sample. Each trim writes one new WAV in bounded blocks (32,000 bytes per second plus header for mono 16 kHz PCM16). Preview uses existing audio and cached peaks. The service commits the file pointer, transcript, timestamps and receipt together before retiring unreferenced audio. Existing compatible speech jobs may still own a reference to the old file. New profile jobs copy a reference into job input. CAM++ cache writes check the original path.

The browser extends each v1 reference range with revision and offset. A legacy interval starts at offset zero. After replacement, subtract the change in offset and verify the entire range and complete words before reuse. Otherwise clear only that interval. The single localStorage value `audio-intel:sample-change` holds the most recent replacement revision across sessions to notify other tabs. It contains no audio or text.
