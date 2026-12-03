import re
import shutil
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from mutagen import File, MutagenError

from cd_ripper import __version__
from cd_ripper.metadata import MUSICBRAINZ_APP, MUSICBRAINZ_CONTACT
from cd_ripper.paths import UNKNOWN_ALBUM, UNKNOWN_ARTIST, safe_path_component
from cd_ripper.paths import sanitize_title as _sanitize_title
from cd_ripper.tags import write_tags

try:
    import acoustid
    import musicbrainzngs
except Exception:
    acoustid = None
    musicbrainzngs = None

AUDIO_EXTENSIONS = {".wav", ".flac", ".mp3"}
_ACOUSTID_INVALID_API_KEY = 4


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
        self.log(f"  skipped {path.name}: {reason}")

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
        self.log(f"  {source.name} -> {self._show(destination)}")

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


def _build_target_filename(title: str | None, track_number: str | None, original_name: str) -> str:
    ext = Path(original_name).suffix
    if title:
        title = _sanitize_title(title)
        if track_number:
            return f"{track_number} - {title}{ext}"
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
    """Organize audio files under `source_dir` into `organized/Artist/Album`.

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

    report = OrganizeReport(root=source_dir, log=log)
    destination_root = source_dir / "organized"
    files = [
        p
        for p in sorted(source_dir.iterdir())
        if p.is_file() and p.suffix.lower() in AUDIO_EXTENSIONS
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
    return report


def _organize_by_tags(file_path: Path, destination_root: Path, report: OrganizeReport):
    try:
        audio = File(file_path, easy=True)
    except MutagenError as exc:
        report.skip(file_path, f"could not read its tags: {exc}")
        return
    if audio is None:
        report.skip(file_path, "not a recognised audio file")
        return

    artist = audio.get("artist", [None])[0]
    album = audio.get("album", [None])[0]
    title = audio.get("title", [None])[0]
    track_no = audio.get("tracknumber", [None])[0]

    album_dir = (
        destination_root
        / safe_path_component(artist, UNKNOWN_ARTIST)
        / safe_path_component(album, UNKNOWN_ALBUM)
    )
    target_name = _build_target_filename(title, _normalize_track_number(track_no), file_path.name)
    report.move(file_path, album_dir / target_name)


def _fingerprint(files: list[Path], acoustid_key: str, report: OrganizeReport) -> dict[Path, str]:
    """Map each file AcoustID recognises to its MusicBrainz recording ID."""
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
