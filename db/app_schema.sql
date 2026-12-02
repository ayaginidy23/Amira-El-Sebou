-- ============================================================
-- Application schema: users (login + roles) and the chat log.
-- Kept apart from the business data (public / silver / gold).
--
-- Roles (least privilege):
--   app_auth        reads users, updates only last_login_at   (used by /api/login)
--   chatbot_writer  reads + inserts the chat log, updates only the feedback columns
--   chatbot_reader  unchanged: read-only on gold (used by the agents' tools)
-- Nobody but postgres can change gold, and the agents cannot touch app.users.
-- Safe to run more than once.
-- ============================================================
create schema if not exists app;

create table if not exists app.users (
    user_id        serial primary key,
    username       text unique not null check (username = lower(username)),
    display_name   text,
    password_hash  text not null,                         -- pbkdf2_sha256$iterations$salt$hash
    role           text not null check (role in ('viewer', 'manager', 'admin')),
    is_active      boolean not null default true,
    created_at     timestamptz not null default now(),
    last_login_at  timestamptz
);

create table if not exists app.chat_log (
    id            bigserial primary key,
    created_at    timestamptz not null default now(),
    username      text,
    lang          text not null default 'en',
    question      text not null,
    question_key  text not null,                          -- normalized question, used by the cache
    answer        text,
    verified      boolean,
    cached        boolean not null default false,
    tools         jsonb,
    steps         jsonb,
    model         text,
    seconds       numeric(8, 1),
    feedback      smallint check (feedback in (-1, 1)),   -- thumbs down / up
    feedback_at   timestamptz
);
create index if not exists chat_log_key_idx on app.chat_log (question_key, lang, created_at desc);
create index if not exists chat_log_created_idx on app.chat_log (created_at desc);

-- ---------- roles ----------
do $$
begin
    if not exists (select 1 from pg_roles where rolname = 'app_auth') then
        create role app_auth login password 'app_auth_pw';
    end if;
    if not exists (select 1 from pg_roles where rolname = 'chatbot_writer') then
        create role chatbot_writer login password 'chatbot_writer_pw';
    end if;
end $$;

revoke all on schema app from public;
grant usage on schema app to app_auth, chatbot_writer;

-- login: read users, touch only last_login_at
grant select on app.users to app_auth;
grant update (last_login_at) on app.users to app_auth;

-- chat log: read + add rows, change only the feedback
grant select, insert on app.chat_log to chatbot_writer;
grant update (feedback, feedback_at) on app.chat_log to chatbot_writer;
grant usage on sequence app.chat_log_id_seq to chatbot_writer;
