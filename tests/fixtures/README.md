# Test fixtures

`mb_discid_multidisc.json` and `mb_discid_editions.json` are trimmed copies of MusicBrainz web service responses (`get_releases_by_discid` with the `artists`, `recordings` and `artist-credits` includes) for the discs `arIS30RPWowvwNEqsqdDnZzDGhk-` (disc 2 of a two-disc compilation) and `xp5tz6rE4OHrBafj0bLfDRMGK48-` (one album released in three editions). They were fetched on 2026-12-02 and cut down to the fields the tests use.

They contain only core MusicBrainz data (release, recording and track titles, artist credit names, dates, countries and IDs). MusicBrainz releases its core data under CC0 (public domain): https://musicbrainz.org/doc/About/Data_License

Tests read these files and never contact MusicBrainz.
