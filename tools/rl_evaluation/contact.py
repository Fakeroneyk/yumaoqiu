"""TEST-804. Count timing first, then type agreement for a preselected sample."""
from bisect import bisect_right
from collections import Counter
from dataclasses import dataclass
from fractions import Fraction
from operator import itemgetter

from . import pairing, scene, truth
from .pairing import Axis, Contact, _require, _table


@dataclass(frozen=True, slots=True)
class Kind:
    kind: str
    truth: int
    matched: int
    wrong_kind: int
    conflicts: int
    wrong_rate: Fraction | None


@dataclass(frozen=True, slots=True)
class Report:
    axes: tuple[Axis, ...]
    primary: tuple[str, ...]
    contacts: tuple[Contact, ...]
    predictions: tuple[Contact, ...]
    events: pairing.Report
    extra: tuple[int, ...]
    shortfall: int
    quota_met: bool | None
    occlusion_rate: Fraction | None
    wrong_rate: Fraction | None
    types: tuple[Kind, ...]
    confusion: tuple[tuple[str, tuple[str, ...], int], ...]


def _ratio(count, total):
    return Fraction(count, total) if total else None


def _cohort(axes, selected, timelines, contacts):
    groups = pairing._normalize(axes, contacts, Contact, reference=True)
    visible = {}
    for (source, _), rows in groups.items():
        _require(source in selected, "secondary reference")
        spans = timelines[source]
        for at, name, kind, excluded in rows:
            index = bisect_right(spans, at, key=itemgetter(0)) - 1
            _require(index >= 0 and at < spans[index][1] and
                     spans[index][2] in ("singles", "doubles", "training"), "inactive reference")
            if not excluded:
                visible[name] = kind
    _require(len(visible) <= 100, "visible contact quota")
    return visible


def _breakdown(visible, predictions, events):
    # Each ID has one payload, even when sent many times. Only one raw row
    # from a selected node is consumed. All its labels inform the type check.
    first = {}
    for i, row in enumerate(predictions):
        first.setdefault(row.id, i)
    used = set()
    matched, wrong, conflicts, matrix = Counter(), Counter(), Counter(), Counter()
    for group in events.groups:
        for pair in group.pairs:
            kind = visible[pair.truth]
            used.add(first[pair.pred])
            claims = tuple(sorted({predictions[first[name]].kind for name in pair.transmissions}))
            matrix[kind, claims] += 1
            matched[kind] += 1
            wrong[kind] += int(claims != (kind,))
            conflicts[kind] += int(len(claims) > 1)
    counts = events.total
    _require(len(visible) == counts.truth and len(used) == matched.total() == counts.matched
             and wrong.total() == counts.wrong_kind and conflicts.total() == counts.conflicts,
             "contact accounting")
    extra = tuple(i for i in range(len(predictions)) if i not in used)
    types = tuple(Kind(k, n, matched[k], wrong[k], conflicts[k], _ratio(wrong[k], matched[k]))
                  for k, n in sorted(Counter(visible.values()).items()))
    confusion = tuple((kind, labels, n) for (kind, labels), n in sorted(matrix.items()))
    return extra, types, confusion


def evaluate(sources, primary, scenes, contacts, predictions):
    """Preserve all validation predictions, even outside the reference scenes."""
    try:
        sources = _table(sources, 2048)
        axes, events = truth._partition(sources)
        selected = scene._primary(sources, primary, events)
        timelines, _, _ = truth._scenes(axes, scenes)
        refs, rows = _table(contacts, 10000), _table(predictions, 50000)
        visible = _cohort(axes, set(selected), timelines, refs)
        ordered = tuple(axes[key] for key in sorted(axes))
        pairs = pairing.match_contacts(ordered, refs, rows)
    except AttributeError:
        raise ValueError("missing record field") from None
    extra, types, confusion = _breakdown(visible, rows, pairs)
    counts = pairs.total
    return Report(ordered, selected, refs, rows, pairs, extra, 100 - counts.truth,
                  counts.matched >= 90 if counts.truth == 100 else None,
                  _ratio(counts.excluded, len(refs)), _ratio(counts.wrong_kind, counts.matched),
                  types, confusion)
