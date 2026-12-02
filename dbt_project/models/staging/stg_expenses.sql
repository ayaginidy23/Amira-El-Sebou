-- One row per expense, with the category found by the AI
with expenses as (
    select * from {{ source('silver', 'expenses') }}
),

categories as (
    select raw_value, category, label_ar
    from {{ source('silver', 'text_categories') }}
    where task = 'expense_reason'
)

select
    e.id                                                as expense_id,
    e.amount                                            as expense_amount,
    e.reason                                            as expense_reason,
    coalesce(c.category, 'uncategorized')               as expense_category,
    coalesce(c.label_ar, 'غير مصنف')                    as expense_category_ar,
    e.method                                            as payment_method,
    e.branch_id,
    e.created_by_id                                     as created_by_user_id,
    e.created_at                                        as spent_at,
    (e.created_at at time zone 'Africa/Cairo')::date    as expense_date,
    e.dq_flags
from expenses e
left join categories c on c.raw_value = e.reason