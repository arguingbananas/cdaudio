"""Identify CD drives and remember each one's read offset."""

import os
import tomllib
from pathlib import Path

SYSFS = Path("/sys/class/block")
_HEADER = """\
# Read offsets of CD drives, in samples, as listed by AccurateRip
# (http://www.accuraterip.com/driveoffsets.htm). Keys are the drive's vendor and model
# as it reports them; see them with `cdripper drive-offset --drive /dev/sr0`.
# Written by `cdripper drive-offset --set`; editing by hand is fine too.
"""


def config_path() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config"
    return Path(base) / "cd-ripper" / "drives.toml"


def drive_name(device: str, sysfs: Path | None = None) -> str | None:
    """The drive's "VENDOR MODEL" (e.g. "HL-DT-ST DVDRAM GH24NSC0"), or None if unknown.

    `device` may be a link such as /dev/cdrom; it is resolved to the real drive first.
    """
    sysfs = sysfs or SYSFS
    block = Path(os.path.realpath(device)).name
    parts = []
    for field in ("vendor", "model"):
        try:
            parts.append((sysfs / block / "device" / field).read_text().strip())
        except OSError:
            return None
    name = " ".join(p for p in parts if p)
    return name or None


def load_offsets(path: Path | None = None) -> dict[str, int]:
    path = path or config_path()
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except tomllib.TOMLDecodeError as exc:
        raise ValueError(f"{path} is not valid TOML: {exc}") from exc
    offsets = data.get("offsets", {})
    if not isinstance(offsets, dict) or not all(
        isinstance(v, int) and not isinstance(v, bool) for v in offsets.values()
    ):
        raise ValueError(
            f'{path}: [offsets] must map drive names to whole numbers, e.g. "LG X" = 6'
        )
    return dict(offsets)


def save_offset(name: str, offset: int, path: Path | None = None) -> Path:
    """Store `offset` for drive `name`, keeping the other drives' entries."""
    path = path or config_path()
    offsets = load_offsets(path)
    offsets[name] = offset
    lines = [_HEADER, "[offsets]"]
    for key in sorted(offsets):
        escaped = key.replace("\\", "\\\\").replace('"', '\\"')
        lines.append(f'"{escaped}" = {offsets[key]}')
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
    os.replace(tmp, path)
    return path


def lookup_offset(device: str, sysfs: Path | None = None, path: Path | None = None):
    """Return (drive name or None, stored offset or None) for `device`."""
    name = drive_name(device, sysfs)
    if name is None:
        return None, None
    return name, load_offsets(path).get(name)
