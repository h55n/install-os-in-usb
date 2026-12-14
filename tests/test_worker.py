"""Tests for the background install worker.

``run()`` is called directly instead of through ``start()``: the logic is the
same and the test needs no running event loop.
"""

from __future__ import annotations

import pytest

from install_os_in_usb.backends.base import BackendError, InstallRequest
from install_os_in_usb.gui.worker import InstallWorker


class FakeBackend:
    def __init__(self, error: Exception | None = None, cancelled: bool = False) -> None:
        self.error = error
        self.cancelled = cancelled
        self.cancel_calls = 0
        self.seen: list[tuple[int | None, str]] = []

    def run(self, request, progress):
        if self.error is not None:
            raise self.error
        progress(50, "a metà")
        progress(None, "senza percentuale")
        progress(100, "fatto")
        return 0

    def cancel(self):
        self.cancel_calls += 1
        self.cancelled = True


@pytest.fixture
def request_obj(fake_iso):
    return InstallRequest(iso_path=fake_iso, disk_device="/dev/sdz")


def collect(worker: InstallWorker):
    percentages: list[int] = []
    messages: list[str] = []
    results: list[tuple[str, str]] = []
    worker.progress_changed.connect(percentages.append)
    worker.message.connect(messages.append)
    worker.finished_ok.connect(lambda t: results.append(("ok", t)))
    worker.failed.connect(lambda t: results.append(("ko", t)))
    return percentages, messages, results


def test_worker_emits_progress_and_success(qapp, request_obj):
    worker = InstallWorker(request_obj, backend=FakeBackend())
    percentages, messages, results = collect(worker)
    worker.run()
    assert percentages == [50, 100]
    assert "senza percentuale" in messages
    assert results == [("ok", results[0][1])]
    assert "Installazione completata" in results[0][1]


def test_worker_reports_a_backend_error(qapp, request_obj):
    worker = InstallWorker(request_obj, backend=FakeBackend(error=BackendError("disco occupato")))
    _, _, results = collect(worker)
    worker.run()
    assert results == [("ko", "disco occupato")]


def test_worker_reports_an_unexpected_error(qapp, request_obj):
    worker = InstallWorker(request_obj, backend=FakeBackend(error=ValueError("boom")))
    _, _, results = collect(worker)
    worker.run()
    assert results[0][0] == "ko"
    assert "imprevisto" in results[0][1]


def test_worker_reports_cancellation_rather_than_success(qapp, request_obj):
    backend = FakeBackend(cancelled=True)
    worker = InstallWorker(request_obj, backend=backend)
    _, _, results = collect(worker)
    worker.run()
    assert results[0][0] == "ko"
    assert "annullata" in results[0][1]


def test_worker_forwards_cancel_to_the_backend(qapp, request_obj):
    backend = FakeBackend()
    worker = InstallWorker(request_obj, backend=backend)
    worker.cancel()
    assert backend.cancel_calls == 1


def test_worker_cancel_tolerates_a_backend_without_cancel(qapp, request_obj):
    class Bare:
        def run(self, request, progress):
            return 0

    worker = InstallWorker(request_obj, backend=Bare())
    worker.cancel()  # must not raise


def test_worker_uses_the_vm_backend_by_default(qapp, request_obj):
    from install_os_in_usb.backends.vm import VmBackend

    assert isinstance(InstallWorker(request_obj).backend, VmBackend)


def test_worker_follows_the_mode_in_the_request(qapp, fake_iso):
    # The window sets the mode; the worker must not pin one engine.
    from install_os_in_usb.backends.base import InstallMode
    from install_os_in_usb.backends.linux_offline import LinuxOfflineBackend

    request = InstallRequest(
        iso_path=fake_iso, disk_device="/dev/sdz", mode=InstallMode.LINUX_OFFLINE
    )
    assert isinstance(InstallWorker(request).backend, LinuxOfflineBackend)
