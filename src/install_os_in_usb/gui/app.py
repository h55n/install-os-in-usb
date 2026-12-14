"""Main window (PySide6).

User-visible strings stay in Italian until v0.5 introduces translations.
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from install_os_in_usb import __version__
from install_os_in_usb.backends import vm
from install_os_in_usb.backends.base import BackendError, InstallMode, InstallRequest
from install_os_in_usb.core import disks, privileges
from install_os_in_usb.gui.worker import InstallWorker

CONFIRM_WORD = "CANCELLA"


class MainWindow(QMainWindow):
    """The single window of the application."""

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle(f"Install OS in USB {__version__}")
        self.resize(760, 620)
        self._worker: InstallWorker | None = None

        root = QWidget()
        layout = QVBoxLayout(root)
        self.setCentralWidget(root)

        layout.addLayout(self._build_iso_row())
        layout.addLayout(self._build_disk_row())
        layout.addLayout(self._build_mode_row())
        layout.addWidget(self._build_advanced_box())
        layout.addWidget(self._build_progress())
        layout.addWidget(self._build_log(), 1)
        layout.addLayout(self._build_action_row())

        warning = QLabel("\u26a0 Il disco selezionato verrà cancellato completamente.")
        warning.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(warning)

        self._refresh_disks()
        hint = privileges.privilege_hint()
        if hint:
            self._log(hint)

    # ------------------------------------------------------------------
    # Layout
    # ------------------------------------------------------------------
    def _build_iso_row(self) -> QHBoxLayout:
        row = QHBoxLayout()
        row.addWidget(QLabel("File ISO:"))
        self.iso_edit = QLineEdit()
        self.iso_edit.setPlaceholderText("Seleziona un file .iso")
        row.addWidget(self.iso_edit, 1)
        self.iso_btn = QPushButton("Sfoglia…")
        self.iso_btn.clicked.connect(self._choose_iso)
        row.addWidget(self.iso_btn)
        return row

    def _build_disk_row(self) -> QHBoxLayout:
        row = QHBoxLayout()
        row.addWidget(QLabel("Disco USB:"))
        self.disk_combo = QComboBox()
        row.addWidget(self.disk_combo, 1)
        self.refresh_btn = QPushButton("Aggiorna")
        self.refresh_btn.clicked.connect(self._refresh_disks)
        row.addWidget(self.refresh_btn)
        return row

    def _build_mode_row(self) -> QHBoxLayout:
        row = QHBoxLayout()
        row.addWidget(QLabel("Modalità:"))
        self.mode_combo = QComboBox()
        self.mode_combo.addItem("Macchina virtuale (qualsiasi ISO)", InstallMode.VM.value)
        self.mode_combo.addItem(
            "Offline Debian/Ubuntu (in sviluppo)", InstallMode.LINUX_OFFLINE.value
        )
        self.mode_combo.addItem(
            "Offline Windows (in sviluppo)", InstallMode.WINDOWS_OFFLINE.value
        )
        row.addWidget(self.mode_combo, 1)
        return row

    def _build_advanced_box(self) -> QGroupBox:
        self.advanced_box = QGroupBox("Opzioni avanzate")
        self.advanced_box.setCheckable(True)
        self.advanced_box.setChecked(False)
        form = QFormLayout(self.advanced_box)
        self.memory_spin = QSpinBox()
        self.memory_spin.setRange(vm.MIN_MEMORY_MB, vm.MAX_MEMORY_MB)
        self.memory_spin.setSingleStep(1024)
        self.memory_spin.setValue(4096)
        self.memory_spin.setSuffix(" MB")
        form.addRow("Memoria della macchina virtuale:", self.memory_spin)
        self.cpu_spin = QSpinBox()
        self.cpu_spin.setRange(vm.MIN_CPUS, vm.MAX_CPUS)
        self.cpu_spin.setValue(2)
        form.addRow("Processori virtuali:", self.cpu_spin)
        self.secure_boot_check = QCheckBox("Secure Boot (richiesto da Windows 11)")
        self.secure_boot_check.setChecked(False)
        self.secure_boot_check.setToolTip(
            "Usa un firmware UEFI con Secure Boot. Serve insieme al TPM 2.0 per "
            "installare Windows 11 senza il trucco del registro. Se il firmware "
            "non è installato, l'installazione si ferma subito con le istruzioni."
        )
        form.addRow(self.secure_boot_check)
        self.verbose_check = QCheckBox("Mostra l'output completo di QEMU nel registro")
        self.verbose_check.setChecked(True)
        form.addRow(self.verbose_check)
        return self.advanced_box

    def _build_progress(self) -> QProgressBar:
        self.progress = QProgressBar()
        self.progress.setValue(0)
        return self.progress

    def _build_log(self) -> QPlainTextEdit:
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        return self.log

    def _build_action_row(self) -> QHBoxLayout:
        row = QHBoxLayout()
        self.requirements_btn = QPushButton("Controlla requisiti")
        self.requirements_btn.clicked.connect(self._show_requirements)
        row.addWidget(self.requirements_btn)
        row.addStretch(1)
        self.cancel_btn = QPushButton("Annulla")
        self.cancel_btn.setEnabled(False)
        self.cancel_btn.clicked.connect(self._cancel)
        row.addWidget(self.cancel_btn)
        self.start_btn = QPushButton("Avvia installazione")
        self.start_btn.clicked.connect(self._start)
        row.addWidget(self.start_btn)
        return row

    # ------------------------------------------------------------------
    # State helpers
    # ------------------------------------------------------------------
    @property
    def running(self) -> bool:
        """True while an installation is in progress."""
        return self._worker is not None and self._worker.isRunning()

    def selected_disk(self) -> disks.Disk | None:
        """Return the drive selected in the combo box, if any."""
        data = self.disk_combo.currentData()
        return data if isinstance(data, disks.Disk) else None

    def build_request(self) -> InstallRequest:
        """Build an :class:`InstallRequest` from the current form values.

        Raises :class:`BackendError` with a user-facing message when the form
        is incomplete.
        """
        iso = self.iso_edit.text().strip()
        if not iso:
            raise BackendError("Seleziona prima un file ISO.")
        disk = self.selected_disk()
        if disk is None:
            raise BackendError("Seleziona un disco USB di destinazione.")
        mode = InstallMode(self.mode_combo.currentData())
        if mode is not InstallMode.VM:
            raise BackendError(
                "Questa modalità non è ancora disponibile. "
                "Usa «Macchina virtuale» finché non arriva la v0.2."
            )
        return InstallRequest(
            iso_path=iso,
            disk_device=disk.device,
            mode=mode,
            memory_mb=self.memory_spin.value(),
            cpus=self.cpu_spin.value(),
            secure_boot=self.secure_boot_check.isChecked(),
        )

    # ------------------------------------------------------------------
    # Slots
    # ------------------------------------------------------------------
    def _choose_iso(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Seleziona ISO", "", "Immagini ISO (*.iso)")
        if path:
            self.iso_edit.setText(path)
            self._log(f"ISO selezionata: {path}")

    def _refresh_disks(self) -> None:
        self.disk_combo.clear()
        found = disks.list_removable_disks()
        if not found:
            self.disk_combo.addItem("Nessun disco USB rilevato", None)
            self._log("Nessun disco USB rilevato. Collega il disco e premi «Aggiorna».")
            return
        for d in found:
            self.disk_combo.addItem(f"{d.device}  —  {d.model}  ({d.size_gb:.1f} GB)", d)
        self._log(f"Rilevati {len(found)} dischi USB.")

    def _show_requirements(self) -> None:
        lines = [
            f"{'✔' if r.found else '✘'}  {r.name}: {r.detail}"
            for r in vm.check_requirements()
        ]
        self._log("Requisiti della modalità macchina virtuale:")
        for line in lines:
            self._log(f"  {line}")
        QMessageBox.information(self, "Requisiti", "\n".join(lines))

    def _confirm_erase(self, disk: disks.Disk) -> bool:
        """Ask the user to type a word before the drive is erased."""
        text, ok = QInputDialogCompat.get_text(
            self,
            "Conferma cancellazione",
            f"Il disco {disk.device} ({disk.model}, {disk.size_gb:.1f} GB) verrà "
            f"cancellato completamente e tutti i dati andranno persi.\n\n"
            f"Scrivi {CONFIRM_WORD} per continuare:",
        )
        return ok and text.strip().upper() == CONFIRM_WORD

    def _start(self) -> None:
        if self.running:
            return
        try:
            request = self.build_request()
        except BackendError as exc:
            QMessageBox.warning(self, "Dati mancanti", str(exc))
            return
        disk = self.selected_disk()
        if disk is None or not self._confirm_erase(disk):
            self._log("Installazione annullata prima dell'avvio.")
            return

        self._set_running(True)
        self.progress.setValue(0)
        self._worker = InstallWorker(request)
        self._worker.progress_changed.connect(self.progress.setValue)
        self._worker.message.connect(self._on_message)
        self._worker.finished_ok.connect(self._on_success)
        self._worker.failed.connect(self._on_failure)
        self._worker.finished.connect(lambda: self._set_running(False))
        self._worker.start()

    def _cancel(self) -> None:
        if not self.running or self._worker is None:
            return
        answer = QMessageBox.question(
            self,
            "Annullare?",
            "Vuoi davvero interrompere l'installazione? "
            "Il disco resterà in uno stato non avviabile.",
        )
        if answer is QMessageBox.StandardButton.Yes:
            self._log("Richiesta di annullamento inviata…")
            self._worker.cancel()

    def _on_message(self, text: str) -> None:
        if text.startswith("QEMU: ") and not self.verbose_check.isChecked():
            return
        self._log(text)

    def _on_success(self, text: str) -> None:
        self.progress.setValue(100)
        self._log(text)
        QMessageBox.information(self, "Completato", text)

    def _on_failure(self, text: str) -> None:
        self._log(f"ERRORE: {text}")
        QMessageBox.critical(self, "Installazione non riuscita", text)

    # ------------------------------------------------------------------
    def _set_running(self, running: bool) -> None:
        self.start_btn.setEnabled(not running)
        self.cancel_btn.setEnabled(running)
        self.iso_btn.setEnabled(not running)
        self.iso_edit.setEnabled(not running)
        self.disk_combo.setEnabled(not running)
        self.refresh_btn.setEnabled(not running)
        self.mode_combo.setEnabled(not running)
        self.advanced_box.setEnabled(not running)

    def _log(self, text: str) -> None:
        self.log.appendPlainText(text)

    # ------------------------------------------------------------------
    def closeEvent(self, event: QCloseEvent) -> None:  # Qt naming, not ours
        """Refuse to close while a drive is being written to."""
        if not self.running:
            event.accept()
            return
        answer = QMessageBox.question(
            self,
            "Installazione in corso",
            "Un'installazione è ancora in corso. Chiudere adesso può lasciare "
            "il disco inutilizzabile.\n\nVuoi interrompere e uscire?",
        )
        if answer is QMessageBox.StandardButton.Yes and self._worker is not None:
            self._worker.cancel()
            self._worker.wait(15000)
            event.accept()
        else:
            event.ignore()


class QInputDialogCompat:
    """Thin wrapper around ``QInputDialog`` so tests can replace it."""

    @staticmethod
    def get_text(parent: QWidget, title: str, label: str) -> tuple[str, bool]:
        from PySide6.QtWidgets import QInputDialog

        return QInputDialog.getText(parent, title, label)


def run(argv: list[str]) -> int:
    app = QApplication(argv)
    app.setApplicationName("Install OS in USB")
    app.setApplicationVersion(__version__)
    win = MainWindow()
    win.show()
    return app.exec()
