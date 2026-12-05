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


# Frames decoded at a time (1 MB of audio). Measured on a 64-minute disc: 2^18 peaks at
# about 33 MB above Python itself and runs faster than larger chunks.
CHUNK_FRAMES = 1 << 18
_WRAP64 = (1 << 64) - 1


def decode_chunks(path: Path, chunk_frames: int = CHUNK_FRAMES):
    """Decode a track in chunks of stereo 16-bit frames, one 32-bit word per frame.

    Streams from ffmpeg, so a track is never held in memory whole.
    """
    np = _numpy()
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
                yield np.frombuffer(data[:whole], dtype="<u4").astype(np.uint64)
        errors = process.stderr.read().decode(errors="replace").strip()
    if process.returncode:
        raise VerifyUnavailable(f"ffmpeg could not decode {path.name}: {errors}")


def track_checksums(frames, first: bool, last: bool) -> tuple[int, int]:
    """AccurateRip v1 and v2 checksums of one whole track's frames (reference version)."""
    np = _numpy()
    n = len(frames)
    mult = np.arange(1, n + 1, dtype=np.uint64)
    keep = (mult >= (SKIP_FRAMES - 1 if first else 0)) & (mult <= (n - SKIP_FRAMES if last else n))
    product = frames[keep] * mult[keep]  # < 2^60, so exact in uint64
    v1 = int(product.sum(dtype=np.uint64)) & MASK32
    high = int((product >> np.uint64(32)).sum(dtype=np.uint64))
    low = int((product & np.uint64(MASK32)).sum(dtype=np.uint64))
    return v1, (high + low) & MASK32


@dataclass
class _Scan:
    """What one streaming pass over a track keeps: its checksums, its first and last
    `keep` frames, and two sums the pressing search starts from."""

    n: int
    v1: int
    v2: int
    head: object  # first frames (numpy array)
    tail: object  # last frames
    weighted: int  # sum of (k+1) * x[k] over the track, mod 2^64
    total: int  # sum of x[k] over the track, mod 2^64


def _scan(chunks, first: bool, last: bool, keep: int) -> _Scan:
    np = _numpy()
    u64 = np.uint64
    start_mult = SKIP_FRAMES - 1 if first else 0
    n = v1 = high = low = weighted = total = 0
    heads, head_len = [], 0
    tail = np.empty(0, dtype=u64)

    def add(products, sign=1):
        nonlocal v1, high, low
        v1 += sign * int(products.sum(dtype=u64))
        high += sign * int((products >> u64(32)).sum(dtype=u64))
        low += sign * int((products & u64(MASK32)).sum(dtype=u64))

    for chunk in chunks:
        mult = np.arange(n + 1, n + 1 + len(chunk), dtype=u64)
        products = chunk * mult
        weighted = (weighted + int(products.sum(dtype=u64))) & _WRAP64
        total = (total + int(chunk.sum(dtype=u64))) & _WRAP64
        add(products[mult >= start_mult] if first else products)
        if head_len < keep:
            heads.append(chunk[: keep - head_len])
            head_len += len(heads[-1])
        tail = np.concatenate((tail, chunk))[-keep:]
        n += len(chunk)

    if last:
        # Only now is the length known: take back the last 5 sectors (multipliers above
        # n - SKIP_FRAMES), all of which are in the kept tail.
        mult = np.arange(n - len(tail) + 1, n + 1, dtype=u64)
        drop = (mult > n - SKIP_FRAMES) & (mult >= start_mult)
        add(tail[drop] * mult[drop], sign=-1)

    head = np.concatenate(heads) if heads else np.empty(0, dtype=u64)
    return _Scan(n, v1 & MASK32, (high + low) & MASK32, head, tail, weighted, total)


def _search_shift(scan: _Scan, before, following, wanted: set[int], search: int):
    """Shift (in samples) at which a track has a v1 checksum in `wanted`, or None.

    `before` holds the frames just before the track and `following` those just after it.
    The window starts `search` frames early (as far as `before` allows) and slides
    forward using S(d+1) = S(d) - W(d) + n * x[start+d+n], so each shift costs O(1).
    Only edge frames are needed: the starting sums come from the streaming pass.
    """
    np = _numpy()
    u64 = np.uint64
    n = scan.n
    back, ahead = min(search, len(before)), min(search, len(following))
    if n < max(back, ahead, 1):
        return None  # can't happen on a real CD: tracks are at least 4 seconds long
    lead = before[len(before) - back :] if back else np.empty(0, dtype=u64)
    last_frames = scan.tail[len(scan.tail) - back :] if back else np.empty(0, dtype=u64)
    # Window x[start-back : start-back+n] = lead + track[: n-back].
    s = int((lead * np.arange(1, back + 1, dtype=u64)).sum(dtype=u64))
    s += scan.weighted + back * scan.total
    s -= int((last_frames * np.arange(n + 1, n + back + 1, dtype=u64)).sum(dtype=u64))
    w = int(lead.sum(dtype=u64)) + scan.total - int(last_frames.sum(dtype=u64))
    s, w = s & _WRAP64, w & _WRAP64
    leaving = np.concatenate((lead, scan.head[:ahead]))  # x[pos] for pos = start-back ...
    arriving = np.concatenate((last_frames, following[:ahead]))  # x[pos+n]
    for i in range(back + ahead + 1):
        if (s & MASK32) in wanted:
            return i - back
        if i == back + ahead:
            break
        new = int(arriving[i])
        s = (s - w + n * new) & _WRAP64
        w = (w - int(leaving[i]) + new) & _WRAP64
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
    length of the disc.
    """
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

    # One streaming pass per track; keep only each track's edges and the frames before it.
    last = len(files) - 1
    keep = max(search, SKIP_FRAMES)
    scans, befores = [], []
    before = np.empty(0, dtype=np.uint64)
    for index, path in enumerate(files):
        scan = _scan(decode_chunks(path, chunk_frames), index == 0, index == last, keep)
        befores.append(before)
        before = np.concatenate((before, scan.tail))
        before = before[len(before) - min(search, len(before)) :]
        scans.append(scan)

    for index, (path, scan) in enumerate(zip(files, scans, strict=True)):
        result = TrackResult(index + 1, path, scan.v1, scan.v2)
        known = [e[index] for e in entries if index < len(e)]
        result.confidence = max((c for c, crc in known if crc in (scan.v1, scan.v2)), default=0)
        if not result.confidence and 0 < index < last:
            # The first and last tracks can't be shifted without audio from beyond the disc.
            following = np.concatenate([s.head for s in scans[index + 1 :]] or [before[:0]])
            result.pressing_shift = _search_shift(
                scan, befores[index], following[:search], {crc for _, crc in known}, search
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
