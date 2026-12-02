-- Grain: one row per sales person, with the branch name.
select
    sp.sales_person_id,
    sp.sales_person_name,
    sp.branch_id,
    b.branch_name,
    sp.is_active,
    sp.is_archived
from {{ ref('stg_sales_people') }} sp
left join {{ ref('stg_branches') }} b using (branch_id)