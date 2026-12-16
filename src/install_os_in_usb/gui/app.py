"""Main window (PySide6).

User-visible strings stay in Italian until v0.5 introduces translations.
"""

from __future__ import annotations

import os

from PySide6.QtCore import Qt
from PySide6.QtGui import QCloseEvent, QIcon, QPixmap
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

from install_os_in_usb import __version__, resources
from install_os_in_usb.backends import registry, vm
from install_os_in_usb.backends.base import (
    OFFERED_LOCALES,
    OFFERED_TIME_ZONES,
    BackendError,
    InstallMode,
    InstallRequest,
    UserSettings,
)
from install_os_in_usb.core import disks, hostsettings, privileges, report
from install_os_in_usb.gui.worker import InstallWorker

CONFIRM_WORD = "CANCELLA"


class MainWindow(QMainWindow):
    """The single window of the application."""

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle(f"Install OS in USB {__version__} — BETA")
        self.resize(760, 620)
        self._worker: InstallWorker | None = None

        root = QWidget()
        layout = QVBoxLayout(root)
        self.setCentralWidget(root)

        layout.addWidget(self._build_beta_banner())
        layout.addLayout(self._build_iso_row())
        layout.addLayout(self._build_disk_row())
        layout.addLayout(self._build_mode_row())
        layout.addWidget(self._build_user_box())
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
    def _build_beta_banner(self) -> QLabel:
        """State plainly, before anything else, that this is a beta.

        The program erases a drive, so the user has to know what they are
        trusting it with before they pick one - not afterwards, in a README
        they may never open.
        """
        banner = QLabel(
            f"\u26a0  VERSIONE BETA {__version__} — software in sviluppo e in prova.\n"
            "Nessuno ha ancora avviato su un PC una chiavetta prodotta da questo "
            "programma: usa solo dischi e dati che puoi permetterti di perdere, e "
            "tieni una copia di sicurezza."
        )
        banner.setWordWrap(True)
        banner.setAlignment(Qt.AlignmentFlag.AlignCenter)
        banner.setStyleSheet(
            "QLabel {"
            " background-color: #8a6d00;"
            " color: #ffffff;"
            " border-radius: 4px;"
            " padding: 8px;"
            " font-weight: bold;"
            "}"
        )
        self.beta_banner = banner
        return banner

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
            "Offline Debian/Ubuntu (senza macchina virtuale)", InstallMode.LINUX_OFFLINE.value
        )
        self.mode_combo.addItem(
            "Offline Windows (senza macchina virtuale, da Windows)",
            InstallMode.WINDOWS_OFFLINE.value,
        )
        self.mode_combo.currentIndexChanged.connect(self._on_mode_changed)
        row.addWidget(self.mode_combo, 1)
        return row

    def _build_user_box(self) -> QGroupBox:
        """Account and locale settings, used only by the offline modes.

        VM mode hides this: the distribution's own installer asks these
        questions itself, so showing them twice would be a lie about which
        answer wins.
        """
        self.user_box = QGroupBox("Impostazioni del sistema installato")
        form = QFormLayout(self.user_box)
        self.full_name_edit = QLineEdit()
        self.full_name_edit.setPlaceholderText("Mario Rossi")
        form.addRow("Nome e cognome:", self.full_name_edit)
        self.username_edit = QLineEdit()
        self.username_edit.setPlaceholderText("mario")
        form.addRow("Nome utente:", self.username_edit)
        self.password_edit = QLineEdit()
        self.password_edit.setEchoMode(QLineEdit.EchoMode.Password)
        form.addRow("Password:", self.password_edit)
        self.show_password_check = QCheckBox("Mostra la password")
        self.show_password_check.toggled.connect(self._on_show_password)
        form.addRow(self.show_password_check)
        self.hostname_edit = QLineEdit()
        self.hostname_edit.setPlaceholderText(
            "se vuoto: il nome utente (con Windows: nomeutente-PC)"
        )
        form.addRow("Nome del computer:", self.hostname_edit)
        self.locale_combo = QComboBox()
        self.locale_combo.setEditable(True)
        self.locale_combo.addItems(OFFERED_LOCALES)
        self._start_from(self.locale_combo, hostsettings.locale_name())
        form.addRow("Lingua del sistema:", self.locale_combo)
        self.timezone_combo = QComboBox()
        self.timezone_combo.setEditable(True)
        self.timezone_combo.addItems(OFFERED_TIME_ZONES)
        self._start_from(self.timezone_combo, hostsettings.time_zone())
        self.timezone_combo.setToolTip(
            "Scegli dall'elenco o scrivi qualsiasi fuso nella forma Continente/Città, "
            "per esempio Asia/Kolkata o America/Mexico_City."
        )
        form.addRow("Fuso orario:", self.timezone_combo)
        # Offline Windows only: which edition of install.wim/esd to apply.
        self.edition_edit = QLineEdit()
        self.edition_edit.setPlaceholderText("Pro, se c'è (altrimenti la prima)")
        self.edition_edit.setToolTip(
            "Il nome, o parte del nome, dell'edizione da installare: Pro, Home, "
            "Education… Il registro elenca le edizioni della ISO se il nome non c'è."
        )
        form.addRow("Edizione di Windows:", self.edition_edit)
        self.user_form = form
        form.setRowVisible(self.edition_edit, False)
        self.user_box.setVisible(False)
        return self.user_box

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
        self.save_log_btn = QPushButton("Salva registro…")
        self.save_log_btn.setToolTip(
            "Salva il registro in un file da allegare a una segnalazione."
        )
        self.save_log_btn.clicked.connect(self._save_log)
        row.addWidget(self.save_log_btn)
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
        if not registry.is_available(mode):
            # The registry owns the message, so it names the mode and the
            # version that will bring it.
            registry.backend_for(mode)
        problem = registry.host_problem(mode)
        if problem:
            raise BackendError(problem)
        if not os.path.isfile(iso):
            raise BackendError(f"File ISO non trovato: {iso}")
        # Both checks run before the confirmation dialog, while nothing has
        # been touched: afterwards the drive would already be gone.
        disks.check_capacity(os.path.getsize(iso), disk, mode)
        disks.check_not_source(iso, disk)
        return InstallRequest(
            iso_path=iso,
            disk_device=disk.device,
            mode=mode,
            memory_mb=self.memory_spin.value(),
            cpus=self.cpu_spin.value(),
            secure_boot=self.secure_boot_check.isChecked(),
            user=self.build_user_settings(mode),
            expected_disk=disk.identity(),
            windows_edition=(
                self.edition_edit.text().strip()
                if mode is InstallMode.WINDOWS_OFFLINE
                else ""
            ),
        )

    @staticmethod
    def _start_from(combo: QComboBox, value: str) -> None:
        """Select this machine's own setting, adding it when the list lacks it.

        An empty ``value`` (it could not be told) leaves the first entry.
        """
        if not value:
            return
        if combo.findText(value) < 0:
            combo.insertItem(0, value)
        combo.setCurrentText(value)

    def build_user_settings(self, mode: InstallMode) -> UserSettings:
        """Collect the account settings the offline modes need.

        VM mode returns the defaults untouched: its installer asks these
        questions itself and ignores whatever is in this form.
        """
        if mode is InstallMode.VM:
            return UserSettings()
        username = self.username_edit.text().strip()
        if not username:
            raise BackendError(
                "La modalità offline crea l'account al posto tuo: "
                "scrivi il nome utente."
            )
        if not self.password_edit.text():
            # useradd without a password leaves the account locked, so the
            # drive would boot to a login nobody can get through.
            raise BackendError(
                "Scrivi una password: senza, l'account verrebbe creato bloccato "
                "e non potresti accedere al sistema installato."
            )
        return UserSettings(
            full_name=self.full_name_edit.text().strip(),
            username=username,
            password=self.password_edit.text(),
            hostname=self.hostname_edit.text().strip(),
            locale=self.locale_combo.currentText().strip() or UserSettings().locale,
            timezone=self.timezone_combo.currentText().strip() or UserSettings().timezone,
        )

    # ------------------------------------------------------------------
    # Slots
    # ------------------------------------------------------------------
    def _on_mode_changed(self) -> None:
        """Show only the settings the selected mode actually uses."""
        mode = InstallMode(self.mode_combo.currentData())
        offline = mode is not InstallMode.VM
        self.user_box.setVisible(offline)
        self.user_form.setRowVisible(self.edition_edit, mode is InstallMode.WINDOWS_OFFLINE)
        self.advanced_box.setVisible(not offline)
        if not registry.is_available(mode):
            try:
                registry.backend_for(mode)
            except BackendError as exc:
                self._log(str(exc))

    def _on_show_password(self, shown: bool) -> None:
        self.password_edit.setEchoMode(
            QLineEdit.EchoMode.Normal if shown else QLineEdit.EchoMode.Password
        )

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
        mode = InstallMode(self.mode_combo.currentData())
        requirements = registry.check_requirements(mode)
        if not requirements:
            self._log(f"Nessun requisito da controllare per «{self.mode_combo.currentText()}».")
            QMessageBox.information(
                self, "Requisiti", "Questa modalità non è ancora disponibile."
            )
            return
        lines = [f"{'✔' if r.found else '✘'}  {r.name}: {r.detail}" for r in requirements]
        self._log(f"Requisiti della modalità «{self.mode_combo.currentText()}»:")
        for line in lines:
            self._log(f"  {line}")
        QMessageBox.information(self, "Requisiti", "\n".join(lines))

    def log_report(self) -> str:
        """The log with the header a bug report needs (see ``core/report.py``)."""
        mode = InstallMode(self.mode_combo.currentData())
        disk = self.selected_disk()
        context = report.ReportContext(
            version=__version__,
            mode=self.mode_combo.currentText(),
            requirements=tuple(registry.check_requirements(mode)),
            iso_path=self.iso_edit.text().strip(),
            device=f"{disk.device} ({disk.model}, {disk.size_gb:.1f} GB)" if disk else "",
            qemu=report.qemu_version(vm.qemu_binary()),
        )
        return report.build_report(self.log.toPlainText(), context)

    def _save_log(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self,
            "Salva registro",
            os.path.join(os.path.expanduser("~"), report.default_log_name()),
            "Registro (*.log);;Tutti i file (*)",
        )
        if not path:
            return
        try:
            report.save_report(path, self.log_report())
        except OSError as exc:
            QMessageBox.warning(self, "Registro non salvato", f"Impossibile salvare {path}: {exc}")
            return
        self._log(f"Registro salvato in {path}.")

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
        self.user_box.setEnabled(not running)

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


def application_icon() -> QIcon:
    """The program's icon, read from the package so every build carries it."""
    pixmap = QPixmap()
    pixmap.loadFromData(resources.read_bytes(resources.ICON_PNG), "PNG")
    return QIcon(pixmap)


def configure_application(app: QApplication) -> None:
    """Name, version, icon and desktop-entry id shared by every window.

    The desktop-entry id lets Wayland compositors and Linux docks match the
    window to the installed launcher and its icon.
    """
    app.setApplicationName("Install OS in USB")
    app.setApplicationVersion(__version__)
    app.setDesktopFileName(resources.APP_ID)
    app.setWindowIcon(application_icon())


def run(argv: list[str]) -> int:
    app = QApplication(argv)
    configure_application(app)
    win = MainWindow()
    win.show()
    return app.exec()
