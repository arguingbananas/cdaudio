"""Identify an audio CD by its disc ID and look up its releases on MusicBrainz."""

from dataclasses import dataclass

from cd_ripper import __version__

MUSICBRAINZ_APP = "cd_ripper"
MUSICBRAINZ_CONTACT = "https://github.com/arguingbananas/cdaudio"
_INCLUDES = ["artists", "recordings", "artist-credits"]


class DiscLookupUnavailable(RuntimeError):
    """The disc couldn't be identified, for a reason worth telling the user."""


@dataclass(frozen=True)
class Disc:
    id: str
    toc: str
    track_count: int


@dataclass(frozen=True)
class Track:
    number: int
    title: str
    artist: str


@dataclass(frozen=True)
class Release:
    id: str
    title: str
    artist: str
    date: str
    country: str
    disc_number: int
    disc_count: int
    tracks: tuple[Track, ...]

    @property
    def year(self) -> str:
        return self.date[:4]

    def describe(self) -> str:
        details = ", ".join(part for part in (self.date, self.country) if part)
        text = f"{self.artist} - {self.title}"
        if details:
            text += f" ({details})"
        if self.disc_count > 1:
            text += f" [disc {self.disc_number} of {self.disc_count}]"
        return f"{text}, {len(self.tracks)} tracks"


def read_disc(device: str) -> Disc:
    """Read the table of contents of the CD in `device`."""
    try:
        import discid
    except Exception as exc:  # OSError when the libdiscid system library is missing
        raise DiscLookupUnavailable(
            "needs the 'discid' package and the libdiscid library "
            "(pip install 'cd-ripper[musicbrainz]'; apt install libdiscid0)"
        ) from exc

    try:
        disc = discid.read(device)
    except discid.DiscError as exc:
        raise DiscLookupUnavailable(f"could not read the disc in {device}: {exc}") from exc
    return Disc(id=disc.id, toc=disc.toc_string, track_count=len(disc.tracks))


def lookup_releases(disc: Disc) -> list[Release]:
    """Return the MusicBrainz releases that contain `disc`; empty when there is no match."""
    try:
        import musicbrainzngs
    except ImportError as exc:
        raise DiscLookupUnavailable(
            "needs the 'musicbrainzngs' package (pip install 'cd-ripper[musicbrainz]')"
        ) from exc

    musicbrainzngs.set_useragent(MUSICBRAINZ_APP, __version__, MUSICBRAINZ_CONTACT)
    try:
        result = musicbrainzngs.get_releases_by_discid(
            disc.id, toc=disc.toc, includes=_INCLUDES, cdstubs=False
        )
    except musicbrainzngs.ResponseError as exc:
        if getattr(exc.cause, "code", None) == 404:
            return []
        raise DiscLookupUnavailable(f"MusicBrainz lookup failed: {exc}") from exc
    except musicbrainzngs.WebServiceError as exc:
        raise DiscLookupUnavailable(f"could not reach MusicBrainz: {exc}") from exc
    return parse_releases(result, disc)


def parse_releases(result: dict, disc: Disc) -> list[Release]:
    """Turn a MusicBrainz disc-ID response into releases, using the medium that holds `disc`.

    An exact disc-ID match comes back under "disc"; a fuzzy table-of-contents match comes
    back as a top-level "release-list".
    """
    raw_releases = (result.get("disc") or {}).get("release-list") or result.get("release-list", [])
    releases = []
    for raw in raw_releases:
        medium = _matching_medium(raw, disc)
        if medium is None:
            continue
        album_artist = raw.get("artist-credit-phrase") or ""
        tracks = tuple(
            Track(
                number=int(t["position"]),
                title=t.get("title") or (t.get("recording") or {}).get("title") or "",
                artist=t.get("artist-credit-phrase")
                or (t.get("recording") or {}).get("artist-credit-phrase")
                or album_artist,
            )
            for t in medium.get("track-list", [])
        )
        releases.append(
            Release(
                id=raw["id"],
                title=raw.get("title") or "",
                artist=album_artist,
                date=raw.get("date") or "",
                country=raw.get("country") or "",
                disc_number=int(medium.get("position") or 1),
                disc_count=int(raw.get("medium-count") or len(raw.get("medium-list", []))),
                tracks=tracks,
            )
        )
    return releases


def _matching_medium(release: dict, disc: Disc) -> dict | None:
    media = release.get("medium-list", [])
    for medium in media:
        if any(d.get("id") == disc.id for d in medium.get("disc-list", [])):
            return medium
    for medium in media:
        if int(medium.get("track-count") or 0) == disc.track_count:
            return medium
    return None
