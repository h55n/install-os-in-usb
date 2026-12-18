"""Privilege elevation: polkit/sudo on Linux, UAC on Windows.

Writing to a whole physical disk needs administrator rights on every supported
platform.  Rather than asking the user to start the whole application as root,
only the command that touches the disk is elevated.

On Linux ``pkexec`` is preferred because it shows a graphical prompt, but it
clears the environment, which would leave a graphical child process such as
QEMU without a display.  The variables listed in :data:`GUI_ENV_VARS` are
therefore re-injected through ``env`` on the far side of the elevation.

The offline modes are the exception: they mount and write the drive's
partitions with many commands, so the whole program has to run elevated.  How
to start it that way depends on the build the user has (the AppImage, the
Windows executable, an installed command), so :func:`launch_method` works out
how the program was started and :func:`run_as_admin_hint` turns that into
instructions the user can follow.
"""

from __future__ import annotations

import ctypes
import ntpath
import os
import platform
import posixpath
import shlex
import shutil
import sys
from dataclasses import dataclass
from enum import Enum

from install_os_in_usb.core.i18n import translate

# Environment variables a graphical child process needs after elevation.
GUI_ENV_VARS = (
    "DISPLAY",
    "XAUTHORITY",
    "WAYLAND_DISPLAY",
    "XDG_RUNTIME_DIR",
    "QT_QPA_PLATFORM",
    "SDL_VIDEODRIVER",
)

# The command every installed copy provides: the .deb and pip both create it.
COMMAND = "install-os-in-usb"

# Directories that stay on the PATH under both sudo (secure_path) and pkexec.
# A command there can be named bare; anywhere else (a virtual environment,
# ~/.local/bin, /usr/local/bin under pkexec) the elevated shell would not find
# it, so the full path is shown instead.
_ROOT_PATH_DIRS = ("/usr/bin", "/bin")


def is_elevated() -> bool:
    """Return True when the current process already has administrator rights."""
    if platform.system() == "Windows":
        try:
            return bool(ctypes.windll.shell32.IsUserAnAdmin())  # type: ignore[attr-defined]
        except (AttributeError, OSError):
            return False
    try:
        return os.geteuid() == 0
    except AttributeError:  # pragma: no cover - non-POSIX without Windows
        return False


def elevation_tool() -> str | None:
    """Return the name of the elevation helper available on this system.

    ``None`` means no helper was found; on Windows elevation is handled by the
    operating system itself, so ``"uac"`` is reported instead of a binary.
    """
    if platform.system() == "Windows":
        return "uac"
    for tool in ("pkexec", "sudo"):
        if shutil.which(tool):
            return tool
    return None


def _gui_env_assignments(env: dict[str, str] | None = None) -> list[str]:
    """Return ``NAME=value`` pairs for the GUI variables that are actually set."""
    source = os.environ if env is None else env
    return [f"{name}={source[name]}" for name in GUI_ENV_VARS if source.get(name)]


def elevate_command(command: list[str], env: dict[str, str] | None = None) -> list[str]:
    """Wrap ``command`` so that it runs with administrator rights.

    The command is returned unchanged when the process is already elevated, or
    when the platform elevates the process as a whole (Windows/UAC).
    """
    if not command:
        raise ValueError("command must not be empty")
    if is_elevated():
        return list(command)

    tool = elevation_tool()
    if tool == "pkexec":
        assignments = _gui_env_assignments(env)
        if assignments:
            return ["pkexec", "env", *assignments, *command]
        return ["pkexec", *command]
    if tool == "sudo":
        # -E keeps the environment, so the GUI variables survive on their own.
        return ["sudo", "-E", *command]
    if tool == "uac":
        return _windows_runas(command)
    # No helper at all: run as-is and let the caller report the failure.
    return list(command)


def _powershell_quote(value: str) -> str:
    """Quote a value as a PowerShell single-quoted string literal."""
    return "'" + value.replace("'", "''") + "'"


def windows_argument(value: str) -> str:
    """Quote one argument for a Windows command line, the way programs read it.

    A Windows process receives one string, not a list, and splits it itself.
    Nearly every program does that with the rules of the Microsoft C runtime
    (QEMU among them, and ``CommandLineToArgvW`` agrees on arguments):

    * an argument that is empty or holds a space or a tab goes in double quotes;
    * a double quote inside it is written ``\\"``;
    * backslashes mean themselves, except right before a double quote, where
      each one is doubled - including the quote this function closes with, so
      ``C:\\dir with space\\`` becomes ``"C:\\dir with space\\\\"``.

    Same result as :func:`subprocess.list2cmdline` for a single argument.
    """
    needs_quotes = not value or " " in value or "\t" in value
    pieces = ['"'] if needs_quotes else []
    backslashes = 0
    for character in value:
        if character == "\\":
            backslashes += 1
            continue
        # Pending backslashes are literal before an ordinary character; before
        # a quote they are doubled, plus one more to escape the quote.
        pieces.append("\\" * (backslashes * 2 + 1 if character == '"' else backslashes))
        pieces.append(character)
        backslashes = 0
    pieces.append("\\" * (backslashes * 2 if needs_quotes else backslashes))
    if needs_quotes:
        pieces.append('"')
    return "".join(pieces)


def _windows_runas(command: list[str]) -> list[str]:
    """Build the PowerShell call that raises a UAC prompt and waits for the result.

    ``-Wait`` matters: the caller treats the returned command as the
    installation itself, so it has to block until the real process exits.

    Each argument is quoted twice, for two different readers.
    ``Start-Process`` joins ``-ArgumentList`` with single spaces and quotes
    nothing, so an argument with a space - ``file=C:\\Users\\Mario
    Rossi\\win.iso,format=raw`` - would reach the program as two.
    :func:`windows_argument` quotes it for the program; the PowerShell
    literal around that only gets it through PowerShell's own parser intact.
    """
    script = f"Start-Process -FilePath {_powershell_quote(command[0])} -Verb RunAs -Wait"
    arguments = ",".join(
        _powershell_quote(windows_argument(argument)) for argument in command[1:]
    )
    if arguments:
        script += f" -ArgumentList @({arguments})"
    return ["powershell", "-NoProfile", "-Command", script]


class LaunchKind(Enum):
    """The builds of the program, as far as starting it elevated is concerned."""

    APPIMAGE = "appimage"
    WINDOWS_BUILD = "windows-build"
    COMMAND = "command"
    OTHER = "other"


@dataclass(frozen=True)
class Launch:
    """How this copy of the program was started."""

    kind: LaunchKind
    # The AppImage file or the installed command; empty for the other kinds.
    path: str = ""


def launch_method() -> Launch:
    """Work out how the program was started, so it can say how to restart it.

    * **AppImage**: its runtime sets ``APPIMAGE`` to the real path of the file.
    * **Windows executable**: a frozen build (``sys.frozen``) on Windows.  Its
      manifest asks for administrator rights at every start, so a message
      built from this should only ever be seen if that was somehow bypassed.
    * **Installed command** (the ``.deb``, or pip): ``sys.argv[0]`` is the
      ``install-os-in-usb`` command.  A command that merely exists on the PATH
      does not count: from a source checkout it would be another copy of the
      program, possibly an older one, and that is not the one to erase a drive
      with.
    * **Anything else**, such as ``python -m`` from a source checkout.
    """
    if platform.system() == "Windows":
        if getattr(sys, "frozen", False):
            return Launch(LaunchKind.WINDOWS_BUILD)
        command = _windows_command_path()
        if command:
            return Launch(LaunchKind.COMMAND, command)
        return Launch(LaunchKind.OTHER)
    appimage = _appimage_path()
    if appimage:
        return Launch(LaunchKind.APPIMAGE, appimage)
    command = _posix_command_path()
    if command:
        return Launch(LaunchKind.COMMAND, command)
    return Launch(LaunchKind.OTHER)


def _start_directory() -> str:
    try:
        return os.getcwd()
    except OSError:  # removed while we were starting
        return ""


# Where the program was started.  A relative sys.argv[0] is relative to this,
# whatever the working directory has become by the time somebody asks, so it
# is read once, when this module is imported - which is at start-up.
_START_DIRECTORY = _start_directory()


def _from_start_directory(path: str, flavour=posixpath) -> str:
    """``path`` made absolute against the directory the program was started in."""
    if flavour.isabs(path) or not _START_DIRECTORY:
        return path
    return flavour.normpath(flavour.join(_START_DIRECTORY, path))


def _appimage_path() -> str:
    """The AppImage file this process runs from, or ``""``.

    ``APPIMAGE`` and ``APPDIR`` reach every child of an AppImage, so a shell
    opened in an AppImage terminal or editor has them too.  Only an
    interpreter inside the mounted image (``APPDIR``) proves that the AppImage
    is this program and not the one the shell came from.
    """
    appimage = os.environ.get("APPIMAGE", "")
    appdir = os.environ.get("APPDIR", "")
    if not appimage or not appdir:
        return ""
    root = os.path.realpath(appdir)
    try:
        inside = os.path.commonpath([os.path.realpath(sys.executable), root]) == root
    except ValueError:  # no common root at all, such as another drive
        return ""
    return appimage if inside else ""


def _posix_command_path() -> str:
    """Full path of the ``install-os-in-usb`` command that started us, or ``""``.

    POSIX path rules are used explicitly, so the tests behave the same when
    they run on Windows.
    """
    argv0 = sys.argv[0] if sys.argv else ""
    if posixpath.basename(argv0) != COMMAND:
        return ""
    if "/" not in argv0:
        return shutil.which(argv0) or ""
    path = _from_start_directory(argv0, posixpath)
    return posixpath.normpath(path) if posixpath.isabs(path) else ""


def _windows_command_path() -> str:
    """Full path of the ``install-os-in-usb.exe`` that started us, or ``""``.

    pip's launcher drops ``.exe`` from ``sys.argv[0]``.  ``shutil.which`` puts
    it back from Python 3.12 on; Python 3.11's ignores ``PATHEXT`` for a path
    with a directory part, so there the launcher's name is completed by hand.
    The full path matters: an administrator terminal does not have the virtual
    environment the user activated, so the bare name may not run - and it
    opens in ``C:\\Windows\\System32``, where a path relative to the user's
    project (``.venv\\Scripts\\install-os-in-usb``) names nothing.
    """
    argv0 = sys.argv[0] if sys.argv else ""
    name = ntpath.basename(argv0).lower()
    if name.removesuffix(".exe") != COMMAND:
        return ""
    found = shutil.which(argv0)
    if found:
        return _from_start_directory(found, ntpath)
    path = _from_start_directory(argv0, ntpath)
    if not ntpath.isabs(path):
        return ""
    if not name.endswith(".exe") and os.path.isfile(path + ".exe"):
        return path + ".exe"
    return path


def _shell_word(path: str) -> str:
    """The AppImage or command as it has to be typed after sudo or pkexec.

    Quoted in both forms.  The command's own name needs none, but an AppImage
    is called whatever its file is called: "Install OS in USB.AppImage"
    printed bare would be four words to a shell, and a name holding ``;`` or
    ``$(...)`` a different command, in a line whose only job is to be pasted.
    """
    if posixpath.dirname(path) in _ROOT_PATH_DIRS:
        return shlex.quote(posixpath.basename(path))
    return shlex.quote(path)


def restart_commands(
    launch: Launch | None = None, env: dict[str, str] | None = None
) -> list[str]:
    """Terminal commands that start this build again as root (Linux only).

    ``sudo -E`` comes first: it keeps the environment, display included.
    ``pkexec`` clears it, so the :data:`GUI_ENV_VARS` travel through ``env``
    exactly as they do in :func:`elevate_command`; without them the window
    could not open.  pkexec also sets ``HOME`` to root's, which a command in
    the user's own directories (pip ``--user``) may need to find its modules,
    so it is only offered for the AppImage and a command installed in
    ``/usr/bin``.  Empty on Windows, when there is no command to name (a
    source checkout) and when no helper fits.
    """
    launch = launch_method() if launch is None else launch
    if platform.system() == "Windows" or launch.kind not in (
        LaunchKind.APPIMAGE,
        LaunchKind.COMMAND,
    ):
        return []
    target = _shell_word(launch.path)
    commands = []
    if shutil.which("sudo"):
        commands.append(f"sudo -E {target}")
    self_contained = (
        launch.kind is LaunchKind.APPIMAGE or posixpath.dirname(launch.path) in _ROOT_PATH_DIRS
    )
    if self_contained and shutil.which("pkexec"):
        assignments = [shlex.quote(item) for item in _gui_env_assignments(env)]
        prefix = ["pkexec", "env", *assignments] if assignments else ["pkexec"]
        commands.append(" ".join([*prefix, target]))
    return commands


def _powershell_command(path: str) -> str:
    """How PowerShell runs a program from a path that may contain spaces."""
    return f"& {_powershell_quote(path)}"


def run_as_admin_hint(launch: Launch | None = None) -> str:
    """Tell the user how to start *this* build with administrator rights.

    One or more complete sentences, meant to follow a sentence that says why
    the rights are needed.  Terminal commands stand on lines of their own, so
    no punctuation around them reads as part of the command.  The Windows
    menu entries are named as Windows itself names them, so their translation
    has to follow the words of that language's Windows, not a free rendering.
    """
    launch = launch_method() if launch is None else launch
    if platform.system() == "Windows":
        if launch.kind is LaunchKind.WINDOWS_BUILD:
            # The portable zip has no Start-menu entry, so that comes second.
            return translate(
                "privileges",
                "Close the program and start it again by right-clicking it and choosing "
                "\"Run as administrator\", or from its Start menu entry if you "
                "installed it.",
            )
        if launch.kind is LaunchKind.COMMAND:
            # Windows 11 lists the Terminal, which opens PowerShell, where
            # Windows 10 lists PowerShell itself.
            return translate(
                "privileges",
                "Close the program, open PowerShell as administrator (right-click the "
                "Start button, then \"Terminal (Admin)\" or \"Windows "
                "PowerShell (Admin)\") and start it again from there with:\n\n{command}",
            ).format(command=_powershell_command(launch.path))
        return translate(
            "privileges",
            "Start the program as administrator (right-click it, "
            "\"Run as administrator\").",
        )
    commands = restart_commands(launch)
    if not commands:
        return translate("privileges", "Start the program as root (for example with sudo).")
    if launch.kind is LaunchKind.APPIMAGE:
        text = translate(
            "privileges",
            "Close the program and start the AppImage again as root from a terminal:"
            "\n\n{command}",
        )
    else:
        text = translate(
            "privileges",
            "Close the program and start it again as root from a terminal:\n\n{command}",
        )
    text = text.format(command=commands[0])
    for alternative in commands[1:]:
        text += "\n\n" + translate("privileges", "or:") + "\n\n" + alternative
    return text


def run_as_admin_detail(launch: Launch | None = None) -> str:
    """The same advice in a single line, for the list of requirements."""
    launch = launch_method() if launch is None else launch
    if platform.system() == "Windows":
        if launch.kind is LaunchKind.WINDOWS_BUILD:
            return translate(
                "privileges",
                "start the program again with \"Run as administrator\" "
                "(or from the Start menu, if you installed it)",
            )
        if launch.kind is LaunchKind.COMMAND:
            return translate(
                "privileges",
                "start it again from PowerShell opened as administrator: {command}",
            ).format(command=_powershell_command(launch.path))
        return translate("privileges", "start the program as administrator")
    commands = restart_commands(launch)
    if commands:
        return translate("privileges", "root privileges are needed: {command}").format(
            command=commands[0]
        )
    return translate("privileges", "root privileges are needed")


def privilege_hint() -> str:
    """Return a user-facing hint about how to obtain the missing privileges."""
    if is_elevated():
        return ""
    if platform.system() == "Windows":
        return translate(
            "privileges",
            "Windows will ask for User Account Control (UAC) confirmation before "
            "starting QEMU.",
        )
    if elevation_tool() is None:
        return translate(
            "privileges",
            "Neither pkexec nor sudo was found. Install the \"policykit-1\" "
            "package or start the program as root.",
        )
    return translate("privileges", "You will be asked for the administrator password.")
