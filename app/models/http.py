import logging
import time

import requests

logger = logging.getLogger(__name__)

TIMEOUT_SECONDS = 120
MAX_RETRY_WAIT = 30  # a limit that resets later than this (a daily quota) is not worth waiting for


def post(url, payload, headers=None):
    """POST JSON; on a short rate limit wait once for retry-after, then raise on any error."""
    response = requests.post(url, json=payload, headers=headers, timeout=TIMEOUT_SECONDS)
    wait = float(response.headers.get("retry-after", 5)) if response.status_code == 429 else 0
    if 0 < wait <= MAX_RETRY_WAIT:
        logger.warning("rate_limited url=%s wait=%.0fs", url, wait)
        time.sleep(wait)
        response = requests.post(url, json=payload, headers=headers, timeout=TIMEOUT_SECONDS)
    if not response.ok:
        raise requests.HTTPError(f"{url} returned {response.status_code}: {response.text[:300]}", response=response)
    return response.json()
