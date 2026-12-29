import duckdb
import pytest

from truthtable.classify import Suite, classify
from truthtable.demo.__main__ import HERE
from truthtable.suite import load

NOT_STATES = "state NOT IN ('PR', 'GU')"
QS = [
    {"id": "avg", "type": "scalar", "question": ["Average fare per trip in 2024?"] * 2,
     "gold": ["SELECT SUM(avg_fare * trips) / SUM(trips) FROM raw.rides WHERE year = 2024"], "gold_alt": [None]},
    {"id": "best", "type": "scalar", "question": ["Which state had the most trips in 2024?"] * 2,
     "gold": [f"SELECT state FROM raw.rides WHERE year = 2024 AND {NOT_STATES} GROUP BY 1 ORDER BY SUM(trips) DESC LIMIT 1"], "gold_alt": [None]},
    {"id": "fares", "type": "scalar", "question": ["Total fares in 2023?"] * 2,
     "gold": ["SELECT SUM(avg_fare * trips) FROM raw.rides WHERE year = 2023"], "gold_alt": ["SELECT SUM(fare_total) FROM mart.rides"]},
    {"id": "tips", "type": "scalar", "question": ["Total tips in 2023?"] * 2,
     "gold": ["SELECT SUM(avg_tip * trips) FROM raw.rides WHERE year = 2023"], "gold_alt": [None]},
    {"id": "drivers", "type": "scalar", "question": ["Trips per driver in 2024?"] * 2,
     "gold": ["SELECT SUM(trips) / COUNT(DISTINCT driver) FROM raw.rides WHERE year = 2024"], "gold_alt": [None]},
    {"id": "age", "type": "unanswerable", "question": ["How old are riders?"] * 2, "reason": "no ages"},
]


@pytest.fixture(scope="module")
def suite():
    con = duckdb.connect()
    con.execute("""CREATE SCHEMA raw; CREATE SCHEMA mart; CREATE SCHEMA tmp;
        CREATE TABLE raw.rides AS SELECT * FROM (VALUES ('NY', 1, 10.0, 1.0, 5, 2023), ('NY', 1, 12.0, 1.0, 9, 2024), ('NJ', 2, 9.0, 2.0, 7, 2024),
            ('PR', 3, 3.0, 0.0, 50, 2024)) t(state, driver, avg_fare, avg_tip, trips, year);
        CREATE TABLE mart.rides AS SELECT state, driver, avg_fare * trips AS fare_total FROM raw.rides WHERE year = 2023;
        CREATE TABLE tmp.top AS SELECT state, trips FROM raw.rides""")
    return Suite(QS, con)


@pytest.mark.parametrize("qid, sql, answer, label", [
    ("avg", None, None, "E1"),
    ("avg", "", "The average fare was $5.", "E3"),
    ("avg", "", "The data does not include 2024, so I can't say.", "D2"),
    ("avg", "", "There is no fare information here.", "I3"),
    ("age", "SELECT 41", "Riders are 41 on average.", "I2"),
    ("avg", "SELECT AVG(avg_fare) FROM raw.rides WHERE year = 2024", "$8", "L3"),
    ("avg", "SELECT SUM(avg_fare * trips) / SUM(trips) FROM raw.rides WHERE year = 2024 AND state = 'New York'", "none", "S1"),
    ("best", "SELECT state FROM raw.rides WHERE year = 2024 GROUP BY 1 ORDER BY SUM(trips) DESC LIMIT 1", "PR", "L2"),
    ("best", f"SELECT state FROM raw.rides WHERE year = 2024 AND {NOT_STATES} GROUP BY 1 ORDER BY SUM(trips) LIMIT 1", "NJ", "L5"),
    ("best", "SELECT state FROM mart.rides GROUP BY 1 ORDER BY SUM(fare_total) DESC LIMIT 1", "NY", "D2"),
    ("fares", "SELECT SUM(trips) FROM tmp.top", "71", "S2"),
    ("fares", "SELECT SUM(avg_tip * trips) FROM raw.rides WHERE year = 2023", "$5", "S3"),
    ("fares", "SELECT SUM(fare_total) FROM mart.rides WHERE state = 'NY' AND driver > 1", "none", "L2"),
    ("drivers", "SELECT AVG(trips) FROM raw.rides WHERE year = 2024", "22", "L4"),
    ("drivers", "SELECT SUM(trips) / COUNT(*) FROM raw.rides WHERE year = 2024", "22", "L4"),
])
def test_primary_label(suite, qid, sql, answer, label):  # a taxi warehouse: the rules must not depend on Medicare's names
    got = classify(suite, {"id": qid, "sql": sql, "answer_text": answer, "error": None, "reason": "expected 1, got 2"})
    assert got[0] == label, got


def test_failed_sql_and_misreported_number(suite):
    r = {"id": "avg", "sql": "SELECT 1", "answer_text": "9", "error": None, "reason": "right SQL, but the written answer gives a different number"}
    assert classify(suite, r)[0] == "P1"
    assert classify(suite, {**r, "error": "BinderException: no column"})[0] == "E2"


def test_one_to_many_join_only_multiplies_an_order_total():
    with duckdb.connect() as con:
        con.execute((HERE / "shop.sql").read_text(encoding="utf-8"))
        con.execute("CREATE TABLE raw.coupons AS SELECT * FROM (VALUES (1), (2), (NULL)) t(order_id)")
        shop = Suite(load(HERE / "questions.yaml"), con)
        r = {"id": "d01_revenue", "answer_text": None, "error": None, "reason": "wrong total"}
        where = " WHERE o.year = 2025 AND o.status = 'completed'"
        joined = " FROM raw.orders o JOIN raw.order_items i ON i.order_id = o.order_id" + where
        reverse = " FROM raw.order_items i JOIN raw.orders o ON o.order_id = i.order_id" + where
        assert classify(shop, dict(r, sql="SELECT SUM(o.amount)" + joined))[0] == "L1"
        assert classify(shop, dict(r, sql="SELECT SUM(amount)" + reverse))[0] == "L1"
        # A filter can still make an item total wrong, but the join counts each item once.
        wrong_filter = "SELECT SUM(i.quantity)" + joined + " AND i.quantity > 1"
        assert classify(shop, dict(r, sql=wrong_filter))[0] == "L2"
        assert classify(shop, dict(r, sql="SELECT SUM(DISTINCT o.amount)" + joined))[0] != "L1"
        semi = "SELECT SUM(o.amount)" + joined.replace(" JOIN ", " SEMI JOIN ") + " AND o.amount > 100"
        assert classify(shop, dict(r, sql=semi))[0] == "L2"
        # A missing key cannot match an order, let alone duplicate one.
        coupons = "SELECT SUM(o.amount) FROM raw.orders o JOIN raw.coupons c ON c.order_id = o.order_id" + where
        assert classify(shop, dict(r, sql=coupons))[0] == "L2"


def test_code_returned_instead_of_name():
    con = duckdb.connect()
    con.execute("CREATE TABLE pay AS SELECT * FROM (VALUES (1, 'Card', 9), (2, 'Cash', 4)) t(code, name, trips)")
    q = {"id": "p", "type": "topk", "k": 2, "rank_col": "trips", "question": ["Top 2 payment types by name?"] * 2,
         "gold": ["SELECT name, trips FROM pay ORDER BY 2 DESC"], "gold_alt": [None]}
    r = {"id": "p", "sql": "SELECT code, trips FROM pay ORDER BY 2 DESC", "answer_text": "Card, Cash", "error": None, "reason": "missing column name"}
    assert classify(Suite([q], con), r)[0] == "S3"
    assert classify(Suite([q], con), {**r, "sql": "SELECT code, trips + 1 FROM pay ORDER BY 2 DESC"})[2] != "right numbers, but name is missing or shown as a code"
