import tomllib

import pytest
from click.testing import CliRunner

from cd_ripper import cli, drives
from cd_ripper.cli import main
from cd_ripper.drives import drive_name, load_offsets, lookup_offset, save_offset


@pytest.fixture
def fake_system(tmp_path, monkeypatch):
    """Two drives in a fake /sys, a /dev/cdrom link, and settings in a temporary folder."""
    sysfs = tmp_path / "sys"
    for block, vendor, model in (
        ("sr0", "HL-DT-ST", "DVDRAM GH24NSC0 "),  # drives pad these with spaces
        ("sr1", "Optiarc ", "DVD+-RW AD-7270H"),
    ):
        d = sysfs / block / "device"
        d.mkdir(parents=True)
        (d / "vendor").write_text(vendor + "\n")
        (d / "model").write_text(model + "\n")
    dev = tmp_path / "dev"
    dev.mkdir()
    for block in ("sr0", "sr1"):
        (dev / block).touch()
    (dev / "cdrom").symlink_to("sr0")
    monkeypatch.setattr(drives, "SYSFS", sysfs)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    return dev


def test_drive_names_come_from_sysfs_and_follow_links(fake_system):
    assert drive_name(str(fake_system / "sr0")) == "HL-DT-ST DVDRAM GH24NSC0"
    assert drive_name(str(fake_system / "sr1")) == "Optiarc DVD+-RW AD-7270H"
    assert drive_name(str(fake_system / "cdrom")) == "HL-DT-ST DVDRAM GH24NSC0"
    assert drive_name(str(fake_system / "nope")) is None


def test_offsets_are_stored_per_drive_and_kept(fake_system, tmp_path):
    path = save_offset("HL-DT-ST DVDRAM GH24NSC0", 6)
    save_offset("Optiarc DVD+-RW AD-7270H", 48)
    save_offset("HL-DT-ST DVDRAM GH24NSC0", 7)  # update one

    assert path == tmp_path / "config" / "cd-ripper" / "drives.toml"
    assert load_offsets() == {"HL-DT-ST DVDRAM GH24NSC0": 7, "Optiarc DVD+-RW AD-7270H": 48}
    assert tomllib.loads(path.read_text())["offsets"]["Optiarc DVD+-RW AD-7270H"] == 48
    assert lookup_offset(str(fake_system / "cdrom")) == ("HL-DT-ST DVDRAM GH24NSC0", 7)


def test_names_with_quotes_and_backslashes_survive(fake_system):
    name = 'Weird "Drive" \\ 1'
    save_offset(name, -30)
    assert load_offsets() == {name: -30}


def test_missing_settings_mean_no_offsets(fake_system):
    assert load_offsets() == {}
    assert lookup_offset(str(fake_system / "sr1")) == ("Optiarc DVD+-RW AD-7270H", None)


@pytest.mark.parametrize(
    "content", ["[offsets\n", '[offsets]\n"X" = "six"\n', '[offsets]\n"X" = true\n']
)
def test_broken_settings_are_a_clear_error(fake_system, tmp_path, content):
    path = tmp_path / "config" / "cd-ripper" / "drives.toml"
    path.parent.mkdir(parents=True)
    path.write_text(content)
    with pytest.raises(ValueError, match="drives.toml"):
        load_offsets()


def test_drive_offset_command(fake_system):
    runner = CliRunner()
    sr1 = str(fake_system / "sr1")

    shown = runner.invoke(main, ["drive-offset", "--drive", sr1])
    assert shown.exit_code == 0, shown.output
    assert "Optiarc DVD+-RW AD-7270H: no read offset stored" in shown.output

    stored = runner.invoke(main, ["drive-offset", "--drive", sr1, "--set", "48"])
    assert stored.exit_code == 0, stored.output
    assert "Stored read offset +48 for Optiarc DVD+-RW AD-7270H" in stored.output

    again = runner.invoke(main, ["drive-offset", "--drive", sr1])
    assert "Optiarc DVD+-RW AD-7270H: read offset +48" in again.output

    unknown = runner.invoke(main, ["drive-offset", "--drive", str(fake_system / "nope")])
    assert unknown.exit_code == 1
    assert "can't identify the drive" in unknown.output


def test_rip_auto_offset_end_to_end(fake_system, monkeypatch):
    """The real lookup (no fake), from drive to stored offset to rip_cd."""
    save_offset("Optiarc DVD+-RW AD-7270H", 48)
    seen = {}
    monkeypatch.setattr(cli, "rip_cd", lambda *a, **kw: seen.update(kw))

    result = CliRunner().invoke(main, ["rip", "--no-lookup", "--drive", str(fake_system / "sr1")])

    assert result.exit_code == 0, result.output
    assert seen["read_offset"] == 48
    assert "Read offset +48 for Optiarc DVD+-RW AD-7270H" in result.output
