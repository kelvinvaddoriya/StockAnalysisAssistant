from unittest.mock import MagicMock

import pytest

from watchlist_schema import ensure_watchlist


def test_existing_watchlist_is_untouched():
    conn = MagicMock()
    conn.execute.return_value.fetchone.return_value = (True,)
    assert ensure_watchlist(conn) is False
    queries = [call.args[0] for call in conn.execute.call_args_list]
    assert all(sql.startswith(('SELECT', 'SET LOCAL')) for sql in queries)


def test_new_watchlist_installs_policies_before_schema_reload():
    conn = MagicMock()
    conn.execute.return_value.fetchone.side_effect = [(False,), (True,)]
    assert ensure_watchlist(conn) is True
    queries = [call.args[0] for call in conn.execute.call_args_list]
    migration = next(sql for sql in queries if 'CREATE TABLE' in sql)
    assert 'ENABLE ROW LEVEL SECURITY' in migration
    assert migration.count('CREATE POLICY') == 4
    assert queries[-1] == "NOTIFY pgrst, 'reload schema'"
    conn.transaction.return_value.__exit__.assert_called_once_with(None, None, None)


def test_failed_verification_aborts_transaction():
    conn = MagicMock()
    conn.execute.return_value.fetchone.side_effect = [(False,), (False,)]
    conn.transaction.return_value.__exit__.return_value = False
    with pytest.raises(RuntimeError, match='privilege verification'):
        ensure_watchlist(conn)
    assert conn.transaction.return_value.__exit__.call_args.args[0] is RuntimeError
    assert not any('NOTIFY' in call.args[0] for call in conn.execute.call_args_list)
