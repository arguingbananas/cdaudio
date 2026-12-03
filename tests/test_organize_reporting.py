"""organize: per-file reporting, no overwrites, and --auto-release failure handling."""

from pathlib import Path
from types import SimpleNamespace

import pytest
from click.testing import CliRunner

from cd_ripper import cli, organizer
from cd_ripper.cli import main
from cd_ripper.organizer import OrganizeError, OrganizeReport, organize_rips


def _rips(tmp_path, names):
    rips = tmp_path / "rips"
    rips.mkdir()
    for name in names:
        (rips / name).write_bytes(b"audio:" + name.encode())
    return rips


def _fake_tags(monkeypatch, tags_by_name):
    monkeypatch.setattr(organizer, "read_tags", lambda path: dict(tags_by_name[Path(path).name]))


def test_never_overwrites_an_existing_file(tmp_path, monkeypatch):
    rips = _rips(tmp_path, ["01.flac"])
    existing = rips / "organized" / "Band" / "Album" / "01 - Song.flac"
    existing.parent.mkdir(parents=True)
    existing.write_bytes(b"keep me")
    _fake_tags(
        monkeypatch,
        {"01.flac": {"artist": "Band", "album": "Album", "title": "Song", "tracknumber": "1"}},
    )

    lines = []
    report = organize_rips(rips, log=lines.append)

    assert existing.read_bytes() == b"keep me"
    assert (rips / "01.flac").exists()
    assert report.moved == []
    assert report.skipped == [
        (rips / "01.flac", "organized/Band/Album/01 - Song.flac already exists")
    ]
    assert not report.ok
    assert "  skipped 01.flac: organized/Band/Album/01 - Song.flac already exists" in lines


def test_two_files_with_the_same_destination_do_not_clobber_each_other(tmp_path, monkeypatch):
    rips = _rips(tmp_path, ["a.flac", "b.flac"])
    same = {"artist": "Band", "album": "Album", "title": "Song", "tracknumber": "1"}
    _fake_tags(monkeypatch, {"a.flac": same, "b.flac": same})

    report = organize_rips(rips)

    moved_to = rips / "organized" / "Band" / "Album" / "01 - Song.flac"
    assert moved_to.read_bytes() == b"audio:a.flac"
    assert (rips / "b.flac").exists()
    assert [p.name for p, _ in report.skipped] == ["b.flac"]
    assert report.summary() == "Moved 1 file(s), skipped 1."


def test_unreadable_files_are_skipped_not_fatal(tmp_path):
    rips = _rips(tmp_path, ["broken.flac", "broken.mp3"])

    report = organize_rips(rips)

    assert {p.name for p, _ in report.skipped} == {"broken.flac", "broken.mp3"}
    assert all(
        reason.startswith(("could not read its tags", "not a recognised audio file"))
        for _, reason in report.skipped
    )
    assert (rips / "broken.flac").exists()


def test_reports_each_move(tmp_path, monkeypatch):
    rips = _rips(tmp_path, ["01.flac"])
    _fake_tags(
        monkeypatch,
        {"01.flac": {"artist": "Band", "album": "Album", "title": "Song", "tracknumber": "1"}},
    )

    lines = []
    report = organize_rips(rips, log=lines.append)

    assert lines == ["  01.flac -> organized/Band/Album/01 - Song.flac"]
    assert report.ok
    assert report.summary() == "Moved 1 file(s)."


def test_empty_folder_says_so(tmp_path):
    rips = _rips(tmp_path, [])
    lines = []
    report = organize_rips(rips, log=lines.append)
    assert lines == [f"No audio files found in {rips}."]
    assert report.ok


# --- --auto-release -----------------------------------------------------------------


def test_auto_release_needs_a_key(tmp_path):
    rips = _rips(tmp_path, ["01.flac"])
    with pytest.raises(OrganizeError, match="needs an AcoustID API key"):
        organize_rips(rips, auto_release=True, acoustid_key=None)
    assert (rips / "01.flac").exists()


def test_auto_release_needs_its_packages(tmp_path, monkeypatch):
    monkeypatch.setattr(organizer, "acoustid", None)
    with pytest.raises(OrganizeError, match="pip install 'cd-ripper\\[musicbrainz\\]'"):
        organize_rips(_rips(tmp_path, ["01.flac"]), auto_release=True, acoustid_key="k")


class _AcoustidError(Exception):
    pass


class _AcoustidWebServiceError(_AcoustidError):
    def __init__(self, message, code=None):
        super().__init__(message)
        if code is not None:
            self.code = code


class _MusicBrainzError(Exception):
    pass


@pytest.fixture
def services(monkeypatch):
    """Fake AcoustID and MusicBrainz. Tests set `fingerprints` (file name -> recording ID,
    or an exception to raise) and the release returned for the most-matched recording."""
    state = SimpleNamespace(fingerprints={}, written_tags={}, base_urls=[], fingerprinted=[])

    def fingerprint_file(path):
        state.fingerprinted.append(path)
        return 200, Path(path).name

    def lookup(key, fingerprint, duration):
        outcome = state.fingerprints.get(fingerprint)
        if isinstance(outcome, Exception):
            raise outcome
        if isinstance(outcome, dict):  # a raw AcoustID response, e.g. an error status
            return outcome
        if outcome is None:
            return {"status": "ok", "results": []}
        return {"status": "ok", "results": [{"recordings": [{"id": outcome}]}]}

    fake_acoustid = SimpleNamespace(
        fingerprint_file=fingerprint_file,
        lookup=lookup,
        set_base_url=state.base_urls.append,
        AcoustidError=_AcoustidError,
        WebServiceError=_AcoustidWebServiceError,
    )

    def get_recording_by_id(recording_id, includes):
        releases = [{"id": "rel-1"}] if recording_id.startswith("on-release") else [{"id": "rel-2"}]
        return {"recording": {"release-list": releases}}

    def get_release_by_id(release_id, includes):
        assert release_id == "rel-1"
        return {
            "release": {
                "title": "The Album",
                "artist-credit-phrase": "The Band",
                "date": "1999",
                "medium-list": [
                    {
                        "track-list": [
                            {"position": "1", "recording": {"id": "on-release-1", "title": "One"}},
                            {"position": "2", "recording": {"id": "on-release-2", "title": "Two"}},
                        ]
                    }
                ],
            }
        }

    fake_musicbrainz = SimpleNamespace(
        set_useragent=lambda *args: None,
        get_recording_by_id=get_recording_by_id,
        get_release_by_id=get_release_by_id,
        WebServiceError=_MusicBrainzError,
    )
    monkeypatch.setattr(organizer, "acoustid", fake_acoustid)
    monkeypatch.setattr(organizer, "musicbrainzngs", fake_musicbrainz)
    monkeypatch.setattr(
        organizer, "write_tags", lambda path, tags: state.written_tags.update({path.name: tags})
    )
    return state


def test_auto_release_reports_matches_failures_and_fallbacks(tmp_path, monkeypatch, services):
    rips = _rips(tmp_path, ["a.flac", "b.flac", "c.flac", "d.flac", "e.flac"])
    services.fingerprints = {
        "a.flac": "on-release-1",
        "b.flac": "on-release-2",
        "c.flac": _AcoustidError("fpcalc not found"),
        "d.flac": "elsewhere",
        # e.flac: no AcoustID match
    }
    _fake_tags(
        monkeypatch,
        {f"{n}.flac": {"artist": "Tagged", "album": "Own", "title": n} for n in "abcde"},
    )

    lines = []
    report = organize_rips(rips, auto_release=True, acoustid_key="k", log=lines.append)

    assert lines == [
        "Fingerprinting 5 file(s) with AcoustID:",
        "  warning: c.flac: could not fingerprint it (fpcalc not found)",
        "  e.flac: no AcoustID match",
        "Using release: The Band - The Album [rel-1], matched 2 of 5 file(s)",
        "  a.flac -> organized/The Band/The Album/01 - One.flac",
        "  b.flac -> organized/The Band/The Album/02 - Two.flac",
        "  d.flac: not on this release",
        "Filing 3 other file(s) by their existing tags:",
        "  c.flac -> organized/Tagged/Own/c.flac",
        "  d.flac -> organized/Tagged/Own/d.flac",
        "  e.flac -> organized/Tagged/Own/e.flac",
    ]
    assert services.written_tags["a.flac"] == {
        "artist": "The Band",
        "album": "The Album",
        "title": "One",
        "date": "1999",
        "tracknumber": "1",
    }
    assert set(services.written_tags) == {"a.flac", "b.flac"}
    assert report.ok
    assert report.summary() == "Moved 5 file(s), 1 warning(s)."


def test_auto_release_stops_before_moving_anything_on_a_bad_api_key(tmp_path, services):
    rips = _rips(tmp_path, ["a.flac", "b.flac"])
    services.fingerprints = {
        # What AcoustID really returns for a bad key (checked against the live API).
        "a.flac": {"status": "error", "error": {"code": 4, "message": "invalid API key"}},
        "b.flac": "on-release-1",
    }

    with pytest.raises(OrganizeError, match="AcoustID rejected the API key: invalid API key"):
        organize_rips(rips, auto_release=True, acoustid_key="bad")
    assert sorted(p.name for p in rips.iterdir()) == ["a.flac", "b.flac"]


def test_auto_release_warns_when_nothing_is_recognised(tmp_path, monkeypatch, services):
    rips = _rips(tmp_path, ["a.flac"])
    services.fingerprints = {"a.flac": _AcoustidWebServiceError("rate limited")}
    _fake_tags(monkeypatch, {"a.flac": {"artist": "Tagged", "album": "Own"}})

    report = organize_rips(rips, auto_release=True, acoustid_key="k")

    assert report.warnings == [
        "a.flac: AcoustID lookup failed (rate limited)",
        "AcoustID recognised none of the files",
    ]
    assert report.moved[0][1].parent == rips / "organized" / "Tagged" / "Own"


# --- CLI -----------------------------------------------------------------------------


def test_cli_prints_summary_and_fails_when_files_are_skipped(tmp_path, monkeypatch):
    rips = _rips(tmp_path, ["a.flac", "b.flac"])
    same = {"artist": "Band", "album": "Album", "title": "Song", "tracknumber": "1"}
    _fake_tags(monkeypatch, {"a.flac": same, "b.flac": same})

    result = CliRunner().invoke(main, ["organize", str(rips)])

    assert result.exit_code == 1
    assert "  a.flac -> organized/Band/Album/01 - Song.flac" in result.output
    assert "Moved 1 file(s), skipped 1." in result.output
    assert "Skipped files were left where they were:" in result.output


def test_cli_succeeds_when_everything_moves(tmp_path, monkeypatch):
    rips = _rips(tmp_path, ["a.flac"])
    _fake_tags(monkeypatch, {"a.flac": {"artist": "Band", "album": "Album"}})

    result = CliRunner().invoke(main, ["organize", str(rips)])

    assert result.exit_code == 0, result.output
    assert result.output.endswith("Moved 1 file(s).\n")


def test_cli_auto_release_without_key_is_an_error(tmp_path):
    rips = _rips(tmp_path, ["a.flac"])

    result = CliRunner().invoke(main, ["organize", str(rips), "--auto-release"])

    assert result.exit_code == 1
    assert "Error: --auto-release needs an AcoustID API key (--acoustid-key)." in result.output
    assert (rips / "a.flac").exists()


def test_auto_release_talks_to_acoustid_over_https(tmp_path, services):
    organize_rips(_rips(tmp_path, ["a.flac"]), auto_release=True, acoustid_key="k")

    assert services.base_urls == ["https://api.acoustid.org/v2/"]


def test_auto_release_gives_the_fingerprinter_absolute_paths(tmp_path, monkeypatch, services):
    rips = _rips(tmp_path, ["-x.flac"])
    services.fingerprints = {"-x.flac": "on-release-1"}
    monkeypatch.chdir(rips)

    organize_rips(Path("."), auto_release=True, acoustid_key="k")

    assert [Path(p).is_absolute() for p in services.fingerprinted] == [True]
    assert (rips / "organized" / "The Band" / "The Album" / "01 - One.flac").exists()


def test_cli_reads_the_acoustid_key_from_the_environment(tmp_path, monkeypatch):
    seen = {}

    def fake_organize(source, auto_release=False, acoustid_key=None, log=None):
        seen.update(auto_release=auto_release, key=acoustid_key)
        return OrganizeReport(root=source)

    monkeypatch.setattr(cli, "organize_rips", fake_organize)
    runner = CliRunner()

    result = runner.invoke(
        main, ["organize", str(tmp_path), "--auto-release"], env={"ACOUSTID_API_KEY": " secret "}
    )
    assert result.exit_code == 0, result.output
    assert seen == {"auto_release": True, "key": "secret"}

    runner.invoke(
        main,
        ["organize", str(tmp_path), "--auto-release", "--acoustid-key", "flag"],
        env={"ACOUSTID_API_KEY": "env"},
    )
    assert seen["key"] == "flag"
