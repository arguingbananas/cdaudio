import subprocess
from pathlib import Path

import pytest
from click.testing import CliRunner

from cd_ripper import cli
from cd_ripper.cli import main
from cd_ripper.metadata import Disc, DiscLookupUnavailable, Release, Track
from cd_ripper.ripper import TrackProgress


def test_cli_help():
    runner = CliRunner()
    result = runner.invoke(main, ["--help"])
    assert result.exit_code == 0
    assert "CD Ripper CLI." in result.output


def _release(release_id, country, artist="Band"):
    return Release(
        id=release_id,
        title="Album",
        artist=artist,
        date="1993",
        country=country,
        disc_number=1,
        disc_count=1,
        tracks=(Track(1, "First", artist), Track(2, "Second", "Guest")),
    )


@pytest.fixture
def rip_env(monkeypatch, tmp_path):
    """Stub the drive, MusicBrainz and the ripper; return what rip_cd was called with."""
    state = {"releases": [], "lookup_error": None, "interactive": False, "ripped": None}

    def lookup(disc):
        if state["lookup_error"]:
            raise state["lookup_error"]
        return state["releases"]

    def rip_cd(drive, output_dir, format, metadata, mp3_quality, read_offset=0, progress=None):
        state["ripped"] = metadata
        state["read_offset"] = read_offset
        files = [Path(output_dir) / "01.flac", Path(output_dir) / "02.flac"]
        if progress:  # what a real rip reports, so the display is exercised too
            for n in range(1, len(files) + 1):
                t = TrackProgress(n, 0, last_sector=75 * 60 - 1, read_seconds=12)
                progress("start", t)
                progress("read", t)
            for n, f in enumerate(files, start=1):
                progress("encoded", TrackProgress(n, 0, output=f))
        return files

    monkeypatch.setattr(cli, "read_disc", lambda drive: Disc("disc-id-", "1 2 1000 150 500", 2))
    monkeypatch.setattr(cli, "lookup_releases", lookup)
    monkeypatch.setattr(cli, "rip_cd", rip_cd)
    monkeypatch.setattr(cli, "_is_interactive", lambda: state["interactive"])
    # No real drives or settings: --read-offset auto (the default) sees a fake drive.
    monkeypatch.setattr(cli, "lookup_offset", lambda drive: ("Fake DRIVE", state.get("stored")))
    state["args"] = ["rip", "--output-dir", str(tmp_path)]
    return state


def _rip(state, *extra, input=None):
    return CliRunner().invoke(main, state["args"] + list(extra), input=input)


def test_rip_uses_the_only_matching_release(rip_env):
    rip_env["releases"] = [_release("r1", "GB")]
    result = _rip(rip_env)

    assert result.exit_code == 0, result.output
    assert "Found: Band - Album (1993, GB), 2 tracks" in result.output
    meta = rip_env["ripped"]
    assert (meta["artist"], meta["album"], meta["year"]) == ("Band", "Album", "1993")
    assert meta["tracks"][2].title == "Second"
    assert meta["artist_override"] is False
    assert (meta["disc_number"], meta["disc_count"]) == (1, 1)


def test_rip_asks_which_edition_when_several_match(rip_env):
    rip_env["releases"] = [
        _release("r1", "CA", artist="One"),
        _release("r2", "GB", artist="Two"),
        _release("r3", "US", artist="Three"),
    ]
    rip_env["interactive"] = True
    result = _rip(rip_env, input="3\n")

    assert result.exit_code == 0, result.output
    assert "3 MusicBrainz releases match this disc" in result.output
    assert "3. Three - Album (1993, US), 2 tracks  [r3]" in result.output
    assert "0. None of these" in result.output
    assert rip_env["ripped"]["artist"] == "Three"


def test_rip_choosing_none_rips_without_album_info(rip_env):
    rip_env["releases"] = [_release("r1", "CA"), _release("r2", "GB")]
    rip_env["interactive"] = True
    result = _rip(rip_env, input="0\n")

    assert result.exit_code == 0, result.output
    assert rip_env["ripped"]["album"] == ""
    assert rip_env["ripped"]["tracks"] == {}


def test_rip_uses_first_edition_when_not_interactive(rip_env):
    rip_env["releases"] = [_release("r1", "CA", artist="First"), _release("r2", "GB")]
    result = _rip(rip_env)

    assert result.exit_code == 0, result.output
    assert "using 1. Pass --release-id to choose" in result.output
    assert rip_env["ripped"]["artist"] == "First"


def test_rip_release_id_selects_an_edition(rip_env):
    rip_env["releases"] = [_release("r1", "CA"), _release("r2", "GB", artist="Second")]
    result = _rip(rip_env, "--release-id", "r2")

    assert result.exit_code == 0, result.output
    assert rip_env["ripped"]["artist"] == "Second"


def test_rip_rejects_unknown_release_id(rip_env):
    rip_env["releases"] = [_release("r1", "CA")]
    result = _rip(rip_env, "--release-id", "nope")

    assert result.exit_code == 2
    assert "nope is not one of the releases for this disc: r1" in result.output
    assert rip_env["ripped"] is None


def test_rip_flags_override_the_lookup(rip_env):
    rip_env["releases"] = [_release("r1", "GB")]
    result = _rip(rip_env, "--artist", "Me", "--album", "Mine", "--year", "2024")

    assert result.exit_code == 0, result.output
    meta = rip_env["ripped"]
    assert (meta["artist"], meta["album"], meta["year"]) == ("Me", "Mine", "2024")
    assert meta["artist_override"] is True
    assert meta["tracks"][1].title == "First"


def test_rip_continues_when_lookup_is_unavailable(rip_env):
    rip_env["lookup_error"] = DiscLookupUnavailable("needs libdiscid")
    result = _rip(rip_env, "--artist", "Band", "--album", "Album")

    assert result.exit_code == 0, result.output
    assert "Disc lookup skipped: needs libdiscid" in result.output
    assert rip_env["ripped"]["album"] == "Album"


def test_rip_reports_no_match(rip_env):
    result = _rip(rip_env)

    assert result.exit_code == 0, result.output
    assert "No MusicBrainz match for disc disc-id-" in result.output


def test_no_lookup_skips_musicbrainz(rip_env, monkeypatch):
    monkeypatch.setattr(cli, "read_disc", lambda drive: pytest.fail("should not read disc"))
    result = _rip(rip_env, "--no-lookup")

    assert result.exit_code == 0, result.output
    assert rip_env["ripped"]["tracks"] == {}


def test_rip_passes_mp3_quality_and_rejects_out_of_range(rip_env, monkeypatch):
    seen = {}
    monkeypatch.setattr(
        cli,
        "rip_cd",
        lambda drive, out, fmt, meta, mp3_quality, read_offset=0, progress=None: seen.update(
            q=mp3_quality
        ),
    )
    assert _rip(rip_env, "--no-lookup", "--format", "mp3", "--mp3-quality", "0").exit_code == 0
    assert seen == {"q": 0}

    result = _rip(rip_env, "--no-lookup", "--mp3-quality", "10")
    assert result.exit_code == 2
    assert "10 is not in the range 0<=x<=9" in result.output


def test_version_has_a_single_source():
    from importlib.metadata import version

    import cd_ripper

    assert version("cd-ripper") == cd_ripper.__version__


def test_rip_passes_the_read_offset(rip_env):
    assert _rip(rip_env, "--no-lookup").exit_code == 0
    assert rip_env["read_offset"] == 0

    result = _rip(rip_env, "--no-lookup", "--read-offset", "48")
    assert result.exit_code == 0, result.output
    assert rip_env["read_offset"] == 48

    assert _rip(rip_env, "--no-lookup", "--read-offset", "-30").exit_code == 0
    assert rip_env["read_offset"] == -30


def test_rip_uses_the_stored_offset_by_default(rip_env):
    rip_env["stored"] = 48
    result = _rip(rip_env, "--no-lookup")
    assert result.exit_code == 0, result.output
    assert rip_env["read_offset"] == 48
    assert "Read offset +48 for Fake DRIVE" in result.output


def test_rip_warns_when_no_offset_is_stored(rip_env):
    result = _rip(rip_env, "--no-lookup", "--drive", "/dev/sr1")
    assert result.exit_code == 0, result.output
    assert rip_env["read_offset"] == 0
    assert "No read offset stored for Fake DRIVE" in result.output
    assert "cdripper drive-offset --drive /dev/sr1 --set N" in result.output


def test_an_explicit_offset_overrides_the_stored_one(rip_env):
    rip_env["stored"] = 48
    result = _rip(rip_env, "--no-lookup", "--read-offset", "6")
    assert result.exit_code == 0, result.output
    assert rip_env["read_offset"] == 6
    assert "Read offset +48" not in result.output


@pytest.mark.parametrize("bad", ["abc", "10001", "-20000"])
def test_rip_rejects_bad_offsets(rip_env, bad):
    result = _rip(rip_env, "--no-lookup", "--read-offset", bad)
    assert result.exit_code == 2
    assert rip_env["ripped"] is None


def _fake_verify(monkeypatch, state, **report):
    """Replace AccurateRip verification with a canned report, recording its inputs."""
    from types import SimpleNamespace

    def verify_tracks(offsets, leadout, files, log):
        state["verified"] = (offsets, leadout, [f.name for f in files])
        if "raise" in report:
            raise report["raise"]
        log("  track  1: accurately ripped (confidence 9)")
        return SimpleNamespace(
            ok=report.get("ok", True),
            in_database=report.get("in_database", True),
            summary=lambda: report.get("summary", "2 of 2 tracks accurately ripped."),
        )

    monkeypatch.setattr(cli, "verify_tracks", verify_tracks)


def test_rip_verify_success(rip_env, monkeypatch):
    rip_env["stored"] = 6
    _fake_verify(monkeypatch, rip_env)

    result = _rip(rip_env, "--no-lookup", "--format", "flac", "--verify")

    assert result.exit_code == 0, result.output
    assert rip_env["verified"] == ([150, 500], 1000, ["01.flac", "02.flac"])
    assert "Verifying against AccurateRip..." in result.output
    assert result.output.rstrip().endswith("2 of 2 tracks accurately ripped.")
    assert "no read offset was applied" not in result.output


@pytest.mark.parametrize(
    ("report", "code"),
    [({"ok": False}, 1), ({"ok": False, "in_database": False}, 2)],
)
def test_rip_verify_failure_exit_codes(rip_env, monkeypatch, report, code):
    rip_env["stored"] = 6
    _fake_verify(monkeypatch, rip_env, **report)
    result = _rip(rip_env, "--no-lookup", "--verify")
    assert result.exit_code == code, result.output
    assert rip_env["ripped"] is not None  # the rip itself is kept


def test_rip_verify_reports_when_it_cannot_run(rip_env, monkeypatch):
    from cd_ripper.accuraterip import VerifyUnavailable

    rip_env["stored"] = 6
    _fake_verify(monkeypatch, rip_env, **{"raise": VerifyUnavailable("needs numpy")})
    result = _rip(rip_env, "--no-lookup", "--verify")
    assert result.exit_code == 1
    assert "Couldn't verify the rip: needs numpy" in result.output


def test_rip_verify_warns_without_a_read_offset(rip_env, monkeypatch):
    _fake_verify(monkeypatch, rip_env)
    result = _rip(rip_env, "--no-lookup", "--verify")
    assert "no read offset was applied" in result.output


def test_rip_verify_refuses_mp3_before_ripping(rip_env, monkeypatch):
    _fake_verify(monkeypatch, rip_env)
    result = _rip(rip_env, "--no-lookup", "--format", "mp3", "--verify")
    assert result.exit_code == 2
    assert "MP3 can't be verified" in result.output
    assert rip_env["ripped"] is None


def test_rip_without_verify_does_not_verify(rip_env, monkeypatch):
    _fake_verify(monkeypatch, rip_env)
    assert _rip(rip_env, "--no-lookup").exit_code == 0
    assert "verified" not in rip_env


def test_rip_reports_a_failed_tool_without_a_traceback(rip_env, monkeypatch):
    def failing_rip(*args, **kwargs):
        raise subprocess.CalledProcessError(
            1, ["cdparanoia", "-B"], stderr="Error writing output: No space left on device"
        )

    monkeypatch.setattr(cli, "rip_cd", failing_rip)
    result = _rip(rip_env, "--no-lookup")

    assert result.exit_code == 1
    assert "The rip failed: cdparanoia exited with status 1." in result.output
    assert "No space left on device" in result.output
    assert "Traceback" not in result.output
    assert not isinstance(result.exception, subprocess.CalledProcessError)


def test_rip_reports_a_rip_error_without_a_traceback(rip_env, monkeypatch):
    def failing_rip(*args, **kwargs):
        raise cli.RipError("Not enough free space in /music: ripping this disc needs about 600 MB")

    monkeypatch.setattr(cli, "rip_cd", failing_rip)
    result = _rip(rip_env, "--no-lookup")

    assert result.exit_code == 1
    assert "The rip failed: Not enough free space in /music" in result.output
    assert "Traceback" not in result.output


def test_rip_reports_an_os_error_without_a_traceback(rip_env, monkeypatch):
    def failing_rip(*args, **kwargs):
        raise PermissionError(13, "Permission denied", "/music/Artist")

    monkeypatch.setattr(cli, "rip_cd", failing_rip)
    result = _rip(rip_env, "--no-lookup")

    assert result.exit_code == 1
    assert "The rip failed: [Errno 13] Permission denied: '/music/Artist'" in result.output
    assert "Traceback" not in result.output
