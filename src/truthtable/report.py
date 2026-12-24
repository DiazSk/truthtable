"""Turn results files into one self-contained HTML report card.

    python -m truthtable.report suites/medicare/questions.yaml medicare.duckdb report.html results/*.jsonl [--labels labels]

Failure causes come from truthtable.classify. With --labels DIR, a results file that has a labels CSV of
the same name in DIR uses those labels instead. Scores and causes count run 1; repeats feed consistency.
"""
import argparse
import csv
import json
import math
import os
from collections import Counter, defaultdict
from html import escape
from string import Template

from truthtable.classify import Suite, classify
from truthtable.suite import load
from truthtable.warehouse import connect

CODES = {"E1": "No answer", "E2": "Broken SQL", "E3": "Answer without SQL", "S1": "Invented table, column or value",
         "S2": "Wrong table", "S3": "Wrong column", "L1": "Bad join", "L2": "Wrong filter", "L3": "Wrong metric",
         "L4": "Wrong grain", "L5": "Wrong order or limit", "D1": "Domain rule broken", "D2": "Stale or wrong period",
         "I1": "Ambiguity resolved silently", "I2": "Answered the unanswerable", "I3": "Declined an answerable question",
         "P1": "Right result, wrong in prose", "U": "Unclassified"}
CONTEXTS = {"c0": "Schema only", "c1": "+ column dictionary", "c2": "+ data notes"}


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


def scores_html(groups, contexts):
    rows, repeats = [], any(consistency(rs)[1] for rs in groups.values())
    for i, ((model, ctx), rs) in enumerate(groups.items()):
        first = [r for r in rs if r["run"] == 1]
        graded = [r for r in first if r["pass"] is not None]
        k, n, waiting = sum(r["pass"] for r in graded), len(graded), len(first) - len(graded)
        lo, hi = wilson(k, n)
        pct = 100 * k / n if n else 0
        new = i == 0 or list(groups)[i - 1][0] != model
        same, of = consistency(rs)
        tip = f"{model}, {CONTEXTS.get(ctx, ctx)}: {k} of {n} right, 95% interval {lo:.0%} to {hi:.0%}"
        rows.append(
            f'<tr{" class=new" if new else ""}><th scope=row>{escape(model) if new else ""}</th><td>{escape(CONTEXTS.get(ctx, ctx))}</td>'
            f'<td class=plot title="{escape(tip)}"><div><span class="bar s{contexts.index(ctx) % 3 + 1}" style="width:{pct:.1f}%"></span>'
            f'<span class=ci style="left:{100 * lo:.1f}%;width:{100 * (hi - lo):.1f}%"></span></div></td>'
            f'<td class=n><b>{pct:.0f}%</b></td><td class=n>{k}/{n}{f" <i>+{waiting} ungraded</i>" if waiting else ""}</td>'
            + (f'<td class=n>{f"{same}/{of}" if of else "–"}</td>' if repeats else "") + "</tr>")
    return ('<div class=scroll><table class=scores><thead><tr><th>Agent<th>Context<th class=plot>Right answers'
            f'<th class=n><th class=n>Items{"<th class=n>Right every run" if repeats else ""}</thead><tbody>' + "".join(rows) + "</tbody></table></div>")


def causes_html(groups):
    counts = {g: Counter(r["label"] for r in rs if r["run"] == 1 and r["pass"] is False) for g, rs in groups.items()}
    total = sum(counts.values(), Counter())
    if not total:
        return "<p>No failures.</p>"
    top = max(max(c.values(), default=0) for c in counts.values())
    models = Counter(m for m, _ in groups)
    head = "".join(f"<th colspan={n}>{escape(m)}" for m, n in models.items())
    sub = "".join(f"<th>{escape(CONTEXTS.get(c, c))}" for _, c in groups)
    body = ""
    for code, n in total.most_common():
        cells = ""
        for (m, c), cnt in counts.items():
            v, heat = cnt[code], round(100 * cnt[code] / top)
            cells += (f'<td><button class="{"hot" if heat > 50 else ""}" style="--h:{heat}%" data-m="{escape(m)}" data-c="{escape(c)}" '
                      f'data-l="{code}" title="{escape(m)}, {escape(CONTEXTS.get(c, c))}: {v} {escape(CODES.get(code, code))}">{v}</button>'
                      if v else "<td class=zero>·")
        body += f"<tr><th scope=row>{escape(CODES.get(code, code))} <code>{code}</code>{cells}<td class=n>{n}"
    return (f"<div class=scroll><table class=heat><thead><tr><th rowspan=2>Cause{head}<th rowspan=2 class=n>All<tr>{sub}</thead>"
            f"<tbody>{body}</tbody></table></div>")


def failures_html(qs, records):
    failed, asked = defaultdict(list), Counter(r["id"] for r in records if r["run"] == 1)
    for r in records:
        if r["run"] == 1 and r["pass"] is False:
            failed[r["id"]].append(r)
    out = ""
    for qid, rs in sorted(failed.items(), key=lambda x: (-len(x[1]) / asked[x[0]], x[0])):
        q = qs.get(qid, {})
        gold = "\n\n-- also accepted\n".join(g.strip() for g in q.get("gold", [])) or f"Unanswerable: {q.get('reason', '')}"
        items = ""
        for r in rs:
            why = r["note"] if r["reason"] in (None, "", r["note"]) else f"{r['note']} ({r['reason']})"
            items += (f'<li data-m="{escape(r["model"])}" data-c="{escape(r["context"])}" data-l="{escape(r["label"])}"><p><b>{escape(CODES.get(r["label"], r["label"]))}</b> '
                      f'<code>{escape(r["label"])}</code> · {escape(r["model"])}, {escape(CONTEXTS.get(r["context"], r["context"]))}</p>'
                      f'<p class=q>“{escape(r.get("question") or q.get("question", [""] * 9)[r["phrasing"]])}”</p><p>{escape(why or "")}</p>'
                      f'<blockquote>{escape(r["answer_text"] or "No answer.")}</blockquote>'
                      + (f"<pre>{escape(r['sql'].strip())}</pre>" if r["sql"] else "") + "</li>")
        out += (f'<details><summary><span>{escape(q.get("question", [qid])[0])}</span><span class=n>{len(rs)} of {asked[qid]} wrong</span></summary>'
                f"<h4>Correct SQL</h4><pre>{escape(gold)}</pre><h4>Wrong answers</h4><ul>{items}</ul></details>")
    return out


def options(values, names=None):
    return "".join(f'<option value="{escape(v)}">{escape((names or {}).get(v, v))}</option>' for v in values)


def build(qs, records, from_csv, title):
    contexts = sorted({r["context"] for r in records})
    score = lambda m: -sum(r["pass"] is True for r in records if r["model"] == m) / sum(r["model"] == m for r in records)
    models = sorted({r["model"] for r in records}, key=lambda m: (score(m), m))
    groups = {(m, c): rs for m in models for c in contexts if (rs := [r for r in records if (r["model"], r["context"]) == (m, c)])}
    failed = [r for r in records if r["run"] == 1 and r["pass"] is False]
    all_failed = sum(r["pass"] is False for r in records)
    source = "rules that compare the agent's SQL with the correct SQL" if not from_csv else \
        "the labels files" if from_csv == all_failed else f"the labels files for {from_csv} of {all_failed}, and from rules for the rest"
    return PAGE.substitute(
        title=escape(title), nq=len({r["id"] for r in records}), ni=len({(r["id"], r["phrasing"]) for r in records}),
        nf=f"{len(failed)} wrong answer{'' if len(failed) == 1 else 's'}", scores=scores_html(groups, contexts), causes=causes_html(groups), source=source,
        failures=failures_html({q["id"]: q for q in qs}, records), models=options(models), contexts=options(contexts, CONTEXTS),
        labels=options(sorted({r["label"] for r in failed}), CODES))


PAGE = Template("""<!doctype html>
<html lang=en><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1"><title>$title</title>
<style>
:root{color-scheme:light dark;--bg:light-dark(#fff,#191919);--ink:light-dark(#191919,#efefef);--dim:light-dark(#666,#9c9c9c);
--line:light-dark(#e4e4e4,#333);--soft:light-dark(#f6f6f6,#222);--s1:light-dark(#257de0,#338ced);--s2:light-dark(#f47230,#e76624);
--s3:light-dark(#00b894,#00a888);--heat:light-dark(#1b64be,#2370cd)}
body{font:15px/1.5 system-ui,sans-serif;color:var(--ink);background:var(--bg);max-width:1040px;margin:0 auto;padding:40px 20px 80px}
h1{font-size:28px;line-height:1.2;margin:0 0 8px;text-wrap:balance}h2{font-size:19px;margin:48px 0 4px}h4{font-size:13px;margin:16px 0 4px;color:var(--dim)}
p{margin:4px 0;max-width:72ch}.sub,.q{color:var(--dim)}.scroll{overflow-x:auto;margin-top:16px}
table{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums}th{text-align:left;font-weight:500}thead th{color:var(--dim);font-size:13px;font-weight:400;padding:4px 8px}
.n{text-align:right;white-space:nowrap}i{color:var(--dim)}
.scores td,.scores tbody th{padding:3px 8px;white-space:nowrap}.scores .new>*{border-top:1px solid var(--line);padding-top:10px}.scores tr:has(+.new)>*{padding-bottom:10px}
td.plot{width:45%;min-width:180px}.plot div{position:relative}
.bar{display:block;height:14px;border-radius:0 4px 4px 0}.s1{background:var(--s1)}.s2{background:var(--s2)}.s3{background:var(--s3)}
.ci{position:absolute;top:6px;height:2px;background:var(--ink)}
.heat td{padding:1px;text-align:center}.heat tbody th{padding:4px 12px 4px 0;white-space:nowrap}.heat thead th{text-align:center}.heat thead th:first-child{text-align:left;padding-left:0}
.heat td.n{padding-left:12px;text-align:right}.zero{color:var(--dim)}
.heat button{all:unset;box-sizing:border-box;display:block;width:100%;min-width:44px;padding:4px 0;cursor:pointer;border-radius:3px;background:color-mix(in oklab,var(--heat) var(--h),var(--soft))}
.heat .hot{color:#fff}.heat button:hover{outline:2px solid var(--ink)}:focus-visible{outline:2px solid var(--s1)!important;outline-offset:1px}
code{font:12px ui-monospace,monospace;color:var(--dim)}pre{font:12px/1.5 ui-monospace,monospace;background:var(--soft);padding:12px;border-radius:6px;overflow-x:auto;margin:4px 0;white-space:pre-wrap;overflow-wrap:anywhere}
.filters{display:flex;flex-wrap:wrap;gap:12px;align-items:center;margin:16px 0}select,.filters button{font:inherit;color:inherit;background:var(--bg);border:1px solid var(--line);border-radius:6px;padding:5px 8px;max-width:100%}
details{border-top:1px solid var(--line)}summary{display:flex;gap:16px;justify-content:space-between;padding:10px 0;cursor:pointer}summary::before{content:"+";color:var(--dim)}[open]>summary::before{content:"–"}
summary span:first-of-type{flex:1}details>:not(summary){margin-left:24px}ul{list-style:none;padding:0}li{border-top:1px solid var(--line);padding:12px 0}
blockquote{margin:8px 0;white-space:pre-wrap;overflow-wrap:anywhere}[hidden]{display:none!important}
</style>
<h1>$title</h1>
<p class=sub>$nq questions, $ni items counting each wording separately. An item passes only if its result matches the correct answer.</p>
<h2>How often each agent was right</h2>
<p class=sub>The thin line on each bar is the 95% interval. When two lines overlap a lot, the difference may be chance.</p>
$scores
<h2>Why the wrong answers were wrong</h2>
<p class=sub>$nf. Causes come from $source. Select a number to list those answers below.</p>
$causes
<h2 id=wrong>Every wrong answer</h2>
<div class=filters><select id=m aria-label=Agent><option value="">All agents</option>$models</select>
<select id=c aria-label=Context><option value="">All contexts</option>$contexts</select>
<select id=l aria-label=Cause><option value="">All causes</option>$labels</select>
<button id=clear>Clear filters</button><span id=count class=sub aria-live=polite></span></div>
$failures
<script>
const sel=['m','c','l'].map(k=>document.getElementById(k))
function show(){let n=0
 document.querySelectorAll('details').forEach(d=>{let k=0
  d.querySelectorAll('li').forEach(li=>{li.hidden=sel.some(s=>s.value&&li.dataset[s.id]!==s.value);k+=!li.hidden})
  d.hidden=!k;n+=k})
 document.getElementById('count').textContent=n+(n===1?' wrong answer':' wrong answers')+' shown'}
sel.forEach(s=>s.onchange=show)
document.getElementById('clear').onclick=()=>{sel.forEach(s=>s.value='');show()}
document.querySelectorAll('.heat button').forEach(b=>b.onclick=()=>{sel.forEach(s=>s.value=b.dataset[s.id]);show();document.getElementById('wrong').scrollIntoView()})
show()
</script></html>
""")


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("suite")
    p.add_argument("db")
    p.add_argument("out")
    p.add_argument("results", nargs="+")
    p.add_argument("--labels", metavar="DIR", help="use DIR/<results name>.csv for causes where it exists")
    p.add_argument("--title", default="Can these agents be trusted with your data?")
    a = p.parse_args()
    qs = load(a.suite)
    records, from_csv = label_all(Suite(qs, connect(a.db)), a.results, a.labels)
    with open(a.out, "w") as f:
        f.write(build(qs, records, from_csv, a.title))
    print(f"{a.out}: {len(records)} results, {sum(r['pass'] is False for r in records)} failures ({from_csv} labeled from CSV)")


if __name__ == "__main__":
    main()
