"""Install the watchlist on Supabase deployments missing the December migration."""
from pathlib import Path

from psycopg import Connection


_MIGRATION = Path(__file__).resolve().parents[1] / 'supabase/migrations/20261208000000_create_watchlist.sql'


def ensure_watchlist(conn: Connection) -> bool:
    """Run the checked-in migration atomically, even on an autocommit connection."""
    with conn.transaction():
        # Serialize concurrent starts before checking for the table. The migration
        # creates policies, which would otherwise fail on a second execution.
        conn.execute("SET LOCAL lock_timeout = '10s'")
        conn.execute("SELECT pg_advisory_xact_lock(hashtext('bourse.public.watchlist'))")
        if conn.execute("SELECT to_regclass('public.watchlist') IS NOT NULL").fetchone()[0]:
            return False

        conn.execute("SET LOCAL search_path TO public")
        conn.execute(_MIGRATION.read_text(encoding='utf-8'), prepare=False)
        conn.execute('GRANT SELECT, INSERT, UPDATE, DELETE ON public.watchlist TO service_role')
        # Verify the protection and backend grants before committing any DDL.
        verified = conn.execute("""
            SELECT relrowsecurity
                AND (SELECT count(*) FROM pg_policy WHERE polrelid = c.oid) = 4
                AND has_table_privilege('service_role', c.oid, 'SELECT')
                AND has_table_privilege('service_role', c.oid, 'INSERT')
                AND has_table_privilege('service_role', c.oid, 'UPDATE')
                AND has_table_privilege('service_role', c.oid, 'DELETE')
            FROM pg_class c WHERE c.oid = 'public.watchlist'::regclass
        """).fetchone()
        if not verified or not verified[0]:
            raise RuntimeError('Watchlist migration failed policy or privilege verification')
        conn.execute("NOTIFY pgrst, 'reload schema'")
    return True
