-- A half-loaded or skipped year looks like a real drop in spending, so stop on one.
with years as (select year, count(*) as n from {{ ref('fct_services') }} group by year)
select year, n, lag(n) over (order by year) as previous, lag(year) over (order by year) as previous_year
from years
qualify n < {{ var('min_rows_per_year') }} or year <> previous_year + 1 or abs(n / previous - 1) > 0.15
