"""Setup that has to happen before any test module imports main."""

import os
import sys

# main reads GITHUB_STEP_SUMMARY when it is imported.
os.environ.setdefault("GITHUB_STEP_SUMMARY", "/tmp/step_summary.txt")

# main.py sits at the repository root, one level above this directory.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest


@pytest.fixture(autouse=True)
def _no_description_check(request, monkeypatch):
    """Leave the PR description out of runs that test something else.

    A pull request run always asks the CLI whether the config turns on a
    description rule (CC502, CC503). Tests of the other checks mock the CLI
    for their own scopes, so that extra call would answer with their mocks;
    a test class that checks the description sets
    ``checks_the_description = True``.
    """
    if getattr(request.cls, "checks_the_description", False):
        return
    from action import cli

    monkeypatch.setattr(cli, "run_description_check", list)


@pytest.fixture(autouse=True)
def _no_size_check(request, monkeypatch):
    """Leave the pull request size out of runs that test something else.

    Like the description, a pull request run asks the CLI whether the config
    sets a size cap (CC504, CC505); a test class that checks the size sets
    ``checks_the_size = True``.
    """
    if getattr(request.cls, "checks_the_size", False):
        return
    from action import cli

    monkeypatch.setattr(cli, "run_size_check", list)
