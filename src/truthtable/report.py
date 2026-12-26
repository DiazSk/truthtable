"""Turn results files into one self-contained HTML report card.

    python -m truthtable.report suites/medicare/questions.yaml medicare.duckdb report.html results/*.jsonl \\
        [--labels labels] [--story suites/medicare/story.yaml]

The page is the graded answer sheet: a row per question, a column per agent, a bubble per answer. Failure
causes come from truthtable.classify; with --labels DIR, a results file that has a labels CSV of the same
name in DIR uses those labels instead. Scores and bubbles are run 1; repeats feed "right in every run".
--story is an optional YAML file, all keys optional: title, answer, intro, names and about (by model), sheet_note, caveats,
examples (answer: question/wording/model/context, then asked, said, truth in your words),
and redact (a regex replaced in everything the agents wrote, for pages you publish).
"""
import argparse
import base64
import json
import math
import os
import re
from collections import Counter, defaultdict
from html import escape
from itertools import groupby
from numbers import Number
from pathlib import Path
from string import Template

import yaml

from truthtable.classify import Suite, classify
from truthtable.compare import _rowkey, top_rows
from truthtable.run import read_labels
from truthtable.suite import load
from truthtable.warehouse import connect, run_sql

# code: (what it means to anyone, what it means to an analyst)
CODES = {
    "E1": ("Never gave an answer", "No answer: ran out of steps without submitting."),
    "E2": ("Wrote a search that didn't run", "Broken SQL: the submitted query doesn't run."),
    "E3": ("Gave an answer with nothing to back it up", "Answer without SQL: no query to check it against."),
    "S1": ("Used something that isn't in the data", "Invented table, column or category value."),
    "S2": ("Looked in the wrong place", "Wrong table."),
    "S3": ("Measured the wrong thing", "Wrong column, such as charges instead of payments."),
    "L1": ("Combined the data badly", "Bad join: rows were lost or counted twice."),
    "L2": ("Counted things it shouldn't, or missed some", "Wrong filter: kept rows it should drop, or dropped rows it needed."),
    "L3": ("Did the math wrong", "Wrong metric: right columns, wrong formula, such as averaging averages."),
    "L4": ("Counted rows of data, not people or places", "Wrong grain."),
    "L5": ("Put the list in the wrong order or cut it short", "Wrong order, limit or tie handling."),
    "D1": ("Misunderstood what the data means", "Domain misread, such as taking every service in an office for an office visit."),
    "D2": ("Used the wrong dates", "Stale or wrong period, often from an out-of-date table."),
    "I1": ("Read an unclear word differently from the test", "Ambiguous term, read in a way outside the accepted definitions."),
    "I2": ("Answered a question the data can't answer", "Should have said it can't be known from this data."),
    "I3": ("Gave up on a question it could answer", "Said the data can't answer this. It can."),
    "P1": ("Found the right number, then wrote another", "Right result, misreported in the written answer."),
    "U": ("Not sorted yet", "No rule fits."),
}
CONTEXTS = {"c0": "On its own", "c1": "With a column guide", "c2": "With notes", "m0": "On a better model"}
HERE = Path(__file__).parent


def wilson(k, n, z=1.96):
    """95% interval for k passes in n; honest at small n and near 0% or 100%."""
    if not n:
        return 0.0, 1.0
    p, d = k / n, 1 + z * z / n
    mid, half = (p + z * z / (2 * n)) / d, z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return max(0.0, mid - half), min(1.0, mid + half)


def label_all(suite, paths, labels_dir=None):
    """-> every record, failures carrying "label" and "note"; and how many labels came from CSVs."""
    out, from_csv = [], 0
    for path in paths:
        given = lambda r: None
        hand = labels_dir and os.path.join(labels_dir, os.path.splitext(os.path.basename(path))[0] + ".csv")
        if hand and os.path.exists(hand):
            given = read_labels(hand)
        with open(path) as f:
            for r in map(json.loads, f):
                if r["pass"] is False:
                    g = given(r)
                    labeled = bool(g and g["label"])
                    from_csv += labeled
                    r["label"], r["note"] = (g["label"], g["note"]) if labeled else classify(suite, r)[::2]
                out.append(r)
    return out, from_csv


def consistency(rs):
    """-> (items right every time, items run more than once)."""
    runs = defaultdict(list)
    for r in rs:
        runs[r["id"], r["phrasing"]].append(r["pass"])
    repeated = [v for v in runs.values() if len(v) > 1]
    return sum(all(v) for v in repeated), len(repeated)


def show(v):
    if not isinstance(v, Number) or isinstance(v, bool):
        return str(v)
    if float(v).is_integer():
        return f"{v:,.0f}" if abs(v) >= 10_000 else f"{v:.0f}"
    return f"{v:,.0f}" if abs(v) >= 10_000 else f"{v:,.2f}" if abs(v) >= 1 else f"{v:.3g}"


def right_answer(suite, q):
    """The correct result in words a reader can check the agent's answer against."""
    if q["type"] == "unanswerable":
        return f"This data can't answer the question. {q['reason']}"
    tables = [suite.rows(g) for g in q["gold"]]
    unit = "%" if q.get("unit") == "percent" else ""
    if q["type"] == "scalar":
        return ", or ".join(dict.fromkeys(show(rows[0][0]) + unit for rows in tables))
    cols, found, *_ = run_sql(suite.con, q["gold"][0])
    if q["type"] == "topk":  # list everything tied with the k-th row, since any of it is accepted
        r, found = cols.index(q["rank_col"]), top_rows((cols, found), q["k"], q["rank_col"])
        found = [x for _, tied in groupby(found, key=lambda x: x[r]) for x in sorted(tied, key=_rowkey)]
    elif q["type"] == "set":  # the database returns these in any order
        found = sorted(found, key=_rowkey)
    rows = found if q["type"] == "topk" else found[:10]
    more = len(found) - len(rows)
    return "\n".join(", ".join(map(show, r)) for r in rows) + (f"\nand {more} more" if more else "") \
        + ("\n(other accepted readings are in the SQL)" if len(tables) > 1 else "")


def agent(model, names={}):
    return names.get(model) or re.sub(r"-\d+k$", "", model)  # drops the context-window suffix of a local model's tag


def _score(rs):
    graded = [r["pass"] for r in rs if r["run"] == 1 and r["pass"] is not None]
    return sum(graded), len(graded)


def _pct(rs):
    k, n = _score(rs)
    return round(100 * k / n) if n else 0


def lede(groups, models, contexts, names):
    """The finding in a sentence or two, computed from the results so it can't drift from them."""
    first, last = contexts[0], contexts[-1]
    base = {m: _pct(groups[m, first]) for m in models if (m, first) in groups}
    out = []
    if len(base) > 1:
        best, worst = max(base, key=base.get), min(base, key=base.get)
        out.append(f"{agent(best, names)} got {base[best]}% right. {agent(worst, names)} got {base[worst]}%.")
    if first != last and (gain := {m: _pct(groups[m, last]) - base[m] for m in base if (m, last) in groups}):
        m = max(gain, key=gain.get)
        if gain[m] > 0:
            out.append(f"A short page of notes about the data lifted {agent(m, names)} from {base[m]}% to {base[m] + gain[m]}%.")
    return " ".join(out)


def scores(groups, models, contexts, names, about):
    html = ""
    for m in models:
        html += f"<li><p><b>{escape(agent(m, names))}</b> <span>{escape(about.get(m, ''))}</span></p>"
        for i, c in enumerate(contexts):
            if (m, c) in groups:
                v = _pct(groups[m, c])
                name = f"<span>{escape(CONTEXTS.get(c, c))}</span>" if len(contexts) > 1 else ""
                html += f'<div class=row>{name}<div class=track><div class="bar c{2 if c == contexts[-1] else i}" style="width:{v}%"></div></div><b>{v}%</b></div>'
        html += "</li>"
    return f"<ul class=scores>{html}</ul>"


def exact(groups, names):
    """The numbers an analyst wants: counts, 95% intervals, repeat runs."""
    repeats = any(consistency(rs)[1] for rs in groups.values())
    rows = ""
    for (m, c), rs in groups.items():
        lo, hi = wilson(*_score(rs))
        rows += (f"<tr><th scope=row>{escape(agent(m, names))}, {escape(CONTEXTS.get(c, c).lower())}</th><td>{'/'.join(map(str, _score(rs)))}</td>"
                 f"<td>{100 * lo:.0f}–{100 * hi:.0f}%</td>" + (f"<td>{'/'.join(map(str, consistency(rs)))}</td>" if repeats else "") + "</tr>")
    return ("<table class=exact><thead><tr><th>AI</th><th>Right</th><th>95% interval</th>" + ("<th>Right in every repeat</th>" if repeats else "")
            + f"</tr></thead><tbody>{rows}</tbody></table>")


def sheet(groups, models, contexts, qs, order, index, wordings, names):
    head = {m: [c for c in contexts if (m, c) in groups] for m in models}
    first = lambda m, c: " class=m" if c == head[m][0] else ""
    each = lambda f: "".join(f"<th{first(m, c)}>{f(groups[m, c])}</th>" for m in models for c in head[m])
    html = "<thead><tr class=who><th scope=row></th>" + "".join(
        f"<th class=m colspan={len(cs)}>{escape(agent(m, names)).replace('-', '-<wbr>')}</th>" for m, cs in head.items()) + "</tr>"
    if len(contexts) > 1:
        html += "<tr class=given><th scope=row></th>" + "".join(
            f"<th{first(m, c)}>{escape(CONTEXTS.get(c, c))}</th>" for m in models for c in head[m]) + "</tr>"
    html += f"<tr class=score><th scope=row>Answers right</th>{each(lambda rs: f'{_pct(rs)}<small>%</small>')}</tr>"
    html += "</thead><tbody>"
    for n, qid in enumerate(order):
        html += f"<tr style=--n:{n}><th scope=row>{escape(qs[qid]['question'][0])}</th>"
        for m in models:
            for c in head[m]:
                html += f"<td{first(m, c)}>"
                for ph in range(wordings):
                    if (i := index.get((qid, ph, m, c))) is None:
                        continue
                    r = i[1]
                    kind, state = {True: ("r", "right"), None: ("u", "not graded")}.get(r["pass"], ("w", "wrong"))
                    cause = f", {CODES[r['label']][0].lower()}" if kind == "w" and r["label"] in CODES else ""
                    html += (f'<button class="b {kind}" data-i={i[0]} data-l="{escape(r.get("label", ""))}" '
                             f'aria-label="{escape(agent(m, names))}, {escape(CONTEXTS.get(c, c).lower())}, wording {ph + 1}: {state}{cause}">{"<i></i>" if kind == "w" else ""}</button>')
                html += "</td>"
        html += "</tr>"
    return html + "</tbody>"


def causes(failed, contexts):
    if not failed:
        return "<h2>No wrong answers</h2>"
    n = Counter((r["label"], r["context"]) for r in failed)
    rows = []
    for code, _ in Counter(r["label"] for r in failed).most_common():
        name, plain = CODES.get(code, (code, ""))
        rows.append(f'<tr><th scope=row><button data-l="{escape(code)}" aria-pressed=false>{escape(name)}<span>{escape(plain)}</span></button></th>'
                 + "".join(f"<td{'' if n[code, c] else ' class=zero'}>{n[code, c]}</td>" for c in contexts) + "</tr>")
    top = len(rows) if len(rows) <= 8 else 6
    rest = f"<tbody id=rare hidden>{''.join(rows[top:])}</tbody>" if rows[top:] else ""
    more = f"<p><button class=back id=more>Show {len(rows) - top} less common reasons</button></p>" if rest else ""
    heads = "".join(f"<th>{escape(CONTEXTS.get(c, c)) if len(contexts) > 1 else 'Wrong answers'}</th>" for c in contexts)
    return (f"<h2>What went wrong</h2><p class=small>Select a reason to find it on the answer sheet.</p>"
            f"<table class=causes><thead><tr><th>Reason</th>{heads}</tr></thead><tbody>{''.join(rows[:top])}</tbody>{rest}</table>{more}")


def build(qs, records, from_csv, answers, story=None):
    """answers: {question id: the correct answer in words}, from right_answer()."""
    story = story or {}
    names = story.get("names", {})
    if story.get("redact"):
        hide = lambda s: re.sub(story["redact"], "[removed]", s) if s else s
        records = [{**r, **{k: hide(r.get(k)) for k in ("answer_text", "sql", "note", "reason")}} for r in records]
    contexts = sorted({r["context"] for r in records})
    models = sorted({r["model"] for r in records}, key=lambda m: (-_pct([r for r in records if r["model"] == m]), m))
    groups = {(m, c): rs for m in models for c in contexts if (rs := [r for r in records if (r["model"], r["context"]) == (m, c)])}
    first = [r for r in records if r["run"] == 1]
    failed = [r for r in first if r["pass"] is False]
    qs = {q["id"]: q for q in qs if any(r["id"] == q["id"] for r in first)}
    wrong, asked = Counter(r["id"] for r in failed), Counter(r["id"] for r in first)
    order = sorted(qs, key=lambda i: (-wrong[i] / asked[i], i))
    place = {qid: n for n, qid in enumerate(order)}
    index = {(r["id"], r["phrasing"], r["model"], r["context"]): (i, r) for i, r in enumerate(first)}
    wordings = max(r["phrasing"] for r in first) + 1

    def note(r):  # labels are written as fragments
        reason = re.sub(r"^(hand grade: |ok$|rubric$)", "", r["reason"] or "")
        text = r.get("note") or reason
        return text[:1].upper() + text[1:]

    data = {"m": {m: agent(m, names) for m in models}, "c": {c: CONTEXTS.get(c, c) for c in contexts} if len(contexts) > 1 else {},
            "l": CODES,
            "q": [{"id": i, "right": answers[i], "gold": "\n\n-- also accepted\n".join(g.strip() for g in qs[i].get("gold", [])) or "None: the data can't answer this."}
                  for i in order],
            "a": [{"q": place[r["id"]], "p": r["phrasing"], "m": r["model"], "c": r["context"], "ok": r["pass"], "l": r.get("label"), "n": note(r),
                   "t": r.get("question") or qs[r["id"]]["question"][r["phrasing"]], "a": r["answer_text"], "s": r["sql"]} for r in first]}
    here = {f"{q}/{ph}/{m}/{c}" for q, ph, m, c in index}
    shown = [e for e in story.get("examples", []) if e["answer"] in here]  # a story can name agents you didn't run
    all_failed = sum(r["pass"] is False for r in records)
    source = "Reasons were assigned by rules that compare the AI's SQL with the correct SQL." if not from_csv else \
        "Reasons come from the published label files." if from_csv == all_failed else "Reasons come from label files where they exist, and from rules otherwise."
    finding = lede(groups, models, contexts, names)
    n, title = len(order), escape(story.get("title", "Can these AIs be trusted with your data?"))
    intro = story.get("intro") or (f"{'One AI' if len(models) == 1 else f'{len(models)} AIs'} took the same test: {n} question{'s' * (n > 1)} about one set of data, "
                                   f"each asked {wordings} way{'s' * (wordings > 1)}. The right answers were worked out in advance.")
    examples = "".join(f'<li><a href="#{escape(e["answer"])}"><h3>{escape(e["asked"])}</h3><p class=said><span>{escape(agent(e["answer"].split("/")[2], names))} said</span>{escape(e["said"])}</p>'
                       f'<p><span>The truth</span>{escape(e["truth"])}</p></a></li>' for e in shown)
    caveats = "".join(f"<li>{escape(c)}</li>" for c in story.get("caveats", []))
    return Template((HERE / "report.html").read_text()).substitute(
        title=title, plain=escape(finding or intro), intro=escape(intro), answer=f"<p class=answer>{escape(story['answer'])}</p>" if story.get("answer") else "", finding=escape(finding), scores=scores(groups, models, contexts, names, story.get("about", {})),
        notes=("<p class=small>“With notes” means the AI first read a short page explaining the data, like you'd give a new hire.</p>" if "c2" in contexts else "") + (f"<p class=small>{escape(story['followup'])}</p>" if story.get("followup") else ""),
        font=base64.b64encode((HERE / "archivo.woff2").read_bytes()).decode(), exact=exact(groups, names), sheet_note=escape(story.get("sheet_note", "")),
        examples=f"<section class=examples><h2>Wrong answers that sound right</h2><ul>{examples}</ul></section>" if examples else "", ways=wordings,
        ungraded='<span><i class="b u"></i>Not graded yet</span>' if any(r["pass"] is None for r in first) else "",
        sheet=sheet(groups, models, contexts, qs, order, index, wordings, names), causes=causes(failed, contexts), source=source,
        caveats=f"<section><h2>What to keep in mind</h2><ul>{caveats}</ul></section>" if caveats else "", cols=len(groups), agents=len(models),
        data=json.dumps(data).replace("<", "\\u003c"))


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("suite")
    p.add_argument("db")
    p.add_argument("out")
    p.add_argument("results", nargs="+")
    p.add_argument("--labels", metavar="DIR", help="use DIR/<results name>.csv for causes where it exists")
    p.add_argument("--story", metavar="YAML", help="title, intro, names, examples, caveats and redact pattern (see the module docstring)")
    a = p.parse_args()
    qs, story = load(a.suite), yaml.safe_load(Path(a.story).read_text()) if a.story else None
    suite = Suite(qs, connect(a.db))
    records, from_csv = label_all(suite, a.results, a.labels)
    page = build(qs, records, from_csv, {q["id"]: right_answer(suite, q) for q in qs}, story)
    Path(a.out).write_text(page)
    print(f"{a.out}: {len(records)} results, {sum(r['pass'] is False for r in records)} failures ({from_csv} labeled from CSV), {len(page) // 1024} KB")


if __name__ == "__main__":
    main()
