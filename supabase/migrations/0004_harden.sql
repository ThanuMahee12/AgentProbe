-- Close what the Supabase security advisor found after 0001-0003.

-- A view runs as its owner by default, which bypasses RLS on the table beneath
-- it: anyone holding the public anon key could read task titles through
-- tasks_without_ticket while tasks itself stayed locked. security_invoker makes
-- the view check the caller's access instead.
alter view tasks_without_ticket set (security_invoker = true);

-- An unpinned search_path lets a caller's schema shadow what a function resolves.
alter function touch_updated_at()   set search_path = '';
alter function tags_distinct(text[]) set search_path = '';
alter function summary_sha(text)     set search_path = '';
