import json
import sys
import urllib.error
from pathlib import Path

import musicbrainzngs
import pytest

from cd_ripper import metadata
from cd_ripper.metadata import Disc, DiscLookupUnavailable, lookup_releases, parse_releases

FIXTURES = Path(__file__).parent / "fixtures"


def _fixture(name):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def test_parse_picks_the_medium_that_holds_the_disc():
    # Disc 2 of a 2-CD compilation: the tracklist must come from medium 2, not medium 1.
    disc = Disc(id="arIS30RPWowvwNEqsqdDnZzDGhk-", toc="", track_count=22)
    [release] = parse_releases(_fixture("mb_discid_multidisc.json"), disc)

    assert release.title == "Saturday Sessions: The Dermot O’Leary Show"
    assert release.artist == "Various Artists"
    assert (release.disc_number, release.disc_count) == (2, 2)
    assert release.year == "2007"
    assert len(release.tracks) == 22
    assert release.tracks[0].number == 1
    assert release.tracks[0].title == "Grace Kelly"
    assert release.tracks[0].artist == "MIKA"
    assert release.tracks[-1].title == "Lost Cause"
    assert "[disc 2 of 2]" in release.describe()


def test_parse_returns_every_edition_that_matches():
    disc = Disc(id="xp5tz6rE4OHrBafj0bLfDRMGK48-", toc="", track_count=8)
    releases = parse_releases(_fixture("mb_discid_editions.json"), disc)

    assert [r.country for r in releases] == ["CA", "GB", "US"]
    assert {r.title for r in releases} == {"Tales of Ephidrina"}
    assert all(len(r.tracks) == 8 for r in releases)
    assert releases[0].tracks[0].title == "Liquid Insects"
    assert releases[1].describe() == (
        "Amorphous Androgynous - Tales of Ephidrina (1993-07-05, GB), 8 tracks"
    )


def test_parse_fuzzy_toc_match_uses_track_count_and_skips_mismatches():
    # A table-of-contents match comes back as a top-level release-list without our disc ID.
    result = {
        "release-list": [
            {
                "id": "fits",
                "title": "Fits",
                "artist-credit-phrase": "Band",
                "medium-list": [
                    {
                        "position": "1",
                        "track-count": 2,
                        "track-list": [
                            {"position": "1", "recording": {"title": "One"}},
                            {"position": "2", "title": "Two (edit)", "recording": {"title": "Two"}},
                        ],
                    }
                ],
            },
            {
                "id": "wrong-length",
                "title": "Other",
                "medium-list": [{"position": "1", "track-count": 9, "track-list": []}],
            },
        ]
    }
    [release] = parse_releases(result, Disc(id="unknown-", toc="", track_count=2))

    assert release.id == "fits"
    assert [(t.number, t.title, t.artist) for t in release.tracks] == [
        (1, "One", "Band"),
        (2, "Two (edit)", "Band"),
    ]
    assert release.year == ""
    assert release.describe() == "Band - Fits, 2 tracks"


def _raise(exc):
    def fail(*args, **kwargs):
        raise exc

    return fail


def test_lookup_treats_404_as_no_match(monkeypatch):
    not_found = urllib.error.HTTPError("https://musicbrainz.org", 404, "Not Found", None, None)
    monkeypatch.setattr(
        musicbrainzngs,
        "get_releases_by_discid",
        _raise(musicbrainzngs.ResponseError(cause=not_found)),
    )
    assert lookup_releases(Disc(id="x-", toc="1 1 100 150", track_count=1)) == []


def test_lookup_reports_other_failures(monkeypatch):
    monkeypatch.setattr(
        musicbrainzngs,
        "get_releases_by_discid",
        _raise(musicbrainzngs.NetworkError(cause=OSError("no network"))),
    )
    with pytest.raises(DiscLookupUnavailable, match="could not reach MusicBrainz"):
        lookup_releases(Disc(id="x-", toc="1 1 100 150", track_count=1))


def test_lookup_passes_disc_id_and_toc(monkeypatch):
    calls = []

    def fake(disc_id, **kwargs):
        calls.append((disc_id, kwargs))
        return _fixture("mb_discid_editions.json")

    monkeypatch.setattr(musicbrainzngs, "get_releases_by_discid", fake)
    releases = lookup_releases(Disc(id="xp5tz6rE4OHrBafj0bLfDRMGK48-", toc="1 8 2", track_count=8))

    assert len(releases) == 3
    assert calls[0][0] == "xp5tz6rE4OHrBafj0bLfDRMGK48-"
    assert calls[0][1]["toc"] == "1 8 2"
    assert calls[0][1]["cdstubs"] is False


def test_read_disc_explains_a_missing_discid_package(monkeypatch):
    monkeypatch.setitem(sys.modules, "discid", None)
    with pytest.raises(DiscLookupUnavailable, match="libdiscid"):
        metadata.read_disc("/dev/cdrom")
