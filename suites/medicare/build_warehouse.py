"""Build medicare.duckdb from the two CMS files: raw layer (2023 + 2024), the 2023 star schema, one decoy table.

    uv run suites/medicare/build_warehouse.py CSV_2023 CSV_2024 [medicare.duckdb]

"By Provider and Service" CSVs, public, 3.06 GB and 3.25 GB:
https://data.cms.gov/sites/default/files/2025-04/e3f823f8-db5b-4cc7-ba04-e7ae92b99757/MUP_PHY_R25_P05_V20_D23_Prov_Svc.csv
https://data.cms.gov/sites/default/files/2026-05/b5ebab5a-f490-418a-9bce-4b9f31419356/PHY_R26_P05_V10_D24_Prov_Svc.csv
"""
import sys
from pathlib import Path

import duckdb

RAW = "cms.physician_by_provider_service"
# Service counts are fractional in the source (ambulance miles, partial drug units), so they are not integers.
TYPES = {"Tot_Benes": "INTEGER"} | dict.fromkeys(
    ["Tot_Srvcs", "Tot_Bene_Day_Srvcs", "Avg_Sbmtd_Chrg", "Avg_Mdcr_Alowd_Amt", "Avg_Mdcr_Pymt_Amt", "Avg_Mdcr_Stdzd_Amt"], "DOUBLE")


def load_year(con, csv, year):
    """(Re)load one CMS file as typed rows, US addresses only. Returns the rows kept."""
    src = f"read_csv('{csv}', all_varchar = true, header = true)"
    names = [d[0] for d in con.execute(f"SELECT * FROM {src} LIMIT 0").description]
    text = {n: f"nullif(trim({n}), '')" for n in names}
    cast = ", ".join(f"CAST({text[n]} AS {TYPES.get(n, 'VARCHAR')}) AS {n}" for n in names)
    con.execute(f"CREATE TABLE IF NOT EXISTS {RAW} ({', '.join(f'{n} {TYPES.get(n, 'VARCHAR')}' for n in names)}, year INTEGER)")
    con.execute(f"DELETE FROM {RAW} WHERE year = {year}")
    con.execute(f"INSERT INTO {RAW} BY NAME SELECT {cast}, {year} AS year FROM {src} WHERE Rndrng_Prvdr_Cntry = 'US'")
    # a cast to INTEGER rounds without failing, so check that it changed nothing
    read, rounded = con.execute(f"SELECT count(*), count(*) FILTER (WHERE CAST({text['Tot_Benes']} AS DOUBLE) % 1 <> 0) FROM {src}").fetchone()
    assert not rounded, f"{csv}: Tot_Benes is fractional in {rounded:,} rows"
    kept = con.execute(f"SELECT count(*) FROM {RAW} WHERE year = {year}").fetchone()[0]
    print(f"{year}: {read:,} rows read, {read - kept:,} with a non-US address dropped, {kept:,} loaded", flush=True)
    return kept


def build(csv_2023, csv_2024, out="medicare.duckdb"):
    con = duckdb.connect(out)
    con.execute("CREATE SCHEMA IF NOT EXISTS cms; CREATE SCHEMA IF NOT EXISTS mart; CREATE SCHEMA IF NOT EXISTS scratch")
    kept = {2023: load_year(con, csv_2023, 2023), 2024: load_year(con, csv_2024, 2024)}
    con.execute(f"COMMENT ON TABLE {RAW} IS 'CMS Medicare Physician & Other Practitioners by Provider and Service. "
                "One row per NPI x HCPCS code x place of service per year.'")

    # 2023 only, on purpose: this is the layer nobody refreshed, which real warehouses have.
    con.execute((Path(__file__).parent / "mart_2023.sql").read_text())
    for t in ("dim_provider", "dim_hcpcs", "dim_geography", "fact_provider_service"):
        con.execute(f"COMMENT ON TABLE mart.{t} IS 'Modeled star schema, calendar year 2023.'")

    # Decoy: an analyst's leftover temp table. Ranks by submitted charges (not payments) for 2023.
    con.execute(f"""CREATE OR REPLACE TABLE scratch.top_specialties_tmp AS
        SELECT Rndrng_Prvdr_Type AS specialty, SUM(Avg_Sbmtd_Chrg * Tot_Srvcs) AS total_cost,
               COUNT(DISTINCT Rndrng_NPI) AS providers
        FROM {RAW} WHERE year = 2023
        GROUP BY 1 ORDER BY total_cost DESC LIMIT 25""")

    repeats = con.execute(f"SELECT count(*) - count(DISTINCT (Rndrng_NPI, HCPCS_Cd, Place_Of_Srvc, year)) FROM {RAW}").fetchone()[0]
    fact = con.execute("SELECT count(*) FROM mart.fact_provider_service").fetchone()[0]
    con.close()
    assert not repeats, f"{repeats:,} rows repeat a provider, code, place and year"
    assert fact == kept[2023], (fact, kept)
    return kept


if __name__ == "__main__":
    kept = build(*sys.argv[1:4])
    # bands, not exact: CMS republishes and row counts drift
    assert 9_000_000 < kept[2023] < 10_000_000 and 9_000_000 < kept[2024] < 11_000_000, kept
    print("ok")
