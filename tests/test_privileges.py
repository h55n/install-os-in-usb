"""Tests for privilege elevation."""

from __future__ import annotations

import json
import shlex
import subprocess
import sys

import pytest

from install_os_in_usb.core import i18n, privileges


@pytest.fixture
def unprivileged(monkeypatch):
    monkeypatch.setattr(privileges, "is_elevated", lambda: False)


def test_elevate_command_rejects_an_empty_command():
    with pytest.raises(ValueError):
        privileges.elevate_command([])


def test_elevate_command_is_a_no_op_when_already_root(monkeypatch):
    monkeypatch.setattr(privileges, "is_elevated", lambda: True)
    assert privileges.elevate_command(["qemu", "-m", "2048"]) == ["qemu", "-m", "2048"]


def test_elevate_command_does_not_mutate_the_input(monkeypatch):
    monkeypatch.setattr(privileges, "is_elevated", lambda: True)
    command = ["qemu"]
    privileges.elevate_command(command).append("extra")
    assert command == ["qemu"]


def test_pkexec_reinjects_the_display_variables(unprivileged, monkeypatch):
    monkeypatch.setattr(privileges, "elevation_tool", lambda: "pkexec")
    env = {"DISPLAY": ":0", "XAUTHORITY": "/tmp/xauth", "IRRELEVANT": "x"}
    result = privileges.elevate_command(["qemu"], env=env)
    assert result[:2] == ["pkexec", "env"]
    assert "DISPLAY=:0" in result
    assert "XAUTHORITY=/tmp/xauth" in result
    assert "IRRELEVANT=x" not in result
    assert result[-1] == "qemu"


def test_pkexec_without_a_display_skips_the_env_wrapper(unprivileged, monkeypatch):
    monkeypatch.setattr(privileges, "elevation_tool", lambda: "pkexec")
    assert privileges.elevate_command(["qemu"], env={}) == ["pkexec", "qemu"]


def test_wayland_sessions_keep_their_socket(unprivileged, monkeypatch):
    monkeypatch.setattr(privileges, "elevation_tool", lambda: "pkexec")
    env = {"WAYLAND_DISPLAY": "wayland-0", "XDG_RUNTIME_DIR": "/run/user/1000"}
    result = privileges.elevate_command(["qemu"], env=env)
    assert "WAYLAND_DISPLAY=wayland-0" in result
    assert "XDG_RUNTIME_DIR=/run/user/1000" in result


def test_sudo_keeps_the_environment(unprivileged, monkeypatch):
    monkeypatch.setattr(privileges, "elevation_tool", lambda: "sudo")
    assert privileges.elevate_command(["qemu"]) == ["sudo", "-E", "qemu"]


def test_windows_asks_for_elevation_through_uac(unprivileged, monkeypatch):
    monkeypatch.setattr(privileges, "elevation_tool", lambda: "uac")
    result = privileges.elevate_command([r"C:\qemu\qemu-system-x86_64.exe", "-m", "4096"])
    assert result[:3] == ["powershell", "-NoProfile", "-Command"]
    script = result[3]
    assert r"Start-Process -FilePath 'C:\qemu\qemu-system-x86_64.exe'" in script
    assert "-Verb RunAs" in script
    # Without -Wait the caller would think the installation finished instantly.
    assert "-Wait" in script
    assert "-ArgumentList @('-m','4096')" in script


def test_windows_elevation_without_arguments_omits_the_argument_list(unprivileged, monkeypatch):
    monkeypatch.setattr(privileges, "elevation_tool", lambda: "uac")
    assert "-ArgumentList" not in privileges.elevate_command(["qemu.exe"])[3]


def test_windows_elevation_escapes_quotes_in_paths(unprivileged, monkeypatch):
    # A path such as D:\Franco's ISOs\win.iso must not break out of the literal.
    monkeypatch.setattr(privileges, "elevation_tool", lambda: "uac")
    script = privileges.elevate_command(["qemu.exe", "-cdrom", "D:\\Franco's\\win.iso"])[3]
    assert "'D:\\Franco''s\\win.iso'" in script


# What QEMU is really started with on Windows, and the ways an argument can
# go wrong on its way through PowerShell into another program's command line.
AWKWARD_ARGUMENTS = [
    "-drive",
    r"file=C:\Users\Mario Rossi\Downloads\Win11.iso,format=raw,if=none,id=installiso,media=cdrom",
    r"C:\Program Files\qemu\share\edk2-x86_64-code.fd",
    "D:\\Franco's ISOs\\win.iso",
    'una "citazione" dentro',
    "C:\\cartella con spazi\\",  # a backslash right before the closing quote
    r"\\server\share\con spazi\x.iso",
    "tab\tdentro",
    "",
    "senza-spazi",
    "già fatto",
    "%PATH% $env:PATH `n $(Get-Date)",
]


@pytest.mark.parametrize("argument", AWKWARD_ARGUMENTS)
def test_windows_argument_follows_the_rules_programs_parse_by(argument):
    # The rules of the Microsoft C runtime, which Python's own
    # subprocess.list2cmdline implements for the same purpose.
    assert privileges.windows_argument(argument) == subprocess.list2cmdline([argument])


def test_windows_elevation_quotes_each_argument_for_the_child(unprivileged, monkeypatch):
    monkeypatch.setattr(privileges, "elevation_tool", lambda: "uac")
    iso = r"file=C:\Users\Mario Rossi\Downloads\Win11.iso,format=raw"
    script = privileges.elevate_command(["qemu.exe", "-drive", iso])[3]
    # A PowerShell literal holding the argument already quoted for QEMU.
    assert f"""-ArgumentList @('-drive','"{iso}"')""" in script


@pytest.mark.skipif(sys.platform != "win32", reason="Start-Process is Windows PowerShell")
def test_every_argument_reaches_the_started_program_as_one_argument(
    unprivileged, monkeypatch, tmp_path
):
    # Issue #40.  Start-Process joins -ArgumentList with spaces and quotes
    # nothing, so an ISO under C:\Users\Mario Rossi\ reached QEMU as two
    # arguments.  This runs the real PowerShell and a real child and reads
    # back what the child received.  Only "-Verb RunAs" is left out, so that
    # no UAC prompt appears: Start-Process builds the child's command line
    # from -ArgumentList in the same way with or without it.
    monkeypatch.setattr(privileges, "elevation_tool", lambda: "uac")
    folder = tmp_path / "cartella con spazi"
    folder.mkdir()
    received = folder / "argv.json"
    child = folder / "child.py"
    child.write_text(
        "import json, sys\n"
        "with open(sys.argv[1], 'w', encoding='utf-8') as out:\n"
        "    json.dump(sys.argv[2:], out)\n",
        encoding="utf-8",
    )
    command = privileges.elevate_command(
        [sys.executable, str(child), str(received), *AWKWARD_ARGUMENTS]
    )
    assert " -Verb RunAs" in command[3]
    command[3] = command[3].replace(" -Verb RunAs", " -WindowStyle Hidden")
    subprocess.run(
        command, check=True, timeout=120, creationflags=subprocess.CREATE_NO_WINDOW
    )
    assert json.loads(received.read_text(encoding="utf-8")) == AWKWARD_ARGUMENTS


def test_no_helper_runs_the_command_unchanged(unprivileged, monkeypatch):
    monkeypatch.setattr(privileges, "elevation_tool", lambda: None)
    assert privileges.elevate_command(["qemu"]) == ["qemu"]


def test_privilege_hint_is_empty_when_already_elevated(monkeypatch):
    monkeypatch.setattr(privileges, "is_elevated", lambda: True)
    assert privileges.privilege_hint() == ""


def test_privilege_hint_explains_a_missing_helper(unprivileged, monkeypatch):
    fake_platform = type("P", (), {"system": staticmethod(lambda: "Linux")})
    monkeypatch.setattr(privileges, "platform", fake_platform)
    monkeypatch.setattr(privileges, "elevation_tool", lambda: None)
    assert "pkexec" in privileges.privilege_hint()


def test_elevation_tool_returns_a_known_value():
    assert privileges.elevation_tool() in {"pkexec", "sudo", "uac", None}


# ----------------------------------------------------------------------
# How the program was started, and how to restart it elevated
# ----------------------------------------------------------------------
APPIMAGE = "/home/mario/Scaricati/install-os-in-usb-0.4.0-x86_64.AppImage"
APPDIR = "/tmp/.mount_instaAbC123"
BUNDLED_PYTHON = f"{APPDIR}/usr/python/bin/python3.12"
DEB_COMMAND = "/usr/bin/install-os-in-usb"
VENV_COMMAND = "/home/mario/.venv/bin/install-os-in-usb"
SUDO = {"sudo": "/usr/bin/sudo"}
PKEXEC = {"pkexec": "/usr/bin/pkexec"}
GENERIC_LINUX = "Avvia il programma come root (per esempio con sudo)."


@pytest.fixture
def host(monkeypatch):
    """Pretend to be a given system, with given tools on the PATH.

    Returns a function ``host(system, tools=...)``; ``tools`` maps a program
    name to the path ``shutil.which`` reports for it.  The process starts out
    as ``python -m`` from a source checkout, outside any AppImage, so each
    test sets only what it is about.
    """
    for name in ("APPIMAGE", "APPDIR", *privileges.GUI_ENV_VARS):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.delattr(privileges.sys, "frozen", raising=False)
    monkeypatch.setattr(privileges.sys, "argv", ["/home/mario/src/install_os_in_usb/__main__.py"])
    monkeypatch.setattr(privileges.sys, "executable", "/usr/bin/python3")

    def configure(system: str, tools: dict[str, str] | None = None) -> None:
        fake_platform = type("P", (), {"system": staticmethod(lambda: system)})
        monkeypatch.setattr(privileges, "platform", fake_platform)
        found = tools or {}
        monkeypatch.setattr(privileges.shutil, "which", found.get)

    return configure


@pytest.fixture
def inside_appimage(monkeypatch):
    """What the AppImage runtime and its AppRun set up for the program."""
    monkeypatch.setenv("APPIMAGE", APPIMAGE)
    monkeypatch.setenv("APPDIR", APPDIR)
    monkeypatch.setattr(privileges.sys, "executable", BUNDLED_PYTHON)


def started_as(monkeypatch, argv0: str) -> None:
    monkeypatch.setattr(privileges.sys, "argv", [argv0])


def test_an_appimage_is_recognised_by_its_runtime(host, inside_appimage, monkeypatch):
    host("Linux")
    assert privileges.launch_method() == privileges.Launch(
        privileges.LaunchKind.APPIMAGE, APPIMAGE
    )


def test_an_appimage_variable_inherited_from_another_appimage_is_ignored(host, monkeypatch):
    # A shell in an AppImage terminal or editor carries that AppImage's
    # variables; the system Python running this program is not inside it.
    host("Linux")
    monkeypatch.setenv("APPIMAGE", "/home/mario/Apps/editor.AppImage")
    monkeypatch.setenv("APPDIR", "/tmp/.mount_editorXyZ")
    assert privileges.launch_method().kind is privileges.LaunchKind.OTHER


def test_an_appimage_variable_without_appdir_is_ignored(host, monkeypatch):
    host("Linux")
    monkeypatch.setenv("APPIMAGE", APPIMAGE)
    monkeypatch.setattr(privileges.sys, "executable", BUNDLED_PYTHON)
    assert privileges.launch_method().kind is privileges.LaunchKind.OTHER


def test_a_frozen_linux_build_inside_an_appimage_is_still_the_appimage(
    host, inside_appimage, monkeypatch
):
    host("Linux")
    monkeypatch.setattr(privileges.sys, "frozen", True, raising=False)
    monkeypatch.setattr(privileges.sys, "executable", f"{APPDIR}/usr/bin/install-os-in-usb")
    assert privileges.launch_method().kind is privileges.LaunchKind.APPIMAGE


def test_appimage_variables_are_ignored_on_windows(host, inside_appimage):
    host("Windows")
    assert privileges.launch_method().kind is privileges.LaunchKind.OTHER


def test_a_frozen_windows_build_is_recognised(host, monkeypatch):
    host("Windows")
    monkeypatch.setattr(privileges.sys, "frozen", True, raising=False)
    started_as(monkeypatch, r"C:\Program Files\Install OS in USB\install-os-in-usb.exe")
    assert privileges.launch_method().kind is privileges.LaunchKind.WINDOWS_BUILD


def test_the_deb_command_is_recognised(host, monkeypatch):
    host("Linux")
    started_as(monkeypatch, DEB_COMMAND)
    assert privileges.launch_method() == privileges.Launch(
        privileges.LaunchKind.COMMAND, DEB_COMMAND
    )


def test_a_relative_command_is_made_absolute(host, monkeypatch):
    host("Linux")
    started_as(monkeypatch, "./bin/install-os-in-usb")
    monkeypatch.setattr(privileges, "_START_DIRECTORY", "/home/mario/.venv")
    assert privileges.launch_method().path == VENV_COMMAND


def test_a_relative_command_means_where_the_program_started_not_where_it_is_now(
    host, monkeypatch
):
    host("Linux")
    started_as(monkeypatch, "./bin/install-os-in-usb")
    monkeypatch.setattr(privileges, "_START_DIRECTORY", "/home/mario/.venv")
    # Something changed directory since: the command did not move with it.
    monkeypatch.setattr(privileges.os, "getcwd", lambda: "/tmp/altrove")
    assert privileges.launch_method().path == VENV_COMMAND


def test_a_relative_command_is_not_guessed_when_the_start_directory_is_unknown(
    host, monkeypatch
):
    host("Linux")
    started_as(monkeypatch, "./bin/install-os-in-usb")
    monkeypatch.setattr(privileges, "_START_DIRECTORY", "")
    assert privileges.launch_method().kind is privileges.LaunchKind.OTHER


def test_a_bare_command_name_is_looked_up(host, monkeypatch):
    host("Linux", {"install-os-in-usb": VENV_COMMAND})
    started_as(monkeypatch, "install-os-in-usb")
    assert privileges.launch_method().path == VENV_COMMAND


def test_a_command_merely_on_the_path_does_not_count(host):
    # python -m from a checkout with the .deb installed: /usr/bin's copy is a
    # different, maybe older, program, so it must not be suggested.
    host("Linux", {"install-os-in-usb": DEB_COMMAND})
    assert privileges.launch_method().kind is privileges.LaunchKind.OTHER


def test_windows_pip_command_is_named_with_its_full_path(host, monkeypatch):
    # pip's launcher drops .exe from argv[0]; which() finds the real file.
    script = r"C:\Users\Mario Rossi\.venv\Scripts\install-os-in-usb"
    host("Windows", {script: script + ".EXE"})
    started_as(monkeypatch, script)
    assert privileges.launch_method() == privileges.Launch(
        privileges.LaunchKind.COMMAND, script + ".EXE"
    )


def test_windows_pip_command_gets_its_exe_back_when_which_finds_nothing(host, monkeypatch):
    # Python 3.11's which() ignores PATHEXT for a path with a directory part.
    script = r"C:\Users\Mario Rossi\.venv\Scripts\install-os-in-usb"
    host("Windows")
    started_as(monkeypatch, script)
    real_isfile = privileges.os.path.isfile
    monkeypatch.setattr(
        privileges.os.path, "isfile", lambda path: path == script + ".exe" or real_isfile(path)
    )
    assert privileges.launch_method() == privileges.Launch(
        privileges.LaunchKind.COMMAND, script + ".exe"
    )


def test_windows_pip_command_keeps_its_path_when_no_exe_is_found(host, monkeypatch):
    script = r"C:\Users\Mario Rossi\.venv\Scripts\install-os-in-usb"
    host("Windows")
    started_as(monkeypatch, script)
    assert privileges.launch_method() == privileges.Launch(privileges.LaunchKind.COMMAND, script)


def test_a_relative_windows_command_is_made_absolute(host, monkeypatch):
    # An administrator PowerShell opens in C:\Windows\System32, where
    # .venv\Scripts\install-os-in-usb.exe names nothing.
    relative = r".venv\Scripts\install-os-in-usb"
    host("Windows", {relative: relative + ".EXE"})
    started_as(monkeypatch, relative)
    monkeypatch.setattr(privileges, "_START_DIRECTORY", r"C:\Users\Mario Rossi\progetto")
    absolute = r"C:\Users\Mario Rossi\progetto\.venv\Scripts\install-os-in-usb.EXE"
    assert privileges.launch_method() == privileges.Launch(
        privileges.LaunchKind.COMMAND, absolute
    )
    assert privileges.run_as_admin_hint().splitlines()[-1] == f"& '{absolute}'"


def test_a_relative_windows_command_gets_its_exe_back_too(host, monkeypatch):
    # Python 3.11: which() finds nothing for a path with a directory part.
    relative = r".venv\Scripts\install-os-in-usb"
    host("Windows")
    started_as(monkeypatch, relative)
    monkeypatch.setattr(privileges, "_START_DIRECTORY", r"C:\progetto")
    absolute = r"C:\progetto\.venv\Scripts\install-os-in-usb"
    real_isfile = privileges.os.path.isfile
    monkeypatch.setattr(
        privileges.os.path, "isfile", lambda path: path == absolute + ".exe" or real_isfile(path)
    )
    assert privileges.launch_method().path == absolute + ".exe"


def test_windows_python_dash_m_is_other_even_with_the_command_installed(host):
    host("Windows", {"install-os-in-usb": r"C:\Python\Scripts\install-os-in-usb.exe"})
    assert privileges.launch_method().kind is privileges.LaunchKind.OTHER


def test_appimage_hint_names_the_real_file_through_sudo(host, inside_appimage):
    host("Linux", SUDO)
    hint = privileges.run_as_admin_hint()
    assert "AppImage come root" in hint
    # The command stands alone on its last line, with nothing glued to it.
    assert hint.splitlines()[-1] == f"sudo -E {APPIMAGE}"


@pytest.mark.parametrize(
    ("name", "typed"),
    [
        ("Install OS in USB.AppImage", "'Install OS in USB.AppImage'"),
        ("usb; rm -rf ~.AppImage", "'usb; rm -rf ~.AppImage'"),
        ("usb$(reboot).AppImage", "'usb$(reboot).AppImage'"),
        ("install-os-in-usb.AppImage", "install-os-in-usb.AppImage"),
    ],
)
def test_an_appimage_in_usr_bin_is_quoted_by_name(host, name, typed):
    # In /usr/bin the file is named without its directory, and an AppImage is
    # called whatever its file is called.  The line is there to be pasted.
    host("Linux", {**SUDO, **PKEXEC})
    launch = privileges.Launch(privileges.LaunchKind.APPIMAGE, f"/usr/bin/{name}")
    commands = privileges.restart_commands(launch, env={})
    assert commands[0] == f"sudo -E {typed}"
    assert commands[1] == f"pkexec {typed}"
    assert shlex.split(commands[0]) == ["sudo", "-E", name]


def test_appimage_hint_quotes_a_path_with_spaces(host, inside_appimage, monkeypatch):
    host("Linux", SUDO)
    monkeypatch.setenv("APPIMAGE", "/home/mario/I miei file/install-os-in-usb.AppImage")
    hint = privileges.run_as_admin_hint()
    assert hint.splitlines()[-1] == "sudo -E '/home/mario/I miei file/install-os-in-usb.AppImage'"


def test_a_command_in_usr_bin_is_named_bare(host, monkeypatch):
    host("Linux", SUDO)
    started_as(monkeypatch, DEB_COMMAND)
    assert privileges.run_as_admin_hint().splitlines()[-1] == "sudo -E install-os-in-usb"


def test_a_command_outside_the_root_path_is_named_in_full(host, monkeypatch):
    # sudo resets PATH, so a virtual environment's command needs its path.
    host("Linux", SUDO)
    started_as(monkeypatch, VENV_COMMAND)
    assert privileges.run_as_admin_hint().splitlines()[-1] == f"sudo -E {VENV_COMMAND}"


def test_pkexec_alternative_carries_the_display_variables(host, monkeypatch):
    host("Linux", {**SUDO, **PKEXEC})
    started_as(monkeypatch, DEB_COMMAND)
    monkeypatch.setenv("DISPLAY", ":0")
    monkeypatch.setenv("XAUTHORITY", "/run/user/1000/gdm/Xauthority")
    commands = privileges.restart_commands()
    assert commands == [
        "sudo -E install-os-in-usb",
        "pkexec env DISPLAY=:0 XAUTHORITY=/run/user/1000/gdm/Xauthority install-os-in-usb",
    ]
    hint = privileges.run_as_admin_hint()
    assert "oppure" in hint
    assert hint.splitlines()[-1] == commands[1]


def test_pkexec_is_offered_for_the_appimage(host, inside_appimage):
    host("Linux", PKEXEC)
    assert privileges.restart_commands(env={}) == [f"pkexec {APPIMAGE}"]


def test_pkexec_quotes_a_display_value_the_shell_would_split(host, monkeypatch):
    host("Linux", PKEXEC)
    started_as(monkeypatch, DEB_COMMAND)
    monkeypatch.setenv("XAUTHORITY", "/home/mario/my auth")
    assert privileges.restart_commands() == [
        "pkexec env 'XAUTHORITY=/home/mario/my auth' install-os-in-usb"
    ]


def test_pkexec_alone_is_offered_without_sudo(host, monkeypatch):
    host("Linux", PKEXEC)
    started_as(monkeypatch, DEB_COMMAND)
    assert privileges.restart_commands(env={}) == ["pkexec install-os-in-usb"]
    hint = privileges.run_as_admin_hint()
    assert "sudo" not in hint
    assert "oppure" not in hint


def test_pkexec_is_not_offered_for_a_command_in_the_users_home(host, monkeypatch):
    # pkexec sets HOME to root's, so a pip --user command would lose its modules.
    host("Linux", {**SUDO, **PKEXEC})
    started_as(monkeypatch, "/home/mario/.local/bin/install-os-in-usb")
    assert privileges.restart_commands() == ["sudo -E /home/mario/.local/bin/install-os-in-usb"]


def test_no_helper_falls_back_to_the_generic_advice(host, inside_appimage):
    host("Linux")
    assert privileges.restart_commands() == []
    assert privileges.run_as_admin_hint() == GENERIC_LINUX


def test_a_source_checkout_keeps_the_generic_linux_advice(host):
    host("Linux", {**SUDO, "install-os-in-usb": DEB_COMMAND})
    assert privileges.run_as_admin_hint() == GENERIC_LINUX
    assert privileges.run_as_admin_detail() == "servono i privilegi di root"


def test_windows_build_hint_works_for_the_zip_too(host, monkeypatch):
    host("Windows")
    monkeypatch.setattr(privileges.sys, "frozen", True, raising=False)
    hint = privileges.run_as_admin_hint()
    # Right-click works for the portable zip as well; the Start menu only
    # exists for the installer, so it comes second and conditionally.
    assert hint.index("«Esegui come amministratore»") < hint.index("menu Start")
    assert "se l'hai installato" in hint
    assert "sudo" not in hint
    assert "«Esegui come amministratore»" in privileges.run_as_admin_detail()


def test_windows_command_hint_gives_a_powershell_line(host, monkeypatch):
    script = r"C:\Users\Mario Rossi\.venv\Scripts\install-os-in-usb"
    host("Windows", {script: script + ".exe"})
    started_as(monkeypatch, script)
    hint = privileges.run_as_admin_hint()
    assert "PowerShell come amministratore" in hint
    assert hint.splitlines()[-1] == f"& '{script}.exe'"
    assert privileges.restart_commands() == []
    assert privileges.run_as_admin_detail().endswith(f"& '{script}.exe'")


def test_windows_generic_hint_is_the_run_as_administrator_menu(host):
    host("Windows")
    assert "«Esegui come amministratore»" in privileges.run_as_admin_hint()
    assert privileges.run_as_admin_detail() == "avvia il programma come amministratore"


def test_detail_is_one_line_with_the_first_command(host, inside_appimage, monkeypatch):
    host("Linux", {**SUDO, **PKEXEC})
    monkeypatch.setenv("DISPLAY", ":0")
    assert privileges.run_as_admin_detail() == f"servono i privilegi di root: sudo -E {APPIMAGE}"


# The advice in English (v0.5, #18).  The Italian above is what users see until
# the program follows the machine's language; these check the source text,
# and that a command still stands alone on its last line in either language.
def test_linux_advice_in_english_keeps_the_commands_on_their_own_lines(
    host, inside_appimage, monkeypatch
):
    i18n.install("en")
    host("Linux", {**SUDO, **PKEXEC})
    monkeypatch.setenv("DISPLAY", ":0")
    hint = privileges.run_as_admin_hint()
    assert hint == (
        "Close the program and start the AppImage again as root from a terminal:\n\n"
        f"sudo -E {APPIMAGE}\n\nor:\n\npkexec env DISPLAY=:0 {APPIMAGE}"
    )
    assert privileges.run_as_admin_detail() == f"root privileges are needed: sudo -E {APPIMAGE}"


def test_windows_advice_in_english_names_the_english_menu_entries(host, monkeypatch):
    i18n.install("en")
    host("Windows")
    assert '"Run as administrator"' in privileges.run_as_admin_hint()
    monkeypatch.setattr(privileges.sys, "frozen", True, raising=False)
    assert '"Run as administrator"' in privileges.run_as_admin_detail()
    script = r"C:\Users\Mario Rossi\.venv\Scripts\install-os-in-usb"
    host("Windows", {script: script + ".exe"})
    monkeypatch.setattr(privileges.sys, "frozen", False, raising=False)
    started_as(monkeypatch, script)
    hint = privileges.run_as_admin_hint()
    assert '"Terminal (Admin)"' in hint
    assert '"Windows PowerShell (Admin)"' in hint
    assert hint.splitlines()[-1] == f"& '{script}.exe'"


def test_the_privilege_hint_in_english(host, monkeypatch):
    i18n.install("en")
    monkeypatch.setattr(privileges, "is_elevated", lambda: False)
    host("Linux", SUDO)
    assert privileges.privilege_hint() == "You will be asked for the administrator password."
    host("Linux")
    assert privileges.privilege_hint().startswith("Neither pkexec nor sudo was found.")
    host("Windows")
    assert "(UAC)" in privileges.privilege_hint()


def test_an_explicit_launch_is_used_as_given(host):
    host("Linux", SUDO)
    launch = privileges.Launch(privileges.LaunchKind.COMMAND, "/opt/app/install-os-in-usb")
    assert privileges.restart_commands(launch) == ["sudo -E /opt/app/install-os-in-usb"]
