"""Build a bounded chronological outline from source-owned notes."""
from .optimization_summary_policy import literal_excerpt


def sample(items, count):
    if len(items) <= count:
        return list(items)
    return [items[i * (len(items) - 1) // (count - 1)] for i in range(count)]


def excerpt(rows, reason):
    key, start, text = rows[0]
    # Whole source sentences and token-aware cuts preserve quantities and negations.
    summary = literal_excerpt(text, 'fragment') or text.strip()
    title = literal_excerpt(summary, 'scene') or summary
    return dict(anchor=key, start=start, title=title, summary=summary, quote=text[:80],
                method='source_excerpt', end_anchor=rows[-1][0], reason=reason)


def excerpts(rows, reason):
    count = min(4, (len(rows) + 19) // 20)
    return [excerpt(rows[i*len(rows)//count:(i+1)*len(rows)//count], reason) for i in range(count)]


def assemble(notes, chapters):
    """Only choose chapter boundaries from existing notes. Keep excerpt provenance."""
    chosen = chapters or sample(notes, min(9, len(notes)))
    positions = {n['anchor']:i for i,n in enumerate(notes)}
    result = []
    for i, chapter in enumerate(chosen):
        begin = positions[chapter['anchor']]
        end = positions[chosen[i+1]['anchor']] if i+1<len(chosen) else len(notes)
        group = notes[begin:end]
        first = group[0]
        heading = dict(first if first.get('method')=='source_excerpt' else chapter)
        if first.get('method') != 'source_excerpt':
            # Merging can choose boundaries, but must not introduce a new claim
            # from a note belonging to the following chapter.
            summaries = list(dict.fromkeys(n['summary'] for n in group if n.get('method')!='source_excerpt'))
            heading['summary'] = '\n'.join(sample(summaries, 2))
        candidates = {}
        for note in group:
            for child in [note, *note.get('children',[])]:
                if child['anchor'] != heading['anchor']:
                    candidates.setdefault(child['anchor'],child)
        leaves = sorted(candidates.values(),key=lambda n:n['start'])
        required = [n for n in leaves if n.get('method')=='source_excerpt']
        if len(required)>4:
            # Never discard degraded spans to honor a model's proposed grouping.
            if chapters:
                return assemble(notes, None)
        if len(required) > 4:
            merged = []
            for part in range(4):
                span = required[part*len(required)//4:(part+1)*len(required)//4]
                merged.append({**span[0], 'end_anchor':span[-1].get('end_anchor',span[-1]['anchor'])})
            required = merged
        selected = list(required)
        rest = [n for n in leaves if n not in required]
        slots = 4-len(selected)
        if slots:
            selected += rest[:1] if slots==1 else sample(rest,slots)
        heading['children'] = [{k:v for k,v in n.items() if k!='children'}
                               for n in sorted(selected,key=lambda n:n['start'])]
        result.append(heading)
    return result
