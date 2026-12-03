# CD Ripper

A Python command-line tool to rip audio CDs and organize tracks into a clean folder layout.

## Features

- Rip an audio CD into WAV, FLAC, or MP3 files.
- Identify the disc on MusicBrainz by its disc ID, then tag and name every track (`01 - Title.flac`) and file it under `Artist/Album/`.
- Organize ripped tracks into artist/album folders using metadata.
- Simple CLI interface with `rip` and `organize` commands.

## Requirements

- Python 3.11+
- `cdparanoia` installed on Linux for ripping audio CDs
- Optional: `ffmpeg` for MP3/FLAC encoding

## System dependencies

On Debian/Ubuntu you can install common system packages with:

```bash
sudo apt update
sudo apt install -y cdparanoia ffmpeg libdiscid0 libchromaprint-tools
```

`libdiscid0` is used to read the disc ID for the MusicBrainz lookup in `rip`. `libchromaprint-tools` provides `fpcalc`, which is required for AcoustID fingerprinting. For macOS, install the tools via Homebrew:

```bash
brew install cdparanoia ffmpeg libdiscid chromaprint
```

Python extras (for optional features):

```bash
python -m pip install -e ".[musicbrainz]"
```

This installs `discid` and `musicbrainzngs` for the disc lookup in `rip`, and `pyacoustid` for `organize --auto-release`. Without them, `rip` still works and says why the lookup was skipped.

`--auto-release` uses AcoustID and MusicBrainz; you must supply an AcoustID API key via `--acoustid-key` to enable automatic release matching.

## Install

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -U pip
python -m pip install -e ".[musicbrainz]"
```

## Usage

Rip a CD to FLAC. The disc is looked up on MusicBrainz first, so tracks are tagged, named and filed as `rips/Artist/Album/01 - Title.flac`:

```bash
cdripper rip --output-dir ./rips --format flac
```

If several editions match the disc (for example different countries or reissues), `rip` lists them and asks which one to use; enter `0` to rip without album info. To choose without the prompt, pass the release ID shown in brackets:

```bash
cdripper rip --format flac --release-id 68c27a13-97a9-3614-b482-5e6e780bd230
```

MP3s are encoded with variable bitrate, `--mp3-quality 2` (~190 kbps) by default; `0` is the best quality (~245 kbps) and `9` the smallest files.

`--artist`, `--album` and `--year` override what the lookup found (`--artist` applies to every track, even on a compilation). Skip the lookup entirely with `--no-lookup`:

```bash
cdripper rip --output-dir ./rips --format wav --no-lookup --artist "Artist Name" --album "Album Name"
```

Organize an existing folder of ripped tracks:

```bash
cdripper organize ./rips
```

`organize` searches subfolders too (everything except `organized/` itself), files tracks by their tags (album artist, album, track and disc number; WAV, FLAC and MP3 alike) and removes folders it empties. It prints where each file went, or why it was skipped, and ends with a summary. It never replaces an existing file: if the destination already exists, the file stays where it is and is reported. The exit code is 1 if any file was skipped.

Auto-match a MusicBrainz release using AcoustID and apply album metadata:

```bash
# uses the installed `cdripper` script (from pyproject.toml entry points)
cdripper organize ./rips --auto-release --acoustid-key YOUR_ACOUSTID_KEY

# or with the module directly:
python -m cd_ripper.cli organize ./rips --auto-release --acoustid-key YOUR_ACOUSTID_KEY
```

Note: `--auto-release` requires network access and an AcoustID API key. The project's `pyproject.toml` already defines the console script entry point:

```toml
[project.scripts]
cdripper = "cd_ripper.cli:main"
```

## Ideas

Features we have considered but not started, such as a GUI front end, are noted in [docs/ideas.md](docs/ideas.md).

## Development

Run the CLI help:

```bash
python -m cd_ripper.cli --help
```

Install with the development tools (pytest, ruff), then run the tests:

```bash
python -m pip install -e ".[musicbrainz,dev]"
pytest
```
