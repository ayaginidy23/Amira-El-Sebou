-- One row per invoice line, linked to the catalog product found by the AI
with items as (
    select * from {{ source('silver', 'invoice_items') }}
),

mapping as (
    select raw_name, product_id, method, confidence, extra_detail
    from {{ source('silver', 'product_mapping') }}
),

override_categories as (
    select raw_value, category
    from {{ source('silver', 'text_categories') }}
    where task = 'price_override_reason'
)

select
    it.id                                               as invoice_item_id,
    it.invoice_id,
    it.product_name                                     as written_product_name,
    it.product_id                                       as original_product_id,
    -- product chosen by the original system, otherwise the one found by the AI
    coalesce(it.product_id, m.product_id)               as product_id,
    case when it.product_id is not null then 'original'
         else m.method end                              as product_link_method,
    m.confidence                                        as product_link_confidence,
    m.extra_detail                                      as product_extra_detail,
    it.quantity,
    it.unit_sale_price,
    it.unit_cost_price,                                 -- NULL = cost unknown
    it.line_total                                       as line_revenue,
    it.quantity * it.unit_cost_price                    as line_cost,
    it.line_total - it.quantity * it.unit_cost_price    as line_gross_profit,
    it.price_override_reason,
    oc.category                                         as price_override_category,
    it.price_review_status,
    it.price_review_original_price,
    it.dq_flags
from items it
left join mapping m              on m.raw_name = it.product_name
left join override_categories oc on oc.raw_value = it.price_override_reason