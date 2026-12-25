-- Rows, providers, services and all four money columns must survive modeling, for every year.
with source as (
    select year, count(*) as n, count(distinct Rndrng_NPI) as providers, sum(Tot_Srvcs) as services, sum(Avg_Sbmtd_Chrg * Tot_Srvcs) as charges,
        sum(Avg_Mdcr_Alowd_Amt * Tot_Srvcs) as allowed, sum(Avg_Mdcr_Pymt_Amt * Tot_Srvcs) as paid, sum(Avg_Mdcr_Stdzd_Amt * Tot_Srvcs) as standardized
    from {{ source('cms', 'physician_by_provider_service') }} group by year
), fact as (
    select year, count(*) as n, sum(services) as services, sum(submitted_charges) as charges, sum(allowed_amount) as allowed,
        sum(medicare_payment) as paid, sum(standardized_payment) as standardized
    from {{ ref('fct_services') }} group by year
), dim as (
    select year, count(*) as providers, sum(services) as services, sum(medicare_payment) as paid from {{ ref('dim_providers') }} group by year
)
select * from source full join fact using (year) full join dim using (year)
where source.n is distinct from fact.n or source.providers is distinct from dim.providers
    or not coalesce(greatest(  -- relative, because the source side is a sum of floats
        abs(fact.services / source.services - 1), abs(fact.charges / source.charges - 1), abs(fact.allowed / source.allowed - 1),
        abs(fact.paid / source.paid - 1), abs(fact.standardized / source.standardized - 1),
        abs(dim.services / source.services - 1), abs(dim.paid / source.paid - 1)) < 1e-9, false)
