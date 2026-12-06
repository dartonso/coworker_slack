"""Shared HTTP plumbing for every tool client: one error type, a GET helper and a short cache with last-known fallback."""
import time

import httpx

TTL = 20
MAX_OPEN = 6000          # characters of one thing read in full (ticket, page, file)
_cache: dict = {}


class SourceUnavailable(Exception):
    pass


def cached(key, fn, ttl=TTL):
    """Fresh value if possible; on failure return the last known value marked stale."""
    hit = _cache.get(key)
    if hit and time.time() - hit[0] < ttl:
        return hit[1]
    try:
        value = fn()
        _cache[key] = (time.time(), value)
        return value
    except (httpx.HTTPError, SourceUnavailable) as e:
        if hit:
            return {**hit[1], "stale": True, "fetched_at": hit[0]}
        return {"unavailable": True, "error": str(e)[:200]}


def forget(key):
    _cache.pop(key, None)


def get(url, headers, **kw):
    try:
        r = httpx.get(url, headers=headers, timeout=10, **kw)
    except httpx.HTTPError as e:
        raise SourceUnavailable(f"{url}: {e}") from e
    if r.status_code >= 400:
        raise SourceUnavailable(f"{url}: HTTP {r.status_code}")
    return r
