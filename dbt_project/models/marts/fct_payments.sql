-- Grain: one row per payment.
-- Used by: App 4 (reconciliation), App 1 (collections)
select
    p.*,
    i.customer_id,
    i.invoice_date,
    i.is_cancelled  as invoice_is_cancelled
from {{ ref('stg_payments') }} p
left join {{ ref('stg_invoices') }} i using (invoice_id)