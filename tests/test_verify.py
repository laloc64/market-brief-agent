"""Specification of verify_figures. These tests fail until the owner implements it."""

import json

import pytest
from conftest import NOW

from market_brief.db import ReadOnlyStore
from market_brief.tools import Toolbox
from market_brief.verify import VerificationResult, verify_figures

SNAPSHOT = json.dumps(
    {
        "snapshots": [
            {
                "base": "BTC",
                "exchange": "binanceusdm",
                "fetched_at": "2026-12-10T21:00:00+00:00",
                "funding_rate": "0.0001",
                "interval_hours": "8",
                "apr_pct": "10.95",
                "mark_price": "64000.0",
                "open_interest_usd": "5120000000",
            },
            {
                "base": "SOL",
                "exchange": "okx",
                "fetched_at": "2026-12-10T21:00:00+00:00",
                "funding_rate": "-0.00002",
                "interval_hours": "8",
                "apr_pct": "-2.19",
                "mark_price": None,
                "open_interest_usd": None,
            },
        ],
        "missing_pairs": [],
    }
)
HEALTH = json.dumps(
    {
        "total_rows": "36",
        "last_reading": "2026-12-10T21:00:00+00:00",
        "hours_since_last_reading": "1.50",
        "hash_chain_intact": True,
        "first_broken_row": None,
    }
)
TOOL_RESULTS = [SNAPSHOT, HEALTH]


@pytest.mark.parametrize(
    "report",
    [
        "BTC funding is 10.95% a year.",
        "BTC funding is 10.95 % a year.",
        "BTC funding is +10.95% a year.",
        "**10.95%**",
        "(10.95%)",
        "| BTC | 10.95% |",
        "- 10.95% on binanceusdm",
        "SOL funding is -2.19% a year.",
        "SOL funding is \u22122.19% a year.",
        "The rate is 0.0001 per period.",
        "Open interest is $5,120,000,000.",
        "Open interest is $5120000000",
        "The mark price is $64,000",
        "The mark price is $64,000.00",
        "The last reading is 1.5 hours old.",
        "The last reading is 1.50 hours old.",
    ],
)
def test_a_figure_returned_by_a_tool_is_verified(report):
    assert verify_figures(report, TOOL_RESULTS) == VerificationResult(1, 1, ())


@pytest.mark.parametrize(
    ("report", "figure"),
    [
        pytest.param("Funding is 12.34% a year.", "12.34%", id="invented percentage"),
        pytest.param("Funding is 12% a year.", "12%", id="invented whole percentage"),
        pytest.param("Open interest is $4,999,999,999.", "$4,999,999,999", id="invented amount"),
        pytest.param("The rate is 0.0002 per period.", "0.0002", id="invented decimal"),
        pytest.param("Funding is 10.9% a year.", "10.9%", id="rounded"),
        pytest.param("Funding is 11% a year.", "11%", id="rounded to a whole number"),
        pytest.param("Funding is 0.95% a year.", "0.95%", id="only part of a real number"),
        pytest.param("Funding is -10.95% a year.", "-10.95%", id="sign added"),
        pytest.param("SOL funding is 2.19% a year.", "2.19%", id="sign lost"),
        pytest.param("Funding is 21% a year.", "21%", id="digits of a timestamp"),
        pytest.param("Open interest is $5.12B.", "$5.12B", id="abbreviated amount"),
        pytest.param("Open interest is $10.95B.", "$10.95B", id="abbreviation of another figure"),
    ],
)
def test_a_figure_no_tool_returned_is_not_verified(report, figure):
    assert verify_figures(report, TOOL_RESULTS) == VerificationResult(0, 1, (figure,))


@pytest.mark.parametrize(
    "report",
    [
        "",
        "No figures here.",
        "# Funding brief for 2026-12-24",
        "Last reading: 2026-12-10T21:00:00+00:00 (21:00 UTC).",
        "4 exchanges, 99 readings in the last 24 hours.",
        "1. BTC\n2. ETH\n",
        "The window covers 24. Rates are paid every 8, 4 or 1 hours.",
    ],
)
def test_other_numbers_are_not_figures(report):
    assert verify_figures(report, TOOL_RESULTS) == VerificationResult(0, 0, ())


@pytest.mark.parametrize("word", ["thousand", "million", "billion", "trillion"])
def test_an_amount_abbreviated_with_a_word_is_never_verified(word):
    """10.95 is in the tool results, but "$10.95 billion" is another amount, like "$10.95B"."""
    result = verify_figures(f"Open interest is $10.95 {word}.", TOOL_RESULTS)
    assert result == VerificationResult(0, 1, (f"$10.95 {word}",))


@pytest.mark.parametrize(
    ("report", "returned"),
    [
        ("Funding is 12 percent a year.", "12.00"),
        ("The mark price is $ 500 today.", "500.0"),
        ("The balance is $-5,000 today.", "-5000"),
    ],
)
def test_other_ways_to_write_a_figure_are_compared_by_value(report, returned):
    results = [json.dumps({"value": returned})]
    assert verify_figures(report, results) == VerificationResult(1, 1, ())


@pytest.mark.parametrize(
    ("report", "returned", "figure"),
    [
        ("Funding is 12 percent a year.", "12.5", "12 percent"),
        ("The mark price is $ 500 today.", "5000", "$ 500"),
        ("The balance is $-5,000 today.", "5000", "$-5,000"),
    ],
)
def test_other_ways_to_write_a_figure_are_reported_without_a_match(report, returned, figure):
    results = [json.dumps({"value": returned})]
    assert verify_figures(report, results) == VerificationResult(0, 1, (figure,))


def test_one_invented_figure_among_real_ones_is_reported():
    report = "BTC pays 10.95%, SOL pays -2.19% and ETH pays 7.77%; the price is $64,000."
    assert verify_figures(report, TOOL_RESULTS) == VerificationResult(3, 4, ("7.77%",))


def test_unverified_figures_keep_the_order_of_the_report():
    report = "First 99.99%, then $1,234, then 10.95% and finally -0.5."
    result = verify_figures(report, TOOL_RESULTS)
    assert result == VerificationResult(1, 4, ("99.99%", "$1,234", "-0.5"))


def test_every_occurrence_counts():
    report = "10.95% today, still 10.95%. Not 3.33%, never 3.33%."
    assert verify_figures(report, TOOL_RESULTS) == VerificationResult(2, 4, ("3.33%", "3.33%"))


def test_nothing_is_verified_without_tool_results():
    assert verify_figures("BTC pays 10.95%.", []) == VerificationResult(0, 1, ("10.95%",))


def test_figures_from_the_real_tools(db_path):
    with ReadOnlyStore(db_path) as store:
        toolbox = Toolbox(store, NOW)
        results = [
            toolbox.run("get_latest_snapshot", {}).content,
            toolbox.run("get_top_opportunities", {"top_n": 3}).content,
        ]
    report = (
        "| Asset | Exchange | APR | Open interest |\n"
        "|---|---|---|---|\n"
        "| BTC | binanceusdm | 10.95% | $5,120,000,000 |\n"
        "| SOL | binanceusdm | -2.19% | $855,000,000 |\n\n"
        "The best carry nets 9.49% after 3.65% in costs. Funding could reach 50%.\n"
    )
    assert verify_figures(report, results) == VerificationResult(6, 7, ("50%",))
