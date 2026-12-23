-- The production application role (docs/database.md, Roles and permissions; ADR-059).
-- Run as the owner role after every migration, because grants cover only tables that exist.
-- Safe to run again. Set the password afterwards in psql with: \password gaplens_app

DO $$
BEGIN
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'gaplens_app') THEN
    CREATE ROLE gaplens_app LOGIN;
  END IF;
END
$$;

GRANT USAGE ON SCHEMA public TO gaplens_app;
REVOKE CREATE ON SCHEMA public FROM gaplens_app;

GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO gaplens_app;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO gaplens_app;

-- The audit trail is append-only for the app.
REVOKE UPDATE, DELETE, TRUNCATE ON audit_events FROM gaplens_app;
-- Only migrations, run by the owner, move the schema version.
REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON alembic_version FROM gaplens_app;

-- Supabase's API roles get access to new tables in public by default. GapLens does not use
-- the Data API, so they get none.
DO $$
DECLARE
  api_role text;
BEGIN
  FOREACH api_role IN ARRAY ARRAY['anon', 'authenticated'] LOOP
    IF EXISTS (SELECT FROM pg_roles WHERE rolname = api_role) THEN
      EXECUTE format('REVOKE ALL ON ALL TABLES IN SCHEMA public FROM %I', api_role);
      EXECUTE format('REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM %I', api_role);
    END IF;
  END LOOP;
END
$$;
