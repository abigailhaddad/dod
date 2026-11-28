"""Retry Hugging Face Hub calls that fail on rate limits, server errors or dropped
connections. Anything else (401, 404, a bad request) is raised at once, and the last
try's error is always raised, so a run that can't publish still fails loudly."""

import time

_RETRY_STATUS = {429, 500, 502, 503, 504}


def _retryable(exc):
    status = getattr(getattr(exc, "response", None), "status_code", None)
    if status is not None:
        return status in _RETRY_STATUS
    name = type(exc).__name__
    return isinstance(exc, (ConnectionError, TimeoutError)) or any(
        k in name for k in ("Connect", "Timeout", "Protocol"))


def hf_retry(fn, *args, tries=4, base_delay=10, **kwargs):
    """fn(*args, **kwargs), retried with exponential backoff (10s, 20s, 40s)."""
    for attempt in range(tries):
        try:
            return fn(*args, **kwargs)
        except Exception as exc:
            if attempt == tries - 1 or not _retryable(exc):
                raise
            delay = base_delay * 2 ** attempt
            print(f"HF call failed ({type(exc).__name__}: {exc}); "
                  f"retry {attempt + 1}/{tries - 1} in {delay}s", flush=True)
            time.sleep(delay)
