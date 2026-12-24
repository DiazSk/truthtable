from decimal import Decimal

import pytest

from truthtable.compare import check, compare, compare_topk

G = (["state", "pay"], [("MA", 1.0), ("TX", 2.0)])


def test_ignores_names_column_order_case_tolerance_and_extra_columns():
    assert compare(G, (["pay", "st", "extra"], [(2.00001, "tx", 9), (1.0, "MA", 8)]))[0]


def test_value_off_fails():
    assert not compare(G, (["state", "pay"], [("MA", 1.1), ("TX", 2.0)]))[0]


def test_columns_match_alone_but_rows_mispaired_fails():
    assert not compare(G, (["state", "pay"], [("TX", 1.0), ("MA", 2.0)]))[0]


def test_ordered_checks_order():
    swapped = (["state", "pay"], [("TX", 2.0), ("MA", 1.0)])
    assert compare(G, swapped)[0]
    assert not compare(G, swapped, ordered=True)[0]


def test_missing_column_fails():
    assert compare(G, (["state"], [("MA",), ("TX",)])) == (False, "missing column pay")


def test_row_count_mismatch_fails():
    assert not compare(G, (["state", "pay"], [("MA", 1.0)]))[0]


def test_scalar_decimal_vs_float():  # the real q02 case: mart returns DECIMAL, raw returns DOUBLE
    assert compare((["s"], [(8232022034.259271,)]), (["t"], [(Decimal("8232022034.26"),)]))[0]


def test_scalar_mismatch_names_values():  # the sum-of-averages trap on q02
    ok, why = compare((["s"], [(8232022034.26,)]), (["t"], [(40115144.86,)]))
    assert not ok and "8232022034.26" in why and "40115144.86" in why and "0.00487x gold" in why


def test_scalar_mismatch_shows_fanout_ratio():  # a bad join that beat the timeout still gives itself away
    assert compare((["s"], [(100.0,)]), (["t"], [(600.0,)]))[1].endswith("(6x gold)")
    assert compare((["s"], [(0,)]), (["t"], [(5,)]))[1] == "expected 0, got (5,)"  # no ratio against zero


def test_nulls():
    assert compare((["a", "b"], [(None, 1)]), (["a", "b"], [(None, 1)]))[0]
    assert not compare((["a", "b"], [(None, 1), (2, 3)]), (["a", "b"], [(0, 1), (2, 3)]))[0]


def test_empty_results_match():
    assert compare((["a"], []), (["b"], []))[0]


# top 5 specialties by payment; E and F tie for 5th, so gold returns both
TOP = (["specialty", "pay"], [("A", 100), ("B", 90), ("C", 80), ("D", 70), ("E", 60), ("F", 60)])


def _top(*rows):
    return (["spec", "pay"], list(rows))


def test_topk_accepts_either_tie_break():
    assert compare_topk(TOP, _top(("A", 100), ("B", 90), ("C", 80), ("D", 70), ("E", 60)), 5, "pay")[0]
    assert compare_topk(TOP, _top(("A", 100), ("B", 90), ("C", 80), ("D", 70), ("F", 60)), 5, "pay")[0]


def test_topk_accepts_all_tied_rows():
    assert compare_topk(TOP, (TOP[0], TOP[1]), 5, "pay")[0]


def test_topk_gold_may_list_everything_but_the_answer_may_not():
    whole = TOP[0], [*TOP[1], ("G", 50), ("H", 40)]
    assert compare_topk(whole, TOP, 5, "pay")[0]  # the top 5 with its tie
    assert not compare_topk(whole, whole, 5, "pay")[0]


def test_topk_wrong_order_fails():
    rows = _top(("B", 90), ("A", 100), ("C", 80), ("D", 70), ("E", 60))
    assert compare_topk(TOP, rows, 5, "pay") == (False, "wrong order")


def test_topk_row_outside_gold_fails():  # e.g. ranked by charges: right names, wrong values
    assert not compare_topk(TOP, _top(("A", 100), ("B", 90), ("C", 80), ("D", 70), ("G", 65)), 5, "pay")[0]


def test_topk_too_few_rows_fails():
    assert not compare_topk(TOP, _top(("A", 100), ("B", 90), ("C", 80), ("D", 70)), 5, "pay")[0]


def test_percent_rescale_only_when_declared():
    gold, got = (["share"], [(12.3,)]), (["s"], [(0.123,)])
    assert check("scalar", [gold], got, unit="percent") == (True, "ok (accept[0], x100)")
    assert not check("scalar", [gold], got)[0]


def test_accept_set_reports_which_interpretation():
    primary, alt = (["share"], [(31.0,)]), (["share"], [(38.5,)])
    assert check("scalar", [primary, alt], (["x"], [(38.5,)])) == (True, "ok (accept[1])")
    assert check("scalar", [primary, alt], (["x"], [(40.0,)]))[0] is False


def test_unanswerable_goes_to_rubric():
    assert check("unanswerable", [], (["x"], [(1,)])) == (None, "rubric")


def test_unknown_type_raises():
    with pytest.raises(ValueError):
        check("fuzzy", [G], G)


def test_display_rounding_counts_within_half_a_percent():  # Claude rounded 15.5436 to 15.54 on q53
    gold = (["s"], [(15.543551810873106,)])
    assert compare(gold, (["t"], [(15.54,)]))[0] and compare(gold, (["t"], [(15.5,)]))[0]
    assert not compare(gold, (["t"], [(16,)]))[0]                          # rounds right, but 2.9% off
    assert not compare((["s"], [(0.89197,)]), (["t"], [(0.91,)]))[0]      # not gold rounded
    assert compare((["s"], [(2251.13,)]), (["t"], [(2251,)]))[0]


def test_scalar_answer_is_the_first_row():  # ranked lists with the answer on top (q26, q39, q44)
    gold = (["s"], [("CA",)])
    assert compare(gold, (["state", "pay"], [("CA", 12.8), ("FL", 9.7), ("TX", 7.4)]))[0]
    assert not compare(gold, (["state", "pay"], [("FL", 9.7), ("CA", 12.8)]))[0]
    assert not compare(gold, (["state"], []))[0]


def test_written_answer_credits_right_shape_misses_only():
    from truthtable.compare import check_prose
    def said(gold, rows, text, unit=None):
        return check_prose([(["g"], [(gold,)])], (["x"], rows), text, unit)
    assert said(66, [(2023, 6405), (2024, 6471)], "It rose by 66 codes, from 6,405 to 6,471.")            # q24
    assert said(18.4934, [(2023, 5.69e9), (2024, 6.75e9)], "Up about $1.05 billion (+18.5%).", "percent")  # q16
    assert said(21.669, [("I", .7833), ("O", .21669)], "Organizations got 21.7%.", "percent")             # q35
    assert not said(1207401, [(1206381,)], "About 1.21 million providers.")     # q25: a wrong value, rounded
    assert said(22, [("CA", 90000)] * 22, "23 states had more than 20,000.") is False                     # q54
    assert said(5, [(5,)], "Half billed five codes in 2023.") is None
    assert check_prose([(["g"], [("CA",)])], (["x"], [("06",)]), "California, $1.31B") is None


def test_money_in_billions_matches():  # Claude on q03
    gold = (["s", "pay"], [("A", 7784123456.0), ("B", 7012345678.0)])
    assert check("topk", [gold], (["s", "bn"], [("A", 7.78), ("B", 7.01)]), k=2, rank_col="pay")[0]
    assert not check("topk", [gold], (["s", "bn"], [("A", 7.78), ("B", 7.21)]), k=2, rank_col="pay")[0]


def test_right_sql_is_not_contradicted_by_percent_wording_or_the_questions_own_numbers():
    from truthtable.compare import check_prose
    def said(gold, text, question=""):
        return check_prose([(["g"], [(gold,)])], (["x"], [(gold,)]), text, question=question)
    assert said(0.57797, "markup (1.81) is 57.8% of participating providers' (3.13)") is not False  # qwen3, q14
    assert said(0.4528, "roughly 45 % of that") is not False
    assert said(0.57797, "about 33% of that") is False
    asked = "How many states had more than 20,000 providers in 2023?"
    assert said(22, "Twenty-two states had more than 20,000 providers in 2023.", asked) is None  # granite, q54
    assert said(22, "23 states had more than 20,000 providers in 2023.", asked) is False


def test_rounded_fraction_matches_a_percent_beside_counts():  # gpt-oss on q53
    assert check("scalar", [(["p"], [(15.543551810873106,)])], (["n", "np", "f"], [(1207401, 187673, 0.1554)]), unit="percent")[0]


def test_a_name_must_be_in_the_written_answer():
    from truthtable.compare import names_answer
    says = ["ND", "North Dakota"]
    assert names_answer(says, "North\u202fDakota pays the least.") and names_answer(says, "It is ND.")
    assert not names_answer(says, "Texas and Nevada tie.")
    assert not names_answer(says, "Run this to find out: ```sql\nSELECT 'ND'\n```")


def test_a_number_rounded_to_hundreds_is_not_a_contradiction():
    from truthtable.compare import check_prose
    said = lambda gold, text, sql: check_prose([(["g"], [(gold,)])], (["x"], [(sql,)]), text)
    assert said(35573, "About 35,600 providers.", 35573) is not False
    assert said(35573, "About 36,900 providers.", 35573) is False
    assert not said(35573, "About 35,600 providers.", 41000)  # never earns a pass when the SQL is wrong
