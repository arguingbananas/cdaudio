import random
import struct
import sys
import wave
from array import array
from itertools import accumulate
from pathlib import Path

import pytest
from click.testing import CliRunner

from cd_ripper import accuraterip, cli
from cd_ripper.accuraterip import (
    DiscId,
    disc_id,
    freedb_id,
    parse_entries,
    parse_toc,
    track_checksums,
    verify_tracks,
)
from cd_ripper.cli import main
from cd_ripper.metadata import Disc
from cd_ripper.tags import write_tags

U32 = accuraterip._U32


@pytest.fixture(autouse=True, params=["python", "numpy"])
def sums(request, monkeypatch):
    """Run every test with the pure-Python checksums and again with numpy's."""
    if request.param == "numpy":
        pytest.importorskip("numpy", reason="the numpy path needs the verify extra")
        chosen = accuraterip._numpy_sums
    else:
        chosen = accuraterip._python_sums
    monkeypatch.setattr(accuraterip, "_pick_sums", lambda: chosen)
    return chosen


# Tables of contents of two real CDs, and the IDs AccurateRip recognised them by.
MOZART_TOC = "1 10 288182 182 23657 45632 85982 108407 130532 158057 181157 211907 250457"
GROBAN_TOC = "1 8 167625 150 21112 43135 63140 81317 102665 125780 146087"


@pytest.mark.parametrize(
    ("toc", "expected", "cddb"),
    [
        (MOZART_TOC, DiscId(10, 0x00169F06, 0x00B6D0ED, 0x780F000A), "780f000a"),
        (GROBAN_TOC, DiscId(8, 0x000B705D, 0x004C433A, 0x7408B908), "7408b908"),
    ],
)
def test_disc_ids_of_real_discs(toc, expected, cddb):
    offsets, leadout = parse_toc(toc)
    assert disc_id(offsets, leadout) == expected
    assert f"{freedb_id(offsets, leadout):08x}" == cddb


def test_database_url():
    offsets, leadout = parse_toc(GROBAN_TOC)
    assert disc_id(offsets, leadout).url == (
        "http://www.accuraterip.com/accuraterip/d/5/0/dBAR-008-000b705d-004c433a-7408b908.bin"
    )


def test_parse_toc_rejects_inconsistent_input():
    with pytest.raises(ValueError, match="offsets for tracks"):
        parse_toc("1 3 1000 150 400")


def _entry(crcs, confidence=5):
    body = struct.pack("<BIII", len(crcs), 1, 2, 3)
    return body + b"".join(struct.pack("<BII", confidence, crc, 0) for crc in crcs)


def test_parse_entries_reads_every_pressing():
    data = _entry([0x11, 0x22], confidence=7) + _entry([0x33, 0x44], confidence=2)
    assert parse_entries(data) == [[(7, 0x11), (7, 0x22)], [(2, 0x33), (2, 0x44)]]


def _reference(frames, first, last):
    """Straightforward, slow version of the AccurateRip algorithm to check the fast one."""
    n, v1, hi, lo = len(frames), 0, 0, 0
    start = 5 * 588 - 1 if first else 0
    end = n - 5 * 588 if last else n
    for mult, sample in enumerate(frames, start=1):
        if start <= mult <= end:
            v1 += mult * sample
            product = mult * sample
            hi += product >> 32
            lo += product & 0xFFFFFFFF
    return v1 & 0xFFFFFFFF, (hi + lo) & 0xFFFFFFFF


@pytest.mark.parametrize(
    ("first", "last"), [(False, False), (True, False), (False, True), (True, True)]
)
def test_checksums_match_the_reference_algorithm(first, last):
    rng = random.Random(7)  # noqa: S311 - reproducible test data, not cryptography
    samples = [rng.getrandbits(32) for _ in range(7000)]
    assert track_checksums(array(U32, samples), first, last) == _reference(samples, first, last)


def test_both_ways_of_summing_agree():
    np = pytest.importorskip("numpy")  # noqa: F841 - only needed by _numpy_sums
    frames = _frames(5000, 9)
    for start, stop, mult in ((0, 5000, 1), (17, 4000, 2939), (0, 0, 1), (100, 101, 10**8)):
        python = accuraterip._python_sums(frames[start:stop], mult)
        fast = accuraterip._numpy_sums(frames[start:stop], mult)
        assert fast[0] == python[0] & (2**64 - 1)  # numpy's first sum wraps at 2^64
        assert fast[1:] == python[1:]


def test_without_numpy_verify_uses_pure_python(monkeypatch):
    monkeypatch.undo()  # the real _pick_sums
    monkeypatch.setitem(sys.modules, "numpy", None)
    assert accuraterip._pick_sums() is accuraterip._python_sums


def _frames(count, seed):
    rng = random.Random(seed)  # noqa: S311 - reproducible test data, not cryptography
    return array(U32, [rng.getrandbits(32) for _ in range(count)])


def _whole_disc_shift(everything, start, length, wanted, search):
    """The original whole-disc pressing search, kept as the yardstick for the streaming one.
    Recomputes every window with numpy (pure Python would take minutes)."""
    np = pytest.importorskip("numpy")
    frames = np.frombuffer(everything, dtype=np.uint32).astype(np.uint64)
    mult = np.arange(1, length + 1, dtype=np.uint64)
    lo = max(start - search, 0)
    hi = min(start + search, len(everything) - length)
    if hi < lo:
        return None
    for pos in range(lo, hi + 1):
        v1 = int((frames[pos : pos + length] * mult).sum(dtype=np.uint64)) & 0xFFFFFFFF
        if v1 in wanted:
            return pos - start
    return None


def _disc(lengths, seed=3):
    """Three fake tracks, their decoded frames and a matching table of contents."""
    tracks = [_frames(n, seed + i) for i, n in enumerate(lengths)]
    offsets, pos = [], 150
    for n in lengths:
        offsets.append(pos)
        pos += n // 588
    return tracks, offsets, pos


def _patch_decode(monkeypatch, tracks, chunk=777):
    """Feed each fake track to verify in odd-sized chunks, as decode_chunks would."""
    files = [Path(f"/rip/{i + 1:02d}.flac") for i in range(len(tracks))]
    by_path = dict(zip(files, tracks, strict=True))

    def decode_chunks(path, chunk_frames):
        frames = by_path[path]
        for i in range(0, len(frames), chunk):
            yield frames[i : i + chunk]

    monkeypatch.setattr(accuraterip, "decode_chunks", decode_chunks)
    return files


def test_verify_accurate_and_different_pressing(monkeypatch):
    lengths = [588 * 20, 588 * 30, 588 * 20]
    tracks, offsets, leadout = _disc(lengths)
    files = _patch_decode(monkeypatch, tracks)
    everything = sum(tracks, array(U32))
    sums = [track_checksums(t, i == 0, i == 2) for i, t in enumerate(tracks)]
    # Track 2 is only known from a pressing whose audio sits 100 samples later.
    shifted, _ = track_checksums(everything[588 * 20 + 100 : 588 * 50 + 100], False, False)
    entries = [[(12, sums[0][1]), (3, shifted), (12, sums[2][0])]]
    lines = []

    report = verify_tracks(offsets, leadout, files, fetch=lambda d: entries, log=lines.append)

    assert report.ok
    assert [(t.confidence, t.pressing_shift) for t in report.tracks] == [
        (12, None),
        (0, 100),
        (12, None),
    ]
    assert report.summary() == "2 of 3 tracks accurately ripped, 1 matching a different pressing."
    assert "  track  2: matches a different pressing (shift +100 samples)" in lines


def test_verify_reports_a_bad_track(monkeypatch):
    tracks, offsets, leadout = _disc([588 * 20, 588 * 30, 588 * 20])
    files = _patch_decode(monkeypatch, tracks)
    sums = [track_checksums(t, i == 0, i == 2) for i, t in enumerate(tracks)]
    entries = [[(5, sums[0][1]), (5, 0xDEADBEEF), (5, sums[2][1])]]

    report = verify_tracks(offsets, leadout, files, fetch=lambda d: entries, search=50)

    assert not report.ok
    assert [t.verified for t in report.tracks] == [True, False, True]


def test_verify_when_the_disc_is_unknown(monkeypatch):
    tracks, offsets, leadout = _disc([588 * 20, 588 * 20, 588 * 20])
    files = _patch_decode(monkeypatch, tracks)

    report = verify_tracks(offsets, leadout, files, fetch=lambda d: [])

    assert not report.in_database and not report.ok
    assert "is not in AccurateRip" in report.summary()


def test_verify_needs_one_file_per_track(monkeypatch):
    tracks, offsets, leadout = _disc([588 * 20, 588 * 20])
    with pytest.raises(ValueError, match="2 tracks but 1 files"):
        verify_tracks(offsets, leadout, [Path("/rip/01.flac")], fetch=lambda d: [])


def test_verify_says_when_it_runs_without_numpy(monkeypatch, sums):
    tracks, offsets, leadout = _disc([588 * 20, 588 * 20, 588 * 20])
    files = _patch_decode(monkeypatch, tracks)
    lines = []

    verify_tracks(offsets, leadout, files, fetch=lambda d: [[(1, 0)] * 3], log=lines.append)

    hint = "numpy isn't installed, so checking takes longer (pip install 'cd-ripper[verify]')"
    assert (hint in lines) == (sums is accuraterip._python_sums)


# --- CLI, with real WAV files decoded by ffmpeg ---------------------------------------


def _write_wav(path: Path, frames) -> None:
    with wave.open(str(path), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(44100)
        data = array(U32, frames)
        if sys.byteorder == "big":
            data.byteswap()  # WAV is little-endian
        w.writeframes(data.tobytes())


@pytest.fixture
def album(tmp_path, monkeypatch):
    tracks, offsets, leadout = _disc([588 * 12, 588 * 15, 588 * 12], seed=11)
    folder = tmp_path / "Artist" / "Album"
    folder.mkdir(parents=True)
    for i, frames in enumerate(tracks, start=1):
        path = folder / f"{i:02d} - Song.wav"
        _write_wav(path, frames)
        write_tags(path, {"tracknumber": f"{i}/3"})
    toc = f"1 3 {leadout} " + " ".join(map(str, offsets))
    monkeypatch.setattr(cli, "read_disc", lambda drive: Disc("id-", toc, 3))
    sums = [track_checksums(t, i == 0, i == 2) for i, t in enumerate(tracks)]
    return folder, sums


@pytest.mark.skipif(__import__("shutil").which("ffmpeg") is None, reason="needs ffmpeg")
def test_cli_verify_exit_codes(album, monkeypatch):
    folder, sums = album
    runner = CliRunner()

    monkeypatch.setattr(accuraterip, "fetch_entries", lambda d: [[(9, s[1]) for s in sums]])
    good = runner.invoke(main, ["verify", str(folder), "--drive", "/dev/sr0"])
    assert good.exit_code == 0, good.output
    assert "3 of 3 tracks accurately ripped." in good.output

    monkeypatch.setattr(accuraterip, "fetch_entries", lambda d: [[(9, 1), (9, 2), (9, 3)]])
    bad = runner.invoke(main, ["verify", str(folder)])
    assert bad.exit_code == 1, bad.output

    monkeypatch.setattr(accuraterip, "fetch_entries", lambda d: [])
    unknown = runner.invoke(main, ["verify", str(folder)])
    assert unknown.exit_code == 2
    assert "not in AccurateRip" in unknown.output


def test_cli_verify_asks_which_disc_of_a_set(album):
    folder, _ = album
    write_tags(next(folder.glob("01*.wav")), {"discnumber": "2/2"})

    result = CliRunner().invoke(main, ["verify", str(folder)])

    assert result.exit_code == 1
    assert "choose one with --disc" in result.output


def test_edge_tracks_of_a_different_pressing_are_uncheckable_not_failed(monkeypatch):
    tracks, offsets, leadout = _disc([588 * 20, 588 * 30, 588 * 20])
    files = _patch_decode(monkeypatch, tracks)
    everything = sum(tracks, array(U32))
    shifted, _ = track_checksums(everything[588 * 20 + 100 : 588 * 50 + 100], False, False)
    entries = [[(4, 0x1), (4, shifted), (4, 0x2)]]  # edges don't match at all
    lines = []

    report = verify_tracks(offsets, leadout, files, fetch=lambda d: entries, log=lines.append)

    assert report.ok
    assert [t.uncheckable for t in report.tracks] == [True, False, True]
    assert "  track  1: can't be checked (different pressing)" in lines
    assert report.summary() == (
        "0 of 3 tracks accurately ripped, 1 matching a different pressing, "
        "2 at the disc's edges that can't be checked against it."
    )


def test_edge_tracks_count_as_failed_when_nothing_matched_a_pressing(monkeypatch):
    tracks, offsets, leadout = _disc([588 * 20, 588 * 30, 588 * 20])
    files = _patch_decode(monkeypatch, tracks)

    report = verify_tracks(
        offsets, leadout, files, fetch=lambda d: [[(4, 1), (4, 2), (4, 3)]], search=50
    )

    assert not report.ok
    assert not any(t.uncheckable for t in report.tracks)


# --- streaming matches the whole-disc computation ---------------------------------------

LENGTHS = [588 * 9, 588 * 11, 588 * 10, 588 * 8]  # longer than the skip windows


def _shifted_disc(shift):
    tracks, offsets, leadout = _disc(LENGTHS, seed=21)
    everything = sum(tracks, array(U32))
    starts = list(accumulate([0] + LENGTHS))
    whole = [track_checksums(t, i == 0, i == 3) for i, t in enumerate(tracks)]
    # The database knows tracks 1 and 4 directly, and tracks 2 and 3 only at `shift`.
    shifted = [
        track_checksums(
            everything[starts[i] + shift : starts[i] + shift + LENGTHS[i]], False, False
        )[0]
        for i in (1, 2)
    ]
    entries = [[(5, whole[0][1]), (5, shifted[0]), (5, shifted[1]), (5, whole[3][0])]]
    return tracks, offsets, leadout, everything, starts, whole, shifted, entries


@pytest.mark.parametrize("chunk", [7, 588, 777, 5000, 1 << 20])
@pytest.mark.parametrize("shift", [-1200, -1, 1, 37, 1500])  # 0 is a direct match
def test_streaming_matches_whole_disc(monkeypatch, chunk, shift):
    tracks, offsets, leadout, _, _, whole, _, entries = _shifted_disc(shift)
    files = _patch_decode(monkeypatch, tracks, chunk=chunk)

    report = verify_tracks(offsets, leadout, files, fetch=lambda d: entries, search=2000)

    assert [(t.v1, t.v2) for t in report.tracks] == whole
    assert [t.pressing_shift for t in report.tracks] == [None, shift, shift, None]
    assert report.ok


@pytest.mark.parametrize("shift", [-1200, 37, 1500])
def test_the_whole_disc_reference_agrees(shift):
    _, _, _, everything, starts, _, shifted, _ = _shifted_disc(shift)
    for i in (1, 2):
        assert _whole_disc_shift(everything, starts[i], LENGTHS[i], {shifted[i - 1]}, 2000) == shift


def test_streaming_reports_no_shift_when_none_matches(monkeypatch):
    lengths = [588 * 9, 588 * 11, 588 * 9]
    tracks, offsets, leadout = _disc(lengths, seed=5)
    files = _patch_decode(monkeypatch, tracks, chunk=1000)

    report = verify_tracks(
        offsets, leadout, files, fetch=lambda d: [[(5, 1), (5, 2), (5, 3)]], search=300
    )

    assert report.tracks[1].pressing_shift is None
    assert _whole_disc_shift(sum(tracks, array(U32)), lengths[0], lengths[1], {2}, 300) is None


@pytest.mark.parametrize("track_seconds", [20, 80])
def test_streaming_memory_does_not_grow_with_the_disc(monkeypatch, sums, track_seconds):
    """Peak memory stays near one chunk, however long the tracks are."""
    import tracemalloc

    if sums is accuraterip._python_sums:
        track_seconds //= 10  # tracemalloc slows pure Python a lot; still several chunks
    n = 44100 * track_seconds
    chunk = 1 << 16

    def decode_chunks(path, chunk_frames):
        for start in range(0, n, chunk):
            yield array(U32, [int(path.stem)]) * min(chunk, n - start)

    monkeypatch.setattr(accuraterip, "decode_chunks", decode_chunks)
    offsets = [150 + i * (n // 588) for i in range(4)]
    files = [Path(f"/rip/{i + 1:02d}.flac") for i in range(4)]

    tracemalloc.start()
    # Nothing matches, so the pressing search runs too (a small window keeps it quick).
    verify_tracks(
        offsets, offsets[-1] + n // 588, files, fetch=lambda d: [[(1, 0)] * 4], search=1000
    )
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    # Holding the whole disc as uint64 would take 27 or 108 MiB.
    assert peak < 6 * 2**20, f"peak {peak / 2**20:.1f} MiB"
