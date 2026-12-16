"""Tests for the offline Windows backend (v0.3).

Nothing here runs diskpart, DISM or bcdboot: the pure helpers are tested on
their output, and the orchestration with every wrapper replaced by a recorder.
"""

from __future__ import annotations

import json
import os
import subprocess

import pytest

from install_os_in_usb.backends import windows_offline as wo
from install_os_in_usb.backends.base import (
    BackendError,
    DiskIdentity,
    InstallMode,
    InstallRequest,
    Requirement,
    UserSettings,
)
from install_os_in_usb.core.disks import Disk

DEVICE = r"\\.\PhysicalDrive3"
USER = UserSettings(
    full_name="Mario Rossi",
    username="Mario",
    password="segreta",
    hostname="PC-MARIO",
    locale="it_IT.UTF-8",
    timezone="Europe/Rome",
)
IMAGES = [
    wo.WimImage(1, "Windows 11 Home"),
    wo.WimImage(2, "Windows 11 Home N"),
    wo.WimImage(5, "Windows 11 Pro N"),
    wo.WimImage(6, "Windows 11 Pro"),
    wo.WimImage(7, "Windows 11 Pro Education"),
]


def make_request(iso: str, **kwargs) -> InstallRequest:
    options = {"disk_device": DEVICE, "mode": InstallMode.WINDOWS_OFFLINE, "user": USER}
    options.update(kwargs)
    return InstallRequest(iso_path=iso, **options)


# ----------------------------------------------------------------------
# Partition plan and command lines
# ----------------------------------------------------------------------
def test_diskpart_script_builds_esp_msr_and_windows_on_gpt():
    lines = wo.diskpart_script(3, "S", "W").splitlines()
    assert lines[0] == "select disk 3"
    assert lines.index("clean") < lines.index("convert gpt")
    assert "create partition efi size=300" in lines
    assert 'format quick fs=fat32 label="System"' in lines
    assert "assign letter=S" in lines
    assert "create partition msr size=16" in lines
    assert 'format quick fs=ntfs label="Windows"' in lines
    assert "assign letter=W" in lines
    assert lines[-1] == "exit"


def test_diskpart_script_only_tolerates_errors_where_there_is_nothing_to_undo():
    script = wo.diskpart_script(3, "S", "W")
    noerr = [line for line in script.splitlines() if line.endswith("noerr")]
    assert noerr == ["online disk noerr", "attributes disk clear readonly noerr"]


def test_diskpart_script_selects_the_requested_disk_only():
    script = wo.diskpart_script(7, "R", "T")
    assert script.splitlines()[0] == "select disk 7"
    assert "select disk" not in "\n".join(script.splitlines()[1:])


def test_remove_letters_script_is_best_effort():
    script = wo.remove_letters_script(["S", "W"])
    assert "select volume S noerr" in script
    assert "remove letter=W noerr" in script


def test_pick_letters_prefers_s_and_w():
    assert wo.pick_letters({"C", "D"}) == ["S", "W"]


def test_pick_letters_avoids_letters_in_use():
    letters = wo.pick_letters({"C", "S", "w"})
    assert "S" not in letters
    assert "W" not in letters
    assert len(letters) == 2


def test_pick_letters_fails_when_everything_is_taken():
    with pytest.raises(BackendError, match="lettere"):
        wo.pick_letters({chr(c) for c in range(ord("A"), ord("Z") + 1)})


def test_apply_image_command():
    assert wo.apply_image_command(r"E:\sources\install.wim", 6, "W:\\") == [
        "dism", "/Apply-Image", r"/ImageFile:E:\sources\install.wim", "/Index:6",
        "/ApplyDir:W:\\",
    ]


def test_bcdboot_writes_to_the_drive_and_not_to_this_pc():
    # /s names the partition, so no boot entry is created on this machine;
    # the drive relies on EFI\BOOT\BOOTX64.EFI everywhere.
    command = wo.bcdboot_command(r"W:\Windows", "S", "it-IT")
    assert command[:2] == ["bcdboot", r"W:\Windows"]
    assert command[command.index("/s") + 1] == "S:"
    assert command[command.index("/f") + 1] == "UEFI"
    assert command[command.index("/l") + 1] == "it-IT"


def test_apply_unattend_command_targets_the_applied_image():
    assert wo.apply_unattend_command("W:\\", r"C:\tmp\san.xml") == [
        "dism", "/Image:W:\\", r"/Apply-Unattend:C:\tmp\san.xml",
    ]


# ----------------------------------------------------------------------
# Editions and languages
# ----------------------------------------------------------------------
def test_parse_images_reads_a_list_and_a_single_object():
    many = json.dumps([{"ImageIndex": 1, "ImageName": "Windows 11 Home"},
                       {"ImageIndex": 6, "ImageName": "Windows 11 Pro"}])
    assert [i.index for i in wo.parse_images(many)] == [1, 6]
    one = json.dumps({"ImageIndex": 1, "ImageName": "Windows 11 Pro",
                      "ImageDescription": "Windows 11 Pro"})
    assert wo.parse_images(one) == [wo.WimImage(1, "Windows 11 Pro", "Windows 11 Pro")]


def test_parse_images_rejects_garbage():
    with pytest.raises(BackendError, match="edizioni"):
        wo.parse_images("Get-WindowsImage : accesso negato")


def test_pro_is_the_default_edition():
    assert wo.choose_image(IMAGES).name == "Windows 11 Pro"


def test_without_pro_the_first_edition_is_used():
    assert wo.choose_image(IMAGES[:2]).name == "Windows 11 Home"


def test_a_partial_name_picks_the_closest_edition():
    assert wo.choose_image(IMAGES, "pro").name == "Windows 11 Pro"
    assert wo.choose_image(IMAGES, "Home").name == "Windows 11 Home"
    assert wo.choose_image(IMAGES, "education").name == "Windows 11 Pro Education"


def test_an_exact_name_wins():
    assert wo.choose_image(IMAGES, "windows 11 pro n").name == "Windows 11 Pro N"


def test_an_unknown_edition_lists_the_available_ones():
    with pytest.raises(BackendError) as excinfo:
        wo.choose_image(IMAGES, "Enterprise")
    assert "Windows 11 Home N" in str(excinfo.value)


def test_an_image_without_editions_is_refused():
    with pytest.raises(BackendError, match="nessuna edizione"):
        wo.choose_image([])


@pytest.mark.parametrize(
    ("code", "name"), [(9, "amd64"), (12, "arm64"), (0, "x86"), (5, "arm"), (77, "77")]
)
def test_parse_architecture_names_disms_numbers(code, name):
    output = json.dumps({"Languages": ["it-IT"], "Architecture": code})
    assert wo.parse_architecture(output) == name


def test_parse_architecture_is_empty_when_dism_does_not_say():
    assert wo.parse_architecture(json.dumps({"Languages": ["it-IT"]})) == ""
    assert wo.parse_architecture(json.dumps({"Architecture": None})) == ""
    assert wo.parse_architecture(json.dumps({"Architecture": ""})) == ""
    assert wo.parse_architecture("") == ""
    with pytest.raises(BackendError, match="illeggibili"):
        wo.parse_architecture("Get-WindowsImage : accesso negato")


@pytest.mark.parametrize(
    ("value", "name"),
    [("arm64", "arm64"), ("ARM64", "arm64"), ("x64", "amd64"), ("amd64", "amd64"),
     ("12", "arm64"), ("9", "amd64"), ("x86", "x86"), ("riscv64", "riscv64"), (12.0, "12.0")],
)
def test_an_architecture_that_is_not_the_expected_number_is_still_read(value, name):
    # DISM gives a number.  If one day it gives a word, the guard must not
    # open because the value was unexpected: "arm64" as text is still arm64.
    assert wo.parse_architecture(json.dumps({"Architecture": value})) == name


@pytest.mark.parametrize("value", ["arm64", "12", "riscv64", 12.0])
def test_an_unexpected_architecture_value_cannot_slip_past_the_guard(orchestration, value):
    orchestration["image_details"]["Architecture"] = value
    with pytest.raises(BackendError, match="immagine di Windows è per processori"):
        run_collecting(orchestration)
    assert orchestration["diskpart"] == []


def test_an_image_that_does_not_say_its_architecture_is_let_through_out_loud(orchestration):
    del orchestration["image_details"]["Architecture"]
    code, events = run_collecting(orchestration)
    assert code == 0
    said = [text for _, text in events if "non ha indicato l'architettura" in text]
    assert len(said) == 1 and "x64" in said[0]


def test_a_known_architecture_is_not_commented_on(orchestration):
    _, events = run_collecting(orchestration)
    assert not any("architettura" in text for _, text in events)


def test_cleanup_finishes_when_the_progress_callback_raises(orchestration, monkeypatch):
    # The ISO stays mounted and the work directory stays behind if reporting
    # a problem half way through the cleanup can stop the cleanup.
    backend = orchestration["backend"]
    faked = backend._powershell

    def powershell(script):
        if "Dismount-DiskImage" in script:
            raise BackendError("il file è in uso")
        return faked(script)

    monkeypatch.setattr(backend, "_powershell", powershell)
    removed: list[str] = []
    monkeypatch.setattr(wo.shutil, "rmtree", lambda path, **k: removed.append(path))

    def progress(percent, text):
        if "ISO è rimasta aperta" in text:
            raise RuntimeError("la finestra è stata chiusa")

    with pytest.raises(RuntimeError, match="finestra"):
        backend.run(orchestration["request"], progress)
    assert len(removed) == 1
    assert backend._workdir is None and backend._mounted_iso is None and backend._letters == []


def test_only_the_architecture_the_answer_file_is_written_for_is_accepted():
    wo.require_supported_architecture("amd64")  # must not raise
    wo.require_supported_architecture("")  # DISM did not say: not a reason to refuse
    with pytest.raises(BackendError, match=r"ARM a 64 bit \(arm64\)"):
        wo.require_supported_architecture("arm64")
    with pytest.raises(BackendError, match=r"32 bit \(x86\)"):
        wo.require_supported_architecture("x86")
    with pytest.raises(BackendError, match="di tipo 77"):
        wo.require_supported_architecture("77")


def test_parse_languages_reads_the_default():
    output = json.dumps({"Languages": ["en-US", "it-IT"], "DefaultLanguageIndex": 1})
    assert wo.parse_languages(output) == (["en-US", "it-IT"], "it-IT")
    assert wo.parse_languages(json.dumps({"Languages": ["it-IT"]})) == (["it-IT"], "")


# ----------------------------------------------------------------------
# DISM progress
# ----------------------------------------------------------------------
@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ("[==========================50.0%                          ]", 50),
        ("[===                       7,5%                          ]", 7),
        ("[==========================100.0%==========================]", 100),
        ("Versione: 10.0.26100.1", None),
        ("", None),
    ],
)
def test_dism_percent(line, expected):
    assert wo.dism_percent(line) == expected


def test_apply_progress_spans_the_apply_range():
    assert wo.apply_progress(0) == wo.APPLY_LOW
    assert wo.apply_progress(100) == wo.APPLY_HIGH


# ----------------------------------------------------------------------
# The image on the ISO
# ----------------------------------------------------------------------
def make_iso_root(tmp_path, name: str):
    sources = tmp_path / "sources"
    sources.mkdir(parents=True)
    (sources / name).write_bytes(b"MSWIM")
    return str(tmp_path)


@pytest.mark.parametrize("name", ["install.wim", "install.esd"])
def test_find_image(tmp_path, name):
    root = make_iso_root(tmp_path, name)
    assert wo.find_image(root) == os.path.join(root, "sources", name)


def test_find_image_prefers_wim_over_esd(tmp_path):
    root = make_iso_root(tmp_path, "install.wim")
    (tmp_path / "sources" / "install.esd").write_bytes(b"ESD")
    assert wo.find_image(root).endswith("install.wim")


def test_find_image_refuses_split_images(tmp_path):
    with pytest.raises(BackendError, match=r"install\.swm"):
        wo.find_image(make_iso_root(tmp_path, "install.swm"))


def test_find_image_refuses_a_non_windows_iso(tmp_path):
    with pytest.raises(BackendError, match="macchina virtuale"):
        wo.find_image(str(tmp_path))


def test_account_settings_translate_the_form(fake_iso):
    account = wo.account_settings(make_request(fake_iso), ["en-US", "it-IT"], "en-US")
    assert account.language == "it-IT"
    assert account.ui_language == "it-IT"
    assert account.time_zone == "W. Europe Standard Time"
    assert account.computer_name == "PC-MARIO"


# ----------------------------------------------------------------------
# Validation and requirements
# ----------------------------------------------------------------------
def test_validate_accepts_a_complete_request(fake_iso):
    wo.validate_request(make_request(fake_iso))


def test_validate_refuses_a_linux_device_name(fake_iso):
    with pytest.raises(BackendError, match="non riconosciuto"):
        wo.validate_request(make_request(fake_iso, disk_device="/dev/sdb"))


def test_validate_applies_the_windows_account_rules(fake_iso):
    with pytest.raises(BackendError, match="riservato"):
        wo.validate_request(make_request(fake_iso, user=UserSettings(
            username="Administrator", password="x")))


def test_validate_refuses_a_missing_iso(tmp_path):
    with pytest.raises(BackendError, match="non trovato"):
        wo.validate_request(make_request(str(tmp_path / "no.iso")))


def test_requirements_on_linux_point_to_vm_mode(monkeypatch):
    monkeypatch.setattr(wo.platform, "system", lambda: "Linux")
    windows = next(r for r in wo.check_requirements() if r.name == "Windows")
    assert not windows.found
    assert "macchina virtuale" in windows.detail


def test_requirements_name_the_built_in_tools(monkeypatch):
    monkeypatch.setattr(wo.shutil, "which", lambda tool: f"C:\\Windows\\System32\\{tool}.exe")
    monkeypatch.setattr(wo.platform, "system", lambda: "Windows")
    monkeypatch.setattr(wo.privileges, "is_elevated", lambda: True)
    assert wo.missing_requirements() == []


@pytest.fixture
def unprivileged_windows(monkeypatch):
    """A Windows host where the program runs without administrator rights."""
    monkeypatch.setattr(wo.platform, "system", lambda: "Windows")
    monkeypatch.setattr(wo.privileges, "is_elevated", lambda: False)
    monkeypatch.delattr(wo.privileges.sys, "frozen", raising=False)
    monkeypatch.setattr(wo.privileges.sys, "argv", [r"C:\src\install_os_in_usb\__main__.py"])
    monkeypatch.setattr(wo.shutil, "which", lambda tool: None)


def test_host_problem_sends_the_windows_build_back_to_the_start_menu(
    unprivileged_windows, monkeypatch
):
    # The installed executable asks for elevation itself; should that ever be
    # bypassed, the advice is to start it the way it was installed.
    monkeypatch.setattr(wo.privileges.sys, "frozen", True, raising=False)
    problem = wo.host_problem()
    assert "privilegi di amministratore" in problem
    assert "«Esegui come amministratore»" in problem
    assert "menu Start" in problem


def test_host_problem_from_source_keeps_the_run_as_administrator_advice(unprivileged_windows):
    problem = wo.host_problem()
    assert "menu Start" not in problem
    assert "«Esegui come amministratore»" in problem


def test_host_problem_with_the_pip_command_asks_for_an_administrator_terminal(
    unprivileged_windows, monkeypatch
):
    script = r"C:\Users\Mario Rossi\.venv\Scripts\install-os-in-usb"
    monkeypatch.setattr(wo.privileges.sys, "argv", [script])
    monkeypatch.setattr(wo.shutil, "which", {script: script + ".exe"}.get)
    problem = wo.host_problem()
    assert "PowerShell come amministratore" in problem
    assert problem.splitlines()[-1] == f"& '{script}.exe'"


def test_host_problem_is_empty_with_administrator_rights(unprivileged_windows, monkeypatch):
    monkeypatch.setattr(wo.privileges, "is_elevated", lambda: True)
    assert wo.host_problem() == ""


def test_privilege_requirement_says_how_to_get_administrator_rights(
    unprivileged_windows, monkeypatch
):
    monkeypatch.setattr(wo.privileges.sys, "frozen", True, raising=False)
    requirement = next(
        r for r in wo.check_requirements() if r.name == "Privilegi di amministratore"
    )
    assert not requirement.found
    assert "menu Start" in requirement.detail


# ----------------------------------------------------------------------
# The backend, with every wrapper faked
# ----------------------------------------------------------------------
@pytest.fixture
def orchestration(monkeypatch, tmp_path, fake_iso):
    iso_root = make_iso_root(tmp_path / "iso", "install.wim")
    commands: list[list[str]] = []
    written: dict[str, str] = {}
    diskpart_scripts: list[str] = []
    checked_esp: list[str] = []
    monkeypatch.setattr(wo.platform, "system", lambda: "Windows")
    monkeypatch.setattr(
        wo, "check_requirements", lambda: [Requirement(name="tutto", found=True)]
    )
    monkeypatch.setattr(wo, "used_drive_letters", lambda: {"C", "D"})
    monkeypatch.setattr(wo.disks, "list_removable_disks", lambda: [
        Disk(device=DEVICE, model="SSD USB", size_gb=128.0, removable=True)
    ])
    monkeypatch.setattr(
        wo.esp, "repair_fallback",
        lambda root: checked_esp.append(root) or ["EFI/BOOT/BOOTX64.EFI presente"],
    )
    backend = wo.WindowsOfflineBackend()
    # What Get-WindowsImage -Index answers; 9 is DISM's number for x64.
    image_details = {"Languages": ["it-IT"], "DefaultLanguageIndex": 0, "Architecture": 9}

    def run_command(argv, on_line=None):
        commands.append(list(argv))
        if argv[0] == "diskpart":
            diskpart_scripts.append(written[argv[-1]])
        if argv[:2] == ["dism", "/Apply-Image"] and on_line is not None:
            for percent in (0, 10, 25, 50, 75, 100):
                on_line(None, f"[=====    {percent}.0%    ]")
        return ""

    def powershell(script):
        commands.append(["powershell", script])
        if "Mount-DiskImage" in script:
            return "False|E"
        if "-Index" in script:
            return json.dumps(image_details)
        if "Get-WindowsImage" in script:
            return json.dumps([{"ImageIndex": 1, "ImageName": "Windows 11 Home"},
                               {"ImageIndex": 6, "ImageName": "Windows 11 Pro"}])
        return ""

    monkeypatch.setattr(backend, "_run_command", run_command)
    monkeypatch.setattr(backend, "_powershell", powershell)
    monkeypatch.setattr(backend, "_mount_iso", lambda iso: (
        setattr(backend, "_mounted_iso", iso) or iso_root
    ))
    monkeypatch.setattr(backend, "_write_file", written.__setitem__)
    return {
        "backend": backend,
        "request": make_request(fake_iso),
        "commands": commands,
        "written": written,
        "diskpart": diskpart_scripts,
        "esp": checked_esp,
        "iso_root": iso_root,
        "image_details": image_details,
    }


def run_collecting(orchestration, request=None):
    events: list[tuple[int | None, str]] = []
    code = orchestration["backend"].run(
        request or orchestration["request"], lambda p, m: events.append((p, m))
    )
    return code, events


def test_run_does_the_steps_in_order(orchestration):
    code, _ = run_collecting(orchestration)
    assert code == 0
    tools = [c[0] if c[0] != "dism" else c[1] for c in orchestration["commands"]
             if c[0] != "powershell"]
    assert tools == ["diskpart", "/Apply-Image", "/Image:W:\\", "bcdboot", "diskpart"]


@pytest.mark.parametrize(
    ("code", "said"), [(12, "ARM a 64 bit (arm64)"), (0, "32 bit (x86)")]
)
def test_an_image_for_another_architecture_is_refused_before_the_drive_is_touched(
    orchestration, code, said
):
    # Windows would ignore the whole answer file on such an image, silently:
    # no local account, and no SAN policy keeping the host's disks offline.
    orchestration["image_details"]["Architecture"] = code
    with pytest.raises(BackendError) as refused:
        run_collecting(orchestration)
    assert said in str(refused.value)
    assert not any(c[0] in ("diskpart", "dism", "bcdboot") for c in orchestration["commands"])
    assert orchestration["diskpart"] == []
    assert orchestration["written"] == {}


def test_the_architecture_is_asked_for_in_the_call_that_has_it(orchestration):
    run_collecting(orchestration)
    scripts = [c[1] for c in orchestration["commands"] if c[0] == "powershell"]
    details = next(script for script in scripts if "-Index" in script)
    assert "Architecture" in details


def test_run_partitions_the_selected_disk(orchestration):
    run_collecting(orchestration)
    first = orchestration["diskpart"][0]
    assert first.startswith("select disk 3\n")
    assert "clean" in first


def test_run_applies_the_pro_edition_by_default(orchestration):
    _, events = run_collecting(orchestration)
    apply = next(c for c in orchestration["commands"] if c[:2] == ["dism", "/Apply-Image"])
    assert "/Index:6" in apply
    assert apply[2] == "/ImageFile:" + os.path.join(orchestration["iso_root"], "sources",
                                                    "install.wim")
    assert any("Windows 11 Pro (indice 6)" in text for _, text in events)


def test_run_honours_the_chosen_edition(orchestration, fake_iso):
    run_collecting(orchestration, make_request(fake_iso, windows_edition="home"))
    apply = next(c for c in orchestration["commands"] if c[:2] == ["dism", "/Apply-Image"])
    assert "/Index:1" in apply


def test_run_writes_the_answer_file_into_panther(orchestration):
    run_collecting(orchestration)
    path = os.path.join("W:\\", "Windows", "Panther", "unattend.xml")
    xml = orchestration["written"][path]
    assert "<Name>Mario</Name>" in xml
    assert "W. Europe Standard Time" in xml
    assert "segreta" not in xml


def test_run_applies_the_san_policy_before_the_first_boot(orchestration):
    run_collecting(orchestration)
    unattend_cmd = next(c for c in orchestration["commands"] if c[:2] == ["dism", "/Image:W:\\"])
    answer = unattend_cmd[2].split(":", 1)[1]
    assert "<SanPolicy>4</SanPolicy>" in orchestration["written"][answer]


def test_run_writes_boot_files_to_the_drive_and_checks_them(orchestration):
    _, events = run_collecting(orchestration)
    bcdboot = next(c for c in orchestration["commands"] if c[0] == "bcdboot")
    assert bcdboot[1] == os.path.join("W:\\", "Windows")
    assert "/s" in bcdboot
    assert orchestration["esp"] == ["S:\\"]
    assert (None, "EFI/BOOT/BOOTX64.EFI presente") in events


def test_run_reports_monotonic_progress_with_messages(orchestration):
    _, events = run_collecting(orchestration)
    percentages = [p for p, _ in events if p is not None]
    assert percentages == sorted(percentages)
    assert percentages[-1] == 100
    assert all(text for _, text in events)
    assert any(text == "Copia di Windows sul disco: 50%" for _, text in events)


def test_run_gives_back_the_letters_and_closes_the_iso(orchestration):
    run_collecting(orchestration)
    assert "remove letter=S noerr" in orchestration["diskpart"][-1]
    assert "remove letter=W noerr" in orchestration["diskpart"][-1]
    assert any("Dismount-DiskImage" in c[1] for c in orchestration["commands"]
               if c[0] == "powershell")


def test_run_refuses_a_drive_that_changed(orchestration, fake_iso, monkeypatch):
    monkeypatch.setattr(orchestration["backend"], "_run_command", lambda *a, **k: (
        pytest.fail("nothing may run against a swapped drive")
    ))
    request = make_request(
        fake_iso, expected_disk=DiskIdentity(model="Chiavetta", size_bytes=16 * 10**9)
    )
    with pytest.raises(BackendError, match="non è più il disco che hai scelto"):
        run_collecting(orchestration, request)


def test_run_cleans_up_after_a_failure(orchestration, monkeypatch):
    backend = orchestration["backend"]
    original = backend._run_command

    def failing(argv, on_line=None):
        if argv[0] == "bcdboot":
            raise BackendError("bcdboot rotto")
        return original(argv, on_line)

    monkeypatch.setattr(backend, "_run_command", failing)
    with pytest.raises(BackendError, match="bcdboot rotto"):
        run_collecting(orchestration)
    assert "remove letter=S noerr" in orchestration["diskpart"][-1]
    assert backend._workdir is None


def test_run_stops_cleanly_when_cancelled_during_the_copy(orchestration, monkeypatch):
    backend = orchestration["backend"]
    original = backend._run_command

    def cancelling(argv, on_line=None):
        original(argv, on_line)
        if argv[:2] == ["dism", "/Apply-Image"]:
            backend.cancel()
            raise wo._Cancelled

    monkeypatch.setattr(backend, "_run_command", cancelling)
    code, events = run_collecting(orchestration)
    assert code == 0
    assert backend.cancelled
    assert (100, "Installazione annullata.") in events
    assert not any(c[0] == "bcdboot" for c in orchestration["commands"])
    # The tidy-up still ran after the cancel.
    assert "remove letter=S noerr" in orchestration["diskpart"][-1]


def test_run_refuses_to_start_on_linux(orchestration, monkeypatch):
    monkeypatch.setattr(wo.platform, "system", lambda: "Linux")
    with pytest.raises(BackendError, match="macchina virtuale"):
        run_collecting(orchestration)
    assert orchestration["diskpart"] == []


# ----------------------------------------------------------------------
# The real wrappers, with subprocess faked
# ----------------------------------------------------------------------
@pytest.fixture
def quiet_platform(monkeypatch):
    """Keep platform from spawning ``ver`` through the faked Popen."""
    monkeypatch.setattr(wo, "_console_encoding", lambda: "utf-8")


class FakeProcess:
    def __init__(self, lines=(), returncode=0):
        self.stdout = iter(lines)
        self.returncode = returncode
        self.terminated = False

    def poll(self):
        return None if not self.terminated else self.returncode

    def wait(self, timeout=None):
        return self.returncode

    def terminate(self):
        self.terminated = True

    def kill(self):
        pass


def test_run_command_passes_lines_on_and_returns_the_output(monkeypatch, quiet_platform):
    backend = wo.WindowsOfflineBackend()
    monkeypatch.setattr(
        wo.subprocess, "Popen", lambda *a, **k: FakeProcess(["uno\n", "\n", "due\n"])
    )
    seen: list[str] = []
    assert backend._run_command(["dism"], lambda p, m: seen.append(m)) == "uno\n\ndue"
    assert seen == ["uno", "due"]


def test_run_command_reports_the_output_of_a_failure(monkeypatch, quiet_platform):
    backend = wo.WindowsOfflineBackend()
    monkeypatch.setattr(
        wo.subprocess, "Popen",
        lambda *a, **k: FakeProcess(["Errore: 87\n", "Parametro non corretto.\n"], 87),
    )
    with pytest.raises(BackendError, match="Parametro non corretto"):
        backend._run_command(["dism", "/Apply-Image"])


def test_run_command_wraps_a_missing_tool(monkeypatch, quiet_platform):
    backend = wo.WindowsOfflineBackend()

    def missing(*args, **kwargs):
        raise FileNotFoundError("dism")

    monkeypatch.setattr(wo.subprocess, "Popen", missing)
    with pytest.raises(BackendError, match="Impossibile eseguire dism"):
        backend._run_command(["dism"])


def test_cancel_terminates_the_running_tool():
    backend = wo.WindowsOfflineBackend()
    process = FakeProcess()
    backend._process = process
    backend.cancel()
    assert process.terminated
    assert backend.cancelled


@pytest.mark.parametrize(
    ("output", "letter", "ours"), [("False|E", "E:\\", True), ("True|F", "F:\\", False)]
)
def test_mount_iso_remembers_whether_to_close_it(monkeypatch, output, letter, ours):
    backend = wo.WindowsOfflineBackend()
    monkeypatch.setattr(backend, "_powershell", lambda script: output)
    assert backend._mount_iso("C:\\iso\\win11.iso") == letter
    assert (backend._mounted_iso is not None) is ours


def test_mount_iso_without_a_letter_is_an_error(monkeypatch):
    backend = wo.WindowsOfflineBackend()
    monkeypatch.setattr(backend, "_powershell", lambda script: "False|")
    with pytest.raises(BackendError, match="lettera"):
        backend._mount_iso("C:\\iso\\win11.iso")


def test_mount_iso_quotes_the_path_for_powershell(monkeypatch):
    backend = wo.WindowsOfflineBackend()
    scripts: list[str] = []
    monkeypatch.setattr(backend, "_powershell", lambda s: scripts.append(s) or "False|E")
    backend._mount_iso("C:\\iso\\l'ultima.iso")
    assert "'C:\\iso\\l''ultima.iso'" in scripts[0]


def test_console_encoding_is_the_oem_code_page_on_windows(monkeypatch):
    monkeypatch.setattr(wo.platform, "system", lambda: "Windows")
    assert wo._console_encoding() == "oem"
    monkeypatch.setattr(wo.platform, "system", lambda: "Linux")
    assert wo._console_encoding() == "utf-8"


def test_used_drive_letters_is_empty_off_windows(monkeypatch):
    monkeypatch.setattr(wo.platform, "system", lambda: "Linux")
    assert wo.used_drive_letters() == set()


def test_subprocess_module_is_the_real_one():
    # The fixture replaces the wrappers, never subprocess itself.
    assert wo.subprocess is subprocess


def test_powershell_stops_at_the_first_error(monkeypatch):
    backend = wo.WindowsOfflineBackend()
    seen: list[list[str]] = []
    monkeypatch.setattr(backend, "_run_command", lambda argv, on_line=None: seen.append(argv) or "")
    backend._powershell("Get-DiskImage -ImagePath 'x'")
    assert seen[0][-1].startswith("$ErrorActionPreference = 'Stop'; ")



# ----------------------------------------------------------------------
# Review fixes
# ----------------------------------------------------------------------
def test_an_iso_mounted_without_a_letter_is_still_closed(monkeypatch):
    backend = wo.WindowsOfflineBackend()
    monkeypatch.setattr(backend, "_powershell", lambda script: "False|")
    with pytest.raises(BackendError, match="lettera"):
        backend._mount_iso("C:\\iso\\win11.iso")
    assert backend._mounted_iso is not None


def test_the_iso_path_is_normalised_for_windows(monkeypatch):
    backend = wo.WindowsOfflineBackend()
    scripts: list[str] = []
    monkeypatch.setattr(backend, "_powershell", lambda s: scripts.append(s) or "False|E")
    backend._mount_iso("C:/iso/win11.iso")
    assert backend._mounted_iso == os.path.normpath("C:/iso/win11.iso")


def test_letters_are_not_taken_back_when_diskpart_failed(orchestration, monkeypatch):
    backend = orchestration["backend"]
    original = backend._run_command

    def failing_diskpart(argv, on_line=None):
        if argv[0] == "diskpart" and "clean" in orchestration["written"][argv[-1]]:
            orchestration["commands"].append(list(argv))
            raise BackendError("diskpart: il disco è in uso")
        return original(argv, on_line)

    monkeypatch.setattr(backend, "_run_command", failing_diskpart)
    with pytest.raises(BackendError, match="in uso"):
        run_collecting(orchestration)
    assert orchestration["diskpart"] == []  # no removal script was ever run


def test_the_volumes_are_flushed_before_completion(orchestration):
    run_collecting(orchestration)
    scripts = [c[1] for c in orchestration["commands"] if c[0] == "powershell"]
    assert any("Write-VolumeCache -DriveLetter S,W" in s for s in scripts)


def test_a_failed_flush_tells_the_user_to_eject_safely(orchestration, monkeypatch):
    backend = orchestration["backend"]
    original = backend._powershell

    def powershell(script):
        if "Write-VolumeCache" in script:
            raise BackendError("accesso negato")
        return original(script)

    monkeypatch.setattr(backend, "_powershell", powershell)
    code, events = run_collecting(orchestration)
    assert code == 0
    assert any("Rimozione sicura" in text for _, text in events)


def test_the_images_own_bcdboot_is_preferred(tmp_path):
    windows = tmp_path / "Windows"
    assert wo.image_bcdboot(str(windows)) == "bcdboot"
    (windows / "System32").mkdir(parents=True)
    (windows / "System32" / "bcdboot.exe").write_bytes(b"MZ")
    assert wo.image_bcdboot(str(windows)) == str(windows / "System32" / "bcdboot.exe")


def test_cancel_during_cleanup_does_not_interrupt_it(orchestration, monkeypatch):
    backend = orchestration["backend"]
    original = backend._powershell

    def powershell(script):
        if "Dismount-DiskImage" in script:
            backend.cancel()  # the user clicks Cancel while we tidy up
            backend._check_cancelled()  # must not raise during cleanup
        return original(script)

    monkeypatch.setattr(backend, "_powershell", powershell)
    code, _ = run_collecting(orchestration)
    assert code == 0
    assert backend._workdir is None
    assert any("Dismount-DiskImage" in c[1] for c in orchestration["commands"]
               if c[0] == "powershell")


def test_letters_still_assigned_after_cleanup_are_reported(orchestration, monkeypatch):
    real_exists = os.path.exists
    monkeypatch.setattr(
        wo.os.path, "exists", lambda p: p == "S:\\" or (p != "W:\\" and real_exists(p))
    )
    _, events = run_collecting(orchestration)
    assert any("restano assegnate le lettere S:" in text for _, text in events)
