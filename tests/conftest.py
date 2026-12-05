"""Shared test setup.

Tests must never reach real hardware: a real cdparanoia would read whatever CD is in the
drive. Every test therefore gets a `_query_toc` that returns nothing and a
`_run_cdparanoia` that goes through
`ripper.subprocess.run`, which the ripping tests replace with their own fakes. A test
that doesn't install a fake fails immediately instead of touching a drive.
"""

import subprocess

import pytest

from cd_ripper import ripper

REAL_RUN_CDPARANOIA = ripper._run_cdparanoia
REAL_QUERY_TOC = ripper._query_toc
# Captured before any test patches it, so a still-real `run` can be recognised.
REAL_SUBPROCESS_RUN = subprocess.run


@pytest.fixture(autouse=True)
def _no_real_cdparanoia(monkeypatch):
    def through_fake_run(cmd, cwd, on_line):
        if subprocess.run is REAL_SUBPROCESS_RUN:
            raise AssertionError(f"test tried to run the real {cmd[0]}; install a fake first")
        ripper.subprocess.run(cmd, check=True, cwd=cwd)

    monkeypatch.setattr(ripper, "_run_cdparanoia", through_fake_run)
    # Reading the disc's table of contents would also touch the drive.
    monkeypatch.setattr(ripper, "_query_toc", lambda device: {})
