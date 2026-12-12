import math
import shutil
import subprocess
import wave
from pathlib import Path

import mutagen
import pytest
from mutagen.wave import WAVE

from cd_ripper import ripper
from cd_ripper.metadata import Track


def _write_silent_wav(path: Path):
    with wave.open(str(path), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(44100)
        w.writeframes(b"\0\0\0\0" * 441)


@pytest.fixture
def fake_cdparanoia(monkeypatch):
    """Pretend to rip a 3-track disc: write trackNN.cdda.wav files into cdparanoia's cwd."""

    def run(cmd, check, cwd=None, **kwargs):
        assert cmd[0] == "cdparanoia"
        for n in (1, 2, 3):
            _write_silent_wav(Path(cwd) / f"track{n:02d}.cdda.wav")

    monkeypatch.setattr(ripper.subprocess, "run", run)
    monkeypatch.setattr(ripper, "_check_tool", lambda name: None)


def _tags(path: Path) -> dict[str, str]:
    audio = WAVE(path)
    return {frame_id: str(frame) for frame_id, frame in audio.tags.items()}


def _metadata(**overrides):
    tracks = {
        1: Track(1, "Grace Kelly", "MIKA"),
        2: Track(2, "What/Ever?", "The Feeling"),
        3: Track(3, "Lost Cause", "Beck"),
    }
    base = {
        "artist": "Various Artists",
        "album": "Saturday Sessions",
        "year": "2007",
        "genre": "",
        "artist_override": False,
        "tracks": tracks,
    }
    return base | overrides


def test_rip_names_tags_and_files_tracks_from_the_release(tmp_path, fake_cdparanoia):
    ripper.rip_cd("/dev/cdrom", tmp_path, "wav", _metadata())

    album_dir = tmp_path / "Various Artists" / "Saturday Sessions"
    assert sorted(p.name for p in album_dir.iterdir()) == [
        "01 - Grace Kelly.wav",
        "02 - WhatEver.wav",
        "03 - Lost Cause.wav",
    ]
    tags = _tags(album_dir / "01 - Grace Kelly.wav")
    assert tags == {
        "TIT2": "Grace Kelly",
        "TPE1": "MIKA",
        "TPE2": "Various Artists",
        "TALB": "Saturday Sessions",
        "TDRC": "2007",
        "TRCK": "1/3",
    }
    assert not any(p.name.startswith("_tmp") for p in tmp_path.iterdir())


def test_artist_override_applies_to_every_track(tmp_path, fake_cdparanoia):
    ripper.rip_cd("/dev/cdrom", tmp_path, "wav", _metadata(artist="DJ Mix", artist_override=True))

    album_dir = tmp_path / "DJ Mix" / "Saturday Sessions"
    for wav in album_dir.iterdir():
        assert _tags(wav)["TPE1"] == "DJ Mix"


def test_rip_without_release_keeps_numbered_names(tmp_path, fake_cdparanoia):
    ripper.rip_cd("/dev/cdrom", tmp_path, "wav", {"artist": "", "album": "", "tracks": {}})

    assert sorted(p.name for p in tmp_path.glob("*.wav")) == ["01.wav", "02.wav", "03.wav"]
    assert _tags(tmp_path / "02.wav") == {"TRCK": "2/3"}


def test_rip_only_moves_files_from_this_rip(tmp_path, fake_cdparanoia):
    earlier = tmp_path / "earlier rip.wav"
    _write_silent_wav(earlier)

    ripper.rip_cd("/dev/cdrom", tmp_path, "wav", _metadata())

    assert earlier.exists()
    assert len(list((tmp_path / "Various Artists" / "Saturday Sessions").iterdir())) == 3


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
@pytest.mark.parametrize("format", ["flac", "mp3"])
def test_rip_encodes_and_tags_flac_and_mp3(tmp_path, monkeypatch, format):
    real_run = subprocess.run

    def run(cmd, check, cwd=None, **kwargs):
        if cmd[0] == "cdparanoia":
            for n in (1, 2, 3):
                _write_silent_wav(Path(cwd) / f"track{n:02d}.cdda.wav")
            return None
        return real_run([*cmd[:1], "-loglevel", "error", *cmd[1:]], check=check, **kwargs)

    monkeypatch.setattr(ripper.subprocess, "run", run)
    monkeypatch.setattr(ripper, "_check_tool", lambda name: None)

    ripper.rip_cd(
        "/dev/cdrom", tmp_path, format, _metadata(genre="Live", disc_number=1, disc_count=2)
    )

    path = tmp_path / "Various Artists" / "Saturday Sessions" / f"1-02 - WhatEver.{format}"
    audio = mutagen.File(path, easy=True)
    assert {key: audio[key][0] for key in audio} == {
        "title": "What/Ever?",
        "artist": "The Feeling",
        "albumartist": "Various Artists",
        "album": "Saturday Sessions",
        "date": "2007",
        "genre": "Live",
        "tracknumber": "2/3",
        "discnumber": "1/2",
    } | ({"encoder": audio["encoder"][0]} if "encoder" in audio else {})


def test_multi_disc_sets_get_disc_numbers_and_prefixed_names(tmp_path, fake_cdparanoia):
    ripper.rip_cd("/dev/cdrom", tmp_path, "wav", _metadata(disc_number=2, disc_count=2))

    album_dir = tmp_path / "Various Artists" / "Saturday Sessions"
    assert sorted(p.name for p in album_dir.iterdir()) == [
        "2-01 - Grace Kelly.wav",
        "2-02 - WhatEver.wav",
        "2-03 - Lost Cause.wav",
    ]
    assert _tags(album_dir / "2-01 - Grace Kelly.wav")["TPOS"] == "2/2"


@pytest.mark.parametrize(
    ("format", "quality", "encoder_args"),
    [
        ("mp3", None, ["-codec:a", "libmp3lame", "-q:a", "2"]),
        ("mp3", 0, ["-codec:a", "libmp3lame", "-q:a", "0"]),
        ("flac", None, []),
    ],
)
def test_ffmpeg_gets_the_encoder_settings(tmp_path, monkeypatch, format, quality, encoder_args):
    commands = []

    def run(cmd, check, cwd=None, **kwargs):
        commands.append(cmd)
        if cmd[0] == "cdparanoia":
            _write_silent_wav(Path(cwd) / "track01.cdda.wav")
        else:
            Path(cmd[-1]).write_bytes(b"")

    monkeypatch.setattr(ripper.subprocess, "run", run)
    monkeypatch.setattr(ripper, "_check_tool", lambda name: None)
    monkeypatch.setattr(ripper, "write_tags", lambda path, tags: None)

    kwargs = {} if quality is None else {"mp3_quality": quality}
    ripper.rip_cd("/dev/cdrom", tmp_path, format, {"tracks": {}}, **kwargs)

    ffmpeg = commands[1]
    i = ffmpeg.index("-i")
    assert ffmpeg[0] == "ffmpeg" and "-y" in ffmpeg[:i]
    assert ffmpeg[ffmpeg.index("-loglevel") : ffmpeg.index("-loglevel") + 2] == [
        "-loglevel",
        "error",
    ]
    assert "-nostats" in ffmpeg[:i] and "-hide_banner" in ffmpeg[:i]
    assert ffmpeg[i + 2 : -1] == encoder_args
    assert ffmpeg[-1] == str(tmp_path / f"01.{format}")


def test_external_tools_get_absolute_paths(tmp_path, monkeypatch):
    commands = []

    def run(cmd, check, cwd=None, **kwargs):
        commands.append(cmd)
        if cmd[0] == "cdparanoia":
            _write_silent_wav(Path(cwd) / "track01.cdda.wav")
        else:
            Path(cmd[-1]).write_bytes(b"")

    monkeypatch.setattr(ripper.subprocess, "run", run)
    monkeypatch.setattr(ripper, "_check_tool", lambda name: None)
    monkeypatch.setattr(ripper, "write_tags", lambda path, tags: None)
    monkeypatch.chdir(tmp_path)

    ripper.rip_cd("/dev/cdrom", Path("-out"), "flac", {"tracks": {}})

    ffmpeg = commands[1]
    source = ffmpeg[ffmpeg.index("-i") + 1]
    assert Path(source).is_absolute() and Path(ffmpeg[-1]).is_absolute()
    assert (tmp_path / "-out" / "01.flac").exists()


def test_gap_before_track_one_is_not_ripped_as_a_track(tmp_path, monkeypatch):
    """Real discs can start track 1 a few sectors in; cdparanoia saves that gap as track00."""
    commands = []

    def run(cmd, check, cwd=None, **kwargs):
        commands.append(cmd)
        for n in (0, 1, 2):  # what cdparanoia -B writes when given no span
            _write_silent_wav(Path(cwd) / f"track{n:02d}.cdda.wav")

    monkeypatch.setattr(ripper.subprocess, "run", run)
    monkeypatch.setattr(ripper, "_check_tool", lambda name: None)

    ripper.rip_cd("/dev/cdrom", tmp_path, "wav", {"tracks": {}})

    assert commands[0][-1] == "1-"
    assert sorted(p.name for p in tmp_path.glob("*.wav")) == ["01.wav", "02.wav"]
    assert _tags(tmp_path / "01.wav")["TRCK"] == "1/2"
    assert not any(p.name.startswith("_tmp") for p in tmp_path.iterdir())


def _recording_cdparanoia(monkeypatch, commands, temp_dirs):
    def run(cmd, check, cwd=None, **kwargs):
        commands.append(cmd)
        if cmd[0] == "cdparanoia":
            temp_dirs.append(Path(cwd))
            _write_silent_wav(Path(cwd) / "track01.cdda.wav")

    monkeypatch.setattr(ripper.subprocess, "run", run)
    monkeypatch.setattr(ripper, "_check_tool", lambda name: None)


def test_read_offset_is_passed_to_cdparanoia(tmp_path, monkeypatch):
    commands, temp_dirs = [], []
    _recording_cdparanoia(monkeypatch, commands, temp_dirs)

    ripper.rip_cd("/dev/sr1", tmp_path / "a", "wav", {"tracks": {}}, read_offset=48)
    ripper.rip_cd("/dev/sr1", tmp_path / "b", "wav", {"tracks": {}}, read_offset=-6)
    ripper.rip_cd("/dev/sr1", tmp_path / "c", "wav", {"tracks": {}})

    assert commands[0] == ["cdparanoia", "-B", "-e", "-d", "/dev/sr1", "-O", "48", "1-"]
    assert commands[1] == ["cdparanoia", "-B", "-e", "-d", "/dev/sr1", "-O", "-6", "1-"]
    assert commands[2] == ["cdparanoia", "-B", "-e", "-d", "/dev/sr1", "1-"]


def test_each_rip_gets_its_own_temp_folder_and_cleans_it_up(tmp_path, monkeypatch):
    commands, temp_dirs = [], []
    _recording_cdparanoia(monkeypatch, commands, temp_dirs)

    ripper.rip_cd("/dev/sr0", tmp_path, "wav", {"artist": "A", "album": "One", "tracks": {}})
    ripper.rip_cd("/dev/sr1", tmp_path, "wav", {"artist": "B", "album": "Two", "tracks": {}})

    assert len(set(temp_dirs)) == 2
    assert all(d.parent == tmp_path.resolve() and d.name.startswith("_tmp-") for d in temp_dirs)
    assert not any(p.name.startswith("_tmp") for p in tmp_path.iterdir())
    assert (tmp_path / "A" / "One" / "01.wav").exists()
    assert (tmp_path / "B" / "Two" / "01.wav").exists()


def test_temp_folder_is_removed_even_when_the_rip_fails(tmp_path, monkeypatch):
    def run(cmd, check, cwd=None, **kwargs):
        _write_silent_wav(Path(cwd) / "track01.cdda.wav")
        raise subprocess.CalledProcessError(1, cmd)

    monkeypatch.setattr(ripper.subprocess, "run", run)
    monkeypatch.setattr(ripper, "_check_tool", lambda name: None)

    with pytest.raises(subprocess.CalledProcessError):
        ripper.rip_cd("/dev/sr0", tmp_path, "wav", {"tracks": {}})
    assert list(tmp_path.iterdir()) == []


def test_rip_returns_the_files_in_track_order(tmp_path, fake_cdparanoia):
    files = ripper.rip_cd("/dev/cdrom", tmp_path, "wav", _metadata())
    assert [f.name for f in files] == [
        "01 - Grace Kelly.wav",
        "02 - WhatEver.wav",
        "03 - Lost Cause.wav",
    ]
    assert all(f.exists() for f in files)


# A 3-track disc: track 1 is 1 minute, 2 is 2 minutes, 3 is 3 minutes (75 sectors a second).
SPACE_TOC = {1: (0, 4500), 2: (4500, 9000), 3: (13500, 13500)}
MB = 1024 * 1024


def test_space_needed_fits_the_disc_as_wav_plus_the_peak_while_encoding():
    wavs = [4500 * 2352 + 44, 9000 * 2352 + 44, 13500 * 2352 + 44]
    margin = 64 * MB
    assert ripper.space_needed(SPACE_TOC, "wav") == sum(wavs) + margin
    # FLAC at up to 0.75 of the WAV: the peak comes while track 3 is encoded, after
    # tracks 1 and 2 have freed a quarter of their size.
    flac_peak = 0.75 * wavs[2] - 0.25 * (wavs[0] + wavs[1])
    assert ripper.space_needed(SPACE_TOC, "flac") == sum(wavs) + math.ceil(flac_peak) + margin
    # MP3 at up to 0.25: the peak comes while track 1 is encoded.
    assert ripper.space_needed(SPACE_TOC, "mp3") == sum(wavs) + math.ceil(0.25 * wavs[0]) + margin
    assert ripper.space_needed({}, "flac") == 0


def test_space_needed_counts_tracks_in_order_whatever_order_the_toc_lists_them():
    shuffled = {3: SPACE_TOC[3], 1: SPACE_TOC[1], 2: SPACE_TOC[2]}
    assert ripper.space_needed(shuffled, "flac") == ripper.space_needed(SPACE_TOC, "flac")


def _free_space(monkeypatch, free_bytes):
    usage = shutil.disk_usage(".")
    monkeypatch.setattr(ripper.shutil, "disk_usage", lambda path: usage._replace(free=free_bytes))


def test_rip_stops_before_reading_when_the_disc_would_not_fit(
    tmp_path, monkeypatch, fake_cdparanoia
):
    monkeypatch.setattr(ripper, "_query_toc", lambda device: SPACE_TOC)
    _free_space(monkeypatch, 50 * MB)
    monkeypatch.setattr(ripper.subprocess, "run", lambda *a, **k: pytest.fail("ripped anyway"))

    with pytest.raises(ripper.RipError, match=r"needs about 140 MB .* and 50 MB is free"):
        ripper.rip_cd("/dev/cdrom", tmp_path, "flac", _metadata())
    # Nothing is left behind: no temp folder and no empty album folder.
    assert list(tmp_path.iterdir()) == []


def test_rip_goes_ahead_when_the_disc_fits_or_its_size_is_unknown(
    tmp_path, monkeypatch, fake_cdparanoia
):
    _free_space(monkeypatch, 200 * MB)
    monkeypatch.setattr(ripper, "_query_toc", lambda device: SPACE_TOC)
    assert len(ripper.rip_cd("/dev/cdrom", tmp_path / "a", "wav", _metadata())) == 3

    _free_space(monkeypatch, 1 * MB)
    monkeypatch.setattr(ripper, "_query_toc", lambda device: {})
    assert len(ripper.rip_cd("/dev/cdrom", tmp_path / "b", "wav", _metadata())) == 3


def test_query_toc_gives_up_on_a_drive_that_does_not_answer(monkeypatch):
    def stalled(cmd, **kwargs):
        assert kwargs.get("timeout")
        raise subprocess.TimeoutExpired(cmd, kwargs["timeout"])

    monkeypatch.setattr(ripper.subprocess, "run", stalled)
    assert ripper._query_toc("/dev/cdrom") == {}


def test_a_failed_ffmpeg_carries_its_error_message(tmp_path, monkeypatch):
    def run(cmd, check, cwd=None, **kwargs):
        if cmd[0] == "cdparanoia":
            _write_silent_wav(Path(cwd) / "track01.cdda.wav")
            return None
        assert kwargs.get("capture_output") and kwargs.get("text")
        raise subprocess.CalledProcessError(1, cmd, stderr="No space left on device\n")

    monkeypatch.setattr(ripper.subprocess, "run", run)
    monkeypatch.setattr(ripper, "_check_tool", lambda name: None)
    monkeypatch.setattr(ripper, "_query_toc", lambda device: {})

    with pytest.raises(subprocess.CalledProcessError) as failure:
        ripper.rip_cd("/dev/cdrom", tmp_path, "flac", {"tracks": {}})
    assert failure.value.stderr == "No space left on device\n"
