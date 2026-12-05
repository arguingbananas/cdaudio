import stat
import subprocess
import wave
from pathlib import Path

import pytest
from click.testing import CliRunner
from tests.conftest import REAL_QUERY_TOC, REAL_RUN_CDPARANOIA

from cd_ripper import cli, ripper
from cd_ripper.cli import RipDisplay
from cd_ripper.ripper import ReadProgress, TrackProgress, parse_toc_query

WORDS = 1176  # 16-bit words per CD sector, as cdparanoia -e counts positions

# `cdparanoia -Q` output from a real drive (first three tracks of an 8-track disc).
TOC_QUERY = """\
cdparanoia III release 10.2 (September 11, 2008)

Table of contents (audio tracks only):
track        length               begin        copy pre ch
===========================================================
  1.    20962 [04:39.37]        0 [00:00.00]    no   no  2
  2.    22023 [04:53.48]    20962 [04:39.37]    no   no  2
  3.    20005 [04:26.55]    42985 [09:33.10]    no   no  2
TOTAL   62990 [13:59.65]    (audio only)
"""
TOC = {1: (0, 20962), 2: (20962, 22023)}


def _cdparanoia_output():
    """What `cdparanoia -B -e ... 1-` writes for a 2-track span, in the format seen on a
    real drive: one header for the span, then "outputting to" as each track begins."""
    lines = [
        "Sending all callbacks to stderr for wrapper script",
        "cdparanoia III release 10.2 (September 11, 2008)",
        "Ripping from sector       0 (track  1 [0:00.00])",
        "\t  to sector   42984 (track  2 [4:53.47])",
    ]
    for number, (first, length) in TOC.items():
        lines.append(f"outputting to track{number:02d}.cdda.wav")
        for step in range(1, 11):
            position = (first + length * step // 10) * WORDS
            lines += [f"##: 0 [read] @ {position}", f"##: 1 [verify] @ {position}"]
        if number == 2:
            lines += [f"##: 4 [jitter] @ {first * WORDS}"] * 2
            lines += [f"##: 6 [scratch] @ {first * WORDS}", f"##: 8 [skip] @ {first * WORDS}"]
    return [line + "\n" for line in lines + ["", "Done."]]


def test_toc_query_is_parsed():
    assert parse_toc_query(TOC_QUERY) == {1: (0, 20962), 2: (20962, 22023), 3: (42985, 20005)}


def test_query_toc_runs_cdparanoia_q(monkeypatch):
    seen = []

    def fake_run(cmd, **kwargs):
        seen.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr=TOC_QUERY)

    monkeypatch.setattr(ripper.subprocess, "run", fake_run)
    assert REAL_QUERY_TOC("/dev/sr1")[3] == (42985, 20005)
    assert seen == [["cdparanoia", "-Q", "-d", "/dev/sr1"]]


def test_query_toc_without_cdparanoia_gives_nothing(monkeypatch):
    def missing(cmd, **kwargs):
        raise FileNotFoundError(cmd[0])

    monkeypatch.setattr(ripper.subprocess, "run", missing)
    assert REAL_QUERY_TOC("/dev/sr1") == {}


def test_read_progress_tracks_each_track():
    events = []
    reading = ReadProgress(
        lambda event, t: events.append((event, t.number, round(t.fraction, 2))), TOC
    )
    for line in _cdparanoia_output():
        reading.feed(line)
    reading.finish()

    assert [e for e in events if e[0] != "update"] == [
        ("start", 1, 0.0),
        ("read", 1, 1.0),
        ("start", 2, 0.0),
        ("read", 2, 1.0),
    ]
    for number in (1, 2):
        updates = [f for e, n, f in events if e == "update" and n == number]
        assert len(updates) >= 5 and updates == sorted(updates) and updates[-1] <= 1.0

    first, second = reading.tracks
    assert (first.first_sector, first.last_sector) == (0, 20961)
    assert first.length_seconds == pytest.approx(20962 / 75)
    assert (first.corrections, dict(first.problems)) == (0, {})
    assert (second.corrections, dict(second.problems)) == (2, {"scratch": 1, "skip": 1})


def test_read_progress_without_a_toc_still_splits_tracks():
    events = []
    reading = ReadProgress(lambda event, t: events.append((event, t.number)))
    for line in _cdparanoia_output():
        reading.feed(line)
    reading.finish()

    assert [e for e in events if e[0] != "update"] == [
        ("start", 1),
        ("read", 1),
        ("start", 2),
        ("read", 2),
    ]
    assert not any(e == "update" for e, _ in events)  # no lengths, so no percentages
    assert reading.tracks[1].length_seconds == 0


def _fake_tool(tmp_path, exit_code):
    script = tmp_path / "fake-cdparanoia"
    script.write_text(
        "#!/bin/sh\n"
        "echo 'outputting to track01.cdda.wav' >&2\n"
        "echo '##: 0 [read] @ 88200' >&2\n"
        "echo 'cannot read the disc' >&2\n"
        f"exit {exit_code}\n"
    )
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    return script


def test_running_cdparanoia_streams_its_progress(tmp_path):
    lines = []
    REAL_RUN_CDPARANOIA([str(_fake_tool(tmp_path, 0))], tmp_path, lines.append)
    assert [line.rstrip() for line in lines] == [
        "outputting to track01.cdda.wav",
        "##: 0 [read] @ 88200",
        "cannot read the disc",
    ]


def test_a_failed_cdparanoia_reports_its_last_words(tmp_path):
    with pytest.raises(subprocess.CalledProcessError) as failure:
        REAL_RUN_CDPARANOIA([str(_fake_tool(tmp_path, 3))], tmp_path, lambda line: None)
    assert failure.value.returncode == 3
    assert "cannot read the disc" in failure.value.stderr
    assert "##:" not in failure.value.stderr  # progress lines aren't kept


def _silent_wav(path: Path):
    with wave.open(str(path), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(44100)
        w.writeframes(b"\0\0\0\0" * 588)


def test_rip_reports_progress_for_every_track(tmp_path, monkeypatch):
    def fake_cdparanoia(cmd, cwd, on_line):
        assert "-e" in cmd
        for line in _cdparanoia_output():
            on_line(line)
        for n in (1, 2):
            _silent_wav(Path(cwd) / f"track{n:02d}.cdda.wav")

    monkeypatch.setattr(ripper, "_query_toc", lambda device: TOC)
    monkeypatch.setattr(ripper, "_run_cdparanoia", fake_cdparanoia)
    monkeypatch.setattr(ripper, "_check_tool", lambda name: None)
    events = []

    files = ripper.rip_cd(
        "/dev/sr0", tmp_path, "wav", {"tracks": {}}, progress=lambda e, t: events.append((e, t))
    )

    kinds = [(e, t.number) for e, t in events if e != "update"]
    assert kinds == [
        ("start", 1),
        ("read", 1),
        ("start", 2),
        ("read", 2),
        ("encoded", 1),
        ("encoded", 2),
    ]
    assert any(e == "update" for e, _ in events)
    encoded = [t for e, t in events if e == "encoded"]
    assert [t.output for t in encoded] == files
    assert dict(encoded[1].problems) == {"scratch": 1, "skip": 1}  # same object as when read


def _track(number, corrections=0, problems=None, seconds=313, read=48):
    t = TrackProgress(number, 0, last_sector=seconds * 75 - 1, read_seconds=read)
    t.corrections = corrections
    t.problems.update(problems or {})
    return t


def test_display_on_a_terminal(capsys):
    display = RipDisplay({1: "Un amore per sempre", 2: "A" * 60}, "flac", live=True)
    one, two = _track(1, corrections=1), _track(2, problems={"skip": 2, "scratch": 1})
    display("start", one)
    one.fraction = 0.5
    display("update", one)
    display("read", one)
    display("start", two)
    display("read", two)
    display("encoded", one)
    display("encoded", two)
    display.finish()

    out = capsys.readouterr().out
    assert "\r  01  Un amore per sempre" in out and " 50%" in out
    assert "  ✓ 01  Un amore per sempre" in out and "5:13  read in 0:48, 1 correction\n" in out
    assert "  ! 02  " + "A" * 37 + "…" in out  # long titles are cut to fit
    assert "1 scratch, 2 skip" in out
    assert "Encoding to FLAC: 2/2" in out
    assert "Encoded 2 track(s) to FLAC." in out
    assert "1 track(s) had read problems" in out


def test_display_in_a_log_prints_only_summaries(capsys):
    display = RipDisplay({}, "wav", live=False)
    t = _track(3, corrections=2)
    display("start", t)
    display("update", t)
    display("read", t)
    display("encoded", t)
    display.finish()

    out = capsys.readouterr().out
    assert "\r" not in out
    assert out == "  ✓ 03  " + "Track 3".ljust(38) + "  5:13  read in 0:48, 2 corrections\n"


def test_display_leaves_out_an_unknown_length(capsys):
    display = RipDisplay({}, "wav", live=False)
    display("read", TrackProgress(4, 0, read_seconds=30))
    assert capsys.readouterr().out == "  ✓ 04  " + "Track 4".ljust(38) + "  read in 0:30\n"


def test_cli_rip_shows_track_summaries(tmp_path, monkeypatch):
    def fake_rip(drive, out, fmt, meta, mp3_quality, read_offset=0, progress=None):
        t = _track(1)
        progress("start", t)
        progress("read", t)
        progress("encoded", t)
        return []

    monkeypatch.setattr(cli, "rip_cd", fake_rip)
    monkeypatch.setattr(cli, "lookup_offset", lambda drive: ("Fake", 6))

    result = CliRunner().invoke(cli.main, ["rip", "--no-lookup", "--output-dir", str(tmp_path)])

    assert result.exit_code == 0, result.output
    assert "  ✓ 01  Track 1" in result.output
    assert "Rip completed." in result.output
