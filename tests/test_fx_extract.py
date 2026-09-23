"""Phase 3 checks on the Frankfurter client. The API is mocked throughout."""

from __future__ import annotations

import json
from datetime import date, timedelta

import httpx
import pytest

from ingestion.extract.fx import (
    FrankfurterClient,
    FxExtractError,
    _year_chunks,
)

BASE_URL = "https://fx.test/v1"
QUOTES = ["CAD", "EUR", "GBP", "MXN"]

PAYLOAD = {
    "amount": 1.0,
    "base": "USD",
    "start_date": "2022-12-30",
    "end_date": "2023-01-04",
    "rates": {
        # Deliberately outside the requested range: the API answers a range
        # starting on a non-business day from the preceding business day.
        "2022-12-30": {"CAD": 1.3538, "EUR": 0.93756, "GBP": 0.83155, "MXN": 19.5537},
        "2023-01-02": {"CAD": 1.3579, "EUR": 0.93607, "GBP": 0.82964, "MXN": 19.5001},
        "2023-01-03": {"CAD": 1.3669, "EUR": 0.94832, "GBP": 0.83497, "MXN": 19.467},
        "2023-01-04": {"CAD": 1.3551, "EUR": 0.94349, "GBP": 0.83098, "MXN": 19.2933},
    },
}


def make_client(handler, **kwargs) -> FrankfurterClient:
    transport = httpx.MockTransport(handler)
    http_client = httpx.Client(transport=transport, base_url=BASE_URL)
    return FrankfurterClient(
        BASE_URL,
        "USD",
        QUOTES,
        client=http_client,
        backoff_seconds=0.0,
        sleep=lambda _: None,
        **kwargs,
    )


def ok_handler(request: httpx.Request) -> httpx.Response:
    return httpx.Response(200, json=PAYLOAD)


# --- parsing ----------------------------------------------------------------


def test_rates_are_parsed_into_one_row_per_currency_per_day() -> None:
    with make_client(ok_handler) as client:
        rates = client.fetch_range(date(2023, 1, 1), date(2023, 1, 4))
    # Three in-range days x four currencies.
    assert len(rates) == 12
    assert {r.quote_currency for r in rates} == set(QUOTES)
    assert all(r.base_currency == "USD" for r in rates)


def test_dates_outside_the_requested_range_are_dropped() -> None:
    with make_client(ok_handler) as client:
        rates = client.fetch_range(date(2023, 1, 1), date(2023, 1, 4))
    assert min(r.rate_date for r in rates) == date(2023, 1, 2)
    assert date(2022, 12, 30) not in {r.rate_date for r in rates}


def test_results_are_sorted_by_date_then_currency() -> None:
    with make_client(ok_handler) as client:
        rates = client.fetch_range(date(2023, 1, 1), date(2023, 1, 4))
    assert rates == sorted(rates, key=lambda r: (r.rate_date, r.quote_currency))


def test_as_row_is_all_text_for_the_raw_layer() -> None:
    with make_client(ok_handler) as client:
        rate = client.fetch_range(date(2023, 1, 1), date(2023, 1, 4))[0]
    row = rate.as_row()
    assert all(isinstance(value, str) for value in row)
    assert float(row[3]) == rate.rate


def test_request_uses_from_and_to_parameters() -> None:
    seen: list[httpx.URL] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url)
        return httpx.Response(200, json=PAYLOAD)

    with make_client(handler) as client:
        client.fetch_range(date(2023, 1, 1), date(2023, 1, 4))

    assert seen[0].params["from"] == "USD"
    assert set(seen[0].params["to"].split(",")) == set(QUOTES)
    assert "2023-01-01..2023-01-04" in str(seen[0])


def test_base_currency_is_never_requested_as_a_quote() -> None:
    client = FrankfurterClient(BASE_URL, "USD", ["USD", "EUR"])
    try:
        assert client.quote_currencies == ["EUR"]
    finally:
        client.close()


def test_no_quote_currencies_means_no_request() -> None:
    def handler(request: httpx.Request) -> httpx.Response:  # pragma: no cover
        raise AssertionError("should not have been called")

    with make_client(handler) as client:
        client.quote_currencies = []
        assert client.fetch_range(date(2023, 1, 1), date(2023, 1, 4)) == []


def test_malformed_payload_is_rejected() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=json.dumps({"unexpected": True}))

    with make_client(handler) as client, pytest.raises(FxExtractError, match="payload shape"):
        client.fetch_range(date(2023, 1, 1), date(2023, 1, 4))


# --- chunking ---------------------------------------------------------------


def test_long_ranges_are_split_at_year_boundaries() -> None:
    chunks = list(_year_chunks(date(2023, 3, 1), date(2026, 8, 31)))
    assert chunks == [
        (date(2023, 3, 1), date(2023, 12, 31)),
        (date(2024, 1, 1), date(2024, 12, 31)),
        (date(2025, 1, 1), date(2025, 12, 31)),
        (date(2026, 1, 1), date(2026, 8, 31)),
    ]


def test_one_request_is_issued_per_year() -> None:
    calls: list[httpx.URL] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url)
        return httpx.Response(200, json={"base": "USD", "rates": {}})

    with make_client(handler) as client:
        client.fetch_range(date(2023, 1, 1), date(2026, 8, 31))
    assert len(calls) == 4


def test_end_before_start_is_rejected() -> None:
    with make_client(ok_handler) as client, pytest.raises(ValueError, match="before start"):
        client.fetch_range(date(2024, 1, 1), date(2023, 1, 1))


# --- retries and backoff ----------------------------------------------------


@pytest.mark.parametrize("status", [429, 500, 502, 503, 504])
def test_retryable_statuses_are_retried_then_succeed(status: int) -> None:
    attempts = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        attempts["n"] += 1
        if attempts["n"] == 1:
            return httpx.Response(status)
        return httpx.Response(200, json=PAYLOAD)

    with make_client(handler) as client:
        rates = client.fetch_range(date(2023, 1, 1), date(2023, 1, 4))
    assert attempts["n"] == 2
    assert rates


def test_transport_errors_are_retried() -> None:
    attempts = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        attempts["n"] += 1
        if attempts["n"] < 3:
            raise httpx.ConnectError("boom", request=request)
        return httpx.Response(200, json=PAYLOAD)

    with make_client(handler) as client:
        assert client.fetch_range(date(2023, 1, 1), date(2023, 1, 4))
    assert attempts["n"] == 3


def test_client_errors_are_not_retried() -> None:
    attempts = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        attempts["n"] += 1
        return httpx.Response(404)

    with make_client(handler) as client, pytest.raises(FxExtractError, match="404"):
        client.fetch_range(date(2023, 1, 1), date(2023, 1, 4))
    assert attempts["n"] == 1, "a 404 is a bad request, not a transient failure"


def test_exhausted_retries_raise_with_the_attempt_count() -> None:
    attempts = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        attempts["n"] += 1
        return httpx.Response(503)

    with (
        make_client(handler, max_attempts=3) as client,
        pytest.raises(FxExtractError, match="after 3 attempts"),
    ):
        client.fetch_range(date(2023, 1, 1), date(2023, 1, 4))
    assert attempts["n"] == 3


def test_backoff_grows_exponentially_between_attempts() -> None:
    delays: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503)

    transport = httpx.MockTransport(handler)
    client = FrankfurterClient(
        BASE_URL,
        "USD",
        QUOTES,
        client=httpx.Client(transport=transport),
        max_attempts=4,
        backoff_seconds=0.5,
        sleep=delays.append,
    )
    with client, pytest.raises(FxExtractError):
        client.fetch_range(date(2023, 1, 1), date(2023, 1, 4))
    # One sleep fewer than attempts: the last failure raises instead of waiting.
    assert delays == [0.5, 1.0, 2.0]


def test_multi_year_ranges_do_not_duplicate_year_boundary_rates() -> None:
    """Each chunk must be filtered to its own bounds.

    The API answers a range opening on a non-business day from the preceding
    business day. That seed row belongs to the previous chunk, so filtering on
    the overall range instead of the chunk's would emit it twice -- once per
    chunk -- duplicating the last business day of every year.
    """

    def handler(request: httpx.Request) -> httpx.Response:
        start_str, end_str = str(request.url).rsplit("/", 1)[1].split("?")[0].split("..")
        start, end = date.fromisoformat(start_str), date.fromisoformat(end_str)
        # Seed row from before the requested range, as the real API does.
        rates = {(start - timedelta(days=2)).isoformat(): {"CAD": 1.30}}
        rates[start.isoformat()] = {"CAD": 1.31}
        rates[end.isoformat()] = {"CAD": 1.32}
        return httpx.Response(200, json={"base": "USD", "rates": rates})

    with make_client(handler) as client:
        client.quote_currencies = ["CAD"]
        rates = client.fetch_range(date(2023, 1, 1), date(2025, 12, 31))

    keys = [(r.rate_date, r.quote_currency) for r in rates]
    assert len(keys) == len(set(keys)), "year-boundary rates were returned twice"
    assert all(date(2023, 1, 1) <= r.rate_date <= date(2025, 12, 31) for r in rates)
