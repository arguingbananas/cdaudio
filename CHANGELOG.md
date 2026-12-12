# Changelog

All notable changes to cd-ripper. Versions follow [semantic versioning](https://semver.org); while the version is 0.x, minor releases may change behaviour.

## [Unreleased]

## [0.4.1] - 2026-12-11

### Added
- CI runs the tests on 32-bit x86 (Debian i386, without numpy), so changes that break 32-bit machines are caught.

### Changed
- `rip` checks for free space before reading the disc: cdparanoia saves the whole disc as WAV before anything is encoded, so `rip` now stops straight away, saying how much space it needs, when the disk can't hold that plus room for encoding and a 64 MB margin. Before, the rip failed on the last track, minutes in. A stopped rip leaves no empty album folder behind.

### Fixed
- When cdparanoia or ffmpeg fails during `rip` (for example, when the disk fills up), `rip` says which tool failed and shows its last messages, instead of a Python traceback that hid them. Other errors during `rip`, such as an output folder it can't write to, are also reported in one line.
- `rip` no longer hangs before reading when a drive doesn't answer the table-of-contents query; it gives up on the query after 60 seconds and rips without percentages.
- `rip --help` no longer says `--verify` needs the `verify` extra; since 0.4.0 the extra only makes it faster.

## [0.4.0] - 2026-12-10

### Added
- Releases are built by a GitHub Actions workflow when a version tag is pushed: a wheel, a source archive and a `SHA256SUMS` file, with a signed build-provenance attestation, attached to a draft release. Published releases are immutable. The README explains how to check a download.

### Changed
- `verify` no longer needs numpy: without it, checksums are computed in pure Python (identical results, several times slower), so verifying works where numpy can't be installed, such as 32-bit x86. The `verify` extra still installs numpy for speed.
- `verify` (and `rip --verify`) streams each track instead of loading the whole disc: peak memory on a 64-minute disc fell from 3.3 GB to under 70 MB, so it now fits on machines with little RAM. Results are unchanged.

### Fixed
- `organize` no longer names a file `.flac` (a hidden file) when a track title is made only of characters that can't appear in file names; it keeps the original name instead. Control characters are also dropped from titles.
- `organize` no longer makes a hidden file from a title that starts with a dot (such as `.hack`) when the file has no track number; the leading dots are dropped.

## [0.3.0] - 2026-12-04

### Added
- `rip` picks each drive's read offset automatically (`--read-offset auto`, now the default) from offsets stored with the new `cdripper drive-offset --set N`, kept per drive model in `~/.config/cd-ripper/drives.toml`. (#24)
- `rip --verify` checks the rip against AccurateRip straight after ripping (FLAC or WAV), and exits 0 only if every track is verified. (#25)
- `rip` shows its own per-track progress instead of cdparanoia's output: a live percentage per track on a terminal, then a summary line with the track's length, read time, and any corrections or read problems cdparanoia reported (problem tracks are marked `!`). In logs and pipes only the summary lines are printed. (#26)

### Changed
- Requires Python 3.12 or newer. Python 3.11 users: install [0.2.0], the last release that supports it. (#22)

## [0.2.0] - 2026-12-04

**The last release that runs on Python 3.11.** Later releases need Python 3.12 or newer. If you're on Debian 12, a 32-bit PC or anything else stuck on Python 3.11, install this release:

```bash
python -m pip install "cd-ripper[musicbrainz] @ git+https://github.com/arguingbananas/cdaudio@v0.2.0"
```

### Added
- `rip` identifies the disc on MusicBrainz by its disc ID and tags every track (title, artist, album artist, album, year, track and disc number), naming files `NN - Title` (`D-NN - Title` for multi-disc sets) in `Artist/Album/`. When several editions match it asks which one, or takes `--release-id`. (#8)
- `rip --read-offset N` corrects for the drive's read offset, so rips can match AccurateRip. (#19)
- `rip --mp3-quality 0-9` for variable-bitrate MP3 (default 2, about 190 kbps). (#11)
- `cdripper verify` checks a rip against the AccurateRip database, including other pressings of the same CD. Needs the new `verify` extra (numpy). (#20)
- `cdripper sync` copies new and changed music to a player such as an iPod running Rockbox. It only adds and updates, never deletes. (#18)
- `organize` reads WAV tags, searches subfolders and keeps disc numbers. (#10)
- The AcoustID key can come from the `ACOUSTID_API_KEY` environment variable. (#13)

### Changed
- `organize` reports every move and skip, ends with a summary, and exits with code 1 if anything was skipped. (#9)
- Each rip uses its own temporary folder, so two drives can rip into the same library at once; ffmpeg output is quiet. (#19)
- Runtime dependencies are pinned in `requirements.txt`, and the dev tools in the `dev` extra. (#13)

### Fixed
- Tags can no longer create folders outside the target, or folders other systems can't handle (e.g. `AC/DC`, `..`, `:`). (#7)
- `organize` never overwrites an existing file. (#9)
- `organize --auto-release` tags MP3s (it silently failed before), and only applies the matched album to tracks on that album. (#9)
- `rip` no longer saves the gap before track 1 as an extra "track 0", which also miscounted the tracks. (#17)

### Security
- AcoustID lookups use HTTPS; the library default sent the API key in plain HTTP. (#13)
- File names starting with `-` can't be mistaken for options by ffmpeg or fpcalc. (#13)

## [0.1.0] - 2026-06-05

First version: `rip` (cdparanoia, with optional FLAC or MP3 via ffmpeg) and `organize` (by tags, or with AcoustID and MusicBrainz via `--auto-release`).

[Unreleased]: https://github.com/arguingbananas/cdaudio/compare/v0.4.1...HEAD
[0.4.1]: https://github.com/arguingbananas/cdaudio/releases/tag/v0.4.1
[0.4.0]: https://github.com/arguingbananas/cdaudio/releases/tag/v0.4.0
[0.3.0]: https://github.com/arguingbananas/cdaudio/releases/tag/v0.3.0
[0.2.0]: https://github.com/arguingbananas/cdaudio/releases/tag/v0.2.0
[0.1.0]: https://github.com/arguingbananas/cdaudio/commit/aac1f27
