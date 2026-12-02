-- Grain: one row per REAL customer (golden id, after AI duplicate merging).
-- Used by: App 3 (Customer 360, RFM, retention)
-- Full customer names: the dashboard may read them, the chatbot may NOT
{{ config(grants={'select': ['app_reader']}) }}

with customers as (
    select * from {{ ref('stg_customers') }}
),

golden_rows as (
    select * from customers where customer_id = golden_customer_id
),

members as (
    select golden_customer_id, count(*) as merged_records
    from customers
    group by golden_customer_id
),

orders as (
    select
        golden_customer_id,
        count(*)            filter (where not is_cancelled) as orders,
        sum(total_amount)   filter (where not is_cancelled) as revenue,
        sum(remaining_amount) filter (where not is_cancelled) as outstanding,
        min(invoice_date)   filter (where not is_cancelled) as first_order_date,
        max(invoice_date)   filter (where not is_cancelled) as last_order_date
    from {{ ref('fct_sales') }}
    group by golden_customer_id
)

select
    g.golden_customer_id                    as customer_key,
    g.customer_name,
    g.name_type,
    coalesce(g.is_placeholder, false)       as is_placeholder,
    g.duplicate_status,
    g.governorate,
    g.area,
    m.merged_records,
    coalesce(o.orders, 0)                   as orders,
    coalesce(o.revenue, 0)                  as revenue,
    coalesce(o.outstanding, 0)              as outstanding,
    o.first_order_date,
    o.last_order_date
from golden_rows g
join members m       using (golden_customer_id)
left join orders o   using (golden_customer_id)