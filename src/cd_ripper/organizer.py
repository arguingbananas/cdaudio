import contextlib
import re
import shutil
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from mutagen import MutagenError

from cd_ripper import __version__
from cd_ripper.metadata import MUSICBRAINZ_APP, MUSICBRAINZ_CONTACT
from cd_ripper.paths import UNKNOWN_ALBUM, UNKNOWN_ARTIST, safe_path_component
from cd_ripper.paths import sanitize_title as _sanitize_title
from cd_ripper.tags import read_tags, write_tags

try:
    import acoustid
    import musicbrainzngs
except Exception:
    acoustid = None
    musicbrainzngs = None

AUDIO_EXTENSIONS = {".wav", ".flac", ".mp3"}
_ACOUSTID_INVALID_API_KEY = 4
# pyacoustid defaults to plain http, which would send the API key unencrypted.
ACOUSTID_API_URL = "https://api.acoustid.org/v2/"


class OrganizeError(RuntimeError):
    """organize can't run as asked. Raised before any file is moved."""


@dataclass
class OrganizeReport:
    """What happened to each file. `log` receives a line per event as it happens."""

    root: Path
    log: Callable[[str], None] = field(default=lambda message: None, repr=False)
    moved: list[tuple[Path, Path]] = field(default_factory=list)
    skipped: list[tuple[Path, str]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.skipped

    def summary(self) -> str:
        text = f"Moved {len(self.moved)} file(s)"
        if self.skipped:
            text += f", skipped {len(self.skipped)}"
        if self.warnings:
            text += f", {len(self.warnings)} warning(s)"
        return text + "."

    def warn(self, message: str):
        self.warnings.append(message)
        self.log(f"  warning: {message}")

    def skip(self, path: Path, reason: str):
        self.skipped.append((path, reason))
        self.log(f"  skipped {self._show(path)}: {reason}")

    def move(self, source: Path, destination: Path):
        """Move `source` to `destination`, never replacing an existing file."""
        if destination.exists():
            self.skip(source, f"{self._show(destination)} already exists")
            return
        try:
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(source, destination)
        except OSError as exc:
            self.skip(source, f"could not move it: {exc}")
            return
        self.moved.append((source, destination))
        self.log(f"  {self._show(source)} -> {self._show(destination)}")

    def _show(self, path: Path) -> str:
        try:
            return path.relative_to(self.root).as_posix()
        except ValueError:
            return str(path)


def _normalize_track_number(track_number: str | None) -> str | None:
    if not track_number:
        return None

    track = str(track_number).split("/")[0].strip()
    match = re.match(r"^(\d+)", track)
    if not match:
        return None

    return match.group(1).zfill(2)


def _disc_prefix(disc_number: str | None) -> str:
    """ "2-" for a "2/3" disc number, so both discs of a set can share an album folder."""
    match = re.match(r"^\s*(\d+)\s*/\s*(\d+)", disc_number or "")
    if not match or int(match.group(2)) <= 1:
        return ""
    return f"{int(match.group(1))}-"


def _build_target_filename(
    title: str | None, track_number: str | None, original_name: str, disc_prefix: str = ""
) -> str:
    ext = Path(original_name).suffix
    if track_number:
        track_number = f"{disc_prefix}{track_number}"
    if title:
        title = _sanitize_title(title)
    if title and track_number:
        return f"{track_number} - {title}{ext}"
    # Without a track number the title starts the name, and a leading dot would hide the file.
    title = (title or "").lstrip(". ")
    if title:
        return f"{title}{ext}"
    if track_number:
        return f"{track_number} - {Path(original_name).stem}{ext}"
    return original_name


def organize_rips(
    source_dir: Path,
    auto_release: bool = False,
    acoustid_key: str | None = None,
    log: Callable[[str], None] = lambda message: None,
) -> OrganizeReport:
    """Organize audio files anywhere under `source_dir` into `organized/Artist/Album`.

    Subfolders are searched too (except `organized/` itself), and folders left empty by
    the moves are removed.

    With `auto_release`, tracks are fingerprinted with AcoustID, the MusicBrainz release
    most of them belong to is chosen, and the tracks on it are tagged and filed from it.
    Every other file is filed by its existing tags. Existing files are never replaced.

    Raises OrganizeError, before moving anything, if `auto_release` can't run.
    """
    if auto_release:
        if not acoustid_key:
            raise OrganizeError("--auto-release needs an AcoustID API key (--acoustid-key).")
        if acoustid is None or musicbrainzngs is None:
            raise OrganizeError(
                "--auto-release needs the pyacoustid and musicbrainzngs packages "
                "(pip install 'cd-ripper[musicbrainz]')."
            )

    # Absolute paths, so a file named like "-x.flac" can never be read as an option by fpcalc.
    source_dir = source_dir.resolve()
    report = OrganizeReport(root=source_dir, log=log)
    destination_root = source_dir / "organized"
    files = [
        p
        for p in sorted(source_dir.rglob("*"))
        if p.is_file()
        and p.suffix.lower() in AUDIO_EXTENSIONS
        and destination_root not in p.parents
    ]
    if not files:
        log(f"No audio files found in {source_dir}.")
        return report

    handled: set[Path] = set()
    if auto_release:
        handled = _organize_by_release(files, acoustid_key, destination_root, report)

    remaining = [f for f in files if f not in handled]
    if remaining and auto_release:
        log(f"Filing {len(remaining)} other file(s) by their existing tags:")
    for file_path in remaining:
        _organize_by_tags(file_path, destination_root, report)
    _remove_emptied_folders(report, source_dir)
    return report


def _remove_emptied_folders(report: OrganizeReport, source_dir: Path):
    """Remove folders under `source_dir` that are empty now their files were moved out."""
    folders = {
        parent
        for source, _ in report.moved
        for parent in source.parents
        if source_dir in parent.parents
    }
    for folder in sorted(folders, key=lambda p: len(p.parts), reverse=True):
        with contextlib.suppress(OSError):  # rmdir only succeeds on an empty folder
            folder.rmdir()


def _organize_by_tags(file_path: Path, destination_root: Path, report: OrganizeReport):
    try:
        tags = read_tags(file_path)
    except MutagenError as exc:
        report.skip(file_path, f"could not read its tags: {exc}")
        return
    if tags is None:
        report.skip(file_path, "not a recognised audio file")
        return

    album_dir = (
        destination_root
        / safe_path_component(tags.get("albumartist") or tags.get("artist"), UNKNOWN_ARTIST)
        / safe_path_component(tags.get("album"), UNKNOWN_ALBUM)
    )
    target_name = _build_target_filename(
        tags.get("title"),
        _normalize_track_number(tags.get("tracknumber")),
        file_path.name,
        _disc_prefix(tags.get("discnumber")),
    )
    report.move(file_path, album_dir / target_name)


def _fingerprint(files: list[Path], acoustid_key: str, report: OrganizeReport) -> dict[Path, str]:
    """Map each file AcoustID recognises to its MusicBrainz recording ID."""
    acoustid.set_base_url(ACOUSTID_API_URL)
    report.log(f"Fingerprinting {len(files)} file(s) with AcoustID:")
    recordings = {}
    for f in files:
        try:
            duration, fingerprint = acoustid.fingerprint_file(str(f))
            response = acoustid.lookup(acoustid_key, fingerprint, duration)
            if response.get("status") != "ok":
                error = response.get("error") or {}
                exc = acoustid.WebServiceError(error.get("message") or "lookup failed")
                exc.code = error.get("code")
                raise exc
        except acoustid.WebServiceError as exc:
            if getattr(exc, "code", None) == _ACOUSTID_INVALID_API_KEY:
                raise OrganizeError(f"AcoustID rejected the API key: {exc}") from exc
            report.warn(f"{f.name}: AcoustID lookup failed ({exc})")
            continue
        except acoustid.AcoustidError as exc:
            report.warn(f"{f.name}: could not fingerprint it ({exc})")
            continue

        recording_id = next(
            (
                recs[0].get("id")
                for result in response.get("results", [])
                if (recs := result.get("recordings"))
            ),
            None,
        )
        if recording_id:
            recordings[f] = recording_id
        else:
            report.log(f"  {f.name}: no AcoustID match")
    return recordings


def _choose_release(recordings: dict[Path, str], report: OrganizeReport) -> tuple[str, int]:
    """Return the release that the most recognised recordings appear on, and how many do."""
    counts: Counter[str] = Counter()
    for recording_id in set(recordings.values()):
        try:
            result = musicbrainzngs.get_recording_by_id(recording_id, includes=["releases"])
        except musicbrainzngs.WebServiceError as exc:
            report.warn(f"MusicBrainz lookup for recording {recording_id} failed ({exc})")
            continue
        for release in result.get("recording", {}).get("release-list") or []:
            if release.get("id"):
                counts[release["id"]] += 1
    if not counts:
        return "", 0
    return counts.most_common(1)[0]


def _organize_by_release(
    files: list[Path], acoustid_key: str, destination_root: Path, report: OrganizeReport
) -> set[Path]:
    """Tag and file the tracks on the best-matching release; return the files handled."""
    recordings = _fingerprint(files, acoustid_key, report)
    if not recordings:
        report.warn("AcoustID recognised none of the files")
        return set()

    musicbrainzngs.set_useragent(MUSICBRAINZ_APP, __version__, MUSICBRAINZ_CONTACT)
    release_id, match_count = _choose_release(recordings, report)
    if not release_id:
        report.warn("no MusicBrainz release found for the recognised tracks")
        return set()

    try:
        release = musicbrainzngs.get_release_by_id(
            release_id, includes=["artists", "recordings", "media"]
        )["release"]
    except musicbrainzngs.WebServiceError as exc:
        report.warn(f"could not fetch MusicBrainz release {release_id} ({exc})")
        return set()

    album_title = release.get("title") or ""
    album_artist = release.get("artist-credit-phrase") or "Various Artists"
    release_date = release.get("date") or ""
    report.log(
        f"Using release: {album_artist} - {album_title} [{release_id}], "
        f"matched {match_count} of {len(files)} file(s)"
    )

    track_map = {}
    for medium in release.get("medium-list") or []:
        for t in medium.get("track-list") or []:
            recording = t.get("recording") or {}
            if recording.get("id"):
                title = t.get("title") or recording.get("title") or ""
                track_map[recording["id"]] = (title, str(t.get("position") or ""))

    album_dir = (
        destination_root
        / safe_path_component(album_artist, UNKNOWN_ARTIST)
        / safe_path_component(album_title, UNKNOWN_ALBUM)
    )
    handled = set()
    for f, recording_id in recordings.items():
        if recording_id not in track_map:
            report.log(f"  {f.name}: not on this release")
            continue
        handled.add(f)
        title, track_no = track_map[recording_id]
        tags = {"artist": album_artist, "album": album_title}
        tags |= {"title": title} if title else {}
        tags |= {"date": release_date} if release_date else {}
        tags |= {"tracknumber": track_no} if track_no else {}
        try:
            write_tags(f, tags)
        except (MutagenError, OSError) as exc:
            report.warn(f"{f.name}: could not write tags ({exc})")
        target_name = _build_target_filename(title, _normalize_track_number(track_no), f.name)
        report.move(f, album_dir / target_name)
    return handled
