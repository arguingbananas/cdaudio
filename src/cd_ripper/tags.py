"""Write the tags cd_ripper uses, across FLAC, MP3 and WAV."""

from pathlib import Path

from mutagen.easyid3 import EasyID3
from mutagen.flac import FLAC
from mutagen.id3 import TALB, TCON, TDRC, TIT2, TPE1, TPE2, TPOS, TRCK, ID3NoHeaderError
from mutagen.wave import WAVE

# Easy tag names (as used by EasyID3 and FLAC) mapped to the ID3 frames WAV files carry.
_ID3_FRAMES = {
    "title": TIT2,
    "artist": TPE1,
    "albumartist": TPE2,
    "album": TALB,
    "date": TDRC,
    "genre": TCON,
    "tracknumber": TRCK,
    "discnumber": TPOS,
}


def write_tags(file_path: Path, tags: dict[str, str]):
    """Set easy-named tags (title, artist, album, ...) on a FLAC, MP3 or WAV file."""
    suffix = file_path.suffix.lower()
    if suffix == ".flac":
        audio = FLAC(file_path)
        for key, value in tags.items():
            audio[key] = value
        audio.save()
    elif suffix == ".mp3":
        try:
            audio = EasyID3(file_path)
        except ID3NoHeaderError:
            audio = EasyID3()
        for key, value in tags.items():
            audio[key] = value
        audio.save(file_path)
    elif suffix == ".wav":
        audio = WAVE(file_path)
        if audio.tags is None:
            audio.add_tags()
        for key, value in tags.items():
            audio.tags.add(_ID3_FRAMES[key](encoding=3, text=value))
        audio.save()
