-- One row per sales person
select
    id          as sales_person_id,
    branch_id,
    name        as sales_person_name,
    active      as is_active,
    archived    as is_archived
from {{ source('silver', 'sales_people') }}