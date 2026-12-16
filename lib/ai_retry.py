"""Shared retry for Gemini generate_content calls.

Vertex AI returns 429 RESOURCE_EXHAUSTED when shared capacity for a model is
busy, not only when a hard quota is hit. Those clear in tens of seconds, so
the wait has to be longer than the old 1-2-4-8-16 s ladder (31 s total).
Here: 2, 4, 8, 16, 32, 60, 60, 60 s (+ up to 25% jitter), about 4.5 minutes
in the worst case. 500/503/504 are retried the same way.

Spend-guard errors (AIGuardError) are BaseException, so they pass straight
through and are never retried.
"""
import logging
import random
import time

logger = logging.getLogger(__name__)

_RETRYABLE_MARKERS = (
    "429", "RESOURCE_EXHAUSTED",
    "500", "INTERNAL",
    "503", "UNAVAILABLE", "overloaded",
    "504", "DEADLINE_EXCEEDED",
)
MAX_RETRIES = 8
MAX_WAIT_S = 60.0


def is_retryable(exc: Exception) -> bool:
    msg = str(exc)
    return any(marker in msg for marker in _RETRYABLE_MARKERS)


def backoff_seconds(attempt: int) -> float:
    base = min(MAX_WAIT_S, 2.0 ** (attempt + 1))
    return base + random.uniform(0, base * 0.25)


def generate_with_retry(client, model: str, contents, config=None,
                        max_retries: int = MAX_RETRIES, sleep=time.sleep):
    """client.models.generate_content with backoff on transient errors."""
    for attempt in range(max_retries + 1):
        try:
            return client.models.generate_content(
                model=model, contents=contents, config=config
            )
        except Exception as exc:
            if attempt < max_retries and is_retryable(exc):
                wait = backoff_seconds(attempt)
                logger.warning(
                    "%s transient error (attempt %d/%d): %s — retrying in %.0fs",
                    model, attempt + 1, max_retries + 1, str(exc)[:120], wait,
                )
                sleep(wait)
                continue
            raise
