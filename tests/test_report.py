from pathlib import Path

import pytest

from market_brief.report import (
    add_footer,
    no_report_notice,
    save_report,
    split_message,
    title,
    unverified_notice,
    unverified_path,
)
from market_brief.verify import VerificationResult

VERIFIED = VerificationResult(2, 2, ())
UNVERIFIED = VerificationResult(1, 2, ("9.99%",))


@pytest.mark.parametrize(
    ("result", "line"),
    [(VERIFIED, "Verified figures: 2/2"), (UNVERIFIED, "Verified figures: 1/2")],
)
def test_the_footer_is_the_last_line(result, line):
    assert add_footer("# Brief\n\nText.\n\n", result) == f"# Brief\n\nText.\n\n{line}\n"


def test_unverified_path_keeps_the_folder_and_extension():
    assert unverified_path(Path("reports/2026-12-24.md")) == Path(
        "reports/2026-12-24.unverified.md"
    )


def test_a_verified_report_uses_the_normal_name(tmp_path):
    path = tmp_path / "new" / "2026-12-24.md"
    assert save_report("text\n", path, VERIFIED) == path
    assert path.read_text(encoding="utf-8") == "text\n"


def test_an_unverified_report_never_uses_the_normal_name(tmp_path):
    path = tmp_path / "2026-12-24.md"
    path.write_text("earlier verified report", encoding="utf-8")
    saved = save_report("bad", path, UNVERIFIED)
    assert saved == tmp_path / "2026-12-24.unverified.md"
    assert saved.read_text(encoding="utf-8") == "bad"
    assert path.read_text(encoding="utf-8") == "earlier verified report"


def test_a_short_message_is_not_split():
    assert split_message("one\n\ntwo\n", limit=50) == ["one\n\ntwo"]


def test_long_messages_are_split_between_lines():
    lines = [f"line {number:03d}" for number in range(100)]
    messages = split_message("\n".join(lines), limit=50)
    assert len(messages) > 1
    assert all(len(message) <= 50 for message in messages)
    assert "\n".join(messages).splitlines() == lines


def test_a_line_longer_than_the_limit_is_cut_without_losing_text():
    messages = split_message("intro\n" + "x" * 25 + "\nend", limit=10)
    assert messages == ["intro", "x" * 10, "x" * 10, "xxxxx\nend"]


def test_blank_text_gives_no_messages():
    assert split_message("\n\n", limit=50) == []


def test_the_unverified_notice_counts_figures_without_quoting_them():
    notice = unverified_notice(Path("/home/me/reports/2026-12-24.unverified.md"), UNVERIFIED)
    assert notice.startswith("market-brief: 2026-12-24 failed verification\n")
    assert "1 of 2 figures" in notice
    assert "saved as 2026-12-24.unverified.md" in notice
    assert "9.99" not in notice
    assert "/home/me" not in notice


def test_the_no_report_notice_gives_the_reason():
    notice = no_report_notice("2026-12-24", "the database could not be read")
    assert notice.startswith("market-brief: there is no report for 2026-12-24\n")
    assert "Reason: the database could not be read." in notice


@pytest.mark.parametrize("text", ["# Brief: today\n\nText.", "\nBrief: today", "Brief: today\nx"])
def test_the_title_is_the_first_line(text):
    assert title(text) == "Brief: today"
