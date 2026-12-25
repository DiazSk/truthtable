#!/usr/bin/env bash
# Prove the pipeline on made-up data: a full build passes, loading year by year gives the same tables,
# and each kind of bad data stops the build. Run by CI.
#     dbt/check_pipeline.sh WORK_DIR
set -euo pipefail
cd "$(dirname "$0")"
work=$(mkdir -p "$1" && cd "$1" && pwd)
export RAW_DB=$work/raw.duckdb MODELED_DB=$work/full.duckdb DBT_TARGET_PATH=$work/target DBT_LOG_PATH=$work/logs
small='min_rows_per_year: 100'
sql() { uv run python -c 'import duckdb, sys; print(*duckdb.connect(sys.argv[1]).execute(sys.argv[2]).fetchone() or [])' "$@"; }
build() { uv run --group dbt dbt build --quiet --vars "{$small${1:+, $1}}"; }

rm -f "$work"/*.duckdb
uv run python ../tests/cms_sample.py "$work"
uv run python -c "
import sys; sys.path.insert(0, '../suites/medicare')
from build_warehouse import build
build('$work/cms_2023.csv', '$work/cms_2024.csv', '$RAW_DB')"
cp "$RAW_DB" "$work/good.duckdb"

echo "== full build"
build
echo "== 2023 first, then 2024: same tables as the full build"
raw=cms.physician_by_provider_service
sql "$RAW_DB" "DELETE FROM $raw WHERE year = 2024" > /dev/null
MODELED_DB=$work/steps.duckdb build
cp "$work/good.duckdb" "$RAW_DB"
MODELED_DB=$work/steps.duckdb build
for t in fct_services dim_providers dim_procedures; do
  uv run python - "$work" $t <<'PY'
import duckdb, sys
work, t = sys.argv[1:]
con = duckdb.connect()
con.execute(f"ATTACH '{work}/full.duckdb' AS a (READ_ONLY); ATTACH '{work}/steps.duckdb' AS b (READ_ONLY)")
n, extra = con.execute(f"SELECT (SELECT count(*) FROM a.medicare.{t}), (SELECT count(*) FROM (FROM a.medicare.{t} EXCEPT ALL FROM b.medicare.{t})) + (SELECT count(*) FROM (FROM b.medicare.{t} EXCEPT ALL FROM a.medicare.{t}))").fetchone()
assert n and not extra, f"{t}: {extra} rows differ"
print(f"  {t}: {n} rows, identical")
PY
done
echo "== a republished year replaces the old one only when asked"
sql "$RAW_DB" "UPDATE $raw SET Avg_Mdcr_Pymt_Amt = Avg_Mdcr_Pymt_Amt / 2 WHERE year = 2024" > /dev/null
if MODELED_DB=$work/steps.duckdb build > "$work/out.txt" 2>&1; then echo "stale year went unnoticed"; exit 1; fi
grep -q totals_match_the_source "$work/out.txt"
MODELED_DB=$work/steps.duckdb build 'reload_year: 2024'

echo "== bad data stops the build"
bad() {  # test name, change to the raw data, folder of its own so the cases can run side by side
  mkdir -p "$3"; cp "$work/good.duckdb" "$3/raw.duckdb"; rm -f "$3/bad.duckdb"
  export RAW_DB=$3/raw.duckdb MODELED_DB=$3/bad.duckdb DBT_TARGET_PATH=$3/target DBT_LOG_PATH=$3/logs
  sql "$RAW_DB" "$2" > /dev/null
  if build > "$3/out.txt" 2>&1; then echo "MISSED: $2"; return 1; fi
  grep -q "$1" "$3/out.txt" || { echo "stopped, but not by $1: $2"; tail -20 "$3/out.txt"; return 1; }
  echo "  $1 caught: $2"
}
pids=()
while IFS='|' read -r test change; do
  bad "$test" "$change" "$work/bad${#pids[@]}" < /dev/null & pids+=($!)
done <<EOS
unique_grain_fct_services|INSERT INTO $raw FROM $raw WHERE year = 2024 LIMIT 1
no_year_is_missing_or_partial|DELETE FROM $raw WHERE year = 2024 AND Rndrng_NPI > '9000000200'
accepted_values_cms_physician_by_provider_service_Place_Of_Srvc|UPDATE $raw SET Place_Of_Srvc = 'X' WHERE Rndrng_NPI = '9000000001'
relationships_cms_physician_by_provider_service|UPDATE $raw SET Rndrng_Prvdr_State_Abrvtn = 'ZZ' WHERE Rndrng_NPI = '9000000001'
not_null_cms_physician_by_provider_service_Tot_Srvcs|UPDATE $raw SET Tot_Srvcs = NULL WHERE Rndrng_NPI = '9000000001'
values_are_possible|UPDATE $raw SET Tot_Benes = 5 WHERE Rndrng_NPI = '9000000001'
values_are_possible|UPDATE $raw SET Avg_Mdcr_Pymt_Amt = Avg_Mdcr_Alowd_Amt * 2 WHERE Rndrng_NPI = '9000000001'
EOS
for p in "${pids[@]}"; do wait "$p"; done
echo "ok: ${#pids[@]} of ${#pids[@]} caught"
