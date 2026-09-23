"""Frankfurter FX client (ECB reference rates, no API key).

The API publishes rates for ECB **business days only** — weekends and TARGET
holidays are simply absent, and a range starting on a non-business day is
answered from the preceding business day. Those gaps are preserved here on
purpose: `raw` holds what the API returned, and the staging layer forward-fills
onto a full daily spine.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import date

import httpx

logger = logging.getLogger(__name__)

# Retries cover transport failures, timeouts, 429, and 5xx. A 4xx is a bug in
# the request, so it fails immediately rather than hammering the API.
DEFAULT_MAX_ATTEMPTS = 4
DEFAULT_BACKOFF_SECONDS = 0.5
DEFAULT_TIMEOUT_SECONDS = 20.0
RETRYABLE_STATUS = frozenset({408, 425, 429, 500, 502, 503, 504})


class FxExtractError(RuntimeError):
    """Raised when rates cannot be fetched after exhausting retries."""


@dataclass(frozen=True)
class FxRate:
    """One published rate: 1 unit of ``base_currency`` buys ``rate`` quote units."""

    rate_date: date
    base_currency: str
    quote_currency: str
    rate: float

    def as_row(self) -> tuple[str, str, str, str]:
        """Text tuple for the raw layer, which stores everything as text."""
        return (
            self.rate_date.isoformat(),
            self.base_currency,
            self.quote_currency,
            repr(self.rate),
        )


def _year_chunks(start: date, end: date) -> Iterator[tuple[date, date]]:
    """Split a span at calendar-year boundaries to keep each request small."""
    cursor = start
    while cursor <= end:
        year_end = date(cursor.year, 12, 31)
        chunk_end = min(year_end, end)
        yield cursor, chunk_end
        cursor = date(cursor.year + 1, 1, 1)


class FrankfurterClient:
    """Fetches daily reference rates over a date range."""

    def __init__(
        self,
        base_url: str,
        base_currency: str,
        quote_currencies: list[str],
        *,
        client: httpx.Client | None = None,
        max_attempts: int = DEFAULT_MAX_ATTEMPTS,
        backoff_seconds: float = DEFAULT_BACKOFF_SECONDS,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.base_currency = base_currency.upper()
        self.quote_currencies = [
            c.upper() for c in quote_currencies if c.upper() != base_currency.upper()
        ]
        self.max_attempts = max_attempts
        self.backoff_seconds = backoff_seconds
        self._sleep = sleep
        # follow_redirects matters: api.frankfurter.app permanently redirects to
        # api.frankfurter.dev/v1, and a bare client would return the 301 body.
        self._client = client or httpx.Client(timeout=timeout_seconds, follow_redirects=True)
        self._owns_client = client is None

    def __enter__(self) -> FrankfurterClient:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def fetch_range(self, start: date, end: date) -> list[FxRate]:
        """Every published rate between ``start`` and ``end`` inclusive."""
        if end < start:
            raise ValueError(f"end {end} is before start {start}")
        if not self.quote_currencies:
            return []

        rates: list[FxRate] = []
        for chunk_start, chunk_end in _year_chunks(start, end):
            payload = self._get_with_retries(chunk_start, chunk_end)
            # Filter to the chunk's own bounds, not the overall range. The API
            # seeds a range that opens on a non-business day from the preceding
            # business day, and that seed row belongs to the previous chunk --
            # filtering on the overall range would return it twice.
            rates.extend(self._parse(payload, chunk_start, chunk_end))

        rates.sort(key=lambda r: (r.rate_date, r.quote_currency))
        logger.info(
            "fetched %d fx rates for %s->%s between %s and %s",
            len(rates),
            self.base_currency,
            ",".join(self.quote_currencies),
            start,
            end,
        )
        return rates

    def _get_with_retries(self, start: date, end: date) -> dict:
        url = f"{self.base_url}/{start.isoformat()}..{end.isoformat()}"
        params = {"from": self.base_currency, "to": ",".join(self.quote_currencies)}

        last_error: Exception | None = None
        for attempt in range(1, self.max_attempts + 1):
            try:
                response = self._client.get(url, params=params)
                if response.status_code in RETRYABLE_STATUS:
                    raise httpx.HTTPStatusError(
                        f"retryable status {response.status_code}",
                        request=response.request,
                        response=response,
                    )
                response.raise_for_status()
                return response.json()
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code not in RETRYABLE_STATUS:
                    raise FxExtractError(
                        f"FX request failed with {exc.response.status_code}: {url}"
                    ) from exc
                last_error = exc
            except (httpx.TransportError, httpx.TimeoutException) as exc:
                last_error = exc

            if attempt < self.max_attempts:
                delay = self.backoff_seconds * (2 ** (attempt - 1))
                logger.warning(
                    "fx request attempt %d/%d failed (%s); retrying in %.2fs",
                    attempt,
                    self.max_attempts,
                    last_error,
                    delay,
                )
                self._sleep(delay)

        raise FxExtractError(
            f"FX request failed after {self.max_attempts} attempts: {url}"
        ) from last_error

    def _parse(self, payload: dict, start: date, end: date) -> list[FxRate]:
        base = str(payload.get("base", self.base_currency)).upper()
        raw_rates = payload.get("rates")
        if not isinstance(raw_rates, dict):
            raise FxExtractError(f"unexpected FX payload shape: keys={sorted(payload)}")

        parsed: list[FxRate] = []
        for day, quotes in raw_rates.items():
            rate_date = date.fromisoformat(day)
            # The API answers a range starting on a non-business day from the
            # preceding business day, which can fall outside the span we asked for.
            if not start <= rate_date <= end:
                continue
            for quote_currency, value in quotes.items():
                parsed.append(
                    FxRate(
                        rate_date=rate_date,
                        base_currency=base,
                        quote_currency=str(quote_currency).upper(),
                        rate=float(value),
                    )
                )
        return parsed
