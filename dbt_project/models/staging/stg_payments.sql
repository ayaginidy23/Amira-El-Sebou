-- One row per payment received
select
    id                                              as payment_id,
    receipt_number,
    invoice_id,
    amount                                          as payment_amount,
    method                                          as payment_method,
    recorded_by_id                                  as recorded_by_user_id,
    paid_at,
    (paid_at at time zone 'Africa/Cairo')::date     as payment_date,
    dq_flags
from {{ source('silver', 'payments') }}