from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from .deployment import DeploymentProfile, default_compute_device, read_deployment_profile


ROOT = Path(__file__).resolve().parent.parent


def _path(name: str, default: str) -> Path:
    value = Path(os.getenv(name, default))
    return value if value.is_absolute() else (ROOT / value).resolve()


def _optional_path(name: str) -> Path | None:
    value = os.getenv(name, "").strip()
    if not value:
        return None
    path = Path(value)
    return path if path.is_absolute() else (ROOT / path).resolve()


def _chunk_input() -> str:
    value = os.getenv('AUDIO_INTEL_ASR_CHUNK_INPUT', '').strip() or 'range'
    if value not in {'range', 'wav'}:
        raise ValueError('AUDIO_INTEL_ASR_CHUNK_INPUT must be range or wav')
    return value


@dataclass(frozen=True)
class Settings:
    asr_chunk_input: str = _chunk_input()
    speaker_verification: bool = os.getenv("AUDIO_INTEL_SPEAKER_VERIFICATION_V2") == "1"
    root: Path = ROOT
    data_dir: Path = _path("AUDIO_INTEL_DATA_DIR", "data")
    temp_dir: Path = _path("AUDIO_INTEL_TEMP_DIR", "tmp")
    cache_dir: Path = _path("AUDIO_INTEL_CACHE_DIR", "cache")
    log_dir: Path = _path("AUDIO_INTEL_LOG_DIR", "logs")
    run_dir: Path = _path("AUDIO_INTEL_RUN_DIR", "run")
    models_dir: Path = _path("AUDIO_INTEL_MODELS_DIR", "models")
    frontend_dir: Path = _path("AUDIO_INTEL_FRONTEND_DIR", "frontend/dist")
    deployment_profile: DeploymentProfile = read_deployment_profile(ROOT)
    host: str = os.getenv("AUDIO_INTEL_HOST", "0.0.0.0")
    port: int = int(os.getenv("AUDIO_INTEL_PORT", "20810"))
    protocol: str = os.getenv("AUDIO_INTEL_PROTOCOL", "http").strip().lower() or "http"
    tls_cert_file: Path | None = _optional_path("AUDIO_INTEL_TLS_CERT_FILE")
    tls_key_file: Path | None = _optional_path("AUDIO_INTEL_TLS_KEY_FILE")
    tls_ca_file: Path | None = _optional_path("AUDIO_INTEL_TLS_CA_FILE")
    api_key: str = os.getenv("AUDIO_INTEL_API_KEY", "").strip()
    enabled_services: frozenset[str] = frozenset(
        item.strip() for item in os.getenv("AUDIO_INTEL_SERVICES", "asr,tts").split(",") if item.strip()
    )
    max_upload_bytes: int = int(os.getenv("AUDIO_INTEL_MAX_UPLOAD_BYTES", str(4 * 1024**3)))
    max_video_upload_bytes: int = int(os.getenv("AUDIO_INTEL_MAX_VIDEO_UPLOAD_BYTES", str(25 * 1024**3)))
    video_upload_chunk_bytes: int = 32 * 1024**2
    video_upload_idle_seconds: int = 24 * 3600
    video_upload_lifetime_seconds: int = 7 * 24 * 3600
    max_tts_chars: int = int(os.getenv("AUDIO_INTEL_MAX_TTS_CHARS", "50000"))
    max_document_bytes: int = int(os.getenv("AUDIO_INTEL_MAX_DOCUMENT_BYTES", str(100 * 1024**2)))
    max_document_chars: int = int(os.getenv("AUDIO_INTEL_MAX_DOCUMENT_CHARS", "5000000"))
    max_document_sections: int = int(os.getenv("AUDIO_INTEL_MAX_DOCUMENT_SECTIONS", "2000"))
    document_parse_seconds: int = int(os.getenv("AUDIO_INTEL_DOCUMENT_PARSE_SECONDS", "600"))
    document_parse_memory_bytes: int = int(os.getenv("AUDIO_INTEL_DOCUMENT_PARSE_MEMORY_BYTES", str(2 * 1024**3)))
    document_archive_bytes: int = int(os.getenv("AUDIO_INTEL_DOCUMENT_ARCHIVE_BYTES", str(256 * 1024**2)))
    max_document_downloads: int = int(os.getenv("AUDIO_INTEL_MAX_DOCUMENT_DOWNLOADS", "2"))
    max_queued_asr: int = int(os.getenv("AUDIO_INTEL_MAX_QUEUED_ASR", "5"))
    asr_memory_budget_bytes: int = max(0, int(os.getenv("AUDIO_INTEL_ASR_MEMORY_BUDGET_BYTES", "0")))
    asr_audio_cache_max_bytes: int = max(0, int(os.getenv("AUDIO_INTEL_ASR_AUDIO_CACHE_MAX_BYTES", str(4 * 1024**3))))
    asr_work_budget_bytes: int = max(0, int(os.getenv("AUDIO_INTEL_ASR_WORK_BUDGET_BYTES", "0")))
    max_queued_tts: int = int(os.getenv("AUDIO_INTEL_MAX_QUEUED_TTS", "5"))
    max_concurrent_submissions: int = int(
        os.getenv("AUDIO_INTEL_MAX_CONCURRENT_SUBMISSIONS", "2")
    )
    min_free_disk_bytes: int = int(
        os.getenv("AUDIO_INTEL_MIN_FREE_DISK_BYTES", str(5 * 1024**3))
    )
    worker_poll_seconds: float = float(os.getenv("AUDIO_INTEL_WORKER_POLL_SECONDS", "1"))
    cancel_grace_seconds: float = float(os.getenv("AUDIO_INTEL_CANCEL_GRACE_SECONDS", "1"))
    executor_idle_seconds: float = max(
        0.0, float(os.getenv("AUDIO_INTEL_EXECUTOR_IDLE_SECONDS", "60"))
    )
    mock_mode: bool = os.getenv("AUDIO_INTEL_MOCK_MODE", "0").lower() in {"1", "true", "yes"}

    @property
    def database_path(self) -> Path:
        return self.data_dir / "audio_intel.sqlite3"

    @property
    def default_compute_device(self) -> str:
        return default_compute_device(self.deployment_profile)

    @property
    def jobs_dir(self) -> Path:
        return self.data_dir / "jobs"

    @property
    def voices_dir(self) -> Path:
        return self.data_dir / "voices"

    @property
    def voiceprints_dir(self) -> Path:
        return self.data_dir / "voiceprints"

    def ensure_directories(self) -> None:
        for path in (
            self.data_dir,
            self.jobs_dir,
            self.voices_dir,
            self.voiceprints_dir,
            self.temp_dir,
            self.cache_dir,
            self.log_dir,
            self.run_dir,
            self.models_dir,
        ):
            path.mkdir(parents=True, exist_ok=True)


settings = Settings()
