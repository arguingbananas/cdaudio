import importlib
import sys

import pytest

import cd_ripper


def test_old_python_exits_with_a_clear_message(monkeypatch):
    monkeypatch.setattr(sys, "version_info", (3, 11, 9, "final", 0))

    with pytest.raises(
        SystemExit, match=r"cd-ripper needs Python 3\.12 or newer \(this is 3\.11\)"
    ):
        importlib.reload(cd_ripper)


def test_supported_python_imports_normally():
    importlib.reload(cd_ripper)
    assert cd_ripper.__version__
