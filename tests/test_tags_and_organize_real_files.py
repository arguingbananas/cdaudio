"""Real audio files: tags written by rip's writer are read back by organize, for every format."""

import shutil
import subprocess
import wave
from pathlib import Path

import pytest
from mutagen import MutagenError

from cd_ripper.organizer import organize_rips
from cd_ripper.tags import read_tags, write_tags

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")

ALL_TAGS = {
    "title": "Grace Kelly",
    "artist": "MIKA",
    "albumartist": "Various Artists",
    "album": "Saturday Sessions",
    "date": "2007",
    "genre": "Live",
    "tracknumber": "1/22",
    "discnumber": "2/2",
}


def _make_audio(path: Path) -> Path:
    """Write a short silent file in the format given by `path`'s extension."""
    path.parent.mkdir(parents=True, exist_ok=True)
    wav = path if path.suffix == ".wav" else path.with_suffix(".src.wav")
    with wave.open(str(wav), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(44100)
        w.writeframes(b"\0\0\0\0" * 4410)
    if wav != path:
        subprocess.run(
            ["ffmpeg", "-loglevel", "error", "-y", "-i", str(wav), str(path)], check=True
        )
        wav.unlink()
    return path


@pytest.mark.parametrize(
    "ext",
    [".wav", pytest.param(".flac", marks=needs_ffmpeg), pytest.param(".mp3", marks=needs_ffmpeg)],
)
def test_tags_round_trip(tmp_path, ext):
    path = _make_audio(tmp_path / f"track{ext}")

    write_tags(path, ALL_TAGS)

    tags = read_tags(path)
    tags.pop("encoder", None)
    assert tags == ALL_TAGS


def test_untagged_wav_reads_as_no_tags(tmp_path):
    assert read_tags(_make_audio(tmp_path / "plain.wav")) == {}


def test_not_audio_at_all(tmp_path):
    notes = tmp_path / "notes.flac"
    notes.write_text("not audio")
    with pytest.raises(MutagenError):
        read_tags(notes)


def _tagged(path: Path, **tags) -> Path:
    _make_audio(path)
    write_tags(path, tags)
    return path


def _tree(root: Path) -> list[str]:
    return sorted(p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file())


def test_organize_files_real_wavs_from_subfolders_by_their_tags(tmp_path):
    rips = tmp_path / "rips"
    # What `rip` produces for disc 2 of a compilation, already in Artist/Album/.
    _tagged(
        rips / "Various Artists" / "Saturday Sessions" / "2-01 - Grace Kelly.wav",
        title="Grace Kelly",
        artist="MIKA",
        albumartist="Various Artists",
        album="Saturday Sessions",
        tracknumber="1/22",
        discnumber="2/2",
    )
    _tagged(
        rips / "Various Artists" / "Saturday Sessions" / "2-02 - Lost Cause.wav",
        title="Lost Cause",
        artist="Beck",
        albumartist="Various Artists",
        album="Saturday Sessions",
        tracknumber="2/22",
        discnumber="2/2",
    )
    # A single-disc album sitting at the top level, and an untagged file nested deeper.
    _tagged(rips / "03.wav", title="Song", artist="Band", album="Album", tracknumber="3/9")
    _make_audio(rips / "misc" / "deeper" / "mystery.wav")
    (rips / "misc" / "notes.txt").write_text("keep me")

    lines = []
    report = organize_rips(rips, log=lines.append)

    assert report.ok, report.skipped
    assert _tree(rips) == [
        "misc/notes.txt",
        "organized/Band/Album/03 - Song.wav",
        "organized/Unknown Artist/Unknown Album/mystery.wav",
        "organized/Various Artists/Saturday Sessions/2-01 - Grace Kelly.wav",
        "organized/Various Artists/Saturday Sessions/2-02 - Lost Cause.wav",
    ]
    assert (
        "  misc/deeper/mystery.wav -> organized/Unknown Artist/Unknown Album/mystery.wav" in lines
    )
    # Emptied folders are gone; the one still holding notes.txt stays.
    assert not (rips / "Various Artists").exists()
    assert not (rips / "misc" / "deeper").exists()
    assert (rips / "misc").is_dir()

    # A second run leaves organized/ alone.
    again = organize_rips(rips)
    assert again.moved == [] and again.skipped == []


@needs_ffmpeg
def test_organize_reads_real_flac_and_mp3_tags(tmp_path):
    rips = tmp_path / "rips"
    _tagged(rips / "a.flac", title="One", artist="Band", album="Album", tracknumber="1")
    _tagged(rips / "sub" / "b.mp3", title="Two", artist="Band", album="Album", tracknumber="2/10")

    report = organize_rips(rips)

    assert report.ok, report.skipped
    assert _tree(rips / "organized") == [
        "Band/Album/01 - One.flac",
        "Band/Album/02 - Two.mp3",
    ]
