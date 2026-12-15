"""No console window for the programs the application starts.

The Windows build is a windowed executable, so every console program it
starts without ``CREATE_NO_WINDOW`` flashes a black console window over the
interface.  Two kinds of test keep that from coming back:

* the representative paths (drive list, offline Windows steps, QEMU, the
  report's ``qemu --version``) are run with ``subprocess`` faked, to see that
  they pass the flag on Windows and 0 on Linux;
* a static guard reads every module of the package and fails on a call that
  starts a program without :func:`proc.no_window_flags`, so a call added later
  cannot bring the windows back.

Nothing here touches a disk; the only real program started is this Python.
"""

from __future__ import annotations

import ast
import platform
import subprocess
import sys
from pathlib import Path

import pytest

import install_os_in_usb
from install_os_in_usb.backends import linux_offline, vm
from install_os_in_usb.backends import windows_offline as wo
from install_os_in_usb.core import disks, esp, proc, report, unmount

# subprocess.CREATE_NO_WINDOW, written out so that the Windows case can be
# simulated on a Linux runner, where subprocess does not define it.
CREATE_NO_WINDOW = 0x08000000

PACKAGE = Path(install_os_in_usb.__file__).parent


# ----------------------------------------------------------------------
# The shared helper
# ----------------------------------------------------------------------
def _pretend(monkeypatch, system: str) -> int:
    """Look like ``system`` to the code under test; return the flag it must pass."""
    monkeypatch.setattr(platform, "system", lambda: system)
    if system == "Windows":
        monkeypatch.setattr(subprocess, "CREATE_NO_WINDOW", CREATE_NO_WINDOW, raising=False)
        return CREATE_NO_WINDOW
    monkeypatch.delattr(subprocess, "CREATE_NO_WINDOW", raising=False)
    return 0


@pytest.fixture
def windows(monkeypatch):
    return _pretend(monkeypatch, "Windows")


@pytest.fixture
def linux(monkeypatch):
    return _pretend(monkeypatch, "Linux")


@pytest.fixture(params=["Windows", "Linux"])
def host(request, monkeypatch):
    return _pretend(monkeypatch, request.param)


def test_the_flag_is_create_no_window_on_windows(windows):
    assert proc.no_window_flags() == CREATE_NO_WINDOW


def test_the_flag_is_zero_elsewhere(linux):
    # Any other value makes subprocess raise ValueError outside Windows.
    assert proc.no_window_flags() == 0


@pytest.mark.skipif(sys.platform != "win32", reason="only Windows defines the flag")
def test_the_flag_is_the_real_one_on_windows():
    assert proc.no_window_flags() == subprocess.CREATE_NO_WINDOW == CREATE_NO_WINDOW


# ----------------------------------------------------------------------
# Representative paths, with subprocess faked
# ----------------------------------------------------------------------
class FakeProcess:
    """A program that printed nothing and exited with 0."""

    returncode = 0
    stdin = None

    def __init__(self):
        self.stdout = iter(())

    def poll(self):
        return 0

    def wait(self, timeout=None):
        return 0

    def communicate(self, stdin=None):
        return "", None

    def terminate(self):
        pass

    def kill(self):
        pass


@pytest.fixture
def started(monkeypatch):
    """Every program the code under test starts, as ``(argv, keywords)``."""
    calls: list[tuple[list[str], dict]] = []

    def run(argv, **kwargs):
        calls.append((list(argv), kwargs))
        return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")

    def popen(argv, **kwargs):
        calls.append((list(argv), kwargs))
        return FakeProcess()

    monkeypatch.setattr(subprocess, "run", run)
    monkeypatch.setattr(subprocess, "Popen", popen)
    return calls


def flags_of(calls) -> list[int | None]:
    return [kwargs.get("creationflags") for _argv, kwargs in calls]


def test_the_drive_list_hides_its_console(host, started):
    disks.list_removable_disks()
    assert started, "the drive list started no program"
    assert started[0][0][0] == ("powershell" if host else "lsblk")
    assert flags_of(started) == [host] * len(started)


def test_releasing_and_restoring_the_drive_hides_the_console(host, started):
    device = r"\\.\PhysicalDrive3" if host else "/dev/sdz"
    unmount.release_disk(device)
    unmount.restore_disk(device)
    assert started
    assert flags_of(started) == [host] * len(started)


def test_every_offline_windows_step_hides_its_console(windows, started, tmp_path):
    # diskpart, DISM, bcdboot and PowerShell (Mount-DiskImage, Get-Volume...)
    # all go through the backend's _run_command.
    backend = wo.WindowsOfflineBackend()
    backend._workdir = str(tmp_path)
    backend._diskpart("select disk 3\n")
    backend._powershell("Mount-DiskImage -ImagePath 'C:\\win.iso'")
    backend._run_command(["dism", "/Apply-Image", "/ImageFile:E:\\sources\\install.wim"])
    backend._run_command(["bcdboot", "W:\\Windows", "/s", "S:", "/f", "UEFI"])
    assert [argv[0] for argv, _kwargs in started] == ["diskpart", "powershell", "dism", "bcdboot"]
    assert flags_of(started) == [CREATE_NO_WINDOW] * 4


def test_the_esp_check_on_windows_hides_powershell(windows, started):
    esp._powershell("Get-Partition -DiskNumber 3")
    assert flags_of(started) == [CREATE_NO_WINDOW]


def test_qemu_starts_without_a_console_and_its_output_still_arrives(host, started):
    vm.VmBackend._launch_qemu(["qemu-system-x86_64", "-m", "4096"])
    ((_argv, kwargs),) = started
    assert kwargs["creationflags"] == host
    # The log still reads QEMU's output through the pipe, not from a console.
    assert kwargs["stdout"] is subprocess.PIPE
    assert kwargs["stderr"] is subprocess.STDOUT


def test_the_software_tpm_starts_without_a_console(host, started, tmp_path):
    vm.VmBackend()._start_swtpm("swtpm", str(tmp_path), lambda percent, text: None)
    assert flags_of(started) == [host]


def test_the_report_reads_the_qemu_version_without_a_console(host, started):
    report.qemu_version("qemu-system-x86_64")
    ((argv, kwargs),) = started
    assert argv == ["qemu-system-x86_64", "--version"]
    assert kwargs["creationflags"] == host


def test_the_linux_only_calls_pass_zero(linux, started):
    backend = linux_offline.LinuxOfflineBackend()
    backend._run_command(["mount", "/dev/sdz2", "/mnt/target"])
    backend._unmount("/mnt/does-not-exist")
    backend._sync()
    esp.linux_esp_partition("/dev/sdz")
    assert len(started) == 5
    assert flags_of(started) == [0] * 5


# ----------------------------------------------------------------------
# A real child process
# ----------------------------------------------------------------------
def test_a_child_started_with_the_flag_still_hands_back_its_output():
    result = subprocess.run(
        [sys.executable, "-c", "print('pronto')"],
        capture_output=True,
        text=True,
        timeout=60,
        check=True,
        creationflags=proc.no_window_flags(),
    )
    assert result.stdout.strip() == "pronto"


@pytest.mark.skipif(sys.platform != "win32", reason="console windows are a Windows matter")
def test_a_child_started_with_the_flag_has_no_visible_console_window():
    code = (
        "import ctypes; "
        "window = ctypes.windll.kernel32.GetConsoleWindow(); "
        "print(1 if window and ctypes.windll.user32.IsWindowVisible(window) else 0)"
    )
    result = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        timeout=60,
        check=True,
        creationflags=proc.no_window_flags(),
    )
    assert result.stdout.strip() == "0"


# ----------------------------------------------------------------------
# Static guard: every call that starts a program passes the flag
# ----------------------------------------------------------------------
HELPER = "no_window_flags"
# Functions that start a program and take creationflags, by module.
STARTERS = {
    "subprocess": frozenset({"run", "Popen", "call", "check_call", "check_output"}),
    "asyncio": frozenset({"create_subprocess_exec", "create_subprocess_shell"}),
}
# Functions that start a program but cannot take creationflags at all.
NO_FLAGS = {
    "subprocess": frozenset({"getoutput", "getstatusoutput"}),
    "os": frozenset(
        {"system", "popen"}
        | {
            f"{kind}{suffix}"
            for kind in ("spawn", "exec")
            for suffix in ("l", "le", "lp", "lpe", "v", "ve", "vp", "vpe")
        }
    ),
}
GUARDED_MODULES = ("subprocess", "asyncio", "os")


def _aliases(tree: ast.AST, module: str) -> tuple[set[str], dict[str, str]]:
    """Local names bound to ``module`` itself, and to functions imported from it."""
    modules: set[str] = set()
    functions: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == module:
                    modules.add(alias.asname or module)
                elif alias.asname is None and alias.name.startswith(f"{module}."):
                    # "import os.path" binds "os" itself.
                    modules.add(module)
        elif isinstance(node, ast.ImportFrom) and node.module == module and not node.level:
            for alias in node.names:
                if alias.name == "*":
                    star = STARTERS.get(module, frozenset()) | NO_FLAGS.get(module, frozenset())
                    functions.update({name: name for name in star})
                else:
                    functions[alias.asname or alias.name] = alias.name
    return modules, functions


def _target(node: ast.expr, module: str, modules: set[str], functions: dict[str, str]) -> str:
    """The name of the ``module`` attribute ``node`` refers to, or ``""``."""
    if isinstance(node, ast.Name):
        return functions.get(node.id, "")
    if isinstance(node, ast.Attribute):
        owner = node.value
        if isinstance(owner, ast.Name) and owner.id in modules:
            return node.attr
        # Reached through another module, such as disks.subprocess.run.
        if isinstance(owner, ast.Attribute) and owner.attr == module:
            return node.attr
    return ""


def _annotations(node: ast.AST) -> list[ast.expr]:
    """The type annotations ``node`` carries (``subprocess.Popen[str]`` is a type there)."""
    if isinstance(node, ast.arg | ast.AnnAssign) and node.annotation is not None:
        return [node.annotation]
    if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and node.returns is not None:
        return [node.returns]
    return []


def _uses_helper(value: ast.expr) -> bool:
    return any(
        isinstance(node, ast.Call)
        and HELPER in (getattr(node.func, "id", None), getattr(node.func, "attr", None))
        for node in ast.walk(value)
    )


def scan(source: str, filename: str = "<test>") -> tuple[int, list[str]]:
    """Return ``(calls checked, problems)`` for one module's source."""
    tree = ast.parse(source, filename)
    bindings = {module: _aliases(tree, module) for module in GUARDED_MODULES}
    calls = {id(node.func): node for node in ast.walk(tree) if isinstance(node, ast.Call)}
    in_annotation = {
        id(inner)
        for node in ast.walk(tree)
        for annotation in _annotations(node)
        for inner in ast.walk(annotation)
    }
    checked = 0
    problems: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Name | ast.Attribute) or id(node) in in_annotation:
            continue
        for module, (modules, functions) in bindings.items():
            name = _target(node, module, modules, functions)
            where = f"{filename}:{node.lineno}: {module}.{name}"
            if name in NO_FLAGS.get(module, ()):
                problems.append(
                    f"{where} cannot take creationflags; "
                    f"use subprocess.run with creationflags=proc.{HELPER}()"
                )
            elif name in STARTERS.get(module, ()):
                call = calls.get(id(node))
                if call is None:
                    # runner = subprocess.run, functools.partial(subprocess.Popen, ...)
                    problems.append(f"{where} used as a value; call it directly")
                    continue
                checked += 1
                flags = [kw.value for kw in call.keywords if kw.arg == "creationflags"]
                if not flags or not _uses_helper(flags[0]):
                    problems.append(f"{where} without creationflags=proc.{HELPER}()")
    return checked, problems


def test_every_subprocess_call_in_the_package_hides_the_console_window():
    counts: dict[str, int] = {}
    problems: list[str] = []
    for path in sorted(PACKAGE.rglob("*.py")):
        name = path.relative_to(PACKAGE).as_posix()
        checked, found = scan(path.read_text(encoding="utf-8"), name)
        problems += found
        if checked:
            counts[name] = checked
    assert not problems, "\n".join(problems)
    # The guard must actually see the calls it is there to check.
    assert {
        "backends/linux_offline.py",
        "backends/vm.py",
        "backends/windows_offline.py",
        "core/disks.py",
        "core/esp.py",
        "core/report.py",
        "core/unmount.py",
    } <= counts.keys()


@pytest.mark.parametrize(
    "source",
    [
        "import subprocess\nsubprocess.run(['x'])",
        "import subprocess as sp\nsp.Popen(['x'], stdout=sp.PIPE)",
        "from subprocess import check_output\ncheck_output(['x'])",
        "from subprocess import call as c\nc(['x'])",
        "from subprocess import *\ncheck_call(['x'])",
        "def f():\n    import subprocess\n    return subprocess.run(['x'])",
        "from install_os_in_usb.core import disks\ndisks.subprocess.run(['x'])",
        "import subprocess\nsubprocess.run(['x'], creationflags=0)",
        "import subprocess\nsubprocess.run(['x'], **options)",
        "import subprocess\nrunner = subprocess.run",
        "import functools, subprocess\nlaunch = functools.partial(subprocess.Popen, ['x'])",
        "import subprocess\nsubprocess.getoutput('ver')",
        "import asyncio\nasyncio.create_subprocess_exec('x')",
        "import os\nos.system('ver')",
        "import os.path\nos.system('ver')",
        "import asyncio.subprocess\nasyncio.create_subprocess_exec('x')",
        "from os import popen\npopen('ver')",
        "import os\nos.spawnv(os.P_WAIT, 'x', ['x'])",
        "import os\nos.execv('x', ['x'])",
    ],
)
def test_the_guard_catches_a_call_that_would_flash_a_console(source):
    assert scan(source)[1]


@pytest.mark.parametrize(
    "source",
    [
        "import subprocess\nfrom install_os_in_usb.core import proc\n"
        "subprocess.run(['x'], creationflags=proc.no_window_flags())",
        "import subprocess as sp\nfrom install_os_in_usb.core.proc import no_window_flags\n"
        "sp.Popen(['x'], creationflags=no_window_flags() | sp.CREATE_NEW_PROCESS_GROUP)",
        "import asyncio\nfrom install_os_in_usb.core import proc\n"
        "asyncio.create_subprocess_exec('x', creationflags=proc.no_window_flags())",
        # Types, constants and exceptions are not calls that start a program.
        "import subprocess\n"
        "def f(p: subprocess.Popen[str]) -> subprocess.Popen[bytes]: ...\n"
        "process: subprocess.Popen[str] | None = None\n"
        "done = subprocess.CompletedProcess(['x'], 0, subprocess.PIPE)\n"
        "error = subprocess.TimeoutExpired('x', 1)",
        # Another module's run, such as the window's entry point.
        "from install_os_in_usb.gui.app import run\nrun([])",
        "backend.run(request, progress)",
        "import os.path\nos.path.join('a', 'b')",
    ],
)
def test_the_guard_accepts_what_does_not_flash_a_console(source):
    assert scan(source)[1] == []
