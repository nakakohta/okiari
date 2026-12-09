REVOKE CREATE ON SCHEMA public FROM PUBLIC;
ALTER TABLE local_identities ADD COLUMN must_change_password boolean NOT NULL DEFAULT false;
CREATE INDEX app_users_email_login_idx ON app_users (lower(email));

CREATE TABLE app_sessions (
    digest bytea PRIMARY KEY CHECK (octet_length(digest) = 32),
    user_id uuid NOT NULL REFERENCES app_users(id) ON DELETE CASCADE,
    started_at timestamptz NOT NULL DEFAULT now(),
    last_activity timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX app_sessions_user_idx ON app_sessions (user_id);
CREATE INDEX app_sessions_activity_idx ON app_sessions (last_activity);

CREATE TABLE login_attempts (
    bucket bytea NOT NULL,
    window_start timestamptz NOT NULL,
    attempts integer NOT NULL,
    PRIMARY KEY (bucket, window_start)
);
CREATE INDEX login_attempts_window_idx ON login_attempts (window_start);

CREATE SEQUENCE board_edit_epoch;
CREATE SEQUENCE board_edit_generation;
CREATE TABLE board_edit_barriers (
    board_id bigint NOT NULL REFERENCES shared_boards(id) ON DELETE CASCADE,
    scope text NOT NULL,
    generation bigint NOT NULL,
    PRIMARY KEY (board_id, scope)
);
CREATE TABLE board_field_versions (
    board_id bigint NOT NULL REFERENCES shared_boards(id) ON DELETE CASCADE,
    field_key text NOT NULL,
    edit_order bigint NOT NULL,
    PRIMARY KEY (board_id, field_key)
);
CREATE TABLE board_edit_receipts (
    session_id bytea NOT NULL REFERENCES app_sessions(digest) ON DELETE CASCADE,
    client_id uuid NOT NULL,
    client_seq integer NOT NULL,
    board_id bigint NOT NULL REFERENCES shared_boards(id) ON DELETE CASCADE,
    result jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (session_id, client_id, client_seq)
);
CREATE INDEX board_edit_receipts_created_idx ON board_edit_receipts (created_at);
CREATE INDEX board_edit_receipts_board_idx ON board_edit_receipts (board_id);

CREATE FUNCTION notify_business_change() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, public AS $$
DECLARE
    changed_board bigint;
    changed_key text;
    changed_store bigint;
BEGIN
    IF TG_ARGV[0] = 'board' THEN
        changed_board := CASE WHEN TG_OP = 'DELETE' THEN OLD.board_id ELSE NEW.board_id END;
        UPDATE public.shared_boards SET revision = revision + 1, updated_at = now()
        WHERE id = changed_board RETURNING key INTO changed_key;
        PERFORM pg_notify('okiari_changes', jsonb_build_object('board', changed_key)::text);
    ELSE
        changed_store := CASE WHEN TG_OP = 'DELETE' THEN OLD.store_id ELSE NEW.store_id END;
        PERFORM pg_notify('okiari_changes', jsonb_build_object('table', TG_TABLE_NAME, 'store_id', changed_store)::text);
    END IF;
    RETURN NULL;
END;
$$;

DO $$
DECLARE
    tab text;
BEGIN
    FOREACH tab IN ARRAY ARRAY['dtable_rows','dtable_locks','mdtable_rows','mdtable_columns',
        'mdtable_cells','mdtable_locks','mftable_sections','mftable_rows','mftable_containers','mtable_rows']
    LOOP
        EXECUTE format('CREATE TRIGGER business_changed AFTER INSERT OR UPDATE OR DELETE ON %I
                        FOR EACH ROW EXECUTE FUNCTION notify_business_change(''board'')', tab);
    END LOOP;
    FOREACH tab IN ARRAY ARRAY['meal_reports','inventory_checks','restock_reports','inventories']
    LOOP
        EXECUTE format('CREATE TRIGGER business_changed AFTER INSERT OR UPDATE OR DELETE ON %I
                        FOR EACH ROW EXECUTE FUNCTION notify_business_change(''report'')', tab);
    END LOOP;
END;
$$;
