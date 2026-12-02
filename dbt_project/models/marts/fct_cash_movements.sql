-- Grain: one row per money movement (in or out of the shop).
-- Combines payments, treasury additions, expenses and partner withdrawals.
-- Used by: App 4 (cash position), App 1 (net cash flow)
select
    'payment_' || payment_id                as movement_id,
    payment_date                            as movement_date,
    paid_at                                 as moved_at,
    'sales_payment'                         as source,
    'in'                                    as direction,
    payment_amount                          as amount,
    payment_amount                          as signed_amount,
    payment_method,
    'sales'                                 as category,
    invoice_id
from {{ ref('stg_payments') }}

union all

select
    'treasury_' || treasury_addition_id,
    movement_date,
    created_at,
    'treasury_addition',
    case when amount >= 0 then 'in' else 'out' end,
    abs(amount),
    amount,
    payment_method,
    reason_category,
    null::bigint
from {{ ref('stg_treasury_additions') }}

union all

select
    'expense_' || expense_id,
    expense_date,
    spent_at,
    'expense',
    'out',
    expense_amount,
    -expense_amount,
    payment_method,
    expense_category,
    null::bigint
from {{ ref('stg_expenses') }}

union all

select
    'partner_' || partner_transaction_id,
    movement_date,
    created_at,
    'partner_withdrawal',
    'out',
    amount,
    -amount,
    payment_method,
    reason_category,
    null::bigint
from {{ ref('stg_partner_transactions') }}