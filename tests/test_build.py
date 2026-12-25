"""The Medicare build, end to end on made-up files with the real layout."""
import csv
import importlib.util
from pathlib import Path

import duckdb
import pytest

from cms_sample import write

spec = importlib.util.spec_from_file_location("build_warehouse", Path(__file__).parents[1] / "suites/medicare/build_warehouse.py")
bw = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bw)


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    d = tmp_path_factory.mktemp("cms")
    files = write(d)
    bw.build(*files, str(d / "m.duckdb"))
    return files, str(d / "m.duckdb")


def test_every_service_and_dollar_in_the_source_reaches_the_warehouse(built):
    files, db = built
    con = duckdb.connect(db)
    for year, path in zip((2023, 2024), files):
        rows = [r for r in csv.DictReader(open(path)) if r["Rndrng_Prvdr_Cntry"] == "US"]
        services = sum(float(r["Tot_Srvcs"]) for r in rows)
        assert services % 1  # fractional services are the point: a BIGINT column once rounded them away
        paid = sum(float(r["Tot_Srvcs"]) * float(r["Avg_Mdcr_Pymt_Amt"]) for r in rows)
        got = con.execute(f"SELECT count(*), sum(Tot_Srvcs), sum(Tot_Srvcs * Avg_Mdcr_Pymt_Amt) FROM {bw.RAW} WHERE year = {year}").fetchone()
        assert got == (len(rows), pytest.approx(services, rel=1e-12), pytest.approx(paid, rel=1e-12))
    assert con.execute("SELECT sum(Tot_Mdcr_Pymt_Amt) = (SELECT sum(total_mdcr_pymt) FROM mart.dim_provider) FROM mart.fact_provider_service").fetchone()[0]
    assert con.execute("SELECT count(*) FROM cms.physician_by_provider_service WHERE Rndrng_Prvdr_Crdntls = ''").fetchone()[0] == 0


def test_reloading_a_year_replaces_it(built):
    files, db = built
    con = duckdb.connect(db)
    before = con.execute(f"SELECT year, count(*) FROM {bw.RAW} GROUP BY 1 ORDER BY 1").fetchall()
    bw.load_year(con, files[1], 2024)
    assert con.execute(f"SELECT year, count(*) FROM {bw.RAW} GROUP BY 1 ORDER BY 1").fetchall() == before


def test_a_fractional_patient_count_stops_the_build(built, tmp_path):
    rows = list(csv.reader(open(built[0][0])))
    rows[1][rows[0].index("Tot_Benes")] = "11.5"
    with open(tmp_path / "bad.csv", "w", newline="") as f:
        csv.writer(f).writerows(rows)
    con = duckdb.connect()
    con.execute("CREATE SCHEMA cms")
    with pytest.raises(AssertionError, match="fractional in 1 rows"):
        bw.load_year(con, tmp_path / "bad.csv", 2023)
