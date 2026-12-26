"""The documentation must match the program."""

import re
import shlex
from pathlib import Path

import pytest

from market_brief.cli import build_parser

ROOT = Path(__file__).parents[1]
SOURCES = "\n".join(
    path.read_text(encoding="utf-8") for path in (ROOT / "src" / "market_brief").glob("*.py")
)
COMMANDS = ("setup", "test", "doctor", "run", "schedule", "tools")
GUIDES = ("docs/USAGE.md", "docs/USAGE.es.md")


def read(name):
    return (ROOT / name).read_text(encoding="utf-8")


def help_text(capsys, *command):
    with pytest.raises(SystemExit) as finished:
        build_parser().parse_args([*command, "--help"])
    assert finished.value.code == 0
    return capsys.readouterr().out


def examples(text):
    """The market-brief commands in the code blocks of a document."""
    blocks = re.findall(r"```(?:bash|cron)\n(.*?)```", text, re.S)
    lines = "\n".join(blocks).splitlines()
    found = [line[line.index("market-brief ") :] for line in lines if "market-brief " in line]
    return [shlex.split(line, comments=True)[1:] for line in found]


@pytest.mark.parametrize("name", ["README.md", *GUIDES])
def test_every_documented_command_exists(name):
    commands = examples(read(name))
    assert commands
    for command in commands:
        build_parser().parse_args(command)


@pytest.mark.parametrize("command", COMMANDS)
def test_every_command_has_help_with_working_examples(capsys, command):
    text = help_text(capsys, command)
    lines = text.split("examples:\n")[1].splitlines()
    assert lines
    for line in lines:
        # Two or more spaces separate the command from its explanation.
        program, *arguments = re.split(r"\s{2,}", line.strip())[0].split()
        assert program == "market-brief"
        assert build_parser().parse_args(arguments).command == command


def test_the_main_help_lists_every_command(capsys):
    text = help_text(capsys)
    assert all(re.search(rf"^    {command} ", text, re.M) for command in COMMANDS)


def test_both_guides_have_the_same_structure():
    english, spanish = (read(name) for name in GUIDES)
    assert examples(english) == examples(spanish)
    for pattern in (r"^#+ ", r"^\|", r"^```", r"^- "):
        assert len(re.findall(pattern, english, re.M)) == len(re.findall(pattern, spanish, re.M))


@pytest.mark.parametrize("name", GUIDES)
def test_the_index_links_to_real_sections(name):
    text = read(name)
    titles = re.findall(r"^## (.+)$", text, re.M)
    anchors = [title.lower().replace(" ", "-") for title in titles]
    assert re.findall(r"^\d\. \[.+\]\(#(.+)\)$", text, re.M) == anchors


@pytest.mark.parametrize("name", GUIDES)
def test_the_quoted_messages_are_real(name):
    table = read(name).split("| --- | --- |")[-1]
    symptoms = [row.split("|")[1] for row in table.splitlines() if row.startswith("|")]
    quotes = [quote for symptom in symptoms for quote in re.findall(r"`([^`]+)`", symptom)]
    # Adjacent string literals are one text for Python, so join them before searching.
    code = re.sub(r'"\s*\n\s*f?"', "", SOURCES)
    checked = 0
    for quote in quotes:
        for part in re.split(r"…|: ", quote):
            if part.strip() and part not in ("setup", "config.toml is not valid TOML"):
                assert part.strip() in code, part
                checked += 1
    assert checked > 10
