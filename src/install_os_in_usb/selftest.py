"""``--self-test``: prove that a build of the program can actually start.

A frozen or bundled build can miss a module, a Qt plugin or a data file and
still pass every unit test, because the tests run from the source tree.  The
self-test runs inside the build itself:

1. every module of the package is imported, the lazily imported ones included;
2. every installation mode's requirement check runs (read-only: it only looks
   for programs, firmware files and privileges);
3. the catalog of the default interface language is found and read, since a
   build without it would show English text among the Italian;
4. the main window is built on Qt's offscreen platform and its icon loaded.

Nothing here touches a disk.  The drive list the window fills in comes from
the same read-only query it runs at every start.
"""

from __future__ import annotations

import importlib
import os
import traceback

from install_os_in_usb.core.i18n import translate

# Every module of the package.  Listed by name rather than discovered, so a
# freezing tool that only follows import statements sees each one, and so a
# module dropped from a build is reported by name.
MODULES: tuple[str, ...] = (
    "install_os_in_usb",
    "install_os_in_usb.backends.base",
    "install_os_in_usb.backends.linux_offline",
    "install_os_in_usb.backends.registry",
    "install_os_in_usb.backends.unattend",
    "install_os_in_usb.backends.vm",
    "install_os_in_usb.backends.windows_offline",
    "install_os_in_usb.backends.windows_zones",
    "install_os_in_usb.core.disks",
    "install_os_in_usb.core.esp",
    "install_os_in_usb.core.fatimage",
    "install_os_in_usb.core.hostsettings",
    "install_os_in_usb.core.i18n",
    "install_os_in_usb.core.privileges",
    "install_os_in_usb.core.proc",
    "install_os_in_usb.core.report",
    "install_os_in_usb.core.unmount",
    "install_os_in_usb.gui.app",
    "install_os_in_usb.gui.worker",
    "install_os_in_usb.resources",
)


def _say(message: str) -> None:
    print(message, flush=True)


def _check_modules() -> None:
    for name in MODULES:
        importlib.import_module(name)
    _say(translate("selftest", "modules: {count} loaded").format(count=len(MODULES)))


def _check_modes() -> None:
    from install_os_in_usb.backends import registry

    for mode in registry.available_modes():
        requirements = registry.check_requirements(mode)
        found = sum(1 for requirement in requirements if requirement.found)
        _say(
            translate("selftest", "mode {mode}: {found}/{total} requirements present").format(
                mode=mode.value, found=found, total=len(requirements)
            )
        )


def _check_translations() -> None:
    from install_os_in_usb.core import i18n

    if i18n.DEFAULT_LANGUAGE not in i18n.available_languages():
        raise RuntimeError(
            translate("selftest", "the «{language}» translation is missing").format(
                language=i18n.DEFAULT_LANGUAGE
            )
        )
    messages = len(i18n.load_catalog(i18n.DEFAULT_LANGUAGE))
    if not messages:
        raise RuntimeError(
            translate("selftest", "the «{language}» translation is empty").format(
                language=i18n.DEFAULT_LANGUAGE
            )
        )
    _say(
        translate(
            "selftest",
            "language: {current}; «{default}» with {count} translated messages",
        ).format(
            current=i18n.current_language(),
            default=i18n.DEFAULT_LANGUAGE,
            count=messages,
        )
    )


def _check_window() -> None:
    # The window must build on a machine without a display, such as a CI
    # runner; a platform chosen by the caller is respected.
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from install_os_in_usb.gui import app as gui_app

    application = QApplication.instance() or QApplication(["install-os-in-usb"])
    gui_app.configure_application(application)
    if application.windowIcon().isNull():
        raise RuntimeError(translate("selftest", "the program icon was not loaded"))
    window = gui_app.MainWindow()
    try:
        _say(
            translate("selftest", "window: «{title}», {count} disk entries").format(
                title=window.windowTitle(), count=window.disk_combo.count()
            )
        )
    finally:
        window.close()
        window.deleteLater()


def run_self_test() -> int:
    """Run every check; 0 when all pass, 1 (with the traceback) otherwise."""
    from install_os_in_usb import __version__

    _say(
        translate("selftest", "install-os-in-usb {version}: self-test").format(
            version=__version__
        )
    )
    try:
        _check_modules()
        _check_modes()
        _check_translations()
        _check_window()
    except Exception:
        _say(traceback.format_exc().rstrip())
        _say(translate("selftest", "self-test FAILED"))
        return 1
    _say("OK")
    return 0
