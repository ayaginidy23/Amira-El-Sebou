-- Grain: one row per invoice.
-- Used by: App 1 (KPIs), App 3 (customers), App 4 (receivables), App 5 (daily series)
with invoices as (
    select * from {{ ref('stg_invoices') }}
),

customers as (
    select customer_id, golden_customer_id, is_placeholder
    from {{ ref('stg_customers') }}
),

items as (
    select
        invoice_id,
        count(*)                                                    as items_count,
        sum(quantity)                                               as units,
        sum(case when line_cost is not null then line_revenue end)  as revenue_with_known_cost,
        sum(line_cost)                                              as known_cost,
        sum(line_gross_profit)                                      as known_gross_profit,
        count(*) filter (where line_cost is null)                   as lines_without_cost
    from {{ ref('stg_invoice_items') }}
    group by invoice_id
),

payments as (
    select
        invoice_id,
        count(*)            as payments_count,
        sum(payment_amount) as payments_total,
        min(payment_date)   as first_payment_date,
        max(payment_date)   as last_payment_date
    from {{ ref('stg_payments') }}
    group by invoice_id
),

as_of as (
    -- "today" for this dataset = the last invoice date
    select max(invoice_date) as as_of_date from invoices
)

select
    i.invoice_id,
    i.invoice_number,
    i.invoice_date,
    i.invoiced_at,
    i.customer_id,
    c.golden_customer_id,
    coalesce(c.is_placeholder, false)       as is_placeholder_customer,
    i.branch_id,
    i.sales_person_id,
    i.invoice_status,
    i.payment_status,
    i.is_cancelled,
    i.subtotal,
    i.discount_amount,
    i.total_amount,
    i.paid_amount,
    i.remaining_amount,
    i.discount_reason_category,
    i.cancel_reason_category,
    i.cancelled_at,
    i.invoice_version,
    coalesce(it.items_count, 0)             as items_count,
    coalesce(it.units, 0)                   as units,
    it.revenue_with_known_cost,
    it.known_cost,
    it.known_gross_profit,
    coalesce(it.lines_without_cost, 0)      as lines_without_cost,
    coalesce(p.payments_count, 0)           as payments_count,
    coalesce(p.payments_total, 0)           as payments_total,
    p.first_payment_date,
    p.last_payment_date,
    case when not i.is_cancelled and i.remaining_amount > 0
         then a.as_of_date - i.invoice_date end as days_outstanding
from invoices i
cross join as_of a
left join customers c using (customer_id)
left join items     it using (invoice_id)
left join payments  p  using (invoice_id)