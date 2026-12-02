-- One row per invoice, clear names, reason categories from the AI
with invoices as (
    select * from {{ source('silver', 'invoices') }}
),

discount_categories as (
    select raw_value, category
    from {{ source('silver', 'text_categories') }}
    where task = 'discount_reason'
),

cancel_categories as (
    select raw_value, category
    from {{ source('silver', 'text_categories') }}
    where task = 'cancel_reason'
)

select
    i.id                                            as invoice_id,
    i.number                                        as invoice_number,
    i.customer_id,
    i.branch_id,
    i.sales_person_id,
    i.created_by_id                                 as created_by_user_id,
    i.status                                        as invoice_status,
    i.payment_status,
    i.status = 'cancelled'                          as is_cancelled,
    i.subtotal,
    i.discount_amount,
    i.total                                         as total_amount,
    i.paid_amount,
    i.remaining_amount,
    i.discount_reason,
    dc.category                                     as discount_reason_category,
    i.cancel_reason,
    cc.category                                     as cancel_reason_category,
    i.cancelled_at,
    i.version                                       as invoice_version,
    i.created_at                                    as invoiced_at,
    (i.created_at at time zone 'Africa/Cairo')::date as invoice_date,
    i.dq_flags
from invoices i
left join discount_categories dc on dc.raw_value = i.discount_reason
left join cancel_categories   cc on cc.raw_value = i.cancel_reason