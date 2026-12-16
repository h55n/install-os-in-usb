"""Tests for the QEMU backend."""

from __future__ import annotations

import os
import subprocess
from unittest.mock import patch

import pytest
from isoimage import build_iso

from install_os_in_usb.backends import linux_offline, vm
from install_os_in_usb.backends.base import BackendError, InstallMode, InstallRequest


def make_request(iso: str, **kwargs) -> InstallRequest:
    options = {"disk_device": "/dev/sdz", "mode": InstallMode.VM}
    options.update(kwargs)
    return InstallRequest(iso_path=iso, **options)


# ----------------------------------------------------------------------
# Command line
# ----------------------------------------------------------------------
def test_build_command_contains_iso_and_disk(fake_iso):
    cmd = vm.build_command(make_request(fake_iso))
    joined = " ".join(cmd)
    assert fake_iso in joined
    assert "/dev/sdz" in joined


def test_build_command_uses_sata_not_virtio_for_the_target(fake_iso):
    # The Windows installer ships no virtio drivers.
    cmd = " ".join(vm.build_command(make_request(fake_iso)))
    assert "ide-hd,drive=usbtarget" in cmd
    assert "ich9-ahci" in cmd
    assert "if=virtio" not in cmd


def test_build_command_boots_the_iso_only_once(fake_iso):
    # Windows setup reboots mid-installation; it must continue from the drive.
    cmd = vm.build_command(make_request(fake_iso))
    assert "once=d,menu=on" in cmd


def test_build_command_disables_write_cache(fake_iso):
    cmd = " ".join(vm.build_command(make_request(fake_iso)))
    assert "cache=none" in cmd


def test_build_command_honours_memory_and_cpus(fake_iso):
    cmd = vm.build_command(make_request(fake_iso, memory_mb=8192, cpus=4))
    assert cmd[cmd.index("-m") + 1] == "8192"
    assert cmd[cmd.index("-smp") + 1] == "4"


def test_build_command_adds_firmware_when_available(fake_iso, tmp_path):
    code = tmp_path / "OVMF_CODE.fd"
    code.write_bytes(b"\x00")
    varsfile = tmp_path / "OVMF_VARS.fd"
    varsfile.write_bytes(b"\x00")
    cmd = " ".join(vm.build_command(make_request(fake_iso), str(code), str(varsfile)))
    # The units are explicit because the Secure Boot global below protects
    # unit 0 by name; leaving them to argument order hides that dependency.
    assert f"if=pflash,unit=0,format=raw,readonly=on,file={code}" in cmd
    assert f"if=pflash,unit=1,format=raw,file={varsfile}" in cmd


def test_build_command_without_firmware_has_no_pflash(fake_iso):
    cmd = " ".join(vm.build_command(make_request(fake_iso)))
    assert "pflash" not in cmd


# ----------------------------------------------------------------------
# Firmware discovery
# ----------------------------------------------------------------------
def test_find_ovmf_picks_the_first_complete_pair(tmp_path):
    code = tmp_path / "OVMF_CODE.fd"
    code.write_bytes(b"\x00")
    variables = tmp_path / "OVMF_VARS.fd"
    variables.write_bytes(b"\x00")
    found_code, found_vars = vm.find_ovmf(
        pairs=(
            (str(tmp_path / "missing.fd"), str(tmp_path / "missing_vars.fd")),
            (str(code), str(variables)),
        )
    )
    assert (found_code, found_vars) == (str(code), str(variables))


def test_find_ovmf_refuses_half_a_pair(tmp_path):
    # A code image paired with a variable store of a different size gives a
    # machine that will not boot, so an incomplete pair must be skipped.
    code = tmp_path / "OVMF_CODE_4M.fd"
    code.write_bytes(b"\x00")
    assert vm.find_ovmf(pairs=((str(code), str(tmp_path / "absent_VARS.fd")),)) == (None, None)


def test_find_ovmf_skips_an_incomplete_pair_for_a_complete_one(tmp_path):
    orphan_code = tmp_path / "orphan_CODE.fd"
    orphan_code.write_bytes(b"\x00")
    code = tmp_path / "good_CODE.fd"
    code.write_bytes(b"\x00")
    variables = tmp_path / "good_VARS.fd"
    variables.write_bytes(b"\x00")
    found = vm.find_ovmf(
        pairs=(
            (str(orphan_code), str(tmp_path / "nope.fd")),
            (str(code), str(variables)),
        )
    )
    assert found == (str(code), str(variables))


def test_find_ovmf_resolves_firmware_shipped_with_qemu(tmp_path):
    # The Windows build keeps share/ next to the binary.
    share = tmp_path / "share"
    share.mkdir()
    (share / "code.fd").write_bytes(b"\x00")
    (share / "vars.fd").write_bytes(b"\x00")
    qemu = tmp_path / "qemu-system-x86_64.exe"
    qemu.write_bytes(b"\x00")
    code, variables = vm.find_ovmf(
        pairs=(("share/code.fd", "share/vars.fd"),), qemu=str(qemu)
    )
    assert code == str(share / "code.fd")
    assert variables == str(share / "vars.fd")


def test_find_ovmf_ignores_relative_pairs_without_qemu(tmp_path):
    assert vm.find_ovmf(pairs=(("share/code.fd", "share/vars.fd"),)) == (None, None)


def test_the_shipped_firmware_pairs_are_consistent():
    # Every pair must name a code image and a variable store, never two of one.
    for code, variables in vm.FIRMWARE_PAIRS:
        assert code != variables
        assert "VARS" in variables.upper() or "vars" in variables


def test_prepare_vars_copy_is_writable_and_separate(tmp_path):
    template = tmp_path / "OVMF_VARS.fd"
    template.write_bytes(b"template")
    target_dir = tmp_path / "run"
    target_dir.mkdir()
    copy = vm.prepare_vars_copy(str(template), str(target_dir))
    assert copy != str(template)
    with open(copy, "r+b") as handle:  # must not raise
        handle.write(b"x")
    assert template.read_bytes() == b"template"


def test_accelerator_is_a_known_value():
    assert vm.accelerator() in {"kvm:tcg", "whpx:tcg", "tcg"}


def test_the_accelerator_list_is_separated_by_colons():
    """``-machine accel=`` takes ``accels1[:accels2[:...]]``.

    A comma ends the accel value and starts another machine property, so
    ``accel=kvm,tcg`` asks for a property named ``tcg`` and QEMU will not
    start.  This test exists because the old one asserted the broken value.
    """
    for system, kvm in (("Windows", False), ("Linux", True), ("Linux", False)):
        with (
            patch.object(vm.platform, "system", lambda s=system: s),
            patch.object(vm.os.path, "exists", lambda p, k=kvm: k and p == "/dev/kvm"),
        ):
            assert "," not in vm.accelerator()


def accelerator_for(system: str, has_kvm: bool) -> str:
    """What accelerator() returns on a host of that shape."""
    with (
        patch.object(vm.platform, "system", lambda: system),
        patch.object(vm.os.path, "exists", lambda p: has_kvm and p == "/dev/kvm"),
    ):
        return vm.accelerator()


# The real values, not copies of them: a change in accelerator() has to reach
# the structural test below, or it would keep passing on a broken accel list.
HOST_ACCELERATORS = [
    accelerator_for("Windows", False),
    accelerator_for("Linux", True),
    accelerator_for("Linux", False),
]


@pytest.mark.parametrize("accel", HOST_ACCELERATORS)
@pytest.mark.parametrize("secure_boot", [False, True])
def test_every_machine_property_is_a_key_value_pair(fake_iso, monkeypatch, accel, secure_boot):
    """The structural check that would have caught the accel=kvm,tcg bug.

    Whatever the accelerator and the options, ``-machine`` is
    ``[type=]name[,prop=value[,...]]``: after the machine type, a comma-
    separated item with no ``=`` in it is not something QEMU accepts.

    Every accelerator is built here, not only this machine's, because that is
    how the bug survived four releases: a runner without /dev/kvm takes the
    plain ``tcg`` path, the one case that was already correct, so the suite
    stayed green while QEMU would not start for anybody with hardware
    acceleration.
    """
    monkeypatch.setattr(vm, "accelerator", lambda: accel)
    cmd = vm.build_command(make_request(fake_iso, secure_boot=secure_boot))
    machine = cmd[cmd.index("-machine") + 1]
    kind, *properties = machine.split(",")
    assert kind and "=" not in kind, machine
    bare = [item for item in properties if "=" not in item]
    assert bare == [], f"-machine {machine} has bare {bare}"


def test_check_requirements_reports_every_dependency():
    names = {r.name for r in vm.check_requirements()}
    assert "QEMU" in names
    assert "Firmware UEFI (OVMF)" in names


def test_missing_requirements_is_a_subset_of_requirements():
    assert set(vm.missing_requirements()).issubset(set(vm.check_requirements()))


# ----------------------------------------------------------------------
# Validation
# ----------------------------------------------------------------------
def test_validate_request_rejects_a_missing_iso(tmp_path):
    request = make_request(str(tmp_path / "nope.iso"))
    with pytest.raises(BackendError, match="non trovato"):
        vm.validate_request(request)


def test_validate_request_rejects_an_empty_disk(fake_iso):
    with pytest.raises(BackendError, match="disco"):
        vm.validate_request(make_request(fake_iso, disk_device=""))


@pytest.mark.parametrize("memory", [0, 512, vm.MAX_MEMORY_MB + 1])
def test_validate_request_rejects_impossible_memory(fake_iso, memory):
    with pytest.raises(BackendError, match="Memoria"):
        vm.validate_request(make_request(fake_iso, memory_mb=memory))


@pytest.mark.parametrize("cpus", [0, -1, vm.MAX_CPUS + 1])
def test_validate_request_rejects_impossible_cpu_counts(fake_iso, cpus):
    with pytest.raises(BackendError, match="CPU"):
        vm.validate_request(make_request(fake_iso, cpus=cpus))


def test_validate_request_accepts_a_sane_request(fake_iso):
    vm.validate_request(make_request(fake_iso))  # must not raise


# ----------------------------------------------------------------------
# Running and cancelling
# ----------------------------------------------------------------------
class FakeProcess:
    """A stand-in for a QEMU process, with no process involved."""

    def __init__(self, lines: list[str] | None = None, returncode: int = 0) -> None:
        self.stdout = iter(lines or [])
        self._returncode = returncode
        self.terminated = False
        self.killed = False

    def poll(self):
        return None if not self.terminated else self._returncode

    def wait(self, timeout=None):
        return self._returncode

    def terminate(self):
        self.terminated = True

    def kill(self):
        self.killed = True


# The fixture below replaces the detection; the tests of the detection itself
# put it back.
REAL_WINDOWS_DETECTION = vm.looks_like_windows_iso


@pytest.fixture
def patched_vm(monkeypatch, tmp_path):
    """A backend whose external dependencies are all faked."""
    code = tmp_path / "OVMF_CODE.fd"
    code.write_bytes(b"\x00")
    varsfile = tmp_path / "OVMF_VARS.fd"
    varsfile.write_bytes(b"\x00")
    monkeypatch.setattr(vm, "qemu_binary", lambda: "/usr/bin/qemu-system-x86_64")
    monkeypatch.setattr(vm, "find_ovmf", lambda *a, **k: (str(code), str(varsfile)))
    monkeypatch.setattr(vm.unmount, "restore_disk", lambda device: [])
    monkeypatch.setattr(vm, "accelerator", lambda: "kvm:tcg")
    monkeypatch.setattr(vm.unmount, "release_disk", lambda device: [f"{device} liberato."])
    monkeypatch.setattr(vm.privileges, "elevate_command", lambda cmd, env=None: list(cmd))
    monkeypatch.setattr(vm.esp, "check_fallback_loader", lambda device: vm.esp.BootCheck("ok"))
    monkeypatch.setattr(vm, "looks_like_windows_iso", lambda path: False)
    return vm.VmBackend()


def test_run_reports_progress_and_succeeds(patched_vm, monkeypatch, fake_iso):
    monkeypatch.setattr(
        subprocess, "Popen", lambda *a, **k: FakeProcess(["avvio\n", "pronto\n"])
    )
    events: list[tuple[int | None, str]] = []
    code = patched_vm.run(make_request(fake_iso), lambda p, m: events.append((p, m)))
    assert code == 0
    percentages = [p for p, _ in events if p is not None]
    assert percentages == sorted(percentages)
    assert percentages[-1] == 100
    assert any("QEMU: avvio" in m for _, m in events)


def test_run_raises_when_qemu_is_missing(patched_vm, monkeypatch, fake_iso):
    monkeypatch.setattr(vm, "qemu_binary", lambda: None)
    with pytest.raises(BackendError, match="QEMU non è installato"):
        patched_vm.run(make_request(fake_iso), lambda p, m: None)


def test_run_raises_when_firmware_is_missing(patched_vm, monkeypatch, fake_iso):
    monkeypatch.setattr(vm, "find_ovmf", lambda *a, **k: (None, None))
    with pytest.raises(BackendError, match="OVMF"):
        patched_vm.run(make_request(fake_iso), lambda p, m: None)


def test_run_reports_a_non_zero_exit_code(patched_vm, monkeypatch, fake_iso):
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: FakeProcess([], returncode=3))
    with pytest.raises(BackendError, match="codice 3"):
        patched_vm.run(make_request(fake_iso), lambda p, m: None)


def test_run_wraps_a_failing_launch(patched_vm, monkeypatch, fake_iso):
    def boom(*args, **kwargs):
        raise OSError("permesso negato")

    monkeypatch.setattr(subprocess, "Popen", boom)
    with pytest.raises(BackendError, match="Impossibile avviare QEMU"):
        patched_vm.run(make_request(fake_iso), lambda p, m: None)


def test_cancel_before_start_is_harmless(patched_vm):
    patched_vm.cancel()
    assert patched_vm.cancelled


def test_cancel_stops_the_process(patched_vm):
    process = FakeProcess()
    patched_vm._process = process
    patched_vm.cancel()
    assert process.terminated
    assert patched_vm.cancelled


def test_cancel_kills_a_process_that_ignores_terminate(patched_vm):
    class Stubborn(FakeProcess):
        def wait(self, timeout=None):
            if timeout is not None:
                raise subprocess.TimeoutExpired(cmd="qemu", timeout=timeout)
            return 0

    process = Stubborn()
    patched_vm._process = process
    patched_vm.cancel()
    assert process.killed


def test_cancelled_run_does_not_raise(patched_vm, fake_iso):
    patched_vm.cancel()
    code = patched_vm.run(make_request(fake_iso), lambda p, m: None)
    assert code == 0


def test_run_cleans_up_its_temporary_directory(patched_vm, monkeypatch, fake_iso):
    created: list[str] = []
    real_mkdtemp = vm.tempfile.mkdtemp

    def record(*args, **kwargs):
        path = real_mkdtemp(*args, **kwargs)
        created.append(path)
        return path

    monkeypatch.setattr(vm.tempfile, "mkdtemp", record)
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: FakeProcess())
    patched_vm.run(make_request(fake_iso), lambda p, m: None)
    assert created
    assert not any(os.path.isdir(path) for path in created)


# ----------------------------------------------------------------------
# Optional TPM 2.0 emulation through swtpm
# ----------------------------------------------------------------------
def test_find_swtpm_picks_the_first_existing_candidate(tmp_path, monkeypatch):
    present = tmp_path / "swtpm"
    present.write_bytes(b"\x00")
    monkeypatch.setattr(vm, "swtpm_binary", lambda: None)
    found = vm.find_swtpm(
        candidates=(str(tmp_path / "missing"), str(present)),
    )
    assert found == str(present)


def test_find_swtpm_is_none_when_the_binary_is_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(vm, "swtpm_binary", lambda: None)
    assert vm.find_swtpm(candidates=(str(tmp_path / "missing"),)) is None


def test_check_requirements_reports_swtpm_as_optional(monkeypatch):
    monkeypatch.setattr(vm, "tpm_supported", lambda: True)
    monkeypatch.setattr(vm, "find_swtpm", lambda: None)
    requirement = next(
        r for r in vm.check_requirements() if "swtpm" in r.name.lower()
    )
    assert requirement.optional
    assert not requirement.found
    assert all("swtpm" not in r.name.lower() for r in vm.missing_requirements())


def test_check_requirements_marks_a_found_swtpm(monkeypatch):
    monkeypatch.setattr(vm, "tpm_supported", lambda: True)
    monkeypatch.setattr(vm, "find_swtpm", lambda: "/usr/bin/swtpm")
    requirement = next(
        r for r in vm.check_requirements() if "swtpm" in r.name.lower()
    )
    assert requirement.optional
    assert requirement.found


def test_build_command_adds_tpm_when_swtpm_is_available(fake_iso, tmp_path):
    socket_path = tmp_path / "swtpm.sock"
    cmd = " ".join(
        vm.build_command(make_request(fake_iso), swtpm_socket=str(socket_path))
    )
    assert f"-chardev socket,id=chrtpm,path={socket_path}" in cmd
    assert "-tpmdev emulator,id=tpm0,chardev=chrtpm" in cmd
    assert "-device tpm-tis,tpmdev=tpm0" in cmd


def test_build_command_has_no_tpm_when_swtpm_is_missing(fake_iso, monkeypatch):
    monkeypatch.setattr(vm, "find_swtpm", lambda: None)
    cmd = vm.build_command(make_request(fake_iso))
    assert "-chardev" not in cmd
    assert "-tpmdev" not in cmd
    assert "tpm-tis" not in " ".join(cmd)


def test_build_command_has_no_tpm_without_a_socket_even_if_swtpm_is_installed(
    fake_iso, monkeypatch
):
    # Regression: merely having the swtpm binary installed must not add TPM
    # arguments pointing at a socket nobody created; only an explicit
    # per-run socket from a started emulator does.
    monkeypatch.setattr(vm, "find_swtpm", lambda: "/usr/bin/swtpm")
    cmd = " ".join(vm.build_command(make_request(fake_iso)))
    assert "-chardev" not in cmd
    assert "-tpmdev" not in cmd
    assert "tpm-tis" not in cmd


def test_run_starts_and_stops_swtpm(patched_vm, monkeypatch, fake_iso, tmp_path):
    commands: list[list[str]] = []
    processes: list[FakeProcess] = []
    sockets: list[str] = []

    def fake_popen(command, **kwargs):
        commands.append(list(command))
        process = FakeProcess()
        processes.append(process)
        if command[1:2] == ["socket"]:
            control = command[command.index("--ctrl") + 1]
            socket_path = control.split("path=", 1)[1]
            sockets.append(socket_path)
            open(socket_path, "wb").close()
        return process

    monkeypatch.setattr(vm, "tpm_supported", lambda: True)
    monkeypatch.setattr(vm, "find_swtpm", lambda: "/usr/bin/swtpm")
    monkeypatch.setattr(subprocess, "Popen", fake_popen)

    assert patched_vm.run(make_request(fake_iso), lambda p, m: None) == 0

    swtpm_command = next(c for c in commands if c[1:2] == ["socket"])
    assert "--tpm2" in swtpm_command
    assert "--terminate" in swtpm_command
    state = swtpm_command[swtpm_command.index("--tpmstate") + 1]
    assert state.startswith("dir=")
    assert sockets
    assert all(not os.path.exists(path) for path in sockets)
    assert processes[0].terminated
    assert "-device" in commands[-1]
    assert "tpm-tis,tpmdev=tpm0" in commands[-1]


def test_run_without_swtpm_keeps_the_old_command(
    patched_vm, monkeypatch, fake_iso
):
    commands: list[list[str]] = []

    def fake_popen(command, **kwargs):
        commands.append(list(command))
        return FakeProcess()

    monkeypatch.setattr(vm, "find_swtpm", lambda: None)
    monkeypatch.setattr(subprocess, "Popen", fake_popen)

    assert patched_vm.run(make_request(fake_iso), lambda p, m: None) == 0
    assert len(commands) == 1
    assert "-chardev" not in commands[0]
    assert "-tpmdev" not in commands[0]


def test_cancel_stops_the_swtpm_process(patched_vm):
    process = FakeProcess()
    patched_vm._swtpm_process = process
    patched_vm.cancel()
    assert process.terminated
    assert patched_vm.cancelled


class ExitedProcess(FakeProcess):
    """A swtpm that died at once, before creating its control socket."""

    def poll(self):
        return 1


def test_run_falls_back_to_no_tpm_when_swtpm_never_creates_its_socket(
    patched_vm, monkeypatch, fake_iso
):
    # Issue #8: QEMU pointed at a socket nobody listens on exits before it
    # opens the drive, and the TPM is supposed to be optional.
    commands: list[list[str]] = []
    swtpm_processes: list[FakeProcess] = []

    def fake_popen(command, **kwargs):
        commands.append(list(command))
        if command[1:2] == ["socket"]:
            process = ExitedProcess()
            swtpm_processes.append(process)
            return process
        return FakeProcess()

    monkeypatch.setattr(vm, "tpm_supported", lambda: True)
    monkeypatch.setattr(vm, "find_swtpm", lambda: "/usr/bin/swtpm")
    monkeypatch.setattr(subprocess, "Popen", fake_popen)
    messages: list[str] = []

    assert patched_vm.run(make_request(fake_iso), lambda p, m: messages.append(m)) == 0

    qemu_command = commands[-1]
    assert "-tpmdev" not in qemu_command
    assert "-chardev" not in qemu_command
    assert any("TPM 2.0 non disponibile" in m for m in messages)


def test_prepare_tpm_is_skipped_on_hosts_without_tpm_support(patched_vm, monkeypatch, tmp_path):
    # Issue #10: QEMU for Windows has no -tpmdev emulator backend.
    monkeypatch.setattr(vm, "tpm_supported", lambda: False)
    monkeypatch.setattr(vm, "find_swtpm", lambda: "C:/swtpm/swtpm.exe")
    started: list[list[str]] = []
    monkeypatch.setattr(
        subprocess, "Popen", lambda command, **k: started.append(command) or FakeProcess()
    )
    patched_vm._workdir = str(tmp_path)
    assert patched_vm._prepare_tpm(lambda p, m: None) is None
    assert started == []


@pytest.mark.parametrize(
    ("system", "supported"), [("Windows", False), ("Linux", True), ("Darwin", True)]
)
def test_tpm_supported_follows_the_host(monkeypatch, system, supported):
    monkeypatch.setattr(vm.platform, "system", lambda: system)
    assert vm.tpm_supported() is supported


def test_check_requirements_explains_why_there_is_no_tpm_on_windows(monkeypatch):
    monkeypatch.setattr(vm, "tpm_supported", lambda: False)
    monkeypatch.setattr(vm, "find_swtpm", lambda: "C:/swtpm/swtpm.exe")
    requirement = next(r for r in vm.check_requirements() if "swtpm" in r.name.lower())
    assert not requirement.found
    assert requirement.optional
    assert "Windows" in requirement.detail


def test_cancel_right_after_release_gives_the_disk_back_once(patched_vm, monkeypatch, fake_iso):
    # Issue #9: the early return on cancel used to skip restore_disk(), which
    # left a Windows drive offline and invisible in Explorer.
    restored: list[str] = []
    monkeypatch.setattr(vm.unmount, "restore_disk", lambda device: restored.append(device) or [])

    def release_then_cancel(device):
        patched_vm.cancel()
        return []

    monkeypatch.setattr(vm.unmount, "release_disk", release_then_cancel)
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: FakeProcess())
    assert patched_vm.run(make_request(fake_iso), lambda p, m: None) == 0
    assert restored == ["/dev/sdz"]


def test_a_normal_run_gives_the_disk_back_exactly_once(patched_vm, monkeypatch, fake_iso):
    restored: list[str] = []
    monkeypatch.setattr(vm.unmount, "restore_disk", lambda device: restored.append(device) or [])
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: FakeProcess())
    patched_vm.run(make_request(fake_iso), lambda p, m: None)
    assert restored == ["/dev/sdz"]


def test_a_half_failed_release_is_still_given_back(patched_vm, monkeypatch, fake_iso):
    # On Windows release_disk() takes the disk offline, then clears read-only:
    # if the second step fails the disk is already offline and must come back.
    restored: list[str] = []
    monkeypatch.setattr(vm.unmount, "restore_disk", lambda device: restored.append(device) or [])

    def offline_then_fail(device):
        raise BackendError("Impossibile mettere offline il disco 3")

    monkeypatch.setattr(vm.unmount, "release_disk", offline_then_fail)
    with pytest.raises(BackendError):
        patched_vm.run(make_request(fake_iso), lambda p, m: None)
    assert restored == ["/dev/sdz"]


def test_run_puts_a_windows_disk_back_online(patched_vm, monkeypatch, fake_iso):
    restored: list[str] = []
    monkeypatch.setattr(
        vm.unmount,
        "restore_disk",
        lambda device: restored.append(device) or [f"Disco {device} rimesso online."],
    )
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: FakeProcess())
    messages: list[str] = []
    patched_vm.run(make_request(fake_iso), lambda p, m: messages.append(m))
    assert restored == ["/dev/sdz"]
    assert any("rimesso online" in m for m in messages)


def test_the_disk_is_restored_even_when_qemu_fails(patched_vm, monkeypatch, fake_iso):
    restored: list[str] = []
    monkeypatch.setattr(vm.unmount, "restore_disk", lambda device: restored.append(device) or [])
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: FakeProcess([], returncode=3))
    with pytest.raises(BackendError):
        patched_vm.run(make_request(fake_iso), lambda p, m: None)
    assert restored == ["/dev/sdz"]


def test_cleanup_still_runs_when_the_progress_callback_raises_while_restoring(
    patched_vm, monkeypatch, fake_iso
):
    # _restore_disk() reports through the caller's callback, a GUI callback
    # crossing a thread boundary.  If it raises, swtpm and the work directory
    # (firmware variables, answer file) must still be cleaned up.
    monkeypatch.setattr(
        vm.unmount, "restore_disk", lambda device: [f"Disco {device} rimesso online."]
    )
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: FakeProcess())
    cleaned: list[str | None] = []
    cleanup = patched_vm._cleanup

    def recording_cleanup():
        cleaned.append(patched_vm._workdir)
        cleanup()

    monkeypatch.setattr(patched_vm, "_cleanup", recording_cleanup)

    def progress(percent, message):
        if "rimesso online" in message:
            raise RuntimeError("la finestra è stata chiusa")

    with pytest.raises(RuntimeError, match="finestra"):
        patched_vm.run(make_request(fake_iso), progress)
    assert len(cleaned) == 1
    assert cleaned[0] is not None and not os.path.exists(cleaned[0])


# ----------------------------------------------------------------------
# Secure Boot (issue #12)
# ----------------------------------------------------------------------
def test_build_command_without_secure_boot_keeps_the_plain_machine(fake_iso):
    cmd = vm.build_command(make_request(fake_iso))
    machine = cmd[cmd.index("-machine") + 1]
    assert "smm=on" not in machine
    assert "driver=cfi.pflash01,property=secure,value=on" not in cmd
    assert "ICH9-LPC.disable_s3=1" not in cmd


def test_build_command_with_secure_boot_enables_smm_and_secure_flash(fake_iso):
    cmd = vm.build_command(make_request(fake_iso, secure_boot=True))
    machine = cmd[cmd.index("-machine") + 1]
    assert "smm=on" in machine
    assert "q35" in machine
    assert "driver=cfi.pflash01,property=secure,value=on" in cmd
    assert "ICH9-LPC.disable_s3=1" in cmd


def test_build_command_with_secure_boot_keeps_the_code_image_read_only(fake_iso, tmp_path):
    code = tmp_path / "OVMF_CODE.secboot.fd"
    code.write_bytes(b"\x00")
    varsfile = tmp_path / "OVMF_VARS.ms.fd"
    varsfile.write_bytes(b"\x00")
    cmd = " ".join(
        vm.build_command(make_request(fake_iso, secure_boot=True), str(code), str(varsfile))
    )
    # The key store is only tamper-proof while the code image cannot be written.
    assert f"if=pflash,unit=0,format=raw,readonly=on,file={code}" in cmd
    assert f"if=pflash,unit=1,format=raw,file={varsfile}" in cmd


def test_firmware_pairs_switches_between_the_two_lists():
    assert vm.firmware_pairs() is vm.FIRMWARE_PAIRS
    assert vm.firmware_pairs(secure_boot=False) is vm.FIRMWARE_PAIRS
    assert vm.firmware_pairs(secure_boot=True) is vm.SECURE_BOOT_FIRMWARE_PAIRS


def test_secure_boot_pairs_are_distinct_and_complete():
    # A half pair is worse than none: it only shows up as a machine that will
    # not boot, so every entry must name both files and no pair may be shared
    # with the ordinary list.
    for code, variables in vm.SECURE_BOOT_FIRMWARE_PAIRS:
        assert code and variables
        assert code != variables
    assert not set(vm.SECURE_BOOT_FIRMWARE_PAIRS) & set(vm.FIRMWARE_PAIRS)


def test_secure_boot_pairs_are_tried_in_order(tmp_path):
    first_code = tmp_path / "first.secboot.fd"
    second_code = tmp_path / "second.secboot.fd"
    second_vars = tmp_path / "second.ms.fd"
    second_code.write_bytes(b"\x00")
    second_vars.write_bytes(b"\x00")
    pairs = (
        (str(first_code), str(tmp_path / "first.ms.fd")),  # neither file exists
        (str(second_code), str(second_vars)),
    )
    assert vm.find_ovmf(pairs) == (str(second_code), str(second_vars))


def test_check_requirements_reports_secure_boot_as_optional(monkeypatch):
    monkeypatch.setattr(vm, "find_ovmf", lambda *a, **k: (None, None))
    secure = next(r for r in vm.check_requirements() if r.name == "Secure Boot (OVMF)")
    assert secure.optional is True
    assert secure.found is False
    # Optional requirements must never stop an installation.
    assert secure.name not in [r.name for r in vm.missing_requirements()]


def test_select_firmware_refuses_to_fall_back_when_secure_boot_is_asked_for(fake_iso, monkeypatch):
    # Falling back to the ordinary firmware would fail the Windows 11 check
    # half an hour into the run, with nothing explaining why.
    monkeypatch.setattr(vm, "find_ovmf", lambda *a, **k: (None, None))
    backend = vm.VmBackend()
    with pytest.raises(BackendError) as excinfo:
        backend._select_firmware(make_request(fake_iso, secure_boot=True), lambda *a: None)
    assert "Secure Boot" in str(excinfo.value)


def test_select_firmware_uses_the_secure_boot_list_when_asked(fake_iso):
    seen: list[tuple] = []

    def fake_find(pairs=vm.FIRMWARE_PAIRS, **kwargs):
        seen.append(pairs)
        return "/code.fd", "/vars.fd"

    backend = vm.VmBackend()
    messages: list[str] = []
    original = vm.find_ovmf
    vm.find_ovmf = fake_find
    try:
        code, variables = backend._select_firmware(
            make_request(fake_iso, secure_boot=True), lambda _p, m: messages.append(m)
        )
    finally:
        vm.find_ovmf = original
    assert code == "/code.fd" and variables == "/vars.fd"
    assert seen == [vm.SECURE_BOOT_FIRMWARE_PAIRS]
    assert any("Secure Boot" in message for message in messages)


# ----------------------------------------------------------------------
# The drive is re-checked right before it is taken
# ----------------------------------------------------------------------
def test_run_refuses_a_drive_that_changed_since_it_was_confirmed(
    patched_vm, monkeypatch, fake_iso
):
    from install_os_in_usb.backends.base import DiskIdentity
    from install_os_in_usb.core.disks import Disk

    released: list[str] = []
    monkeypatch.setattr(vm.unmount, "release_disk", lambda d: released.append(d) or [])
    swapped = Disk(device="/dev/sdz", model="Altro", size_gb=500.0, removable=True)
    monkeypatch.setattr(vm.disks, "list_removable_disks", lambda: [swapped])
    request = make_request(
        fake_iso, expected_disk=DiskIdentity(model="Chiavetta", size_bytes=8 * 10**9)
    )
    with pytest.raises(BackendError, match="non è più il disco che hai scelto"):
        patched_vm.run(request, lambda p, m: None)
    assert released == []


# ----------------------------------------------------------------------
# Windows ISOs get an answer-file stick (#11)
# ----------------------------------------------------------------------
def iso_with_label(path, label: str) -> str:
    data = bytearray(18 * 2048)
    pvd = 16 * 2048
    data[pvd] = 1
    data[pvd + 1 : pvd + 6] = b"CD001"
    data[pvd + 40 : pvd + 72] = label.encode("ascii").ljust(32)
    path.write_bytes(bytes(data))
    return str(path)


@pytest.mark.parametrize(
    "label", ["CCCOMA_X64FRE_IT-IT_DV9", "CPBA_X64FRE_EN-US_DV9", "ESD-ISO", "CENA_X64FREV_EN-US"]
)
def test_windows_isos_are_recognised_by_their_label(tmp_path, label):
    assert vm.looks_like_windows_iso(iso_with_label(tmp_path / "w.iso", label))


@pytest.mark.parametrize("label", ["Ubuntu 24.04 LTS amd64", "d-live 12.8.0 gn amd64", ""])
def test_linux_isos_are_not_taken_for_windows(tmp_path, label):
    assert not vm.looks_like_windows_iso(iso_with_label(tmp_path / "l.iso", label))


@pytest.mark.parametrize(
    ("label", "other"),
    [
        ("CCCOMA_X64FRE_IT-IT_DV9", ""), ("ESD-ISO", ""), ("Ubuntu 24.04 LTS amd64", ""),
        ("CCCOMA_X86FRE_IT-IT_DV9", "X86"), ("CCCOMA_A64FRE_EN-US_DV9", "A64"),
        ("CPBA_ARM64FRE_EN-US_DV9", "ARM64"),
    ],
)
def test_the_label_says_when_a_windows_iso_is_not_x64(tmp_path, label, other):
    assert vm.other_architecture(iso_with_label(tmp_path / "w.iso", label)) == other


def test_vm_mode_warns_about_an_iso_for_another_architecture(patched_vm, monkeypatch, tmp_path):
    # The virtual machine is x64: such an installer will not start, and the
    # amd64 answer file would be for nobody.  Said before the wait, not after.
    monkeypatch.setattr(vm, "looks_like_windows_iso", REAL_WINDOWS_DETECTION)
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: FakeProcess())
    messages: list[str] = []
    iso = iso_with_label(tmp_path / "arm.iso", "CCCOMA_A64FRE_EN-US_DV9")
    patched_vm.run(make_request(iso), lambda p, m: messages.append(m))
    assert any("altra architettura (A64)" in m for m in messages)
    messages.clear()
    iso = iso_with_label(tmp_path / "x64.iso", "CCCOMA_X64FRE_EN-US_DV9")
    patched_vm.run(make_request(iso), lambda p, m: messages.append(m))
    assert not any("altra architettura" in m for m in messages)


def test_a_file_that_is_not_an_iso_is_not_windows(fake_iso):
    assert vm.iso_volume_label(fake_iso) == ""
    assert not vm.looks_like_windows_iso(fake_iso)


# The second opinion: the file tree, for an image whose label says nothing.
def test_a_windows_iso_with_an_unusual_label_is_recognised_by_its_files(tmp_path):
    iso = build_iso(
        tmp_path / "remastered.iso",
        {"bootmgr": b"x", "sources/boot.wim": b"x", "sources/install.wim": b"x"},
        label="MY_CUSTOM_BUILD",
    )
    assert not vm._WINDOWS_LABEL_RE.search(vm.iso_volume_label(iso).upper())
    assert vm.looks_like_windows_iso(iso)


def test_an_install_wim_over_4_gib_does_not_hide_a_windows_iso(tmp_path):
    # A file over 4 GiB is stored in several extents, which the ISO reader
    # refuses to extract.  On a current image that file is install.wim: the
    # refusal used to be swallowed and the image taken for "not Windows".
    iso = build_iso(
        tmp_path / "big.iso",
        {"sources/install.wim": b"x", "readme.txt": b"x"},
        label="MY_CUSTOM_BUILD",
        multi_extent=("sources/install.wim",),
    )
    with pytest.raises(BackendError, match="multi-extent"):
        linux_offline.iso_index(iso)
    assert vm.looks_like_windows_iso(iso)


def test_a_linux_iso_with_files_is_still_not_windows(tmp_path):
    iso = build_iso(
        tmp_path / "debian.iso",
        {"live/filesystem.squashfs": b"x", "boot/grub/grub.cfg": b"x",
         "EFI/boot/bootx64.efi": b"x"},
        label="d-live 12.8.0 gn amd64",
    )
    assert not vm.looks_like_windows_iso(iso)


def test_build_command_attaches_the_answers_as_a_read_only_usb_stick(fake_iso, tmp_path):
    image = tmp_path / "answers.img"
    cmd = " ".join(vm.build_command(make_request(fake_iso), answers_image=str(image)))
    assert f"file={image},format=raw,if=none,id=answers,readonly=on" in cmd
    assert "usb-storage,drive=answers,removable=on" in cmd


def test_build_command_has_no_answers_by_default(fake_iso):
    assert "answers" not in " ".join(vm.build_command(make_request(fake_iso)))


def test_a_windows_iso_runs_with_the_answer_file(patched_vm, monkeypatch, fake_iso):
    from install_os_in_usb.core import fatimage

    commands: list[list[str]] = []
    images: list[bytes] = []

    def fake_popen(command, **kwargs):
        commands.append(list(command))
        drive = next((c for c in command if "id=answers" in c), None)
        if drive:
            path = drive.split("file=", 1)[1].split(",format=", 1)[0]
            with open(path, "rb") as handle:
                images.append(handle.read())
        return FakeProcess()

    monkeypatch.setattr(vm, "looks_like_windows_iso", lambda path: True)
    monkeypatch.setattr(subprocess, "Popen", fake_popen)
    messages: list[str] = []
    patched_vm.run(make_request(fake_iso), lambda p, m: messages.append(m))
    assert "usb-storage,drive=answers,removable=on" in " ".join(commands[-1])
    assert len(images) == 1
    assert len(images[0]) == fatimage.TOTAL_SECTORS * fatimage.SECTOR
    assert b"PreventDeviceEncryption" in images[0]
    assert any("BitLocker" in m for m in messages)


def test_detection_by_files_and_attachment_work_together(patched_vm, monkeypatch, tmp_path):
    # Not one of them faked: a Windows image only its file tree gives away
    # really does end up with the answer file attached.
    monkeypatch.setattr(vm, "looks_like_windows_iso", REAL_WINDOWS_DETECTION)
    iso = build_iso(
        tmp_path / "remastered.iso",
        {"bootmgr": b"x", "sources/install.wim": b"x"},
        label="MY_CUSTOM_BUILD",
        multi_extent=("sources/install.wim",),
    )
    commands: list[list[str]] = []
    monkeypatch.setattr(
        subprocess, "Popen", lambda command, **k: commands.append(list(command)) or FakeProcess()
    )
    messages: list[str] = []
    patched_vm.run(make_request(iso), lambda p, m: messages.append(m))
    assert "usb-storage,drive=answers,removable=on" in " ".join(commands[-1])
    assert any("aggiungo un file di risposte" in m for m in messages)
    assert not any("Nessun file di risposte" in m for m in messages)


def test_the_log_says_when_no_answer_file_was_attached(patched_vm, monkeypatch, tmp_path):
    # A Windows image this program does not recognise: its own label, files
    # only in UDF.  It gets no answer file, and the log has to say so and say
    # what that means, because nothing else ever will.
    monkeypatch.setattr(vm, "looks_like_windows_iso", REAL_WINDOWS_DETECTION)
    iso = build_iso(tmp_path / "udf-only.iso", {"README.TXT": b"x"}, label="MY_CUSTOM_BUILD")
    commands: list[list[str]] = []
    monkeypatch.setattr(
        subprocess, "Popen", lambda command, **k: commands.append(list(command)) or FakeProcess()
    )
    messages: list[str] = []
    patched_vm.run(make_request(iso), lambda p, m: messages.append(m))
    assert "answers" not in " ".join(commands[-1])
    said = [m for m in messages if "Nessun file di risposte aggiunto" in m]
    assert len(said) == 1
    assert "BitLocker" in said[0] and "TPM emulato" in said[0]


def test_a_linux_iso_runs_without_the_answer_file(patched_vm, monkeypatch, fake_iso):
    commands: list[list[str]] = []
    monkeypatch.setattr(
        subprocess, "Popen", lambda command, **k: commands.append(list(command)) or FakeProcess()
    )
    patched_vm.run(make_request(fake_iso), lambda p, m: None)
    assert "answers" not in " ".join(commands[-1])


# ----------------------------------------------------------------------
# The removable media path is checked after the VM closes
# ----------------------------------------------------------------------
def test_the_boot_files_are_checked_after_a_successful_run(patched_vm, monkeypatch, fake_iso):
    checked: list[str] = []
    monkeypatch.setattr(
        vm.esp,
        "check_fallback_loader",
        lambda device: checked.append(device)
        or vm.esp.BootCheck("repaired", ("Aggiunto EFI/BOOT/BOOTX64.EFI",)),
    )
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: FakeProcess())
    events: list[tuple[int | None, str]] = []
    patched_vm.run(make_request(fake_iso), lambda p, m: events.append((p, m)))
    assert checked == ["/dev/sdz"]
    assert (None, "Aggiunto EFI/BOOT/BOOTX64.EFI") in events
    percentages = [p for p, _ in events if p is not None]
    assert percentages == sorted(percentages)


@pytest.mark.parametrize("status", ["missing", "no-esp"])
def test_closing_the_window_without_installing_is_not_reported_as_an_installation(
    patched_vm, monkeypatch, fake_iso, status
):
    # Open VM mode, look around, close the window: QEMU exits with 0 exactly
    # as it does after a finished installation.
    monkeypatch.setattr(
        vm.esp, "check_fallback_loader",
        lambda device: vm.esp.BootCheck(status, ("Attenzione: niente da avviare.",)),
    )
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: FakeProcess())
    events: list[tuple[int | None, str]] = []
    assert patched_vm.run(make_request(fake_iso), lambda p, m: events.append((p, m))) == 0
    last = events[-1]
    assert last[0] == 100
    assert "non c'è un sistema avviabile" in last[1]
    assert "pronto" not in last[1]


def test_a_repair_is_reported_as_what_is_on_the_drive_not_as_an_installation(
    patched_vm, monkeypatch, fake_iso
):
    monkeypatch.setattr(
        vm.esp, "check_fallback_loader",
        lambda device: vm.esp.BootCheck("repaired", ("Aggiunto EFI/BOOT/BOOTX64.EFI",)),
    )
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: FakeProcess())
    events: list[tuple[int | None, str]] = []
    patched_vm.run(make_request(fake_iso), lambda p, m: events.append((p, m)))
    before_the_check = next(text for percent, text in events if percent == 95)
    assert "non può sapere se l'installazione è arrivata in fondo" in before_the_check
    assert "se l'installazione è arrivata in fondo" in events[-1][1]
    assert not any("Installazione completata" in text for _, text in events)


def test_an_unchecked_drive_is_not_called_ready():
    assert "non sono stati controllati" in vm.closing_message(vm.esp.BootCheck("failed"))
    assert vm.esp.BootCheck("ok").bootable and vm.esp.BootCheck("repaired").bootable
    assert not vm.esp.BootCheck("missing").bootable


def test_the_boot_files_are_checked_only_after_the_drive_is_given_back(
    patched_vm, monkeypatch, fake_iso
):
    order: list[str] = []
    monkeypatch.setattr(vm.unmount, "restore_disk", lambda device: order.append("restore") or [])
    monkeypatch.setattr(
        vm.esp, "check_fallback_loader",
        lambda device: order.append("check") or vm.esp.BootCheck("ok"),
    )
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: FakeProcess())
    patched_vm.run(make_request(fake_iso), lambda p, m: None)
    assert order == ["restore", "check"]


def test_the_boot_files_are_not_checked_after_a_failure(patched_vm, monkeypatch, fake_iso):
    checked: list[str] = []
    monkeypatch.setattr(
        vm.esp, "check_fallback_loader", lambda d: checked.append(d) or vm.esp.BootCheck("ok")
    )
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: FakeProcess([], returncode=1))
    with pytest.raises(BackendError):
        patched_vm.run(make_request(fake_iso), lambda p, m: None)
    assert checked == []



def test_the_boot_files_are_not_touched_if_the_drive_changed_meanwhile(
    patched_vm, monkeypatch, fake_iso
):
    from install_os_in_usb.backends.base import DiskIdentity
    from install_os_in_usb.core.disks import Disk

    picked = DiskIdentity(model="Chiavetta", size_bytes=32 * 10**9)
    listings = [
        [Disk(device="/dev/sdz", model="Chiavetta", size_gb=32.0, removable=True)],
        [Disk(device="/dev/sdz", model="Altro disco", size_gb=500.0, removable=True)],
    ]
    monkeypatch.setattr(vm.disks, "list_removable_disks", lambda: listings.pop(0))
    checked: list[str] = []
    monkeypatch.setattr(
        vm.esp, "check_fallback_loader", lambda d: checked.append(d) or vm.esp.BootCheck("ok")
    )
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: FakeProcess())
    messages: list[str] = []
    patched_vm.run(make_request(fake_iso, expected_disk=picked), lambda p, m: messages.append(m))
    assert checked == []
    assert any("Controllo dei file di avvio saltato" in m for m in messages)
