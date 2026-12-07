"""Authenticated configuration, durable drafts and one remote-I/O worker."""
from __future__ import annotations

import asyncio
import json
import os
import time
import uuid
from contextlib import asynccontextmanager
from typing import Any, Literal

import httpx
from fastapi.exceptions import RequestValidationError
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.responses import JSONResponse
from fastapi import Depends, Header, HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator

from . import optimization_topics as topics
from . import optimization_provider as provider
from . import optimization_budget as calls, optimization_batch as batching
from . import optimization_packet_policy as packet_policy
from . import db, optimization_engine as engine, optimization_store as store, optimization_summaries as insights
from .optimization_packets import Processor as PacketProcessor
from .asr_speakers import speaker_update_lock
from .document_download import reader_lease, deletion_guard

TAG = 'Expression optimization / 表达优化'
_managers: dict[str, 'Manager'] = {}


class Connection(BaseModel):
    model_config = ConfigDict(extra='forbid')
    base_url: str = Field(max_length=2048, description="Chat Completions 基础地址，保留路径前缀；Ollama 示例 http://localhost:11434/v1 / Chat Completions base URL, retaining path prefixes; Ollama example http://localhost:11434/v1")
    use_proxy: bool = Field(False, description="使用服务端系统代理并遵循 NO_PROXY / Use server proxy settings and honor NO_PROXY")
    api_key: SecretStr | None = Field(None, max_length=8192, description='仅写入；省略沿用同地址密钥，空字符串清除 / Write only; omission retains same-endpoint key, empty clears it')

    @field_validator('base_url')
    @classmethod
    def url(cls, value):
        return engine.normalize_url(value)


class ModelConnection(Connection):
    model: str = Field(min_length=1, max_length=256, description="服务接受的模型 ID，可直接填写，无需先获取列表 / Provider model ID; manual entry does not require model discovery")
    extra_body: dict[str, Any] = Field(default_factory=dict, description='额外请求 JSON 对象，编码后最多16 KiB；不能覆盖工作流或鉴权字段，输出上限字段二选一 / Extra request JSON object, at most 16 KiB encoded; workflow/authentication fields are reserved and output limit fields are mutually exclusive')

    @field_validator('extra_body')
    @classmethod
    def extra(cls, value):
        return provider.validate_extra(value)

    max_output_tokens: int | None = Field(None, strict=True, ge=1024, description='单次最大输出 tokens，默认4096；与总窗口共同校验 / Per-call output ceiling, default 4096')
    context_length: int | None = Field(None, strict=True, ge=engine.MINIMUM_CONTEXT, description='客户端输入加输出预算（tokens），不设置或证明服务端窗口；默认16K / Client input plus output budget, not a server allocation; default 16K.')


class SaveConfiguration(ModelConnection):
    max_llm_calls: int = Field(calls.LEGACY_SETTINGS_LIMIT, strict=True, ge=1, le=2147483647, deprecated=True, description='旧客户端兼容设置，省略时保留原值。新优化按任务预估设限。 / Legacy settings value retained on omission. New runs use their own estimate.')
    enabled: bool = Field(False, description="启用需匹配已验证连接；关闭会暂停未完成优化 / Enabling requires a matching verified connection; disabling pauses unfinished optimization")
    verification_token: str | None = Field(None, description="验证接口返回的凭证，10分钟内有效，API重启失效；未变更的已保存验证配置可省略 / Token from verification, valid for ten minutes and invalidated by API restart; unchanged saved verified profiles may omit it")


class OptimizationModel(BaseModel):
    name: str = Field(description='服务返回的模型 ID / Model ID returned by the provider')


class OptimizationModelsResponse(BaseModel):
    models: list[OptimizationModel] = Field(description='可选模型列表，空列表不阻止手动填写模型 / Optional model list; an empty list does not prevent manual model entry')


class ConfigurationResponse(BaseModel):
    profile_id: str | None = None
    token_usage_mode: Literal['automatic', 'include_usage', 'unavailable'] | None = Field(None, description='合成验证观察到的 Token 回传方式 / Token reporting observed during synthetic verification, null for older profiles.')
    max_llm_calls: int = Field(calls.LEGACY_SETTINGS_LIMIT, deprecated=True, description='为旧客户端回显的配置值。请使用任务预估读取本次上限。 / Legacy settings value. Read the run estimate for the effective cap.')
    max_output_tokens: int = Field(4096, description='单次最大输出tokens，受总上下文限制 / Per-call output ceiling in tokens, constrained by total context')
    protocol: Literal['openai_chat_completions'] = Field('openai_chat_completions', description='只读协议标识 / Read-only protocol identifier')
    has_api_key: bool = Field(False, description='仅表示服务端是否已保存密钥，不返回密钥 / Whether a key is stored server-side; never the key itself')
    extra_body: dict[str, Any] = Field(default_factory=dict, description='已生效或本次验证使用的额外请求参数 / Effective or just-verified extra request parameters')
    structured_output_mode: Literal['json_schema', 'json_object', 'prompt'] | None = Field(None, description='合成验证选择的 JSON 输出方式；未验证为 null / JSON output mode selected by synthetic verification; null if unverified')
    base_url: str = Field(description='规范化的 Chat Completions 基础地址，未配置时为空 / Normalized Chat Completions base URL; empty when unconfigured')
    use_proxy: bool = Field(description='本连接的服务端代理策略 / Server-side proxy policy for this connection')
    model: str = Field(description='配置的模型 ID，未配置时为空 / Configured model ID; empty when unconfigured')
    enabled: bool = Field(False, description='表达优化是否已启用，验证本身不会启用 / Whether optimization is enabled; verification alone does not enable it')
    context_length: int | None = Field(None, description='客户端输入加输出预算，不是服务端实际窗口 / Client input plus output budget, not an allocated server context')
    model_context_length: int | None = Field(None, deprecated=True, description='历史兼容字段；新协议无法查询原生上限，新验证返回 null / Legacy compatibility field; new verification returns null because native context limits cannot be queried generically')
    observed_context_length: int | None = Field(None, deprecated=True, description='历史兼容字段；新协议不观测分配窗口，新验证返回 null / Legacy compatibility field; new verification returns null and does not observe server allocation')
    verified_at: str | None = Field(None, description='合成验证成功时间，不是实时服务状态 / Time of successful synthetic verification, not live service status')
    model_digest: str | None = Field(None, deprecated=True, description='历史兼容字段；新验证返回 null，不承诺远端模型摘要校验 / Legacy compatibility field; new verification returns null and does not validate remote model digests')
    prompt_version: int | None = Field(None, description='正文提示策略版本，独立于数据库版本 / Prose prompt policy version, independent of database version')


class ConfigurationResponseWithToken(ConfigurationResponse):
    verification_token: str = Field(description='仅验证响应返回的短期凭证，保存时提交；10分钟有效，API重启失效 / Short-lived verification token to submit when saving; valid ten minutes, invalidated by API restart')


class SummaryCounts(BaseModel):
    total: int = Field(0, description='本稿中该类型的小结总项数，非分页数 / Total insight items of this kind in this run, not a paginated count')
    processed: int = Field(0, description='已结束项数，等于 ready + skipped + failed / Finished items: ready + skipped + failed')
    ready: int = Field(0, description='有可用输出，包含关键词和原文要点；不表示事实认证 / Usable output including keywords and source excerpts; not factual certification')
    skipped: int = Field(0, description='无实质内容而跳过的项；v2 的目录、介绍、引用和过程仍计入有效内容 / Items skipped for no substantive content; v2 keeps outlines, introductions, references and procedures eligible')
    failed: int = Field(0, description='未能交付输出的项，对应 unavailable / Items without deliverable output, in unavailable state')
    model_ready: int = Field(0, description='首次模型生成即被接受的项；历史未知方式不计入 / Items accepted on initial model generation; excludes historically unknown methods')
    repaired_ready: int = Field(0, description='异常定向修复后被接受的项，与 model_ready 分开统计 / Items accepted after targeted repair, counted separately from model_ready')
    keyword_ready: int = Field(0, description='采用模型摘取的原文关键词的项 / Items delivered using model-extracted literal source keywords')
    extractive_ready: int = Field(0, description='采用程序摘取的短句或短语的项 / Items delivered using rule-selected excerpts or phrases')
    fallback_ready: int = Field(0, description='兜底交付项，等于 keyword_ready + extractive_ready；已包含在 ready 内 / Fallback items: keyword_ready + extractive_ready; already included in ready')


class SummaryStatus(BaseModel):
    version: int | None = Field(None, description='小结策略版本，独立于正文 prompt_version 和 SQLite 版本；旧稿可为 null / Insight policy version, independent of prose prompt_version and SQLite schema; null for legacy drafts')
    state: Literal['not_requested', 'pending', 'queued', 'running', 'paused', 'partial', 'completed'] = Field(description='小结阶段状态；completed 表示本轮结束，实际交付情况见 counts；not_requested 用于无小结的旧稿 / Insight-stage state; completed ends this round, counts describe delivery; not_requested identifies legacy drafts without insights')
    revision: int = 0
    counts: dict[Literal['group', 'scene'], SummaryCounts] = Field(default_factory=dict, description='分别统计分组小结与画面标题；有效交付率为 ready/(total-skipped)，分母为0时不适用 / Separate group and scene counts; delivery rate is ready/(total-skipped), not applicable for a zero denominator')


class InsightMetadata(BaseModel):
    generation_method: Literal['model', 'model_repair', 'model_keywords', 'source_excerpt'] | None = Field(None, description='本小结的交付方式：首次模型、定向修复、模型关键词、程序摘取；历史未知可为 null。不同于正文同名字段 / Insight delivery method: initial model, targeted repair, model keywords or rule-selected excerpt; null when historically unknown. Distinct from the prose field with the same name')
    attempt_count: int = Field(0, description='已结束的模型请求尝试数，包含连接失败；不计程序摘取。长画面累计各归纳节点，可能超过3；旧稿默认0不代表曾记录调用 / Finished model request attempts including connection failures, excluding local extraction. Long scenes sum reduction nodes and may exceed 3; legacy default 0 is not evidence of recorded calls')
    quality_notice: Literal['keywords', 'source_excerpt'] | None = Field(None, description='展示用降级标记：keywords=关键词，source_excerpt=原文要点；非质量评分 / Display notice for keywords or source excerpts; not a quality score')
    skip_reason: Literal['no_substantive_content'] | None = Field(None, description='仅无实质内容时为 no_substantive_content；其余为 null / no_substantive_content only for genuinely empty/non-substantive input; otherwise null')


class GroupInsight(InsightMetadata):
    state: Literal['pending', 'running', 'ready', 'not_applicable', 'unavailable'] = Field(description='ready 包含有用的关键词／原文要点；not_applicable 无实质内容；unavailable 未交付 / ready includes usable keywords/excerpts; not_applicable means no substantive content; unavailable means no delivery')
    sentences: list[str] = Field(default_factory=list, description='最多两句小结，每句中文50字或英文30词；关键词或原文要点也在此返回，混合语种按比例预算 / At most two summary sentences, each within 50 Chinese characters or 30 words; also carries keywords/excerpts, with proportional mixed-script budgets')
    error: str | None = None


class GroupDetail(GroupInsight):
    id: str = Field(description='不可变细分来源 ID，以 d: 为前缀 / Immutable fine-source ID prefixed with d:')
    start: float = Field(description='细分来源起点秒数 / Fine source start in seconds')
    end: float = Field(description='细分来源终点秒数 / Fine source end in seconds')


class GroupSummary(GroupInsight):
    subgroups: list[GroupDetail] = Field(default_factory=list, description='合并正文保留的全部原细分小结，按来源顺序；旧稿为空 / All original fine insights retained by merged prose, in source order; empty for legacy drafts')


class SceneSummary(InsightMetadata):
    state: Literal['pending', 'running', 'ready', 'not_applicable', 'unavailable'] = Field(description='ready 包含有用的关键词／归纳要点；长画面可从分片归纳结果摘取 / ready includes usable keywords/excerpts; long-scene excerpts may come from reduced notes')
    title: str | None = Field(None, description='画面标题，中文20字或英文10词；降级短语同样受限 / Scene title within 20 Chinese characters or 10 words; fallback phrases share the limit')
    error: str | None = None


class SummariesResponse(BaseModel):
    blocks: dict[str, SceneSummary] = Field(default_factory=dict, description='阅读计划v2的片段标题，键为reading_block_id；不额外识图 / Source-bound fragment titles indexed by reading_block_id; no additional vision inference')
    run_id: str
    summary_status: SummaryStatus
    groups: dict[str, GroupSummary] = Field(description='正文小结键为 ordinal 十进制字符串；细分来源键为 d: 加来源 ID / Decimal body ordinals and d: prefixed fine-source IDs')
    scenes: dict[str, SceneSummary] = Field(description='以不可变来源快照的画面 ID 为键 / Indexed by scene IDs from the immutable source snapshot')


class OptimizationSummary(BaseModel):
    reading_plan_version: int = 1
    topic_state: str = "not_requested"
    topic_revision: int = 0
    topic_completed_nodes: int = 0
    topic_total_nodes: int = 0
    summary_status: SummaryStatus | None = None
    id: str
    job_id: str
    calls_limit: int | None = None
    calls_used: int | None = None
    budget_error: str | None = None
    state: Literal['queued', 'running', 'pausing', 'paused', 'failed', 'succeeded', 'deleting']
    published: bool
    phase: Literal['generation', 'review', 'summaries', 'topics', 'complete'] = 'generation'
    reviewed_parts: int = 0
    total_parts: int = 0
    requires_regeneration: bool = False
    model: str
    rewrite_mode: Literal['polish', 'rewrite', 'editorial'] | None = None
    total_chars: int
    completed_chars: int
    completed_units: int
    total_units: int
    needs_review_units: int = 0
    review_state: Literal['queued', 'running', 'paused', 'completed', 'unavailable'] | None = None
    reviewed_units: int = 0
    review_total_units: int = 0
    uncertain_units: int = 0
    unavailable_units: int = 0
    basic_cleanup_units: int = 0
    activity_chars: int
    progress: float
    revision: int
    error: str | None
    created_at: str
    updated_at: str


class FollowupStatus(BaseModel):
    error: str | None = None


class OptimizationStatus(BaseModel):
    followup: FollowupStatus | None = None
    enabled: bool
    published: OptimizationSummary | None
    candidate: OptimizationSummary | None


class CreateRequest(BaseModel):
    profile_id: str | None = Field(None, pattern=r"^[a-f0-9]{32}$")
    analyze_topics: bool = Field(False, strict=True, description='识别全片主要议题，正文与议题统一发布 / Discover source-bound recording topics before publication')
    model_config = ConfigDict(extra='forbid')
    max_llm_calls: int | None = Field(None, strict=True, ge=1, le=2147483647, description='本次调用总上限。新建或重新优化时省略即使用本次建议值。 / One-run call cap. Omit to use the recommended limit when creating or regenerating a draft.')
    estimate_fingerprint: str | None = Field(None, pattern=r'^[a-f0-9]{64}$', description='预估绑定，来源或模型配置变化时要求刷新 / Optional preflight binding; refresh if source or model configuration changes')
    regenerate: bool = False
    rewrite_mode: Literal['polish', 'rewrite', 'editorial'] = Field('rewrite', description='自然润色 / polish; 流畅重写 / rewrite (default); 深度成稿 / editorial. Saved per run; resume retains it.')


class RunRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    run_id: str = Field(pattern=r'^[a-f0-9]{32}$')
    phase: Literal['workflow', 'generation', 'review'] = Field('workflow', description='控制整个流程；旧值为兼容别名 / Controls the whole workflow; legacy values are aliases')


class ResumeRequest(RunRequest):
    max_llm_calls: int | None = Field(None, strict=True, ge=1, le=2147483647)


class EstimateRequest(CreateRequest):
    run_id: str | None = Field(None, pattern=r'^[a-f0-9]{32}$')


class CallEstimate(BaseModel):
    estimated_calls: int
    used_calls: int
    minimum_limit: int
    recommended_limit: int
    max_llm_calls: int = Field(description='本次有效上限，已有任务默认返回其已存上限 / Effective cap. For an existing run, defaults to its saved limit.')
    sufficient: bool
    can_start: bool
    breakdown: dict[str, int]
    fingerprint: str


class TokenUsage(BaseModel):
    attempts: int
    input_recorded: int
    output_recorded: int
    total_recorded: int = Field(description='具有完整总数的调用次数 / Attempts with a complete provider total or both input and output counts.')
    prompt_tokens: int | None
    completion_tokens: int | None
    total_tokens: int | None = Field(description='已记录总量，覆盖不完整时为下界 / Known total, a lower bound when coverage is partial.')
    request_bytes: int | None
    response_bytes: int | None


class CallUsage(BaseModel):
    active_duration_ms: int | None = Field(None, description='累计实际处理毫秒，排除排队和暂停；历史未知为空 / Active processing milliseconds across this run, excluding queue and pauses. Null if unrecorded.')
    timing_partial: bool = Field(False, description='已确认的时长下界 / Duration is a confirmed lower bound after interruption or partial historical recording.')
    in_progress_calls: int = Field(0, description='已开始且尚未结束的调用 / Outstanding attempts, excluded from failures.')
    token_usage: TokenUsage
    run_id: str
    recorded: bool
    max_llm_calls: int | None
    calls_used: int | None
    remaining_calls: int | None
    estimate: dict[str, Any] | None
    stages: dict[str, int]
    failed_or_interrupted: int


class SourceSpan(BaseModel):
    segment_id: int
    text: str
    start_offset: int
    end_offset: int
    start: float
    end: float


class ReviewIssue(BaseModel):
    source_quote: str
    candidate_quote: str
    reason: str


class RestoredSpan(BaseModel):
    start: int = Field(ge=0, description='原文中恢复范围的起点（Unicode 码点） / Start in original_text, measured in Unicode code points.')
    end: int = Field(ge=0, description='原文中恢复范围的排他终点，撤回插入内容时可等于起点 / Exclusive end in original_text, equal to start for a removed insertion.')


class ReviewDetails(BaseModel):
    method: Literal['independent_model', 'local_check', 'source_restored'] | None = Field(
        default=None, exclude_if=lambda value: value is None,
        description='段落的检查或处理方式：模型独立复核、本地规则检查、保留原文。历史缺失时省略 / Paragraph check or disposition: independent model review, local rules, or source wording retained. Omitted if unrecorded.')
    independent_model: bool | None = Field(
        default=None, exclude_if=lambda value: value is None,
        description='是否取得有效的独立模型复核判断，未记录时省略 / Whether independent model review yielded a valid verdict, when recorded.')
    independent_verdict: Literal['pass', 'fact', 'uncertain'] | None = Field(
        default=None, exclude_if=lambda value: value is None,
        description='独立模型的有效原判；即使本地来源检查另有结论仍保留 / Valid independent model verdict, preserved even when a local source check disagrees.')
    restored_spans: list[RestoredSpan] | None = Field(
        default=None, exclude_if=lambda value: value is None,
        description='已记录的原文恢复范围 / Recorded half-open ranges of restored source wording.')
    candidate_outcome: Literal['fact', 'uncertain'] | None = Field(
        default=None, exclude_if=lambda value: value is None,
        description='恢复原文前对候选改写的判断 / Finding on the candidate before restoring source wording.')
    restoration_reason: Literal['deadline', 'call_budget', 'missing_verdict', 'uncertain', 'fact'] | None = Field(
        default=None, exclude_if=lambda value: value is None,
        description='恢复原文的原因：复核用时、调用额度、缺少有效结论、结论不确定或事实差异 / Reason for restoration: review deadline, call budget, missing verdict, uncertainty, or factual difference.')
    restored_elapsed_ms: int | None = Field(
        default=None, ge=0, exclude_if=lambda value: value is None,
        description='从运行创建到记录恢复原文的实际经过毫秒 / Wall-clock milliseconds from run creation to source restoration, when recorded.')
    diagnostic: str | None = Field(None, description='复核证据或格式问题的诊断；无法定位引用时保持 uncertain，不补造证据 / Diagnostic for review evidence or format defects; ungrounded citations remain uncertain without fabricated evidence')
    stage: Literal['generation', 'review']
    issues: list[ReviewIssue] = Field(default_factory=list)


class OptimizedParagraph(BaseModel):
    reading_block_id: str | None = None
    reading_topic_id: str | None = None
    occurrence_id: str | None = None
    group_summary: GroupSummary | None = None
    id: str
    ordinal: int
    speaker: str | None
    speaker_label: str | None
    start: float
    end: float
    original_text: str
    text: str | None
    omitted: bool = False
    review_status: Literal['accepted', 'needs_review'] | None = None
    review_reason: Literal['review_failed', 'invalid_output'] | None = None
    generation_method: Literal['model', 'basic_cleanup', 'mixed'] | None = None
    review_outcome: Literal['pending', 'pass', 'fact', 'uncertain', 'unavailable'] | None = None
    scene_ids: list[str] = Field(default_factory=list)
    merged_source_count: int = 1
    candidate_text: str | None = None
    review_details: ReviewDetails | None = None
    sources: list[SourceSpan]
    segment_ids: list[int]


class ManuscriptChapter(BaseModel):
    id: str
    title: str
    start: float
    end: float
    paragraph_ids: list[str]
    scene_ids: list[str]


class ManuscriptTopic(BaseModel):
    title: str
    chapters: list[int] = Field(description='对应章节的起始锚点 / Chapter start anchors')


class OptimizedResult(BaseModel):
    chapters: list[ManuscriptChapter] = Field(default_factory=list)
    topics: list[ManuscriptTopic] = Field(default_factory=list)
    reading_blocks: list[dict] = Field(default_factory=list, description='讲述片段，可含 title_method 标识标题来源 / Reading blocks with optional title_method provenance.')
    reading_plan_version: int = 1
    summary_status: SummaryStatus | None = None
    prompt_version: int = 1
    run_id: str
    complete: bool
    model: str
    rewrite_mode: Literal['polish', 'rewrite', 'editorial'] | None = None
    paragraphs: list[OptimizedParagraph]
    needs_review_units: int = 0
    review_state: Literal['queued', 'running', 'paused', 'completed', 'unavailable'] | None = None
    reviewed_units: int = 0
    review_total_units: int = 0
    uncertain_units: int = 0
    unavailable_units: int = 0
    basic_cleanup_units: int = 0
    scenes: list[dict[str, Any]]


def parent(job_id: str) -> dict:
    job = db.get_job(job_id)
    if job is None:
        raise HTTPException(404, 'Task not found / 任务不存在')
    if job['kind'] != 'asr' or job['state'] != 'succeeded' or (job.get('request') or {}).get('purpose') not in (None, 'video_transcription'):
        raise HTTPException(409, '需要已完成的普通音视频转写 / A completed audio/video transcription is required')
    return job


def public_status(job_id: str) -> dict:
    from .optimization_followup import status
    return {'followup': status(job_id), **store.status(job_id), 'enabled': bool(store.settings().get('enabled'))}


def owned(job_id: str, run_id: str) -> dict:
    item = store.get(run_id)
    if item['job_id'] != job_id:
        raise HTTPException(404, 'Optimization not found')
    return item


def error_message(exc: Exception) -> str:
    if isinstance(exc, provider.ReportedError):
        return str(exc)
    if isinstance(exc, (TimeoutError, httpx.TimeoutException)):
        return '模型响应超时，请检查服务后继续 / Model response timed out; check the service and resume'
    if isinstance(exc, httpx.HTTPStatusError):
        return f'模型服务 HTTP {exc.response.status_code}，请检查密钥、服务和模型 / Check API key, service and model'
    if isinstance(exc, httpx.RequestError):
        return '无法连接模型服务，请检查地址和代理 / Cannot connect to model service; check URL and proxy'
    if isinstance(exc, HTTPException):
        return str(exc.detail)[:500]
    if isinstance(exc, (engine.ContextWindowError, engine.InvalidOutput, provider.UnsupportedFormat)):
        return str(exc)[:500]
    return '模型服务或配置异常，请重新验证 / Model service or configuration error; verify again'


class Manager:
    def __init__(self, config):
        self.config = config
        self.current: asyncio.Task | None = None
        self.current_id: str | None = None
        self.loop: asyncio.AbstractEventLoop | None = None
        self.gate = asyncio.Lock()
        self.wake = asyncio.Event()
        self.dispatch_followup = None

    async def stop(self, job_id: str, deleting: bool = False):
        values = store.status(job_id)
        for name in ('candidate', 'published'):
            item = values[name]
            if item is None:
                continue
            insights.pause(item['id'])
            topics.pause(item['id'])
            if not deleting and name == 'published':
                if self.current_id == item['id'] and self.current:
                    self.current.cancel()
                    await asyncio.gather(self.current, return_exceptions=True)
                continue
            if deleting:
                store.transition(item['id'], 'deleting', ('queued', 'running', 'pausing', 'paused', 'failed', 'succeeded'))
            else:
                store.transition(item['id'], 'paused', ('queued', 'running', 'pausing'), user_pause=True)
            if self.current_id == item['id'] and self.current:
                self.current.cancel()
                await asyncio.gather(self.current, return_exceptions=True)

    async def check_model(self, profile: dict):
        if profile.get('prompt_version') != engine.PROMPT_VERSION:
            raise ValueError('优化策略已更新，请重新生成 / Optimization policy changed; regenerate')
        store.credential(provider.effective(profile))


    async def retry_io(self, operation, request_limit=None):
        with engine.request_budget(request_limit):
            for attempt in range(3):
                try:
                    return await operation()
                except (httpx.TransportError, httpx.HTTPStatusError, TimeoutError, provider.ReportedError) as exc:
                    if attempt == 2 or engine.requests_remaining() == 0 or not provider.retryable_failure(exc):
                        raise
                    await asyncio.sleep(2 ** attempt)

    @calls.tracked('generation')
    async def execute(self, run_id: str):
        try:
            run = store.get(run_id)
            profile, hotwords = run['config'], run['hotwords']
            await self.retry_io(lambda: self.check_model(profile))
            job = parent(run['job_id'])
            if engine.source_hash(job['result'], source_assignment_version=run['config'].get('source_assignment_version', 1)) != run['source_hash']:
                raise ValueError('原文已变化，请重新生成 / Source changed; regenerate')
            await engine.ensure_context(profile, load=True)
            if profile.get('reading_plan_version') == 3:
                from .optimization_chapters import execute
                await execute(self, run, job['result'])
                return
            if profile.get('reading_plan_version') == 2 and not profile.get('reading_plan_ready'):
                from .reading_plan import freeze
                await topics.process(run_id, job['result'])
                freeze(run_id, job['result'])
                run = store.get(run_id)
                profile = run['config']
                if profile.get('compact_workflow_version') == 1:
                    with db.connect() as connection:
                        minimum = connection.execute(
                            'SELECT count(*) FROM optimization_packet_nodes WHERE run_id=?', (run_id,)
                        ).fetchone()[0]
                    remaining = run['calls_limit'] - run['calls_used']
                    if minimum > remaining:
                        store.transition(run_id, 'paused', ('running',),
                                         f'阅读片段已确定，至少还需 {minimum} 次调用，剩余 {remaining} 次 / '
                                         f'Frozen reading plan requires {minimum} calls, {remaining} remain')
                        return
            if run['phase'] == 'topics' and profile.get('reading_plan_version') != 2:
                await topics.process(run_id, job['result'])
                if store.publish(run_id): store.clear_export_caches()
                return
            if profile.get('packet_version') == 1:
                if profile.get('joint_workflow_version') in (1, 2):
                    from .optimization_joint_runner import execute
                    await execute(self, run_id)
                elif profile.get('compact_workflow_version') == 1:
                    from .optimization_compact import execute
                    await execute(self, run_id)
                else:
                    await PacketProcessor(self, run_id).execute()
                if engine.source_hash(parent(run['job_id'])['result'], source_assignment_version=profile.get('source_assignment_version', 1)) != run['source_hash']:
                    raise ValueError('Source changed; regenerate / 原文已变化，请重新生成')
                if profile.get('analyze_topics'):
                    await topics.process(run_id, parent(run['job_id'])['result'])
                if not store.publish(run_id):
                    raise ValueError('Optimization publication checks incomplete')
                store.clear_export_caches()
                return
            units = store.units(run_id)
            for index, unit in enumerate(units):
                if unit['text'] is not None:
                    continue
                chunks = store.parts(run_id, unit['ordinal'])
                pending = [{**p['source'], 'id': str(p['part_ordinal'])} for p in chunks if p['text'] is None]
                for packet in batching.pack(profile, 'generation', pending, hotwords):
                    approved = {}
                    if len(packet) > 1:
                        try:
                            approved = await self.retry_io(lambda: batching.request(profile, 'generation', packet, hotwords), request_limit=1)
                        except (engine.InvalidOutput, engine.ContextWindowError, httpx.HTTPError, TimeoutError):
                            pass
                    # Persist every valid item before repairing any failed item.
                    for part in packet:
                        if part['id'] in approved and not store.checkpoint_part(run_id, unit['ordinal'], int(part['id']), approved[part['id']], 'model'):
                            raise asyncio.CancelledError()
                    for part in packet:
                        if part['id'] in approved:
                            continue
                        batch = [{**part, 'ordinal': unit['ordinal']}]
                        try:
                            output = await self.retry_io(lambda: engine.generate(profile, batch, hotwords, '', '', lambda count: store.activity(run_id, count)), request_limit=(2 if len(packet) > 1 else 3) if profile.get('request_policy_version') == 2 else None)
                            text, method = output[0][1], getattr(output, 'method', 'model')
                        except (engine.InvalidOutput, engine.ReviewFailed, json.JSONDecodeError):
                            text, method = engine.basic_cleanup(part['original_text']), 'basic_cleanup'
                        if not store.checkpoint_part(run_id, unit['ordinal'], int(part['id']), text, method):
                            raise asyncio.CancelledError()
                # Only forced, non-sentence boundaries need a bounded seam pass.
                chunks = store.parts(run_id, unit['ordinal'])
                for i in range(len(chunks) - 1):
                    if chunks[i]['source']['forced_after'] and not chunks[i]['seam_done']:
                        with calls.scope(run_id, 'seam'):
                            texts = await self.retry_io(lambda: engine.repair_seam(profile, chunks[i], chunks[i + 1], hotwords))
                        if not store.checkpoint_seam(run_id, unit['ordinal'], i, texts):
                            raise asyncio.CancelledError()
                        chunks = store.parts(run_id, unit['ordinal'])
                if not store.finish_unit(run_id, unit['ordinal']):
                    raise asyncio.CancelledError()
            if engine.source_hash(parent(run['job_id'])['result'], source_assignment_version=run['config'].get('source_assignment_version', 1)) != run['source_hash']:
                raise ValueError('Source changed; regenerate / 原文已变化，请重新生成')
            await self.finish_review(run_id)
            await insights.process(run_id)
            if profile.get('analyze_topics'):
                await topics.process(run_id, parent(run['job_id'])['result'])
            if store.publish(run_id):
                store.clear_export_caches()
        except calls.BudgetExhausted:
            calls.pause(run_id)
        except asyncio.CancelledError:
            store.transition(run_id, 'paused', ('running', 'pausing'), '已暂停 / Paused')
            raise
        except (engine.ContextWindowError, engine.InvalidOutput) as exc:
            store.transition(run_id, 'paused', ('running',), error_message(exc))
        except (httpx.TransportError, httpx.HTTPStatusError, TimeoutError, provider.ReportedError) as exc:
            store.transition(run_id, 'paused' if provider.retryable_failure(exc) else 'failed', ('running',), error_message(exc))
        except Exception as exc:
            topics.pause(run_id)
            store.transition(run_id, 'failed', ('running',), error_message(exc))

    @calls.tracked('review')
    async def finish_review(self, run_id: str):
        if not store.begin_review(run_id):
            raise asyncio.CancelledError()
        run = store.get(run_id)
        failures = run['review_failures']
        unavailable = {'outcome': 'unavailable', 'details': {'stage': 'review', 'issues': []}}
        for unit in store.units(run_id):
            chunks = store.parts(run_id, unit['ordinal'])
            pending = []
            for index, part in enumerate(chunks):
                if part['review_outcome'] is not None:
                    continue
                left = index - 1 if index and chunks[index - 1]['source']['forced_after'] else index
                right = index + 2 if part['source']['forced_after'] else index + 1
                window = chunks[left:right]
                pending.append({'id': str(index), 'original_text': ''.join(p['source']['original_text'] for p in window),
                                'candidate': '\n\n'.join(p['text'] for p in window if p['text'])})
            for packet in batching.pack(run['config'], 'review', pending, run['hotwords']):
                approved = {}
                if len(packet) > 1 and failures < 3:
                    try:
                        approved = await self.retry_io(lambda: batching.request(run['config'], 'review', packet, run['hotwords']), request_limit=1)
                    except (engine.InvalidOutput, engine.ContextWindowError, httpx.HTTPError, TimeoutError):
                        pass
                for part in packet:
                    if part['id'] in approved and not store.checkpoint_review(run_id, unit['ordinal'], int(part['id']), approved[part['id']]):
                        raise asyncio.CancelledError()
                for part in packet:
                    if part['id'] in approved:
                        continue
                    verdict = unavailable
                    if part['id'] not in approved and failures < 3:
                        try:
                            if run['config'].get('request_policy_version') == 2:
                                verdict = await self.retry_io(lambda: engine.review(run['config'], part['original_text'], part['candidate'], run['hotwords']), request_limit=1 if len(packet) > 1 else 2)
                            else:
                                verdict = await engine.review(run['config'], part['original_text'], part['candidate'], run['hotwords'])
                            failures = store.record_review_connection(run_id, False)
                        except (httpx.HTTPError, TimeoutError):
                            failures = store.record_review_connection(run_id, True)
                        except (engine.InvalidOutput, ValueError):
                            failures = store.record_review_connection(run_id, False)
                    if not store.checkpoint_review(run_id, unit['ordinal'], int(part['id']), verdict):
                        raise asyncio.CancelledError()
        if engine.source_hash(parent(run['job_id'])['result'], source_assignment_version=run['config'].get('source_assignment_version', 1)) != run['source_hash']:
            raise ValueError('Source changed; regenerate / 原文已变化，请重新生成')

    def recover(self):
        with db.connect() as connection:
            connection.execute('BEGIN IMMEDIATE')
            calls.recover_processing(connection)
            connection.execute("UPDATE transcript_optimizations SET summary_state='paused',summary_revision=summary_revision+1,revision=revision+1,updated_at=? WHERE summary_state IN ('queued','running')", (db.utcnow(),))
            connection.execute("UPDATE transcript_optimizations SET state='paused',error='服务中断 / Service interrupted',revision=revision+1,updated_at=? WHERE state IN ('running','pausing')", (db.utcnow(),))
            connection.execute("UPDATE transcript_optimizations SET topic_state='paused',topic_revision=topic_revision+1 WHERE topic_state IN ('queued','running')")
            interrupted_deletions = [row[0] for row in connection.execute("SELECT DISTINCT job_id FROM transcript_optimizations WHERE state='deleting'")]
            connection.commit()
            from .optimization_rollout import reconcile
            reconcile(connection)
        for job_id in interrupted_deletions:
            store.delete(job_id)

    async def run(self):
        self.loop = asyncio.get_running_loop()
        try:
            while True:
                self.wake.clear()
                if self.dispatch_followup:
                    await self.dispatch_followup()
                if store.settings().get('enabled') and not self.gate.locked():
                    with db.connect() as connection:
                        generation = connection.execute("SELECT id,state FROM transcript_optimizations WHERE state='queued' OR (published=1 AND (summary_state='queued' OR topic_state='queued')) ORDER BY COALESCE(summary_requested_at,created_at),id LIMIT 1").fetchone()
                    identifier = generation[0] if generation else None
                    auxiliary = generation and generation['state'] == 'succeeded'
                    claimed = identifier and (auxiliary or store.transition(identifier, 'running', ('queued',)))
                    if claimed:
                        self.current_id = identifier
                        with calls.processing_time(identifier):
                            self.current = asyncio.create_task(self.execute_topics(identifier) if auxiliary and store.get(identifier)['topic_state']=='queued' else self.execute_summaries(identifier) if auxiliary else self.execute(identifier))
                            await asyncio.gather(self.current, return_exceptions=True)
                        self.current_id, self.current = None, None
                        continue
                from .background_wake import wait_for_work
                await wait_for_work(self.wake)
        finally:
            if self.current:
                self.current.cancel()
                await asyncio.gather(self.current, return_exceptions=True)

    async def execute_topics(self, run_id):
        try:
            run = store.get(run_id)
            await self.check_model(run['config'])
            job = parent(run['job_id'])
            if engine.source_hash(job['result'], source_assignment_version=run['config'].get('source_assignment_version', 1)) != run['source_hash']:
                raise ValueError('Source changed; regenerate')
            await topics.process(run_id, job['result'])
        except calls.BudgetExhausted:
            calls.pause(run_id)
        except asyncio.CancelledError:
            topics.pause(run_id)
            raise
        except Exception:
            topics.pause(run_id)

    @calls.tracked('group')
    async def execute_summaries(self, run_id):
        try:
            run = store.get(run_id)
            await self.check_model(run['config'])
            if engine.source_hash(parent(run['job_id'])['result'], source_assignment_version=run['config'].get('source_assignment_version', 1)) != run['source_hash']:
                raise ValueError('Source changed; regenerate')
            if run['config'].get('joint_workflow_version') in (1, 2):
                from .optimization_joint_runner import execute
                await execute(self, run_id, auxiliary=True)
            elif run['config'].get('compact_workflow_version') == 1:
                from .optimization_compact import execute
                await execute(self, run_id, auxiliary=True)
            elif run['config'].get('packet_version') == 1:
                await PacketProcessor(self, run_id, auxiliary=True).execute()
            else:
                await insights.process(run_id)
        except asyncio.CancelledError:
            insights.pause(run_id)
            raise
        except calls.BudgetExhausted:
            calls.pause(run_id)
        except Exception:
            insights.pause(run_id)


def stop_for_purge(job_id: str):
    manager = _managers.get(str(db.settings.database_path))
    if manager and manager.loop:
        future = asyncio.run_coroutine_threadsafe(manager.stop(job_id, deleting=True), manager.loop)
        future.result(timeout=10)
    store.delete(job_id)


def public_configuration(value: dict) -> dict:
    value = dict(value)
    value['has_api_key'] = bool(store.credential(value))
    return {k: v for k, v in value.items() if k in ConfigurationResponse.model_fields or k == 'verification_token'}


def connection_input(body: Connection, current: dict) -> dict:
    value = body.model_dump(exclude_none=True)
    key = value.pop('api_key', None)
    same = current.get('base_url') == value['base_url']
    value['_api_key'] = key.get_secret_value() if key is not None else (store.credential(current) if same else '')
    if same and current.get('credential_ref'):
        value['credential_ref'] = current['credential_ref']
    value['protocol'] = provider.PROTOCOL
    if isinstance(body, ModelConnection):
        matching = same and current.get('model') == value['model'] and current.get('use_proxy') == value['use_proxy']
        value.setdefault('context_length', current.get('context_length', engine.DEFAULT_CONTEXT) if matching else engine.DEFAULT_CONTEXT)
        advanced = value.get('extra_body', {})
        advanced_output = advanced.get('max_completion_tokens', advanced.get('max_tokens'))
        explicit = value.get('max_output_tokens')
        if explicit is not None and advanced_output is not None and explicit != advanced_output:
            raise HTTPException(422, '输出上限与高级参数冲突 / Output ceiling conflicts with extra parameters')
        value['max_output_tokens'] = explicit if explicit is not None else advanced_output if advanced_output is not None else current.get('max_output_tokens', 4096) if matching else 4096
        if value['max_output_tokens'] + 1024 >= value['context_length']:
            raise HTTPException(422, '总窗口必须为输入和输出保留空间 / Context must leave room for input and output')
    return value


def connection_identity(value: dict) -> dict:
    value = {**value, 'max_output_tokens': value.get('max_output_tokens', value.get('extra_body', {}).get('max_completion_tokens', value.get('extra_body', {}).get('max_tokens', 4096)))}
    return {key: value.get(key) for key in ('base_url', 'model', 'use_proxy', 'context_length', 'max_output_tokens', 'extra_body', '_api_key')}


def new_run_plan(settings: dict, job: dict, mode: str, analyze_topics: bool, limit: int | None) -> tuple[dict, list[str], list[dict]]:
    """Build the same immutable plan for admission, interactive submission and follow-ups."""
    result = job['result']
    config = {**settings, 'prompt_version': engine.PROMPT_VERSION, 'rewrite_mode': mode,
              'summary_version': insights.VERSION, 'analyze_topics': analyze_topics,
              'reading_plan_version': 2 if analyze_topics else 1,
              'request_policy_version': 2 if insights.VERSION == 2 else 1,
              'source_assignment_version': 2, 'budget_policy_version': 1,
              'batch_max_items': settings.get('batch_max_items', batching.DEFAULT_MAX_ITEMS),
              'call_limit_override': limit,
              'summary_scene_ids': [s['id'] for s in (result.get('video') or {}).get('scenes', [])]}
    hotwords = list(dict.fromkeys(term for item in job['request'].get('hotword_lists', []) for term in item.get('terms', [])))
    if os.environ.get('AUDIO_INTEL_OPTIMIZATION_CHAPTERS') == '1':
        from .optimization_chapters import prepare
        config.update(reading_plan_version=3, chapter_body_version=2, summary_version=None, max_output_tokens=settings.get('max_output_tokens', 4096))
        units = prepare(config, result, hotwords)
        estimate = calls.estimate(config, units, hotwords, limit=limit)
        config.update(call_estimate=estimate, max_llm_calls=estimate['max_llm_calls'])
        return config, hotwords, units
    packet_policy.configure(config)
    if config.get('joint_workflow_version') == packet_policy.JOINT_VERSION:
        duration = result.get('duration') or max((s.get('end') or 0 for s in result.get('segments', [])), default=0)
        config['joint_deadline_seconds'] = max(540, round(duration / 30))
    if config.get('packet_version'):
        units = packet_policy.prepare(config, result, hotwords)
    else:
        units = engine.prepare_units(result)
        engine.validate_budget(config, units, hotwords)
    estimate = calls.estimate(config, units, hotwords, limit=limit,
                              topic_atoms=topics.sources(result) if analyze_topics else None)
    config.update(call_estimate=estimate, max_llm_calls=estimate['max_llm_calls'])
    return config, hotwords, units


def register(app, api):
    manager = Manager(api.settings)
    app.state.optimization_manager = manager
    probes: dict[str, tuple[float, dict, str | None]] = {}
    probe_gate = asyncio.Semaphore(1)
    auth = Depends(api.require_api_key)
    root = '/api/v1/settings/transcript-optimization'
    jobs = '/api/v1/jobs/{job_id}/transcript-optimization'
    errors = {**api.AUTH_RESPONSES, **api.CONFLICT_RESPONSE, **api.VALIDATION_RESPONSE, **api.NOT_FOUND_RESPONSE,
              429: {'description': 'Queue/resource limit; honor Retry-After / 队列或资源已满'}}
    prior_validation = app.exception_handlers.get(RequestValidationError, request_validation_exception_handler)

    @app.exception_handler(RequestValidationError)
    async def configuration_validation(request: Request, exc: RequestValidationError):
        if request.url.path == root or request.url.path.startswith(root + '/'):
            return JSONResponse(status_code=422, content={'detail': [{k: error[k] for k in ('loc', 'msg', 'type')} for error in exc.errors()]})
        return await prior_validation(request, exc)

    prior = app.router.lifespan_context

    @asynccontextmanager
    async def lifespan(application):
        async with prior(application):
            key = str(api.settings.database_path)
            manager.recover()
            _managers[key] = manager
            task = asyncio.create_task(manager.run())
            try:
                yield
            finally:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
                _managers.pop(key, None)
    app.router.lifespan_context = lifespan

    def editing(profile_id):
        if profile_id == 'new':
            return {'max_llm_calls': calls.LEGACY_SETTINGS_LIMIT, 'enabled': False}
        return store.selected_profile(profile_id)

    @app.get(root + '/profiles', tags=[TAG])
    def model_profiles(_: None = auth):
        return {'default_id': store.settings().get('profile_id'),
                'profiles': [{**public_configuration(item), 'name': item['name']} for item in store.profiles()]}

    @app.put(root + '/profiles/{profile_id}/default', tags=[TAG])
    async def default_profile(profile_id: str, _: None = auth):
        async with manager.gate:
            profile = store.selected_profile(profile_id)
            if not profile.get('verified_at'):
                raise HTTPException(409, 'Verify the model first')
            store.save_settings(profile, profile_id=profile_id, make_default=True)
            return public_configuration(store.settings())

    @app.delete(root + '/profiles/{profile_id}', tags=[TAG])
    async def archive_profile(profile_id: str, _: None = auth):
        async with manager.gate:
            if store.settings().get('profile_id') == profile_id:
                raise HTTPException(409, 'Select another default first')
            with db.connect() as connection:
                if not connection.execute('UPDATE optimization_profiles SET archived=1 WHERE id=? AND archived=0', (profile_id,)).rowcount:
                    raise HTTPException(404, 'Model profile not found')
            return {'archived': True}

    @app.get(root, summary='读取优化配置 / Get optimization configuration', description=api.bilingual('读取 Chat Completions 连接与启用状态；密钥只返回是否配置。', 'Read the saved Chat Completions connection and key presence; never the key.'), operation_id='getOptimizationConfiguration', tags=[TAG], response_model=ConfigurationResponse, responses=errors)
    def configuration(_: None = auth):
        return public_configuration(store.settings())

    @app.post(root + '/discover', summary='获取模型 / Discover models', description=api.bilingual('可选获取兼容接口模型列表；失败仍可手动输入模型，不发送历史转写。', 'Optionally discover Chat Completions model IDs; manual IDs do not require discovery.'), operation_id='discoverOptimizationModels', tags=[TAG], response_model=OptimizationModelsResponse, responses=errors)
    async def discover(body: Connection, profile_id: str | None = None, _: None = auth):
        try:
            async with probe_gate:
                return await asyncio.wait_for(engine.discover(connection_input(body, editing(profile_id))), 30)
        except Exception as exc:
            raise HTTPException(422, error_message(exc)) from exc

    @app.post(root + '/verify', summary='验证优化模型 / Verify optimization model', description=api.bilingual('330 秒内用内置示例验证正文、JSON 输出及 Token 回传能力。必要时追加一次合成用量探测。', 'Verify prose, JSON and token reporting with synthetic examples within 330 seconds, including at most one optional usage probe.'), operation_id='verifyOptimizationModel', tags=[TAG], response_model=ConfigurationResponseWithToken, responses=errors)
    async def verify(body: ModelConnection, profile_id: str | None = None, _: None = auth):
        try:
            current = editing(profile_id)
            bound_id = profile_id or current.get("profile_id")
            value = connection_input(body, current)
            async with probe_gate:
                profile = await asyncio.wait_for(engine.verify(value), 330)
            token = uuid.uuid4().hex
            for key in list(probes):
                if probes[key][0] < time.monotonic() or len(probes) >= 16:
                    del probes[key]
            probes[token] = (time.monotonic() + 600, profile, bound_id)
            return {**public_configuration(profile), 'verification_token': token}
        except Exception as exc:
            raise HTTPException(422, error_message(exc)) from exc

    @app.put(root, summary='保存优化配置 / Save optimization configuration', description=api.bilingual('启用需要匹配且有效的验证凭证或未更改的已验证配置；关闭会暂停未完成工作。', 'Enabling requires a matching verified profile. Disabling pauses pending work.'), operation_id='saveOptimizationConfiguration', tags=[TAG], response_model=ConfigurationResponse, responses=errors)
    async def save(body: SaveConfiguration, profile_id: str | None = None, name: str | None = Query(None, min_length=1, max_length=128), _: None = auth):
        async with manager.gate:
            current = editing(profile_id)
            probe = probes.get(body.verification_token or '')
            if probe and (probe[0] <= time.monotonic() or probe[2] != (profile_id or current.get("profile_id"))):
                raise HTTPException(409, "Verify this profile again")
            profile = probe[1] if probe else current
            # A verify/save roundtrip may omit both the draft key and budget.
            candidate = connection_input(body, profile if probe else current)
            candidate.pop('enabled', None)
            candidate.pop('verification_token', None)
            expected = {**profile, '_api_key': store.credential(profile)}
            verified = connection_identity(candidate) == connection_identity(expected) and profile.get('verified_at')
            if body.enabled and not verified:
                raise HTTPException(409, '请先验证所选模型 / Verify the selected model first')
            legacy_limit = candidate['max_llm_calls'] if 'max_llm_calls' in body.model_fields_set else current['max_llm_calls']
            value = {**(profile if verified else candidate), '_api_key': candidate['_api_key'], 'enabled': body.enabled, 'max_llm_calls': legacy_limit, 'max_output_tokens': candidate['max_output_tokens']}
            identifier = uuid.uuid4().hex if profile_id == "new" else profile_id
            store.save_settings(value, profile_id=identifier, name=name)
            manager.wake.set()
            if not store.settings().get("enabled"):
                for job_id in store.summaries():
                    await manager.stop(job_id)
            return public_configuration(store.selected_profile(identifier))

    @app.get(jobs, summary='读取优化状态 / Get optimization status', description=api.bilingual('返回已发布稿与候选摘要、当前阶段及已保存检查进度；生成、有限检查及首轮小结尝试结束才发布。支持 ETag 轮询。', 'Return published/candidate summaries, workflow phase and persisted reviewed_parts/total_parts. Published means generation, bounded checks and initial summary attempts are complete. Supports ETag polling.'), operation_id='getOptimizationStatus', tags=[TAG], response_model=OptimizationStatus, responses=errors)
    def status(job_id: str, request: Request, response: Response, _: None = auth):
        parent(job_id)
        value = public_status(job_id)
        etag = '"' + store.digest(value) + '"'
        if request.headers.get('if-none-match') == etag:
            return Response(status_code=304, headers={'ETag': etag})
        response.headers['ETag'] = etag
        response.headers['Cache-Control'] = 'no-store'
        return value

    def remaining_estimate(item, limit=None):
        if (item['config'].get('compact_workflow_version') == 1 and item['config'].get('analyze_topics')
                and not item['config'].get('reading_plan_ready')):
            result = parent(item['job_id'])['result']
            provisional = packet_policy.prepare(item['config'], result, item['hotwords'])
            return calls.estimate(item['config'], provisional, item['hotwords'], used=item['calls_used'],
                                  limit=limit if limit is not None else item['calls_limit'],
                                  topic_atoms=topics.sources(result) if item['topic_state'] != 'completed' else None,
                                  topic_run_id=item['id'])
        units = store.units(item['id'])
        if item['config'].get('reading_plan_version') != 3 and item['config'].get('compact_workflow_version') != 1:
            for unit in units:
                unit['_parts'] = store.parts(item['id'], unit['ordinal'])
        with db.connect() as c:
            pending = {(r[0], r[1]) for r in c.execute("SELECT kind,item_id FROM optimization_summaries WHERE run_id=? AND state IN ('pending','running','unavailable')", (item['id'],))}
        return calls.estimate(item['config'], units, item['hotwords'], used=item['calls_used'],
                              limit=limit if limit is not None else item['calls_limit'] or calls.LEGACY_LIMIT, pending_insights=pending, topic_atoms=topics.sources(parent(item['job_id'])['result']) if item['topic_state'] not in ('not_requested','completed') else None, topic_run_id=item['id'])

    @app.post(jobs + '/estimate', response_model=CallEstimate, tags=[TAG], operation_id='estimateOptimizationCalls', responses=errors, description=api.bilingual('本地计算完整流程与恢复余量，不调用模型。', 'Estimate the workflow and recovery allowance locally without model calls.'), summary='预估本次调用预算 / Estimate call budget')
    def estimate_calls(job_id: str, body: EstimateRequest, _: None = auth):
        job = parent(job_id)
        if body.run_id:
            item = owned(job_id, body.run_id)
            return remaining_estimate(item, body.max_llm_calls)
        try:
            config, _, _ = new_run_plan(store.selected_profile(body.profile_id), job, body.rewrite_mode, body.analyze_topics, body.max_llm_calls)
        except (engine.ContextWindowError, ValueError) as exc:
            raise HTTPException(409, str(exc)) from exc
        return config['call_estimate']

    @app.get(jobs + '/usage', response_model=CallUsage, tags=[TAG], operation_id='getOptimizationCallUsage', responses=errors, description=api.bilingual('读取此稿实际处理耗时、模型调用和 Token 覆盖情况。历史未知为 null，部分记录为下界。', 'Read active processing time, model attempts and token coverage for this draft. Historical unknowns are null; partial figures are lower bounds.'), summary='读取本次预算用量 / Read call usage')
    def usage(job_id: str, run_id: str = Query(..., pattern=r'^[a-f0-9]{32}$'), _: None = auth):
        owned(job_id, run_id)
        return calls.usage(run_id)

    async def enqueue(job_id, key, body, snapshot=None):
        settings = snapshot or store.selected_profile(body.profile_id)
        if not store.settings().get("enabled") or (body.profile_id and not settings.get("verified_at")):
            raise HTTPException(409, "Enable and verify the selected service")
        if not settings.get('enabled'):
            raise HTTPException(409, '请在系统状态启用表达优化 / Enable expression optimization in System')
        candidate = store.status(job_id)['candidate']
        if body.regenerate and candidate and candidate['requires_regeneration']:
            await manager.stop(job_id)
        def prepare():
            with reader_lease(job_id), speaker_update_lock(job_id):
                job = parent(job_id)
                config, hotwords, units = new_run_plan(settings, job, body.rewrite_mode, body.analyze_topics, body.max_llm_calls)
                config["requested_profile_id"] = body.profile_id
                if body.estimate_fingerprint and body.estimate_fingerprint != config['call_estimate']['fingerprint']:
                    raise api.ApiProblem(409, 'optimization_estimate_stale', '来源或配置已变化，请刷新预估 / Source or configuration changed; refresh estimate', extras={'estimate': config['call_estimate']})
                calls.admit(config['call_estimate'])
                return store.create(job_id, key, body.regenerate, config, engine.source_hash(job['result']), hotwords, units, api.settings.min_free_disk_bytes, topic_result=job['result'] if body.analyze_topics else None)
        try:
            _, replayed = await asyncio.to_thread(prepare)
        except (engine.ContextWindowError, ValueError, FileNotFoundError) as exc:
            raise HTTPException(409, str(exc)) from exc
        return replayed

    async def dispatch_followup():
        async with manager.gate:
            with db.connect() as connection:
                row = connection.execute("""SELECT f.job_id,f.options,f.profile_snapshot FROM optimization_followups f
                    CROSS JOIN jobs j ON j.id=f.job_id WHERE f.error IS NULL AND f.retry_at<=?
                    AND j.state='succeeded' ORDER BY j.finished_at,j.id LIMIT 1""", (time.time(),)).fetchone()
            if row is None:
                return
            try:
                await enqueue(row['job_id'], 'automatic-' + row['job_id'], CreateRequest.model_validate_json(row['options']), json.loads(row['profile_snapshot']) if row['profile_snapshot'] else None)
            except Exception as exc:
                retry = isinstance(exc, HTTPException) and exc.status_code == 429
                delay = int((exc.headers or {}).get('Retry-After', 5)) if retry else 0
                with db.connect() as connection:
                    connection.execute('UPDATE optimization_followups SET error=?,retry_at=? WHERE job_id=?',
                                       (None if retry else error_message(exc), time.time() + delay, row['job_id']))

    manager.dispatch_followup = dispatch_followup

    @app.post(jobs, summary='创建优化任务 / Create optimization', description=api.bilingual('要求 Idempotency-Key；档位默认 rewrite 并保存快照。首次 202、重放 200、冲突 409、队列满 429。', 'Requires Idempotency-Key. rewrite_mode selects polish/rewrite/editorial (default rewrite), saved in the run snapshot and idempotency fingerprint. Returns 202 on creation, 200 on replay, 409 on conflict and 429 at queue capacity.'), operation_id='createTranscriptOptimization', tags=[TAG], response_model=OptimizationStatus, status_code=202, responses=errors)
    async def create(job_id: str, body: CreateRequest, response: Response, idempotency_key: str = Header(..., alias='Idempotency-Key'), _: None = auth):
        key = api.validate_idempotency_key(idempotency_key)
        async with manager.gate:
            if store.replay(job_id, key, body.regenerate, body.rewrite_mode if 'rewrite_mode' in body.model_fields_set else None, body.max_llm_calls, body.analyze_topics, body.profile_id):
                response.status_code = 200
                return public_status(job_id)
            replayed = await enqueue(job_id, key, body)
            manager.wake.set()
            if replayed:
                response.status_code = 200
            return public_status(job_id)

    @app.post(jobs + '/pause', summary='暂停优化 / Pause optimization', description=api.bilingual('暂停整个生成与检查流程，保留已保存正文和检查点；兼容旧 phase 值。', 'Pause the complete optimization workflow, including final checks; preserve committed text and checkpoints. Legacy phase values remain accepted.'), operation_id='pauseTranscriptOptimization', tags=[TAG], response_model=OptimizationStatus, responses=errors)
    async def pause(job_id: str, body: RunRequest, _: None = auth):
        async with manager.gate:
            item = owned(job_id, body.run_id)
            if item['published']:
                raise HTTPException(409, 'Completed draft cannot be paused')
            await manager.stop(job_id)
            return public_status(job_id)

    @app.post(jobs + '/resume', summary='继续优化 / Resume optimization', description=api.bilingual('校验策略、凭据和来源后继续整个流程，复用检查点；已发布稿不能恢复，旧策略候选需要重新生成（409）。', 'Resume the complete optimization workflow after policy, credential and source verification, preserving generation and check progress. Published results cannot be resumed. Obsolete policy candidates require regeneration (409).'), operation_id='resumeTranscriptOptimization', tags=[TAG], response_model=OptimizationStatus, responses=errors)
    async def resume(job_id: str, body: ResumeRequest, _: None = auth):
        async with manager.gate:
            if not store.settings().get('enabled'):
                raise HTTPException(409, '表达优化已关闭 / Optimization is disabled')
            item = owned(job_id, body.run_id)
            try:
                await manager.check_model(item['config'])
            except Exception as exc:
                raise HTTPException(409, error_message(exc)) from exc
            if engine.source_hash(parent(job_id)['result'], source_assignment_version=item['config'].get('source_assignment_version', 1)) != item['source_hash']:
                raise HTTPException(409, 'Source changed; regenerate')
            if item['published']:
                raise HTTPException(409, 'Completed draft cannot be resumed')
            if item['calls_limit'] is not None:
                calls.admit(remaining_estimate(item, body.max_llm_calls))
            store.resume(body.run_id, body.max_llm_calls)
            manager.wake.set()
            return public_status(job_id)

    from .optimization_topics_api import install as install_topics
    install_topics(app, jobs, auth, manager, owned, parent, public_status, errors)

    @app.get(jobs + '/summaries', summary='读取分组与画面小结 / Read group summaries and scene titles', description=api.bilingual('按任务读取小结附加数据，不载入完整正文。v2 包含生成方式、尝试次数、关键词／原文要点标记及分类计数，ready 包括有效兜底。兼容旧稿 not_requested；支持 ETag。', 'Read per-job insights without transcript prose. V2 includes generation method, attempt count, keyword/source-excerpt notices and separate counters; ready includes meaningful fallback. Legacy drafts return not_requested. Supports ETag.'), operation_id='getOptimizationSummaries', tags=[TAG], response_model=SummariesResponse, responses=errors)
    def summaries(job_id: str, request: Request, response: Response, run_id: str = Query(..., pattern=r'^[a-f0-9]{32}$'), _: None = auth):
        owned(job_id, run_id)
        value = insights.read(run_id)
        etag = '"' + store.digest(value) + '"'
        if request.headers.get('if-none-match') == etag:
            return Response(status_code=304, headers={'ETag': etag})
        response.headers.update({'ETag': etag, 'Cache-Control': 'no-store'})
        return value

    @app.post(jobs + '/summaries/retry', summary='补试未生成小结 / Retry missing summaries', description=api.bilingual('仅补试已发布稿中未生成的小结，保留正文与成功项。要求 Idempotency-Key；首次入队 202、重放或无工作 200、冲突或旧稿 409、队列或磁盘限制 429。使用原模型、来源和窗口快照。', 'Retry missing insights of a published draft, preserving prose and successful items. Requires Idempotency-Key: 202 queued, 200 replay/no work, 409 conflict/legacy, 429 queue/disk limit. Uses original model, source and context snapshots.'), operation_id='retryOptimizationSummaries', tags=[TAG], response_model=OptimizationStatus, status_code=202, responses=errors)
    async def retry_summaries(job_id: str, body: ResumeRequest, response: Response, idempotency_key: str = Header(..., alias='Idempotency-Key'), _: None = auth):
        key = api.validate_idempotency_key(idempotency_key)
        async with manager.gate:
            item = owned(job_id, body.run_id)
            if insights.replay(job_id, body.run_id, key, body.max_llm_calls):
                response.status_code = 200
                return public_status(job_id)
            if not store.settings().get('enabled'):
                raise HTTPException(409, '表达优化已关闭 / Optimization is disabled')
            if item['topic_state'] in ('queued', 'running'):
                raise HTTPException(409, 'Wait for active topic discovery / 请等待议题处理完成')
            if not item['published'] or not item['summary_version']:
                raise HTTPException(409, '请重新优化旧稿 / Regenerate to add summaries to a legacy draft')
            try:
                await manager.check_model(item['config'])
            except Exception as exc:
                raise HTTPException(409, error_message(exc)) from exc
            with reader_lease(job_id), speaker_update_lock(job_id):
                if engine.source_hash(parent(job_id)['result'], source_assignment_version=item['config'].get('source_assignment_version', 1)) != item['source_hash']:
                    raise HTTPException(409, 'Source changed; regenerate')
                if item['calls_limit'] is not None:
                    calls.admit(remaining_estimate(item, body.max_llm_calls))
                queued = insights.retry(body.run_id, key, api.settings.min_free_disk_bytes, max_llm_calls=body.max_llm_calls)
            manager.wake.set()
            if not queued:
                response.status_code = 200
            return public_status(job_id)

    @app.post(jobs + '/summaries/pause', summary='暂停小结补试 / Pause summary retry', description=api.bilingual('停止已发布稿的小结补试，保留正文、成功项和中间检查点。未发布稿请使用暂停整个优化流程。', 'Pause auxiliary work for a published draft; preserve prose, successful insights and intermediate checkpoints. Use workflow pause for an unpublished draft.'), operation_id='pauseOptimizationSummaries', tags=[TAG], response_model=OptimizationStatus, responses=errors)
    async def pause_summaries(job_id: str, body: RunRequest, _: None = auth):
        async with manager.gate:
            item = owned(job_id, body.run_id)
            if not item['published']:
                raise HTTPException(409, 'Pause the optimization workflow instead')
            insights.pause(body.run_id)
            if item['summary_state'] == 'running' and manager.current_id == body.run_id and manager.current:
                manager.current.cancel()
                await asyncio.gather(manager.current, return_exceptions=True)
            return public_status(job_id)

    @app.get(jobs + '/result', summary='读取优化稿 / Read optimized transcript', description=api.bilingual('章节稿 v3 返回按时间排列的 chapters、带说话人的 paragraphs 和可选全片 topics，整稿完成后发布。读取已完成正文及不可变来源；阅读计划v2按议题边界冻结讲述片段，画面为关联资料。生成、检查及首轮小结尝试结束才可读和导出，未发布候选返回 409。新版流程对高风险改写保存复核结论或恢复原句，并记录处理方式。', 'Version 3 publishes chronological chapters, speaker turns and optional recording-wide topics together. Read completed source-backed prose in one SQLite snapshot; reading plan v2 fixes topic-bounded fragments with associated scenes. Generation, bounded checks and initial summary attempts must finish before publication; candidates return 409. complete means readable and exportable. Risky edits may be restored to their source wording before publication, with the review method recorded. Video paragraphs belong to one scene. Paragraph generation_method identifies model/basic_cleanup/mixed; nested group_summary and title_summary use their separate insight methods and fallback notices.'), operation_id='getOptimizedTranscript', tags=[TAG], response_model=OptimizedResult, responses=errors)
    def result(job_id: str, run_id: str = Query(..., pattern=r'^[a-f0-9]{32}$'), _: None = auth):
        with reader_lease(job_id), speaker_update_lock(job_id):
            owned(job_id, run_id)
            try:
                return engine.reading_result(parent(job_id)['result'], run_id)
            except ValueError as exc:
                raise HTTPException(409, str(exc)) from exc

    @app.delete(jobs, summary='删除优化 / Delete optimization', description=api.bilingual('要求 purge=true；取消相关请求并清理正文、批次、检查记录和导出缓存。', 'Requires purge=true. Cancel generation and delete drafts, checkpoints and export caches.'), operation_id='deleteTranscriptOptimization', tags=[TAG], status_code=204, responses=errors)
    async def delete(job_id: str, purge: bool = Query(False), _: None = auth):
        if not purge:
            raise HTTPException(409, 'Set purge=true / 请确认删除优化数据')
        async with manager.gate:
            parent(job_id)
            with deletion_guard(job_id) as allowed:
                if not allowed:
                    raise HTTPException(409, '正在读取任务，请稍后重试 / Task is being read; retry shortly')
                await manager.stop(job_id, deleting=True)
                await asyncio.to_thread(store.delete, job_id)
        return Response(status_code=204)
