"""CD Ripper package. The version below is the single source; pyproject.toml reads it."""

import sys

if sys.version_info < (3, 12):  # noqa: UP036 - must run before any module that needs 3.12
    raise SystemExit(
        "cd-ripper needs Python 3.12 or newer "
        f"(this is {sys.version_info[0]}.{sys.version_info[1]})."
    )

__version__ = "0.4.0.dev0"
