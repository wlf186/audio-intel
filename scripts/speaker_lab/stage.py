"""Resume an interrupted feature pass without regenerating successful items."""
import sys
import time
from scripts.speaker_lab.corpus import ROOT, ICSI, icsi, ali, simulate
from scripts.speaker_lab.features import prepare


def check():
    if time.time()-float((ROOT/'start').read_text()) > 21600:
        raise TimeoutError('experiment time limit')
    size = 0
    for path in ROOT.iterdir():
        try:
            size += path.stat().st_size
        except FileNotFoundError:
            continue  # Another stage atomically published an artifact.
    if size > 11.6 * 1024**3:
        raise OSError('experiment storage limit')


def run(group):
    if group == 'public':
        icsi()
        for name in ICSI[2:]:
            check()
            prepare(name)
        if len(list(ROOT.glob('R*.truth.json'))) < 8:
            ali()
        for path in sorted(ROOT.glob('R*.truth.json')):
            check()
            prepare(path.name.split('.')[0])
        return
    for case in range(61):
        check()
        if not (ROOT/f'{group}{case:02}.truth.json').exists():
            last = 6 if case < 48 else (22 if case < 54 else (42 if case < 60 else 99))
            while not (ROOT/f'v{23 if case<48 else 7}_{last}.wav').exists() or not (ROOT/f'v{47 if case<48 else 31}_{last}.wav').exists():
                time.sleep(20)
                check()
            simulate(group, case, last)
        prepare(f'{group}{case:02}')


if __name__ == '__main__':
    run(sys.argv[1])
