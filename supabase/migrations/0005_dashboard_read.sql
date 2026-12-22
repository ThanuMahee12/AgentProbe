-- Let the AgentContext dashboard read the link graph, as the owner, signed in
-- through Firebase.
--
-- Supabase trusts Firebase ID tokens through a Third-Party Auth integration for
-- project agent-probe-8f5dc. A token carrying the custom claim
-- role=authenticated runs as `authenticated`; without it, as `anon`, which no
-- policy here grants anything.
--
-- The check pins issuer AND audience to this Firebase project, then the email.
-- Firebase signs every project's tokens with the same keys, so a token from an
-- unrelated Firebase project is otherwise just as valid a signature.

create function is_dashboard_owner() returns boolean
  language sql stable
  set search_path = ''
  return (
    auth.jwt() ->> 'iss' = 'https://securetoken.google.com/agent-probe-8f5dc'
    and auth.jwt() ->> 'aud' = 'agent-probe-8f5dc'
    and auth.jwt() ->> 'email' = 'bthanujan.mahendran@codewilling.com'
  );

-- Read only. Writes stay with the service role, which bypasses RLS.
create policy dashboard_read on links for select to authenticated
  using ((select is_dashboard_owner()));
create policy dashboard_read on refs for select to authenticated
  using ((select is_dashboard_owner()));

-- Everything within two hops of a record, through refs.
--
-- A topic's page wants more than what links to it directly: a review is *about*
-- the topic, and the sessions that worked on that review's merge request are
-- what someone opening the topic actually wants to find. Those sessions link to
-- the MR, not to the topic, so the walk goes record -> ref -> record.
--
-- security invoker, so the policies above still decide what the caller sees.
create function neighbourhood(p_kind text, p_id text)
  returns table (kind text, id text, rel text, hops int, via_ref bigint)
  language sql stable
  security invoker
  set search_path = ''
as $$
  with direct as (
    -- what this record points at, and what points at it
    select l.to_kind as kind, l.to_id as id, l.rel, 1 as hops
      from public.links l where l.from_kind = p_kind and l.from_id = p_id
    union
    select l.from_kind, l.from_id, l.rel, 1
      from public.links l where l.to_kind = p_kind and l.to_id = p_id
  ),
  -- records pointing at this one directly, e.g. reviews about a topic
  near as (
    select d.kind, d.id from direct d where d.kind <> 'refs'
    union
    select p_kind, p_id
  ),
  -- the refs those records (or this one) touch
  touched as (
    select distinct l.to_id::bigint as ref_id
      from public.links l join near n on l.from_kind = n.kind and l.from_id = n.id
     where l.to_kind = 'refs'
  )
  select d.kind, d.id, d.rel, d.hops, null::bigint from direct d
  union
  select 'refs', t.ref_id::text, 'touches', 2, t.ref_id from touched t
  union
  select l.from_kind, l.from_id, l.rel, 2, t.ref_id
    from public.links l join touched t on l.to_kind = 'refs' and l.to_id = t.ref_id::text
   where not (l.from_kind = p_kind and l.from_id = p_id);
$$;
