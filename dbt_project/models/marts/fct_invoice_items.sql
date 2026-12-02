-- Grain: one row per invoice line.
-- Used by: App 2 (pricing & profitability), App 1 (top products / categories)
with items as (
    select * from {{ ref('stg_invoice_items') }}
),

invoices as (
    select invoice_id, invoice_date, customer_id, sales_person_id, branch_id, is_cancelled
    from {{ ref('stg_invoices') }}
),

customers as (
    select customer_id, golden_customer_id from {{ ref('stg_customers') }}
),

products as (
    select product_id, product_name, product_category, product_category_ar, catalog_sale_price
    from {{ ref('stg_products') }}
)

select
    it.*,
    i.invoice_date,
    i.customer_id,
    c.golden_customer_id,
    i.sales_person_id,
    i.branch_id,
    i.is_cancelled,
    p.product_name                                          as catalog_product_name,
    coalesce(p.product_category, 'unlinked')                as product_category,
    coalesce(p.product_category_ar, 'غير مربوط')            as product_category_ar,
    p.catalog_sale_price,
    -- 1.00 = sold at catalog price, 0.90 = sold 10% below it
    case when p.catalog_sale_price > 0
         then round((it.unit_sale_price / p.catalog_sale_price)::numeric, 4) end
                                                            as price_realization,
    (it.unit_cost_price is not null
     and it.unit_sale_price < it.unit_cost_price)           as is_below_cost
from items it
join invoices i       using (invoice_id)
left join customers c on c.customer_id = i.customer_id
left join products p  using (product_id)