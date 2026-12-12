import math
import re
import shutil
import subprocess
import tempfile
import time
from collections import Counter, deque
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from cd_ripper.paths import UNKNOWN_ALBUM, UNKNOWN_ARTIST, safe_path_component, sanitize_title
from cd_ripper.tags import write_tags


class RipError(RuntimeError):
    """The rip can't start or can't finish, for a reason the user can fix."""


def _check_tool(name):
    if shutil.which(name) is None:
        raise RipError(f"Required tool '{name}' is not installed or not on PATH.")


def _track_tags(metadata: dict, number: int, total: int) -> dict[str, str]:
    """Tags for one track: album-level values plus that track's title and artist, if known.

    Each track keeps its own artist (e.g. on a compilation) unless the user passed --artist,
    which sets "artist_override" and applies that artist to every track.
    """
    track = (metadata.get("tracks") or {}).get(number)
    album_artist = metadata.get("artist") or ""
    track_artist = album_artist
    if track and track.artist and not metadata.get("artist_override"):
        track_artist = track.artist
    tags = {
        "title": track.title if track else "",
        "artist": track_artist,
        "albumartist": album_artist,
        "album": metadata.get("album") or "",
        "date": metadata.get("year") or "",
        "genre": metadata.get("genre") or "",
        "tracknumber": f"{number}/{total}",
        "discnumber": _disc_label(metadata, "/"),
    }
    return {key: value for key, value in tags.items() if value}


def _encoder_args(format: str, mp3_quality: int) -> list[str]:
    """LAME variable bitrate for MP3: 0 is best (~245 kbps), 2 is ~190 kbps, 9 is smallest."""
    if format == "mp3":
        return ["-codec:a", "libmp3lame", "-q:a", str(mp3_quality)]
    return []


def _track_number(wav_file: Path, fallback: int) -> int:
    """cdparanoia names its output trackNN.cdda.wav after the CD's own track numbers."""
    match = re.search(r"track(\d+)", wav_file.name)
    return int(match.group(1)) if match else fallback


def _disc_label(metadata: dict, separator: str) -> str:
    """ "2/3" (tag) or "2-" (filename prefix) for disc 2 of a 3-disc set; "" for a single disc."""
    count = metadata.get("disc_count") or 1
    if count <= 1:
        return ""
    number = metadata.get("disc_number") or 1
    return f"{number}/{count}" if separator == "/" else f"{number}-"


def _output_name(number: int, title: str | None, format: str, disc_prefix: str = "") -> str:
    title = sanitize_title(title) if title else ""
    stem = f"{disc_prefix}{number:02d}"
    return f"{stem} - {title}.{format}" if title else f"{stem}.{format}"


DEFAULT_MP3_QUALITY = 2
_FFMPEG_QUIET = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostats"]

# cdparanoia -B -e writes machine-readable progress to stderr: one header for the whole
# span, an "outputting to trackNN.cdda.wav" line as each track begins, and
# "##: <code> [<event>] @ <position>" lines, where position counts 16-bit words from the
# start of the disc. Track positions come from `cdparanoia -Q` (see parse_toc_query).
_CDP_TRACK = re.compile(r"outputting to track(\d+)\.cdda\.wav")
_CDP_EVENT = re.compile(r"^##: \d+ \[([^\]]+)\] @ (\d+)")
# "  3.    20005 [04:26.55]    42985 [09:33.10]    no   no  2": number, length, begin
_CDP_TOC_ROW = re.compile(r"^\s*(\d+)\.\s+(\d+) \[[^\]]*\]\s+(\d+) \[")
_WORDS_PER_SECTOR = 1176
SECTORS_PER_SECOND = 75
# Event names as cdparanoia reports them. Corrections are fixes it made by itself;
# problems may have left audible damage.
CORRECTIONS = {"jitter", "correction", "drift", "backoff", "dropped", "duped"}
PROBLEMS = {"scratch", "scratch repair", "skip", "transport error", "cache error"}


@dataclass
class TrackProgress:
    """How reading (and then encoding) one track is going."""

    number: int
    first_sector: int
    last_sector: int | None = None
    fraction: float = 0.0
    corrections: int = 0
    problems: Counter = field(default_factory=Counter)
    started: float = 0.0
    read_seconds: float = 0.0
    output: Path | None = None

    @property
    def length_seconds(self) -> float:
        if self.last_sector is None:
            return 0.0
        return (self.last_sector - self.first_sector + 1) / SECTORS_PER_SECOND


ProgressCallback = Callable[[str, TrackProgress], None]


def parse_toc_query(text: str) -> dict[int, tuple[int, int]]:
    """Track number -> (first sector, length in sectors), from `cdparanoia -Q` output."""
    return {
        int(m[1]): (int(m[3]), int(m[2]))
        for line in text.splitlines()
        if (m := _CDP_TOC_ROW.match(line))
    }


# Long enough for a drive to spin up and read a scratched disc's table of contents.
_TOC_TIMEOUT_SECONDS = 60


def _query_toc(device: str) -> dict[int, tuple[int, int]]:
    """The disc's track layout, or {} if it can't be read (progress then has no percentages)."""
    try:
        result = subprocess.run(
            ["cdparanoia", "-Q", "-d", device],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=_TOC_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.TimeoutExpired):
        return {}
    return parse_toc_query(result.stderr + result.stdout)


_BYTES_PER_SECTOR = 2352
_WAV_HEADER_BYTES = 44
# Room for tags and filesystem overhead.
_SPACE_MARGIN_BYTES = 64 * 1024 * 1024
# The largest an encoded track is likely to be, as a share of its WAV: FLAC of loud,
# heavily compressed masters reaches about 0.7 (quiet classical is nearer 0.35), and
# 320 kbit/s MP3 is 0.23. WAV tracks are moved, not copied, so they need nothing extra.
_ENCODED_SHARE = {"flac": 0.75, "mp3": 0.25}


def space_needed(toc: dict[int, tuple[int, int]], format: str = "flac") -> int:
    """Bytes a rip needs free while it runs, or 0 if the track layout is unknown.

    cdparanoia writes every track as WAV before any is encoded, so the whole disc has to
    fit as WAV. Tracks are then encoded in order, each WAV deleted once its encoded file
    is written, so while track k is encoded the disk also holds its encoded file, less
    what encoding tracks 1 to k-1 already freed. The peak of that is added on top.
    """
    sizes = [toc[n][1] * _BYTES_PER_SECTOR + _WAV_HEADER_BYTES for n in sorted(toc)]
    if not sizes:
        return 0
    share = _ENCODED_SHARE.get(format, 0.0)
    peak = freed = 0.0
    for size in sizes:
        peak = max(peak, share * size - freed)
        freed += (1 - share) * size
    return sum(sizes) + math.ceil(peak) + _SPACE_MARGIN_BYTES


def _check_free_space(folder: Path, toc: dict[int, tuple[int, int]], format: str):
    needed = space_needed(toc, format)
    free = shutil.disk_usage(folder).free
    if needed and free < needed:
        mb = 1024 * 1024
        raise RipError(
            f"Not enough free space in {folder}: ripping this disc needs about "
            f"{-(-needed // mb)} MB while it runs, and {free // mb} MB is free."
        )


class ReadProgress:
    """Turns cdparanoia -B -e output into progress events.

    Events: "start" (a track begins), "update" (its read fraction grew by 1% or more)
    and "read" (it finished, with its corrections and problems counted). `toc` maps track
    numbers to (first sector, length); without it there are no percentages.
    """

    def __init__(
        self, emit: ProgressCallback | None = None, toc: dict[int, tuple[int, int]] | None = None
    ):
        self.emit = emit or (lambda event, track: None)
        self.toc = toc or {}
        self.tracks: list[TrackProgress] = []
        self.current: TrackProgress | None = None
        self.tail: deque[str] = deque(maxlen=15)

    def feed(self, line: str):
        line = line.rstrip("\n")
        if not line.startswith("##:") and line.strip():
            self.tail.append(line)
        if match := _CDP_TRACK.search(line):
            self.finish()
            number = int(match[1])
            first, length = self.toc.get(number, (0, 0))
            track = TrackProgress(
                number, first, first + length - 1 if length else None, started=time.monotonic()
            )
            self.current = track
            self.tracks.append(track)
            self.emit("start", track)
            return
        track = self.current
        if track is None:
            return
        if match := _CDP_EVENT.match(line):
            name, position = match[1], int(match[2])
            if name in CORRECTIONS:
                track.corrections += 1
            elif name in PROBLEMS:
                track.problems[name] += 1
            elif name == "read" and track.last_sector is not None:
                span = max(track.last_sector - track.first_sector + 1, 1)
                sector = position // _WORDS_PER_SECTOR
                fraction = min(max((sector - track.first_sector) / span, 0.0), 1.0)
                if fraction - track.fraction >= 0.01:
                    track.fraction = fraction
                    self.emit("update", track)

    def finish(self):
        """Mark the current track as read (called when the next one starts, or at the end)."""
        if self.current is not None:
            self.current.fraction = 1.0
            self.current.read_seconds = time.monotonic() - self.current.started
            self.emit("read", self.current)
            self.current = None


def _run_cdparanoia(cmd: list[str], cwd: Path, on_line: Callable[[str], None]):
    """Run cdparanoia with its progress going to `on_line` instead of the terminal."""
    with subprocess.Popen(
        cmd,
        cwd=cwd,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
        errors="replace",
    ) as process:
        tail: deque[str] = deque(maxlen=15)
        for line in process.stderr:
            if not line.startswith("##:") and line.strip():
                tail.append(line.rstrip())
            on_line(line)
    if process.returncode != 0:
        raise subprocess.CalledProcessError(process.returncode, cmd, stderr="\n".join(tail))


def rip_cd(
    device: str,
    output_dir: Path,
    format: str,
    metadata: dict,
    mp3_quality: int = DEFAULT_MP3_QUALITY,
    read_offset: int = 0,
    progress: ProgressCallback | None = None,
):
    """Rip every audio track on the disc into `output_dir`, tagged from `metadata`.

    Returns the files written, in track order.

    `metadata` holds album-level "artist", "album", "year" and "genre", and optionally
    "tracks", a mapping of track number to a `cd_ripper.metadata.Track`, and
    "disc_number"/"disc_count" for multi-disc sets (files are then named "2-01 - Title"). When both an
    artist and an album are known, files go into `output_dir/Artist/Album/`.
    """
    # Absolute paths, so a folder named like "-x" can never be read as an option by ffmpeg.
    output_dir = output_dir.resolve()
    _check_tool("cdparanoia")
    if format != "wav":
        _check_tool("ffmpeg")

    target_dir = output_dir
    if metadata.get("artist") and metadata.get("album"):
        target_dir = (
            output_dir
            / safe_path_component(metadata["artist"], UNKNOWN_ARTIST)
            / safe_path_component(metadata["album"], UNKNOWN_ALBUM)
        )
    output_dir.mkdir(parents=True, exist_ok=True)
    toc = _query_toc(device)
    _check_free_space(output_dir, toc, format)
    target_dir.mkdir(parents=True, exist_ok=True)

    # A folder of its own per rip, so two drives can rip into the same library at once.
    # The leading "_" keeps `cdripper sync` away from half-ripped tracks.
    temp_dir = Path(tempfile.mkdtemp(prefix="_tmp-", dir=output_dir))

    try:
        # "1-" rips from the start of track 1 to the end of the disc. Without a span, batch
        # mode also saves the gap before track 1 as track00, which isn't a song.
        # -O applies the drive's read offset (in samples, as listed by AccurateRip), so the
        # audio lines up exactly with other people's rips of the same disc.
        offset_args = ["-O", str(read_offset)] if read_offset else []
        reading = ReadProgress(progress, toc if progress else None)
        _run_cdparanoia(
            ["cdparanoia", "-B", "-e", "-d", device, *offset_args, "1-"], temp_dir, reading.feed
        )
        reading.finish()
        by_number = {t.number: t for t in reading.tracks}
        numbered = [
            (_track_number(wav_file, index), wav_file)
            for index, wav_file in enumerate(sorted(temp_dir.glob("*.wav")), start=1)
        ]
        tracks = [(number, wav_file) for number, wav_file in numbered if number >= 1]

        if not tracks:
            raise RipError("No WAV files were generated by cdparanoia.")

        total = len(tracks)
        written = []
        for number, wav_file in tracks:
            track = (metadata.get("tracks") or {}).get(number)
            output_file = target_dir / _output_name(
                number, track.title if track else None, format, _disc_label(metadata, "-")
            )

            if format == "wav":
                wav_file.replace(output_file)
            else:
                subprocess.run(
                    [*_FFMPEG_QUIET, "-y", "-i", str(wav_file)]
                    + [*_encoder_args(format, mp3_quality), str(output_file)],
                    check=True,
                    capture_output=True,
                    text=True,
                    errors="replace",
                )
                wav_file.unlink()

            write_tags(output_file, _track_tags(metadata, number, total))
            written.append(output_file)
            if progress:
                done = by_number.get(number) or TrackProgress(number, 0)
                done.output = output_file
                progress("encoded", done)
        return written
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)
