# CLAUDE.md

## Project
cd-ripper (`cdripper`) is a Python CLI that rips audio CDs to tagged FLAC, MP3 or WAV
(looking the disc up on MusicBrainz) and organizes audio files into `Artist/Album/`
folders (optionally matching them with AcoustID fingerprints).

- Code: `src/cd_ripper/` (`cli.py` commands, `ripper.py` rip, `organizer.py` organize,
  `metadata.py` MusicBrainz disc lookup, `tags.py` tag read/write, `paths.py` safe names,
  `sync.py` add-only copy to a player, `accuraterip.py` AccurateRip disc IDs and checksums,
  `drives.py` drive identification and per-drive read offsets)
- Tests: `tests/`, with saved MusicBrainz responses in `tests/fixtures/`

## Environment
- Python 3.12+ (3.12 is end of life 2028-10-31; raise the minimum then, in README,
  `pyproject.toml`, the guard in `src/cd_ripper/__init__.py`, ruff `target-version`
  the CI matrix and the main ruleset's required checks together; tag a last release first,
  as v0.2.0 was for 3.11)
- System tools: `cdparanoia`, `ffmpeg`, `libdiscid`, `fpcalc` (Chromaprint)
- Runtime pins: `requirements.txt` (pip constraints); dev tools pinned in the `dev` extra

## Commands
    python -m pip install -c requirements.txt -e ".[musicbrainz,dev,verify]"
    pytest                     # full suite, about a second; test_cli_help is the smoke test
    ruff check .
    ruff format --check .      # ruff format . to fix
    pip-audit -r requirements.txt
    actionlint                 # workflow lint; CI pins the version in ci.yml
    cdripper --help

## Rules
- Never put secrets, API keys or personal data in code, logs, tests, commits or PRs.
  Commits use the author's GitHub no-reply address.
- Don't put chat or session URLs, machine names or local paths in commits, PRs or files.
- Tests must never call MusicBrainz, AcoustID, AccurateRip or any other live service: use the
  fixtures or fakes. Ask before contacting a live service during development.
- AcoustID is free for non-commercial use only (about 3 requests/second); MusicBrainz is
  rate-limited to 1 request/second by musicbrainzngs and needs the user agent set.
- Never overwrite existing files in organize; never build paths from tags without
  `safe_path_component`. `sync` never deletes anything on the destination.
- Work on a branch and open a PR into `main` (protected, linear history, squash merge).
  Commits written with AI assistance carry a `Co-Authored-By:` trailer.
- See CONTRIBUTING.md for workflow and SECURITY.md for the threat model.

## Required files
README.md, LICENSE, SECURITY.md, CONTRIBUTING.md, CLAUDE.md, pyproject.toml,
requirements.txt, CHANGELOG.md, .github/workflows/, .github/dependabot.yml

## Optional (not present)
CODE_OF_CONDUCT, issue/PR templates, coverage reporting.

## Definition of done
- `pytest` passes (and from a fresh clone if the build or docs changed)
- `ruff check .` and `ruff format --check .` are clean
- No new high-severity `pip-audit` findings
- README updated if behaviour changed
