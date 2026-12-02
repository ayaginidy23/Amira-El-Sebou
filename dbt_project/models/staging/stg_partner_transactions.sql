-- Money withdrawn by business partners, with the reason category found by the AI
with transactions as (
    select * from {{ source('silver', 'partner_transactions') }}
),

categories as (
    select raw_value, category, label_ar
    from {{ source('silver', 'text_categories') }}
    where task = 'partner_reason'
)

select
    t.id                                                as partner_transaction_id,
    t.partner_id,
    t.transaction_type,
    t.amount,
    t.method                                            as payment_method,
    t.reason,
    coalesce(c.category, 'uncategorized')               as reason_category,
    coalesce(c.label_ar, 'غير مصنف')                    as reason_category_ar,
    t.created_by_id                                     as created_by_user_id,
    t.created_at,
    (t.created_at at time zone 'Africa/Cairo')::date    as movement_date
from transactions t
left join categories c on c.raw_value = t.reason