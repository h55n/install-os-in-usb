"""Tests for the offline Debian/Ubuntu backend.

No test touches a real disk, needs root or the network: the ISO is a small
synthetic ISO9660 image built in ``tmp_path``, and every command wrapper of
the backend is replaced with a recorder.
"""

from __future__ import annotations

import dataclasses
import io
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from isoimage import build_iso

from install_os_in_usb.backends import linux_offline
from install_os_in_usb.backends.base import (
    OFFERED_LOCALES,
    OFFERED_TIME_ZONES,
    BackendError,
    InstallMode,
    InstallRequest,
    UserSettings,
)
from install_os_in_usb.backends.linux_offline import (
    ESP_MOUNT,
    LinuxOfflineBackend,
    bootloader_commands,
    chroot_mounts,
    find_squashfs,
    fstab_content,
    hostname_content,
    hostname_of,
    iso_entries,
    localtime_target,
    mkfs_commands,
    partition_commands,
    partition_devices,
    unsquashfs_percent,
    unsquashfs_total,
    user_commands,
    validate_request,
)


@pytest.fixture
def debian_iso(tmp_path):
    return build_iso(
        tmp_path / "debian.iso",
        {
            "live/filesystem.squashfs": b"SQUASHFS-CONTENT",
            "live/vmlinuz": b"KERNEL",
            "README.txt": b"hello",
        },
    )


# ----------------------------------------------------------------------
# ISO9660 parsing
# ----------------------------------------------------------------------
def test_iso_entries_lists_nested_files(debian_iso):
    assert iso_entries(debian_iso) == [
        "live/filesystem.squashfs",
        "live/vmlinuz",
        "readme.txt",
    ]


def test_iso_index_rejects_a_non_iso_file(tmp_path):
    fake = tmp_path / "not.iso"
    fake.write_bytes(b"\x00" * 4096)
    with pytest.raises(BackendError, match="ISO9660"):
        linux_offline.iso_index(str(fake))


def test_extract_iso_file_writes_exactly_the_requested_file(tmp_path, debian_iso):
    destination = tmp_path / "out.squashfs"
    chunks: list[tuple[int, int]] = []
    linux_offline.extract_iso_file(
        debian_iso,
        "live/filesystem.squashfs",
        destination,
        on_chunk=lambda copied, total: chunks.append((copied, total)),
    )
    assert destination.read_bytes() == b"SQUASHFS-CONTENT"
    assert chunks == [(16, 16)]


def test_extract_iso_file_rejects_a_missing_entry(tmp_path, debian_iso):
    with pytest.raises(BackendError, match="non trovato"):
        linux_offline.extract_iso_file(debian_iso, "casper/nope", tmp_path / "out")


# ----------------------------------------------------------------------
# Squashfs detection
# ----------------------------------------------------------------------
@pytest.mark.parametrize(
    ("entries", "expected"),
    [
        (["casper/filesystem.squashfs"], "casper/filesystem.squashfs"),
        (["LIVE/FILESYSTEM.SQUASHFS"], "live/filesystem.squashfs"),
        (["/casper/filesystem.squashfs"], "casper/filesystem.squashfs"),
        (["isolinux/vmlinuz"], None),
        ([], None),
    ],
)
def test_find_squashfs(entries, expected):
    assert find_squashfs(entries) == expected


# ----------------------------------------------------------------------
# Partition plan
# ----------------------------------------------------------------------
@pytest.mark.parametrize(
    ("device", "expected"),
    [
        ("/dev/sdb", ("/dev/sdb1", "/dev/sdb2")),
        ("/dev/nvme0n1", ("/dev/nvme0n1p1", "/dev/nvme0n1p2")),
        ("/dev/loop0", ("/dev/loop0p1", "/dev/loop0p2")),
    ],
)
def test_partition_devices(device, expected):
    assert partition_devices(device) == expected


def test_partition_commands_create_a_gpt_with_an_esp_and_a_root():
    commands = partition_commands("/dev/sdz")
    flattened = [" ".join(command) for command in commands]
    assert commands[0] == ["wipefs", "-a", "/dev/sdz"]
    assert "mklabel gpt" in flattened[1]
    assert "mkpart ESP fat32 1MiB 513MiB" in flattened[2]
    assert "set 1 esp on" in flattened[3]
    assert "mkpart root ext4 513MiB 100%" in flattened[4]
    assert commands[-1] == ["udevadm", "settle"]


def test_partition_commands_honour_a_custom_esp_size():
    commands = partition_commands("/dev/sdz", esp_size_mib=256)
    assert "1MiB 257MiB" in " ".join(commands[2])
    assert "257MiB 100%" in " ".join(commands[4])


def test_mkfs_commands_format_fat32_and_ext4():
    commands = mkfs_commands("/dev/sdz1", "/dev/sdz2")
    assert commands[0][:2] == ["mkfs.vfat", "-F"]
    assert commands[0][-1] == "/dev/sdz1"
    assert commands[1][0] == "mkfs.ext4"
    assert commands[1][-1] == "/dev/sdz2"


# ----------------------------------------------------------------------
# fstab and system files
# ----------------------------------------------------------------------
def test_fstab_uses_uuids_and_never_device_names():
    text = fstab_content("1111-2222", "AAAA-BBBB")
    assert "UUID=1111-2222  /" in text
    assert f"UUID=AAAA-BBBB  {ESP_MOUNT}" in text
    assert "/dev/" not in text


def test_fstab_mounts_the_esp_on_boot_efi():
    assert f"{ESP_MOUNT}  vfat" in fstab_content("root", "esp")


def test_hostname_falls_back_to_the_user_name():
    assert hostname_of(UserSettings(username="mario")) == "mario"
    assert hostname_of(UserSettings(username="mario", hostname="pc-mario")) == "pc-mario"
    assert hostname_content(UserSettings(username="mario")) == "mario\n"


def test_localtime_target_is_a_zoneinfo_path():
    settings = UserSettings(timezone="Europe/Rome")
    assert localtime_target(settings) == "/usr/share/zoneinfo/Europe/Rome"


# ----------------------------------------------------------------------
# Chroot command lists
# ----------------------------------------------------------------------
ROOT = "/mnt/target"


def under(base: str, suffix: str) -> str:
    """Join a path exactly the way the backend does.

    The backend builds every path with ``os.path.join``, which uses a
    backslash on Windows.  Writing the expectations with a forward slash made
    seven of these tests fail on the Windows CI job even though the backend
    itself only ever runs on Linux.
    """
    return os.path.join(base, suffix)
SETTINGS = UserSettings(
    full_name="Mario Rossi", username="mario", password="segreta",
    hostname="pc-mario", locale="it_IT.UTF-8", timezone="Europe/Rome",
)


def test_user_commands_create_the_account_and_its_password():
    commands = user_commands(ROOT, SETTINGS)
    assert commands[0].argv[:4] == ("chroot", ROOT, "useradd", "-m")
    assert "mario" in commands[0].argv
    assert "Mario Rossi" in commands[0].argv
    assert commands[1].argv == ("chroot", ROOT, "usermod", "-aG", "sudo", "mario")
    chpasswd = next(command for command in commands if "chpasswd" in command.argv)
    assert chpasswd.argv == ("chroot", ROOT, "chpasswd")
    assert chpasswd.stdin == "mario:segreta\n"
    # The password must never appear on the command line.
    assert all("segreta" not in " ".join(command.argv) for command in commands)


def test_user_commands_skip_the_password_when_it_is_empty():
    commands = user_commands(ROOT, UserSettings(username="mario"))
    assert all("chpasswd" not in command.argv for command in commands)


def test_user_commands_are_empty_without_a_user_name():
    assert user_commands(ROOT, UserSettings()) == []


def test_bootloader_commands_use_a_removable_uefi_grub():
    commands = bootloader_commands(ROOT)
    grub = next(command.argv for command in commands if "grub-install" in command.argv)
    assert grub[:3] == ("chroot", ROOT, "grub-install")
    assert "--target=x86_64-efi" in grub
    assert f"--efi-directory={ESP_MOUNT}" in grub
    assert "--removable" in grub
    assert "--uefi-secure-boot" not in grub
    assert commands[-1].argv[-1] == "/boot/grub/grub.cfg"


def test_bootloader_commands_answer_debconf_before_grub_install():
    # The installed system's own GRUB upgrades must keep EFI/BOOT current and
    # never write a boot entry into the NVRAM of the PC it is plugged into.
    commands = bootloader_commands(ROOT)
    assert commands[0].argv == ("chroot", ROOT, "debconf-set-selections")
    assert "grub2/force_efi_extra_removable boolean true" in commands[0].stdin
    assert "grub2/update_nvram boolean false" in commands[0].stdin


def test_bootloader_commands_ask_for_secure_boot_explicitly():
    commands = bootloader_commands(ROOT, secure_boot=True)
    grub = next(command.argv for command in commands if "grub-install" in command.argv)
    assert "--uefi-secure-boot" in grub
    assert "--removable" in grub


def test_secure_boot_needs_both_the_signed_shim_and_the_signed_grub(tmp_path):
    root = tmp_path / "root"
    shim = root / "usr/lib/shim/shimx64.efi.signed.latest"
    grub = root / "usr/lib/grub/x86_64-efi-signed/grubx64.efi.signed"
    assert linux_offline.secure_boot_available(str(root)) is False
    shim.parent.mkdir(parents=True)
    shim.write_bytes(b"shim")
    assert linux_offline.secure_boot_available(str(root)) is False
    grub.parent.mkdir(parents=True)
    grub.write_bytes(b"grub")
    assert linux_offline.secure_boot_available(str(root)) is True


def test_user_commands_add_the_desktop_groups_that_exist():
    commands = user_commands(ROOT, SETTINGS)
    groups = next(command for command in commands if "getent" in " ".join(command.argv))
    script = groups.argv[groups.argv.index("-c") + 1]
    for group in ("audio", "video", "plugdev", "netdev"):
        assert group in script
    # Each group is checked first, so an image without one does not fail...
    assert 'getent group "$g"' in script
    # ...and the user name is an argument, never part of the script text.
    assert "mario" not in script
    assert groups.argv[-1] == "mario"


def test_the_desktop_groups_script_skips_absent_groups(tmp_path):
    # Run the generated script for real, with getent and usermod faked.
    import shutil as real_shutil

    sh = real_shutil.which("sh")
    if sh is None or os.name == "nt":
        pytest.skip("needs a POSIX shell")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "usermod.log"
    (bin_dir / "getent").write_text('#!/bin/sh\n[ "$2" = audio ] || [ "$2" = plugdev ]\n')
    (bin_dir / "usermod").write_text(f'#!/bin/sh\necho "$@" >> {log}\n')
    for tool in ("getent", "usermod"):
        (bin_dir / tool).chmod(0o755)
    env = {"PATH": f"{bin_dir}:/usr/bin:/bin"}
    subprocess.run(
        [sh, "-c", linux_offline.desktop_groups_script(), "sh", "mario"], env=env, check=True
    )
    assert log.read_text().splitlines() == ["-aG audio mario", "-aG plugdev mario"]


# ----------------------------------------------------------------------
# System language (#56)
# ----------------------------------------------------------------------
@pytest.mark.parametrize(
    ("locale", "listed"),
    [
        ("es_ES.UTF-8", "es_ES.utf8"),
        ("it_IT.utf8", "it_IT.utf8"),
        ("ca_ES.UTF-8@valencia", "ca_ES.utf8@valencia"),
        ("sr_RS@latin", "sr_RS@latin"),
        ("de_DE", "de_DE"),
        ("en_US.ISO-8859-15", "en_US.iso885915"),
        ("ja_JP.EUC-JP", "ja_JP.eucjp"),
        ("C.UTF-8", "C.utf8"),
    ],
)
def test_normalised_locale_is_the_name_locale_a_lists(locale, listed):
    assert linux_offline.normalised_locale(locale) == listed


def test_locale_commands_pass_the_locale_as_arguments():
    settings = UserSettings(username="mario", locale="es_ES.UTF-8")
    (command,) = linux_offline.locale_commands(ROOT, settings)
    assert command.argv[:4] == ("chroot", ROOT, "sh", "-c")
    script = command.argv[4]
    assert "es_ES" not in script
    assert command.argv[5:] == ("sh", "es_ES.UTF-8", "es_ES.utf8", "es_ES", "utf8")


SUPPORTED_LINES = (
    "es_ES.UTF-8 UTF-8\n"
    "es_ES ISO-8859-1\n"
    # As Debian and Ubuntu really list it: no codeset in the name.
    "ca_ES@valencia UTF-8\n"
    "it_IT.UTF-8 UTF-8\n"
    "xx_XX.UTF-8 UTF-8\n"
)


@pytest.fixture
def locale_system(tmp_path):
    """A pretend Debian/Ubuntu with ``locale``, ``locale-gen`` and ``localedef`` faked.

    ``locale -a`` lists the file ``generated``; the fake generators append
    ``$GENERATES`` to it and log how they were called.
    """
    sh = shutil.which("sh")
    if sh is None or os.name == "nt":
        pytest.skip("needs a POSIX shell")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    generated = tmp_path / "generated"
    generated.write_text("C\nC.utf8\nPOSIX\n")
    log = tmp_path / "calls.log"
    (bin_dir / "locale").write_text(f'#!/bin/sh\n[ "$1" = -a ] && cat {generated}\n')
    for tool in ("locale-gen", "localedef"):
        (bin_dir / tool).write_text(
            f'#!/bin/sh\necho "{tool} $*" >> {log}\n'
            f'[ -z "${{GENERATES:-}}" ] || echo "$GENERATES" >> {generated}\n'
        )
    for tool in ("locale", "locale-gen", "localedef"):
        (bin_dir / tool).chmod(0o755)
    supported = tmp_path / "SUPPORTED"
    supported.write_text(SUPPORTED_LINES)
    system = {
        "sh": sh,
        "bin": bin_dir,
        "log": log,
        "generated": generated,
        "supported": supported,
        "locale_gen": tmp_path / "locale.gen",
    }

    def run(locale, generates="", without=()):
        for tool in without:
            (bin_dir / tool).unlink()
        script = linux_offline.generate_locale_script(
            str(system["supported"]), str(system["locale_gen"])
        )
        env = {"PATH": f"{bin_dir}:/usr/bin:/bin", "GENERATES": generates}
        return subprocess.run(
            [
                sh, "-c", script, "sh", locale, linux_offline.normalised_locale(locale),
                *linux_offline._without_codeset(locale),
            ],
            env=env, capture_output=True, text=True, check=False,
        )

    system["run"] = run
    return system


def calls(system):
    log = system["log"]
    return log.read_text().splitlines() if log.exists() else []


def test_a_locale_already_there_is_left_alone(locale_system):
    locale_system["locale_gen"].write_text("# es_ES.UTF-8 UTF-8\n")
    result = locale_system["run"]("C.UTF-8")
    assert result.returncode == 0, result.stdout
    assert calls(locale_system) == []
    assert locale_system["locale_gen"].read_text() == "# es_ES.UTF-8 UTF-8\n"


def test_debian_layout_uncomments_the_line_and_runs_locale_gen(locale_system):
    locale_gen = locale_system["locale_gen"]
    locale_gen.write_text("# en_US.UTF-8 UTF-8\n# es_ES.UTF-8 UTF-8\n# es_ES ISO-8859-1\n")
    result = locale_system["run"]("es_ES.UTF-8", generates="es_ES.utf8")
    assert result.returncode == 0, result.stdout
    # Only that line, and the rest of the file as it was.
    assert locale_gen.read_text() == "# en_US.UTF-8 UTF-8\nes_ES.UTF-8 UTF-8\n# es_ES ISO-8859-1\n"
    assert calls(locale_system) == ["locale-gen "]


def test_debian_layout_appends_a_line_the_file_does_not_have(locale_system):
    locale_gen = locale_system["locale_gen"]
    locale_gen.write_text("# en_US.UTF-8 UTF-8\n")
    result = locale_system["run"]("it_IT.UTF-8", generates="it_IT.utf8")
    assert result.returncode == 0, result.stdout
    assert locale_gen.read_text() == "# en_US.UTF-8 UTF-8\nit_IT.UTF-8 UTF-8\n"


def test_a_missing_locale_gen_is_created_with_the_line(locale_system):
    # Both locale-gen scripts exit doing nothing when the file is missing.
    result = locale_system["run"]("ca_ES.UTF-8@valencia", generates="ca_ES.utf8@valencia")
    assert result.returncode == 0, result.stdout
    assert locale_system["locale_gen"].read_text() == "ca_ES@valencia UTF-8\n"
    # A second run finds the line and does not write it again.
    locale_system["generated"].write_text("C.utf8\n")
    locale_system["run"]("ca_ES.UTF-8@valencia", generates="ca_ES.utf8@valencia")
    assert locale_system["locale_gen"].read_text() == "ca_ES@valencia UTF-8\n"


def test_without_locale_gen_localedef_compiles_it(locale_system):
    result = locale_system["run"](
        "ca_ES.UTF-8@valencia", generates="ca_ES.utf8@valencia", without=("locale-gen",)
    )
    assert result.returncode == 0, result.stdout
    assert calls(locale_system) == ["localedef -i ca_ES@valencia -f UTF-8 ca_ES.UTF-8@valencia"]


def test_a_locale_the_system_cannot_generate_is_refused_untouched(locale_system):
    locale_gen = locale_system["locale_gen"]
    locale_gen.write_text("# es_ES.UTF-8 UTF-8\n")
    # "." must not act as a pattern: SUPPORTED has xx_XX.UTF-8, not xx_XXxUTF-8.
    result = locale_system["run"]("xx_XXxUTF-8")
    assert result.returncode == 3
    assert "xx_XXxUTF-8" in result.stdout
    assert locale_gen.read_text() == "# es_ES.UTF-8 UTF-8\n"
    assert calls(locale_system) == []


@pytest.mark.parametrize(
    ("locale", "line"),
    [
        ("es_ES", "es_ES ISO-8859-1"),  # by its own name
        ("ca_ES.utf8@valencia", "ca_ES@valencia UTF-8"),  # codeset spelled another way
    ],
)
def test_the_supported_line_is_found_by_name_or_by_codeset(locale_system, locale, line):
    result = locale_system["run"](locale, generates=linux_offline.normalised_locale(locale))
    assert result.returncode == 0, result.stdout
    assert locale_system["locale_gen"].read_text() == line + "\n"


def test_a_codeset_the_name_is_not_listed_with_is_refused(locale_system):
    # SUPPORTED has es_ES with ISO-8859-1 only, not with ISO-8859-15.
    result = locale_system["run"]("es_ES.ISO-8859-15")
    assert result.returncode == 3
    assert not locale_system["locale_gen"].exists()


def test_a_system_without_the_locales_package_says_so(locale_system):
    locale_system["supported"].unlink()
    result = locale_system["run"]("es_ES.UTF-8")
    assert result.returncode == 2
    assert "locales" in result.stdout


def test_a_locale_still_missing_after_generation_fails(locale_system):
    locale_system["locale_gen"].write_text("# es_ES.UTF-8 UTF-8\n")
    result = locale_system["run"]("es_ES.UTF-8", generates="")
    assert result.returncode == 4
    assert calls(locale_system) == ["locale-gen "]


def test_chroot_mounts_bind_the_pseudo_filesystems():
    mounts = chroot_mounts(ROOT)
    targets = [target for _, target, _, _ in mounts]
    assert targets == [
        under(ROOT, "dev"),
        under(ROOT, "dev/pts"),
        under(ROOT, "proc"),
        under(ROOT, "sys"),
    ]
    assert mounts[0][3] == "bind"
    assert mounts[2][2] == "proc"


# ----------------------------------------------------------------------
# unsquashfs progress
# ----------------------------------------------------------------------
def test_unsquashfs_total_reads_the_summary_line():
    assert unsquashfs_total("1234 inodes (5678 blocks) to write") == 1234
    assert unsquashfs_total("created 10/20 files") is None


@pytest.mark.parametrize(
    ("created", "total", "expected"),
    [(0, 100, 20), (50, 100, 45), (100, 100, 70), (200, 100, 70)],
)
def test_unsquashfs_percent_maps_onto_the_configured_range(created, total, expected):
    assert unsquashfs_percent(created, total) == expected


def test_unsquashfs_percent_is_unknown_without_a_total():
    assert unsquashfs_percent(3, 0) is None


# ----------------------------------------------------------------------
# Validation
# ----------------------------------------------------------------------
def make_request(iso: str, **kwargs) -> InstallRequest:
    options = {
        "disk_device": "/dev/sdz",
        "mode": InstallMode.LINUX_OFFLINE,
        "user": SETTINGS,
    }
    options.update(kwargs)
    return InstallRequest(iso_path=iso, **options)


def test_validate_request_accepts_a_complete_request(fake_iso):
    validate_request(make_request(fake_iso))  # must not raise


def test_validate_request_rejects_a_missing_iso(tmp_path):
    with pytest.raises(BackendError, match="non trovato"):
        validate_request(make_request(str(tmp_path / "nope.iso")))


def test_validate_request_rejects_an_empty_disk(fake_iso):
    with pytest.raises(BackendError, match="disco"):
        validate_request(make_request(fake_iso, disk_device=""))


def test_validate_request_needs_a_user_name(fake_iso):
    with pytest.raises(BackendError, match="utente"):
        validate_request(make_request(fake_iso, user=UserSettings()))


@pytest.mark.parametrize("username", ["-oops", "Mario", "a b", "x" * 40])
def test_validate_request_rejects_impossible_user_names(fake_iso, username):
    with pytest.raises(BackendError, match="utente"):
        validate_request(make_request(fake_iso, user=UserSettings(username=username)))


def test_validate_request_rejects_a_bad_hostname(fake_iso):
    user = UserSettings(username="mario", hostname="-bad host")
    with pytest.raises(BackendError, match="computer"):
        validate_request(make_request(fake_iso, user=user))


def test_validate_request_rejects_a_traversing_timezone(fake_iso):
    user = UserSettings(username="mario", timezone="../../etc")
    with pytest.raises(BackendError, match="Fuso orario"):
        validate_request(make_request(fake_iso, user=user))


@pytest.mark.parametrize(
    "locale",
    [
        'it_IT.UTF-8"\nrm -rf /home #',  # ends the quotes in /etc/default/locale
        'it_IT.UTF-8"',
        "it_IT.UTF-8\n",
        "it_IT.UTF-8\r\nLC_ALL=x",
        "$(reboot)",
        "`reboot`",
        "it IT",
        "../../etc",
        "",
    ],
)
def test_validate_request_rejects_a_locale_that_is_not_a_locale_name(fake_iso, locale):
    user = UserSettings(username="mario", locale=locale)
    with pytest.raises(BackendError, match="Lingua del sistema"):
        validate_request(make_request(fake_iso, user=user))


@pytest.mark.parametrize(
    "locale",
    ["it_IT.UTF-8", "en_GB.UTF-8", "ca_ES@valencia", "ca_ES.UTF-8@valencia", "sr_RS@latin",
     "es_419", "de_DE", "ja_JP.eucJP", "C.UTF-8", "POSIX"],
)
def test_validate_request_accepts_the_locale_names_glibc_uses(fake_iso, locale):
    user = UserSettings(username="mario", locale=locale)
    validate_request(make_request(fake_iso, user=user))  # must not raise
    assert linux_offline.locale_content(user) == f'LANG="{locale}"\n'


def test_a_bad_locale_is_refused_before_anything_is_written(orchestration):
    request = orchestration["request"]
    bad = dataclasses.replace(request.user, locale='it_IT.UTF-8"\nreboot')
    orchestration["request"] = dataclasses.replace(request, user=bad)
    with pytest.raises(BackendError, match="Lingua del sistema"):
        run_collecting(orchestration)
    # Not one command was run and not one file written: the drive is untouched.
    assert orchestration["commands"] == []
    assert orchestration["written"] == {}


def test_everything_the_form_offers_is_accepted(fake_iso):
    for timezone in OFFERED_TIME_ZONES:
        validate_request(make_request(fake_iso, user=UserSettings(username="m", timezone=timezone)))
    for locale in OFFERED_LOCALES:
        validate_request(make_request(fake_iso, user=UserSettings(username="m", locale=locale)))


@pytest.mark.parametrize(
    "field", ["username", "hostname", "timezone", "locale"],
)
def test_no_account_field_may_end_with_a_newline(fake_iso, field):
    # "$" matches before a trailing newline, so "mario\n" used to pass.
    good = {"username": "mario", "hostname": "pc-mario", "timezone": "Europe/Rome",
            "locale": "it_IT.UTF-8"}
    user = UserSettings(**{**good, field: good[field] + "\n"})
    with pytest.raises(BackendError):
        validate_request(make_request(fake_iso, user=user))


def test_validate_request_rejects_a_password_with_newlines(fake_iso):
    user = UserSettings(username="mario", password="a\nroot:x")
    with pytest.raises(BackendError, match="password"):
        validate_request(make_request(fake_iso, user=user))


# ----------------------------------------------------------------------
# Requirements
# ----------------------------------------------------------------------
def test_check_requirements_reports_every_tool(monkeypatch):
    monkeypatch.setattr(linux_offline.shutil, "which", lambda tool: f"/usr/bin/{tool}")
    monkeypatch.setattr(linux_offline.platform, "system", lambda: "Linux")
    names = {requirement.name for requirement in linux_offline.check_requirements()}
    for tool in linux_offline.REQUIRED_TOOLS:
        assert tool in names
    assert "Linux" in names


def test_missing_requirements_is_a_subset_of_requirements(monkeypatch):
    monkeypatch.setattr(linux_offline.shutil, "which", lambda tool: None)
    assert set(linux_offline.missing_requirements()).issubset(
        set(linux_offline.check_requirements())
    )


def test_require_tools_names_the_missing_programs(monkeypatch):
    monkeypatch.setattr(linux_offline.shutil, "which", lambda tool: None)
    with pytest.raises(BackendError, match="parted"):
        linux_offline.require_tools()


APPIMAGE = "/home/mario/Scaricati/install-os-in-usb-0.4.0-x86_64.AppImage"
APPDIR = "/tmp/.mount_instaAbC123"


def only_sudo(tool):
    return "/usr/bin/sudo" if tool == "sudo" else None


@pytest.fixture
def unprivileged_linux(monkeypatch):
    """A Linux host where the program runs without root, with sudo installed.

    It starts out as ``python -m`` from a source checkout, outside any
    AppImage, so each test says how the program was started.
    """
    monkeypatch.setattr(linux_offline.platform, "system", lambda: "Linux")
    monkeypatch.setattr(linux_offline.privileges, "is_elevated", lambda: False)
    monkeypatch.delenv("APPIMAGE", raising=False)
    monkeypatch.delenv("APPDIR", raising=False)
    monkeypatch.setattr(linux_offline.privileges.sys, "argv", ["/home/mario/src/run.py"])
    monkeypatch.setattr(linux_offline.privileges.sys, "executable", "/usr/bin/python3")
    monkeypatch.setattr(linux_offline.shutil, "which", only_sudo)


@pytest.fixture
def from_appimage(monkeypatch):
    """What the AppImage runtime and its AppRun set up for the program."""
    monkeypatch.setenv("APPIMAGE", APPIMAGE)
    monkeypatch.setenv("APPDIR", APPDIR)
    monkeypatch.setattr(
        linux_offline.privileges.sys, "executable", f"{APPDIR}/usr/python/bin/python3.12"
    )


def test_host_problem_tells_an_appimage_user_how_to_restart_it(unprivileged_linux, from_appimage):
    problem = linux_offline.host_problem()
    assert "privilegi di root" in problem
    assert problem.splitlines()[-1] == f"sudo -E {APPIMAGE}"


def test_host_problem_names_the_installed_command(unprivileged_linux, monkeypatch):
    monkeypatch.setattr(
        linux_offline.privileges.sys, "argv", ["/usr/bin/install-os-in-usb"]
    )
    problem = linux_offline.host_problem()
    assert problem.splitlines()[-1] == "sudo -E install-os-in-usb"


def test_host_problem_from_a_source_checkout_keeps_the_generic_advice(unprivileged_linux):
    problem = linux_offline.host_problem()
    assert problem.endswith("Avvia il programma come root (per esempio con sudo).")


def test_host_problem_is_empty_as_root(unprivileged_linux, monkeypatch):
    monkeypatch.setattr(linux_offline.privileges, "is_elevated", lambda: True)
    assert linux_offline.host_problem() == ""


def test_privilege_requirement_says_how_to_get_root(unprivileged_linux, from_appimage):
    requirement = next(
        r for r in linux_offline.check_requirements() if r.name == "Privilegi di amministratore"
    )
    assert not requirement.found
    assert requirement.detail == f"servono i privilegi di root: sudo -E {APPIMAGE}"
    assert "\n" not in requirement.detail


# ----------------------------------------------------------------------
# The backend, with every command wrapper faked
# ----------------------------------------------------------------------
# The lines of "grub-install --help" that matter, as Debian 13 prints them.
DEBIAN_GRUB_INSTALL_HELP = """\
Usage: grub-install [OPTION...] [OPTION] [INSTALL_DEVICE]
      --removable            the installation device is removable. This option
                             is only available on EFI.
      --no-uefi-secure-boot  do not install an image usable with UEFI Secure
                             Boot, even if the system was currently started
                             using it. This option is only available on EFI.
      --uefi-secure-boot     install an image usable with UEFI Secure Boot.
                             This option is only available on EFI and if the
                             grub-efi-amd64-signed package is installed.
"""
# Upstream GRUB has neither option.
UPSTREAM_GRUB_INSTALL_HELP = """\
Usage: grub-install [OPTION...] [OPTION] [INSTALL_DEVICE]
      --removable            the installation device is removable. This option
                             is only available on EFI.
"""


class FakeProcess:
    """A stand-in for a child process, with no process involved."""

    def __init__(
        self,
        lines: list[str] | None = None,
        returncode: int = 0,
        output: str = "",
    ) -> None:
        self.stdout = iter(lines or [])
        self.returncode = returncode
        self.output = output
        self.terminated = False
        self.killed = False
        self.stdin_seen: str | None = None
        self.stdin = None

    def poll(self):
        return None if not self.terminated else self.returncode

    def wait(self, timeout=None):
        return self.returncode

    def communicate(self, stdin=None):
        self.stdin_seen = stdin
        return self.output, None

    def terminate(self):
        self.terminated = True

    def kill(self):
        self.killed = True


def write_files(root: str, files: dict[str, bytes]) -> None:
    for relative, content in files.items():
        target = Path(root, relative)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)


def fake_grub_install(argv) -> None:
    """Leave on the ESP what ``chroot <root> grub-install ...`` leaves there.

    The removable loader and, on some versions, shim's fallback.  With
    Secure Boot ``BOOTX64.EFI`` is shim, with the GRUB it starts beside it.
    """
    boot = os.path.join(argv[1], "boot", "efi", "EFI", "BOOT")
    os.makedirs(boot, exist_ok=True)
    signed = ("grubx64.efi",) if "--uefi-secure-boot" in argv else ()
    for name in ("BOOTX64.EFI", "fbx64.efi", *signed):
        with open(os.path.join(boot, name), "wb") as handle:
            handle.write(b"efi")


@pytest.fixture
def orchestration(monkeypatch, tmp_path, fake_iso):
    """A backend with the ISO, UUIDs, mounts and commands all faked."""
    work = tmp_path / "install-os-in-usb-test"
    commands: list[tuple[tuple[str, ...], str | None]] = []
    unmounted: list[str] = []
    restored: list[str] = []
    expanded: list[str] = []
    synced: list[bool] = []
    monkeypatch.setattr(
        linux_offline, "iso_index", lambda iso: {"casper/filesystem.squashfs": (20, 4096)}
    )

    def fake_create_workdir(iso_path, required_bytes):
        work.mkdir(parents=True, exist_ok=True)
        return str(work)

    monkeypatch.setattr(linux_offline, "create_workdir", fake_create_workdir)
    monkeypatch.setattr(
        linux_offline, "extract_iso_file",
        lambda iso, entry, dest, on_chunk=None, index=None: None,
    )
    monkeypatch.setattr(
        linux_offline, "blkid_uuid",
        lambda device: {"sdz2": "ROOT-UUID", "sdz1": "ESP-UUID"}[device[-4:]],
    )
    monkeypatch.setattr(linux_offline.platform, "system", lambda: "Linux")
    monkeypatch.setattr(linux_offline.privileges, "is_elevated", lambda: True)
    monkeypatch.setattr(linux_offline, "require_tools", lambda: None)
    monkeypatch.setattr(
        linux_offline.unmount, "release_disk", lambda device: [f"{device} liberato."]
    )

    def restore(device):
        restored.append(device)
        return ["Disco rimesso online."]

    monkeypatch.setattr(linux_offline.unmount, "restore_disk", restore)

    backend = LinuxOfflineBackend()

    written: dict[str, str] = {}
    # What the image is like: its grub-install, and files unsquashfs leaves.
    grub_help = {"text": DEBIAN_GRUB_INSTALL_HELP, "asked": 0, "extracted": {}}

    def run_command(argv, stdin=None, forward=None):
        if "--help" in argv:
            # The question "do you know --uefi-secure-boot?", not a step.
            grub_help["asked"] += 1
            return grub_help["text"]
        commands.append((tuple(argv), stdin))
        if "grub-install" in argv:
            fake_grub_install(argv)

    def write_file(path, content):
        written[path] = content
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(content)

    def expand(squashfs, root, progress):
        expanded.append(squashfs)
        write_files(root, grub_help["extracted"])

    def mount(source, target, fstype=None, options=None):
        commands.append((("mount", source, target), None))
        backend._mounts.append(target)

    def unmount(target):
        unmounted.append(target)
        return True

    monkeypatch.setattr(backend, "_run_command", run_command)
    monkeypatch.setattr(backend, "_write_file", write_file)
    # Creating a symlink needs Developer Mode or an administrator on Windows;
    # the real wrapper has its own test below.
    monkeypatch.setattr(
        backend, "_symlink", lambda target, link: written.__setitem__(link, f"-> {target}")
    )
    monkeypatch.setattr(backend, "_expand_squashfs", expand)
    monkeypatch.setattr(backend, "_mount", mount)
    monkeypatch.setattr(backend, "_unmount", unmount)
    monkeypatch.setattr(backend, "_sync", lambda: synced.append(True))
    return {
        "synced": synced,
        "backend": backend,
        "request": make_request(fake_iso),
        "work": work,
        "commands": commands,
        "written": written,
        "unmounted": unmounted,
        "restored": restored,
        "expanded": expanded,
        "grub_help": grub_help,
    }


def run_collecting(orchestration):
    events: list[tuple[int | None, str]] = []
    code = orchestration["backend"].run(
        orchestration["request"], lambda percent, text: events.append((percent, text))
    )
    return code, events


def test_run_without_root_warns_with_the_restart_advice(
    orchestration, from_appimage, monkeypatch
):
    monkeypatch.setattr(linux_offline.privileges, "is_elevated", lambda: False)
    monkeypatch.setattr(linux_offline.shutil, "which", only_sudo)
    _, events = run_collecting(orchestration)
    warnings = [text for _, text in events if text.startswith("Attenzione")]
    assert len(warnings) == 1
    assert warnings[0].splitlines()[-1] == f"sudo -E {APPIMAGE}"


def test_run_partitions_formats_and_mounts_the_drive(orchestration):
    code, _ = run_collecting(orchestration)
    assert code == 0
    argv = [" ".join(command) for command, _ in orchestration["commands"]]
    assert any("mklabel gpt" in line for line in argv)
    assert any("mkfs.vfat" in line for line in argv)
    assert any("mkfs.ext4" in line for line in argv)
    root = under(orchestration["work"], "root")
    assert f"mount /dev/sdz2 {root}" in argv
    assert f"mount /dev/sdz1 {under(root, 'boot/efi')}" in argv


def test_run_mounts_the_esp_only_after_the_system_is_extracted(orchestration, monkeypatch):
    """The ESP must not be inside the tree unsquashfs unpacks into.

    A FAT32 filesystem cannot hold Unix ownership or permissions.  If the
    squashfs carries a /boot/efi entry and the ESP is already mounted there,
    unsquashfs counts the failed chown as an error and can exit non-zero - at
    around 70%, with the drive already wiped, partitioned and formatted.
    """
    backend = orchestration["backend"]
    mounts_during_extraction: list[list[str]] = []
    stub = backend._expand_squashfs

    def expand(squashfs, root, progress):
        mounts_during_extraction.append(list(backend._mounts))
        return stub(squashfs, root, progress)

    monkeypatch.setattr(backend, "_expand_squashfs", expand)
    run_collecting(orchestration)

    root = under(orchestration["work"], "root")
    # Only the root partition is mounted while the extraction runs.
    assert mounts_during_extraction == [[root]]
    # The ESP is mounted afterwards, and unmounted again at the end.
    assert under(root, "boot/efi") in orchestration["unmounted"]


def test_run_extracts_the_detected_squashfs(orchestration):
    run_collecting(orchestration)
    assert orchestration["expanded"] == [under(orchestration["work"], "filesystem.squashfs")]


def test_run_configures_the_system_and_the_bootloader(orchestration):
    run_collecting(orchestration)
    argv = [command for command, _ in orchestration["commands"]]
    root = under(orchestration["work"], "root")
    assert ("chroot", root, "useradd", "-m", "-s", "/bin/bash",
            "-c", "Mario Rossi", "mario") in argv
    grub = next(command for command in argv if "grub-install" in command)
    assert "--removable" in grub
    assert "--target=x86_64-efi" in grub
    chpasswd = next(
        (stdin for command, stdin in orchestration["commands"] if "chpasswd" in command), None
    )
    assert chpasswd == "mario:segreta\n"


def test_run_generates_the_language_after_creating_the_account(orchestration):
    run_collecting(orchestration)
    argv = [command for command, _ in orchestration["commands"]]
    useradd = next(i for i, command in enumerate(argv) if "useradd" in command)
    generate = next(
        i for i, command in enumerate(argv)
        if any("locale-gen" in part for part in command)
    )
    purge = next(
        i for i, command in enumerate(argv) if any("apt-get purge" in part for part in command)
    )
    assert useradd < generate < purge
    locale = orchestration["request"].user.locale
    assert argv[generate][-4:-2] == (locale, linux_offline.normalised_locale(locale))


def test_a_language_that_cannot_be_generated_is_a_warning_not_a_failure(
    orchestration, monkeypatch
):
    backend = orchestration["backend"]
    original = backend._run_command

    def run_command(argv, stdin=None, forward=None):
        if any("locale-gen" in part for part in argv):
            raise BackendError("La lingua xx non è tra quelle che questo sistema sa generare.")
        return original(argv, stdin, forward)

    monkeypatch.setattr(backend, "_run_command", run_command)
    code, events = run_collecting(orchestration)
    assert code == 0
    warnings = [text for _, text in events if text.startswith("Attenzione: la lingua")]
    assert len(warnings) == 1
    assert "dpkg-reconfigure locales" in warnings[0]
    # The installation carried on to the bootloader and finished.
    assert any("grub-install" in command for command, _ in orchestration["commands"])
    assert max(percent for percent, _ in events if percent is not None) == 100


def test_run_writes_an_fstab_with_uuids(orchestration):
    run_collecting(orchestration)
    root = under(orchestration["work"], "root")
    fstab = orchestration["written"][under(root, "etc/fstab")]
    assert "UUID=ROOT-UUID  /" in fstab
    assert "UUID=ESP-UUID  /boot/efi" in fstab
    assert "/dev/sdz" not in fstab


def test_run_reports_monotonic_progress_ending_at_100(orchestration):
    _, events = run_collecting(orchestration)
    percentages = [percent for percent, _ in events if percent is not None]
    assert percentages == sorted(percentages)
    assert percentages[-1] == 100


def test_run_unmounts_everything_in_reverse_order(orchestration):
    run_collecting(orchestration)
    root = under(orchestration["work"], "root")
    assert orchestration["unmounted"] == [
        under(root, "sys"),
        under(root, "proc"),
        under(root, "dev/pts"),
        under(root, "dev"),
        under(root, "boot/efi"),
        root,
    ]
    assert not orchestration["work"].exists()


def test_run_gives_the_disk_back(orchestration):
    run_collecting(orchestration)
    assert orchestration["restored"] == ["/dev/sdz"]


def test_run_cleans_up_after_a_failing_command(orchestration, monkeypatch):
    backend = orchestration["backend"]

    def failing(argv, stdin=None, forward=None):
        if "grub-install" in argv:
            raise BackendError("grub rotto")
        orchestration["commands"].append((tuple(argv), stdin))

    monkeypatch.setattr(backend, "_run_command", failing)
    with pytest.raises(BackendError, match="grub rotto"):
        backend.run(orchestration["request"], lambda percent, text: None)
    assert len(orchestration["unmounted"]) == 6
    assert orchestration["restored"] == ["/dev/sdz"]
    assert not orchestration["work"].exists()


def test_run_stops_cleanly_when_cancelled_midway(orchestration):
    backend = orchestration["backend"]
    original = backend._run_command

    def cancelling(argv, stdin=None, forward=None):
        if "useradd" in argv:
            backend.cancel()
            backend._check_cancelled()
        original(argv, stdin)

    backend._run_command = cancelling
    code, events = run_collecting(orchestration)
    assert code == 0
    assert backend.cancelled
    assert (100, "Installazione annullata.") in events
    assert orchestration["restored"] == ["/dev/sdz"]
    assert len(orchestration["unmounted"]) == 6


def test_cancel_before_start_is_harmless(orchestration):
    backend = orchestration["backend"]
    backend.cancel()
    code, _ = run_collecting(orchestration)
    assert code == 0


# ----------------------------------------------------------------------
# The real wrappers, with subprocess faked
# ----------------------------------------------------------------------
def test_run_command_raises_with_the_command_output(monkeypatch):
    backend = LinuxOfflineBackend()
    process = FakeProcess(returncode=3, output="permesso negato")
    monkeypatch.setattr(linux_offline.subprocess, "Popen", lambda *a, **k: process)
    with pytest.raises(BackendError, match="permesso negato"):
        backend._run_command(["parted", "/dev/sdz"])


def test_run_command_wraps_a_missing_binary(monkeypatch):
    backend = LinuxOfflineBackend()

    def missing(*args, **kwargs):
        raise OSError("no such file")

    monkeypatch.setattr(linux_offline.subprocess, "Popen", missing)
    with pytest.raises(BackendError, match="Impossibile eseguire"):
        backend._run_command(["parted"])


def test_run_command_passes_the_stdin(monkeypatch):
    backend = LinuxOfflineBackend()
    process = FakeProcess()
    monkeypatch.setattr(linux_offline.subprocess, "Popen", lambda *a, **k: process)
    backend._run_command(["chpasswd"], stdin="mario:segreta\n")
    assert process.stdin_seen == "mario:segreta\n"


# What unsquashfs really prints without -i: a summary, then a progress bar
# redrawn with a carriage return, which universal newlines split into lines.
UNSQUASHFS_OUTPUT = [
    "Parallel unsquashfs: Using 8 processors\n",
    "185730 inodes (214003 blocks) to write\n",
    "\n",
    *[
        f"[{'=' * (n // 10000)}{' ' * (21 - n // 10000)}] {n}/214003 {n * 100 // 214003:3d}%\n"
        for n in range(0, 214004, 4280)
    ],
    "[=====================] 214003/214003 100%\n",
    "\n",
    "created 160321 files\n",
    "created 21233 directories\n",
]


def test_unsquashfs_bar_reads_the_progress_bar():
    assert linux_offline.unsquashfs_bar("[====\\     ] 1234/5678  21%") == (1234, 5678)
    assert linux_offline.unsquashfs_bar("created 160321 files") is None
    assert linux_offline.unsquashfs_bar("185730 inodes (214003 blocks) to write") is None


def test_expand_squashfs_tracks_the_real_extraction(monkeypatch):
    # Issue #19: the percentage must rise across the extraction, not count
    # bar redraws against an inode total and crawl at the floor.
    backend = LinuxOfflineBackend()
    process = FakeProcess(lines=UNSQUASHFS_OUTPUT)
    monkeypatch.setattr(linux_offline.subprocess, "Popen", lambda *a, **k: process)
    events: list[tuple[int | None, str]] = []
    backend._expand_squashfs("fs.squashfs", "/root", lambda p, m: events.append((p, m)))
    percentages = [p for p, _ in events]
    assert percentages[0] == 20
    assert percentages[-1] == 70
    assert percentages == sorted(percentages)
    assert len(set(percentages)) > 10  # it moves, step by step
    assert all(message.startswith("Estrazione del sistema") for _, message in events)
    assert len(events) <= linux_offline.EXTRACTION_STEPS + 1  # not one log line per redraw


def test_the_progress_bar_is_read_the_way_unsquashfs_really_writes_it(monkeypatch):
    # The premise of the whole progress display: unsquashfs redraws its bar in
    # place, so what arrives is ONE line whose pieces are separated by bare
    # carriage returns, and only universal-newline translation makes lines of
    # it.  The other tests hand over lines already split.  This one feeds the
    # bytes through the same wrapper Popen(text=True) puts on the pipe.
    redraws = b"".join(
        b"\r[%-21s] %d/214003 %3d%%" % (b"=" * (n * 21 // 214003), n, n * 100 // 214003)
        for n in (*range(0, 214003, 4280), 214003)
    )
    raw = (
        b"Parallel unsquashfs: Using 8 processors\n"
        b"185730 inodes (214003 blocks) to write\n\n" + redraws + b"\n\ncreated 160321 files\n"
    )
    assert raw.count(b"\r") > 40 and raw.count(b"\n") == 6
    process = FakeProcess()
    process.stdout = io.TextIOWrapper(io.BytesIO(raw), encoding="utf-8")
    monkeypatch.setattr(linux_offline.subprocess, "Popen", lambda *a, **k: process)
    events: list[tuple[int | None, str]] = []
    LinuxOfflineBackend()._expand_squashfs("fs.squashfs", "/root", lambda p, m: events.append(p))
    assert events[0] == 20 and events[-1] == 70
    assert events == sorted(events) and len(set(events)) > 10


@pytest.mark.skipif(
    not (shutil.which("mksquashfs") and shutil.which("unsquashfs")),
    reason="needs squashfs-tools",
)
def test_the_real_unsquashfs_draws_its_bar_on_a_pipe(tmp_path):
    # And the other half of the premise: with its output on a pipe, not a
    # terminal, unsquashfs still draws the bar, and on stdout.  If it did not,
    # every faked test would pass while the real bar sat at 20% for minutes.
    # So this is the one test that can fail with no change to the code, and
    # it is kept that way on purpose: a failure here is a finding about the
    # unsquashfs installed on this machine, and it means the progress display
    # is broken for its users.  It asks for little: unsquashfs draws the
    # finished bar when it ends however short the run was (seen with 4.7.5 on
    # 400 files of 20 kB), so only that last redraw is required.
    source = tmp_path / "source"
    source.mkdir()
    for number in range(200):
        (source / f"file{number}").write_bytes(os.urandom(4096))
    image = tmp_path / "filesystem.squashfs"
    subprocess.run(
        ["mksquashfs", str(source), str(image), "-noappend", "-no-progress"],
        check=True, capture_output=True,
    )
    events: list[tuple[int | None, str]] = []
    LinuxOfflineBackend()._expand_squashfs(
        str(image), str(tmp_path / "root"), lambda p, m: events.append((p, m))
    )
    assert events, "unsquashfs drew no progress bar"
    assert events[-1] == (70, "Estrazione del sistema sulla chiavetta: 100%")
    assert (tmp_path / "root" / "file0").stat().st_size == 4096


def test_copy_progress_reports_each_tenth_with_a_message():
    backend = LinuxOfflineBackend()
    events: list[tuple[int | None, str]] = []
    for copied in range(0, 1001, 1):
        backend._copy_progress(copied, 1000, lambda p, m: events.append((p, m)))
    assert len(events) == linux_offline.PROGRESS_STEPS + 1
    assert all(message for _, message in events)
    assert events[-1] == (20, "Copia del sistema dalla ISO: 100%")


def test_run_command_can_forward_its_output(monkeypatch):
    backend = LinuxOfflineBackend()
    process = FakeProcess(lines=["Installing for x86_64-efi platform.\n", "\n",
                                 "Installation finished. No error reported.\n"])
    monkeypatch.setattr(linux_offline.subprocess, "Popen", lambda *a, **k: process)
    forwarded: list[tuple[int | None, str]] = []
    backend._run_command(["grub-install"], forward=lambda p, m: forwarded.append((p, m)))
    assert forwarded == [
        (None, "Installing for x86_64-efi platform."),
        (None, "Installation finished. No error reported."),
    ]


def test_run_command_forwarding_still_reports_a_failure(monkeypatch):
    backend = LinuxOfflineBackend()
    process = FakeProcess(lines=["grub-install: error: disk not found.\n"], returncode=1)
    monkeypatch.setattr(linux_offline.subprocess, "Popen", lambda *a, **k: process)
    with pytest.raises(BackendError, match="disk not found"):
        backend._run_command(["grub-install"], forward=lambda p, m: None)


# Real child processes: a fake has no pipe to break.
STDIN_BIGGER_THAN_A_PIPE = "x" * (1024 * 1024)


def test_a_child_that_leaves_without_reading_its_input_is_a_backend_error():
    backend = LinuxOfflineBackend()
    child = [sys.executable, "-c",
             "import sys; sys.stdin.close(); print('partizione piena'); sys.exit(3)"]
    forwarded: list[str] = []
    # Not BrokenPipeError (OSError on Windows): the child's own exit code and
    # words are the error, as with communicate().
    with pytest.raises(BackendError, match="codice 3") as caught:
        backend._run_command(
            child, stdin=STDIN_BIGGER_THAN_A_PIPE, forward=lambda p, m: forwarded.append(m)
        )
    assert "partizione piena" in str(caught.value)
    assert forwarded == ["partizione piena"]


def test_input_and_output_both_bigger_than_a_pipe_do_not_block():
    # Written first and read afterwards, this child would fill its output
    # pipe while the parent was still blocked writing its input.
    backend = LinuxOfflineBackend()
    child = [sys.executable, "-c",
             "import sys\n"
             "for n in range(20000): print('riga', n, 'x' * 40)\n"
             "sys.stdout.flush()\n"
             "print('letti', len(sys.stdin.read()))\n"]
    forwarded: list[str] = []
    output = backend._run_command(
        child, stdin=STDIN_BIGGER_THAN_A_PIPE, forward=lambda p, m: forwarded.append(m)
    )
    assert forwarded[-1] == f"letti {len(STDIN_BIGGER_THAN_A_PIPE)}"
    assert len(forwarded) == 20001
    assert output.splitlines()[-1] == forwarded[-1]


def test_run_command_returns_the_output(monkeypatch):
    backend = LinuxOfflineBackend()
    process = FakeProcess(output=DEBIAN_GRUB_INSTALL_HELP)
    monkeypatch.setattr(linux_offline.subprocess, "Popen", lambda *a, **k: process)
    assert backend._run_command(["grub-install", "--help"]) == DEBIAN_GRUB_INSTALL_HELP


def test_expand_squashfs_reports_a_failure(monkeypatch):
    backend = LinuxOfflineBackend()
    process = FakeProcess(returncode=1)
    monkeypatch.setattr(linux_offline.subprocess, "Popen", lambda *a, **k: process)
    with pytest.raises(BackendError, match="codice 1"):
        backend._expand_squashfs("fs.squashfs", "/root", lambda p, m: None)


def test_expand_squashfs_stops_when_cancelled(monkeypatch):
    backend = LinuxOfflineBackend()
    backend._cancelled = True
    process = FakeProcess(lines=["10 inodes (3 blocks) to write", "file"])
    monkeypatch.setattr(linux_offline.subprocess, "Popen", lambda *a, **k: process)
    with pytest.raises(linux_offline._Cancelled):
        backend._expand_squashfs("fs.squashfs", "/root", lambda p, m: None)


def test_cancel_terminates_the_running_process():
    backend = LinuxOfflineBackend()
    process = FakeProcess()
    backend._process = process
    backend.cancel()
    assert process.terminated
    assert backend.cancelled


def test_cancel_kills_a_process_that_ignores_terminate():
    class Stubborn(FakeProcess):
        def wait(self, timeout=None):
            if timeout is not None:
                raise subprocess.TimeoutExpired(cmd="unsquashfs", timeout=timeout)
            return 0

    backend = LinuxOfflineBackend()
    process = Stubborn()
    backend._process = process
    backend.cancel()
    assert process.killed


def test_unmount_does_not_report_lazy_unmount_as_success(monkeypatch):
    backend = LinuxOfflineBackend()
    attempted: list[list[str]] = []

    def run(command, **kwargs):
        attempted.append(command)
        return subprocess.CompletedProcess(command, 1, stdout="", stderr="target is busy")

    monkeypatch.setattr(linux_offline.subprocess, "run", run)
    assert backend._unmount("/mnt/target") is False
    assert attempted == [["umount", "/mnt/target"]]


def test_unmount_returns_false_if_path_remains_a_mountpoint(monkeypatch):
    backend = LinuxOfflineBackend()
    monkeypatch.setattr(
        linux_offline.subprocess,
        "run",
        lambda command, **kwargs: subprocess.CompletedProcess(command, 0, "", ""),
    )
    monkeypatch.setattr(linux_offline.os.path, "ismount", lambda path: True)
    assert backend._unmount("/mnt/target") is False


def test_unmount_reports_failure_when_every_attempt_fails(monkeypatch):
    backend = LinuxOfflineBackend()
    monkeypatch.setattr(
        linux_offline.subprocess, "run",
        lambda command, **kwargs: subprocess.CompletedProcess(command, 1, "", "busy"),
    )
    assert backend._unmount("/mnt/target") is False


def test_blkid_uuid_reads_the_uuid(monkeypatch):
    monkeypatch.setattr(
        linux_offline.subprocess, "run",
        lambda command, **kwargs: subprocess.CompletedProcess(command, 0, "abcd-1234\n", ""),
    )
    assert linux_offline.blkid_uuid("/dev/sdz1") == "abcd-1234"


def test_blkid_uuid_raises_when_the_device_has_no_uuid(monkeypatch):
    monkeypatch.setattr(
        linux_offline.subprocess, "run",
        lambda command, **kwargs: subprocess.CompletedProcess(command, 2, "", "no such device"),
    )
    with pytest.raises(BackendError, match="UUID"):
        linux_offline.blkid_uuid("/dev/sdz1")


def test_write_file_and_symlink_are_real_operations(tmp_path):
    if os.name == "nt" and not _can_symlink(tmp_path):
        pytest.skip("symlinks need Developer Mode or an administrator on Windows")
    backend = LinuxOfflineBackend()
    target = tmp_path / "etc" / "hostname"
    backend._write_file(str(target), "pc\n")
    assert target.read_text() == "pc\n"
    link = tmp_path / "etc" / "localtime"
    backend._symlink("/usr/share/zoneinfo/Europe/Rome", str(link))
    assert os.readlink(link) == "/usr/share/zoneinfo/Europe/Rome"
    backend._symlink("/usr/share/zoneinfo/UTC", str(link))
    assert os.readlink(link) == "/usr/share/zoneinfo/UTC"


def _can_symlink(directory) -> bool:
    probe = directory / "symlink-probe"
    try:
        os.symlink("target", probe)
    except OSError:
        return False
    probe.unlink()
    return True


def test_iso_names_lists_a_file_over_4_gib_and_gives_nothing_to_extract_it_with(tmp_path):
    iso = build_iso(
        tmp_path / "big.iso",
        {"sources/install.wim": b"x", "bootmgr": b"x"},
        multi_extent=("sources/install.wim",),
    )
    with pytest.raises(BackendError, match="multi-extent"):
        linux_offline.iso_index(iso)
    names = linux_offline.iso_names(iso)
    assert names == {"sources/install.wim", "bootmgr"}
    # Names only: extract_iso_file() takes an index of (extent, size), and
    # the first extent of a large file passed to it would be a truncated copy.
    assert isinstance(names, frozenset)
    assert not hasattr(names, "items")


def test_iso_index_rejects_multi_extent_records(tmp_path):
    iso = tmp_path / "multi.iso"
    buf = bytearray(20 * linux_offline.SECTOR_SIZE)
    pvd = 16 * linux_offline.SECTOR_SIZE
    buf[pvd] = 1
    buf[pvd + 1 : pvd + 6] = b"CD001"
    root_off = pvd + 156
    buf[root_off] = 34
    buf[root_off + 2 : root_off + 6] = (18).to_bytes(4, "little")
    buf[root_off + 10 : root_off + 14] = linux_offline.SECTOR_SIZE.to_bytes(4, "little")
    buf[root_off + 25] = 0x02
    buf[root_off + 32] = 1
    buf[root_off + 33] = 0x00

    dir_off = 18 * linux_offline.SECTOR_SIZE
    name = b"BIG.SQUASHFS;1"
    rec_len = 33 + len(name) + (len(name) % 2)
    buf[dir_off] = rec_len
    buf[dir_off + 2 : dir_off + 6] = (19).to_bytes(4, "little")
    buf[dir_off + 10 : dir_off + 14] = (1024).to_bytes(4, "little")
    buf[dir_off + 25] = 0x80
    buf[dir_off + 32] = len(name)
    buf[dir_off + 33 : dir_off + 33 + len(name)] = name
    iso.write_bytes(buf)

    with pytest.raises(BackendError, match="multi-extent"):
        linux_offline.iso_index(iso)


def test_create_workdir_uses_unique_names_next_to_iso(tmp_path):
    iso = tmp_path / "debian.iso"
    iso.write_bytes(b"")
    first = Path(linux_offline.create_workdir(iso, required_bytes=1024))
    second = Path(linux_offline.create_workdir(iso, required_bytes=1024))
    try:
        assert first.parent == tmp_path.resolve()
        assert second.parent == tmp_path.resolve()
        assert first != second
        assert first.name.startswith("install-os-in-usb-")
    finally:
        first.rmdir()
        second.rmdir()


def test_create_workdir_falls_back_when_iso_dir_is_read_only(tmp_path, monkeypatch):
    ro_dir = tmp_path / "readonly"
    ro_dir.mkdir()
    iso = ro_dir / "debian.iso"
    iso.write_bytes(b"")
    fallback_dir = tmp_path / "fallback"
    fallback_dir.mkdir()
    real_mkdtemp = linux_offline.tempfile.mkdtemp

    def fake_mkdtemp(prefix="", dir=None):
        if Path(dir).resolve() == ro_dir.resolve():
            raise PermissionError("read-only filesystem")
        return real_mkdtemp(prefix=prefix, dir=dir)

    monkeypatch.setattr(linux_offline.tempfile, "gettempdir", lambda: str(fallback_dir))
    monkeypatch.setattr(linux_offline.tempfile, "mkdtemp", fake_mkdtemp)
    created = Path(linux_offline.create_workdir(iso, required_bytes=1024))
    try:
        assert created.parent == fallback_dir.resolve()
    finally:
        created.rmdir()


def test_create_workdir_fails_before_partitioning_when_space_is_insufficient(
    orchestration, monkeypatch
):
    called_release: list[str] = []
    monkeypatch.setattr(
        linux_offline.unmount, "release_disk", lambda dev: called_release.append(dev) or []
    )
    monkeypatch.setattr(
        linux_offline,
        "create_workdir",
        lambda iso_path, required_bytes: (_ for _ in ()).throw(
            BackendError("spazio insufficiente")
        ),
    )
    with pytest.raises(BackendError, match="spazio insufficiente"):
        orchestration["backend"].run(orchestration["request"], lambda percent, text: None)
    assert called_release == []
    assert orchestration["commands"] == []


def test_live_cleanup_commands_purge_live_packages_remove_live_users_and_rebuild_initramfs():
    commands = linux_offline.live_cleanup_commands("/mnt/root", target_username="mario")
    joined = [" ".join(cmd.argv) for cmd in commands]
    assert any(
        "casper" in line and "live-boot" in line and "apt-get purge" in line
        for line in joined
    )
    assert any("userdel -r" in line and "ubuntu" in line and "mario" not in line for line in joined)
    assert any("update-initramfs -u -k all" in line for line in joined)
    assert any("dracut --force --regenerate-all" in line for line in joined)
    # With neither generator the step fails instead of silently doing nothing.
    assert any("exit 1" in line for line in joined)


def test_live_cleanup_keeps_target_user_even_if_named_ubuntu():
    commands = linux_offline.live_cleanup_commands("/mnt/root", target_username="ubuntu")
    user_cmd = next(c for c in commands if "userdel" in " ".join(c.argv))
    assert "ubuntu" not in user_cmd.argv[-1]


def test_run_resets_machine_id_and_syncs_before_restore(orchestration):
    run_collecting(orchestration)
    root = under(orchestration["work"], "root")
    assert orchestration["written"][under(root, "etc/machine-id")] == ""
    assert len(orchestration["synced"]) >= 2


@pytest.mark.parametrize("raise_on", ["impossibile smontare", "Disco rimesso online"])
def test_cleanup_finishes_when_the_progress_callback_raises(
    orchestration, monkeypatch, raise_on
):
    # The callback is the interface's.  If it raises while the cleanup is
    # reporting, the disk must still be given back, and the state cleared.
    backend = orchestration["backend"]
    if raise_on == "impossibile smontare":
        monkeypatch.setattr(backend, "_unmount", lambda target: False)

    def progress(percent, text):
        if raise_on in text:
            raise RuntimeError("la finestra è stata chiusa")

    with pytest.raises(RuntimeError, match="finestra"):
        backend.run(orchestration["request"], progress)
    assert orchestration["restored"] == ["/dev/sdz"]
    assert backend._workdir is None and backend._mounts == []
    if raise_on == "Disco rimesso online":
        # Everything was unmounted, so the work directory had to go too.
        assert not orchestration["work"].exists()
    else:
        # Something is still mounted in there: it must not be deleted.
        assert orchestration["work"].exists()


def test_cleanup_gives_the_disk_back_even_if_unmounting_blows_up(orchestration, monkeypatch):
    backend = orchestration["backend"]

    def broken(target):
        raise OSError("umount: I/O error")

    monkeypatch.setattr(backend, "_unmount", broken)
    with pytest.raises(OSError, match="I/O error"):
        backend.run(orchestration["request"], lambda p, m: None)
    assert orchestration["restored"] == ["/dev/sdz"]
    assert orchestration["work"].exists()  # mounts were left: nothing is deleted


def test_cleanup_skips_rmtree_when_unmount_fails(tmp_path, monkeypatch):
    backend = LinuxOfflineBackend()
    workdir = tmp_path / "install-os-in-usb-stuck"
    root = workdir / "root"
    marker = root / "keep.txt"
    root.mkdir(parents=True)
    marker.write_text("do not delete into mount")
    backend._workdir = str(workdir)
    backend._mounts = [str(root)]
    monkeypatch.setattr(backend, "_sync", lambda: None)
    monkeypatch.setattr(backend, "_unmount", lambda target: False)
    monkeypatch.setattr(linux_offline.unmount, "restore_disk", lambda dev: [])
    messages: list[str] = []
    backend._cleanup(lambda pct, msg: messages.append(msg), "/dev/sdz")
    assert marker.exists()
    assert any("non rimossa" in msg for msg in messages)


def test_cleanup_skips_rmtree_when_ismount_reports_active_mount(tmp_path, monkeypatch):
    backend = LinuxOfflineBackend()
    workdir = tmp_path / "install-os-in-usb-ismount"
    root = workdir / "root"
    marker = root / "keep.txt"
    root.mkdir(parents=True)
    marker.write_text("still mounted")
    backend._workdir = str(workdir)
    backend._mounts = [str(root)]
    monkeypatch.setattr(backend, "_sync", lambda: None)
    monkeypatch.setattr(backend, "_unmount", lambda target: True)
    monkeypatch.setattr(linux_offline.os.path, "ismount", lambda p: p == str(root))
    monkeypatch.setattr(linux_offline.unmount, "restore_disk", lambda dev: [])
    messages: list[str] = []
    backend._cleanup(lambda pct, msg: messages.append(msg), "/dev/sdz")
    assert marker.exists()
    assert any("non rimossa" in msg for msg in messages)


def test_run_refuses_a_drive_that_changed_since_it_was_confirmed(orchestration, monkeypatch):
    # The device name is re-read right before the drive is released: a stick
    # swapped for another one in the meantime must not be erased.
    from install_os_in_usb.backends.base import DiskIdentity
    from install_os_in_usb.core.disks import Disk

    swapped = Disk(device="/dev/sdz", model="Disco di backup", size_gb=2000.0, removable=True)
    monkeypatch.setattr(linux_offline.disks, "list_removable_disks", lambda: [swapped])
    request = make_request(
        orchestration["request"].iso_path,
        expected_disk=DiskIdentity(model="Chiavetta", size_bytes=32 * 10**9),
    )
    with pytest.raises(BackendError, match="non è più il disco che hai scelto"):
        orchestration["backend"].run(request, lambda percent, text: None)
    assert orchestration["commands"] == []


# ----------------------------------------------------------------------
# #19, #20, #21 and the boot portability checks, end to end
# ----------------------------------------------------------------------
@pytest.mark.parametrize("full_name", ["Mario:Rossi", "Mario\nRossi", "Mario\rRossi"])
def test_validate_request_rejects_a_full_name_with_a_colon_or_newline(fake_iso, full_name):
    user = UserSettings(username="mario", full_name=full_name)
    with pytest.raises(BackendError, match="Nome e cognome"):
        validate_request(make_request(fake_iso, user=user))


def test_validate_request_accepts_an_ordinary_full_name(fake_iso):
    user = UserSettings(username="mario", full_name="Mario D'Alessandro-Rossi")
    validate_request(make_request(fake_iso, user=user))


def test_extract_iso_file_works_with_and_without_an_index(tmp_path, debian_iso, monkeypatch):
    index = linux_offline.iso_index(debian_iso)
    built = tmp_path / "built.squashfs"
    linux_offline.extract_iso_file(debian_iso, "live/filesystem.squashfs", built)
    assert built.read_bytes() == b"SQUASHFS-CONTENT"

    def no_second_parse(path):
        raise AssertionError("the image was parsed a second time")

    monkeypatch.setattr(linux_offline, "iso_index", no_second_parse)
    given = tmp_path / "given.squashfs"
    linux_offline.extract_iso_file(
        debian_iso, "live/filesystem.squashfs", given, index=index
    )
    assert given.read_bytes() == b"SQUASHFS-CONTENT"


def test_run_parses_the_iso_only_once(orchestration, monkeypatch):
    calls: list[str] = []
    seen_index: list[object] = []
    monkeypatch.setattr(
        linux_offline,
        "iso_index",
        lambda iso: calls.append(iso) or {"casper/filesystem.squashfs": (20, 4096)},
    )
    monkeypatch.setattr(
        linux_offline,
        "extract_iso_file",
        lambda iso, entry, dest, on_chunk=None, index=None: seen_index.append(index),
    )
    run_collecting(orchestration)
    assert len(calls) == 1
    assert seen_index
    assert seen_index[0] is not None


def test_run_never_reports_an_empty_message(orchestration):
    _, events = run_collecting(orchestration)
    assert all(text for _, text in events)


def test_run_forwards_the_grub_output(orchestration, monkeypatch):
    backend = orchestration["backend"]
    forwarded_for: list[str] = []

    def run_command(argv, stdin=None, forward=None):
        if forward is not None:
            forwarded_for.append(argv[2])
            forward(None, f"{argv[2]}: ok")
        orchestration["commands"].append((tuple(argv), stdin))
        if "grub-install" in argv:
            boot = os.path.join(argv[1], "boot", "efi", "EFI", "BOOT")
            os.makedirs(boot, exist_ok=True)
            open(os.path.join(boot, "BOOTX64.EFI"), "wb").close()

    monkeypatch.setattr(backend, "_run_command", run_command)
    _, events = run_collecting(orchestration)
    assert "grub-install" in forwarded_for
    assert "grub-mkconfig" in forwarded_for
    assert (None, "grub-install: ok") in events


def test_run_writes_a_generic_initramfs_configuration(orchestration):
    run_collecting(orchestration)
    root = under(orchestration["work"], "root")
    written = orchestration["written"]
    assert "MODULES=most" in written[under(root, linux_offline.INITRAMFS_TOOLS_CONF)]
    assert 'hostonly="no"' in written[under(root, linux_offline.DRACUT_CONF)]


def test_the_initramfs_configuration_is_written_before_the_live_cleanup(
    orchestration, monkeypatch
):
    backend = orchestration["backend"]
    seen_when_purging: list[bool] = []
    original = backend._run_command
    root = under(orchestration["work"], "root")

    def run_command(argv, stdin=None, forward=None):
        if "apt-get purge" in " ".join(argv):
            seen_when_purging.append(
                under(root, linux_offline.INITRAMFS_TOOLS_CONF) in orchestration["written"]
            )
        original(argv, stdin, forward)

    monkeypatch.setattr(backend, "_run_command", run_command)
    run_collecting(orchestration)
    assert seen_when_purging == [True]


def test_run_removes_the_shim_fallback_and_says_so(orchestration, monkeypatch):
    backend = orchestration["backend"]
    leftovers: list[list[str]] = []
    original = backend._check_removable_loader

    def check(esp, progress, shim=None):
        original(esp, progress, shim)
        leftovers.append(sorted(os.listdir(os.path.join(esp, "EFI", "BOOT"))))

    monkeypatch.setattr(backend, "_check_removable_loader", check)
    _, events = run_collecting(orchestration)
    assert leftovers == [["BOOTX64.EFI"]]
    assert any("fbx64.efi" in text for _, text in events)


def test_check_removable_loader_refuses_a_missing_loader(tmp_path):
    backend = LinuxOfflineBackend()
    with pytest.raises(BackendError, match=r"BOOTX64\.EFI"):
        backend._check_removable_loader(str(tmp_path), lambda p, m: None)


def test_check_removable_loader_removes_fbx64_and_keeps_the_rest(tmp_path):
    backend = LinuxOfflineBackend()
    boot = tmp_path / "EFI" / "BOOT"
    boot.mkdir(parents=True)
    (boot / "BOOTX64.EFI").write_bytes(b"shim")
    (boot / "grubx64.efi").write_bytes(b"grub")
    (boot / "fbx64.efi").write_bytes(b"fallback")
    messages: list[str] = []
    backend._check_removable_loader(str(tmp_path), lambda p, m: messages.append(m))
    assert not (boot / "fbx64.efi").exists()
    assert (boot / "BOOTX64.EFI").exists()
    assert (boot / "grubx64.efi").exists()
    assert any("fbx64.efi" in m for m in messages)


def test_shim_without_its_grub_is_not_reported_as_portable(tmp_path):
    # With Secure Boot BOOTX64.EFI is shim, and shim starts grubx64.efi from
    # its own directory.  A GRUB that went to EFI/debian instead leaves a
    # drive that stops at "Failed to open \\EFI\\BOOT\\grubx64.efi".
    backend = LinuxOfflineBackend()
    (tmp_path / "EFI" / "BOOT").mkdir(parents=True)
    (tmp_path / "EFI" / "BOOT" / "BOOTX64.EFI").write_bytes(b"shim")
    (tmp_path / "EFI" / "debian").mkdir()
    (tmp_path / "EFI" / "debian" / "grubx64.efi").write_bytes(b"grub")
    messages: list[str] = []
    with pytest.raises(BackendError, match=r"grubx64\.efi"):
        backend._check_removable_loader(
            str(tmp_path), lambda p, m: messages.append(m), shim=True
        )
    assert not any("si avvia su altri PC" in message for message in messages)


@pytest.mark.parametrize(
    ("layout", "left"),
    [
        # The chain is complete without it: it goes.
        (("BOOTX64.EFI", "grubx64.efi", "fbx64.efi"), ["BOOTX64.EFI", "grubx64.efi"]),
        # It is what starts the drive: it stays.
        (("BOOTX64.EFI", "fbx64.efi"), ["BOOTX64.EFI", "fbx64.efi"]),
    ],
)
def test_both_backends_treat_the_shim_fallback_the_same_way(tmp_path, layout, left):
    from install_os_in_usb.core import esp

    trees = []
    for name in ("offline", "vm"):
        boot = tmp_path / name / "EFI" / "BOOT"
        boot.mkdir(parents=True)
        for file_name in layout:
            (boot / file_name).write_bytes(b"efi")
        trees.append(boot)
    # Offline Linux mode, after grub-install; VM mode, after the installer.
    LinuxOfflineBackend()._check_removable_loader(str(tmp_path / "offline"), lambda p, m: None)
    esp.repair_fallback(str(tmp_path / "vm"))
    assert [sorted(path.name for path in boot.iterdir()) for boot in trees] == [left, left]


def test_the_loader_names_live_in_core_esp_only():
    assert not hasattr(linux_offline, "REMOVABLE_LOADER")
    assert not hasattr(linux_offline, "SHIM_FALLBACK")


def test_run_uses_secure_boot_when_the_image_is_signed(orchestration, monkeypatch):
    monkeypatch.setattr(linux_offline, "secure_boot_available", lambda root: True)
    signed_shim_in(orchestration)
    _, events = run_collecting(orchestration)
    grub = next(c for c, _ in orchestration["commands"] if "grub-install" in c)
    assert "--uefi-secure-boot" in grub
    assert any("con Secure Boot" in text for _, text in events)
    assert not any("non ha messo shim" in text for _, text in events)


def signed_shim_in(orchestration, content: bytes = b"efi") -> None:
    """Put a signed shim in the extracted system, as shim-signed installs it.

    Same bytes as the fake grub-install writes to BOOTX64.EFI by default:
    grub-install copies this very file there.
    """
    orchestration["grub_help"]["extracted"]["usr/lib/shim/shimx64.efi.signed"] = content


def test_the_loader_is_shim_when_it_is_the_systems_signed_shim(tmp_path):
    root, esp_root = tmp_path / "root", tmp_path / "root" / "boot" / "efi"
    (root / "usr/lib/shim").mkdir(parents=True)
    (root / "usr/lib/shim/shimx64.efi.signed").write_bytes(b"shim 15.8")
    # FAT keeps whatever capitals the installer used.
    (esp_root / "EFI" / "boot").mkdir(parents=True)
    loader = esp_root / "EFI" / "boot" / "bootx64.efi"
    loader.write_bytes(b"shim 15.8")
    assert linux_offline.removable_loader_is_shim(str(root), str(esp_root)) is True
    # Same size, written in the same instant: different all the same.
    loader.write_bytes(b"grub 2.12")
    assert linux_offline.removable_loader_is_shim(str(root), str(esp_root)) is False
    loader.unlink()
    assert linux_offline.removable_loader_is_shim(str(root), str(esp_root)) is False


def test_without_a_signed_shim_in_the_system_the_loader_cannot_be_shim(tmp_path):
    esp_root = tmp_path / "root" / "boot" / "efi"
    (esp_root / "EFI" / "BOOT").mkdir(parents=True)
    (esp_root / "EFI" / "BOOT" / "BOOTX64.EFI").write_bytes(b"anything")
    assert linux_offline.removable_loader_is_shim(str(tmp_path / "root"), str(esp_root)) is False


def test_shim_put_there_by_grub_installs_own_choice_still_needs_its_grub(
    orchestration, monkeypatch
):
    # The derivative of #34: signed shim and GRUB in the image, a grub-install
    # without --uefi-secure-boot.  Nobody told it to use shim, and it did - but
    # left the signed GRUB somewhere else.  The files say so, whatever was asked.
    monkeypatch.setattr(linux_offline, "secure_boot_available", lambda root: True)
    orchestration["grub_help"]["text"] = UPSTREAM_GRUB_INSTALL_HELP
    signed_shim_in(orchestration)
    with pytest.raises(BackendError, match=r"shim.*grubx64\.efi"):
        run_collecting(orchestration)


def test_a_loader_that_is_not_shim_needs_nothing_beside_it(orchestration, monkeypatch):
    # Same grub-install, but it installed its own unsigned image: no chain.
    monkeypatch.setattr(linux_offline, "secure_boot_available", lambda root: True)
    orchestration["grub_help"]["text"] = UPSTREAM_GRUB_INSTALL_HELP
    signed_shim_in(orchestration, b"not what grub-install wrote")
    code, events = run_collecting(orchestration)
    assert code == 0
    assert any("si avvia su altri PC" in text for _, text in events)


def test_secure_boot_asked_for_and_not_delivered_is_said(orchestration, monkeypatch):
    monkeypatch.setattr(linux_offline, "secure_boot_available", lambda root: True)
    signed_shim_in(orchestration, b"not what grub-install wrote")
    _, events = run_collecting(orchestration)
    assert any("non ha messo shim" in text for _, text in events)


def test_grub_install_has_reads_the_help_text():
    assert linux_offline.grub_install_has(DEBIAN_GRUB_INSTALL_HELP)
    assert not linux_offline.grub_install_has(UPSTREAM_GRUB_INSTALL_HELP)
    # "--no-uefi-secure-boot" alone is not the option.
    only_the_negation = "      --no-uefi-secure-boot  do not install a signed image\n"
    assert not linux_offline.grub_install_has(only_the_negation)
    assert not linux_offline.grub_install_has("")


def test_a_grub_install_without_the_secure_boot_option_is_not_given_it(
    orchestration, monkeypatch
):
    # Signed shim and GRUB in the image, an upstream grub-install: passing
    # --uefi-secure-boot would end in "unrecognized option" at 85%, on a
    # drive that is already erased and filled.
    monkeypatch.setattr(linux_offline, "secure_boot_available", lambda root: True)
    orchestration["grub_help"]["text"] = UPSTREAM_GRUB_INSTALL_HELP
    code, events = run_collecting(orchestration)
    assert code == 0
    grub = next(c for c, _ in orchestration["commands"] if "grub-install" in c)
    assert "--uefi-secure-boot" not in grub
    assert any("non ha l'opzione --uefi-secure-boot" in text for _, text in events)
    # It does not claim grub-install can pick shim by itself, and it says what
    # the drive ended up with: no shim, so no Secure Boot.
    assert not any("sceglie da solo" in text for _, text in events)
    assert any("non ha messo shim" in text for _, text in events)
    assert 100 in [percent for percent, _ in events]


def test_a_grub_install_that_cannot_be_asked_is_run_without_the_option(
    orchestration, monkeypatch
):
    monkeypatch.setattr(linux_offline, "secure_boot_available", lambda root: True)
    backend = orchestration["backend"]
    faked = backend._run_command

    def run_command(argv, stdin=None, forward=None):
        if "--help" in argv:
            raise BackendError("Il comando chroot grub-install --help è fallito (codice 64).")
        return faked(argv, stdin, forward)

    monkeypatch.setattr(backend, "_run_command", run_command)
    code, events = run_collecting(orchestration)
    assert code == 0
    grub = next(c for c, _ in orchestration["commands"] if "grub-install" in c)
    assert "--uefi-secure-boot" not in grub
    assert any("grub-install --help non ha risposto" in text for _, text in events)


def test_the_image_is_not_asked_about_secure_boot_when_it_has_no_signed_loader(
    orchestration, monkeypatch
):
    monkeypatch.setattr(linux_offline, "secure_boot_available", lambda root: False)
    code, _ = run_collecting(orchestration)
    assert code == 0
    assert orchestration["grub_help"]["asked"] == 0


def test_an_image_with_a_signed_loader_is_asked_exactly_once(orchestration, monkeypatch):
    monkeypatch.setattr(linux_offline, "secure_boot_available", lambda root: True)
    run_collecting(orchestration)
    assert orchestration["grub_help"]["asked"] == 1


def test_run_says_when_secure_boot_is_not_possible(orchestration, monkeypatch):
    monkeypatch.setattr(linux_offline, "secure_boot_available", lambda root: False)
    _, events = run_collecting(orchestration)
    grub = next(c for c, _ in orchestration["commands"] if "grub-install" in c)
    assert "--uefi-secure-boot" not in grub
    assert any("senza Secure Boot" in text for _, text in events)
