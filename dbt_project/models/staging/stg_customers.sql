-- One row per customer, with the AI profile (name type, golden id)
with customers as (
    select * from {{ source('silver', 'customers') }}
),

profile as (
    select * from {{ source('silver', 'customer_profile') }}
)

select
    c.id                                            as customer_id,
    c.name                                          as customer_name,
    coalesce(p.name_type, 'no_name')                as name_type,
    p.name_type = 'placeholder'                     as is_placeholder,
    coalesce(p.golden_customer_id, c.id)            as golden_customer_id,
    p.duplicate_status,
    p.governorate,
    p.area,
    c.archived                                      as is_archived,
    c.created_at,
    c.dq_flags
from customers c
left join profile p on p.customer_id = c.id