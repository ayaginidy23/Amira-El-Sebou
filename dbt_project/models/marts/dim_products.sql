-- Grain: one row per catalog product, with its sales totals.
-- Used by: App 2 (profitability, ABC), App 1 (top products)
with products as (
    select * from {{ ref('stg_products') }}
),

sales as (
    select
        product_id,
        count(*)                                                    as lines,
        count(distinct invoice_id)                                  as invoices,
        sum(quantity)                                               as units_sold,
        sum(line_revenue)                                           as revenue,
        sum(case when line_cost is not null then line_revenue end)  as revenue_with_known_cost,
        sum(line_gross_profit)                                      as known_gross_profit,
        avg(unit_sale_price)                                        as avg_sale_price
    from {{ ref('fct_invoice_items') }}
    where not is_cancelled and product_id is not null
    group by product_id
)

select
    p.*,
    coalesce(s.lines, 0)        as lines,
    coalesce(s.invoices, 0)     as invoices,
    coalesce(s.units_sold, 0)   as units_sold,
    coalesce(s.revenue, 0)      as revenue,
    s.revenue_with_known_cost,
    s.known_gross_profit,
    s.avg_sale_price
from products p
left join sales s using (product_id)