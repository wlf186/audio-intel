"""Job-private, transactional lossless audio for an unfinished section."""
import hashlib
import sqlite3
from pathlib import Path

import numpy as np


class SectionAudio:
    def __init__(self, directory: Path, section_id: str):
        directory.mkdir(exist_ok=True)
        self.path = directory / (section_id + '.sqlite3')
        self.db = sqlite3.connect(self.path)
        self.db.execute('CREATE TABLE IF NOT EXISTS audio (idx INTEGER PRIMARY KEY, text_hash TEXT, rate INTEGER, digest TEXT, pcm BLOB)')

    def save(self, index, text, audio, rate):
        pcm = np.asarray(audio, dtype='<f4').reshape(-1).tobytes()
        with self.db:
            self.db.execute('INSERT OR REPLACE INTO audio VALUES (?,?,?,?,?)',
                            (index, hashlib.sha256(text.encode()).hexdigest(), rate, hashlib.sha256(pcm).hexdigest(), pcm))

    def read(self, index, text):
        row = self.db.execute('SELECT rate,digest,pcm FROM audio WHERE idx=? AND text_hash=?',
                              (index, hashlib.sha256(text.encode()).hexdigest())).fetchone()
        if row and row[2] and hashlib.sha256(row[2]).hexdigest() == row[1]:
            return np.frombuffer(row[2], dtype='<f4'), row[0]
        return None
