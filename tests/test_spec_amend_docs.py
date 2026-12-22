"""The CLI page names ``spec amend``: the verb in the spec heading and its usage line.

A repository-level test, because a file inside the package may not name a repository
path; the contract short form is checked in the package test."""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CLI_PAGE = ROOT / "docs" / "cli.md"


def test_the_cli_page_names_spec_amend() -> None:
    cli = CLI_PAGE.read_text(encoding="utf-8")
    assert "**`spec set|amend|show|diff ITEM ...`**" in cli
    assert "`amend ITEM --expect-revision ID [flags]`" in cli
