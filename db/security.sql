-- Read-only database users for the applications.
-- Neither user can see Bronze (public) or Silver, and neither can change data.
-- Table-level grants on Gold are applied by dbt on every run (see dbt_project.yml).

DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'app_reader') THEN
        CREATE ROLE app_reader LOGIN PASSWORD 'app_reader_pw';
    END IF;
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'chatbot_reader') THEN
        CREATE ROLE chatbot_reader LOGIN PASSWORD 'chatbot_reader_pw';
    END IF;
END
$$;

-- Both may look inside the gold schema (table access is granted per table by dbt)
GRANT USAGE ON SCHEMA gold TO app_reader, chatbot_reader;

-- Make sure they have nothing on the raw and cleaned layers
REVOKE ALL ON ALL TABLES IN SCHEMA public  FROM app_reader, chatbot_reader;
REVOKE ALL ON ALL TABLES IN SCHEMA silver  FROM app_reader, chatbot_reader;
REVOKE ALL ON SCHEMA silver  FROM app_reader, chatbot_reader;
REVOKE ALL ON SCHEMA staging FROM app_reader, chatbot_reader;