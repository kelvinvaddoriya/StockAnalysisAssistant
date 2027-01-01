"""Install the private schema through Bourse's existing owner connection."""
import os
from pathlib import Path

MIGRATION = Path(__file__).resolve().parents[2] / 'supabase/migrations/20261230155831_tender_buybacks.sql'


def install(conn):
    with conn.transaction():
        conn.execute("SET LOCAL lock_timeout = '10s'")
        conn.execute("SELECT pg_advisory_xact_lock(hashtext('bourse.tender.install'))")
        if not conn.execute("SELECT to_regclass('tender.universe')").fetchone()[0]:
            conn.execute(MIGRATION.read_text(), prepare=False)
        if not conn.execute("""SELECT 1 FROM information_schema.columns
                WHERE table_schema='tender' AND table_name='offers' AND column_name='opens_on'""").fetchone():
            conn.execute(MIGRATION.with_name('20270101163706_tender_opening_date.sql').read_text())
        if not conn.execute("SELECT to_regclass('tender.market_quotes')").fetchone()[0]:
            conn.execute(MIGRATION.with_name('20270101165807_tender_market_quotes.sql').read_text(), prepare=False)
        secure = conn.execute("""SELECT count(*) FROM pg_tables
            WHERE schemaname='tender' AND rowsecurity""").fetchone()[0]
        if secure < 12:
            raise RuntimeError('Incomplete tender migration')
        email = os.getenv('BUYBACK_ADMIN_EMAIL')
        if email:
            # One-time binding by verified email. Re-registering an address cannot inherit access.
            conn.execute("""INSERT INTO tender.administrator(user_id)
                SELECT id FROM auth.users WHERE lower(email)=lower(%s) AND email_confirmed_at IS NOT NULL
                AND deleted_at IS NULL AND is_anonymous IS FALSE ON CONFLICT DO NOTHING""", (email,))
            bound = conn.execute('SELECT user_id FROM tender.administrator').fetchone()
            if bound:
                ids = os.environ.get('BUYBACK_ADMIN_IDS', '')
                os.environ['BUYBACK_ADMIN_IDS'] = ','.join(filter(None, [ids, str(bound[0])]))
        return bool(os.getenv('BUYBACK_ADMIN_IDS'))
