"""Build medicare.duckdb: raw CMS layer (2023 + 2024), the 2023 star schema, one decoy table.

    uv run suites/medicare/build_warehouse.py ../medicare-reimbursement-gap-analyzer/data PHY_R26_P05_V10_D24_Prov_Svc.csv

The second argument is the CMS CY2024 "by Provider and Service" CSV (3.25 GB):
https://data.cms.gov/sites/default/files/2026-05/b5ebab5a-f490-418a-9bce-4b9f31419356/PHY_R26_P05_V10_D24_Prov_Svc.csv
"""
import sys

import duckdb

src, csv_2024 = sys.argv[1], sys.argv[2]
con = duckdb.connect("medicare.duckdb")
con.sql("INSTALL delta; LOAD delta; CREATE SCHEMA IF NOT EXISTS mart; CREATE SCHEMA IF NOT EXISTS cms;"
        "CREATE SCHEMA IF NOT EXISTS scratch;")

# delta_scan, not a parquet glob: an overwritten Delta table can leave stale files behind.
for t in ["dim_provider", "dim_hcpcs", "dim_geography", "fact_provider_service"]:
    con.sql(f"CREATE OR REPLACE TABLE mart.{t} AS SELECT * FROM delta_scan('{src}/gold/{t}')")
    con.sql(f"COMMENT ON TABLE mart.{t} IS 'Modeled star schema, calendar year 2023.'")

# Raw layer: only the 28 CMS columns + year, so agents meet the real-world Avg_* shape.
cms_cols = ", ".join(c for c in con.sql(
    f"SELECT * FROM delta_scan('{src}/silver/physician_by_provider_service') LIMIT 0").columns
    if c.startswith(("Rndrng_", "HCPCS_", "Place_Of", "Tot_Benes", "Tot_Srvcs", "Tot_Bene_Day", "Avg_")))
con.sql(f"""CREATE OR REPLACE TABLE cms.physician_by_provider_service AS
    SELECT {cms_cols}, CAST(Source_Year AS INT) AS year
    FROM delta_scan('{src}/silver/physician_by_provider_service')""")

# CY2024 straight from the CMS CSV, typed and filtered the way Silver treated 2023 (US only).
# The mart is deliberately not rebuilt: it stays 2023, the stale layer real warehouses have.
cols = ", ".join(f"CAST({c} AS {t})" for c, t in con.execute(
    "SELECT column_name, data_type FROM duckdb_columns() WHERE schema_name = 'cms' "
    "AND table_name = 'physician_by_provider_service' AND column_name <> 'year' ORDER BY column_index").fetchall())
con.sql(f"""INSERT INTO cms.physician_by_provider_service
    SELECT {cols}, 2024 FROM read_csv('{csv_2024}', all_varchar = true) WHERE Rndrng_Prvdr_Cntry = 'US'""")
con.sql("COMMENT ON TABLE cms.physician_by_provider_service IS "
        "'CMS Medicare Physician & Other Practitioners by Provider and Service. "
        "One row per NPI x HCPCS code x place of service per year.'")

# Decoy: an analyst's leftover temp table. Ranks by submitted charges (not payments) for 2023.
con.sql("""CREATE OR REPLACE TABLE scratch.top_specialties_tmp AS
    SELECT Rndrng_Prvdr_Type AS specialty, SUM(Avg_Sbmtd_Chrg * Tot_Srvcs) AS total_cost,
           COUNT(DISTINCT Rndrng_NPI) AS providers
    FROM cms.physician_by_provider_service WHERE year = 2023
    GROUP BY 1 ORDER BY total_cost DESC LIMIT 25""")

counts = dict(con.execute("SELECT year, count(*) FROM cms.physician_by_provider_service GROUP BY 1").fetchall())
n = con.execute("SELECT count(*) FROM mart.fact_provider_service").fetchone()[0]
# bands, not exact: CMS republishes and row counts drift
assert 9_000_000 < n < 10_000_000 and n == counts[2023], (n, counts)
assert 9_000_000 < counts[2024] < 11_000_000, counts
print(f"ok: mart {n:,} rows (2023); raw 2023 {counts[2023]:,}, 2024 {counts[2024]:,}")
