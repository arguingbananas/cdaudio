# CD Ripper

A Python command-line tool to rip audio CDs and organize tracks into a clean folder layout.

It is for people who want to back up their own CD collection as properly tagged files. **Input:** an audio CD in a drive (`rip`), or a folder of WAV, FLAC or MP3 files (`organize`). **Output:** tagged files named `NN - Title.ext` in `Artist/Album/` folders.

> [!NOTE]
> **Made with AI.** This project was written by AI coding assistants working
> under my direction. [Google Gemini](https://gemini.google.com) wrote the first
> version (June 2026). Since December 2026, Anthropic's AI model Claude has done
> the rest: first through GitHub Copilot's coding agent, which added the CI and
> repository hardening, then through [Claude Code](https://claude.com/claude-code),
> Anthropic's AI coding assistant, which has written the code, tests and
> documentation, including the MusicBrainz disc lookup, tagging, `organize`
> reporting, the security audit and its fixes. I chose what to build and in what
> order, made the decisions (licensing, what to fix, what to leave), and reviewed
> and approved every pull request. Ripping has been tested on real CDs, including
> on a Pentium III (see below), and checked against AccurateRip; the automated
> tests use saved MusicBrainz data and generated audio. Since December 2026,
> commits an AI wrote or co-wrote name it in a `Co-Authored-By` trailer (the
> Copilot agent's commits name the agent, `copilot-swe-agent`); the June 2026
> commits made with Gemini have none.

## Features

- Rip an audio CD into WAV, FLAC, or MP3 files.
- Identify the disc on MusicBrainz by its disc ID, then tag and name every track (`01 - Title.flac`) and file it under `Artist/Album/`.
- Organize ripped tracks into artist/album folders using metadata.
- Verify rips against the AccurateRip database.
- Sync new music to a player such as an iPod running Rockbox (add-only; never deletes).
- Simple CLI interface with `rip`, `organize` and `sync` commands.

## Requirements

- Python 3.12+ (3.12 reaches end of life on 2028-10-31). On Python 3.11 (for example Debian 12, or a 32-bit PC), install release [v0.2.1](https://github.com/arguingbananas/cdaudio/releases/tag/v0.2.1), the final one that supports it (with this verify; for 32-bit PCs see [On an old 32-bit PC](#on-an-old-32-bit-pc-debian-12)): `python -m pip install "cd-ripper[musicbrainz] @ git+https://github.com/arguingbananas/cdaudio@v0.2.1"`
- Linux is what it is developed and tested on. The macOS install notes below are untested.
- `cdparanoia` for ripping audio CDs
- `ffmpeg` for FLAC and MP3 output (not needed for WAV)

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

`--auto-release` uses AcoustID and MusicBrainz and needs an AcoustID API key. AcoustID is free for non-commercial use only and asks for about 3 requests per second; [register your own application key](https://acoustid.org/new-application). Give it to cdripper in the `ACOUSTID_API_KEY` environment variable (or with `--acoustid-key`; command-line arguments are visible in the process list and saved in shell history, so the environment variable is safer). AcoustID requests use HTTPS.

## Install

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -U pip
python -m pip install -e ".[musicbrainz]"
```

### Checking a release download

Releases from v0.4.0 on carry a wheel, a source archive and a `SHA256SUMS` file, built by GitHub Actions from the release's tag. Releases can't be changed after they are published. To check the files you downloaded, run these in their folder:

```bash
sha256sum -c SHA256SUMS
gh attestation verify cd_ripper-*.whl --repo arguingbananas/cdaudio
```

The first command checks the files against the checksums. The second ([GitHub CLI](https://cli.github.com)) checks GitHub's signed record that this repository's release workflow built the file. Then install the wheel with `python -m pip install "./cd_ripper-<version>-py3-none-any.whl[musicbrainz]"`.

A security fix in a dependency doesn't need a new cd-ripper release: cd-ripper asks only for minimum versions (`>=` in `pyproject.toml`), so installing or upgrading picks up the latest fixed versions. The exact versions in `requirements.txt` are for reproducible installs and CI, and Dependabot keeps them current.

### On an old 32-bit PC (Debian 12)

Debian 12 is the last Debian for 32-bit x86, and its Python is 3.11. Debian 12 gets LTS security updates until 2028-06-30 and none after that; Debian 13 has no kernel or installer for 32-bit PCs. There are two ways to run cd-ripper on it. Both were tested on a Pentium III (one core, 489 MB of RAM) with a 55-minute CD:

| | rip to FLAC | verify | setup |
|---|---|---|---|
| v0.2.1 on Debian's Python 3.11 | 11 min | 11 min | nothing to build |
| current release on Python 3.12 built from source | 13 min | 17 min | about 70 minutes to build Python |

**v0.2.1** installs with Debian's own Python (see [Requirements](#requirements)) and verifies fastest. It lacks everything added since: stored drive offsets, `rip --verify`, the progress display and the free-space check.

**The current release** needs Python 3.12, which you build yourself. Its rips are bit-identical to v0.2.1's. It verifies more slowly because Python 3.12 and later run this kind of pure-Python code noticeably slower than 3.11 on 32-bit x86. Building Python with `--enable-optimizations` took almost 4 hours and made `verify` only 6% faster, so it isn't worth it.

```bash
sudo apt install --no-install-recommends build-essential libssl-dev zlib1g-dev libffi-dev \
  libbz2-dev liblzma-dev libsqlite3-dev uuid-dev libreadline-dev wget \
  python3-venv git cdparanoia ffmpeg libdiscid0
wget https://www.python.org/ftp/python/3.12.16/Python-3.12.16.tar.xz
# Check the download against the checksum or signature on python.org first.
tar xf Python-3.12.16.tar.xz && cd Python-3.12.16
./configure --prefix="$HOME/python3.12" --with-ensurepip=install
make && make altinstall
cd .. && rm -rf Python-3.12.16 Python-3.12.16.tar.xz
"$HOME/python3.12/bin/python3.12" -m venv ~/cdripper
~/cdripper/bin/pip install "cd-ripper[musicbrainz] @ git+https://github.com/arguingbananas/cdaudio@v0.4.1"
```

The build needs about 400 MB of free space while it runs, and the installed Python takes about 330 MB. Leave out the `verify` extra: numpy has no 32-bit wheels.

## Usage

Rip a CD to FLAC. The disc is looked up on MusicBrainz first, so tracks are tagged, named and filed as `rips/Artist/Album/01 - Title.flac`:

```bash
cdripper rip --output-dir ./rips --format flac
```

`--drive` selects the CD device (default `/dev/cdrom`, for example `--drive /dev/sr0`) and `--genre` sets the genre tag.

While it runs, a rip needs room for the whole disc as WAV (about 10 MB per minute of audio, so about 810 MB for a full 80-minute CD), even for FLAC or MP3: cdparanoia reads every track before any is encoded. On top of that it needs room for encoding (at most about three quarters of the longest track's WAV for FLAC, much less for MP3) and a 64 MB margin. `rip` works this out before reading and stops if the output folder's disk is too full. Each rip checks only its own needs, so leave room for both when two drives rip onto the same disk at once.

If several editions match the disc (for example different countries or reissues), `rip` lists them and asks which one to use; enter `0` to rip without album info. To choose without the prompt, pass the release ID shown in brackets:

```bash
cdripper rip --format flac --release-id 68c27a13-97a9-3614-b482-5e6e780bd230
```

`rip` corrects for your drive's **read offset**, a fixed number of samples every drive reads early or late. You can't hear the difference, but without it rips won't match AccurateRip's checksums. Store each drive's offset once, from [AccurateRip's drive list](http://www.accuraterip.com/driveoffsets.htm):

```bash
cdripper drive-offset --drive /dev/sr0             # shows the drive's model and stored offset
cdripper drive-offset --drive /dev/sr0 --set 6     # e.g. 6 for an LG GH24NSC0, 48 for an Optiarc AD-7270H
```

From then on `rip` uses it automatically (`--read-offset auto`, the default) and prints which offset it applied. For a drive with no stored offset it warns and rips without correction. Offsets are kept per drive model in `~/.config/cd-ripper/drives.toml` (honouring `XDG_CONFIG_HOME`). `--read-offset N` overrides the stored value for one rip.

Each rip uses its own temporary folder inside the output folder (named `_tmp-…`, removed afterwards), so two drives can rip into the same library at the same time.

MP3s are encoded with variable bitrate, `--mp3-quality 2` (~190 kbps) by default; `0` is the best quality (~245 kbps) and `9` the smallest files.

`--artist`, `--album` and `--year` override what the lookup found (`--artist` applies to every track, even on a compilation). Skip the lookup entirely with `--no-lookup` (the default is `--lookup`):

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
export ACOUSTID_API_KEY=YOUR_ACOUSTID_KEY

# uses the installed `cdripper` script (from pyproject.toml entry points)
cdripper organize ./rips --auto-release

# or with the module directly:
python -m cd_ripper.cli organize ./rips --auto-release
```

Note: `--auto-release` requires network access and an AcoustID API key. The project's `pyproject.toml` already defines the console script entry point:

```toml
[project.scripts]
cdripper = "cd_ripper.cli:main"
```

## Verify rips against AccurateRip

Check that every track was read exactly as other people's drives read the same CD, using the [AccurateRip](http://www.accuraterip.com) database. Put the original CD back in the drive and point `verify` at the album folder:

```bash
cdripper verify "./rips/Artist/Album" --drive /dev/sr0
```

`verify` needs only ffmpeg. Installing numpy (`python -m pip install -e ".[verify]"`) makes it several times faster; without it the checksums are computed in pure Python (about 3 seconds per 5-minute track on a recent PC), which also works on machines numpy no longer supports, such as 32-bit x86: on a Pentium III, verifying a 55-minute CD takes about 17 minutes (see [On an old 32-bit PC](#on-an-old-32-bit-pc-debian-12)). Memory use stays small either way. CI runs the test suite on 32-bit x86 (Debian i386) without numpy.

Each track is reported as **accurately ripped** (with AccurateRip's confidence: how many other rips agree), **matches a different pressing** (the same audio on a CD pressed at a slightly different position, found by searching up to 10,000 samples either way), **can't be checked** (the first or last track of a different pressing, which can't be shifted without audio from beyond the disc), or **no match**. The exit code is 0 when every track is verified, 1 when any isn't, and 2 when AccurateRip doesn't know the disc. Use `--disc N` for one disc of a multi-disc album folder.

To verify straight after ripping, add `--verify` to `rip` (FLAC or WAV only; an MP3 never matches): `cdripper rip --format flac --verify`. It uses the disc still in the drive and exits with the same codes as `verify`, so a script can tell a bad rip from a good one.

Rips must have been made with the drive's read offset (see `drive-offset` above), or nothing will match. Only the disc's ID, computed from its track layout, is sent to AccurateRip, over plain HTTP (the database is only served that way); no audio or personal data leaves the machine.

## Sync to a music player

Copy new and changed music from your library to a player, such as an iPod running [Rockbox](https://www.rockbox.org):

```bash
cdripper sync ./rips "/media/$USER/IPOD/Music" --dry-run   # see what would be copied
cdripper sync ./rips "/media/$USER/IPOD/Music"
```

Sync only adds and updates; it never deletes anything on the player. It copies audio files (FLAC, MP3, WAV) and cover images as they are, keeping the `Artist/Album/` layout, and skips hidden files and folders starting with `_` (such as a rip still in progress). A file is updated when its size differs or the library copy is newer, so tag fixes reach the player too. Free space is checked before anything is copied, and each file is copied under a temporary name and then renamed, so pulling the cable mid-sync never leaves a half-copied track looking complete. The exit code is 1 if any file failed to copy.

To sync automatically whenever the player is plugged in, run this command from a udev rule or a desktop automount hook on your own machine.

## Ideas

Features we have considered but not started, such as a GUI front end, are noted in [docs/ideas.md](docs/ideas.md).

## Development

Run the CLI help:

```bash
python -m cd_ripper.cli --help
```

Install with the development tools (pytest, ruff, pip-audit, build; the runtime dependencies are pinned in `requirements.txt`), then run the checks CI runs:

```bash
python -m pip install -c requirements.txt -e ".[musicbrainz,dev,verify]"
ruff check .
ruff format --check .      # `ruff format .` fixes formatting
pytest
```

Audit the pinned runtime dependencies for known vulnerabilities:

```bash
pip-audit -r requirements.txt
```

The tests never contact MusicBrainz or AcoustID; they use saved responses in `tests/fixtures/`. See [CONTRIBUTING.md](CONTRIBUTING.md) for how changes are made, and [SECURITY.md](SECURITY.md) to report a vulnerability.

## Credits and licenses

cd-ripper is released under the [MIT License](LICENSE). It is built on the projects below, and its authors own their work and licenses.

| Project | Used for | License |
|---|---|---|
| [mutagen](https://github.com/quodlibet/mutagen) | reading and writing tags | GPL-2.0-or-later |
| [Click](https://github.com/pallets/click) | command-line interface | BSD-3-Clause |
| [python-musicbrainzngs](https://python-musicbrainzngs.readthedocs.io/) | MusicBrainz web service | BSD-2-Clause |
| [python-discid](https://github.com/metabrainz/python-discid) and [libdiscid](https://musicbrainz.org/doc/libdiscid) | reading the disc ID | LGPL-3.0-or-later |
| [pyacoustid](https://github.com/beetbox/pyacoustid) | AcoustID fingerprint lookups | MIT |
| [audioread](https://github.com/beetbox/audioread) | pyacoustid dependency | MIT |
| [requests](https://github.com/psf/requests), [urllib3](https://github.com/urllib3/urllib3), [idna](https://github.com/kjd/idna), [charset-normalizer](https://github.com/jawah/charset_normalizer) | HTTP, via pyacoustid | Apache-2.0, MIT, BSD-3-Clause, MIT |
| [certifi](https://github.com/certifi/python-certifi) | HTTPS certificates | MPL-2.0 |
| [NumPy](https://github.com/numpy/numpy) | Faster AccurateRip checksums (`verify`, optional) | BSD-3-Clause (bundled parts: 0BSD, MIT, Zlib, CC0-1.0) |
| [pytest](https://github.com/pytest-dev/pytest), [ruff](https://github.com/astral-sh/ruff), [pip-audit](https://github.com/pypa/pip-audit), [build](https://github.com/pypa/build) | development only | MIT, MIT, Apache-2.0, MIT |
| [setuptools](https://github.com/pypa/setuptools) | build backend | MIT |
| [cdparanoia](https://www.xiph.org/paranoia/), [FFmpeg](https://ffmpeg.org), [Chromaprint](https://acoustid.org/chromaprint) | ripping, encoding, fingerprinting | run as separate programs and not bundled; see each project (FFmpeg: LGPL-2.1+, with some optional GPL-2+ parts) |

Python package licenses are taken from each package's own license file at the pinned versions. Online services: [MusicBrainz](https://musicbrainz.org) (its core data is CC0, see the [data license](https://musicbrainz.org/doc/About/Data_License)) [AcoustID](https://acoustid.org) (free for non-commercial use, see its [terms](https://acoustid.org/webservice)) and [AccurateRip](http://www.accuraterip.com) (used by `verify`; it publishes no terms for third-party lookups that we could find, so it is queried the same way other open-source rippers such as whipper do).

**About mutagen:** it is GPL-2.0-or-later, while cd-ripper is MIT. cd-ripper only depends on it and does not include it. If you distribute a bundled build that contains mutagen, that bundle must follow the GPL.

**Trademarks:** iPod, AccurateRip, MusicBrainz, AcoustID and the other product names here are their owners' trademarks, used only to say what cd-ripper works with. cd-ripper isn't affiliated with or endorsed by any of them.
