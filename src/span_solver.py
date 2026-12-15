"""只通过唯一的字形间隙拼接细线，再按原笔检查两端的真实接触。"""

from collections import defaultdict
from math import dist

from pen_review import axis, contact, free_text, occupied, verify_span
from raw_page import by_id
from runtime import center
from sheet import points


def runs_by_glyph(s, g):
    free = s.paths.keys() - occupied(g)
    marks = [w["bbox"] for w in free_text(s, g) if w["text"] in ("o", "O", "○", "◯")]
    for a in (0, 1):
        segments = {
            i: sorted(points(s.paths[i]), key=lambda v: v[a])
            for i in sorted(free)
            if 0 < (s.paths[i]["strokeWidth"] or 0) < 1 and axis(s.paths[i]) == a
        }
        outgoing = defaultdict(set)
        incoming = defaultdict(set)
        for b in marks:
            lo, hi = list(center(b)), list(center(b))
            lo[a], hi[a] = b[a], b[2 + a]
            left = [i for i, (_, end) in segments.items() if dist(end, lo) < 0.5]
            right = [i for i, (start, _) in segments.items() if dist(start, hi) < 0.5]
            for i in left:
                for j in right:
                    outgoing[i].add(j)
                    incoming[j].add(i)
        for start in outgoing:
            if start in incoming:
                continue
            run = [start]
            while run[-1] in outgoing:
                nxt = outgoing[run[-1]]
                if len(nxt) != 1:
                    break
                j = next(iter(nxt))
                if len(incoming[j]) != 1 or j in run:
                    break
                run.append(j)
            else:
                if len(run) >= 3:
                    yield run, [segments[start][0], segments[run[-1]][1]]


def span_options(s, g):
    instruments = {k: o for k, o in by_id(g).items() if o["kind"] == "instrument"}
    for run, tips in runs_by_glyph(s, g):
        owners = [[k for k, o in instruments.items() if contact(s, o, p)] for p in tips]
        if not all(len(keys) == 1 for keys in owners):
            continue
        ends = [keys[0] for keys in owners]
        if len(set(ends)) < 2:
            continue
        try:
            verify_span(s, g, [instruments[k] for k in ends], [s.paths[i] for i in run])
        except ValueError:
            continue
        yield dict(kind="glyphSpan", ends=ends, pens=",".join(map(str, sorted(run))))
