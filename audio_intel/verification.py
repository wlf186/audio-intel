"""Shared metadata for the local CAM++ verification cache."""
import json
from functools import lru_cache
from typing import Any

from .model_registry import model_manifest


@lru_cache(maxsize=1)
def policy() -> str:
    revision = next(m["revision"] for m in model_manifest() if m["name"] == "CAM++")
    return f"verification-2/{revision}"


def cached_analysis(sample: dict[str, Any]) -> dict[str, Any]:
    try:
        data = json.loads(sample.get("verification_json") or "{}")
    except (ValueError, TypeError):
        return {}
    if (isinstance(data, dict) and data.get("policy") == policy()
            and data.get("revision") == sample.get("audio_revision", "0")):
        return data
    return {}


def exclusion_reason(sample: dict, v2: bool) -> str | None:
    if sample.get("state") != "ready" or not sample.get("audio_path"):
        return "unavailable"
    if v2:
        duration = sample.get("duration")
        if duration is not None and duration < 2:
            return "duration"
        if cached_analysis(sample).get("signal") == "short":
            return "speech"
    return None


def preview(sample: dict, v2: bool) -> str:
    reason = exclusion_reason(sample, v2)
    if reason:
        return reason
    if v2:
        return "usable" if cached_analysis(sample).get("vector") else "unknown"
    if sample.get("embedding"):
        return "usable"
    return "embedding" if sample.get("embedding_error") else "unknown"


class Coverage:
    """Bound detail size independently of the full counters."""
    def __init__(self, people: list[dict]):
        self.total = sum(len(person.get("samples", [])) for person in people)
        self.excluded: list[dict] = []
        self.reasons: dict[str, int] = {}

    def exclude(self, person: dict, sample: dict | None, reason: str) -> None:
        self.reasons[reason] = self.reasons.get(reason, 0) + 1
        if len(self.excluded) < 100:
            self.excluded.append(dict(person=person["name"], note=person.get("note"),
                                      sample=(sample or {}).get("name"), reason=reason))

    def report(self, indexed_people: int) -> dict:
        return dict(indexed_people=indexed_people, total_samples=self.total,
                    excluded=self.excluded, reason_counts=self.reasons)
