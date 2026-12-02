-- Money added to the cash treasury, with the reason category found by the AI
with additions as (
    select * from {{ source('silver', 'treasury_additions') }}
),

categories as (
    select raw_value, category, label_ar
    from {{ source('silver', 'text_categories') }}
    where task = 'treasury_reason'
)

select
    a.id                                                as treasury_addition_id,
    a.amount,
    a.method                                            as payment_method,
    a.reason,
    coalesce(c.category, 'uncategorized')               as reason_category,
    coalesce(c.label_ar, 'غير مصنف')                    as reason_category_ar,
    a.created_by_id                                     as created_by_user_id,
    a.created_at,
    (a.created_at at time zone 'Africa/Cairo')::date    as movement_date,
    a.dq_flags
from additions a
left join categories c on c.raw_value = a.reason