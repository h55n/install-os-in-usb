"""Tests for removable drive detection."""

from __future__ import annotations

import json
import subprocess

import pytest

from install_os_in_usb.core import disks

LSBLK_OUTPUT = {
    "blockdevices": [
        {"name": "sda", "model": "Samsung SSD", "size": "512110190592", "rm": False,
         "tran": "nvme", "type": "disk"},
        {"name": "sdb", "model": "SanDisk Ultra", "size": "64023257088", "rm": True,
         "tran": "usb", "type": "disk"},
        {"name": "sdb1", "model": None, "size": "64023257088", "rm": True,
         "tran": "usb", "type": "part"},
        {"name": "sdc", "model": None, "size": "32000000000", "rm": False,
         "tran": "usb", "type": "disk"},
    ]
}


def test_linux_lists_only_usb_or_removable_disks(monkeypatch):
    monkeypatch.setattr(disks.platform, "system", lambda: "Linux")
    monkeypatch.setattr(
        disks.subprocess,
        "run",
        lambda cmd, **kw: subprocess.CompletedProcess(
            cmd, 0, stdout=json.dumps(LSBLK_OUTPUT), stderr=""
        ),
    )
    found = disks.list_removable_disks()
    devices = [d.device for d in found]
    assert devices == ["/dev/sdb", "/dev/sdc"]
    assert "/dev/sda" not in devices


def test_linux_converts_the_size_to_gigabytes(monkeypatch):
    monkeypatch.setattr(disks.platform, "system", lambda: "Linux")
    monkeypatch.setattr(
        disks.subprocess,
        "run",
        lambda cmd, **kw: subprocess.CompletedProcess(
            cmd, 0, stdout=json.dumps(LSBLK_OUTPUT), stderr=""
        ),
    )
    sdb = next(d for d in disks.list_removable_disks() if d.device == "/dev/sdb")
    assert round(sdb.size_gb) == 64
    assert sdb.model == "SanDisk Ultra"


def test_linux_falls_back_when_the_model_is_missing(monkeypatch):
    monkeypatch.setattr(disks.platform, "system", lambda: "Linux")
    monkeypatch.setattr(
        disks.subprocess,
        "run",
        lambda cmd, **kw: subprocess.CompletedProcess(
            cmd, 0, stdout=json.dumps(LSBLK_OUTPUT), stderr=""
        ),
    )
    sdc = next(d for d in disks.list_removable_disks() if d.device == "/dev/sdc")
    assert sdc.model == "Sconosciuto"


def test_linux_returns_nothing_when_lsblk_is_missing(monkeypatch):
    monkeypatch.setattr(disks.platform, "system", lambda: "Linux")

    def missing(cmd, **kwargs):
        raise FileNotFoundError("lsblk")

    monkeypatch.setattr(disks.subprocess, "run", missing)
    assert disks.list_removable_disks() == []


def test_unsupported_systems_report_no_disks(monkeypatch):
    monkeypatch.setattr(disks.platform, "system", lambda: "Darwin")
    assert disks.list_removable_disks() == []


def test_windows_parses_a_single_disk(monkeypatch):
    payload = {"Number": 2, "FriendlyName": "Kingston DataTraveler", "Size": 32000000000}
    monkeypatch.setattr(disks.platform, "system", lambda: "Windows")
    monkeypatch.setattr(
        disks.subprocess,
        "run",
        lambda cmd, **kw: subprocess.CompletedProcess(
            cmd, 0, stdout=json.dumps(payload), stderr=""
        ),
    )
    found = disks.list_removable_disks()
    assert len(found) == 1
    assert found[0].device == r"\\.\PhysicalDrive2"
    assert found[0].model == "Kingston DataTraveler"


def test_windows_parses_several_disks(monkeypatch):
    payload = [
        {"Number": 1, "FriendlyName": "A", "Size": 16000000000},
        {"Number": 3, "FriendlyName": "B", "Size": 64000000000},
    ]
    monkeypatch.setattr(disks.platform, "system", lambda: "Windows")
    monkeypatch.setattr(
        disks.subprocess,
        "run",
        lambda cmd, **kw: subprocess.CompletedProcess(
            cmd, 0, stdout=json.dumps(payload), stderr=""
        ),
    )
    assert [d.device for d in disks.list_removable_disks()] == [
        r"\\.\PhysicalDrive1",
        r"\\.\PhysicalDrive3",
    ]


def test_windows_handles_no_usb_disks(monkeypatch):
    monkeypatch.setattr(disks.platform, "system", lambda: "Windows")
    monkeypatch.setattr(
        disks.subprocess,
        "run",
        lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, stdout="", stderr=""),
    )
    assert disks.list_removable_disks() == []


def test_disk_is_hashable_so_it_can_live_in_a_combo_box():
    disk = disks.Disk(device="/dev/sdz", model="Test", size_gb=8.0, removable=True)
    assert {disk, disk} == {disk}


# ----------------------------------------------------------------------
# Never offer the system's own disk
# ----------------------------------------------------------------------
def fake_lsblk(monkeypatch, payload: dict) -> None:
    monkeypatch.setattr(disks.platform, "system", lambda: "Linux")
    monkeypatch.setattr(
        disks.subprocess,
        "run",
        lambda cmd, **kw: subprocess.CompletedProcess(
            cmd, 0, stdout=json.dumps(payload), stderr=""
        ),
    )


def test_linux_hides_the_usb_stick_a_live_system_booted_from(monkeypatch):
    fake_lsblk(monkeypatch, {"blockdevices": [
        {"name": "sdb", "model": "Live Stick", "size": 16000000000, "rm": True,
         "tran": "usb", "type": "disk", "children": [
             {"name": "sdb1", "type": "part", "mountpoint": "/cdrom"},
         ]},
        {"name": "sdc", "model": "Target", "size": 64000000000, "rm": True,
         "tran": "usb", "type": "disk", "children": [
             {"name": "sdc1", "type": "part", "mountpoint": "/media/mario/DATI"},
         ]},
    ]})
    assert [d.device for d in disks.list_removable_disks()] == ["/dev/sdc"]


def test_linux_hides_a_usb_disk_holding_root_through_lvm_and_luks(monkeypatch):
    fake_lsblk(monkeypatch, {"blockdevices": [
        {"name": "sda", "model": "USB SSD", "size": 500000000000, "rm": False,
         "tran": "usb", "type": "disk", "children": [
             {"name": "sda1", "type": "part", "mountpoint": "/boot/efi"},
             {"name": "sda2", "type": "part", "children": [
                 {"name": "luks", "type": "crypt", "children": [
                     {"name": "vg-root", "type": "lvm", "mountpoints": ["/"]},
                 ]},
             ]},
         ]},
    ]})
    assert disks.list_removable_disks() == []


def test_linux_reads_old_lsblk_string_flags(monkeypatch):
    # Older util-linux prints "0"/"1"; bool("0") would be True.
    fake_lsblk(monkeypatch, {"blockdevices": [
        {"name": "sda", "model": "SATA", "size": "1", "rm": "0", "tran": "sata",
         "type": "disk"},
        {"name": "sdb", "model": "Stick", "size": "8000000000", "rm": "1", "tran": None,
         "type": "disk"},
    ]})
    assert [d.device for d in disks.list_removable_disks()] == ["/dev/sdb"]


def test_linux_records_size_in_bytes_and_serial(monkeypatch):
    fake_lsblk(monkeypatch, {"blockdevices": [
        {"name": "sdb", "model": "Stick", "size": 8000000000, "rm": True, "tran": "usb",
         "type": "disk", "serial": " ABC123 "},
    ]})
    (disk,) = disks.list_removable_disks()
    assert disk.size_bytes == 8000000000
    assert disk.serial == "ABC123"


def test_windows_hides_the_boot_and_system_disks(monkeypatch):
    payload = [
        {"Number": 1, "FriendlyName": "Windows To Go", "Size": 64000000000,
         "IsBoot": True, "IsSystem": True},
        {"Number": 2, "FriendlyName": "Target", "Size": 32000000000,
         "SerialNumber": "XYZ", "IsBoot": False, "IsSystem": False},
    ]
    monkeypatch.setattr(disks.platform, "system", lambda: "Windows")
    monkeypatch.setattr(
        disks.subprocess,
        "run",
        lambda cmd, **kw: subprocess.CompletedProcess(
            cmd, 0, stdout=json.dumps(payload), stderr=""
        ),
    )
    (disk,) = disks.list_removable_disks()
    assert disk.device == r"\\.\PhysicalDrive2"
    assert disk.serial == "XYZ"


# ----------------------------------------------------------------------
# Too small (#3)
# ----------------------------------------------------------------------
def make_disk(size_bytes: int, **kwargs) -> disks.Disk:
    options = {"device": "/dev/sdz", "model": "Test", "size_gb": size_bytes / disks.GB,
               "removable": True, "size_bytes": size_bytes}
    options.update(kwargs)
    return disks.Disk(**options)


def test_required_size_is_three_times_the_iso_with_a_floor():
    assert disks.required_label_gb(1 * disks.GB, disks.InstallMode.VM) == 16
    assert disks.required_disk_bytes(6 * disks.GB, disks.InstallMode.VM) == 18 * disks.GB
    assert disks.required_label_gb(6 * disks.GB, disks.InstallMode.VM) == 18
    assert disks.required_label_gb(1 * disks.GB, disks.InstallMode.WINDOWS_OFFLINE) == 32


@pytest.mark.parametrize(
    ("size", "mode"),
    [
        (15_400_000_000, disks.InstallMode.VM),  # a stick sold as "16 GB"
        (15_400_000_000, disks.InstallMode.LINUX_OFFLINE),
        (30_700_000_000, disks.InstallMode.WINDOWS_OFFLINE),  # sold as "32 GB"
    ],
)
def test_drives_sold_at_the_minimum_size_are_accepted(size, mode):
    disks.check_capacity(1 * disks.GB, make_disk(size), mode)


def test_a_drive_well_below_the_floor_names_the_label_size():
    with pytest.raises(disks.BackendError, match="servono almeno 16 GB, il disco ne ha 8"):
        disks.check_capacity(1 * disks.GB, make_disk(8 * disks.GB), disks.InstallMode.VM)


def test_a_drive_of_exactly_the_required_size_is_accepted():
    disks.check_capacity(6 * disks.GB, make_disk(18 * disks.GB), disks.InstallMode.VM)


def test_a_drive_one_byte_short_is_refused_with_both_sizes():
    with pytest.raises(disks.BackendError) as excinfo:
        disks.check_capacity(
            6 * disks.GB, make_disk(18 * disks.GB - 1), disks.InstallMode.VM
        )
    message = str(excinfo.value)
    assert "servono almeno 18 GB" in message
    assert "il disco ne ha 17,9" in message


def test_the_message_names_both_sizes_in_whole_gigabytes():
    with pytest.raises(disks.BackendError, match="servono almeno 32 GB, il disco ne ha 8"):
        disks.check_capacity(
            4 * disks.GB, make_disk(8 * disks.GB), disks.InstallMode.WINDOWS_OFFLINE
        )


def test_an_unknown_size_is_not_refused():
    disks.check_capacity(
        6 * disks.GB, make_disk(0, size_gb=0.0), disks.InstallMode.VM
    )


@pytest.mark.parametrize(
    ("size", "text"),
    [(32 * disks.GB, "32"), (15_900_000_000, "15,9"), (7_999_999_999, "7,9")],
)
def test_format_gb_never_rounds_a_drive_up(size, text):
    assert disks.format_gb(size) == text


# ----------------------------------------------------------------------
# The ISO's own drive
# ----------------------------------------------------------------------
def test_the_drive_holding_the_iso_is_refused():
    with pytest.raises(disks.BackendError, match="ISO si trova proprio sul disco"):
        disks.check_not_source("/media/x.iso", make_disk(64 * disks.GB), {"/dev/sdz"})


def test_another_drive_is_accepted():
    disks.check_not_source("/media/x.iso", make_disk(64 * disks.GB), {"/dev/sda"})


def test_linux_disks_holding_follows_a_partition_to_its_disk(monkeypatch, tmp_path):
    # /sys/dev/block/8:17 -> .../block/sdb/sdb1, which has a "partition" file.
    sysfs = tmp_path / "sys"
    partition = sysfs / "devices" / "block" / "sdb" / "sdb1"
    partition.mkdir(parents=True)
    (partition / "partition").write_text("1")
    real_exists, real_realpath = disks.os.path.exists, disks.os.path.realpath

    def fake_path(path: str) -> str:
        return str(partition) if path == "/sys/dev/block/8:17" else path

    class FakeStat:
        st_dev = disks.os.makedev(8, 17) if hasattr(disks.os, "makedev") else 0

    if not hasattr(disks.os, "makedev"):
        pytest.skip("os.makedev is POSIX-only")
    monkeypatch.setattr(disks.os, "stat", lambda path: FakeStat())
    monkeypatch.setattr(disks.os.path, "exists", lambda p: real_exists(fake_path(p)))
    monkeypatch.setattr(disks.os.path, "realpath", lambda p: real_realpath(fake_path(p)))
    assert disks._linux_disks_holding("/media/x.iso") == {"/dev/sdb"}


# ----------------------------------------------------------------------
# Still the same drive, right before erasing it
# ----------------------------------------------------------------------
def test_identity_uses_bytes_and_falls_back_to_gigabytes():
    assert make_disk(8 * disks.GB).identity().size_bytes == 8 * disks.GB
    legacy = disks.Disk(device="/dev/sdz", model="T", size_gb=8.0, removable=True)
    assert legacy.identity().size_bytes == 8 * disks.GB


def test_identity_mismatch_ignores_unknown_values():
    expected = disks.DiskIdentity(model="Stick", size_bytes=8, serial="")
    actual = disks.DiskIdentity(model="", size_bytes=8, serial="NEW")
    assert disks.identity_mismatch(expected, actual) == ""


def test_identity_mismatch_names_what_changed():
    expected = disks.DiskIdentity(model="Stick", size_bytes=8 * disks.GB, serial="A")
    actual = disks.DiskIdentity(model="Other", size_bytes=64 * disks.GB, serial="B")
    text = disks.identity_mismatch(expected, actual)
    assert "serie B" in text
    assert "64 GB invece di 8 GB" in text
    assert "Other" in text


def test_ensure_unchanged_accepts_the_same_drive():
    disk = make_disk(8 * disks.GB, serial="A")
    disks.ensure_unchanged("/dev/sdz", disk.identity(), [disk])


def test_ensure_unchanged_refuses_a_swapped_drive():
    picked = make_disk(8 * disks.GB, serial="A")
    now = make_disk(64 * disks.GB, serial="B", model="Hard disk di backup")
    with pytest.raises(disks.BackendError, match="non è più il disco che hai scelto"):
        disks.ensure_unchanged("/dev/sdz", picked.identity(), [now])


def test_ensure_unchanged_refuses_an_unplugged_drive():
    picked = make_disk(8 * disks.GB)
    with pytest.raises(disks.BackendError, match="non è più collegato"):
        disks.ensure_unchanged("/dev/sdz", picked.identity(), [])


def test_ensure_unchanged_without_an_expectation_does_nothing(monkeypatch):
    monkeypatch.setattr(disks, "list_removable_disks", list)
    disks.ensure_unchanged("/dev/sdz", None)



def test_lsblk_is_asked_for_every_mount_point_first(monkeypatch):
    calls: list[list[str]] = []

    def run(cmd, **kwargs):
        calls.append(cmd)
        if "MOUNTPOINTS" in cmd[-1]:
            raise subprocess.CalledProcessError(1, cmd, "", "unknown column: MOUNTPOINTS")
        return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(LSBLK_OUTPUT), stderr="")

    monkeypatch.setattr(disks.platform, "system", lambda: "Linux")
    monkeypatch.setattr(disks.subprocess, "run", run)
    # An older lsblk refuses MOUNTPOINTS: the listing is asked again without it.
    assert [d.device for d in disks.list_removable_disks()] == ["/dev/sdb", "/dev/sdc"]
    assert "MOUNTPOINTS" in calls[0][-1]
    assert "MOUNTPOINTS" not in calls[1][-1]


def test_a_btrfs_root_listed_only_in_mountpoints_is_hidden(monkeypatch):
    fake_lsblk(monkeypatch, {"blockdevices": [
        {"name": "sdb", "model": "USB SSD", "size": 500000000000, "rm": False, "tran": "usb",
         "type": "disk", "children": [
             {"name": "sdb1", "type": "part", "mountpoint": "/home",
              "mountpoints": ["/home", "/"]},
         ]},
    ]})
    assert disks.list_removable_disks() == []


def test_disks_holding_asks_findmnt_when_sysfs_has_no_answer(monkeypatch):
    # btrfs gives files an anonymous device number with no /sys/dev/block entry.
    def run(cmd, **kwargs):
        if cmd[0] == "findmnt":
            return subprocess.CompletedProcess(cmd, 0, "/dev/sdb2[/@home]\n", "")
        return subprocess.CompletedProcess(cmd, 0, "/dev/sdb2 part\n/dev/sdb  disk\n", "")

    monkeypatch.setattr(disks.subprocess, "run", run)
    assert disks._linux_disks_by_findmnt("/home/mario/x.iso") == {"/dev/sdb"}


def test_disks_holding_by_findmnt_ignores_network_and_virtual_filesystems(monkeypatch):
    monkeypatch.setattr(
        disks.subprocess,
        "run",
        lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, "server:/export\n", ""),
    )
    assert disks._linux_disks_by_findmnt("/mnt/nfs/x.iso") == set()
