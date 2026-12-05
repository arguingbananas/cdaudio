"""Check ripped tracks against the AccurateRip database.

Implements the published AccurateRip disc ID and v1/v2 track checksums, as also done by
accuraterip-checksum, whipper and arver. A track whose checksum appears in the database
was read exactly as other people's drives read the same disc.
"""

import struct
import subprocess
import sys
import urllib.error
import urllib.request
from array import array
from collections.abc import Callable
from dataclasses import dataclass, field
from itertools import repeat
from operator import mul, rshift
from pathlib import Path

SECTOR_FRAMES = 588
SKIP_FRAMES = 5 * SECTOR_FRAMES  # AccurateRip ignores the disc's first and last 5 sectors
MASK32 = 0xFFFFFFFF
DEFAULT_SEARCH = 10000  # samples either way when looking for a different pressing


class VerifyUnavailable(RuntimeError):
    """Verification can't run (missing ffmpeg, or AccurateRip unreachable)."""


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


# Frames decoded at a time (1 MB of audio). Measured on a 64-minute disc: 2^18 peaks at
# about 33 MB above Python itself and runs faster than larger chunks.
CHUNK_FRAMES = 1 << 18
_WRAP64 = (1 << 64) - 1
# Array type code for unsigned 32-bit words: one stereo 16-bit frame each.
_U32 = next(code for code in "IL" if array(code).itemsize == 4)


def _frames() -> array:
    return array(_U32)


def _python_sums(frames, first_mult: int) -> tuple[int, int, int]:
    """For multipliers m = first_mult, first_mult + 1, ... over `frames` (x), return
    (sum of m*x, sum of (m*x >> 32), sum of x). Callers only use the first modulo 2^64.

    Pure Python, so verify works where numpy can't be installed (such as 32-bit x86).
    """
    products = list(map(mul, frames, range(first_mult, first_mult + len(frames))))
    return sum(products), sum(map(rshift, products, repeat(32))), sum(frames)


def _numpy_sums(frames, first_mult: int) -> tuple[int, int, int]:
    """The same sums as `_python_sums`, several times faster."""
    import numpy as np

    if not len(frames):
        return 0, 0, 0
    x = np.frombuffer(frames, dtype=np.uint32).astype(np.uint64)
    products = x * np.arange(first_mult, first_mult + len(x), dtype=np.uint64)  # < 2^60
    return (
        int(products.sum(dtype=np.uint64)),
        int((products >> np.uint64(32)).sum(dtype=np.uint64)),
        int(x.sum(dtype=np.uint64)),
    )


def _pick_sums():
    """numpy when it's installed (the `verify` extra), otherwise pure Python."""
    try:
        import numpy  # noqa: F401
    except ImportError:
        return _python_sums
    return _numpy_sums


def decode_chunks(path: Path, chunk_frames: int = CHUNK_FRAMES):
    """Decode a track in chunks of stereo 16-bit frames, one 32-bit word per frame.

    Streams from ffmpeg, so a track is never held in memory whole.
    """
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-i", str(path)]
    cmd += ["-f", "s16le", "-acodec", "pcm_s16le", "-ac", "2", "-ar", "44100", "-"]
    try:
        process = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    except FileNotFoundError as exc:
        raise VerifyUnavailable("verifying needs ffmpeg to decode the tracks") from exc
    with process:
        leftover = b""
        while data := process.stdout.read(chunk_frames * 4):
            data = leftover + data
            whole = len(data) - len(data) % 4
            leftover = data[whole:]
            if whole:
                chunk = _frames()
                chunk.frombytes(data[:whole])
                if sys.byteorder == "big":
                    chunk.byteswap()  # ffmpeg wrote little-endian words
                yield chunk
        errors = process.stderr.read().decode(errors="replace").strip()
    if process.returncode:
        raise VerifyUnavailable(f"ffmpeg could not decode {path.name}: {errors}")


def track_checksums(frames, first: bool, last: bool) -> tuple[int, int]:
    """AccurateRip v1 and v2 checksums of one whole track's frames (reference version;
    `verify_tracks` streams instead)."""
    n = len(frames)
    low = SKIP_FRAMES - 1 if first else 1  # lowest multiplier counted
    high = n - SKIP_FRAMES if last else n
    if high < low:
        return 0, 0
    v1, carry, _ = _python_sums(frames[low - 1 : high], low)
    # v2 adds each product's high and low 32-bit halves; the low halves sum to v1.
    return v1 & MASK32, (v1 + carry) & MASK32


@dataclass
class _Scan:
    """What one streaming pass over a track keeps: its checksums, its first and last
    `keep` frames, and two sums the pressing search starts from."""

    n: int
    v1: int
    v2: int
    head: array  # first frames
    tail: array  # last frames
    weighted: int  # sum of (k+1) * x[k] over the track, mod 2^64
    total: int  # sum of x[k] over the track, mod 2^64


def _scan(chunks, first: bool, last: bool, keep: int, sums=_python_sums) -> _Scan:
    start_mult = SKIP_FRAMES - 1 if first else 0
    n = v1 = carry = weighted = total = 0
    head, tail = _frames(), _frames()

    for chunk in chunks:
        # This chunk's multipliers are n+1 ... n+len(chunk). The first track's checksum
        # leaves out those below start_mult, but the pressing search needs them all.
        skip = min(max(start_mult - (n + 1), 0), len(chunk))
        if skip:
            w, _, t = sums(chunk[:skip], n + 1)
            weighted, total = weighted + w, total + t
        w, c, t = sums(chunk[skip:], n + 1 + skip)
        weighted, total = (weighted + w) & _WRAP64, (total + t) & _WRAP64
        v1, carry = (v1 + w) & _WRAP64, (carry + c) & _WRAP64
        if len(head) < keep:
            head += chunk[: keep - len(head)]
        tail = (tail + chunk)[-keep:]
        n += len(chunk)

    if last:
        # Only now is the length known: take back the last 5 sectors (multipliers above
        # n - SKIP_FRAMES), all of which are in the kept tail.
        tail_first = n - len(tail) + 1
        low = max(n - SKIP_FRAMES + 1, start_mult, tail_first)
        w, c, _ = sums(tail[low - tail_first :], low)
        v1, carry = v1 - w, carry - c

    return _Scan(n, v1 & MASK32, (v1 + carry) & MASK32, head, tail, weighted, total)


def _search_shift(scan: _Scan, before, following, wanted: set[int], search: int, sums=_python_sums):
    """Shift (in samples) at which a track has a v1 checksum in `wanted`, or None.

    `before` holds the frames just before the track and `following` those just after it.
    The window starts `search` frames early (as far as `before` allows) and slides
    forward using S(d+1) = S(d) - W(d) + n * x[start+d+n], so each shift costs O(1).
    Only edge frames are needed: the starting sums come from the streaming pass.
    """
    n = scan.n
    back, ahead = min(search, len(before)), min(search, len(following))
    if n < max(back, ahead, 1):
        return None  # can't happen on a real CD: tracks are at least 4 seconds long
    lead = before[len(before) - back :]
    last_frames = scan.tail[len(scan.tail) - back :]
    # Window x[start-back : start-back+n] = lead + track[: n-back].
    s = sums(lead, 1)[0] + scan.weighted + back * scan.total - sums(last_frames, n + 1)[0]
    w = sum(lead) + scan.total - sum(last_frames)
    s, w = s & _WRAP64, w & _WRAP64
    leaving = lead + scan.head[:ahead]  # x[pos] for pos = start-back ...
    arriving = last_frames + following[:ahead]  # x[pos+n]
    for i in range(back + ahead + 1):
        if (s & MASK32) in wanted:
            return i - back
        if i == back + ahead:
            break
        new = arriving[i]
        s = (s - w + n * new) & _WRAP64
        w = (w - leaving[i] + new) & _WRAP64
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
    chunk_frames: int = CHUNK_FRAMES,
) -> VerifyReport:
    """Verify `files` (one per track, in disc order, read-offset corrected) against AccurateRip.

    Tracks are decoded and checked in chunks, so memory use stays small whatever the
    length of the disc. numpy, when installed, makes it several times faster.
    """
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
    sums = _pick_sums()
    if sums is _python_sums:
        log("numpy isn't installed, so checking takes longer (pip install 'cd-ripper[verify]')")

    # One streaming pass per track; keep only each track's edges and the frames before it.
    last = len(files) - 1
    keep = max(search, SKIP_FRAMES)
    scans, befores = [], []
    before = _frames()
    for index, path in enumerate(files):
        scan = _scan(decode_chunks(path, chunk_frames), index == 0, index == last, keep, sums)
        befores.append(before)
        before = before + scan.tail
        before = before[len(before) - min(search, len(before)) :]
        scans.append(scan)

    for index, (path, scan) in enumerate(zip(files, scans, strict=True)):
        result = TrackResult(index + 1, path, scan.v1, scan.v2)
        known = [e[index] for e in entries if index < len(e)]
        result.confidence = max((c for c, crc in known if crc in (scan.v1, scan.v2)), default=0)
        if not result.confidence and 0 < index < last:
            # The first and last tracks can't be shifted without audio from beyond the disc.
            following = _frames()
            for later in scans[index + 1 :]:
                if len(following) >= search:
                    break
                following += later.head
            result.pressing_shift = _search_shift(
                scan, befores[index], following[:search], {crc for _, crc in known}, search, sums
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
