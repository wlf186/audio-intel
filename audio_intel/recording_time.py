"""Resolve a single trustworthy time label for a standalone transcript."""
from datetime import datetime
from pathlib import Path
import re
from typing import Annotated

from pydantic import AfterValidator

SOURCE_PATTERN = r'^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?(?:Z|[+-]\d\d:\d\d)$'


def _parse(value: str) -> datetime | None:
    if not isinstance(value, str) or len(value) > 64:
        return None
    value = value.strip()
    if not re.fullmatch(r'\d{4}[-:]\d\d[-:]\d\d[T ]\d\d:\d\d:\d\d(?:\.\d+)?(?:Z|[+-]\d\d:?\d\d)?', value):
        return None
    if re.search(r'[+-]\d\d:?[6-9]\d$', value):
        return None
    try:
        stamp = datetime.fromisoformat(value[:10].replace(':', '-') + value[10:])
    except ValueError:
        return None
    if stamp.replace(tzinfo=None) in (datetime(1, 1, 1), datetime(1904, 1, 1), datetime(1970, 1, 1)):
        return None
    return stamp


def _recorded(path: Path) -> datetime | None:
    import av

    # Limit total bytes across seeks, including malformed or unusually large tags.
    with path.open('rb') as source:
        class Probe:
            seek = source.seek
            tell = source.tell
            remaining = 4 * 1024**2

            def read(self, size):
                block = source.read(min(size, self.remaining) if size >= 0 else self.remaining)
                self.remaining -= len(block)
                return block

        with av.open(Probe(), options={'probesize': '1048576', 'analyzeduration': '500000',
                                      'protocol_whitelist': 'pipe'}) as media:
            tags = [{k.lower(): v for k, v in item.metadata.items()}
                    for item in (media, *media.streams.video, *media.streams.audio)]
            for key in ('com.apple.quicktime.creationdate', 'datetimeoriginal', 'recording_time',
                        'origination', 'date', 'creation_time'):
                for group in tags:
                    value = group.get(key, '')
                    if key == 'origination':
                        value = group.get('origination_date', '') + ' ' + group.get('origination_time', '')
                    if stamp := _parse(value):
                        return stamp
    return None


def source_time(job: dict, root: Path, english: bool) -> str:
    request = job.get('request') or {}
    candidates = []
    try:
        path = Path(request['input_path']).resolve()
        if path.is_relative_to((root / 'input').resolve()) and path.is_file():
            candidates.append(('录制时间', 'Recorded', _recorded(path)))
    except (KeyError, OSError, ValueError, RuntimeError, TypeError, OverflowError):
        pass
    candidates.extend([
        ('文件创建时间', 'File created', _parse(request.get('source_created_at', ''))),
        ('文件修改时间', 'File modified', _parse(request.get('source_modified_at', ''))),
        ('任务提交时间', 'Job submitted', _parse(job.get('created_at', ''))),
    ])
    for zh, en, stamp in candidates:
        if stamp:
            value = stamp.isoformat(' ', timespec='seconds')
            if stamp.tzinfo:
                value = value[:19] + ' UTC' + value[19:]
            return (en + ': ' if english else zh + '：') + value
    return ''


def validate_source_time(value: str) -> str:
    if len(value) > 64 or not re.fullmatch(SOURCE_PATTERN, value) or not _parse(value):
        raise ValueError('Expected a valid ISO 8601 file timestamp with UTC offset')
    return value


SourceTime = Annotated[str, AfterValidator(validate_source_time)]
