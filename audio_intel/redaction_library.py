"""Server-owned redaction settings and read-consistent export policies."""
import hashlib
import json
from sqlite3 import Connection

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator

from . import db
from .hotwords import SYSTEM_HOTWORD_LIST_ID, SYSTEM_SHORT_HOTWORD_LIST_ID
from .transcript_export import Replacement, TranscriptExportRequest, initials


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    replacements: list[Replacement] = Field(default_factory=list, max_length=100)
    full_names: bool = False
    short_names: bool = False

    @field_validator("replacements")
    @classmethod
    def unique(cls, rules):
        if len({rule.source for rule in rules}) != len(rules):
            raise ValueError("Duplicate replacement source")
        for rule in rules:
            if ("=" in rule.source or any("\n" in v or "\r" in v or v != v.strip()
                                          for v in (rule.source, rule.target))):
                raise ValueError("Use a single source=target line per library rule")
        return rules


class Revision(BaseModel):
    revision: str


class Summary(Revision):
    count: int
    full_names: bool
    short_names: bool


class SaveSettings(Settings):
    revision: str


def stored(connection: Connection) -> dict | None:
    row = connection.execute("SELECT settings FROM transcript_redaction WHERE id=1").fetchone()
    return json.loads(row[0]) if row else None


def save(connection: Connection, settings: dict) -> None:
    connection.execute("INSERT OR REPLACE INTO transcript_redaction VALUES(1,?)",
                       (json.dumps(settings, ensure_ascii=False),))


def revision(settings: dict | None) -> str:
    return hashlib.sha256(json.dumps(settings, sort_keys=True).encode()).hexdigest()


def resolve(policy: TranscriptExportRequest, expected_revision: str | None = None) -> None:
    if not policy.redact or "replacements" in policy.model_fields_set:
        return
    with db.connect() as connection:
        connection.execute("BEGIN")
        raw = stored(connection)
        if expected_revision is not None and expected_revision != revision(raw):
            raise HTTPException(412, "脱敏配置已更改 / Redaction settings changed")
        settings = Settings.model_validate(raw or {})
        policy.replacements = settings.replacements
        for enabled, identifier in ((settings.full_names, SYSTEM_HOTWORD_LIST_ID),
                                    (settings.short_names, SYSTEM_SHORT_HOTWORD_LIST_ID)):
            if enabled:
                row = connection.execute("SELECT terms_json FROM asr_hotword_lists WHERE id=?", (identifier,)).fetchone()
                for name in json.loads(row[0]):
                    policy._names[name] = initials(name, "•")
