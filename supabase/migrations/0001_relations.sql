-- Relational facts and the tracer. Documents (sessions, decisions, ideas, MR
-- reviews) stay in Firestore; this schema holds what connects them.
--
-- Nothing here stores a secret. A webhook is a name and a channel plus a
-- reference to where the real URL lives; a server is an ssh alias, not an IP.
-- Anything that reads these tables can read every column, so a credential in a
-- column is a credential given to every agent that holds the key.

create table people (
  id             bigint generated always as identity primary key,
  name           text not null,
  email          text unique,
  slack_user_id  text unique,
  slack_username text,
  github         text,
  gitlab         text,
  created_at     timestamptz not null default now()
);

create table channels (
  id               bigint generated always as identity primary key,
  slack_channel_id text not null unique,
  name             text not null,
  purpose          text,
  created_at       timestamptz not null default now()
);

-- The ssh alias that shellrc already resolves (alchmy_ny5p01, slidev, ...).
-- The address stays in shellrc, which is private for that reason.
create table servers (
  id         bigint generated always as identity primary key,
  alias      text not null unique,
  role       text,
  env        text check (env in ('dev', 'stag', 'prod')),
  created_at timestamptz not null default now()
);

-- A reference to a webhook, never the webhook. A Slack webhook URL lets anyone
-- who holds it post as the app, so it belongs in a secret store; secret_ref names
-- where (an SSM parameter, a root-only file, a Vault secret id).
create table webhooks (
  id         bigint generated always as identity primary key,
  name       text not null unique,
  channel_id bigint references channels (id) on delete set null,
  secret_ref text not null,
  created_at timestamptz not null default now()
);

-- Things that live in someone else's system. Only the title and status are
-- cached, never a ticket body or Slack message text: the link reaches those.
-- A Slack thread is keyed by channel id + thread_ts, not by its URL.
create table refs (
  id          bigint generated always as identity primary key,
  system      text not null check (system in ('jira', 'clickup', 'slack', 'gitlab', 'github')),
  kind        text not null check (kind in ('ticket', 'thread', 'mr', 'pr')),
  external_id text not null,
  url         text,
  title       text,
  status      text,
  fetched_at  timestamptz,
  created_at  timestamptz not null default now(),
  unique (system, kind, external_id)
);

-- The tracer. Each row joins two records. Firestore documents are named by their
-- path (sessions/<id>, mrs/MR1451, memory/<owner>/entries/<slug>); rows in this
-- database as `<table>/<id>`. Firestore is the source of truth for documents, so
-- a deleted document leaves its links dangling - check for those periodically.
create table links (
  id         bigint generated always as identity primary key,
  from_kind  text not null,
  from_id    text not null,
  rel        text not null,
  to_kind    text not null,
  to_id      text not null,
  created_by text,
  created_at timestamptz not null default now(),
  unique (from_kind, from_id, rel, to_kind, to_id)
);

create index links_from on links (from_kind, from_id);
create index links_to   on links (to_kind, to_id);

-- Row level security on, no policies: only the service role, which bypasses it,
-- can read or write. Add a policy deliberately when something else needs access.
alter table people   enable row level security;
alter table channels enable row level security;
alter table servers  enable row level security;
alter table webhooks enable row level security;
alter table refs     enable row level security;
alter table links    enable row level security;
