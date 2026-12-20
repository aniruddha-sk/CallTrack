-- CallTrack MySQL schema (the app also creates this automatically on start-up)
CREATE DATABASE IF NOT EXISTS calltrack DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
USE calltrack;

CREATE TABLE IF NOT EXISTS users (
        id INT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
        username VARCHAR(32) NOT NULL,
        password_hash VARCHAR(255) NOT NULL,
        contact_seq INT UNSIGNED NOT NULL DEFAULT 0,
        created_at DATETIME NOT NULL,
        UNIQUE KEY uq_users_username (username)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS contacts (
        id INT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
        user_id INT UNSIGNED NOT NULL,
        uid CHAR(11) NOT NULL,
        contact_no INT UNSIGNED NULL,
        mobile CHAR(10) NOT NULL,
        sort_order INT NOT NULL DEFAULT 0,
        message_done TINYINT(1) NOT NULL DEFAULT 0,
        message_at DATETIME NULL,
        call1_review TEXT NULL, call1_at DATETIME NULL,
        call2_review TEXT NULL, call2_at DATETIME NULL,
        call3_review TEXT NULL, call3_at DATETIME NULL,
        final_done TINYINT(1) NOT NULL DEFAULT 0,
        final_at DATETIME NULL,
        rejected TINYINT(1) NOT NULL DEFAULT 0,
        rejected_at DATETIME NULL,
        created_at DATETIME NOT NULL,
        updated_at DATETIME NOT NULL,
        UNIQUE KEY uq_contacts_uid (uid),
        UNIQUE KEY uq_contacts_user_mobile (user_id, mobile),
        UNIQUE KEY uq_contacts_user_no (user_id, contact_no),
        KEY ix_contacts_order (user_id, sort_order, id),
        KEY ix_contacts_created (user_id, created_at),
        KEY ix_contacts_message (user_id, message_at),
        KEY ix_contacts_call1 (user_id, call1_at),
        KEY ix_contacts_call2 (user_id, call2_at),
        KEY ix_contacts_call3 (user_id, call3_at),
        KEY ix_contacts_final (user_id, final_at),
        KEY ix_contacts_rejected (user_id, rejected_at),
        CONSTRAINT fk_contacts_user FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS activity (
        id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
        user_id INT UNSIGNED NOT NULL,
        contact_id INT UNSIGNED NOT NULL,
        action VARCHAR(24) NOT NULL,
        detail TEXT NULL,
        occurred_at DATETIME NOT NULL,
        created_at DATETIME NOT NULL,
        KEY ix_activity_contact (contact_id, id),
        CONSTRAINT fk_activity_contact FOREIGN KEY (contact_id) REFERENCES contacts(id) ON DELETE CASCADE,
        CONSTRAINT fk_activity_user FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
