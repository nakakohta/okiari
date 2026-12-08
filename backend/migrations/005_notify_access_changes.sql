CREATE FUNCTION notify_access_change() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    PERFORM pg_notify('okiari_auth_changes', '');
    RETURN NULL;
END;
$$;

CREATE TRIGGER memberships_changed AFTER INSERT OR UPDATE OR DELETE ON user_store_assignments
    FOR EACH STATEMENT EXECUTE FUNCTION notify_access_change();
CREATE TRIGGER accounts_changed AFTER UPDATE OR DELETE ON app_users
    FOR EACH STATEMENT EXECUTE FUNCTION notify_access_change();
CREATE TRIGGER session_revoked AFTER DELETE ON app_sessions
    FOR EACH STATEMENT EXECUTE FUNCTION notify_access_change();
