import os
import shutil
from pathlib import Path

import pytest
from click.testing import CliRunner

from cd_ripper import sync
from cd_ripper.cli import main
from cd_ripper.sync import SyncError, sync_library


def _write(path: Path, data: bytes = b"audio", mtime: float | None = None) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    if mtime is not None:
        os.utime(path, (mtime, mtime))
    return path


@pytest.fixture
def library(tmp_path):
    lib = tmp_path / "rips"
    _write(lib / "Band" / "Album" / "01 - One.flac", b"one")
    _write(lib / "Band" / "Album" / "02 - Two.flac", b"two")
    _write(lib / "Band" / "Album" / "cover.jpg", b"jpg")
    _write(lib / "Band" / "Album" / "notes.txt", b"not music")  # not synced
    _write(lib / "Band" / "Album" / ".hidden.flac", b"x")  # hidden: not synced
    _write(lib / "_tmp" / "track01.cdda.wav", b"rip in progress")  # still being written
    _write(lib / ".Trash" / "old.flac", b"x")
    return lib


def _tree(root: Path) -> list[str]:
    return sorted(p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file())


def test_first_sync_copies_music_and_covers_only(tmp_path, library):
    player = tmp_path / "ipod" / "Music"
    (tmp_path / "ipod").mkdir()
    lines = []

    report = sync_library(library, player, log=lines.append)

    assert _tree(player) == [
        "Band/Album/01 - One.flac",
        "Band/Album/02 - Two.flac",
        "Band/Album/cover.jpg",
    ]
    assert len(report.copied) == 3 and report.ok
    assert report.summary() == "Copied 3 new, updated 0, 0 already up to date."
    assert "  copied Band/Album/01 - One.flac" in lines
    # Modification times are kept, so the next sync can tell nothing changed.
    src, dst = library / "Band/Album/01 - One.flac", player / "Band/Album/01 - One.flac"
    assert abs(src.stat().st_mtime - dst.stat().st_mtime) < 1


def test_second_sync_copies_nothing(tmp_path, library):
    (tmp_path / "ipod").mkdir()
    player = tmp_path / "ipod" / "Music"
    sync_library(library, player)

    report = sync_library(library, player)

    assert report.copied == [] and report.updated == []
    assert len(report.unchanged) == 3


def test_new_rips_are_added(tmp_path, library):
    (tmp_path / "ipod").mkdir()
    player = tmp_path / "ipod" / "Music"
    sync_library(library, player)
    _write(library / "Other" / "Record" / "01 - New.flac", b"new")

    report = sync_library(library, player)

    assert [p.as_posix() for p in report.copied] == ["Other/Record/01 - New.flac"]
    assert (player / "Other/Record/01 - New.flac").read_bytes() == b"new"


def test_changed_files_are_updated(tmp_path, library):
    (tmp_path / "ipod").mkdir()
    player = tmp_path / "ipod" / "Music"
    sync_library(library, player)
    t = (library / "Band/Album/01 - One.flac").stat().st_mtime
    # A tag fix that changes the size, and one that keeps it but is newer.
    _write(library / "Band/Album/01 - One.flac", b"one, retagged", mtime=t + 60)
    _write(library / "Band/Album/02 - Two.flac", b"TWO", mtime=t + 60)

    report = sync_library(library, player)

    assert sorted(p.name for p in report.updated) == ["01 - One.flac", "02 - Two.flac"]
    assert (player / "Band/Album/02 - Two.flac").read_bytes() == b"TWO"


def test_mtimes_within_fat32_resolution_count_as_unchanged(tmp_path, library):
    (tmp_path / "ipod").mkdir()
    player = tmp_path / "ipod" / "Music"
    sync_library(library, player)
    dst = player / "Band/Album/01 - One.flac"
    t = dst.stat().st_mtime
    os.utime(dst, (t - 1.9, t - 1.9))  # FAT32 rounds times to 2 seconds

    report = sync_library(library, player)

    assert report.updated == []


def test_nothing_on_the_player_is_ever_deleted(tmp_path, library):
    (tmp_path / "ipod").mkdir()
    player = tmp_path / "ipod" / "Music"
    sync_library(library, player)
    _write(player / "Only" / "On Player.mp3", b"keep me")
    shutil.rmtree(library / "Band")

    sync_library(library, player)

    assert (player / "Only/On Player.mp3").read_bytes() == b"keep me"
    assert (player / "Band/Album/01 - One.flac").exists()


def test_dry_run_changes_nothing(tmp_path, library):
    (tmp_path / "ipod").mkdir()
    player = tmp_path / "ipod" / "Music"
    lines = []

    report = sync_library(library, player, dry_run=True, log=lines.append)

    assert not player.exists()
    assert len(report.copied) == 3
    assert "  would copy Band/Album/cover.jpg" in lines


def test_not_enough_space_stops_before_copying(tmp_path, library, monkeypatch):
    (tmp_path / "ipod").mkdir()
    player = tmp_path / "ipod" / "Music"
    monkeypatch.setattr(
        sync.shutil, "disk_usage", lambda path: shutil._ntuple_diskusage(100, 99, 1)
    )

    with pytest.raises(SyncError, match="not enough space on the player"):
        sync_library(library, player)
    assert _tree(player) == []


def test_missing_player_is_a_clear_error(tmp_path, library):
    with pytest.raises(SyncError, match="is the player mounted"):
        sync_library(library, tmp_path / "not-mounted" / "Music")


def test_a_failed_copy_leaves_no_partial_file(tmp_path, library, monkeypatch):
    (tmp_path / "ipod").mkdir()
    player = tmp_path / "ipod" / "Music"
    real_copy2 = shutil.copy2

    def flaky_copy(src, dst, **kwargs):
        if Path(src).name == "02 - Two.flac":
            Path(dst).write_bytes(b"half")  # simulate the cable being pulled mid-copy
            raise OSError("device disconnected")
        return real_copy2(src, dst, **kwargs)

    monkeypatch.setattr(sync.shutil, "copy2", flaky_copy)

    report = sync_library(library, player)

    assert [p.name for p, _ in report.failed] == ["02 - Two.flac"]
    assert not report.ok
    assert _tree(player) == ["Band/Album/01 - One.flac", "Band/Album/cover.jpg"]


def test_cli_sync_reports_and_exits(tmp_path, library):
    (tmp_path / "ipod").mkdir()
    player = tmp_path / "ipod" / "Music"
    runner = CliRunner()

    dry = runner.invoke(main, ["sync", str(library), str(player), "--dry-run"])
    assert dry.exit_code == 0, dry.output
    assert dry.output.endswith("Dry run: Copied 3 new, updated 0, 0 already up to date.\n")
    assert not player.exists()

    real = runner.invoke(main, ["sync", str(library), str(player)])
    assert real.exit_code == 0, real.output
    assert "Copied 3 new" in real.output

    missing = runner.invoke(main, ["sync", str(library), str(tmp_path / "gone" / "Music")])
    assert missing.exit_code == 1
    assert "is the player mounted" in missing.output
