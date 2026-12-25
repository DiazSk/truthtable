-- The 2023 star schema, from the raw layer. Built once and never refreshed: this is the stale layer the study tests.
-- A port of the PySpark notebooks in github.com/DiazSk/medicare-reimbursement-gap-analyzer.
CREATE OR REPLACE TEMP TABLE typed AS
SELECT *,
    sha256(concat_ws('||', Rndrng_NPI, HCPCS_Cd, Place_Of_Srvc)) AS service_sk,
    CAST(Avg_Sbmtd_Chrg * Tot_Srvcs AS DECIMAL(18, 2)) AS Tot_Sbmtd_Chrg,
    CAST(Avg_Mdcr_Alowd_Amt * Tot_Srvcs AS DECIMAL(18, 2)) AS Tot_Mdcr_Alowd_Amt,
    CAST(Avg_Mdcr_Pymt_Amt * Tot_Srvcs AS DECIMAL(18, 2)) AS Tot_Mdcr_Pymt_Amt,
    CAST(Avg_Mdcr_Stdzd_Amt * Tot_Srvcs AS DECIMAL(18, 2)) AS Tot_Mdcr_Stdzd_Amt,
    CAST((Avg_Mdcr_Pymt_Amt - Avg_Mdcr_Stdzd_Amt) * Tot_Srvcs AS DECIMAL(18, 2)) AS Geo_Premium,
    CAST((Avg_Sbmtd_Chrg - Avg_Mdcr_Pymt_Amt) * Tot_Benes AS DECIMAL(18, 2)) AS Patient_Exposure,
    CAST(CASE WHEN Avg_Mdcr_Alowd_Amt > 0 THEN Avg_Sbmtd_Chrg / Avg_Mdcr_Alowd_Amt END AS DECIMAL(12, 6)) AS Markup_Ratio,
    CAST(CASE WHEN Avg_Mdcr_Alowd_Amt > 0 THEN Avg_Mdcr_Pymt_Amt / Avg_Mdcr_Alowd_Amt END AS DECIMAL(12, 6)) AS Mdcr_Pymt_Rate,
    CAST(CASE WHEN Avg_Mdcr_Stdzd_Amt > 0 THEN Avg_Mdcr_Pymt_Amt / Avg_Mdcr_Stdzd_Amt END AS DECIMAL(12, 6)) AS Geo_Adj_Factor,
    HCPCS_Drug_Ind = 'Y' AS is_drug,
    Place_Of_Srvc = 'F' AS is_facility,
    Rndrng_Prvdr_Mdcr_Prtcptg_Ind = 'Y' AS is_participating,
    Rndrng_Prvdr_Ent_Cd = 'O' AS is_org,
    CAST(trunc(TRY_CAST(Rndrng_Prvdr_RUCA AS DOUBLE)) AS INTEGER) AS ruca_int,
    ruca_int BETWEEN 4 AND 10 AS is_rural,
    CASE WHEN ruca_int BETWEEN 1 AND 3 THEN 'Urban' WHEN ruca_int BETWEEN 4 AND 6 THEN 'Large rural'
         WHEN ruca_int BETWEEN 7 AND 10 THEN 'Small rural / isolated' ELSE 'Unknown' END AS ruca_bucket,
    regexp_replace(upper(coalesce(Rndrng_Prvdr_Crdntls, '')), '[.\s]+', '', 'g') AS credentials,
    CASE WHEN regexp_matches(credentials, '(^|[^A-Z])(MD|DO)($|[^A-Z])') THEN 'Physician (MD/DO)'
         WHEN regexp_matches(credentials, '(^|[^A-Z])(NP|APRN|FNP|CRNA)($|[^A-Z])') THEN 'Nurse Practitioner'
         WHEN regexp_matches(credentials, '(^|[^A-Z])(PA|PAC)($|[^A-Z])') THEN 'Physician Assistant'
         WHEN regexp_matches(credentials, '(^|[^A-Z])(OD|DPM|DDS|DMD|DC)($|[^A-Z])') THEN 'Specialist'
         ELSE 'Other/Unknown' END AS provider_tier
FROM cms.physician_by_provider_service WHERE year = 2023;

CREATE OR REPLACE TABLE mart.fact_provider_service AS
SELECT service_sk, Rndrng_NPI AS npi, Rndrng_Prvdr_Type AS specialty, provider_tier, Rndrng_Prvdr_State_Abrvtn AS state_abrvtn,
    ruca_int, ruca_bucket, is_rural, is_participating, is_org, HCPCS_Cd AS hcpcs_cd, is_drug, Place_Of_Srvc AS place_of_srvc, is_facility,
    Tot_Benes, Tot_Srvcs, Tot_Bene_Day_Srvcs, Avg_Sbmtd_Chrg, Avg_Mdcr_Alowd_Amt, Avg_Mdcr_Pymt_Amt, Avg_Mdcr_Stdzd_Amt,
    Tot_Sbmtd_Chrg, Tot_Mdcr_Alowd_Amt, Tot_Mdcr_Pymt_Amt, Tot_Mdcr_Stdzd_Amt,
    Markup_Ratio, Mdcr_Pymt_Rate, Geo_Adj_Factor, Geo_Premium, Patient_Exposure
FROM typed;

-- any_value skips NULLs, like Spark's first(ignorenulls=True). It is safe here because these attributes don't vary within
-- a provider, except participation: 522 providers have both Y and N rows, so that one takes Y if any row says so.
CREATE OR REPLACE TABLE mart.dim_provider AS
SELECT Rndrng_NPI AS npi, any_value(Rndrng_Prvdr_Last_Org_Name) AS last_org_name, any_value(Rndrng_Prvdr_First_Name) AS first_name,
    any_value(Rndrng_Prvdr_Crdntls) AS credentials_raw, any_value(typed.provider_tier) AS provider_tier, any_value(Rndrng_Prvdr_Ent_Cd) AS ent_cd,
    any_value(typed.is_org) AS is_org, any_value(Rndrng_Prvdr_Type) AS specialty, max(Rndrng_Prvdr_Mdcr_Prtcptg_Ind) AS participation,
    bool_or(typed.is_participating) AS is_participating, any_value(Rndrng_Prvdr_City) AS city, any_value(Rndrng_Prvdr_State_Abrvtn) AS state_abrvtn,
    any_value(Rndrng_Prvdr_State_FIPS) AS state_fips, any_value(Rndrng_Prvdr_Zip5) AS zip5, any_value(typed.ruca_int) AS ruca_int,
    any_value(typed.ruca_bucket) AS ruca_bucket, any_value(typed.is_rural) AS is_rural,
    CAST(SUM(Tot_Mdcr_Pymt_Amt) AS DECIMAL(18, 2)) AS total_mdcr_pymt, SUM(Tot_Srvcs) AS total_services,
    COUNT(DISTINCT HCPCS_Cd) AS n_distinct_hcpcs,
    CASE WHEN any_value(typed.is_org) THEN any_value(Rndrng_Prvdr_Last_Org_Name)
         ELSE concat_ws(' ', any_value(Rndrng_Prvdr_First_Name), any_value(Rndrng_Prvdr_Last_Org_Name)) END AS display_name
FROM typed GROUP BY 1;

CREATE OR REPLACE TABLE mart.dim_hcpcs AS
SELECT HCPCS_Cd AS hcpcs_cd, any_value(HCPCS_Desc) AS hcpcs_desc, any_value(HCPCS_Drug_Ind) AS hcpcs_drug_ind, any_value(typed.is_drug) AS is_drug,
    SUM(Tot_Srvcs) AS national_services, CAST(SUM(Tot_Mdcr_Pymt_Amt) AS DECIMAL(18, 2)) AS national_mdcr_pymt,
    COUNT(DISTINCT Rndrng_NPI) AS n_providers, HCPCS_Cd[1] AS hcpcs_family
FROM typed GROUP BY HCPCS_Cd;

CREATE OR REPLACE TABLE mart.dim_geography AS
SELECT Rndrng_Prvdr_State_Abrvtn AS state_abrvtn, any_value(Rndrng_Prvdr_State_FIPS) AS state_fips, COUNT(DISTINCT Rndrng_NPI) AS n_providers,
    CAST(SUM(Tot_Benes) AS BIGINT) AS total_benes_proxy, CAST(SUM(Tot_Mdcr_Pymt_Amt) AS DECIMAL(18, 2)) AS total_mdcr_pymt,
    AVG(CASE WHEN is_rural THEN 1 ELSE 0 END) AS rural_share_of_rows, CAST(AVG(Geo_Adj_Factor) AS DECIMAL(16, 10)) AS avg_geo_adj_factor
FROM typed GROUP BY 1;
DROP TABLE typed;
