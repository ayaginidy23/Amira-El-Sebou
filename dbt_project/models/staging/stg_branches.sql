-- One row per branch
select
    id          as branch_id,
    name        as branch_name,
    active      as is_active,
    archived    as is_archived
from {{ source('silver', 'branches') }}