"""Turn results files into one self-contained HTML report card.

    python -m truthtable.report suites/medicare/questions.yaml medicare.duckdb report.html results/*.jsonl \\
        [--labels labels] [--story suites/medicare/story.yaml]

The page is the graded answer sheet: a row per question, a column per agent, a bubble per answer. Failure
causes come from truthtable.classify; with --labels DIR, a results file that has a labels CSV of the same
name in DIR uses those labels instead. Scores and bubbles are run 1; repeats feed "right in every run".
--story is an optional YAML file: title, names (model: display name), examples (answer: question/wording/model/context, text), caveats,
and redact (a regex replaced in everything the agents wrote, for pages you publish).
"""
import argparse
import base64
import csv
import json
import math
import os
import re
from collections import Counter, defaultdict
from html import escape
from numbers import Number
from pathlib import Path
from string import Template

import yaml

from truthtable.classify import Suite, classify
from truthtable.suite import load
from truthtable.warehouse import connect

CODES = {
    "E1": ("No answer", "Ran out of steps without submitting anything."),
    "E2": ("Broken SQL", "The submitted query doesn't run."),
    "E3": ("Answer without SQL", "Gave a number with no query to check it against."),
    "S1": ("Invented table, column or value", "Used something that isn't in the data."),
    "S2": ("Wrong table", "Read a table that doesn't hold the right data."),
    "S3": ("Wrong column", "Measured something else, such as charges instead of payments."),
    "L1": ("Bad join", "Joined tables so that rows were lost or counted twice."),
    "L2": ("Wrong filter", "Kept rows it should have dropped, or dropped rows it needed."),
    "L3": ("Wrong formula", "Right columns, wrong math, such as averaging averages."),
    "L4": ("Wrong grain", "Counted rows when the question was about people or places."),
    "L5": ("Wrong order or limit", "Sorted the wrong way or cut the list in the wrong place."),
    "D1": ("Domain rule broken", "Broke a rule of this data, such as adding up counts that overlap."),
    "D2": ("Stale or wrong period", "Answered for the wrong dates, often from an out-of-date table."),
    "I1": ("Unlisted definition", "Used a definition of an ambiguous term that the test doesn't accept."),
    "I2": ("Answered the unanswerable", "Gave a confident answer the data can't support."),
    "I3": ("Declined an answerable question", "Said the data can't answer this. It can."),
    "P1": ("Right result, wrong in writing", "The query was right; the written answer gave another number."),
    "U": ("Unclassified", "No rule fits."),
}
CONTEXTS = {"c0": "Schema only", "c1": "With dictionary", "c2": "With data notes"}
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
        given = {}
        hand = labels_dir and os.path.join(labels_dir, os.path.splitext(os.path.basename(path))[0] + ".csv")
        if hand and os.path.exists(hand):
            with open(hand) as f:
                given = {(g["id"], int(g["phrasing"]), int(g["run"])): g for g in csv.DictReader(f) if g["label"]}
        with open(path) as f:
            for r in map(json.loads, f):
                if r["pass"] is False:
                    g = given.get((r["id"], r["phrasing"], r["run"]))
                    from_csv += bool(g)
                    r["label"], r["note"] = (g["label"], g["note"]) if g else classify(suite, r)[::2]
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
    rows = tables[0][:q.get("k") or 10]
    more = 0 if q["type"] == "topk" else len(tables[0]) - len(rows)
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


def lede(groups, models, contexts, records, names):
    """The finding, computed from the results so it can't drift from them."""
    first, last = contexts[0], contexts[-1]
    base = {m: _pct(groups[m, first]) for m in models if (m, first) in groups}
    out = []
    if len(base) > 1:
        best, worst = max(base, key=base.get), min(base, key=base.get)
        out.append(f"<b>{escape(agent(best, names))}</b> got {base[best]}% right. <b>{escape(agent(worst, names))}</b> got {base[worst]}%.")
    if first != last and (gain := {m: _pct(groups[m, last]) - base[m] for m in base if (m, last) in groups}):
        m = max(gain, key=gain.get)
        if gain[m] > 0:
            out.append(f"Giving <b>{escape(agent(m, names))}</b> a short page of notes about the data took it from {base[m]}% to {base[m] + gain[m]}%.")
    n = sum(r["run"] == 1 for r in records)
    return "".join(f"<p>{x}</p>" for x in out), re.sub("<.*?>", "", " ".join(out)) or f"{n} graded answers"


def sheet(groups, models, contexts, qs, order, index, wordings, names):
    head = {m: [c for c in contexts if (m, c) in groups] for m in models}
    first = lambda m, c: " class=m" if c == head[m][0] else ""
    each = lambda f: "".join(f"<th{first(m, c)}>{f(groups[m, c])}</th>" for m in models for c in head[m])
    span = lambda rs: "–".join(f"{100 * x:.0f}" for x in wilson(*_score(rs)))
    html = "<thead><tr class=who><th scope=row></th>" + "".join(
        f"<th class=m colspan={len(cs)}>{escape(agent(m, names)).replace('-', '-<wbr>')}</th>" for m, cs in head.items()) + "</tr>"
    if len(contexts) > 1:
        html += "<tr class=given><th scope=row>What the agent was given</th>" + "".join(
            f"<th{first(m, c)}>{escape(CONTEXTS.get(c, c))}</th>" for m in models for c in head[m]) + "</tr>"
    html += f"<tr class=score><th scope=row>Answers right</th>{each(lambda rs: f'{_pct(rs)}<small>%</small>')}</tr><tr><th scope=row>Likely range, %</th>{each(span)}</tr>"
    if times := max(r["run"] for rs in groups.values() for r in rs) - 1:
        html += f"<tr><th scope=row>Right all {times + 1} times, on repeated items</th>" + each(
            lambda rs: "{}/{}".format(*consistency(rs)) if consistency(rs)[1] else "–") + "</tr>"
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
    rows = ""
    for code, _ in Counter(r["label"] for r in failed).most_common():
        name, plain = CODES.get(code, (code, ""))
        rows += (f'<tr><th scope=row><button data-l="{escape(code)}" aria-pressed=false>{escape(name)}<span>{escape(plain)}</span></button></th>'
                 + "".join(f"<td{'' if n[code, c] else ' class=zero'}>{n[code, c]}</td>" for c in contexts) + "</tr>")
    heads = "".join(f"<th>{escape(CONTEXTS.get(c, c)) if len(contexts) > 1 else 'Answers'}</th>" for c in contexts)
    return (f"<h2>Why {len(failed)} answer{' was' if len(failed) == 1 else 's were'} wrong</h2><p class=small>Select a cause to find it on the sheet.</p>"
            f"<table class=causes><thead><tr><th>Cause</th>{heads}</tr></thead><tbody>{rows}</tbody></table>")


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
            "l": {k: v[0] for k, v in CODES.items()},
            "q": [{"id": i, "right": answers[i], "gold": "\n\n-- also accepted\n".join(g.strip() for g in qs[i].get("gold", [])) or "None: the data can't answer this."}
                  for i in order],
            "a": [{"q": place[r["id"]], "p": r["phrasing"], "m": r["model"], "c": r["context"], "ok": r["pass"], "l": r.get("label"), "n": note(r),
                   "t": r.get("question") or qs[r["id"]]["question"][r["phrasing"]], "a": r["answer_text"], "s": r["sql"]} for r in first]}
    for e in story.get("examples", []):
        qid, ph, m, c = e["answer"].split("/")
        assert (qid, int(ph), m, c) in index, f"story example not in results: {e['answer']}"
    all_failed = sum(r["pass"] is False for r in records)
    source = "Causes were assigned by rules that compare the agent's SQL with the correct SQL." if not from_csv else \
        "Causes come from the published label files." if from_csv == all_failed else "Causes come from label files where they exist, and from rules otherwise."
    text, plain = lede(groups, models, contexts, records, names)
    examples = "".join(f'<li><a href="#{escape(e["answer"])}">{re.sub(r"[*][*](.+?)[*][*]", r"<b>\1</b>", escape(e["text"]))}</a></li>' for e in story.get("examples", []))
    caveats = "".join(f"<li>{escape(c)}</li>" for c in story.get("caveats", []))
    return Template((HERE / "report.html").read_text()).substitute(
        title=escape(story.get("title", "Can these agents be trusted with your data?")), plain=escape(plain), lede=text,
        font=base64.b64encode((HERE / "archivo.woff2").read_bytes()).decode(),
        examples=f"<ul class=examples>{examples}</ul>" if examples else "", wordings=wordings,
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
    p.add_argument("--story", metavar="YAML", help="title, names, examples, caveats and redact pattern (see the module docstring)")
    a = p.parse_args()
    qs, story = load(a.suite), yaml.safe_load(Path(a.story).read_text()) if a.story else None
    suite = Suite(qs, connect(a.db))
    records, from_csv = label_all(suite, a.results, a.labels)
    page = build(qs, records, from_csv, {q["id"]: right_answer(suite, q) for q in qs}, story)
    Path(a.out).write_text(page)
    print(f"{a.out}: {len(records)} results, {sum(r['pass'] is False for r in records)} failures ({from_csv} labeled from CSV), {len(page) // 1024} KB")


if __name__ == "__main__":
    main()
