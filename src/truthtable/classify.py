"""Label every failure in a results file with its root cause, by rule, no model involved.

    python -m truthtable.classify suites/medicare/questions.yaml medicare.duckdb results/x.jsonl [labels/x.csv]

Prints a CSV in the labels/ format (id,phrasing,run,pass,label,secondary,note). Given a CSV of hand
labels, prints how often the two agree instead.

Each rule compares the agent's SQL with the suite's own gold SQL (gold and gold_alt), so nothing here
knows about Medicare. causes() yields every rule that fires, strongest first: the first is the primary
label, the rest are secondary. The codes are in the README.
"""
import csv
import functools
import json
import re
import sys
from collections import Counter

import sqlglot
from sqlglot import exp

from truthtable.compare import check
from truthtable.suite import load
from truthtable.warehouse import connect, run_sql

DECLINES = re.compile(r"(can(no|')t|unable to|(im|not )possible|(does|do)( not|n't) (\w+ )?(include|contain|provide|have|cover|show|allow|"
                      r"exist|specify|support)|no (\w+ ){0,2}(direct|data|information|way|indication)|not (available|enough)|insufficient)", re.I)


def _parse(sql):
    return sqlglot.parse_one(sql, dialect="duckdb")


def _names(node):
    return {c.name.lower() for c in node.find_all(exp.Column)}


def _tables(tree):
    ctes = {c.alias.lower() for c in tree.find_all(exp.CTE)}
    return {f"{t.db}.{t.name}".lower() for t in tree.find_all(exp.Table) if t.db or t.name.lower() not in ctes}


def _measured(node):
    """Columns an aggregate measures: SUM(CASE WHEN rural THEN pay END) measures pay, not rural."""
    if isinstance(node, exp.Case):
        parts = [i.args["true"] for i in node.args["ifs"]] + [node.args.get("default")]
        return set().union(*(_measured(p) for p in parts if p))
    if isinstance(node, exp.Column):
        return {node.name.lower()}
    return set().union(set(), *(_measured(c) for c in node.iter_expressions()))


def _aggs(tree):
    """[(function, measured columns, divides row by row, node)], in query order. COUNT(DISTINCT x) is
    'distinct'; SUM(CASE ... THEN 1) is a count. An alias of an earlier expression stands for that expression."""
    alias = {a.alias.lower(): a.this for a in tree.find_all(exp.Alias) if not isinstance(a.this, exp.Column)}
    out = []
    for a in tree.find_all(exp.Sum, exp.Avg, exp.Count, bfs=False):
        cols, div = _measured(a.this) if a.this else set(), bool(a.this and a.this.find(exp.Div))
        inner = [alias[c] for c in cols if c in alias]
        if any(i.find(exp.AggFunc) for i in inner):  # an aggregate of an aggregate: only a mean of ratios is telling
            if not any(i.find(exp.Div) for i in inner):
                continue
            div = True
        for i in inner:
            cols, div = cols | _measured(i), div or bool(i.find(exp.Div))
        cols -= {c for c in cols if c in alias}
        kind = {"Sum": "sum", "Avg": "avg", "Count": "count"}[type(a).__name__]
        if kind == "count" and a.find(exp.Distinct):
            kind = "distinct"
        elif kind == "count" or (kind == "sum" and not cols):
            kind, cols = "count", set()
        out.append((kind, frozenset(cols), div, a))
    return out


def _direction(tree):
    """'desc' or 'asc' of the outermost ORDER BY's first ranking term, None if there is none."""
    order = tree.args.get("order")
    return ("desc" if order.expressions[0].args.get("desc") else "asc") if order else None


class Suite:
    """What the suite's own gold SQL says is right, plus the warehouse catalog."""

    def __init__(self, qs, con):
        self.con, self.qs = con, {q["id"]: q for q in qs}
        self.columns = {}
        for table, col, kind in run_sql(con, "SELECT lower(table_schema || '.' || table_name), lower(column_name), data_type "
                                             "FROM information_schema.columns")[1]:
            self.columns.setdefault(table, {})[col] = kind
        self.refs = {q["id"]: [_parse(s) for s in [*q.get("gold", []), *q.get("gold_alt", [])] if s] for q in qs}
        trees = [t for ts in self.refs.values() for t in ts]
        self.schemas = {t.split(".")[0] for tree in trees for t in _tables(tree)}
        self.vocabulary = {a[:2] for t in trees for a in _aggs(t) if not a[2]}
        # gold and gold_alt say the same thing, so SUM(avg_pay * services) = SUM(total_pay) can be read off the pairs
        self.same = {}
        for q in qs:
            for g, a in zip(q.get("gold", []), q.get("gold_alt", [])):
                x, y = (_aggs(_parse(s)) if s else [] for s in (g, a))
                if [i[0] for i in x] == [i[0] for i in y]:
                    for i, j in zip(x, y):
                        group = self.same.get(i[1], {i[1]}) | self.same.get(j[1], {j[1]})
                        self.same.update(dict.fromkeys(group, group))
        years = [(c.this.name.lower(), int(c.expression.name)) for t in trees for c in t.find_all(exp.EQ)
                 if isinstance(c.this, exp.Column) and re.fullmatch(r"(19|20)\d\d", c.expression.name) and not c.expression.is_string]
        self.period, self.latest = (Counter(n for n, _ in years).most_common(1)[0][0], max(y for _, y in years)) if years else (None, None)

    @functools.lru_cache(maxsize=None)
    def rows(self, sql):
        return run_sql(self.con, sql)[1]

    @functools.lru_cache(maxsize=None)
    def matches(self, table, col, op, value):
        return run_sql(self.con, f'SELECT count(*) FROM (SELECT 1 FROM {table} WHERE "{col}" {op} ' + "'" + value.replace("'", "''") + "' LIMIT 1)")[1][0][0]

    def repeats(self, table, col):
        return self.rows(f'SELECT count("{col}") > count(DISTINCT "{col}") FROM {table}')[0][0]

    def years(self, tree):
        """Years a query pins its period column to."""
        return {int(v.name) for c in tree.find_all(exp.EQ, exp.In) if isinstance(c.this, exp.Column) and c.this.name.lower() == self.period
                for v in c.find_all(exp.Literal) if re.fullmatch(r"(19|20)\d\d", v.name)}

    def says_stale(self, q, text):
        """Does the answer claim the data stops before it does, on a question that needs the latest period?"""
        refs = self.refs[q["id"]]
        asked = set(re.findall(r"\b(?:19|20)\d\d\b", " ".join(q["question"])))
        if not self.latest or (not any(self.latest in self.years(t) for t in refs) if refs else asked and str(self.latest) not in asked):
            return False
        new, old = self.latest, self.latest - 1
        return bool(re.search(rf"\b(no|not|n't|without|lacks?)\b[^.]{{0,80}}\b{new}\b", text, re.I)
                    or re.search(rf"\b(only|covers?|calendar year|up to|as of|for)\b[^.]{{0,60}}\b{old}\b(?!\W+(and|to|through)?\W*{new})", text, re.I))


def _values(tree, columns):
    """(column, operator, [string literals], node) for each text comparison in the query."""
    for c in tree.find_all(exp.EQ, exp.In, exp.Like, exp.ILike):
        if isinstance(c.this, exp.Column):
            lits = [e.name for e in ([c.expression] if c.args.get("expression") else c.expressions) if isinstance(e, exp.Literal) and e.is_string and e.name]
            if lits:
                yield c.this.name.lower(), {"Like": "LIKE", "ILike": "ILIKE"}.get(type(c).__name__, "="), lits, c


def causes(s, r):
    """Yield (code, evidence) for a failed result, strongest cause first."""
    q, text = s.qs[r["id"]], (r["answer_text"] or "").replace("’", "'")
    declined = bool(DECLINES.search(text[:400]))
    if r["sql"] is None:
        yield "E1", "no answer within the step limit"
        return
    if q["type"] == "unanswerable":
        if not declined:
            yield "I2", "answers a question the data can't answer"
        elif s.says_stale(q, text):
            yield "D2", f"declines, but because it thinks {s.latest} is missing"
        else:
            yield "D1", "declines for the wrong reason, or answers anyway"
        return
    if not r["sql"].strip():
        if declined:
            yield ("D2", f"says there is no {s.latest} data") if s.says_stale(q, text) else ("I3", "says the data can't answer; it can")
        else:
            yield "E3", "no SQL to verify the answer"
        return
    if r["error"]:
        yield "E2", r["error"].split("\n")[0][:120]
        return
    if r["reason"].startswith("right SQL"):
        yield "P1", "the SQL is right, the written number is not"
        return
    try:
        tree = _parse(r["sql"])
    except sqlglot.errors.ParseError:
        yield "U", "the SQL runs but can't be parsed here"
        return

    refs = s.refs[q["id"]]
    tables = {t for t in _tables(tree) if t in s.columns}
    ref_aggs = [a for t in refs for a in _aggs(t)]
    aggs = _aggs(tree)

    empty = []
    for col, op, lits, _ in _values(tree, s.columns):
        for t in tables:
            if s.columns[t].get(col) == "VARCHAR" and not any(s.matches(t, col, op, v) for v in lits):
                near = op == "LIKE" and any(s.matches(t, col, "ILIKE", v) for v in lits)
                empty.append(("L2", f"{col} LIKE {lits[0]!r} matches nothing; the case is wrong") if near
                             else ("S1", f"{col} is never {lits[0]!r}"))
    yield from sorted(dict.fromkeys(empty), key=lambda e: e[0] != "S1")
    if declined:
        yield ("D2", f"says there is no {s.latest} data") if s.says_stale(q, text) else ("I3", "says the data can't answer; it can")

    if s.period and any(s.years(t) for t in refs):
        timeless = {t for t, cols in s.columns.items() if s.period not in cols}
        wanted, used = set().union(*map(s.years, refs)), s.years(tree)
        if used and not used & wanted:
            yield "D2", f"uses {sorted(used)}, not {sorted(wanted)}"
        elif tables and tables <= timeless and not any(_tables(t) <= timeless for t in refs):
            yield "D2", f"{', '.join(sorted(tables))} doesn't hold the period asked about"
    if stray := {t for t in tables if t.split(".")[0] not in s.schemas}:
        yield "S2", f"uses {', '.join(sorted(stray))}, which no gold query trusts"

    if (gone := re.match(r"missing column (\S+)", r["reason"] or "")) and gone[1] != q.get("rank_col"):
        for g in q["gold"]:  # everything else matches: it returned a code for a name, or left the column out
            cols, rows, *_ = run_sql(s.con, g)
            if gone[1] in cols and len(cols) > 1:
                i = cols.index(gone[1])
                less = [*cols[:i], *cols[i + 1:]], [(*x[:i], *x[i + 1:]) for x in rows]
                if check(q["type"], [less], run_sql(s.con, r["sql"])[:2], k=q.get("k"), rank_col=q.get("rank_col"))[0]:
                    yield "S3", f"right numbers, but {gone[1]} is missing or shown as a code"
                    break

    shown = s.rows(r["sql"])[:1 if q["type"] == "scalar" else None]
    excluded = {v.name for t in refs for n in t.find_all(exp.Not) if isinstance(n.this, exp.In) for v in n.this.expressions}
    if kept := sorted({c for row in shown for c in row if isinstance(c, str) and c in excluded}):
        yield "L2", f"keeps {', '.join(kept[:10])}, which the question excludes"

    way = _direction(tree)
    if way and q["type"] in ("scalar", "topk", "ordered") and (right := {_direction(t) for t in refs} - {None}) and way not in right:
        yield "L5", f"sorts {way}ending"

    known = {c for a in ref_aggs for group in s.same.get(a[1], {a[1]}) for c in group}
    measured = {c for a in aggs if a[0] != "distinct" for c in a[1]}
    everything = {c for a in s.vocabulary for c in a[1]}
    if known and (foreign := {c for c in measured - known if c in everything}):
        yield "S3", f"measures {', '.join(sorted(foreign))}"

    per_entity = {a[1] for a in ref_aggs if a[0] == "distinct"}
    if ref_aggs and not aggs:
        yield "L4", "reads single rows; the question needs a total"
    for kind, cols, div, _ in aggs:
        name = f"{kind.upper()}({'row ratio' if div else ' * '.join(sorted(cols))})"
        if div:
            yield "L3", f"{name}: averages or sums ratios instead of dividing totals"
        elif (kind, cols) not in s.vocabulary and kind in ("sum", "avg"):
            if kind == "avg" and per_entity and ("sum", cols) in s.vocabulary:
                yield "L4", f"{name} is per row, not per {' / '.join(sorted(c for e in per_entity for c in e))}"
            else:
                yield "L3", f"{name} isn't how this measure adds up"
    ratio = lambda t: {(x[1], y[1]) for d in t.find_all(exp.Div) for x, y in [(_aggs(d.this) or [None], _aggs(d.expression) or [None])]
                       if x[0] and y[0] for x, y in [(x[0], y[0])] if len(_aggs(d)) == 2}
    if any(x == y and x for x, y in ratio(tree)) and not any(x == y for t in refs for x, y in ratio(t)):
        yield "L3", "divides a total by the same total for another group, not per-unit rates"
    if per_entity:
        counted = lambda t: {f"{f.db}.{f.name}".lower() for a in _aggs(t) if a[0] == "count" and (sel := a[3].find_ancestor(exp.Select))
                             and sel.args.get("from_") for f in [sel.args["from_"].this] if isinstance(f, exp.Table)}
        # gold treats a table as one row per entity when it counts its rows, or never needs DISTINCT on it
        one_each = {t for ref in refs for t in counted(ref) | (set() if any(a[0] == "distinct" for a in _aggs(ref)) else _tables(ref))}
        if rows := counted(tree) & tables - one_each:
            yield "L4", f"counts rows of {', '.join(sorted(rows))}, not distinct {' / '.join(sorted(c for e in per_entity for c in e))}"
        elif any({c.name.lower()} <= e for e in per_entity for g in tree.find_all(exp.Group) for c in g.find_all(exp.Column)):
            yield "L4", "groups by the thing it should be counting"

    # a condition gold puts on the numerator only, used to filter the whole query
    conditional = {c for t in refs for f in t.find_all(exp.Filter, exp.Case) for c in _names(f.expression if isinstance(f, exp.Filter) else f.args["ifs"][0].this)}
    where = [w for w in tree.find_all(exp.Where)]
    if len(where) == 1 and conditional & {c.name.lower() for e in where[0].find_all(exp.EQ, exp.Not) for c in e.find_all(exp.Column)}:
        yield "L3", "filters the denominator too"

    wanted = {}
    for t in refs:
        for col, op, lits, _ in _values(t, s.columns):
            wanted.setdefault(col, set()).update(lits)
    for col, op, lits, node in _values(tree, s.columns):
        if isinstance(node, exp.In) and not isinstance(node.parent, exp.Not) and col in wanted and set(lits) > wanted[col]:
            yield "I1", f"reads {col} more broadly than any accepted definition"

    for j in tree.find_all(exp.Join):
        if (on := j.args.get("on")) and any(a[0] == "sum" for a in aggs):
            alias = {t.alias_or_name.lower(): f"{t.db}.{t.name}".lower() for t in tree.find_all(exp.Table)}
            keys = {alias.get(c.table.lower(), ""): c.name for c in on.find_all(exp.Column)}
            if len(keys) != 2 or not all(t in s.columns for t in keys):
                continue
            repeated = {t for t, k in keys.items() if s.repeats(t, k)}
            if len(repeated) == 2:
                yield "L1", f"joins {' to '.join(keys)} on a key that repeats in both, so rows multiply"
            elif (repeated and isinstance(on, exp.EQ) and isinstance(on.this, exp.Column)
                  and isinstance(on.expression, exp.Column) and not j.is_semi_or_anti_join and j.method != "ASOF"):
                # Each match copies the row on the unique side, not the matching row's own measure.
                many, = repeated
                one, = keys.keys() - repeated
                for kind, _, _, agg in aggs:
                    col = agg.this
                    if kind != "sum" or not isinstance(col, exp.Column) or agg.find_ancestor(exp.Select) is not j.parent:
                        continue
                    sources = {alias.get(col.table.lower())} if col.table else {t for t in tables if col.name.lower() in s.columns[t]}
                    if sources == {one}:
                        yield "L1", f"joins {one} to {many}, so {col.name} is summed once per matching row in {many}"
                        break

    missing = sorted(wanted.keys() - _names(tree))
    yield "L2", f"never filters on {', '.join(missing)}; the right query does" if missing \
        else "no other rule fired: same tables and measures as gold, so most likely a filter"


def classify(s, r):
    """-> (primary, [secondary], note)."""
    found = list(causes(s, r))
    return found[0][0], [c for c in dict.fromkeys(c for c, _ in found[1:-1] or []) if c != found[0][0]], found[0][1]


def main():
    s = Suite(load(sys.argv[1]), connect(sys.argv[2]))
    with open(sys.argv[3], encoding="utf-8") as f:
        failed = [r for r in map(json.loads, f) if r["pass"] is False]
    if len(sys.argv) < 5:
        w = csv.writer(sys.stdout, lineterminator="\n")
        w.writerow(["id", "phrasing", "run", "pass", "label", "secondary", "note"])
        for r in failed:
            label, more, note = classify(s, r)
            w.writerow([r["id"], r["phrasing"], r["run"], "false", label, "+".join(more), note])
        return
    with open(sys.argv[4], encoding="utf-8") as f:
        hand = {(g["id"], int(g["phrasing"]), int(g["run"])): g["label"] for g in csv.DictReader(f) if g["label"]}
    pairs = [(hand[k], classify(s, r)[0]) for r in failed if (k := (r["id"], r["phrasing"], r["run"])) in hand]
    print(f"{sum(a == b for a, b in pairs)}/{len(pairs)} agree")
    for (a, b), n in Counter(p for p in pairs if p[0] != p[1]).most_common():
        print(f"  hand {a} -> rule {b}: {n}")


if __name__ == "__main__":
    main()
