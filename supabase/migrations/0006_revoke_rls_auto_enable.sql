-- rls_auto_enable() is the project template's event trigger (ensure_rls) that
-- switches row level security on for every new table in public. It is
-- SECURITY DEFINER and was executable by anon and authenticated through
-- /rest/v1/rpc, which the advisor flags. An event trigger function cannot do
-- anything useful when called directly, and the trigger itself does not need
-- the caller to hold EXECUTE, so revoking costs nothing and closes the finding.
revoke execute on function public.rls_auto_enable() from public, anon, authenticated;
