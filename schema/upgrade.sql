-- Upgrades a CallTrack database from the first release (Reject status, CT001-style IDs).
-- Existing rows are kept. The app does this itself on start-up; only run it by hand if the
-- app's MySQL user has no ALTER permission. Skip any line whose column or index already exists.
USE calltrack;

ALTER TABLE contacts ADD COLUMN rejected TINYINT(1) NOT NULL DEFAULT 0;
ALTER TABLE contacts ADD COLUMN rejected_at DATETIME NULL;
ALTER TABLE contacts ADD COLUMN contact_no INT UNSIGNED NULL;
ALTER TABLE users ADD COLUMN contact_seq INT UNSIGNED NOT NULL DEFAULT 0;
ALTER TABLE contacts ADD INDEX ix_contacts_rejected (user_id, rejected_at);
ALTER TABLE contacts ADD UNIQUE INDEX uq_contacts_user_no (user_id, contact_no);
UPDATE contacts JOIN (SELECT c.id, u.contact_seq + ROW_NUMBER() OVER (PARTITION BY c.user_id ORDER BY c.id) AS no FROM contacts c JOIN users u ON u.id = c.user_id WHERE c.contact_no IS NULL) t ON t.id = contacts.id
  SET contacts.contact_no = t.no;
UPDATE users SET contact_seq = (SELECT MAX(contact_no) FROM contacts WHERE user_id = users.id) WHERE contact_seq < (SELECT COALESCE(MAX(contact_no), 0) FROM contacts WHERE user_id = users.id);
