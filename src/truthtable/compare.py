"""Compare an agent's result set to the gold result set (see README, How it works).

A result is (column_names, rows). Columns are matched by values, not names, and extra
agent columns are allowed. Entry point: check().
"""
import math
import re
from numbers import Number

REL = 1e-4  # ~4 significant figures


def same(gold, got):
    """gold first: an agent value rounded for display (15.54 for 15.5436) also matches, when it
    equals gold rounded to the agent's precision and is within 0.5% of it."""
    if gold is None or got is None:
        return gold is got
    if isinstance(gold, Number) and isinstance(got, Number):
        g, a = float(gold), float(got)
        if math.isclose(g, a, rel_tol=REL, abs_tol=1e-9):
            return True
        text = repr(a)
        if "e" in text or not g:
            return False
        decimals = len(text.split(".")[1].rstrip("0")) if "." in text else 0
        return round(g, decimals) == a and abs(a - g) <= 0.005 * abs(g)
    return str(gold).strip().casefold() == str(got).strip().casefold()


def _num(v):
    return isinstance(v, Number) and not isinstance(v, bool)


def _row_same(r, s):
    return len(r) == len(s) and all(map(same, r, s))


def _key(v):
    # ponytail: rounding for sort order can misorder values straddling a 4-sig-fig boundary;
    # pairwise isclose then fails a correct answer. Switch to assignment matching if it shows up.
    if v is None:
        return (0, 0)
    if isinstance(v, Number):
        return (1, float(f"{v:.4g}"))
    return (2, str(v).strip().casefold())


def _rowkey(r):
    return [_key(v) for v in r]


def _same_values(gc, ac):
    return len(gc) == len(ac) and all(map(same, sorted(gc, key=_key), sorted(ac, key=_key)))


def _contained(small, big, eq):
    """Multiset small ⊆ big under eq(big_item, small_item). O(len(small) * len(big)): top-k sized only."""
    used = [False] * len(big)
    for v in small:
        i = next((i for i, b in enumerate(big) if not used[i] and eq(b, v)), None)
        if i is None:
            return False
        used[i] = True
    return True


def _project(gold, got, fits):
    """Map each gold column to a distinct agent column whose values fit.
    Returns (agent rows projected onto gold's columns, None) or (None, missing gold column)."""
    gcols, grows = gold
    acols, arows = got
    gT = list(zip(*grows)) or [()] * len(gcols)
    aT = list(zip(*arows)) or [()] * len(acols)
    mapping = []
    for name, gc in zip(gcols, gT):
        # ponytail: greedy, so two agent columns that both fit can be paired wrongly and fail a
        # correct answer. Use bipartite matching if that ever shows up in real runs.
        j = next((j for j, ac in enumerate(aT) if j not in mapping and fits(gc, ac)), None)
        if j is None:
            return None, name
        mapping.append(j)
    return [tuple(r[j] for j in mapping) for r in arows], None


def compare(gold, got, ordered=False):
    """Exact result-set match, as a multiset unless ordered. Returns (passed, reason)."""
    gcols, grows = gold
    arows = got[1]
    if len(gcols) == 1 and len(grows) == 1 and arows:  # scalar: the answer is the agent's first row
        # Extra rows are allowed like extra columns: a ranked list with the answer on top is right.
        # A year series or breakdown with the asked value lower down fails here; check_prose credits it.
        g = grows[0][0]
        if any(same(g, v) for v in arows[0]):
            return True, "ok"
        # The ratio is the fan-out evidence: a bad join that finishes in time still shows up as 6x gold.
        # ponytail: scalars only; grouped results (per-state totals) get this when classify.py lands.
        ratio = next((float(v) / float(g) for v in arows[0] if _num(v)), None) if _num(g) and g else None
        return False, f"expected {g!r}, got {arows[0]!r}" + (f" ({ratio:.3g}x gold)" if ratio else "")
    if len(grows) != len(arows):
        return False, f"row_count {len(arows)} != {len(grows)}"
    proj, missing = _project(gold, got, _same_values)
    if missing is not None:
        return False, f"missing column {missing}"
    if not ordered:
        grows, proj = sorted(grows, key=_rowkey), sorted(proj, key=_rowkey)
    ok = all(map(_row_same, grows, proj))
    return ok, "ok" if ok else "row values differ"


def top_rows(gold, k, rank_col):
    """The first k rows of a best-first gold result, plus any tied with the k-th."""
    r, rows = gold[0].index(rank_col), gold[1]
    return [x for i, x in enumerate(rows) if i < k or x[r] == rows[k - 1][r]]


def compare_topk(gold, got, k, rank_col):
    """gold = rows ordered best-first; anything below the k-th row and its ties is ignored.

    Passes if the agent returns at least k rows, all from the top k and its ties, whose
    rank_col values run in gold's order. So any tie-break at the boundary is accepted, and so
    is returning every tied row. Listing further down the ranking isn't.
    """
    gcols, grows = gold = gold[0], top_rows(gold, k, rank_col)
    arows = got[1]
    if not k <= len(arows) <= len(grows):
        return False, f"row_count {len(arows)} not in [{k}, {len(grows)}]"
    proj, missing = _project(gold, got, lambda gc, ac: _contained(ac, gc, same))
    if missing is not None:
        return False, f"missing column {missing}"
    if not _contained(proj, grows, _row_same):
        return False, "rows not in gold top-k"
    r = gcols.index(rank_col)
    ok = all(same(g[r], a[r]) for a, g in zip(proj, grows))
    return ok, "ok" if ok else "wrong order"


def _scale(result, factor):
    # ponytail: rescales every numeric column, so a percent next to a count can't be rescued.
    # Fine while percent questions are scalar; add a per-column unit if one isn't.
    cols, rows = result
    # .12g: 0.1554 * 100 is 15.540000000000001, which no longer looks like a value rounded for display
    return cols, [tuple(float(f"{float(v) * factor:.12g}") if _num(v) else v for v in r) for r in rows]


_UNITS = {"k": 1e3, "thousand": 1e3, "m": 1e6, "million": 1e6, "b": 1e9, "bn": 1e9, "billion": 1e9}
_NUMBER = re.compile(r"(\d{1,3}(?:[,\u202f\u00a0]\d{3})+|\d+)(\.\d+)?(?:\s*(thousand|million|billion|bn|[kmb])\b)?", re.I)


def _written(text):
    """Numbers in an answer as (value, unit multiplier, decimals shown, significant digits), minus the data's years."""
    for whole, frac, unit in _NUMBER.findall(text):
        digits = re.sub(r"\D", "", whole)
        if frac or unit or digits not in ("2023", "2024"):
            yield float(digits + frac), _UNITS.get(unit.lower(), 1), max(len(frac) - 1, 0), len((digits + frac[1:]).lstrip("0"))


def check_prose(golds, got, text, unit=None, question=""):
    """Answer score for a numeric scalar: does the written answer state the gold value?

    True: it does, and the number isn't just the SQL's own wrong value rounded until it looks right
    ("1.21 million" for 1,206,381 when gold is 1,207,401). False: it gives numbers and none is gold,
    not even as a percentage (57.8% for 0.578). Numbers repeated from the question don't count
    ("Twenty-two states had more than 20,000 providers"). None: can't tell (gold is text, or no numbers).
    """
    values = [g[1][0][0] for g in golds]
    if not all(map(_num, values)):
        return None

    scales = (1, 100, 0.01) if unit == "percent" else (1,)

    def says(n, target, min_digits, scales=scales):
        v, mult, decimals, digits = n
        return any(math.isclose(v, x, rel_tol=REL) or (digits >= min_digits and round(x, decimals) == v)
                   for x in (abs(float(target)) / mult * f for f in scales))

    def rounded(n, target):  # "about 35,600" for 35,573: right, so not a contradiction (it never earns a pass by itself)
        v, mult, decimals, digits = n
        x, step = abs(float(target)) / mult, 10 ** (len(f"{v:.0f}") - len(f"{v:.0f}".rstrip("0"))) if v else 1
        return digits >= 2 and round(x / step) * step == v and math.isclose(v, x, rel_tol=0.005)

    numbers = list(_written(text))
    wrong = [c for row in got[1][:1000] for c in row if _num(c)
             and not any(same(v, float(c) * f) for v in values for f in scales)]
    if any(says(n, v, 2) and not any(says(n, c, 2) for c in wrong) for n in numbers for v in values):
        return True
    asked = set(_written(question))
    own = [n for n in numbers if n not in asked]
    return False if own and not any(says(n, v, 1, (1, 100, 0.01)) or rounded(n, v) for n in numbers for v in values) else None


def names_answer(says, text):
    """Does the written answer name one of the accepted spellings? SQL blocks don't count as writing it."""
    text = " ".join(re.sub(r"```.*?(```|$)", " ", text, flags=re.S).split())  # split: gpt-oss writes "North\u202fDakota"
    return bool(re.search(r"(?<!\w)(" + "|".join(map(re.escape, says)) + r")(?!\w)", text, re.I))


def check(qtype, golds, got, *, k=None, rank_col=None, unit=None):
    """Result score for one run.

    golds: the accept-set, a list of gold results; golds[0] is the primary interpretation.
    Returns (passed, reason). passed is None for `unanswerable`: no result set decides it,
    a grader does (the labels CSV).
    """
    if qtype == "unanswerable":
        return None, "rubric"
    if qtype not in ("scalar", "set", "ordered", "topk"):
        raise ValueError(f"unknown answer type {qtype!r}")
    variants = [(got, "")]
    if unit == "percent":
        variants += [(_scale(got, 100), ", x100"), (_scale(got, 0.01), ", /100")]
    first_reason = None
    for i, gold in enumerate(golds):
        for result, note in variants:
            if qtype == "topk":
                ok, why = compare_topk(gold, result, k, rank_col)
            else:
                ok, why = compare(gold, result, ordered=qtype == "ordered")
            if ok:
                return True, "ok" if (i, note) == (0, "") else f"ok (accept[{i}]{note})"
            first_reason = first_reason or why
        if any(_num(v) and abs(v) >= 1e6 for r in gold[1] for v in r):  # money shown in $ thousands/millions/billions
            for f in (1e-3, 1e-6, 1e-9):
                small = _scale(gold, f)
                if (compare_topk(small, got, k, rank_col) if qtype == "topk"
                        else compare(small, got, ordered=qtype == "ordered"))[0]:
                    return True, f"ok (accept[{i}], in {1 / f:.0e})"
    return False, first_reason
