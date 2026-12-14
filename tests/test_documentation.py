from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path
from urllib.parse import unquote


ROOT = Path(__file__).resolve().parent.parent
PUBLIC_DOCS = (
    ROOT / "README.md",
    ROOT / "README_CN.md",
    ROOT / "BRAND_NOTICE.md",
    ROOT / "THIRD_PARTY_NOTICES.md",
    ROOT / "AGENTS.md",
    ROOT / "CONTRIBUTING.md",
    ROOT / "docs" / "API.md",
    ROOT / "docs" / "EXPRESSION_OPTIMIZATION.md",
    ROOT / "docs" / "EXPRESSION_OPTIMIZATION_VALIDATION.md",
    ROOT / "docs" / "EXPRESSION_OPTIMIZATION_PACKETS_VALIDATION.md",
    ROOT / "docs" / "ASR_ENHANCEMENT.md",
    ROOT / "docs" / "LIBRARY.md",
    ROOT / "docs" / "WORKSPACES.md",
    ROOT / "docs" / "DOCUMENT_TTS.md",
    ROOT / "docs" / "VIDEO_TRANSCRIPTION.md",
    ROOT / "docs" / "DOCUMENT_TTS_VALIDATION.md",
    ROOT / "docs" / "ARCHITECTURE.md",
    ROOT / "docs" / "HTTPS.md",
    ROOT / "docs" / "INSTALL.md",
    ROOT / "docs" / "WINDOWS.md",
    ROOT / "docs" / "TROUBLESHOOTING.md",
    ROOT / "docs" / "UPGRADE.md",
    ROOT / "docs" / "DEPENDENCIES.md",
)

MARKDOWN_TARGET = re.compile(r"!?\[[^\]]*\]\(([^)]+)\)")
HTML_TARGET = re.compile(r"(?:href|src)=\"([^\"]+)\"")


def _relative_targets(path: Path) -> list[Path]:
    text = path.read_text(encoding="utf-8")
    targets = [*MARKDOWN_TARGET.findall(text), *HTML_TARGET.findall(text)]
    resolved: list[Path] = []
    for raw_target in targets:
        target = raw_target.strip().split("#", 1)[0].split("?", 1)[0]
        if not target or target.startswith(("#", "/", "http://", "https://", "mailto:")):
            continue
        resolved.append((path.parent / unquote(target)).resolve())
    return resolved


def test_public_document_relative_links_exist() -> None:
    missing = [
        f"{document.relative_to(ROOT)} -> {target.relative_to(ROOT) if target.is_relative_to(ROOT) else target}"
        for document in PUBLIC_DOCS
        for target in _relative_targets(document)
        if not target.exists()
    ]
    assert not missing, "Missing documentation targets:\n" + "\n".join(missing)

    # Local ignored files can hide broken links in CI and release source archives.
    if (ROOT / ".git").exists() and shutil.which("git"):
        tracked = {
            (ROOT / name).resolve()
            for name in subprocess.check_output(
                ["git", "ls-files", "-z"], cwd=ROOT, text=True,
            ).split("\0") if name
        }
        unpublished = [
            f"{document.relative_to(ROOT)} -> {target}"
            for document in PUBLIC_DOCS
            for target in _relative_targets(document)
            if target.is_file() and target not in tracked
        ]
        assert not unpublished, "Documentation links must ship in Git:\n" + "\n".join(unpublished)



def test_readmes_keep_parallel_information_architecture() -> None:
    english = (ROOT / "README.md").read_text(encoding="utf-8")
    chinese = (ROOT / "README_CN.md").read_text(encoding="utf-8")
    section_pairs = (
        ("Interface preview", "界面预览"),
        ("What it does", "主要能力"),
        ("Compatibility and hardware", "兼容性与硬件"),
        ("Quick Start", "快速开始"),
        ("How it works", "工作原理"),
        ("API and integrations", "API 与集成"),
        ("Documentation", "文档"),
        ("Security and data ownership", "安全与数据归属"),
        ("Support and contributing", "支持与贡献"),
        ("License", "许可证"),
    )
    english_positions = [english.index(f"## {heading}") for heading, _ in section_pairs]
    chinese_positions = [chinese.index(f"## {heading}") for _, heading in section_pairs]
    assert english_positions == sorted(english_positions)
    assert chinese_positions == sorted(chinese_positions)
    assert "README_CN.md" in english
    assert "README.md" in chinese


def test_audio_enhancement_docs_match_controls_storage_and_model_notices() -> None:
    english = (ROOT / "README.md").read_text(encoding="utf-8")
    chinese = (ROOT / "README_CN.md").read_text(encoding="utf-8")
    assert "One Audio enhancement switch" in english
    assert "Separate switches default on" not in english
    assert "一个“音频增强”总开关" in chinese
    assert "两个开关默认开启" not in chinese

    preferences = (ROOT / "frontend/src/lib/preferences.ts").read_text(encoding="utf-8")
    key = re.search(r"export const asrPreferencesKey='([^']+)'", preferences).group(1)
    workspace = (ROOT / "docs/WORKSPACES.md").read_text(encoding="utf-8")
    assert key in workspace
    assert "ASR v4 localStorage" not in workspace

    notices = (ROOT / "THIRD_PARTY_NOTICES.md").read_text(encoding="utf-8")
    install = (ROOT / "docs/INSTALL.md").read_text(encoding="utf-8")
    assert "asr/licenses/UL-UNAS-MIT.txt" in notices
    assert "UL-UNAS-DNS3" in notices and "UL-UNAS-DNS3" in install
    assert "experimental" in install and "GTCRN" in install


def test_public_brand_notice_preserves_license_and_identity_boundaries() -> None:
    english = (ROOT / "README.md").read_text(encoding="utf-8")
    chinese = (ROOT / "README_CN.md").read_text(encoding="utf-8")
    notice = (ROOT / "BRAND_NOTICE.md").read_text(encoding="utf-8")

    assert "BRAND_NOTICE.md" in english and "BRAND_NOTICE.md" in chinese
    assert "has not been authorized, sponsored, approved, or endorsed" in english
    assert "未获得 CD PROJEKT RED、R. Talsorian Games 或任何相关权利方的授权、赞助、认可或背书" in chinese
    assert "maintained on a non-commercial basis" in notice
    assert "不会给 Apache 许可的材料增加非商业限制" in notice
    assert "Section 6" in notice
    assert "CD PROJEKT RED Fan Content Guidelines" in notice


def test_readme_assets_are_bounded_and_reproducible() -> None:
    asset_dir = ROOT / "docs" / "assets" / "readme"
    for locale in ("en-US", "zh-CN"):
        for name in ("asr-workspace.webp", "tts-workspace.webp", "job-history.webp", "api-docs.webp"):
            path = asset_dir / locale / name
            assert path.is_file()
            assert path.stat().st_size < 500_000
    assert (asset_dir / "social-preview.png").stat().st_size < 1_000_000
    for stale_name in ("asr-workspace.webp", "tts-workspace.webp", "job-history.webp"):
        assert not (asset_dir / stale_name).exists()

    english = (ROOT / "README.md").read_text(encoding="utf-8")
    chinese = (ROOT / "README_CN.md").read_text(encoding="utf-8")
    assert english.count("docs/assets/readme/en-US/") == 4
    assert "docs/assets/readme/zh-CN/" not in english
    assert chinese.count("docs/assets/readme/zh-CN/") == 4
    assert "docs/assets/readme/en-US/" not in chinese

    capture_script = (ROOT / "scripts" / "capture_readme_assets.mjs").read_text(encoding="utf-8")
    assert "audio-intel:ui-locale:v1" in capture_script
    assert "locale:'zh-CN'" in capture_script
    assert "locale:'en-US'" in capture_script
    assert "api-docs.webp" in capture_script
    assert "`${baseUrl}/docs`" in capture_script


def test_docs_do_not_link_to_removed_chinese_readme_anchor() -> None:
    stale = "README.md#局域网-https-与浏览器录音"
    assert all(stale not in path.read_text(encoding="utf-8") for path in PUBLIC_DOCS)


def test_deployment_docs_keep_full_and_cpu_profile_contracts() -> None:
    english = (ROOT / "README.md").read_text(encoding="utf-8")
    chinese = (ROOT / "README_CN.md").read_text(encoding="utf-8")
    windows = (ROOT / "docs" / "WINDOWS.md").read_text(encoding="utf-8")
    architecture = (ROOT / "docs" / "ARCHITECTURE.md").read_text(encoding="utf-8")
    dependencies = (ROOT / "docs" / "DEPENDENCIES.md").read_text(encoding="utf-8")
    agents = (ROOT / "AGENTS.md").read_text(encoding="utf-8")

    assert "recommended **full** profile" in english
    assert "默认且推荐的 **full 全量配置**" in chinese
    for document in (english, chinese, windows):
        assert r".\service.cmd setup all --profile cpu" in document
    assert r"\.\service.cmd setup all --profile cpu" not in windows
    assert "models plus project runtimes" in english
    assert "下载/安装缓存和任务数据另计" in chinese

    assert "default to GPU at submission time in the recommended full deployment" in architecture
    assert "default to CPU in the CPU-only deployment" in architecture
    assert "503 gpu_runtime_not_installed" in architecture
    assert ".runtime/deployment-profile" in architecture
    assert "complete executor process tree to exit" in architecture
    assert "2.11.0+cu130（full）" in dependencies
    assert "2.11.0+cpu（CPU-only）" in dependencies
    assert "SQLite schema v23 data" in agents


def test_transcript_guide_overviews_describe_reading_modes_and_external_processing() -> None:
    english = (ROOT / "README.md").read_text(encoding="utf-8")
    chinese = (ROOT / "README_CN.md").read_text(encoding="utf-8")
    assert "full-source and overview reading and export" in english
    assert "original transcript text sent to your configured" in english
    assert "完整原稿和速览两种阅读与导出方式" in chinese
    assert "原稿文字发送到用户配置的" in chinese


def test_api_markdown_examples_use_public_contract_values() -> None:
    api_guide = (ROOT / "docs" / "API.md").read_text(encoding="utf-8")

    assert "voice_mode=inline_clone" in api_guide
    assert "voice_mode=clone" not in api_guide
    assert "one comma-separated `hotword_list_ids` form field" in api_guide
    assert "`gpu_runtime_not_installed` problem code" in api_guide
    assert "/api/v1/tls/bootstrap" in api_guide
    assert "OpenAPI `info.version`" in api_guide


def test_contributing_docs_require_translation_parity() -> None:
    contributing = (ROOT / "CONTRIBUTING.md").read_text(encoding="utf-8")

    assert "frontend/src/i18n/locales/zh-CN.json" in contributing
    assert "en-US.json" in contributing
    assert "--dir frontend check:i18n" in contributing
    assert "every platform/profile lock together" in contributing


def test_release_docs_require_tag_and_api_version_consistency() -> None:
    contributing = (ROOT / "CONTRIBUTING.md").read_text(encoding="utf-8")

    assert "git fetch origin --tags --prune" in contributing
    assert "RELEASE_VERSION" in contributing
    assert "frontend/package.json" in contributing
    assert "/api/v1/health" in contributing
    assert "OpenAPI `info.version`" in contributing


def test_document_tts_docs_cover_imports_retries_and_streaming():
    api = (ROOT / "docs/API.md").read_text(encoding="utf-8")
    architecture = (ROOT / "docs/ARCHITECTURE.md").read_text(encoding="utf-8")
    upgrade = (ROOT / "docs/UPGRADE.md").read_text(encoding="utf-8")
    for path in ("/api/v1/tts/document-imports", "/api/v1/tts/document-jobs", "/retry"):
        assert path in api
    assert "storage_bytes" in api and "start_offset/end_offset" in api
    assert "Schema v11" in architecture and "Document imports" in architecture
    assert "v0.1.12" in upgrade and "sessionStorage" in upgrade


def test_document_guide_keeps_api_workflow_and_resource_configuration() -> None:
    guide = (ROOT / "docs" / "DOCUMENT_TTS.md").read_text(encoding="utf-8")
    for endpoint in (
        "/api/v1/tts/document-imports", "/api/v1/tts/document-jobs",
        "/api/v1/jobs/{job_id}/document/sections",
    ):
        assert endpoint in guide
    for field in ("Idempotency-Key", "preview_revision", "section_ids"):
        assert field in guide
    for setting in (
        "MAX_DOCUMENT_BYTES", "MAX_DOCUMENT_CHARS", "MAX_DOCUMENT_SECTIONS",
        "MAX_DOCUMENT_DOWNLOADS", "DOCUMENT_PARSE_SECONDS",
        "DOCUMENT_PARSE_MEMORY_BYTES", "DOCUMENT_ARCHIVE_BYTES",
    ):
        assert f"AUDIO_INTEL_{setting}" in guide
    assert "scripts/tts_document.py" in guide and "--preview-only" in guide
    assert "SQLite v11" in guide
    for name in ("README.md", "README_CN.md"):
        assert any(
            line.startswith("| [") and "docs/DOCUMENT_TTS.md)" in line
            for line in (ROOT / name).read_text(encoding="utf-8").splitlines()
        )


def test_current_transcription_documentation_matches_public_entrypoints():
    from audio_intel import video_uploads
    chinese = (ROOT / 'README_CN.md').read_text(encoding='utf-8')
    english = (ROOT / 'README.md').read_text(encoding='utf-8')
    assert '新建音频转写 / 新建视频转写 / 任务与结果' in chinese
    assert '八个原生异步' in chinese and 'eight native asynchronous' in english
    api = (ROOT / 'docs/API.md').read_text(encoding='utf-8')
    lifecycle = api.split('## Native asynchronous lifecycle')[1].split('Generate one key')[0]
    assert '/api/v1/asr/video-jobs' in lifecycle
    assert lifecycle.count('- `POST ') == 8
    for name in ('INSTALL.md', 'WINDOWS.md'):
        text = (ROOT / 'docs' / name).read_text(encoding='utf-8')
        assert '仅从 v18 或更早版本跨入 v19' in text and 'UPGRADE.md' in text
        assert '自动迁移到 schema v11' not in text
    guide = (ROOT / 'docs/VIDEO_TRANSCRIPTION.md').read_text(encoding='utf-8')
    for suffix in video_uploads.VIDEO_FORMATS:
        assert suffix.upper() in guide
    assert '25 GiB' in guide and '4 GiB' in guide
    assert 'job_id' in guide and 'Retry-After' in guide
    assert 'transcription-ci-lessons' in (ROOT / 'docs/TROUBLESHOOTING.md').read_text(encoding='utf-8')


def test_locale_objects_have_unique_keys() -> None:
    import json

    def unique_object(pairs):
        value = {}
        for key, item in pairs:
            assert key not in value, f"Duplicate translation key: {key}"
            value[key] = item
        return value

    for path in (ROOT / 'frontend/src/i18n/locales').glob('*.json'):
        json.loads(path.read_text(encoding='utf-8'), object_pairs_hook=unique_object)


def test_ssd_wear_principle_is_visible_in_project_guidance() -> None:
    for name in ("README.md", "README_CN.md", "AGENTS.md", "CONTRIBUTING.md", "docs/ARCHITECTURE.md"):
        text = (ROOT / name).read_text(encoding="utf-8")
        assert "SSD" in text and ("wear" in text or "磨损" in text), name
