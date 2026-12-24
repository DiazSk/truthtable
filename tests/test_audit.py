from truthtable.audit import sample, tally


def test_sample_is_repeatable_and_only_first_run_failures():
    rs = [{"id": f"q{i}", "phrasing": p, "model": "m", "context": "c0", "run": run, "pass": i % 2 == 0} for i in range(20) for p in (0, 1) for run in (1, 2)]
    a, b = sample(rs, 5, 1), sample(rs[::-1], 5, 1)
    assert a == b and len(a) == 5 and all(r["pass"] is False and r["run"] == 1 for r in a)
    assert len(sample(rs, 99, 1)) == 20


def test_unsure_and_blank_marks_do_not_count():
    assert tally([{"verdict": v} for v in ("agree", "agree", "other", "right", "unsure", "")])[:2] == (2, 4)
