import subprocess
import sys
from pathlib import Path

import click

from cd_ripper.accuraterip import VerifyUnavailable, parse_toc, verify_tracks
from cd_ripper.drives import config_path, drive_name, load_offsets, lookup_offset, save_offset
from cd_ripper.metadata import DiscLookupUnavailable, Release, lookup_releases, read_disc
from cd_ripper.organizer import OrganizeError, organize_rips
from cd_ripper.ripper import DEFAULT_MP3_QUALITY, RipError, TrackProgress, rip_cd
from cd_ripper.sync import SyncError, sync_library
from cd_ripper.tags import read_tags


@click.group()
def main():
    """CD Ripper CLI."""


@main.command()
@click.option("--drive", default="/dev/cdrom", help="CD-ROM device path.")
@click.option(
    "--output-dir",
    default="./rips",
    type=click.Path(file_okay=False, writable=True),
    help="Directory to save ripped tracks.",
)
@click.option(
    "--format",
    default="wav",
    type=click.Choice(["wav", "flac", "mp3"]),
    help="Output audio format.",
)
@click.option("--artist", default="", help="Album artist; overrides the disc lookup.")
@click.option("--album", default="", help="Album name; overrides the disc lookup.")
@click.option("--year", default="", help="Release year; overrides the disc lookup.")
@click.option("--genre", default="", help="Genre for metadata tags.")
@click.option(
    "--read-offset",
    default="auto",
    show_default=True,
    callback=lambda ctx, param, value: _parse_offset(value),
    help=(
        "Drive read offset in samples, from AccurateRip's drive list (e.g. 6 for an LG "
        "GH24NSC0), or 'auto' to use the offset stored for this drive with "
        "`cdripper drive-offset --set`. Makes rips match AccurateRip; it doesn't change "
        "how they sound."
    ),
)
@click.option(
    "--mp3-quality",
    default=DEFAULT_MP3_QUALITY,
    show_default=True,
    type=click.IntRange(0, 9),
    help="MP3 variable-bitrate quality: 0 is best (~245 kbps), 2 is ~190 kbps, 9 is smallest.",
)
@click.option(
    "--verify",
    is_flag=True,
    help=(
        "After ripping, check the rip against AccurateRip (FLAC or WAV only; the "
        "'verify' extra makes it faster). Exit code 0 only if every track is verified."
    ),
)
@click.option(
    "--lookup/--no-lookup",
    default=True,
    help="Look the disc up on MusicBrainz by its disc ID (default: on).",
)
@click.option(
    "--release-id",
    default="",
    help="MusicBrainz release ID to use when several editions match the disc.",
)
def rip(
    drive,
    output_dir,
    format,
    artist,
    album,
    year,
    genre,
    read_offset,
    mp3_quality,
    lookup,
    release_id,
    verify,
):
    """Rip an audio CD and save tracks.

    By default the disc is identified on MusicBrainz first, so tracks are tagged and
    named (NN - Title) and filed under Artist/Album. If several editions match you are
    asked to pick one, or pass --release-id.
    """
    if verify and format == "mp3":
        raise click.BadParameter(
            "MP3 can't be verified (lossy audio never matches); use flac or wav",
            param_hint="--verify",
        )
    output_path = Path(output_dir)
    output_path.mkdir(parents=True, exist_ok=True)
    if read_offset is None:
        read_offset = _auto_offset(drive)

    release = _find_release(drive, release_id.strip()) if lookup else None

    metadata = {
        "artist": artist.strip() or (release.artist if release else ""),
        "album": album.strip() or (release.title if release else ""),
        "year": year.strip() or (release.year if release else ""),
        "genre": genre.strip(),
        "artist_override": bool(artist.strip()),
        "tracks": {t.number: t for t in release.tracks} if release else {},
        "disc_number": release.disc_number if release else 1,
        "disc_count": release.disc_count if release else 1,
    }

    click.echo(f"Ripping CD from {drive} into {output_path} as {format.upper()}")
    titles = {n: t.title for n, t in metadata["tracks"].items()}
    display = RipDisplay(titles, format, live=_stdout_is_terminal())
    try:
        files = rip_cd(
            drive,
            output_path,
            format,
            metadata,
            mp3_quality=mp3_quality,
            read_offset=read_offset,
            progress=display,
        )
    except subprocess.CalledProcessError as exc:
        display.finish()
        _report_tool_failure(exc)
        sys.exit(1)
    except (RipError, OSError) as exc:
        display.finish()
        click.echo(f"The rip failed: {exc}", err=True)
        sys.exit(1)
    display.finish()
    click.echo("Rip completed.")
    if verify:
        _verify_rip(drive, files, read_offset)


def _report_tool_failure(exc: subprocess.CalledProcessError):
    """Say which tool failed and show its last messages, instead of a traceback."""
    tool = Path(exc.cmd[0]).name if exc.cmd else "a tool"
    click.echo(f"The rip failed: {tool} exited with status {exc.returncode}.", err=True)
    if exc.stderr:
        click.echo(f"Its last messages:\n{exc.stderr}", err=True)


def _verify_rip(drive: str, files: list[Path], read_offset: int):
    """Check a fresh rip against AccurateRip, then exit 0 (verified), 1 or 2 (unknown disc)."""
    if read_offset == 0:
        click.echo(
            "Warning: no read offset was applied, so tracks are unlikely to match "
            "(see cdripper drive-offset).",
            err=True,
        )
    click.echo("Verifying against AccurateRip...")
    try:
        offsets, leadout = parse_toc(read_disc(drive).toc)
        report = verify_tracks(offsets, leadout, files, log=click.echo)
    except (DiscLookupUnavailable, VerifyUnavailable, ValueError) as exc:
        click.echo(f"Couldn't verify the rip: {exc}", err=True)
        sys.exit(1)
    click.echo(report.summary())
    if not report.in_database:
        sys.exit(2)
    if not report.ok:
        sys.exit(1)


OFFSET_LIMIT = 10000


def _parse_offset(value: str) -> int | None:
    """None for "auto", otherwise the offset as a whole number of samples."""
    if str(value).strip().lower() == "auto":
        return None
    try:
        offset = int(value)
    except ValueError:
        raise click.BadParameter(f"{value!r} is not 'auto' or a whole number") from None
    if abs(offset) > OFFSET_LIMIT:
        raise click.BadParameter(f"{offset} is outside -{OFFSET_LIMIT}..{OFFSET_LIMIT}")
    return offset


def _auto_offset(drive: str) -> int:
    """The read offset stored for the drive at `drive`, or 0 with a warning."""
    try:
        name, offset = lookup_offset(drive)
    except ValueError as exc:
        raise click.ClickException(str(exc)) from exc
    if offset is None:
        click.echo(
            f"No read offset stored for {name or drive}, so rips won't match AccurateRip. "
            f"Set it with: cdripper drive-offset --drive {drive} --set N",
            err=True,
        )
        return 0
    click.echo(f"Read offset {offset:+d} for {name}")
    return offset


def _stdout_is_terminal() -> bool:
    return sys.stdout.isatty()


def _clock(seconds: float) -> str:
    seconds = round(seconds)
    return f"{seconds // 60}:{seconds % 60:02d}"


class RipDisplay:
    """Shows rip progress: a live line per track on a terminal, then a summary line each.

    Without a terminal (a log or a pipe) only the summary lines are printed.
    """

    TITLE_WIDTH = 38

    def __init__(self, titles: dict[int, str], format: str, live: bool):
        self.titles = titles
        self.format = format
        self.live = live
        self.read = 0
        self.encoded = 0
        self.with_problems = 0
        self._width = 0

    def __call__(self, event: str, track: TrackProgress):
        if event in ("start", "update"):
            if self.live:
                self._overwrite(
                    f"  {track.number:02d}  {self._title(track)}  {track.fraction:4.0%}"
                )
        elif event == "read":
            self.read += 1
            self._clear()
            click.echo(self._summary(track))
        elif event == "encoded":
            self.encoded += 1
            if self.live and self.format != "wav":
                self._overwrite(f"  Encoding to {self.format.upper()}: {self.encoded}/{self.read}")

    def finish(self):
        self._clear()
        if self.format != "wav" and self.encoded:
            click.echo(f"Encoded {self.encoded} track(s) to {self.format.upper()}.")
        if self.with_problems:
            click.echo(
                f"{self.with_problems} track(s) had read problems (marked !). "
                "Clean the disc and rip again, or check the rip with --verify."
            )

    def _title(self, track: TrackProgress) -> str:
        title = self.titles.get(track.number) or f"Track {track.number}"
        width = self.TITLE_WIDTH
        return title[: width - 1] + "…" if len(title) > width else title.ljust(width)

    def _summary(self, track: TrackProgress) -> str:
        mark = "!" if track.problems else "✓"
        length = f"  {_clock(track.length_seconds)}" if track.length_seconds else ""
        text = (
            f"  {mark} {track.number:02d}  {self._title(track)}{length}"
            f"  read in {_clock(track.read_seconds)}"
        )
        if track.corrections:
            plural = "" if track.corrections == 1 else "s"
            text += f", {track.corrections} correction{plural}"
        if track.problems:
            self.with_problems += 1
            text += "  " + ", ".join(f"{n} {name}" for name, n in sorted(track.problems.items()))
        return text

    def _overwrite(self, text: str):
        click.echo("\r" + text + " " * max(self._width - len(text), 0), nl=False)
        self._width = len(text)

    def _clear(self):
        if self._width:
            click.echo("\r" + " " * self._width + "\r", nl=False)
            self._width = 0


def _is_interactive() -> bool:
    return sys.stdin.isatty()


def _find_release(drive: str, release_id: str) -> Release | None:
    """Identify the disc and pick a MusicBrainz release, or None to rip without one."""
    try:
        disc = read_disc(drive)
        releases = lookup_releases(disc)
    except DiscLookupUnavailable as exc:
        click.echo(f"Disc lookup skipped: {exc}", err=True)
        return None

    if not releases:
        click.echo(f"No MusicBrainz match for disc {disc.id}; ripping without album info.")
        return None

    if release_id:
        for release in releases:
            if release.id == release_id:
                return release
        known = ", ".join(r.id for r in releases)
        raise click.BadParameter(
            f"{release_id} is not one of the releases for this disc: {known}",
            param_hint="--release-id",
        )

    if len(releases) == 1:
        click.echo(f"Found: {releases[0].describe()}")
        return releases[0]

    click.echo(f"{len(releases)} MusicBrainz releases match this disc:")
    for number, release in enumerate(releases, start=1):
        click.echo(f"  {number}. {release.describe()}  [{release.id}]")
    if not _is_interactive():
        click.echo("Not running interactively; using 1. Pass --release-id to choose.")
        return releases[0]
    click.echo("  0. None of these (rip without album info)")
    choice = click.prompt("Which one?", type=click.IntRange(0, len(releases)), default=1)
    return releases[choice - 1] if choice else None


@main.command()
@click.argument("source-dir", type=click.Path(exists=True, file_okay=False, readable=True))
@click.option(
    "--auto-release",
    is_flag=True,
    default=False,
    help="Automatically match a MusicBrainz release via AcoustID and apply album metadata.",
)
@click.option(
    "--acoustid-key",
    default="",
    envvar="ACOUSTID_API_KEY",
    help=(
        "AcoustID API key for fingerprint lookups (required with --auto-release). Prefer "
        "the ACOUSTID_API_KEY environment variable: command-line arguments are visible to "
        "other users in the process list and are saved in shell history."
    ),
)
def organize(source_dir, auto_release, acoustid_key):
    """Organize ripped audio files into artist/album folders.

    Use `--auto-release` with `--acoustid-key` to automatically match a
    MusicBrainz release and apply album-level metadata before organizing.

    Existing files are never replaced. Every move and skip is reported, and the
    exit code is 1 if any file was skipped.
    """
    key = acoustid_key.strip() or None
    try:
        report = organize_rips(
            Path(source_dir), auto_release=auto_release, acoustid_key=key, log=click.echo
        )
    except OrganizeError as exc:
        raise click.ClickException(str(exc)) from exc

    click.echo(report.summary())
    if not report.ok:
        click.echo("Skipped files were left where they were:", err=True)
        for path, reason in report.skipped:
            click.echo(f"  {path.name}: {reason}", err=True)
        sys.exit(1)


@main.command()
@click.argument("library", type=click.Path(exists=True, file_okay=False))
@click.argument("destination", type=click.Path(file_okay=False))
@click.option("--dry-run", is_flag=True, help="List what would be copied, without copying.")
def sync(library, destination, dry_run):
    """Copy new and changed music from LIBRARY to DESTINATION.

    DESTINATION is usually a folder on a music player, such as the Music folder on an
    iPod running Rockbox. Sync only adds and updates: nothing on DESTINATION is ever
    deleted. It checks free space first, and the exit code is 1 if any file failed.
    """
    try:
        report = sync_library(Path(library), Path(destination), dry_run=dry_run, log=click.echo)
    except SyncError as exc:
        raise click.ClickException(str(exc)) from exc

    click.echo(("Dry run: " if dry_run else "") + report.summary())
    if not report.ok:
        click.echo("Files that failed to copy:", err=True)
        for path, reason in report.failed:
            click.echo(f"  {path.as_posix()}: {reason}", err=True)
        sys.exit(1)


def _album_tracks(folder: Path, disc: int | None) -> list[Path]:
    """The album's tracks for one disc, ordered by their track-number tags."""
    found = []
    for path in sorted(folder.iterdir()):
        if path.suffix.lower() not in {".flac", ".wav", ".mp3"} or path.name.startswith("."):
            continue
        tags = read_tags(path) or {}
        track = (tags.get("tracknumber") or "").split("/")[0]
        if not track.isdigit():
            raise click.ClickException(f"{path.name} has no track number tag")
        disc_no = (tags.get("discnumber") or "1").split("/")[0]
        found.append((int(disc_no) if disc_no.isdigit() else 1, int(track), path))
    discs = sorted({d for d, _, _ in found})
    if disc is None:
        if len(discs) > 1:
            raise click.ClickException(
                f"{folder.name} holds discs {', '.join(map(str, discs))}; choose one with --disc"
            )
        disc = discs[0] if discs else 1
    return [path for d, _, path in sorted(found) if d == disc]


@main.command()
@click.argument("album", type=click.Path(exists=True, file_okay=False))
@click.option("--drive", default="/dev/cdrom", help="Drive holding the original CD.")
@click.option("--disc", type=int, default=None, help="Disc number, for a multi-disc album.")
def verify(album, drive, disc):
    """Check a ripped ALBUM folder against the AccurateRip database.

    Put the original CD in the drive: its table of contents identifies the disc. Only the
    disc ID is sent to AccurateRip. Rips must have been made with the drive's
    --read-offset. Exit code 0 means every track is verified, 1 that some aren't, and 2
    that AccurateRip doesn't know the disc.
    """
    files = _album_tracks(Path(album), disc)
    try:
        offsets, leadout = parse_toc(read_disc(drive).toc)
        report = verify_tracks(offsets, leadout, files, log=click.echo)
    except (DiscLookupUnavailable, VerifyUnavailable, ValueError) as exc:
        raise click.ClickException(str(exc)) from exc

    click.echo(report.summary())
    if not report.in_database:
        sys.exit(2)
    if not report.ok:
        sys.exit(1)


@main.command("drive-offset")
@click.option("--drive", default="/dev/cdrom", help="CD drive to identify.")
@click.option(
    "--set",
    "new_offset",
    type=click.IntRange(-OFFSET_LIMIT, OFFSET_LIMIT),
    default=None,
    help="Store this read offset for the drive (find it in AccurateRip's drive list).",
)
def drive_offset(drive, new_offset):
    """Show or set the read offset `rip` uses for a drive.

    Offsets are stored per drive model in ~/.config/cd-ripper/drives.toml, so
    `rip --read-offset auto` (the default) picks the right one for each drive.
    """
    name = drive_name(drive)
    if name is None:
        raise click.ClickException(f"can't identify the drive at {drive}")
    if new_offset is not None:
        path = save_offset(name, new_offset)
        click.echo(f"Stored read offset {new_offset:+d} for {name} in {path}")
        return
    try:
        offset = load_offsets().get(name)
    except ValueError as exc:
        raise click.ClickException(str(exc)) from exc
    if offset is None:
        click.echo(f"{name}: no read offset stored ({config_path()})")
    else:
        click.echo(f"{name}: read offset {offset:+d}")


if __name__ == "__main__":
    main()
