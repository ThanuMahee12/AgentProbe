-- Tags for what matters, a short log of ticket updates, and change tracking.
--
-- The ticket itself (Notion, Jira, ClickUp) holds the detail. This database holds
-- what is needed to find and connect tickets: tags, one-line updates, and links.
-- Nothing here repeats a ticket body.
--
-- Depends on 0001 (refs, links) and 0002 (tasks).

-- ---------------------------------------------------------------- change tracking
-- The local offline mirror decides what is recent from updated_at, so it has to be
-- true. tasks already had the column and nothing kept it current; refs had none.

alter table refs add column updated_at timestamptz not null default now();

create function touch_updated_at() returns trigger
language plpgsql as $$
begin
  new.updated_at = now();
  return new;
end;
$$;

create trigger refs_touch  before update on refs  for each row execute function touch_updated_at();
create trigger tasks_touch before update on tasks for each row execute function touch_updated_at();

create index refs_updated  on refs  (updated_at desc);
create index tasks_updated on tasks (updated_at desc);

-- ---------------------------------------------------------------------- tags
-- text[] with a GIN index answers "everything tagged prod-impact" without a join
-- table. Tags are lowercase kebab-case, so `Prod Impact` and `prod-impact` cannot
-- become two tags, and a tag cannot be listed twice on the same row.

create function tags_distinct(t text[]) returns boolean
language sql immutable as $$
  select cardinality(t) = (select count(distinct x) from unnest(t) as x)
$$;

alter table refs  add column tags text[] not null default '{}';
alter table tasks add column tags text[] not null default '{}';

alter table refs add constraint refs_tags_form
  check (array_to_string(tags, ',') ~ '^([a-z0-9]+(-[a-z0-9]+)*(,[a-z0-9]+(-[a-z0-9]+)*)*)?$'
         and tags_distinct(tags));
alter table tasks add constraint tasks_tags_form
  check (array_to_string(tags, ',') ~ '^([a-z0-9]+(-[a-z0-9]+)*(,[a-z0-9]+(-[a-z0-9]+)*)*)?$'
         and tags_distinct(tags));

create index refs_tags  on refs  using gin (tags);
create index tasks_tags on tasks using gin (tags);

-- ------------------------------------------------------------- ticket updates
-- One row per change worth remembering, as a sentence or two - not a copy of the
-- ticket text. body_sha is computed here, not by the writer, so no client can skip
-- or disagree about it: writing the same update twice (a retry, or an offline
-- queue replaying) hits the unique key and does nothing.
--
-- convert_to() is only STABLE, which a generated column rejects. The wrapper
-- declares it IMMUTABLE, which holds because the database encoding is fixed at
-- creation and Supabase's is always UTF8.

create function summary_sha(s text) returns text
language sql immutable as $$
  select encode(sha256(convert_to(lower(btrim(s)), 'UTF8')), 'hex')
$$;

create table ticket_updates (
  id         bigint generated always as identity primary key,
  ref_id     bigint not null references refs (id) on delete cascade,
  summary    text not null check (char_length(summary) between 1 and 500),
  body_sha   text generated always as (summary_sha(summary)) stored,
  created_by text,
  created_at timestamptz not null default now(),
  unique (ref_id, body_sha)
);

create index ticket_updates_ref on ticket_updates (ref_id, created_at desc);

-- Same posture as every other table: service role only until a policy is added.
alter table ticket_updates enable row level security;

-- Tickets that are the same work are linked, not merged and not copied:
--   links(from_kind='refs', from_id='<a>', rel='duplicates', to_kind='refs', to_id='<b>')
-- Other relations worth using: blocks, relates_to, caused_by, fixed_by.
