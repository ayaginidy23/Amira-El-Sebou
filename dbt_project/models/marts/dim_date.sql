-- Grain: one row per calendar day in the data range (no gaps).
-- Used by: App 5 (forecasting needs every day, even days with no sales)
with bounds as (
    select min(invoice_date) as first_day, max(invoice_date) as last_day
    from {{ ref('stg_invoices') }}
),

days as (
    select generate_series(first_day, last_day, interval '1 day')::date as date_day
    from bounds
)

select
    date_day,
    extract(isodow from date_day)::int          as day_of_week,     -- 1 = Monday ... 7 = Sunday
    trim(to_char(date_day, 'Day'))              as day_name,
    date_trunc('week', date_day)::date          as week_start,
    extract(day from date_day)::int             as day_of_month,
    extract(isodow from date_day) in (5, 6)     as is_weekend_egypt  -- Friday and Saturday
from days