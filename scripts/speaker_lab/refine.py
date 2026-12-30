"""Second development pass, before unsealing real recordings."""
import itertools
from scripts.speaker_lab.search import DEV, VAL, ROOT, load, rank, run, save, summary

OPTIONS = [['cohort', *v] for v in itertools.product(
    (0., .5, .9), (.06, .12, .18, .2), (.7, .9), (2, 4), ('raw', 'both'))]


def refine():
    if (ROOT/'frozen.json').exists():
        raise ValueError('Blind test sealed. No further refinement.')
    initial = load(ROOT/'finalists.json')
    method = initial[0][1]
    rows = [next(run(n, [method], OPTIONS)) for n in DEV]
    results = sorted([(summary(rows, i), method, config) for i, config in enumerate(OPTIONS)],
                     key=lambda row: rank(row[0]))
    save(ROOT/'refinement.json', results)
    # Take a single new contender from development. Never consult public scores.
    _, method, config = results[0]
    rows = [next(run(n, [method], [config])) for n in VAL]
    candidates = load(ROOT/'selection.json')
    if not any(c == config for _, _, c in candidates):
        candidates.append((summary(rows, 0), method, config))
    save(ROOT/'selection.json', sorted(candidates, key=lambda row: rank(row[0])))


if __name__ == '__main__':
    refine()
