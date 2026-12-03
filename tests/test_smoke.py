"""Smoke test: proves the packages import and pytest is wired up."""

import arth
import ingestion


def test_packages_import() -> None:
    assert arth.__version__ == "0.1.0"
    assert ingestion.__doc__
