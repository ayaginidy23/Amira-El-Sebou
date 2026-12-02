-- Same as dim_customers but with names partly hidden ("محمد أحمد" -> "محمد أ.").
-- This is the ONLY customer table the chatbot and the agents can read.
select
    customer_key,
    case
        when customer_name is null or is_placeholder then customer_name
        else split_part(customer_name, ' ', 1)
             || coalesce(' ' || left(nullif(split_part(customer_name, ' ', 2), ''), 1) || '.', '')
    end                     as customer_name_masked,
    name_type,
    is_placeholder,
    duplicate_status,
    governorate,
    area,
    merged_records,
    orders,
    revenue,
    outstanding,
    first_order_date,
    last_order_date
from {{ ref('dim_customers') }}