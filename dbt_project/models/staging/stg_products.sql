-- One row per catalog product, with the category found by the AI
with products as (
    select * from {{ source('silver', 'products') }}
),

categories as (
    select raw_value, category, label_ar
    from {{ source('silver', 'text_categories') }}
    where task = 'product_category'
)

select
    p.id                                    as product_id,
    p.sku,
    p.name                                  as product_name,
    coalesce(c.category, 'uncategorized')   as product_category,
    coalesce(c.label_ar, 'غير مصنف')        as product_category_ar,
    p.sale_price                            as catalog_sale_price,   -- NULL = invalid price
    p.cost_price                            as catalog_cost_price,   -- NULL = invalid or unknown
    p.active                                as is_active,
    p.archived                              as is_archived,
    p.created_at,
    p.dq_flags
from products p
left join categories c on c.raw_value = p.name