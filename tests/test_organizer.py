from pathlib import Path

from cd_ripper import organizer
from cd_ripper.organizer import (
    _build_target_filename,
    _normalize_track_number,
    _sanitize_title,
)


def test_normalize_track_number():
    assert _normalize_track_number("1/13") == "01"
    assert _normalize_track_number("10") == "10"
    assert _normalize_track_number(" 3 ") == "03"
    assert _normalize_track_number(None) is None


def test_sanitize_title():
    assert _sanitize_title("No / Parachutes") == "No Parachutes"
    assert _sanitize_title("I’m Alive") == "I’m Alive"
    assert _sanitize_title('Track: "Hello"?') == "Track Hello"


def test_sanitize_title_strips_control_characters():
    assert _sanitize_title("a\x00b\nc") == "ab c"


def test_build_target_filename_falls_back_when_title_sanitizes_to_nothing():
    assert _build_target_filename("???", None, "track01.wav") == "track01.wav"
    assert _build_target_filename("???", "01", "track01.wav") == "01 - track01.wav"


def test_build_target_filename_never_starts_with_a_dot():
    assert _build_target_filename(".hack", None, "track01.wav") == "hack.wav"
    assert _build_target_filename("..", None, "track01.wav") == "track01.wav"
    assert _build_target_filename("...And Justice", "01", "x.wav") == "01 - ...And Justice.wav"


def test_build_target_filename():
    assert _build_target_filename("Dizzy", "03", "track03.cdda.wav") == "03 - Dizzy.wav"
    assert _build_target_filename("Angel", None, "track09.cdda.wav") == "Angel.wav"
    assert _build_target_filename(None, "11", "track11.cdda.wav") == "11 - track11.cdda.wav"
    assert _build_target_filename(None, None, "track12.cdda.wav") == "track12.cdda.wav"


def _fake_tags(monkeypatch, tags_by_name):
    """Make organizer.File return plain tag dicts instead of reading real audio."""
    monkeypatch.setattr(organizer, "read_tags", lambda path: dict(tags_by_name[Path(path).name]))


def test_organize_keeps_hostile_tags_inside_organized(tmp_path, monkeypatch):
    rips = tmp_path / "rips"
    rips.mkdir()
    tags = {
        "01.flac": {"artist": "AC/DC", "album": "Back in Black", "tracknumber": "1"},
        "02.flac": {"artist": "../../escaped", "album": "..", "tracknumber": "2"},
        "03.flac": {"artist": "Who?", "album": "Live: 1970", "tracknumber": "3"},
        "04.flac": {},
    }
    for name in tags:
        (rips / name).write_bytes(b"")
    _fake_tags(monkeypatch, tags)

    organizer.organize_rips(rips)

    organized = rips / "organized"
    moved = sorted(p.relative_to(organized).as_posix() for p in organized.rglob("*.flac"))
    assert moved == [
        "-..-escaped/Unknown Album/02 - 02.flac",
        "AC-DC/Back in Black/01 - 01.flac",
        "Unknown Artist/Unknown Album/04.flac",
        "Who/Live 1970/03 - 03.flac",
    ]
    assert not (tmp_path / "escaped").exists()
