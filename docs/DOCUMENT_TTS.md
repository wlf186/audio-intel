# 文档 TTS / Document TTS

[工作台入门 / Quick start](QUICKSTART.md) · [网页操作 / Web UI](#网页合成工作台--browser-workspace) · [命令行 / CLI](#命令行--command-line) · [选段下载 / Downloads](#整本下载与选段--whole-book-downloads) · [有声书 / Audiobooks](#有声书-html) · [API](API.md#document-tts)

PDF 解析 v10、选段下载和原封面支持从 v0.1.53 起提供。已有任务请先看[旧书更新指南](UPGRADE.md#audiobook-upgrade)。

PDF v10, download selection and original cover support are available from v0.1.53. See [updating existing books](UPGRADE.md#audiobook-upgrade) to decide when to download again or submit a new job.

短文本接口仍默认限制 50,000 字符。文档入口支持 EPUB、TXT、Markdown、可提取文本的 PDF，以及 DOCX、XLSX、PPTX，可生成超过此限制的完整文档音频。扫描 PDF 需先 OCR；不会调用云服务。

上传后先查看解析警告和正文预览，再选择分段。自动模式优先使用 EPUB 目录、PDF 书签或标题；Markdown 使用最浅的重复标题级别，单个总标题与首章保留。没有可靠结构时按目标字数分段。自然长章节自动模式下保留为一段；选择“按目标字数”可重新拆分。图片、导航及代码块不朗读，纯空白章节并入后续正文（末尾并入前段），保留正文偏移和原始页码。

按字数分段默认目标 N=10,000，可设为 1,000–50,000。在 0.8N–1.2N 内依次找段落、带换行句末、句末、换行；同类取最接近 N 的位置。找不到则向后找至 2N，再尝试窗口内词边界，最终最多 2N 强制切分并显示切分依据。不足 0.2N 的尾段仅在合并后不超过 2N 时并入前段。分段前后规范正文的字符、顺序均保持不变；用户取消选择的分段不合成。PDF 缺少标题样式时使用保守识别，数字列表不会自动充当章节。多栏、页眉页脚及扫描质量仍应通过正文预览检查。

每个任务使用同一模型、语言、设备和音色配置，并进入现有 TTS 队列。所有现有音色能力限制继续适用。服务只持久保存逐段的单声道 96 kbps MP3、文档快照和检查点，不保存长 WAV、完整 MP3 或 ZIP。每段完成后记录大小及 SHA-256；取消、失败或服务重启后手动重试，验证并复用完成章节和未完成章节中已保存的片段，补生成缺失内容。内存/临时资源不足先执行现有批次降级，再最多自动等待 30 秒、120 秒重试；完整旧执行进程树退出后才启动替代进程。自动重试期间任务保持运行并占有队列位置。用户取消、磁盘空间不足、缺失模型或无效输入不会自动重试。手动重试重置未完成段的自动重试预算。

分段 ZIP 使用 ZIP_STORED 和 ZIP64，原版完整 MP3 仅重封装现有音频包；两者即时流式传输，背压限制缓冲，不额外写入服务器 SSD。默认同时最多两项批量下载。断开连接释放文件和下载名额，下载中不能删除任务。批量下载不支持 Range，失败后从头下载；单段 MP3 支持 Range。MP3 编码帧可能在章节边界留下少量填充，不承诺无缝播放。反向代理应遵循 `X-Accel-Buffering: no` 并允许长连接。

## EPUB 注释识别与提示 / EPUB notes and hints

EPUB 解析 v9 沿用对带链接的星号脚注、分章尾注和普通数字注号的识别。部分转换工具把链接目标写进了正文，例如 `1 (endnotes.xhtml#ch01-en1)`。解析器会核对章节、注号、目标和回链，只有能唯一配对时才恢复跳转。缺少回链、编号冲突或有多个候选时保留朗读。

连续阅读和 HTML 只显示可点击的注号，查看注释后可返回引用位置。索引保留词条和原有页码，隐藏本地定位路径。与可见邮箱相同的重复 `mailto:` 目标、译本说明中独占一行的 SHA-256 校验值也会隐藏。原文模式始终保留完整字符串。

默认跳过确认的注号、注释正文及对应的辅助标题。「朗读处理」可分别恢复引用标记和脚注正文。开启「跳过辅助文本」时，即使恢复朗读注释或索引，也会略过上述路径、重复链接和校验值。关闭此开关或使用命令行 `--no-skip` 可恢复朗读这些字符串。API 指定的范围覆盖仍优先。全选可朗读分段时，整段跳过的注释和索引随整本阅读和 HTML 作为只读内容保留。单章 HTML 会附带该章引用的注释。

「提取提示」默认收起。所选分段中仍可能朗读的疑似引用达到 5 处，或疑似注释正文达到 500 字符时，每类显示一条提示。点「查看示例」可定位原文，也可以直接合成。主动保留、手动跳过或未选中的部分不计入。已有导入可在「朗读处理」中重新分析，原有任务、重试和音频保持不变。

EPUB v9 checks chapter numbers, note labels and reciprocal printed destinations before linking a citation to a single endnote or footnote. Ambiguous markers remain audible. Continuous reading and HTML show a clickable label with a return link. They hide verified local index paths, duplicate mail links and standalone SHA-256 lines in production notes. The original view preserves every character.

With `skip_enabled` on, those strings stay silent even when you choose to read notes or the index. Turn off auxiliary skipping or pass `--no-skip` to hear them. Explicit range overrides take precedence. Selecting all playable sections keeps skipped notes and indexes available for reading. Reanalysis only affects new submissions. Hints never block submission.

预览返回 `has_technical_ranges`。`GET /api/v1/tts/document-imports/{identifier}/text` 的 `technical_ranges` 列出与当前窗口相交的范围，每项为从原文起点算起的 Unicode 码点区间 `[start, end)`。注号的 `target_start` 和 `target_end` 使用同一坐标。旧响应缺少这些字段时按无额外范围处理。

Preview exposes `has_technical_ranges`. The text endpoint returns the intersecting `technical_ranges` as absolute, zero-based Unicode code-point pairs `[start, end)`, using the same offsets as `target_start` and `target_end` on linked annotations. Older responses can omit these fields.

`POST /api/v1/tts/document-imports/{identifier}/preview` 的 `note_risks` 数组按分段和类别提供计数。客户端仅汇总已选 `section_id`，对 `note_reference` 累加 `count`，对 `note_body` 累加 `chars`。每组的 `offset` 是首个示例在全文中的 Unicode 码点偏移，从 0 开始。旧服务未提供时按空数组处理。命令行预览默认汇总全部可朗读分段。

The preview response groups unresolved evidence by section and kind. Sum marker counts (threshold 5) or note characters (threshold 500) across selected sections. Use the first affected zero-based Unicode offset for navigation. Older responses can omit the array.

```bash
.runtime/api/bin/python scripts/tts_document.py --base-url "$AUDIO_INTEL_BASE_URL" --import-id "$IMPORT_ID" --preview-only
```

## PDF 解析 v10 / PDF extraction v10

对保留的 PDF，打开「朗读处理」或「启用朗读处理」，选择「重新分析文档」。核对章节选择、解析提醒和跳读范围，再提交新任务。重新上传同一文件可能复用旧记录。已完成任务、原有音频和重试使用的朗读计划保持不变。

- 解析器结合文字行、字号、位置和 PDF 内部链接，将分离的日期、列表编号和定位页码放回对应条目。正文编号和日期保留。导读中的主题与推荐理由正常朗读，已确认的跳转页码遵循目录定位选项。
- 正文引注与书末出处分别遵循引用标记和参考书目选项。带括号的标记需要匹配目标条目。没有链接时需要连续的编号定义和明确的引用语境。选中全部可朗读分段时，整书 HTML 默认保留仅阅读的参考资料。若不需要，可在下载选择窗口取消。
- 连续阅读和整书 HTML 根据版面连接换行，把已识别的页码放到段落旁。原文预览保留换行。分辑页上独立的矢量插画可保留在标题和题词之间。阅读器不会为无图文档生成封面。
- 当分栏顺序、引注、插画或汉字间距缺乏可靠依据时，检查预览的「解析提醒」。可以跳到对应 PDF 页核对，疑似编号仍可朗读。提示不会阻止提交。仅有扫描图像的正文仍需用户先做 OCR。

For retained PDFs, open **Narration processing** or **Enable narration settings**, choose **Reanalyze document** and review the chapter selection and any page warnings before submitting a new job. PDF v10 pairs detached dates and list labels, checks linked citations against source entries and retains guide text while skipping verified page locators. Existing audio and retry plans stay unchanged. Continuous reading uses verified line joins. The raw view keeps its original breaks.

用以下命令预览一个 PDF，检查章节、解析提醒以及第一个正文窗口中的软换行数。命令只导入和预览，不提交合成任务。

```bash
.runtime/api/bin/python scripts/tts_document.py example.pdf --preview-only
```

### 开发回归 / Regression checks

```bash
AUDIO_INTEL_LOAD_ENV=0 .runtime/api/bin/python -m scripts.compare_document_parses --corpus data
```

将 `data` 替换为实际数据目录。工具按原件 SHA-256 去重，逐本检查已导入原件及历史任务留存的原件。PDF 用同一原件分别生成 v9、v10 结果，并用 PDFium 单独核对链接、行列配对与插画。也可将单个导入目录作为位置参数，与已保存的解析比较。每份文档向标准输出写一行 JSON 摘要，报告解析时间、采样峰值内存和图包大小。图片编码后流入字节计数器，全库检查不生成临时图片包，不写回书库。

检查退出码及 `errors`。对照 `added`、`removed`、`reordered_pages` 和 `risk_pages` 复核新增跳读、插画变化、可疑孤立数字和行列顺序。仅凭字符总量或两个版本输出一致无法判断是否正确。发现的新案例应提炼为匿名测试并加入反例，原件和本机报告留在本地。

The command checks imports and retained job sources one at a time. It returns a nonzero status for parsing or integrity failures. Review flagged pages and changed omissions separately. Never publish private inputs or the local report.

## API 调用与资源限制 / API workflow and limits

### 命令行 / Command line

在仓库根目录运行。先准备一本有权使用的短篇 EPUB，预览章节后再生成完整离线有声书。脚本默认连接 `http://127.0.0.1:20810`，合成默认请求 GPU。示例显式传入服务地址和 CPU，适用于两种部署配置。服务端 `.env` 不会向客户端导出变量。使用其他地址或启用鉴权时，请在客户端环境中分别设置 `AUDIO_INTEL_BASE_URL` 和 `AUDIO_INTEL_API_KEY`。

Run from the repository root with a short EPUB you have permission to use. Review the preview before generating the offline audiobook. The CLI defaults to `http://127.0.0.1:20810` and GPU synthesis. These examples pass the URL and CPU explicitly for either profile. Set `AUDIO_INTEL_BASE_URL` and, when needed, `AUDIO_INTEL_API_KEY` in the client environment. The service's `.env` does not populate them.

```bash
BASE_URL=${AUDIO_INTEL_BASE_URL:-http://127.0.0.1:20810}
.runtime/api/bin/python scripts/tts_document.py manuscript.epub --base-url "$BASE_URL" --preview-only
.runtime/api/bin/python scripts/tts_document.py manuscript.epub --base-url "$BASE_URL" --device cpu \
  --download-mode html_complete --output book.html
```

```powershell
$baseUrl = if ($env:AUDIO_INTEL_BASE_URL) { $env:AUDIO_INTEL_BASE_URL } else { 'http://127.0.0.1:20810' }
.\.runtime\api\Scripts\python.exe scripts\tts_document.py manuscript.epub --base-url $baseUrl --preview-only
.\.runtime\api\Scripts\python.exe scripts\tts_document.py manuscript.epub --base-url $baseUrl --device cpu --download-mode html_complete --output book.html
```

### 下载音频的专辑标签 / Downloaded audio album tags

新建文档任务的 MP3 自动携带 ID3v2.3 标签。专辑名为 `文档标题 · 音色名称或声纹人员姓名 · YYMMDDHHmm`，时间固定为任务创建时的 UTC。同一分钟的同名任务追加 `· 2`、`· 3`。Artist 和 Album Artist 均使用音色名称；Title 使用分段标题；Track 按本任务实际选择的分段顺序写入 `1/N` 至 `N/N`。声音档案使用提交时保存的档案名称；参考音频克隆和声音设计分别标为“参考音频克隆”“声音设计”。

服务端在创建事务内保存可选的 `request.document.audio_metadata`（`version: 1`、`album`、`artist`、`album_artist`），不接受调用方传入这些字段。后续声纹改名、删除、任务重试和幂等重放不会改变专辑。标题沿用保存的文档标题，不自动缩短或改写书名。分段 ZIP 与单段下载包含相同标签；完整 MP3 使用相同专辑，Title 为“文档标题 · 完整音频”，不写分段曲序，即时流式导出。

原版和轻量版整本 MP3 下载时都会尝试嵌入已确认的原书封面（ID3v2.3 APIC 正面封面帧）。分段勾选只改变合并的音频范围，不会改动专辑信息、单段文件或 ZIP。历史任务即使没有专辑文字标签，也可在下载整本 MP3 时获得可识别的原封面。

旧任务默认保持原样。需要定向补写时，先用 `.runtime/api/bin/python scripts/tag_document_audio.py --job-id JOB_ID` 只读预览；停止使用该数据目录的服务后添加 `--apply`。工具校验原始检查点，备份 SQLite 和该任务文件，验证补写前后的编码音频包和解码内容一致，再更新该任务的文件大小及 SHA-256。备份位于 `data/backups/document-metadata/`；停服状态下使用 `--job-id JOB_ID --rollback BACKUP_DIRECTORY` 可恢复。支持 `--data-dir`，不支持全量补写；已经完整写入时重复执行不修改文件。已有客户端文件需要重新下载。

English: Newly submitted document jobs write ID3v2.3 album, artist, album artist, title and track tags. Album names combine the saved document title, voice/person name and creation time in UTC (`YYMMDDHHmm`); same-minute name collisions receive `· 2`, `· 3`, etc. Track numbers run from 1/N through N/N for the selected sections. Profile names are snapshotted; unnamed inline clones and voice designs use fixed mode labels. The server persists an optional `request.document.audio_metadata` snapshot with version 1, album, artist and album_artist; callers cannot supply it. Renaming/removing a voice, retrying or replaying a submission preserves the album. Complete MP3 streams use the same album and a complete-audio title without a track number. Existing jobs stay unchanged unless explicitly processed by the offline, single-job `scripts/tag_document_audio.py` tool. Preview is read-only; `--apply` creates verified backups and updates artifact checksums, while `--rollback BACKUP_DIRECTORY` restores that job. Re-download previously obtained files to receive their new tags. No schema migration, additional model inference, re-encoding or cached complete export is needed for tagging.

可执行下载和标签检查示例 / Executable download and tag inspection:

```bash
BASE_URL=${AUDIO_INTEL_BASE_URL:-http://127.0.0.1:20810}
.runtime/api/bin/python scripts/tts_document.py manuscript.epub --base-url "$BASE_URL" --device cpu --output sections.zip --inspect-tags
```

### 接口顺序 / API steps

1. `POST /api/v1/tts/document-imports`，multipart `file`，必须带 `Idempotency-Key`；首次 202，重放 200，冲突 409，容量不足 429。
2. 轮询 `GET /api/v1/tts/document-imports/{identifier}` 至 `ready`。
3. `POST .../{identifier}/preview`，JSON `segmentation_mode`、`target_section_chars`。`GET .../{identifier}/text?start=0&limit=4000` 按需读取正文。
4. `POST /api/v1/tts/document-jobs`，multipart `document_import_id`、`preview_revision`、重复的 `section_ids` 字段、相同分段配置及现有音色参数；必须带新的 `Idempotency-Key`。不接受 `text` 或未声明字段，输出固定 MP3。
5. 使用现有任务详情、事件、取消和重试接口。`GET /api/v1/jobs/{job_id}/document/sections` 分页查询检查点；成功后用 `GET /api/v1/jobs/{job_id}/document/download` 下载。选段合并时，可向同一任务的 `/document/estimate` 和 `/document/download` 提交 POST 表单。参见[选段估算与下载示例](API.md#选段下载--download-selected-sections)。

交互式字段及错误契约见本地 `/docs`、`/openapi.json`。

默认限制由 `tts.document_jobs` 能力接口公开：100 MiB 上传、5,000,000 字符、2,000 段。配置项：`AUDIO_INTEL_MAX_DOCUMENT_BYTES`、`AUDIO_INTEL_MAX_DOCUMENT_CHARS`、`AUDIO_INTEL_MAX_DOCUMENT_SECTIONS`、`AUDIO_INTEL_MAX_DOCUMENT_DOWNLOADS`。解析在独立 API Python 子进程串行运行，默认 600 秒、2 GiB RSS、EPUB / Office 压缩包展开 256 MiB，分别由 `AUDIO_INTEL_DOCUMENT_PARSE_SECONDS`、`AUDIO_INTEL_DOCUMENT_PARSE_MEMORY_BYTES`、`AUDIO_INTEL_DOCUMENT_ARCHIVE_BYTES` 配置。

SQLite v11 引入导入与检查点表，保留历史任务、序号和声音库。跨版本升级请依据[升级备份范围](UPGRADE.md#upgrade-backup-scope)合并所有中间版本的变更要求。全局任务列表与 SSE 仅含摘要；文档正文保存在任务输入快照，不进入全局事件。浏览器仅在 sessionStorage 保存导入 ID、分段配置和选择，不保存正文或音频；关闭会话、退出登录或移除文档后清除该草稿。声音设置沿用原有偏好保存规则。

English: Document TTS accepts EPUB, TXT, Markdown, text PDFs, DOCX, XLSX and PPTX independently of the ordinary 50,000-character TTS limit. Review extraction warnings, choose structural or length segmentation, select sections, and reuse existing voice controls. Synthesis uses the existing queue and writes incremental section MP3 files with durable verified checkpoints. Manual retries reuse complete sections. ZIP64 and packet-remuxed MP3 downloads stream directly without an additional server export file; batch downloads restart from the beginning, while individual artifacts support Range. The local OpenAPI includes bilingual contracts and the executable Python client above supports preview, submission and bounded streaming downloads. Schema v11 introduced imports and checkpoints. Follow the [upgrade backup scope](UPGRADE.md#upgrade-backup-scope) for all intervening releases.


## 网页合成工作台 / Browser workspace

语音合成页使用位置固定的“文本合成／文档合成／任务与结果”三个页签。文本和文档共享合成设置：桌面采用内容区与 340 px 设置栏，小于 1200 px 时设置位于内容下方并可展开。提交按钮独占布局空间，不覆盖内容。两种输入页不展示历史音频；试听与下载统一进入“任务与结果”。

文档分段列表宽屏每页 20 项、小屏每页 10 项，选择跨页保留。正文预览和导入管理使用可访问弹窗；正文按页获取，关闭阅读窗口后恢复焦点及列表位置。切换三个页签保留文本草稿、文档选择、分页位置与声音设置。

提交后保留当前编辑页，并选中本次任务；“查看本次任务”定位提交返回的任务 ID。结果页展示最近 5 个合成任务及较早的选中任务，桌面采用列表与详情两栏，小屏采用任务选择器。排队、运行、失败及取消任务展示各自状态，成功后展示结果，不使用其他任务的旧音频替代。后续进度更新不会抢走用户选中的任务；列表与详情提供独立的加载、错误和重试状态。可直接确认取消或重试当前任务，「全部任务」打开完整历史。

生成中的文档会显示已完成的分段数。打开「选择试听分段」即可切换任一已生成的分段，使用「播放」或「下载此段 MP3」。新完成的分段会自动加入列表，页面刷新进度时保留当前试听。失败或取消后仍可试听已完成的分段，也可从任务标题旁重试。

### 整本下载与选段 / Whole-book downloads

1. 打开已成功的文档任务，在「整本下载」旁点击「选择分段」。默认勾选这个任务实际合成的全部分段。
2. 取消不需要的分段，例如前置正文和目录。可按名称搜索，使用「全选匹配项」或「取消匹配项」批量调整，其他勾选保持不变。至少保留一个有声分段。
3. 如果任务保留了单独的参考书目或索引，默认勾选「包含仅供阅读的参考资料」。取消后，这些资料会从整本 HTML 中移除。该选项不影响 MP3。
4. 点击「应用选择」，核对已选数量、时长和预计大小，再下载 MP3 或离线 HTML。可选原版或 32 kbps 轻量版。轻量版按次使用 CPU 转码并直接发送到浏览器。CLI 的整本下载模式可加 `--quality compact`。

所选分段按原书顺序合并，允许不连续或只选一段。下载选项只在当前任务结果页临时保留，刷新页面或切换任务会恢复全选。原任务、合成草稿、在线阅读、试听与分段下载范围保持不变。选段无需重新合成。

In a successful document job, click **Choose sections** under whole-book downloads. All synthesized tracks start selected. Search by title to change only matching items, keep at least one audio section, then choose **Apply selection**. Check the duration and estimated size before downloading original or compact MP3 or HTML. The server joins the selected tracks in book order. Separate read-only references are included by default in HTML and can be unchecked. Reloading or switching jobs resets the download selection. The saved job, draft, online reader, preview and chapter downloads keep their existing scope. See the [API example for an existing job](API.md#选段下载--download-selected-sections).

也可以直接从已有的成功任务下载。用任务详情中的 `result.document.sections[].id` 替换示例 ID。重复指定 `--download-section-id` 可选择多段，省略则下载全部。此模式不提交新任务。

To download an existing job without synthesizing again, supply its job ID and repeat `--download-section-id` for the tracks to keep. Use `--omit-read-only` to leave out reference-only sections in HTML.

```sh
.runtime/api/bin/python scripts/tts_document.py --job-id "$JOB_ID" \
  --download-mode html_complete --download-section-id "$SECTION_ID" \
  --omit-read-only --output selected.html
```

「按分段下载」提供当前分段的 MP3 音频或 HTML 听读网页，也可下载本次合成的全部分段，每段一个文件，打包为 ZIP。分段下载使用原版音质。

结果包含章节选择、播放器、单段下载、完整 MP3 和分段 ZIP，沿用原有流式下载及错误处理。离开结果页暂停播放，返回保留所选任务及章节。恢复默认配置重置合成参数、指令及当前声纹样本的自定义参考区间，不清空文本、文档草稿或切换页签；移除文档使用文档区的明确操作。文档草稿继续使用现有 sessionStorage，TTS 参数沿用现有存储；页签和折叠状态仅保存在当前页面内。

English: The synthesis page has three fixed tabs: Text, Document, and Tasks & results. Both input types share one settings panel (a 340 px desktop sidebar, expandable below the input under 1200 px). Submission controls occupy their own layout space. Document selection persists across pages (20 sections on wide screens, 10 on smaller screens); text previews and import management use accessible dialogs. Switching tabs preserves drafts, section selection, pagination and voice settings. Submitting retains the editor and selects the accepted task; View submitted task opens that exact task. Results show five recent synthesis tasks plus an older selected task, with a mobile task picker. Pending and unsuccessful tasks show their own status rather than another task’s audio. List and detail loading, errors and retries remain distinct. Cancel or retry the selected task in place, or open All tasks for the full history. Playback and downloads share the existing streaming APIs; leaving results pauses playback and retains the selected section. Restore defaults resets synthesis settings, instructions and the current voiceprint sample’s custom reference range, preserving text, document drafts and the current tab. Existing draft/preference storage lifetimes remain unchanged; navigation and expansion state are page-local.

### 文档来源、分段与阅读

“上传新文档”从本地上传新文件；“已导入文档”打开可复用的导入列表；“取消使用当前文档”仅清空当前文档草稿和分段选择，不删除导入文件。浏览或关闭导入列表不会清空草稿，当前文档标记为“当前使用中”。上传失败或取消上传保留原草稿，服务接受新导入后才切换到新文档；新导入解析失败时可重试。

“优先按文档结构”的“备用分段目标字数”仅用于无可靠结构的全文或章前正文，完整章节不受此目标限制；“按目标字数”尽量在自然边界附近切分，实际长度可超过目标。预览摘要显示已经应用的实际切分方式，尚未点击“重新分段”的参数不会改变摘要。重新分段会重新选中全部分段。每段明确区分“结构分段 · 文档目录／文档标题／工作表／幻灯片／文档文件边界”和“字数分段 · 段落边界／句末边界／换行边界／词边界／剩余正文”，强制切分保留核对提示。

桌面左侧文档卡片与右侧合成设置对齐，分段列表利用剩余高度独立滚动，底部分页保持可达；低屏高或长提示展开时允许外层滚动。小屏维持页面自然纵向滚动。正文预览通过 TAB 切换“原文换行／连续阅读”，通过“上一页／下一页”翻页；默认使用“原文换行”，保留提取文本的换行和空白；PDF 中的短行会如实显示。“连续阅读”仅在显示时合并单换行、保留空行分段，不修改提取文本、分段偏移、任务快照或合成输入。正文仍按最多 4000 字符分页读取。同一阅读弹窗内翻页、切换分段保留显示模式；切换显示模式保留分段和页码、正文滚动回顶部；关闭后恢复默认原文模式，并恢复列表焦点及位置。

导入列表每页 20 条，批量勾选跨页保留；“全选本页可移除文档”仅影响本页，当前合成文档与待移除勾选分别标识。解析完成或失败的文档可移除，等待解析／正在解析的文档不能移除。单项和批量移除均显示文件清单并要求应用内确认；包含当前文档时明确提示将清空其草稿。移除逐项执行并报告已移除、已不存在和失败项，失败项保留供重试，变为解析中的项取消勾选。删除结果与列表刷新错误分别显示。已提交任务及其音频不受导入移除影响。关闭列表会清除批量勾选，不会清空当前合成草稿。

文档草稿继续使用原有 sessionStorage 生命周期；批量勾选和阅读显示模式仅保存在各自弹窗的临时内存中。TTS 参数存储、正文提取与音频合成契约均保持不变。

English: Upload new document imports a local file; Imported documents reuses or removes existing imports; Stop using this document clears only the current draft and section selection. Browsing the library, cancelling an upload, or an upload failure preserves the draft. Structural segmentation labels its character target as a fallback and explains the applied split strategy. Each section identifies both the strategy and the boundary used. Desktop lists fill the available panel height with reachable pagination; mobile uses natural page scrolling. The reader defaults to Original line breaks, with an optional Continuous reading view that collapses single line breaks and retains blank-line paragraphs without changing synthesis text or offsets. Text remains paginated at up to 4000 characters. Display mode persists while navigating within one reader and resets on close. Imported documents support selection across 20-item pages, page-only select-all, and confirmed removal with individual outcomes and retryable failures. Active imports cannot be removed. Only removal of the current import clears its draft; submitted jobs and audio keep independent snapshots. Bulk selection resets when the library closes. Draft sessionStorage lifetime and TTS preference storage remain unchanged; bulk selection and reader mode are temporary in-memory state.

## 办公文档

三种 Office 格式使用同一套原生 API，无需转换为长字符串或绕过普通 TTS 的 50,000 字符限制。示例：

```bash
BASE_URL=${AUDIO_INTEL_BASE_URL:-http://127.0.0.1:20810}
.runtime/api/bin/python scripts/tts_document.py report.docx --base-url "$BASE_URL" --preview-only
.runtime/api/bin/python scripts/tts_document.py data.xlsx --base-url "$BASE_URL" --preview-only
.runtime/api/bin/python scripts/tts_document.py slides.pptx --base-url "$BASE_URL" --device cpu --output slides.zip
```

- DOCX 按正文顺序读取段落、超链接显示文字和表格；支持自定义标题样式及继承的大纲层级。自动目录、页眉页脚、批注和图片不进入朗读；修订按最终正文读取，删除内容不朗读。过长（超过 100 字）或以中文句号结束的标题样式段落按正文保留并提示，避免误用样式把分析正文切成章节。手动设置的其他标题仍以预览为准。
- XLSX 自动模式以非空可见工作表分段，按工作簿顺序读取。正式表格或多个短文本单元格组成的加粗表头用于“表头：值”的逐行朗读；无可靠表头的区域保留首行，以键值或顺序文本读取。合并单元格只读取锚点，合并表头关联其覆盖列。隐藏工作表、行和列，以及批注和图形不朗读，并给出警告。
- Excel 公式读取最后保存的缓存结果，不重新计算，也不加载外部工作簿。百分比、小数位、千位分隔、前导零及常见日期/时长按格式呈现；不支持的自定义数字格式保留原始值并提示。公式缺少缓存时正文标记“公式结果缺失”，警告定位到工作表和单元格，请在表格软件中重新计算并保存。缓存可能过时，应在导入前确认源文件已更新；正常的空字符串公式结果不会误报缺失。
- PPTX 自动模式以有正文的可见幻灯片分段，按页面从上到下、同行从左到右读取文本框、组合形状和完整表格；使用标题占位符或顶部文字命名，并保留原页码。讲者备注、隐藏页、页码与页脚占位符不朗读；图片、图表和纯图片页提示无法提取正文。
- Markdown 的导出引用控制标记会清除，普通引用文字保留。PDF 只定向归一化康熙部首兼容字符，书签仍优先于保守的标题检测；“数字｜标题”可作为分段依据，连续重复标题不会重复切段。

Office 解析只安装在 API 环境，采用固定版本 python-docx、openpyxl 和 python-pptx；不需要安装 Office 或 LibreOffice。Excel 流式遍历实际存在的单元格，避免稀疏表格的巨大空白范围。压缩包先校验成员数、展开大小、类型、重复成员、路径及 XML DTD/实体，再进入受时间和内存限制的独立解析进程。

DOC/XLS/PPT 等旧版二进制格式需先另存为 DOCX/XLSX/PPTX；加密 Office 文档需先解密。PDF 可直接打开且允许提取文本或辅助读取时可导入。图片/OCR、图表含义和宏执行不属于文本提取范围。新导入使用解析版本 2，已有版本 1 文档正文及未受空白合并影响的预览修订、分段 ID 保持稳定；Office 格式支持沿用已有任务契约，未引入数据库迁移。

English: Office files share the native document import, preview, job and streaming download APIs. Word preserves body/table order and custom outline styles while omitting automatic TOC duplication. Excel reads visible sheets and sparse physical cells, pairs headers with row values, and formats saved formula caches; missing results are explicitly marked without recalculation. PowerPoint reads visible slide text/tables in geometric order, excludes speaker notes, and warns about image-only pages. Review warnings and text before synthesis. Legacy binary Office files require conversion; OCR is not included. Existing parsed snapshots and task contracts remain compatible.


## 导入管理、重试和浏览器草稿

导入默认永久保留，管理列表每页 20 项。文件名、状态和格式筛选覆盖所有导入，切换筛选时保留已选记录。API 列表仍返回数组。`storage_bytes` 包含源文件、解析 JSON、保留图片和日志。删除进行中的解析或快照复制返回 409。已提交任务持有独立快照。

上传失败保留当次文件及幂等键，重试同一请求；重新加载页面后若文件对象丢失，需要重新选文件或从管理列表使用已导入的文档。失败解析使用 `POST /api/v1/tts/document-imports/{identifier}/retry` 重新排队（202），不要求幂等键；非失败状态和源文件缺失为 409，准入不足为 429。CLI 可用 `--list-imports`、`--import-id ID --retry-parse --preview-only` 管理和复用导入。

新上传在读取正文前鉴权和预留空间，逐块写入数据目录，不经整文件缓存和复制。文件字节上限由能力声明，multipart 附加开销最多 1 MiB；超限返回 413，失败/断连清理临时文件。没有 Content-Length 的上传也受限。

草稿仍使用 `sessionStorage`，在当前标签页内保存导入标识、预览修订、切分和朗读设置、已选段、可唯一匹配的正文校验值及是否全选。重新分析会清除绑定旧解析的范围纠正。原来全选时，新预览自动选中所有可朗读分段，包含新增章节。原来没有选择时继续留空。部分选择在预览修订相同时按分段 ID 恢复，修订变化后仅恢复正文唯一匹配且仍可朗读的分段。

全选或原选择全部恢复后可直接启动合成。仅恢复部分选段时，点击「前往核对选段」，检查列表后点击「确认选段」。没有匹配项时请重新勾选。重新分析不会自动启动任务。主动重新切分会选中可朗读的新分段。使用旧预览修订提交会返回 409。

正文预览优先在段落、页或注释边界分页，也可按页码、标题和文字定位。PDF 页码定位使用从 1 开始的文件物理页，计入封面和前言。原书的印刷页码可在正文保留的页眉、页脚中查看。图片按来源位置加载。解析提醒聚合同类问题并链接到对应的 PDF 物理页。

任务章节 API 使用稳定的类型化结构：`index` 为原文分段编号，`position` 为所选任务内顺序；`start/end` 及其 `start_offset/end_offset` 别名、`char_count/basis` 来自快照，状态和音频来自检查点。浏览器下载错误在页内显示并可再次点击下载；429 展示等待时间，401 返回登录流程。开始传输后的状态和中断由浏览器下载管理器显示。

文档页面与短文本页面共享设备能力处理：没有可用 GPU 时显示 CPU 及原因，提交使用界面显示的设备；API 客户端显式指定不可用 GPU 仍返回 503，不在后端静默降级。

## 章节波形 / Section waveforms

每章音频完成后预先准备最多 240 个均匀时间峰值，与单段文本和有序序列共用波形计算和播放器。历史章节首次查看时补算。长音频分块读取，缓存每段仅几 KB，不保存额外音频副本；流式 ZIP 和完整 MP3 下载保持原有机制。

结果页只读取当前章节、或进入可见区域的序列项波形。加载或失败时仍可播放、下载，并可重试波形；切换章节不会沿用上一章的图形。浏览器仅使用最多 64 项内存缓存，退出登录时清空，不新增持久化存储。旧章节产物中的按文本块计算的 `waveform` 字段保留兼容；准确的均匀时间波形通过统一音频产物接口读取。

Each section receives up to 240 uniformly timed peaks after audio generation, sharing the algorithm and player with single-text and ordered-sequence synthesis. Historical audio is backfilled on demand using bounded streaming reads. Only visible audio waveforms are fetched; loading or failure does not block playback or download. The browser keeps at most 64 entries in memory, clears them on logout, and adds no persistent storage. Legacy chunk-based artifact peaks remain for compatibility; the shared artifact waveform endpoint supplies accurate time bins.


## 声纹参考区间

文本与文档合成共用声纹参考设置。默认自动使用样本开头，最多 15 秒；选择声纹库样本后，可通过“高级 · 参考区间”打开波形弹窗，从任意位置选择 3～30 秒，试听并查看对应文字。边界向内对齐到完整词，实际有效时长不足 3 秒时需要扩大选区。

“应用区间”按样本保存在当前浏览器；取消不保存。自定义模式下的“改用自动截取（最多前 15 秒）”只清除当前样本的区间。顶部“恢复默认配置”重置当前合成设置及当前使用的声纹样本区间，其他样本的记忆保留。上传/录音参考保持原行为。

API 和 CLI 参数见 [API：手动声纹区间](API.md#manual-voiceprint-reference-ranges)。文档所有章节使用同一份参考快照和区间；任务结果回显实际使用起止时间、时长与文字。

## 异常生成保护

每个实际送入模型的内部文本块都有保守生成预算，模型未自然结束时不发布该块音频。仅异常块以原音色和参考样本单独重试，最多额外 3 次；异常文档块可按句或条目拆分，明确的目录长点线仅在重试时清理，标题和页码保留。正常章节不因此重新生成。

重试中显示“正在重试异常语音”，结果可显示“已自动恢复 N 处”。某块次数耗尽后记录待补位置，继续生成其他片段；任务结束时若仍有缺口则标记失败，并保留已完成章节和可复用片段；质量重试与原有资源故障重试分别计数。完整 MP3 只使用已完成章节，因此不会混入被保护机制拒绝的音频。保护摘要缺失的旧章节不能视为已检查。

参考音频区间、采样参数和声纹克隆模式保持不变。保护针对异常延长及无效波形，不等同于所有发音、网址读法或听感问题的自动质检。

### 复核正常生成开销

使用 TTS 专用 Python 运行 `scripts/benchmark_tts_generation_guard.py --cases-json /path/cases.json --device gpu`。案例文件是数组，每项使用 `model`、`voice_mode`、`language`、`speaker` 等正常请求字段，并以 `texts` 数组指定同批文本，例如：

```json
[{"name":"中文对照","model":"qwen3-tts-0.6b","voice_mode":"preset","language":"Chinese","speaker":"Vivian","texts":["你好，欢迎收听今天的节目。"]}]
```

脚本预热后交替比较相同种子的原始调用和保护调用，输出音频哈希、耗时、显存及恢复次数；默认写入独立临时目录。GPU 测试共享原有 GPU 锁，检测到生产任务时停止。正式回归应使用至少 30 组配对案例；CPU 可通过 `--device cpu` 单独验证。该工具不向生产队列提交任务，不更换模型或公开采样参数。

## 辅助文本与自然停顿 / Narration annotations and pauses

新解析保留完整提取正文，并记录辅助文本和语义边界。当前朗读规则默认跳过八类已识别的辅助文本：页码、脚注／引用标记、脚注正文、重复页眉页脚、目录点线与定位页码、可见网址、参考书目和书末索引。可在「朗读处理」里取消勾选想听的类别。浏览器预览和 HTML 保留所选分段的文字。连续阅读把页码移至段后辅助标记，引用显示为上标，脚注正文显示为注释。原文换行模式在原有位置标明不朗读内容。

有声书 HTML 按相同的八类标记排版。引用号使用较小的上标。脚注正文保留在原文附近，全段跳读的注释可用「原书注释」展开。页边文字、目录定位码和网址使用次要样式，资料来源和索引采用紧凑排版。标记和脚注随阅读字号缩放。

可核对的 EPUB 脚注引用可以跳转到原书注释并返回。独立分章 HTML 会附上该章引用的跨章注释。PDF 使用页内布局证据核对页眉页脚、多栏正文和插图顺序。可确定的公式上下标按公式显示并保留在朗读计划中。

对于无书签的文本 PDF，自动分章可采用印刷目录中的可靠内部链接，或通过印刷页码与正文标题的一致性核实的目录项。EPUB 目录按原书锚点定位，章节标题和目录文字允许有排版差异。

English: Audiobook HTML styles all eight narration annotation categories. References appear as small superscripts, and fully skipped note bodies can be expanded in place. Verified EPUB references link to their notes, including in standalone chapter HTML. PDF layout evidence guides the reading order of margins, columns and illustrations. Verified formula scripts are rendered as superscripts or subscripts and included in narration plans.

PDF 页码需要页边位置和相邻页面编号规律等证据。引用标记需要引用关系等依据。默认朗读普通数字、金额、日期、列表、表格和无法可靠分类的参考文献条目。可通过 API 纠正识别结果。文本 PDF 的排版折行和跨页续句连接。真实段落与标题由结构或保守布局证据确定。扫描 PDF 仍需先做 OCR。

新文档默认开启自然停顿：段落增加约 350 ms，章节增加约 700 ms，标题与正文之间增加约 350 ms；长段落内普通生成块保留 180 ms 间隔。重合边界不累加，换页本身不增加段落停顿。这些是新增静音量，模型自身的停顿仍保留。关闭自然停顿恢复原有分块间隔，不关闭辅助文本过滤。跨章节音频文件的停顿写入前一文件末尾，整本最后不补停顿，完整 MP3 下载不重复添加。

[所有声音克隆入口](API.md#voice-clone-reference-flow)都会在生成前给参考音频的内部编码补上两帧（160 ms）静音，减少参考尾音被带到下一段开头的情况。生成和解码共用这份在内存中准备的参考，输出时连同参考一起移除补入的静音。原始声纹、参考区间和设置的段间停顿保持不变，正文首字和语气词不做裁剪。新合成的语速和时长可能变化。已有音频保持原样，如需应用此处理，请新建合成任务。

[All voice cloning paths](API.md#voice-clone-reference-flow) append two frames (160 ms) of silence to the in-memory reference codes before generation to reduce carryover into the next chunk. Generation and decoding share this reference. The decoder removes the padding with the reference, leaving the start of speech and any interjections intact. The voice sample, reference range and configured pauses stay the same. Pace and duration can vary. Submit a new job to apply this processing to an existing book.

`POST .../document-imports/{id}/preview` 接受可选的 `narration_options` JSON 对象；`POST /api/v1/tts/document-jobs` 使用同名 JSON **字符串表单字段**。两次调用使用相同选项及返回的 `preview_revision`。能力接口 `tts.document_jobs.narration` 公布类别、默认值、版本及纠正数量上限。

```json
{
  "skip_enabled": true,
  "skip_kinds": ["page_number", "note_reference", "note_body", "running_header_footer", "toc_locator"],
  "natural_pauses": true,
  "analysis_revision": "从预览或正文接口取得的版本",
  "overrides": [
    {"start": 10, "end": 14, "action": "speak"},
    {"start": 80, "end": 82, "action": "skip"}
  ]
}
```

`overrides` 仅供 API，最多 1,000 项；使用完整提取原文的 Unicode code point `[start,end)` 偏移，**不是 UTF-8 字节或 JavaScript UTF-16 下标**。显式纠正优先于自动规则。必须绑定 `analysis_revision`；非法、越界、重叠或未知字段返回 422，过期版本返回 409。前端无此精细纠正编辑器。预览返回 `spoken_chars`、`speakable`、`annotation_counts`；正文分页返回相交的完整 `annotations` 范围和窗口内 `boundaries`，偏移始终是全局原文位置。过滤后没有可朗读正文的章节不能提交。选项变化改变预览版本和幂等请求指纹；只改变朗读选项不改变章节 ID。

旧导入显示 `analysis_required`，仍能按旧规则合成。点击“重新分析文档”，或发送带 `Idempotency-Key` 的 `POST /api/v1/tts/document-imports/{id}/reanalyze`，复用保留的源文件生成新解析；首次接受 202，同键重放 200，活动解析冲突 409，准入受限 429。分析期间不能新建该文档任务。失败保留上次成功解析，`metadata.reanalysis_error` 提供可重试错误；源文件缺失需重新上传。成功后须重新预览。

已有朗读规则但解析较旧的 PDF 和 EPUB，预览会返回 `analysis_stale: true` 并提示解析版本。需要更新时，在「朗读处理」里选择「重新分析文档」。新版保留 EPUB 的上下标展示。印刷页码跳号和暂时无法可靠裁出的扫描图表会在预览中标示原书 PDF 页。

新任务保存 v2 内部快照，包括原文、标记、设置和确定的生成块／停顿计划；现有结果契约保持兼容。重试使用任务快照及已完成章节，不重新读取文档库，不将新规则应用到历史任务或音频。网页文档草稿增加朗读选项并升级到 v3，仍使用同一 `sessionStorage` 键与原有保存／清理期限；不新增长期浏览器偏好。

```bash
BASE_URL=${AUDIO_INTEL_BASE_URL:-http://127.0.0.1:20810}
# Reanalyze a retained import and inspect the new preview.
.runtime/api/bin/python scripts/tts_document.py --import-id IMPORT_ID --reanalyze --preview-only --base-url "$BASE_URL"
# Supply API-only corrections from UTF-8 JSON; use current analysis_revision.
.runtime/api/bin/python scripts/tts_document.py --import-id IMPORT_ID --narration-options options.json --base-url "$BASE_URL" --device cpu
# Explicit opt-outs for a newly imported document.
.runtime/api/bin/python scripts/tts_document.py book.pdf --no-skip --no-natural-pauses --base-url "$BASE_URL" --device cpu
```

English: New imports retain the complete extracted source and skip all eight recognized auxiliary categories by default, including bibliography and index. Clear a category to read it aloud. Ordinary numbers and material without a reliable classification remain in the narration. The browser offers category checkboxes and a natural-pause toggle. Source-range overrides are API-only and bound to the analysis revision. PDF layout wraps and page continuations are distinct from paragraph breaks. Natural pauses add 350 ms at paragraphs and 700 ms at chapters, with ordinary chunk gaps of 180 ms. Reanalysis uses the retained source and preserves the last successful parse on failure. Snapshot v2 freezes the narration plan for playback and retries. Draft storage remains session-scoped.

在文档工作区，「调整分段」与「朗读处理」并排显示。已解析文档可在朗读设置底部重新分析，旧版文档可通过「启用朗读处理」进入。设置中显示整份文档识别到的数量；选段栏与提交区显示所选片段的原文及朗读字符数。连续阅读中的「原书第 … 页」指文档页码，预览翻页按当前分段的文本窗口计算。

The document toolbar opens segmentation and narration settings in separate dialogs. Narration settings show document-wide detection counts and provide reanalysis. The selection and submission summaries count only the selected sections. Source page labels in continuous reading refer to the original document.

### 有声书 HTML

在线阅读和整本 HTML 会把可靠识别的 EPUB 或 PDF 原封面放在书名大标题之前，点击可放大。即使取消勾选前置正文或只下载中间一章，整本下载仍保留封面。浏览器标签页可使用内嵌的封面缩略图，文件管理器中的 HTML 文件图标由操作系统决定。论文、纯文本或无法确认封面的旧书直接从标题开始，正文插图仍在原位。旧任务可用任务保留的图片或原件识别封面，重新下载即可更新已有文件，无需重新合成。

When a reliable original EPUB or PDF cover is available, the online reader and whole-book HTML show it before the title and embed a thumbnail as a browser tab icon. File manager icons depend on the operating system. The cover stays even if you exclude the preface. Both MP3 qualities include the artwork as an ID3v2.3 front cover (APIC). If the original cover cannot be verified, HTML starts with the title and MP3 downloads omit the picture. Download the book again to use the assets retained by an older job.

在成功的文档任务中点击「打开有声书」即可在线听读。下载完整 HTML 可离线跨段连播，分段 HTML ZIP 中每个文件都含本段音频，当前分段也可单独下载。手机需使用支持脚本和音频播放的浏览器打开文件。长书可解压 ZIP 后逐章打开。删除任务后在线页失效，已下载文件仍可独立使用。新合成分段使用采样边界高亮，历史录音支持章节定位。续听位置和倍速保存在当前浏览器的本地存储，清除网站数据会清除进度。「更多」可直接跳到上一片段、重播本片段或跳到下一片段。整书可跨章节跳转，缺少时间索引的历史录音按章跳转。

多章有声书点击章节名右侧的「本章剩余」或「全书剩余」即可切换进度条和剩余时间的范围，播放不会中断。全书进度覆盖当前书籍实际包含的音轨，跳过仅阅读章节。拖动可跨章定位，剩余收听时间随倍速更新。首次默认本章，选择随续听位置保存在当前浏览器本地存储中，清除网站数据后恢复默认。单章文件及缺少有效章节时长的历史任务只显示本章进度。重新打开在线阅读器或重新下载完整 HTML 即可使用。

Click the remaining time next to the chapter title to switch the seek bar and speed-adjusted time between Chapter and Book. Book mode seeks across narrated chapters. The reader stores this preference with the resume position in local storage, defaulting to Chapter.

### 手机离线连播与续听 / Mobile offline playback

将原版或轻量版完整 HTML 保存到手机本地，用允许脚本和音频播放的浏览器打开。文件内已包含播放器、正文和音频，播放无需联网。支持 MP3 连续缓冲的浏览器按需准备后续音频，换章时沿用同一个播放源。通常向前缓冲约 120 秒，保留约 30 秒已播音频，空间不足时缩小缓冲。部分 iPhone 浏览器使用 Managed Media Source 时会禁用远程播放。浏览器不支持或初始化失败时自动改为逐章播放，最多提前准备下一章的 4 MiB 数据。锁屏、省电策略、系统回收页面或其他应用接管声音仍可能中断播放，此时回到页面点「继续」。重新下载完整 HTML 即可更新旧书，无需重新合成。

在线和离线有声书在点击「从这里听」、松开进度条或使用跳播、重播、返回操作时，立即记录目标章节和章内时间。音频就绪后跟随实际播放位置。翻目录、搜索和滚动只用于浏览。刷新页面后，播放器保持暂停，优先回到续听位置并在有时间索引时高亮正文。点「继续」即可播放。首次打开带目录锚点的链接仍可按链接定位。

全选并保留仅阅读资料时，整本 HTML 沿用原有续听记录。选择部分分段或去掉已有的仅阅读资料时，播放器按本次导出内容分别记录进度，避免覆盖完整版位置。原版和轻量版使用相同的选段规则。浏览器仍可能按本地文件路径隔离存储。

The full edition keeps its existing resume key. A different set of tracks or the removal of available read-only material gets a separate position, so a shorter edition can be played independently. Browsers may also isolate local storage by file path.

播放器不改写下载的 HTML，也不主动将音频保存到浏览器持久存储。浏览器仍可能自行使用临时文件。正常播放约每 5 秒保存一次简短的续听记录，连续播放一小时约 720 次。另在明确跳转、暂停、修改偏好、切到后台、离开页面或整书播完时尝试保存，跳过相同记录。系统强制关闭可能丢失最近的位置。浏览器拒绝本地存储时，播放器会提示手动记下进度，仍可正常播放。移动或重命名本地文件、换浏览器、无痕浏览或清除网站数据可能影响续听。

Complete HTML files include all audio for offline playback. Compatible browsers buffer across chapters with a single media source. Others fall back to chapter playback. Managed Media Source can disable remote playback. Device suspension and audio interruptions may require Resume. When browser storage is available, the player saves a small position record about every 5 seconds during playback (roughly 720 times per hour). It also saves on pause, preference changes, hiding, exit or completion. Identical records are skipped. Browser-managed temporary storage may still be used.

Online and downloaded readers immediately save the chapter and time when you start from a paragraph or commit a seek, including jumps, replays and undo. Browsing and searching leave playback progress intact. Reloading opens the saved passage paused, even if the address still contains an older chapter link. Press Resume to listen. If the browser blocks storage, note your position manually. Download existing books again to update the embedded player without generating new audio.

### 阅读操作 / Reading controls

阅读器支持全文搜索、插图放大、目录定位和打印。使用 Tab 可跳到播放器或进入每章的朗读片段，再用方向键在片段间移动。选择目录中的一章后，可从所选位置开始播放。听完整本后，播放器提供「重听」。整本 HTML 和分章 ZIP 的预计大小包含文字、图片和内嵌音频。

- **使用新版阅读器**。重新打开已完成任务的有声书，或重新下载 HTML。播放器使用任务已有的音频和时间索引，旧录音中读过的注号仍会听到。
- **更新已导入的原件解析**。在「朗读处理」里选择「重新分析文档」。解析完成后查看正文和辅助文本，按页面提示核对选段。
- **更新朗读音频**。用确认后的选段和新版朗读设置提交新的文档合成任务。新任务按当前预览生成音频。

同一受鉴权下载接口支持 mode=reader（在线页面）、html_complete、html_sections 和 html_section，最后一种需传 section_id。CLI 可用 `--download-mode html_complete --output book.html`。导出时分块读取已有 MP3 并直接发送，服务器仅额外保存朗读时间索引。

提交合成时选中全部可朗读分段，任务会保留独占分段且整段跳读的参考书目和索引。下载时即使只选部分音轨，整本 HTML 也默认包含这些仅阅读章节，按原书顺序排列，可搜索和打印。仅阅读章节计入 HTML 大小估算，不生成音轨。分章 ZIP 仍会单独附上 `reference-material.html`（如有）。单章下载仅保留本章范围内的资料。

EPUB 的内嵌位图和插页，以及 PDF 中可定位的位图、独立矢量图和插图页，在在线和离线 HTML 中随正文显示。PDF 已绘入插图的字样随原图显示，能确认属于插图的文字层或 OCR 不再重复进入正文和朗读。普通图题及邻近段落仍进入朗读。引用号按字形及来源编号识别。扫描原件缺少可靠的脚注标记时，系统保留提取文本，并在能识别分章尾注时提示核对。除独立封面外，整本 HTML 保留所选内容对应的图片，离线也可查看。

为选定的历史任务补图或更新排版时，按维护流程停服，传入实际数据目录下的任务路径。先运行 `--dry-run`，确认保留的 EPUB/PDF 原件可复现已保存的正文 SHA-256，并核对图片数量、目录和注释识别结果。

```bash
.runtime/api/bin/python -m scripts.backfill_document_images --dry-run data/jobs/JOB_ID
.runtime/api/bin/python -m scripts.backfill_document_images --presentation-only data/jobs/JOB_ID
```

运行第二条命令前，先备份目标任务已有的 `reading/document-presentation.json`。`--presentation-only` 仅更新该排版附件，包含目录、注释、公式样式和经过核实的位置调整。默认补图更新 `reading/document-images.zip`，使用 `--include-presentation` 可同时更新两个附件。按实际选项备份将被覆盖的附件。恢复服务后重新下载 HTML 验收。

English: Reopen or download a completed audiobook to use the current reader with its saved audio and cue times. To apply updated narration rules to audio, reanalyze the import, review and confirm the sections, and submit a new job. For backfill, stop the service and run `--dry-run` against the job in your configured data directory to verify the historical text hash. Back up the reading attachments that the selected mode writes. `--presentation-only` writes `reading/document-presentation.json`. The default mode writes the image bundle, and `--include-presentation` adds the presentation attachment to that backfill. Use `.runtime\api\Scripts\python.exe` on Windows.

### 英文句间空白 / English sentence spacing

新任务将多句合并为一个生成块时保留原有句间空白，空白计入字符上限。历史文档重试复用已保存的朗读计划；若旧计划已粘连英文句子，可从原导入重新预览并创建新任务，得到按修正规则生成的音频。旧任务及其可下载章节仍可访问。

New jobs preserve whitespace between sentences packed into the same chunk. To apply this correction to a book with a previously saved narration plan, preview its retained import and submit a new document job.

### 朗读规则 v2 与重复文档

朗读规则 v2 增加了 `running_header_footer`、`toc_locator`、`bibliography` 和 `book_index` 四类识别。当前默认勾选以能力接口为准。PDF 可直接打开且允许文本提取或辅助读取时可导入。

上传前按文件字节计算 SHA-256。文件改名后仍可复用已有记录，重新解析只访问服务器保留的原件。在[命令行](#命令行--command-line)示例的预览命令末尾加上 `--reanalyze` 即可重新分析。

有声书顶栏可调整字号（80%～200%），点击百分比恢复默认。点击底栏倍速可在 0.5×～3.0× 间按 0.1× 调整。慢放默认保持音高，若人声发颤，可勾选「慢放时让声音更低沉」试听。字号、倍速和慢放选择随当前浏览器的续听设置保存。旧倍速就近取到十分位。历史任务重新下载 HTML 即可使用。

### 网址与片段恢复

新版朗读分析默认跳过可见网址。参考书目与网址可独立选择；旧导入可重新分析。CLI 的 `--narration-options` 文件可以传入 `{"skip_enabled":true,"skip_kinds":["url"]}` 以仅跳过网址。任务重试使用已保存设置。保留网址时，异常块可展开读出字符、符号与大小写；正文也可按句拆分恢复。每个原块共享三次额外调用。

未完成章节在任务私有目录保留已验证音频，重试只补缺失块。章节列表的 `missing_chunks` 记录缺失块的序号，从 1 开始编号。已完成章节可经鉴权接口 `GET /api/v1/jobs/{job_id}/document/sections/{section_id}/audio` 播放或下载，支持 Range。整书下载在任务成功后开放，可选择原版或 32 kbps 轻量版 MP3 和 HTML。
