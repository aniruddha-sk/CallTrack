-- Optional candidate name for each contact. Existing contacts keep NULL; nothing else changes.
-- Name search always runs inside one user's contacts (ix on user_id), so it needs no index of its own.

ALTER TABLE contacts ADD COLUMN IF NOT EXISTS candidate_name text;
DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_constraint WHERE conname = 'ck_contacts_candidate_name') THEN
        ALTER TABLE contacts ADD CONSTRAINT ck_contacts_candidate_name
            CHECK (candidate_name IS NULL OR length(btrim(candidate_name)) BETWEEN 1 AND 100);
    END IF;
END $$;

-- New columns can only be added at the end of an existing view. Only when this column is missing,
-- so re-running this file after a later one cannot remove that file's columns.
DO $view$
BEGIN
    IF NOT EXISTS (SELECT FROM information_schema.columns
                   WHERE table_schema = 'public' AND table_name = 'contact_overview' AND column_name = 'candidate_name') THEN
        EXECUTE $sql$
CREATE OR REPLACE VIEW contact_overview WITH (security_invoker = true) AS
SELECT c.id, c.user_id, c.contact_code, c.uid, c.mobile_number, c.sort_order,
       c.message_status, c.message_completed_at,
       r1.review_text AS call1_review, r1.reviewed_at AS call1_at,
       r2.review_text AS call2_review, r2.reviewed_at AS call2_at,
       r3.review_text AS call3_review, r3.reviewed_at AS call3_at,
       c.final_status, c.final_completed_at, c.is_rejected, c.rejected_at, c.created_at,
       c.resume_status, c.resume_received_at, c.candidate_name
FROM contacts c
LEFT JOIN call_reviews r1 ON r1.contact_id = c.id AND r1.user_id = c.user_id AND r1.review_type = 'FIRST'
LEFT JOIN call_reviews r2 ON r2.contact_id = c.id AND r2.user_id = c.user_id AND r2.review_type = 'SECOND'
LEFT JOIN call_reviews r3 ON r3.contact_id = c.id AND r3.user_id = c.user_id AND r3.review_type = 'THIRD'
        $sql$;
    END IF;
END $view$;

GRANT SELECT ON contact_overview TO calltrack_app;
DO $$
DECLARE r text;
BEGIN
    FOREACH r IN ARRAY ARRAY['anon', 'authenticated'] LOOP
        IF EXISTS (SELECT FROM pg_roles WHERE rolname = r) THEN
            EXECUTE format('REVOKE ALL ON contact_overview FROM %I', r);
        END IF;
    END LOOP;
END $$;
