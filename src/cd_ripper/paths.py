import re

UNKNOWN_ARTIST = "Unknown Artist"
UNKNOWN_ALBUM = "Unknown Album"


def safe_path_component(name: str | None, fallback: str) -> str:
    """Turn a tag value into a single, portable folder name.

    Path separators become "-" so the name can't create nested folders or
    escape its parent (e.g. ".."), characters Windows and macOS reject are
    dropped, and an empty result falls back to `fallback`.
    """
    if not name:
        return fallback
    name = re.sub(r"[/\\]", "-", name)
    name = re.sub(r"\s+", " ", name)
    name = re.sub(r'[*:?"<>|\x00-\x1f]', "", name)
    name = re.sub(r" {2,}", " ", name).strip(" .")
    return name or fallback


def sanitize_title(title: str) -> str:
    """Make a track title safe to use as part of a filename."""
    title = title.strip()
    title = re.sub(r"[\\/*:?\"<>|\x00-\x08\x0e-\x1f]+", "", title)
    title = re.sub(r"\s+", " ", title)
    return title.strip()
