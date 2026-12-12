import logging
import time

import requests

logger = logging.getLogger(__name__)

TIMEOUT_SECONDS = 120
MAX_RETRY_WAIT = 30


def post(url, payload, headers=None):
    """POST JSON; on a rate limit wait once for retry-after, then raise on any error."""
    for attempt in range(2):
        response = requests.post(url, json=payload, headers=headers, timeout=TIMEOUT_SECONDS)
        if response.status_code != 429 or attempt:
            break
        wait = min(float(response.headers.get("retry-after", 5)), MAX_RETRY_WAIT)
        logger.warning("rate_limited url=%s wait=%.0fs", url, wait)
        time.sleep(wait)
    if not response.ok:
        raise requests.HTTPError(f"{url} returned {response.status_code}: {response.text[:300]}", response=response)
    return response.json()
