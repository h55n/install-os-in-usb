"""Background worker that keeps the interface responsive during an install.

The backends block for as long as the installation takes, so they run in a
``QThread`` and report back through signals.  Qt delivers queued signals on the
GUI thread, so the window never touches backend state directly.
"""

from __future__ import annotations

from PySide6.QtCore import QThread, Signal

from install_os_in_usb.backends import registry
from install_os_in_usb.backends.base import BackendError, InstallRequest
from install_os_in_usb.core.i18n import translate


class InstallWorker(QThread):
    """Run one installation request and emit progress, messages and the result."""

    progress_changed = Signal(int)
    message = Signal(str)
    finished_ok = Signal(str)
    failed = Signal(str)

    def __init__(self, request: InstallRequest, backend: object | None = None) -> None:
        super().__init__()
        self._request = request
        # The engine follows the mode in the request; tests pass their own.
        self._backend = backend if backend is not None else registry.backend_for(request.mode)

    # ------------------------------------------------------------------
    @property
    def backend(self) -> object:
        return self._backend

    def cancel(self) -> None:
        """Ask the backend to stop; the thread finishes on its own afterwards."""
        cancel = getattr(self._backend, "cancel", None)
        if callable(cancel):
            cancel()

    # ------------------------------------------------------------------
    def _report(self, percent: int | None, text: str) -> None:
        if percent is not None:
            self.progress_changed.emit(percent)
        if text:
            self.message.emit(text)

    def run(self) -> None:
        """QThread entry point: never let an exception escape the thread."""
        try:
            self._backend.run(self._request, self._report)  # type: ignore[attr-defined]
        except BackendError as exc:
            self.failed.emit(str(exc))
            return
        except Exception as exc:  # a thread must not die silently
            self.failed.emit(
                translate("InstallWorker", "Unexpected error: {error}").format(error=exc)
            )
            return
        if getattr(self._backend, "cancelled", False):
            self.failed.emit(translate("InstallWorker", "Installation cancelled by the user."))
            return
        self.finished_ok.emit(
            translate(
                "InstallWorker",
                "Installation complete. You can unplug the drive and try it on another PC.",
            )
        )
