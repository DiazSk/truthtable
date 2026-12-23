# Column dictionary

## cms.physician_by_provider_service
CMS Medicare Physician & Other Practitioners, by Provider and Service. One row per rendering
provider (NPI) x HCPCS code x place of service x year.

- Rndrng_NPI: the rendering provider's National Provider Identifier.
- Rndrng_Prvdr_Last_Org_Name, _First_Name, _MI, _Crdntls: last name (or organization name), first name, middle initial, credentials.
- Rndrng_Prvdr_Ent_Cd: I = individual, O = organization.
- Rndrng_Prvdr_St1, _St2, _City, _State_Abrvtn, _State_FIPS, _Zip5, _Cntry: the provider's address.
- Rndrng_Prvdr_RUCA, _RUCA_Desc: Rural-Urban Commuting Area code of the provider's ZIP code, and its description.
- Rndrng_Prvdr_Type: the provider's specialty, derived from claims.
- Rndrng_Prvdr_Mdcr_Prtcptg_Ind: Y = participates in Medicare (accepts assignment), N = does not.
- HCPCS_Cd, HCPCS_Desc: the procedure or service code and its description.
- HCPCS_Drug_Ind: Y = the code is a drug.
- Place_Of_Srvc: F = facility, O = office (non-facility).
- Tot_Benes: number of distinct Medicare beneficiaries who received this service from this provider, in this row.
- Tot_Srvcs: number of services provided.
- Tot_Bene_Day_Srvcs: number of distinct beneficiary/day services.
- Avg_Sbmtd_Chrg: average charge the provider submitted, per service.
- Avg_Mdcr_Alowd_Amt: average Medicare allowed amount per service (Medicare's payment plus the beneficiary's deductible and coinsurance).
- Avg_Mdcr_Pymt_Amt: average amount Medicare paid per service.
- Avg_Mdcr_Stdzd_Amt: average Medicare payment per service, standardized to remove geographic price differences.
- year: calendar year.

## mart.fact_provider_service
Same grain as the raw table, one year. Lower-case keys (npi, hcpcs_cd, specialty, place_of_srvc, state_abrvtn).
- Tot_Sbmtd_Chrg, Tot_Mdcr_Alowd_Amt, Tot_Mdcr_Pymt_Amt, Tot_Mdcr_Stdzd_Amt: the matching Avg_* column x Tot_Srvcs.
- Markup_Ratio: Avg_Sbmtd_Chrg / Avg_Mdcr_Alowd_Amt for the row.
- Mdcr_Pymt_Rate: Avg_Mdcr_Pymt_Amt / Avg_Mdcr_Alowd_Amt for the row.
- Geo_Adj_Factor: Avg_Mdcr_Pymt_Amt / Avg_Mdcr_Stdzd_Amt for the row.
- Geo_Premium: (Avg_Mdcr_Pymt_Amt - Avg_Mdcr_Stdzd_Amt) x Tot_Srvcs.
- Patient_Exposure: (Avg_Sbmtd_Chrg - Avg_Mdcr_Pymt_Amt) x Tot_Benes.
- is_facility (place of service F), is_participating (Y), is_drug (Y), is_org (entity O), is_rural (RUCA 4 to 10).
- ruca_int: the RUCA code as an integer. ruca_bucket: Urban (1-3), Large rural (4-6), Small rural / isolated (7-10), Unknown.
- provider_tier: credentials normalized into a tier. service_sk: surrogate key.

## mart.dim_provider
One row per NPI: names, display_name, credentials_raw, provider_tier, ent_cd, is_org, specialty, participation,
is_participating, address, ruca_int, ruca_bucket, is_rural, plus total_mdcr_pymt, total_services and
n_distinct_hcpcs (distinct HCPCS codes the provider billed).

## mart.dim_hcpcs
One row per HCPCS code: hcpcs_desc, hcpcs_drug_ind, is_drug, national_services, national_mdcr_pymt,
n_providers, hcpcs_family (the code's first character).

## mart.dim_geography
One row per state code: state_fips, n_providers, total_benes_proxy (a sum of Tot_Benes), total_mdcr_pymt,
rural_share_of_rows, avg_geo_adj_factor.
