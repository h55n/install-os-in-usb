"""Tests for the removable-media boot path check (core/esp.py)."""

from __future__ import annotations

import contextlib
import json
import subprocess

import pytest

from install_os_in_usb.core import esp


def files(*paths: str) -> dict[str, str]:
    return {path.lower(): path for path in paths}


# ----------------------------------------------------------------------
# The plan
# ----------------------------------------------------------------------
def test_an_existing_removable_loader_is_left_alone():
    plan = esp.plan_fallback(files("EFI/Boot/bootx64.efi", "EFI/ubuntu/shimx64.efi"))
    assert plan.status == "ok"
    assert plan.copies == ()


def test_windows_gets_its_boot_manager_on_the_removable_path():
    plan = esp.plan_fallback(files("EFI/Microsoft/Boot/bootmgfw.efi", "EFI/Microsoft/Boot/BCD"))
    assert plan.status == "repair"
    assert plan.copies == (("EFI/Microsoft/Boot/bootmgfw.efi", "EFI/BOOT/BOOTX64.EFI"),)


def test_a_signed_linux_gets_shim_with_grub_next_to_it():
    plan = esp.plan_fallback(files(
        "EFI/debian/shimx64.efi", "EFI/debian/grubx64.efi",
        "EFI/debian/mmx64.efi", "EFI/debian/grub.cfg", "EFI/debian/BOOTX64.CSV",
    ))
    assert plan.status == "repair"
    assert dict(plan.copies) == {
        "EFI/debian/shimx64.efi": "EFI/BOOT/BOOTX64.EFI",
        "EFI/debian/grubx64.efi": "EFI/BOOT/grubx64.efi",
        "EFI/debian/mmx64.efi": "EFI/BOOT/mmx64.efi",
        "EFI/debian/grub.cfg": "EFI/BOOT/grub.cfg",
    }
    assert plan.source == "EFI/debian/shimx64.efi"


def test_an_unsigned_linux_gets_grub_itself():
    plan = esp.plan_fallback(files("EFI/arch/grubx64.efi"))
    assert plan.copies == (("EFI/arch/grubx64.efi", "EFI/BOOT/BOOTX64.EFI"),)


def test_opensuse_names_are_recognised():
    # openSUSE builds shim to look for "grub.efi" and "MokManager.efi": the
    # companions keep those names, or shim would not find them.
    plan = esp.plan_fallback(files(
        "EFI/opensuse/shim.efi", "EFI/opensuse/grub.efi",
        "EFI/opensuse/MokManager.efi", "EFI/opensuse/grub.cfg", "EFI/opensuse/boot.csv",
    ))
    assert plan.status == "repair"
    assert dict(plan.copies) == {
        "EFI/opensuse/shim.efi": "EFI/BOOT/BOOTX64.EFI",
        "EFI/opensuse/grub.efi": "EFI/BOOT/grub.efi",
        "EFI/opensuse/MokManager.efi": "EFI/BOOT/MokManager.efi",
        "EFI/opensuse/grub.cfg": "EFI/BOOT/grub.cfg",
    }


def test_a_signed_chain_wins_over_a_bare_loader_in_another_directory():
    plan = esp.plan_fallback(files(
        "EFI/arch/grubx64.efi", "EFI/ubuntu/shimx64.efi", "EFI/ubuntu/grubx64.efi",
    ))
    assert plan.source == "EFI/ubuntu/shimx64.efi"


def test_systemd_boot_is_copied_as_bootctl_would():
    plan = esp.plan_fallback(files(
        "EFI/systemd/systemd-bootx64.efi", "loader/loader.conf", "EFI/Linux/arch.efi",
    ))
    assert plan.copies == (("EFI/systemd/systemd-bootx64.efi", "EFI/BOOT/BOOTX64.EFI"),)


def test_a_loader_left_in_efi_boot_under_its_own_name_is_used():
    plan = esp.plan_fallback(files("EFI/BOOT/grubx64.efi", "EFI/BOOT/grub.cfg"))
    assert plan.status == "repair"
    # grub.cfg is already where the copied loader will look for it.
    assert plan.copies == (("EFI/BOOT/grubx64.efi", "EFI/BOOT/BOOTX64.EFI"),)


def test_a_kernel_without_a_boot_manager_is_named_not_called_unrecognised():
    plan = esp.plan_fallback(files("EFI/Linux/arch-linux.efi"))
    assert plan.status == "missing"
    assert any("EFI/Linux/arch-linux.efi" in note for note in plan.notes)


def test_nothing_usable_is_reported_as_missing():
    assert esp.plan_fallback(files("EFI/tools/shell.efi", "startup.nsh")).status == "missing"
    assert esp.plan_fallback({}).status == "missing"


# ----------------------------------------------------------------------
# shim's fbx64.efi: one rule for every backend
# ----------------------------------------------------------------------
def test_shims_fallback_is_kept_when_it_is_what_starts_the_drive():
    # Ubuntu and Fedora: shim as BOOTX64.EFI, GRUB only in EFI/<vendor>/.
    # Without fbx64.efi shim would look for EFI/BOOT/grubx64.efi and stop.
    ubuntu = files(
        "EFI/BOOT/BOOTX64.EFI", "EFI/BOOT/fbx64.efi", "EFI/BOOT/mmx64.efi",
        "EFI/ubuntu/shimx64.efi", "EFI/ubuntu/grubx64.efi", "EFI/ubuntu/BOOTX64.CSV",
    )
    assert esp.fallback_verdict(ubuntu) == "keep"
    assert esp.fallback_verdict(ubuntu, shim=True) == "keep"


def test_shims_fallback_goes_when_the_drive_starts_without_it():
    complete = files("EFI/BOOT/BOOTX64.EFI", "EFI/BOOT/grubx64.efi", "EFI/BOOT/fbx64.efi")
    assert esp.fallback_verdict(complete) == "remove"
    assert esp.fallback_verdict(complete, shim=True) == "remove"
    # BOOTX64.EFI is known not to be shim: nothing ever reads fbx64.efi.
    bare = files("EFI/BOOT/BOOTX64.EFI", "EFI/BOOT/fbx64.efi")
    assert esp.fallback_verdict(bare, shim=False) == "remove"


def test_no_fallback_no_verdict():
    assert esp.fallback_verdict(files("EFI/BOOT/BOOTX64.EFI", "EFI/BOOT/grubx64.efi")) is None


# ----------------------------------------------------------------------
# Applying it to a mounted ESP
# ----------------------------------------------------------------------
def make_esp(root, layout: dict[str, bytes]) -> None:
    for path, data in layout.items():
        target = root.joinpath(*path.split("/"))
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)


def test_repair_copies_the_loader_and_reports_it(tmp_path):
    make_esp(tmp_path, {"EFI/ubuntu/shimx64.efi": b"shim", "EFI/ubuntu/grubx64.efi": b"grub"})
    messages = esp.repair_fallback(str(tmp_path))
    assert (tmp_path / "EFI" / "BOOT" / "BOOTX64.EFI").read_bytes() == b"shim"
    assert (tmp_path / "EFI" / "BOOT" / "grubx64.efi").read_bytes() == b"grub"
    assert "Aggiunto EFI/BOOT/BOOTX64.EFI" in messages[0]


def test_repair_leaves_a_working_drive_untouched(tmp_path):
    make_esp(tmp_path, {"EFI/BOOT/BOOTX64.EFI": b"original", "EFI/debian/grubx64.efi": b"g"})
    messages = esp.repair_fallback(str(tmp_path))
    assert (tmp_path / "EFI" / "BOOT" / "BOOTX64.EFI").read_bytes() == b"original"
    assert "presente" in messages[0]


def test_repair_never_overwrites_what_is_already_next_to_the_loader(tmp_path):
    make_esp(tmp_path, {
        "EFI/debian/shimx64.efi": b"shim", "EFI/debian/grubx64.efi": b"grub",
        "EFI/debian/grub.cfg": b"vendor config", "EFI/BOOT/grub.cfg": b"the user's own",
    })
    messages = esp.repair_fallback(str(tmp_path))
    boot = tmp_path / "EFI" / "BOOT"
    assert (boot / "grub.cfg").read_bytes() == b"the user's own"
    assert (boot / "BOOTX64.EFI").read_bytes() == b"shim"
    assert (boot / "grubx64.efi").read_bytes() == b"grub"
    assert any("EFI/BOOT/grub.cfg" in message and "rimasto" in message for message in messages)


def test_the_loader_firmware_starts_is_the_last_file_to_appear(tmp_path, monkeypatch):
    make_esp(tmp_path, {
        "EFI/debian/shimx64.efi": b"shim", "EFI/debian/grubx64.efi": b"grub",
        "EFI/debian/mmx64.efi": b"mm", "EFI/debian/grub.cfg": b"cfg",
    })
    appeared: list[str] = []
    replace = esp.os.replace

    def recording(source, target):
        replace(source, target)
        appeared.append(esp.os.path.basename(target))

    monkeypatch.setattr(esp.os, "replace", recording)
    esp.repair_fallback(str(tmp_path))
    assert sorted(appeared[:-1]) == ["grub.cfg", "grubx64.efi", "mmx64.efi"]
    assert appeared[-1] == "BOOTX64.EFI"


def test_a_copy_that_fails_half_way_leaves_no_loader_to_start(tmp_path, monkeypatch):
    make_esp(tmp_path, {"EFI/debian/shimx64.efi": b"shim", "EFI/debian/grubx64.efi": b"grub"})
    copy = esp.shutil.copyfileobj

    def partition_full(reader, writer):
        if writer.name.endswith("BOOTX64.EFI.tmp"):
            writer.write(b"sh")
            raise OSError(28, "No space left on device")
        copy(reader, writer)

    monkeypatch.setattr(esp.shutil, "copyfileobj", partition_full)
    with pytest.raises(OSError, match="No space left"):
        esp.repair_fallback(str(tmp_path))
    # The dependency is there and whole; the name firmware starts is not
    # there at all, truncated or otherwise.
    boot = tmp_path / "EFI" / "BOOT"
    assert sorted(path.name for path in boot.iterdir()) == ["grubx64.efi"]
    assert (boot / "grubx64.efi").read_bytes() == b"grub"


def test_repair_keeps_the_fallback_an_installed_ubuntu_depends_on(tmp_path):
    make_esp(tmp_path, {
        "EFI/BOOT/BOOTX64.EFI": b"shim", "EFI/BOOT/fbx64.efi": b"fb",
        "EFI/ubuntu/shimx64.efi": b"shim", "EFI/ubuntu/grubx64.efi": b"grub",
    })
    messages = esp.repair_fallback(str(tmp_path))
    assert (tmp_path / "EFI" / "BOOT" / "fbx64.efi").exists()
    assert any("fbx64.efi" in message and "rimasto" in message for message in messages)


def test_repair_removes_the_fallback_once_the_chain_is_complete_without_it(tmp_path):
    make_esp(tmp_path, {
        "EFI/BOOT/BOOTX64.EFI": b"shim", "EFI/BOOT/grubx64.efi": b"grub",
        "EFI/BOOT/fbx64.efi": b"fb",
    })
    messages = esp.repair_fallback(str(tmp_path))
    boot = tmp_path / "EFI" / "BOOT"
    assert sorted(path.name for path in boot.iterdir()) == ["BOOTX64.EFI", "grubx64.efi"]
    assert any("Rimosso fbx64.efi" in message for message in messages)


def test_a_repair_that_installs_shim_and_grub_drops_a_stale_fallback(tmp_path):
    make_esp(tmp_path, {
        "EFI/debian/shimx64.efi": b"shim", "EFI/debian/grubx64.efi": b"grub",
        "EFI/BOOT/fbx64.efi": b"fb",
    })
    esp.repair_fallback(str(tmp_path))
    boot = tmp_path / "EFI" / "BOOT"
    assert sorted(path.name for path in boot.iterdir()) == ["BOOTX64.EFI", "grubx64.efi"]


# ----------------------------------------------------------------------
# An ESP an installer has just written
# ----------------------------------------------------------------------
def test_a_freshly_written_esp_needs_the_removable_loader(tmp_path):
    make_esp(tmp_path, {"EFI/debian/grubx64.efi": b"grub"})
    with pytest.raises(esp.BackendError, match=r"BOOTX64\.EFI"):
        esp.check_removable_loader(str(tmp_path))


def test_shim_without_grub_next_to_it_is_not_a_portable_drive(tmp_path):
    # The signed GRUB went to EFI/debian instead: BOOTX64.EFI exists, and
    # the first real PC stops at "Failed to open \EFI\BOOT\grubx64.efi".
    make_esp(tmp_path, {"EFI/BOOT/BOOTX64.EFI": b"shim", "EFI/debian/grubx64.efi": b"grub"})
    with pytest.raises(esp.BackendError, match=r"grubx64\.efi"):
        esp.check_removable_loader(str(tmp_path), shim=True)


def test_a_bare_loader_needs_nothing_next_to_it(tmp_path):
    make_esp(tmp_path, {"EFI/BOOT/BOOTX64.EFI": b"grub"})
    assert esp.check_removable_loader(str(tmp_path), shim=False) == []


def test_a_complete_shim_chain_passes_and_loses_its_fallback(tmp_path):
    make_esp(tmp_path, {
        "EFI/BOOT/BOOTX64.EFI": b"shim", "EFI/BOOT/grubx64.efi": b"grub",
        "EFI/BOOT/mmx64.efi": b"mm", "EFI/BOOT/fbx64.efi": b"fb",
    })
    messages = esp.check_removable_loader(str(tmp_path), shim=True)
    assert not (tmp_path / "EFI" / "BOOT" / "fbx64.efi").exists()
    assert any("Rimosso fbx64.efi" in message for message in messages)


def test_repair_warns_when_there_is_nothing_to_copy(tmp_path):
    make_esp(tmp_path, {"notes.txt": b"x"})
    assert esp.repair_fallback(str(tmp_path))[0].startswith("Attenzione")


# ----------------------------------------------------------------------
# The best-effort wrapper
# ----------------------------------------------------------------------
def test_ensure_fallback_loader_repairs_the_mounted_esp(tmp_path, monkeypatch):
    make_esp(tmp_path, {"EFI/Microsoft/Boot/bootmgfw.efi": b"bootmgr"})

    @contextlib.contextmanager
    def mounted(device):
        yield str(tmp_path)

    monkeypatch.setattr(esp, "mounted_esp", mounted)
    messages = esp.ensure_fallback_loader(r"\\.\PhysicalDrive2")
    assert (tmp_path / "EFI" / "BOOT" / "BOOTX64.EFI").read_bytes() == b"bootmgr"
    assert "Aggiunto" in messages[0]


def test_ensure_fallback_loader_says_when_there_is_no_esp(monkeypatch):
    @contextlib.contextmanager
    def nothing(device):
        yield None

    monkeypatch.setattr(esp, "mounted_esp", nothing)
    assert "nessuna partizione EFI" in esp.ensure_fallback_loader("/dev/sdz")[0]


def test_ensure_fallback_loader_never_raises(monkeypatch):
    @contextlib.contextmanager
    def broken(device):
        raise esp.BackendError("impossibile montare /dev/sdz1")
        yield  # pragma: no cover

    monkeypatch.setattr(esp, "mounted_esp", broken)
    messages = esp.ensure_fallback_loader("/dev/sdz")
    assert "controllo dei file di avvio non riuscito" in messages[0]


# ----------------------------------------------------------------------
# Finding and mounting the ESP on Linux
# ----------------------------------------------------------------------
def fake_run(monkeypatch, responses: dict[str, subprocess.CompletedProcess]):
    calls: list[list[str]] = []

    def run(command, **kwargs):
        calls.append(command)
        key = " ".join(command[:2])
        return responses.get(key, subprocess.CompletedProcess(command, 0, "", ""))

    monkeypatch.setattr(esp.subprocess, "run", run)
    return calls


def test_linux_esp_partition_is_found_by_its_gpt_type(monkeypatch):
    tree = {"blockdevices": [{"path": "/dev/sdz", "type": "disk", "children": [
        {"path": "/dev/sdz1", "type": "part", "parttype": esp.ESP_TYPE_GUID.upper()},
        {"path": "/dev/sdz2", "type": "part",
         "parttype": "0fc63daf-8483-4772-8e79-3d69d8477de4"},
    ]}]}
    fake_run(monkeypatch, {"lsblk -J": subprocess.CompletedProcess([], 0, json.dumps(tree), "")})
    assert esp.linux_esp_partition("/dev/sdz") == "/dev/sdz1"


def test_linux_esp_partition_is_none_without_an_esp(monkeypatch):
    tree = {"blockdevices": [{"path": "/dev/sdz", "type": "disk"}]}
    fake_run(monkeypatch, {"lsblk -J": subprocess.CompletedProcess([], 0, json.dumps(tree), "")})
    assert esp.linux_esp_partition("/dev/sdz") is None


def test_a_failing_lsblk_is_an_error_not_a_missing_esp(monkeypatch):
    fake_run(monkeypatch, {
        "lsblk -J": subprocess.CompletedProcess([], 32, "", "lsblk: unknown column: PATH"),
    })
    with pytest.raises(esp.BackendError, match="unknown column: PATH"):
        esp.linux_esp_partition("/dev/sdz")


def test_unreadable_lsblk_output_is_an_error(monkeypatch):
    fake_run(monkeypatch, {"lsblk -J": subprocess.CompletedProcess([], 0, "not json", "")})
    with pytest.raises(esp.BackendError, match="lsblk"):
        esp.linux_esp_partition("/dev/sdz")


def test_the_user_is_told_lsblk_failed_rather_than_that_there_is_no_esp(monkeypatch):
    monkeypatch.setattr(esp.platform, "system", lambda: "Linux")
    fake_run(monkeypatch, {
        "lsblk -J": subprocess.CompletedProcess([], 32, "", "lsblk: unknown column: PATH"),
    })
    message = esp.ensure_fallback_loader("/dev/sdz")[0]
    assert "nessuna partizione EFI" not in message
    assert "lsblk" in message and "unknown column: PATH" in message


@pytest.mark.parametrize(
    "output",
    ["Mounted /dev/sdz1 at /media/mario/ESP.\n", "Mounted /dev/sdz1 at /media/mario/ESP\n"],
)
def test_linux_mount_goes_through_udisks_and_unmounts_after(monkeypatch, output):
    calls = fake_run(monkeypatch, {
        "lsblk -no": subprocess.CompletedProcess([], 0, "\n", ""),
        "udisksctl mount": subprocess.CompletedProcess([], 0, output, ""),
    })
    with esp._linux_mounted("/dev/sdz1") as root:
        assert root == "/media/mario/ESP"
    assert ["udisksctl", "unmount", "-b", "/dev/sdz1", "--no-user-interaction"] in calls


def test_linux_mount_reuses_an_existing_mount(monkeypatch):
    calls = fake_run(monkeypatch, {
        "lsblk -no": subprocess.CompletedProcess([], 0, "/media/mario/ESP\n", ""),
    })
    with esp._linux_mounted("/dev/sdz1") as root:
        assert root == "/media/mario/ESP"
    assert not any(command[0] == "udisksctl" for command in calls)


def test_linux_mount_failure_is_an_error(monkeypatch):
    fake_run(monkeypatch, {
        "udisksctl mount": subprocess.CompletedProcess([], 1, "", "Not authorized"),
    })
    with pytest.raises(esp.BackendError, match="Not authorized"), esp._linux_mounted("/dev/sdz1"):
        pass



def test_linux_mount_finds_the_mount_point_when_the_message_is_unexpected(monkeypatch):
    answers = iter(["\n", "/media/mario/ESP\n"])

    def run(command, **kwargs):
        if command[:2] == ["lsblk", "-no"]:
            return subprocess.CompletedProcess(command, 0, next(answers), "")
        if command[:2] == ["udisksctl", "mount"]:
            return subprocess.CompletedProcess(command, 0, "Montato /dev/sdz1 in ESP\n", "")
        return subprocess.CompletedProcess(command, 0, "", "")

    calls: list[list[str]] = []
    monkeypatch.setattr(esp.subprocess, "run", lambda c, **k: calls.append(c) or run(c))
    with esp._linux_mounted("/dev/sdz1") as root:
        assert root == "/media/mario/ESP"
    assert ["udisksctl", "unmount", "-b", "/dev/sdz1", "--no-user-interaction"] in calls


def test_linux_mount_never_leaves_the_esp_mounted_when_lost(monkeypatch):
    calls = fake_run(monkeypatch, {
        "udisksctl mount": subprocess.CompletedProcess([], 0, "???\n", ""),
    })
    with pytest.raises(esp.BackendError), esp._linux_mounted("/dev/sdz1"):
        pass
    assert ["udisksctl", "unmount", "-b", "/dev/sdz1", "--no-user-interaction"] in calls


# ----------------------------------------------------------------------
# Finding and mounting the ESP on Windows
# ----------------------------------------------------------------------
# Every other test replaces mounted_esp, so without these the code that
# builds PowerShell command lines and mounts a user's partition never ran.
ESP_FILTER = "{ $_.GptType -eq '{" + esp.ESP_TYPE_GUID + "}' }"


class FakePowerShell:
    """Answers the three cmdlets _windows_mounted() runs, and remembers them."""

    def __init__(self, partition: str = "1\n", add: int = 0, remove: int = 0) -> None:
        self.partition, self.add, self.remove = partition, add, remove
        self.scripts: list[str] = []

    def __call__(self, command, **kwargs):
        assert command[:3] == ["powershell", "-NoProfile", "-Command"]
        script = command[3]
        self.scripts.append(script)
        if script.startswith("Get-Partition"):
            return subprocess.CompletedProcess(command, 0, self.partition, "")
        if script.startswith("Add-PartitionAccessPath"):
            return subprocess.CompletedProcess(command, self.add, "", "Accesso negato.")
        if script.startswith("Remove-PartitionAccessPath"):
            return subprocess.CompletedProcess(command, self.remove, "", "Il volume è in uso.")
        raise AssertionError(f"unexpected script: {script}")


@pytest.fixture
def powershell(monkeypatch, tmp_path):
    fake = FakePowerShell()
    monkeypatch.setattr(esp.subprocess, "run", fake)
    folder = tmp_path / "install-os-in-usb-esp-x"
    monkeypatch.setattr(esp.tempfile, "mkdtemp", lambda prefix: folder.mkdir() or str(folder))
    fake.folder = folder
    return fake


def test_windows_mounts_the_esp_of_that_disk_on_an_empty_folder(powershell):
    with esp._windows_mounted(r"\\.\PhysicalDrive3") as root:
        assert root == str(powershell.folder)
        assert powershell.folder.is_dir()
    target = f"-DiskNumber 3 -PartitionNumber 1 -AccessPath '{powershell.folder}\\'"
    assert powershell.scripts == [
        f"Get-Partition -DiskNumber 3 | Where-Object {ESP_FILTER} | "
        "Select-Object -First 1 -ExpandProperty PartitionNumber",
        f"Add-PartitionAccessPath {target}",
        f"Remove-PartitionAccessPath {target}",
    ]
    assert not powershell.folder.exists()


def test_a_folder_with_an_apostrophe_cannot_end_the_powershell_string(
    powershell, monkeypatch, tmp_path
):
    # %TEMP% is under the user's own folder: C:\Users\D'Amico\AppData\...
    folder = tmp_path / "D'Amico" / "install-os-in-usb-esp-x"
    monkeypatch.setattr(
        esp.tempfile, "mkdtemp", lambda prefix: folder.mkdir(parents=True) or str(folder)
    )
    with esp._windows_mounted(r"\\.\PhysicalDrive3"):
        pass
    quoted = str(folder).replace("'", "''")
    assert f"-AccessPath '{quoted}\\'" in powershell.scripts[1]
    assert powershell.scripts[1].count("'") % 2 == 0


def test_a_windows_disk_without_an_esp_is_not_mounted(powershell):
    powershell.partition = "\n"
    with esp._windows_mounted(r"\\.\PhysicalDrive3") as root:
        assert root is None
    assert len(powershell.scripts) == 1


def test_a_name_that_is_not_a_windows_disk_is_never_passed_to_powershell(powershell):
    with esp._windows_mounted("/dev/sdz; Remove-Item C:\\") as root:
        assert root is None
    assert powershell.scripts == []


def test_a_failed_windows_mount_is_an_error_and_leaves_no_folder(powershell):
    powershell.add = 1
    with pytest.raises(esp.BackendError, match="Accesso negato"), esp._windows_mounted(
        r"\\.\PhysicalDrive3"
    ):
        pass
    assert not powershell.folder.exists()
    assert not any(script.startswith("Remove-") for script in powershell.scripts)


def test_a_failed_windows_unmount_is_reported_not_passed_over(powershell):
    # The partition stays mounted under %TEMP%: the drive is not safe to pull.
    powershell.remove = 1
    with pytest.raises(esp.BackendError, match="rimasta montata") as stuck, esp._windows_mounted(
        r"\\.\PhysicalDrive3"
    ):
        pass
    assert "Il volume è in uso" in str(stuck.value)
    assert str(powershell.folder) in str(stuck.value)
    assert powershell.folder.exists()  # still a mount point: not ours to remove


def test_the_check_is_still_reported_when_only_the_unmount_failed(powershell, monkeypatch):
    monkeypatch.setattr(esp.platform, "system", lambda: "Windows")
    powershell.remove = 1
    make_esp(powershell.folder.parent / "esp", {"EFI/Microsoft/Boot/bootmgfw.efi": b"bootmgr"})
    monkeypatch.setattr(
        esp.tempfile, "mkdtemp", lambda prefix: str(powershell.folder.parent / "esp")
    )
    check = esp.check_fallback_loader(r"\\.\PhysicalDrive3")
    assert check.status == "repaired" and check.bootable
    assert "Aggiunto EFI/BOOT/BOOTX64.EFI" in check.lines[0]
    assert "rimasta montata" in check.lines[-1]


@pytest.mark.parametrize(
    ("system", "expected"), [("Windows", "windows"), ("Linux", "linux"), ("Darwin", None)]
)
def test_mounted_esp_goes_to_the_code_for_this_system(monkeypatch, system, expected):
    @contextlib.contextmanager
    def windows(device):
        yield "windows"

    @contextlib.contextmanager
    def linux(partition):
        yield "linux"

    monkeypatch.setattr(esp.platform, "system", lambda: system)
    monkeypatch.setattr(esp, "_windows_mounted", windows)
    monkeypatch.setattr(esp, "_linux_mounted", linux)
    monkeypatch.setattr(esp, "linux_esp_partition", lambda device: "/dev/sdz1")
    with esp.mounted_esp("/dev/sdz") as root:
        assert root == expected
