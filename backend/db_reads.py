"""Recovery for interrupted Supabase SELECTs on reused HTTP connections."""
import logging

import httpx

log = logging.getLogger(__name__)


def execute_select(query):
    # PostgREST retries certain HTTP statuses, but a stale connection can
    # close before any response arrives. Reuse the same user-scoped filters.
    try:
        return query.execute()
    except (httpx.RemoteProtocolError, httpx.ReadError) as exc:
        log.info('Supabase read interrupted (%s), retrying once', type(exc).__name__)
        return query.execute()
