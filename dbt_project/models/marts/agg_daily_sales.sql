-- Grain: one row per calendar day, INCLUDING days with no sales (zeros).
-- Pre-computed daily totals for App 1 (trends) and App 5 (forecasting).
with days as (
    select * from {{ ref('dim_date') }}
),

sales as (
    select
        invoice_date,
        count(*) filter (where not is_cancelled)                    as orders,
        sum(total_amount) filter (where not is_cancelled)           as revenue,
        sum(discount_amount) filter (where not is_cancelled)        as discounts,
        count(*) filter (where is_cancelled)                        as cancelled_orders
    from {{ ref('fct_sales') }}
    group by invoice_date
),

cash as (
    select
        movement_date,
        sum(amount) filter (where source = 'expense')               as expenses,
        sum(signed_amount)                                          as net_cash_flow
    from {{ ref('fct_cash_movements') }}
    group by movement_date
)

select
    d.date_day,
    d.day_of_week,
    d.day_name,
    d.week_start,
    d.is_weekend_egypt,
    coalesce(s.orders, 0)           as orders,
    coalesce(s.revenue, 0)          as revenue,
    coalesce(s.discounts, 0)        as discounts,
    coalesce(s.cancelled_orders, 0) as cancelled_orders,
    coalesce(c.expenses, 0)         as expenses,
    coalesce(c.net_cash_flow, 0)    as net_cash_flow
from days d
left join sales s on s.invoice_date = d.date_day
left join cash  c on c.movement_date = d.date_day