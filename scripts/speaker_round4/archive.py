"""Resumable non-overlapping range reads to one bounded file."""

import os
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor

from scripts.speaker_round4.common import ROOT, check

SIZE = 7063541045
URL = "https://openslr.trmal.net/resources/111/train_L.tar.gz"


def run():
    path = ROOT / "ali.tgz"
    ledger = ROOT / "ranges"
    if not ledger.exists():
        ledger.write_text(str(path.stat().st_size if path.exists() else 0) + "\n")
    offset, *done = map(int, ledger.read_text().splitlines())
    chunk = 8 * 2**20
    with path.open("r+b" if path.exists() else "w+b") as f, ledger.open("a") as log:

        def block(a):
            check()
            stop = min(a + chunk, SIZE)
            pos = a
            for attempt in range(6):
                try:
                    req = urllib.request.Request(
                        URL.replace(
                            "openslr.trmal.net",
                            ["openslr.trmal.net", "openslr.elda.org", "openslr.magicdatatech.com"][
                                attempt % 3
                            ],
                        ),
                        headers={"Range": f"bytes={pos}-{stop - 1}"},
                    )
                    with urllib.request.urlopen(req, timeout=90) as response:
                        if response.headers.get("Content-Range") != f"bytes {pos}-{stop - 1}/{SIZE}":
                            raise ValueError("range")
                        while pos < stop:
                            data = response.read(min(stop - pos, 1024**2))
                            if not data:
                                raise IOError("partial")
                            if os.pwrite(f.fileno(), data, pos) != len(data):
                                raise IOError("short write")
                            pos += len(data)
                    return a
                except (ValueError, OSError) as err:
                    print(pos, err, flush=True)
                    time.sleep(2**attempt)
            raise IOError(a)

        with ThreadPoolExecutor(8) as pool:
            for a in pool.map(block, [a for a in range(offset, SIZE, chunk) if a not in done]):
                print(a, file=log, flush=True)
    if path.stat().st_size != SIZE:
        raise IOError(path)
    (ROOT / "archive.ready").touch()


if __name__ == "__main__":
    run()
