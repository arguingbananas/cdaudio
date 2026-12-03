"""Read and write the tags cd_ripper uses, across FLAC, MP3 and WAV."""

from pathlib import Path

from mutagen import File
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


def read_tags(file_path: Path) -> dict[str, str] | None:
    """Return the easy-named tags `write_tags` sets (first value of each).

    Returns None if mutagen doesn't recognise the file as audio, and raises
    MutagenError if it is audio but can't be read.
    """
    if file_path.suffix.lower() == ".wav":
        tags = WAVE(file_path).tags
        if tags is None:
            return {}
        return {
            key: str(frame.text[0])
            for key, frame_class in _ID3_FRAMES.items()
            if (frame := tags.get(frame_class.__name__)) and frame.text
        }

    audio = File(file_path, easy=True)
    if audio is None:
        return None
    return {key: str(values[0]) for key in _ID3_FRAMES if (values := audio.get(key))}
