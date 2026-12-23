# Data team notes

- **Freshness.** cms.physician_by_provider_service holds calendar years 2023 and 2024; filter on `year`.
  The mart.* tables are 2023 only and have not been refreshed for 2024. For the latest year, use cms.
- **scratch.\*** is analysts' working space: unreviewed, not for reporting.
- **Money columns.** Avg_* columns are per-service averages within one row. A total is Avg_* x Tot_Srvcs.
  Never SUM an Avg_* column. An average per service across rows is SUM(Avg_* x Tot_Srvcs) / SUM(Tot_Srvcs).
- **Cost.** Cost to Medicare means the Medicare payment amount. The allowed amount adds the patient's
  share. Submitted charges are providers' list prices, not cost.
- **Ratios across groups** come from totals, SUM(a) / SUM(b). Averaging a row-level ratio column
  (Markup_Ratio, Mdcr_Pymt_Rate, Geo_Adj_Factor) weights every row equally and gives a different number.
- **Beneficiary counts.** Tot_Benes counts distinct beneficiaries within one row. The same person appears
  in many rows, so summing Tot_Benes overcounts people.
- **Providers.** A provider has a separate row per code and per place of service; count providers as distinct NPIs.
- **Geography.** State codes include territories (AS, GU, MP, PR, VI), the Federated States of Micronesia (FM),
  armed forces addresses (AA, AE, AP) and XX (unknown). "State" means the 50 states plus DC unless asked
  otherwise. Non-US addresses are already excluded.
- **Rural and urban.** Urban is RUCA 1-3 and rural is RUCA 4-10. RUCA 99 or missing is unknown, so
  "not rural" is not the same as urban.
- **Suppression.** CMS drops rows with fewer than 11 beneficiaries.
