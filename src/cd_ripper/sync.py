"""Copy a music library to a player (such as an iPod running Rockbox), adding and updating only."""

import os
import shutil
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

SYNC_EXTENSIONS = {".flac", ".mp3", ".wav", ".jpg", ".jpeg", ".png", ".bmp"}
# FAT32, which iPods and most players use, stores modification times to 2 seconds.
_MTIME_TOLERANCE = 2.0
_PARTIAL_PREFIX = ".cdripper-partial-"


class SyncError(RuntimeError):
    """The sync can't start. Raised before any file is copied."""


@dataclass
class SyncReport:
    """What happened to each file. `log` receives a line per copy or failure as it happens."""

    log: Callable[[str], None] = field(default=lambda message: None, repr=False)
    copied: list[Path] = field(default_factory=list)
    updated: list[Path] = field(default_factory=list)
    unchanged: list[Path] = field(default_factory=list)
    failed: list[tuple[Path, str]] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.failed

    def summary(self) -> str:
        text = (
            f"Copied {len(self.copied)} new, updated {len(self.updated)}, "
            f"{len(self.unchanged)} already up to date"
        )
        if self.failed:
            text += f", {len(self.failed)} failed"
        return text + "."


def _library_files(source: Path) -> list[Path]:
    """Files to sync, relative to `source`. Skips hidden files and folders, and folders
    starting with "_" (such as a rip's `_tmp` folder, whose files are still being written)."""
    files = []
    for dirpath, dirnames, filenames in os.walk(source):
        dirnames[:] = sorted(d for d in dirnames if not d.startswith((".", "_")))
        for name in sorted(filenames):
            if not name.startswith(".") and Path(name).suffix.lower() in SYNC_EXTENSIONS:
                files.append((Path(dirpath) / name).relative_to(source))
    return files


def _needs_copy(src: Path, dest: Path) -> str | None:
    """Return "new" or "changed" if `src` should be copied over `dest`, else None."""
    if not dest.exists():
        return "new"
    s, d = src.stat(), dest.stat()
    if s.st_size != d.st_size or s.st_mtime - d.st_mtime > _MTIME_TOLERANCE:
        return "changed"
    return None


def _copy(src: Path, dest: Path):
    """Copy under a temporary name, then rename, so an interrupted copy never looks finished."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    partial = dest.with_name(_PARTIAL_PREFIX + dest.name)
    try:
        shutil.copy2(src, partial)
        os.replace(partial, dest)
    except BaseException:
        partial.unlink(missing_ok=True)
        raise


def sync_library(
    source: Path,
    dest: Path,
    dry_run: bool = False,
    log: Callable[[str], None] = lambda message: None,
) -> SyncReport:
    """Copy new and changed music from `source` to `dest`. Nothing on `dest` is ever deleted.

    Raises SyncError, before copying anything, if a folder is missing or `dest` lacks space.
    """
    source, dest = source.resolve(), dest.resolve()
    if not source.is_dir():
        raise SyncError(f"library folder {source} does not exist")
    if not dest.parent.is_dir():
        raise SyncError(f"destination {dest.parent} does not exist (is the player mounted?)")

    report = SyncReport(log=log)
    plan = []
    for rel in _library_files(source):
        reason = _needs_copy(source / rel, dest / rel)
        if reason is None:
            report.unchanged.append(rel)
        else:
            plan.append((rel, reason))

    needed = sum((source / rel).stat().st_size for rel, _ in plan)
    if plan and not dry_run:
        dest.mkdir(parents=True, exist_ok=True)
        free = shutil.disk_usage(dest).free
        if needed > free:
            raise SyncError(
                f"not enough space on the player: {len(plan)} file(s) need "
                f"{needed / 1e9:.2f} GB, {free / 1e9:.2f} GB free"
            )

    verb = "would copy" if dry_run else "copied"
    for rel, reason in plan:
        if not dry_run:
            try:
                _copy(source / rel, dest / rel)
            except OSError as exc:
                report.failed.append((rel, str(exc)))
                report.log(f"  failed {rel.as_posix()}: {exc}")
                continue
        (report.copied if reason == "new" else report.updated).append(rel)
        report.log(f"  {verb} {rel.as_posix()}" + (" (changed)" if reason == "changed" else ""))
    return report
