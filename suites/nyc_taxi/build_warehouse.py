"""Build taxi.duckdb from two months of NYC yellow taxi trips (about 110 MB, public).

    uv run suites/nyc_taxi/build_warehouse.py                 # downloads the two files
    uv run suites/nyc_taxi/build_warehouse.py path/to/parquet # or reads yellow_tripdata_*.parquet from a folder
"""
import sys

import duckdb

src = sys.argv[1] if len(sys.argv) > 1 else "https://d37ci6vzurychx.cloudfront.net/trip-data"
con = duckdb.connect("taxi.duckdb")
con.execute("CREATE SCHEMA IF NOT EXISTS raw; CREATE SCHEMA IF NOT EXISTS mart")

months = " UNION ALL BY NAME ".join(
    f"SELECT *, {year} AS year FROM read_parquet('{src}/yellow_tripdata_{year}-01.parquet')" for year in (2024, 2025))
con.execute(f"CREATE OR REPLACE TABLE raw.yellow_trips AS {months}")
con.execute("COMMENT ON TABLE raw.yellow_trips IS 'NYC TLC yellow taxi trips, January 2024 and January 2025 (see year). "
            "One row per trip. tip_amount is filled in for card payments; cash tips are not recorded.'")

con.execute("""CREATE OR REPLACE TABLE mart.payment_types AS SELECT * FROM (VALUES (0, 'Flex Fare'), (1, 'Credit card'),
    (2, 'Cash'), (3, 'No charge'), (4, 'Dispute'), (5, 'Unknown'), (6, 'Voided')) t(payment_type, name)""")
con.execute("""CREATE OR REPLACE TABLE mart.daily AS
    SELECT year, CAST(tpep_pickup_datetime AS DATE) AS pickup_date, payment_type, COUNT(*) AS trips, SUM(fare_amount) AS fares,
           SUM(tip_amount) AS tips, SUM(total_amount) AS revenue, SUM(cbd_congestion_fee) AS cbd_fees
    FROM raw.yellow_trips GROUP BY ALL""")
con.execute("COMMENT ON TABLE mart.daily IS 'Daily totals by pickup date and payment type.'")

counts = dict(con.execute("SELECT year, COUNT(*) FROM raw.yellow_trips GROUP BY 1").fetchall())
assert 2_500_000 < counts[2024] < 3_500_000 and 3_000_000 < counts[2025] < 4_000_000, counts
print(f"ok: {counts[2024]:,} trips in January 2024, {counts[2025]:,} in January 2025")
