"""Check ripped tracks against the AccurateRip database.

Implements the published AccurateRip disc ID and v1/v2 track checksums, as also done by
accuraterip-checksum, whipper and arver. A track whose checksum appears in the database
was read exactly as other people's drives read the same disc.
"""

import struct
import subprocess
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

SECTOR_FRAMES = 588
SKIP_FRAMES = 5 * SECTOR_FRAMES  # AccurateRip ignores the disc's first and last 5 sectors
MASK32 = 0xFFFFFFFF
DEFAULT_SEARCH = 10000  # samples either way when looking for a different pressing


class VerifyUnavailable(RuntimeError):
    """Verification can't run (missing numpy or ffmpeg, or AccurateRip unreachable)."""


@dataclass(frozen=True)
class DiscId:
    track_count: int
    id1: int
    id2: int
    cddb: int

    @property
    def url(self) -> str:
        i = self.id1
        return (
            f"http://www.accuraterip.com/accuraterip/{i & 0xF:x}/{i >> 4 & 0xF:x}/{i >> 8 & 0xF:x}/"
            f"dBAR-{self.track_count:03d}-{self.id1:08x}-{self.id2:08x}-{self.cddb:08x}.bin"
        )

    def __str__(self) -> str:
        return f"{self.id1:08x}-{self.id2:08x}-{self.cddb:08x}"


def parse_toc(toc: str) -> tuple[list[int], int]:
    """Split a MusicBrainz TOC string ("first last leadout offset...") into the track
    offsets and lead-out, both in sectors including the 150-sector lead-in."""
    first, last, leadout, *offsets = (int(v) for v in toc.split())
    if len(offsets) != last - first + 1:
        raise ValueError(f"TOC lists {len(offsets)} offsets for tracks {first}-{last}")
    return offsets, leadout


def freedb_id(offsets: list[int], leadout: int) -> int:
    """The freedb/CDDB disc ID, which AccurateRip uses as its third ID."""
    digit_sum = sum(sum(int(d) for d in str(o // 75)) for o in offsets)
    seconds = leadout // 75 - offsets[0] // 75
    return ((digit_sum % 0xFF) << 24 | seconds << 8 | len(offsets)) & MASK32


def disc_id(offsets: list[int], leadout: int) -> DiscId:
    lbas = [o - 150 for o in offsets]
    end = leadout - 150
    id1 = (sum(lbas) + end) & MASK32
    id2 = (sum(max(lba, 1) * n for n, lba in enumerate(lbas, 1)) + end * (len(lbas) + 1)) & MASK32
    return DiscId(len(lbas), id1, id2, freedb_id(offsets, leadout))


def parse_entries(data: bytes) -> list[list[tuple[int, int]]]:
    """AccurateRip response: one or more pressings, each a list of (confidence, crc) per track."""
    entries, pos = [], 0
    while pos + 13 <= len(data):
        count = data[pos]
        pos += 13  # count, id1, id2, cddb
        tracks = []
        for _ in range(count):
            confidence, crc, _crc450 = struct.unpack_from("<BII", data, pos)
            pos += 9
            tracks.append((confidence, crc))
        entries.append(tracks)
    return entries


def fetch_entries(disc: DiscId) -> list[list[tuple[int, int]]]:
    """Ask AccurateRip about `disc` (only the disc ID is sent). Empty when it isn't listed."""
    # disc.url always starts with the fixed "http://www.accuraterip.com/" prefix.
    request = urllib.request.Request(disc.url, headers={"User-Agent": "cd-ripper"})  # noqa: S310
    try:
        with urllib.request.urlopen(request, timeout=30) as response:  # noqa: S310
            return parse_entries(response.read())
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return []
        raise VerifyUnavailable(f"AccurateRip lookup failed: {exc}") from exc
    except OSError as exc:
        raise VerifyUnavailable(f"could not reach AccurateRip: {exc}") from exc


def _numpy():
    try:
        import numpy
    except ImportError as exc:
        raise VerifyUnavailable("verifying needs numpy (pip install 'cd-ripper[verify]')") from exc
    return numpy


def decode(path: Path):
    """Decode a track to stereo 16-bit frames, one 32-bit little-endian word per frame."""
    np = _numpy()
    try:
        raw = subprocess.run(
            ["ffmpeg", "-hide_banner", "-loglevel", "error", "-i", str(path)]
            + ["-f", "s16le", "-acodec", "pcm_s16le", "-ac", "2", "-ar", "44100", "-"],
            check=True,
            capture_output=True,
        ).stdout
    except FileNotFoundError as exc:
        raise VerifyUnavailable("verifying needs ffmpeg to decode the tracks") from exc
    return np.frombuffer(raw, dtype="<u4").astype(np.uint64)


def track_checksums(frames, first: bool, last: bool) -> tuple[int, int]:
    """AccurateRip v1 and v2 checksums of one track's frames."""
    np = _numpy()
    n = len(frames)
    mult = np.arange(1, n + 1, dtype=np.uint64)
    keep = (mult >= (SKIP_FRAMES - 1 if first else 0)) & (mult <= (n - SKIP_FRAMES if last else n))
    product = frames[keep] * mult[keep]  # < 2^56, so exact in uint64
    v1 = int(product.sum(dtype=np.uint64)) & MASK32
    high = int((product >> np.uint64(32)).sum(dtype=np.uint64))
    low = int((product & np.uint64(MASK32)).sum(dtype=np.uint64))
    return v1, (high + low) & MASK32


def find_pressing_shift(all_frames, start: int, length: int, wanted: set[int], search: int):
    """Shift (in samples) at which the track at `start` has a v1 checksum in `wanted`, or None.

    Uses the running-sum identity S(d+1) = S(d) - W(d) + n * x[start+d+n], so each shift
    costs O(1). Uint64 arithmetic wraps mod 2^64, which keeps the low 32 bits exact.
    """
    np = _numpy()
    lo = max(start - search, 0)
    hi = min(start + search, len(all_frames) - length)
    if hi < lo:
        return None
    window = all_frames[lo : lo + length]
    s = int((window * np.arange(1, length + 1, dtype=np.uint64)).sum(dtype=np.uint64))
    w = int(window.sum(dtype=np.uint64))
    wrap = (1 << 64) - 1
    for pos in range(lo, hi + 1):
        if (s & MASK32) in wanted:
            return pos - start
        if pos == hi:
            break
        new = int(all_frames[pos + length])
        s = (s - w + length * new) & wrap
        w = (w - int(all_frames[pos]) + new) & wrap
    return None


@dataclass
class TrackResult:
    number: int
    path: Path
    v1: int
    v2: int
    confidence: int = 0  # highest confidence among matching database checksums
    pressing_shift: int | None = None  # set when it only matches a different pressing
    # First or last track of a different pressing: it can't be shifted without audio from
    # beyond the disc, so it can be neither confirmed nor ruled out.
    uncheckable: bool = False

    @property
    def verified(self) -> bool:
        return self.confidence > 0 or self.pressing_shift is not None


@dataclass
class VerifyReport:
    disc: DiscId
    in_database: bool
    log: Callable[[str], None] = field(default=lambda message: None, repr=False)
    tracks: list[TrackResult] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return (
            self.in_database
            and any(t.verified for t in self.tracks)
            and all(t.verified or t.uncheckable for t in self.tracks)
        )

    def summary(self) -> str:
        if not self.in_database:
            return f"Disc {self.disc} is not in AccurateRip; nothing to compare against."
        direct = sum(1 for t in self.tracks if t.confidence)
        shifted = sum(1 for t in self.tracks if not t.confidence and t.pressing_shift is not None)
        text = f"{direct} of {len(self.tracks)} tracks accurately ripped"
        if shifted:
            text += f", {shifted} matching a different pressing"
        uncheckable = sum(1 for t in self.tracks if t.uncheckable)
        if uncheckable:
            text += f", {uncheckable} at the disc's edges that can't be checked against it"
        return text + "."


def verify_tracks(
    offsets: list[int],
    leadout: int,
    files: list[Path],
    fetch: Callable[[DiscId], list] | None = None,
    search: int = DEFAULT_SEARCH,
    log: Callable[[str], None] = lambda message: None,
) -> VerifyReport:
    """Verify `files` (one per track, in disc order, read-offset corrected) against AccurateRip."""
    np = _numpy()
    disc = disc_id(offsets, leadout)
    if len(files) != disc.track_count:
        raise ValueError(
            f"the disc has {disc.track_count} tracks but {len(files)} files were given"
        )
    entries = (fetch or fetch_entries)(disc)
    report = VerifyReport(disc=disc, in_database=bool(entries), log=log)
    log(f"AccurateRip disc {disc}: {len(entries)} pressing(s) on record")
    if not entries:
        return report

    decoded = [decode(path) for path in files]
    everything = np.concatenate(decoded)
    starts = np.cumsum([0] + [len(f) for f in decoded])
    last = len(files) - 1
    for index, (path, frames) in enumerate(zip(files, decoded, strict=True)):
        v1, v2 = track_checksums(frames, index == 0, index == last)
        result = TrackResult(index + 1, path, v1, v2)
        known = [e[index] for e in entries if index < len(e)]
        result.confidence = max((c for c, crc in known if crc in (v1, v2)), default=0)
        if not result.confidence and 0 < index < last:
            # The first and last tracks can't be shifted without audio from beyond the disc.
            wanted = {crc for _, crc in known}
            result.pressing_shift = find_pressing_shift(
                everything, int(starts[index]), len(frames), wanted, search
            )
        report.tracks.append(result)
    if any(t.pressing_shift is not None for t in report.tracks):
        for t in (report.tracks[0], report.tracks[-1]):
            t.uncheckable = not t.verified
    for result in report.tracks:
        if result.confidence:
            log(f"  track {result.number:2d}: accurately ripped (confidence {result.confidence})")
        elif result.pressing_shift is not None:
            log(
                f"  track {result.number:2d}: matches a different pressing "
                f"(shift {result.pressing_shift:+d} samples)"
            )
        elif result.uncheckable:
            log(f"  track {result.number:2d}: can't be checked (different pressing)")
        else:
            log(f"  track {result.number:2d}: no match")
    return report
