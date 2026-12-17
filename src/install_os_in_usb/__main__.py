"""Application entry point.

With no options the window opens.  Two options exist for packaging and bug
reports, and both are handled before Qt is imported where they can be:

* ``--version`` prints the version and exits;
* ``--self-test`` loads every module, builds the window without showing it and
  exits 0 when everything works.  The package builds run it against the
  finished AppImage, ``.deb`` and Windows executable.

Any other argument is passed to Qt unchanged (``-platform``, ``-style``, ...).
"""

import sys

USAGE = """\
Uso: install-os-in-usb [--version | --self-test | --help]

Senza opzioni si apre la finestra del programma.

  --version    mostra la versione ed esce
  --self-test  carica tutti i moduli e costruisce la finestra senza mostrarla;
               esce con 0 se tutto funziona
  --help       mostra questo messaggio
"""


def _tolerant_stdout() -> None:
    """Never fail on a character the console cannot show.

    A Windows console on a legacy code page cannot encode «» or —; the output
    is informative, so an unknown character becomes ``?`` rather than an
    exception.  A windowed Windows build started without redirected output
    has no stdout at all (``None``): ``print`` then writes nothing, and the
    exit code still tells the result.
    """
    reconfigure = getattr(sys.stdout, "reconfigure", None)
    if reconfigure is not None:
        reconfigure(errors="replace")


def main(argv: list[str] | None = None) -> int:
    args = sys.argv if argv is None else argv
    options = args[1:]

    from install_os_in_usb.core import i18n

    i18n.install()
    if options:
        _tolerant_stdout()
    if "--help" in options or "-h" in options:
        print(USAGE, end="")
        return 0
    if "--version" in options:
        from install_os_in_usb import __version__

        print(f"install-os-in-usb {__version__}")
        return 0
    if "--self-test" in options:
        from install_os_in_usb.selftest import run_self_test

        return run_self_test()

    from install_os_in_usb.gui.app import run

    return run(args)


if __name__ == "__main__":
    raise SystemExit(main())
