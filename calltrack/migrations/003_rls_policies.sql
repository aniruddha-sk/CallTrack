-- Row-level security: the second lock behind the ownership checks in the Flask code.
--
-- Supabase's `postgres` login skips RLS, so policies alone would protect nothing. Instead every
-- request runs in a transaction that switches to the unprivileged role calltrack_app and sets
-- app.user_id from the signed Flask session (see calltrack/db.py). Both settings are local to the
-- transaction, so they cannot leak to another user through a pooled connection.
-- With no app.user_id set, the policies match nothing.

DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'calltrack_app') THEN
        CREATE ROLE calltrack_app NOLOGIN;
    END IF;
END $$;
GRANT calltrack_app TO CURRENT_USER;      -- lets the app's login switch to it

ALTER TABLE users            ENABLE ROW LEVEL SECURITY;
ALTER TABLE contacts         ENABLE ROW LEVEL SECURITY;
ALTER TABLE call_reviews     ENABLE ROW LEVEL SECURITY;
ALTER TABLE contact_activity ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS users_self ON users;
CREATE POLICY users_self ON users TO calltrack_app
    USING (id = (SELECT nullif(current_setting('app.user_id', true), '')::bigint))
    WITH CHECK (id = (SELECT nullif(current_setting('app.user_id', true), '')::bigint));

DROP POLICY IF EXISTS contacts_owner ON contacts;
CREATE POLICY contacts_owner ON contacts TO calltrack_app
    USING (user_id = (SELECT nullif(current_setting('app.user_id', true), '')::bigint))
    WITH CHECK (user_id = (SELECT nullif(current_setting('app.user_id', true), '')::bigint));

DROP POLICY IF EXISTS call_reviews_owner ON call_reviews;
CREATE POLICY call_reviews_owner ON call_reviews TO calltrack_app
    USING (user_id = (SELECT nullif(current_setting('app.user_id', true), '')::bigint))
    WITH CHECK (user_id = (SELECT nullif(current_setting('app.user_id', true), '')::bigint));

DROP POLICY IF EXISTS contact_activity_owner ON contact_activity;
CREATE POLICY contact_activity_owner ON contact_activity TO calltrack_app
    USING (user_id = (SELECT nullif(current_setting('app.user_id', true), '')::bigint))
    WITH CHECK (user_id = (SELECT nullif(current_setting('app.user_id', true), '')::bigint));

-- Only what the app needs. With this role it cannot read password hashes or rewrite history.
GRANT USAGE ON SCHEMA public TO calltrack_app;
GRANT SELECT (id, username, is_active, contact_seq), UPDATE (contact_seq) ON users TO calltrack_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON contacts, call_reviews TO calltrack_app;
GRANT SELECT, INSERT ON contact_activity TO calltrack_app;
GRANT SELECT ON contact_overview TO calltrack_app;

-- Supabase publishes the public schema through its Data API and grants these roles access to new
-- tables. CallTrack never uses that API, so close it.
DO $$
DECLARE r text;
BEGIN
    FOREACH r IN ARRAY ARRAY['anon', 'authenticated'] LOOP
        IF EXISTS (SELECT FROM pg_roles WHERE rolname = r) THEN
            EXECUTE format('REVOKE ALL ON users, contacts, call_reviews, contact_activity, contact_overview FROM %I', r);
            IF to_regclass('calltrack_migrations') IS NOT NULL THEN
                EXECUTE format('REVOKE ALL ON calltrack_migrations FROM %I', r);
            END IF;
        END IF;
    END LOOP;
END $$;
