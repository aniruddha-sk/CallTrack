-- Indexes for the queries the app runs. The unique constraints in 001 already cover
-- (user_id, mobile_number), (user_id, contact_code) and (contact_id, review_type).

-- The sheet's sort orders, read one page at a time.
CREATE INDEX IF NOT EXISTS ix_contacts_order   ON contacts (user_id, sort_order, id);
CREATE INDEX IF NOT EXISTS ix_contacts_created ON contacts (user_id, created_at, id);

-- Date filters.
CREATE INDEX IF NOT EXISTS ix_contacts_message ON contacts (user_id, message_completed_at);
CREATE INDEX IF NOT EXISTS ix_contacts_final   ON contacts (user_id, final_completed_at);
CREATE INDEX IF NOT EXISTS ix_reviews_date     ON call_reviews (user_id, review_type, reviewed_at);

-- Rejected contacts are few, so their index holds only those rows.
CREATE INDEX IF NOT EXISTS ix_contacts_rejected ON contacts (user_id, rejected_at) WHERE is_rejected;

-- History of one contact, newest first. Also serves the foreign key on delete.
CREATE INDEX IF NOT EXISTS ix_activity_contact ON contact_activity (contact_id, id DESC);
