# Security policy

## Reporting a vulnerability

Please report it privately with the **Report a vulnerability** button on this repository's Security tab (GitHub private vulnerability reporting). Please don't open a public issue for a security problem.

This is a small project looked after by one person. You will get a first response within 14 days, usually much sooner.

Supported versions: the latest release and `main`. v0.2.1, the last release for Python 3.11, gets no fixes, but its pinned dependencies are still audited for known vulnerabilities once a month.

## What it defends against

- **Untrusted tags and file names:** artist, album and title values are cleaned before becoming folder or file names, so they can't create folders outside `organized/` or the output folder.
- **No overwrites:** `organize` never replaces an existing file.
- **No shell:** external programs (`cdparanoia`, `ffmpeg`, `fpcalc`) are started with argument lists and absolute paths, never through a shell.
- **Encrypted lookups:** MusicBrainz and AcoustID requests use HTTPS.
- **Secrets:** the AcoustID key is never printed or logged. It can be supplied through the `ACOUSTID_API_KEY` environment variable; a `--acoustid-key` argument is visible to other users in the process list.

## What it does not defend against

- **Malicious media:** `cdparanoia`, `ffmpeg`, `fpcalc` and `mutagen` parse audio files and tags and are not sandboxed. Only organize files you trust.
- **Untrusted web service data:** titles and artists from MusicBrainz and AcoustID are used as returned (after the cleaning above).
- **A hostile local user** on the same machine.

## Data the tool sends

Disc IDs go to MusicBrainz (`rip`) and to AccurateRip (`verify`, over plain HTTP: the database is only served that way, and only the disc ID is sent), and audio fingerprints go to AcoustID and recording IDs to MusicBrainz (`organize --auto-release`). Nothing else is sent and nothing is stored beyond the files you create.
