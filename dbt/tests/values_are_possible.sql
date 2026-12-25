-- CMS hides rows with fewer than 11 patients, and Medicare never pays more than it allows (0.1% covers rounding in the averages).
select * from {{ ref('fct_services') }}
where patients_in_row < 11 or services <= 0 or medicare_payment < 0 or medicare_payment > allowed_amount * 1.001 + 0.01
    or (state is null) = (other_location is null)
