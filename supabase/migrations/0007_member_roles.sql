-- The dashboard has roles now (admin, collaborator, guest), carried in the
-- Firebase custom claim `app_role` and set by `agentprobe member add`. The link
-- graph leads to sessions, which guests do not see, so it is readable by
-- admins and collaborators - the same line firestore.rules draws.
--
-- The owner keeps access by address, so a missing claim cannot lock them out.
-- Issuer and audience stay pinned: Firebase signs every project's tokens with
-- the same keys.

create or replace function is_dashboard_owner() returns boolean
  language sql stable
  set search_path = ''
  return (
    auth.jwt() ->> 'iss' = 'https://securetoken.google.com/agent-probe-8f5dc'
    and auth.jwt() ->> 'aud' = 'agent-probe-8f5dc'
    and (
      auth.jwt() ->> 'email' = 'bthanujan.mahendran@codewilling.com'
      or auth.jwt() ->> 'app_role' in ('admin', 'collaborator')
    )
  );

comment on function is_dashboard_owner() is
  'Admins and collaborators of the agent-probe-8f5dc dashboard (name kept from 0005, where it meant the owner only).';
