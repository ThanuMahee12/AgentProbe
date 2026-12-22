-- Tasks, and the ticket each one answers to.
--
-- A task points at a row in `refs`. If the work already has a ticket (Jira,
-- ClickUp, ...) that ticket is the ref; if it has none, a ticket is created in the
-- Notion workspace and that becomes the ref. Either way the task ends up with one.

-- Notion is a ticket system now too.
alter table refs drop constraint refs_system_check;
alter table refs add constraint refs_system_check
  check (system in ('jira', 'clickup', 'slack', 'gitlab', 'github', 'notion'));

create table tasks (
  id         bigint generated always as identity primary key,
  title      text not null,
  status     text not null default 'todo' check (status in ('todo', 'doing', 'blocked', 'done')),
  owner_id   bigint references people (id) on delete set null,
  -- Nullable on purpose. If Notion is unreachable when the task is created, the
  -- task is still recorded and shows up in tasks_without_ticket to be fixed,
  -- instead of the work being lost along with the failed ticket call.
  ref_id     bigint references refs (id) on delete set null,
  due_date   date,
  created_by text,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create index tasks_ref    on tasks (ref_id);
create index tasks_status on tasks (status);

create view tasks_without_ticket as
  select id, title, status, created_at from tasks where ref_id is null and status <> 'done';

-- Same posture as the other tables: service role only until a policy is added.
alter table tasks enable row level security;
