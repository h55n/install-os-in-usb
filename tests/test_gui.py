"""Tests for the main window.

The window is built on Qt's offscreen platform, so these run on headless CI.
Disk detection is faked: no test ever looks at real hardware.
"""

from __future__ import annotations

import pytest

from install_os_in_usb.backends.base import (
    OFFERED_LOCALES,
    OFFERED_TIME_ZONES,
    BackendError,
    InstallMode,
)
from install_os_in_usb.core.disks import Disk
from install_os_in_usb.gui import app as gui_app

FAKE_DISK = Disk(device="/dev/sdz", model="Test Drive", size_gb=64.0, removable=True)


@pytest.fixture
def window(qapp, monkeypatch):
    monkeypatch.setattr(gui_app.disks, "list_removable_disks", lambda: [FAKE_DISK])
    monkeypatch.setattr(gui_app.disks, "disks_holding", lambda path: set())
    monkeypatch.setattr(gui_app.registry, "host_problem", lambda mode: "")
    monkeypatch.setattr(gui_app.privileges, "privilege_hint", lambda: "")
    # The form starts from this machine's settings; the tests from fixed ones.
    monkeypatch.setattr(gui_app.hostsettings, "time_zone", lambda: "")
    monkeypatch.setattr(gui_app.hostsettings, "locale_name", lambda: "")
    win = gui_app.MainWindow()
    yield win
    win.close()
    win.deleteLater()


@pytest.fixture
def empty_window(qapp, monkeypatch):
    monkeypatch.setattr(gui_app.disks, "list_removable_disks", list)
    monkeypatch.setattr(gui_app.privileges, "privilege_hint", lambda: "")
    # The form starts from this machine's settings; the tests from fixed ones.
    monkeypatch.setattr(gui_app.hostsettings, "time_zone", lambda: "")
    monkeypatch.setattr(gui_app.hostsettings, "locale_name", lambda: "")
    win = gui_app.MainWindow()
    yield win
    win.close()
    win.deleteLater()


# ----------------------------------------------------------------------
def test_the_window_lists_the_detected_drive(window):
    assert window.disk_combo.count() == 1
    assert window.selected_disk() == FAKE_DISK


def test_an_empty_system_shows_a_placeholder(empty_window):
    assert empty_window.disk_combo.count() == 1
    assert empty_window.selected_disk() is None


def test_the_window_says_it_is_a_beta_before_anything_else(window):
    # The program erases a drive: the user has to know what they are trusting
    # it with before they pick one, not afterwards in a README.
    text = window.beta_banner.text()
    assert "BETA" in text
    assert gui_app.__version__ in text
    # What the banner has to convey, rather than the words it uses to do it:
    # that data can be lost, and to keep a backup.  Pinning a phrase made this
    # test fail when the warning was updated to say something truer.
    assert "perdere" in text and "copia di sicurezza" in text
    assert window.beta_banner.isVisibleTo(window) is True
    assert "BETA" in window.windowTitle()


def test_vm_mode_is_the_default(window):
    assert window.mode_combo.currentData() == InstallMode.VM.value


def test_advanced_options_start_collapsed(window):
    assert window.advanced_box.isChecked() is False
    assert window.memory_spin.value() >= gui_app.vm.MIN_MEMORY_MB


def test_the_memory_spin_box_cannot_leave_the_supported_range(window):
    window.memory_spin.setValue(10)
    assert window.memory_spin.value() == gui_app.vm.MIN_MEMORY_MB
    window.memory_spin.setValue(10**9)
    assert window.memory_spin.value() == gui_app.vm.MAX_MEMORY_MB


# ----------------------------------------------------------------------
def test_build_request_needs_an_iso(window):
    with pytest.raises(BackendError, match="ISO"):
        window.build_request()


def test_build_request_needs_a_drive(empty_window, fake_iso):
    empty_window.iso_edit.setText(fake_iso)
    with pytest.raises(BackendError, match="disco"):
        empty_window.build_request()


def select_mode(window, mode: InstallMode) -> None:
    window.mode_combo.setCurrentIndex(window.mode_combo.findData(mode.value))


def fill_offline_form(window, **overrides) -> None:
    """Fill the account form with values that pass validation."""
    values = {
        "full_name": "Mario Rossi",
        "username": "mario",
        "password": "segreta",
        "hostname": "chiavetta",
    }
    values.update(overrides)
    window.full_name_edit.setText(values["full_name"])
    window.username_edit.setText(values["username"])
    window.password_edit.setText(values["password"])
    window.hostname_edit.setText(values["hostname"])


def test_build_request_rejects_a_mode_that_has_no_engine(window, fake_iso, monkeypatch):
    engines = dict(gui_app.registry._ENGINES)
    engines[InstallMode.WINDOWS_OFFLINE] = None
    monkeypatch.setattr(gui_app.registry, "_ENGINES", engines)
    window.iso_edit.setText(fake_iso)
    select_mode(window, InstallMode.WINDOWS_OFFLINE)
    with pytest.raises(BackendError, match="non è ancora disponibile"):
        window.build_request()


# ----------------------------------------------------------------------
# Offline Windows mode (v0.3)
# ----------------------------------------------------------------------
def test_offline_windows_mode_is_offered(window):
    index = window.mode_combo.findData(InstallMode.WINDOWS_OFFLINE.value)
    assert index >= 0
    assert "non ancora pronta" not in window.mode_combo.itemText(index)


def test_the_edition_field_appears_only_for_offline_windows(window):
    form = window.user_form
    select_mode(window, InstallMode.LINUX_OFFLINE)
    assert form.isRowVisible(window.edition_edit) is False
    select_mode(window, InstallMode.WINDOWS_OFFLINE)
    assert window.user_box.isVisibleTo(window) is True
    assert form.isRowVisible(window.edition_edit) is True
    select_mode(window, InstallMode.VM)
    assert form.isRowVisible(window.edition_edit) is False


def test_offline_windows_builds_a_request_with_account_and_edition(window, fake_iso):
    window.iso_edit.setText(fake_iso)
    select_mode(window, InstallMode.WINDOWS_OFFLINE)
    fill_offline_form(window, username="Mario")
    window.edition_edit.setText(" Home ")
    request = window.build_request()
    assert request.mode is InstallMode.WINDOWS_OFFLINE
    assert request.user.username == "Mario"
    assert request.windows_edition == "Home"


def test_other_modes_never_carry_an_edition(window, fake_iso):
    window.iso_edit.setText(fake_iso)
    window.edition_edit.setText("Home")
    select_mode(window, InstallMode.LINUX_OFFLINE)
    fill_offline_form(window)
    assert window.build_request().windows_edition == ""


# ----------------------------------------------------------------------
# Offline Debian/Ubuntu mode (#14)
# ----------------------------------------------------------------------
def test_the_account_form_is_hidden_in_vm_mode(window):
    # The distribution's own installer asks these questions itself, so showing
    # the form here would be a lie about which answer wins.
    assert window.user_box.isVisibleTo(window) is False
    assert window.advanced_box.isVisibleTo(window) is True


def test_the_account_form_appears_in_offline_mode(window):
    select_mode(window, InstallMode.LINUX_OFFLINE)
    assert window.user_box.isVisibleTo(window) is True
    # Memory and CPU count belong to the virtual machine, which is not used.
    assert window.advanced_box.isVisibleTo(window) is False


def test_offline_mode_builds_a_request_with_the_account(window, fake_iso):
    window.iso_edit.setText(fake_iso)
    select_mode(window, InstallMode.LINUX_OFFLINE)
    fill_offline_form(window)
    window.locale_combo.setCurrentText("en_GB.UTF-8")
    window.timezone_combo.setCurrentText("Europe/London")
    request = window.build_request()
    assert request.mode is InstallMode.LINUX_OFFLINE
    assert request.user.username == "mario"
    assert request.user.full_name == "Mario Rossi"
    assert request.user.password == "segreta"
    assert request.user.hostname == "chiavetta"
    assert request.user.locale == "en_GB.UTF-8"
    assert request.user.timezone == "Europe/London"


def test_the_form_shows_the_lists_the_backends_are_tested_against(window):
    # One list, read by the form and by the tests of both offline backends:
    # the form cannot offer something a backend then refuses.
    zones = window.timezone_combo
    assert [zones.itemText(i) for i in range(zones.count())] == list(OFFERED_TIME_ZONES)
    locales = window.locale_combo
    assert [locales.itemText(i) for i in range(locales.count())] == list(OFFERED_LOCALES)
    assert zones.currentText() == "Europe/Rome" and locales.currentText() == "it_IT.UTF-8"
    assert {"Asia/Kolkata", "America/Mexico_City", "Africa/Johannesburg"} <= set(
        OFFERED_TIME_ZONES
    )


def test_every_item_the_form_offers_is_one_the_program_can_translate(window):
    # Read from the widgets, so the form and the table cannot drift apart.
    from install_os_in_usb.backends import unattend

    zones, locales = window.timezone_combo, window.locale_combo
    for index in range(zones.count()):
        unattend.windows_time_zone(zones.itemText(index))  # must not raise
    for index in range(locales.count()):
        unattend.windows_language(locales.itemText(index))  # must not raise
    assert zones.count() > 40 and locales.count() > 15
    assert zones.isEditable() and locales.isEditable()


def test_the_form_starts_from_this_machines_own_settings(qapp, monkeypatch):
    monkeypatch.setattr(gui_app.disks, "list_removable_disks", lambda: [FAKE_DISK])
    monkeypatch.setattr(gui_app.privileges, "privilege_hint", lambda: "")
    monkeypatch.setattr(gui_app.hostsettings, "time_zone", lambda: "Asia/Kolkata")
    monkeypatch.setattr(gui_app.hostsettings, "locale_name", lambda: "hi_IN.UTF-8")
    win = gui_app.MainWindow()
    try:
        assert win.timezone_combo.currentText() == "Asia/Kolkata"
        assert win.locale_combo.currentText() == "hi_IN.UTF-8"
        # Both were in the lists already: nothing was added twice.
        assert win.timezone_combo.count() == len(OFFERED_TIME_ZONES)
        assert win.locale_combo.count() == len(OFFERED_LOCALES)
    finally:
        win.close()


def test_a_locale_spelt_another_way_selects_the_entry_the_list_has(qapp, monkeypatch):
    monkeypatch.setattr(gui_app.disks, "list_removable_disks", lambda: [FAKE_DISK])
    monkeypatch.setattr(gui_app.privileges, "privilege_hint", lambda: "")
    monkeypatch.setattr(gui_app.hostsettings, "time_zone", lambda: "")
    monkeypatch.setattr(gui_app.hostsettings.platform, "system", lambda: "Linux")
    for variable in ("LC_ALL", "LC_MESSAGES"):
        monkeypatch.delenv(variable, raising=False)
    monkeypatch.setenv("LANG", "it_IT.utf8")
    win = gui_app.MainWindow()
    try:
        assert win.locale_combo.currentText() == "it_IT.UTF-8"
        assert win.locale_combo.count() == len(OFFERED_LOCALES)
    finally:
        win.close()


def test_a_setting_the_lists_do_not_have_is_added_and_selected(qapp, monkeypatch):
    monkeypatch.setattr(gui_app.disks, "list_removable_disks", lambda: [FAKE_DISK])
    monkeypatch.setattr(gui_app.privileges, "privilege_hint", lambda: "")
    monkeypatch.setattr(gui_app.hostsettings, "time_zone", lambda: "Asia/Kathmandu")
    monkeypatch.setattr(gui_app.hostsettings, "locale_name", lambda: "ne_NP.UTF-8")
    win = gui_app.MainWindow()
    try:
        assert win.timezone_combo.currentText() == "Asia/Kathmandu"
        assert win.timezone_combo.itemText(0) == "Asia/Kathmandu"
        assert win.timezone_combo.count() == len(OFFERED_TIME_ZONES) + 1
        assert win.locale_combo.currentText() == "ne_NP.UTF-8"
    finally:
        win.close()


def test_a_time_zone_that_is_not_in_the_list_can_still_be_typed(window, fake_iso):
    window.iso_edit.setText(fake_iso)
    select_mode(window, InstallMode.LINUX_OFFLINE)
    fill_offline_form(window)
    window.timezone_combo.setCurrentText("Asia/Kathmandu")
    assert window.build_request().user.timezone == "Asia/Kathmandu"


def test_offline_mode_needs_a_username(window, fake_iso):
    window.iso_edit.setText(fake_iso)
    select_mode(window, InstallMode.LINUX_OFFLINE)
    fill_offline_form(window, username="")
    with pytest.raises(BackendError, match="nome utente"):
        window.build_request()


def test_offline_mode_needs_a_password(window, fake_iso):
    # useradd with no password leaves the account locked, so the drive would
    # boot to a login nobody can get through.
    window.iso_edit.setText(fake_iso)
    select_mode(window, InstallMode.LINUX_OFFLINE)
    fill_offline_form(window, password="")
    with pytest.raises(BackendError, match="password"):
        window.build_request()


def test_vm_mode_ignores_the_account_form(window, fake_iso):
    window.iso_edit.setText(fake_iso)
    select_mode(window, InstallMode.LINUX_OFFLINE)
    fill_offline_form(window)
    select_mode(window, InstallMode.VM)
    request = window.build_request()
    assert request.user.username == ""
    assert request.user.password == ""


def test_the_password_is_hidden_until_the_user_asks(window):
    select_mode(window, InstallMode.LINUX_OFFLINE)
    assert window.password_edit.echoMode() == gui_app.QLineEdit.EchoMode.Password
    window.show_password_check.setChecked(True)
    assert window.password_edit.echoMode() == gui_app.QLineEdit.EchoMode.Normal
    window.show_password_check.setChecked(False)
    assert window.password_edit.echoMode() == gui_app.QLineEdit.EchoMode.Password


def test_build_request_collects_the_form(window, fake_iso):
    window.iso_edit.setText(fake_iso)
    window.memory_spin.setValue(8192)
    window.cpu_spin.setValue(4)
    request = window.build_request()
    assert request.iso_path == fake_iso
    assert request.disk_device == "/dev/sdz"
    assert request.memory_mb == 8192
    assert request.cpus == 4
    assert request.mode is InstallMode.VM


def test_secure_boot_is_off_unless_the_user_asks_for_it(window, fake_iso):
    # Secure Boot changes the machine type, so it is never turned on silently.
    window.iso_edit.setText(fake_iso)
    assert window.secure_boot_check.isChecked() is False
    assert window.build_request().secure_boot is False


def test_build_request_carries_the_secure_boot_choice(window, fake_iso):
    window.iso_edit.setText(fake_iso)
    window.secure_boot_check.setChecked(True)
    assert window.build_request().secure_boot is True


def test_build_request_trims_the_iso_path(window, fake_iso):
    window.iso_edit.setText(f"  {fake_iso}  ")
    assert window.build_request().iso_path == fake_iso


# ----------------------------------------------------------------------
def test_an_install_does_not_start_without_confirmation(window, fake_iso, monkeypatch):
    monkeypatch.setattr(
        gui_app.QInputDialogCompat, "get_text", staticmethod(lambda *a: ("", False))
    )
    window.iso_edit.setText(fake_iso)
    window._start()
    assert not window.running


def test_the_confirmation_needs_the_exact_word(window, monkeypatch):
    monkeypatch.setattr(
        gui_app.QInputDialogCompat, "get_text", staticmethod(lambda *a: ("si", True))
    )
    assert window._confirm_erase(FAKE_DISK) is False
    monkeypatch.setattr(
        gui_app.QInputDialogCompat,
        "get_text",
        staticmethod(lambda *a: (f" {gui_app.CONFIRM_WORD.lower()} ", True)),
    )
    assert window._confirm_erase(FAKE_DISK) is True


# ----------------------------------------------------------------------
def test_running_controls_are_locked_and_released(window):
    window._set_running(True)
    assert window.start_btn.isEnabled() is False
    assert window.cancel_btn.isEnabled() is True
    assert window.disk_combo.isEnabled() is False
    window._set_running(False)
    assert window.start_btn.isEnabled() is True
    assert window.cancel_btn.isEnabled() is False


def test_quiet_mode_hides_the_qemu_output(window):
    window.verbose_check.setChecked(False)
    window._on_message("QEMU: riga rumorosa")
    window._on_message("Avvio della macchina virtuale…")
    text = window.log.toPlainText()
    assert "rumorosa" not in text
    assert "Avvio della macchina virtuale" in text


def test_verbose_mode_shows_the_qemu_output(window):
    window.verbose_check.setChecked(True)
    window._on_message("QEMU: riga utile")
    assert "riga utile" in window.log.toPlainText()


def test_failures_are_written_to_the_log(window, monkeypatch):
    monkeypatch.setattr(gui_app.QMessageBox, "critical", staticmethod(lambda *a, **k: None))
    window._on_failure("disco occupato")
    assert "ERRORE: disco occupato" in window.log.toPlainText()


def test_success_fills_the_progress_bar(window, monkeypatch):
    monkeypatch.setattr(gui_app.QMessageBox, "information", staticmethod(lambda *a, **k: None))
    window._on_success("tutto a posto")
    assert window.progress.value() == 100


def test_the_requirements_button_writes_a_report(window, monkeypatch):
    monkeypatch.setattr(gui_app.QMessageBox, "information", staticmethod(lambda *a, **k: None))
    window._show_requirements()
    assert "QEMU" in window.log.toPlainText()


def test_cancel_without_a_running_install_does_nothing(window):
    window._cancel()  # must not raise


def test_the_window_closes_when_idle(window):
    from PySide6.QtGui import QCloseEvent

    event = QCloseEvent()
    window.closeEvent(event)
    assert event.isAccepted()


# ----------------------------------------------------------------------
# Disk safety, checked before the confirmation dialog (#3)
# ----------------------------------------------------------------------
def use_disk(window, disk: Disk) -> None:
    window.disk_combo.clear()
    window.disk_combo.addItem(disk.device, disk)


def test_build_request_refuses_a_drive_too_small_for_the_iso(window, tmp_path):
    iso = tmp_path / "big.iso"
    with open(iso, "wb") as handle:
        handle.truncate(6 * 10**9)  # sparse: no real 6 GB on disk
    window.iso_edit.setText(str(iso))
    use_disk(window, Disk(device="/dev/sdz", model="Piccola", size_gb=8.0, removable=True,
                          size_bytes=8 * 10**9))
    with pytest.raises(BackendError, match="servono almeno 18 GB, il disco ne ha 8"):
        window.build_request()


def test_build_request_refuses_the_drive_the_iso_is_on(window, fake_iso, monkeypatch):
    window.iso_edit.setText(fake_iso)
    monkeypatch.setattr(gui_app.disks, "disks_holding", lambda path: {"/dev/sdz"})
    with pytest.raises(BackendError, match="ISO si trova proprio sul disco"):
        window.build_request()


def test_build_request_reports_a_missing_iso_file(window, tmp_path):
    window.iso_edit.setText(str(tmp_path / "sparita.iso"))
    with pytest.raises(BackendError, match="File ISO non trovato"):
        window.build_request()


def test_build_request_remembers_which_drive_was_confirmed(window, fake_iso):
    window.iso_edit.setText(fake_iso)
    assert window.build_request().expected_disk == FAKE_DISK.identity()


def test_a_too_small_drive_never_reaches_the_confirmation(window, tmp_path, monkeypatch):
    asked: list[str] = []
    monkeypatch.setattr(
        gui_app.QInputDialogCompat,
        "get_text",
        staticmethod(lambda *a: asked.append("asked") or (gui_app.CONFIRM_WORD, True)),
    )
    monkeypatch.setattr(gui_app.QMessageBox, "warning", staticmethod(lambda *a, **k: None))
    iso = tmp_path / "big.iso"
    with open(iso, "wb") as handle:
        handle.truncate(6 * 10**9)
    window.iso_edit.setText(str(iso))
    use_disk(window, Disk(device="/dev/sdz", model="Piccola", size_gb=8.0, removable=True))
    window._start()
    assert asked == []
    assert not window.running


# ----------------------------------------------------------------------
# Save log (#4)
# ----------------------------------------------------------------------
def test_the_save_log_button_sits_next_to_the_requirements(window):
    assert window.save_log_btn.text() == "Salva registro…"
    assert window.save_log_btn.isEnabled()


def test_saving_the_log_writes_header_and_log(window, tmp_path, monkeypatch):
    target = tmp_path / "registro.log"
    monkeypatch.setattr(gui_app.vm, "qemu_binary", lambda: None)
    monkeypatch.setattr(
        gui_app.QFileDialog,
        "getSaveFileName",
        staticmethod(lambda *a, **k: (str(target), "")),
    )
    window._log("riga di prova")
    window._save_log()
    text = target.read_text(encoding="utf-8")
    assert f"Versione: {gui_app.__version__}" in text
    assert "riga di prova" in text
    assert "Disco: /dev/sdz" in text
    assert "Registro salvato" in window.log.toPlainText()


def test_cancelling_the_save_dialog_writes_nothing(window, tmp_path, monkeypatch):
    monkeypatch.setattr(
        gui_app.QFileDialog, "getSaveFileName", staticmethod(lambda *a, **k: ("", ""))
    )
    window._save_log()
    assert "Registro salvato" not in window.log.toPlainText()


def test_a_failed_save_is_reported(window, tmp_path, monkeypatch):
    warnings: list[str] = []
    monkeypatch.setattr(gui_app.vm, "qemu_binary", lambda: None)
    monkeypatch.setattr(
        gui_app.QFileDialog,
        "getSaveFileName",
        staticmethod(lambda *a, **k: (str(tmp_path / "manca" / "registro.log"), "")),
    )
    monkeypatch.setattr(
        gui_app.QMessageBox, "warning", staticmethod(lambda *a, **k: warnings.append(a[2]))
    )
    window._save_log()
    assert warnings
    assert "Impossibile salvare" in warnings[0]


def test_a_mode_this_machine_cannot_run_is_refused_before_confirmation(
    window, fake_iso, monkeypatch
):
    monkeypatch.setattr(
        gui_app.registry,
        "host_problem",
        lambda mode: "solo da Windows" if mode is InstallMode.WINDOWS_OFFLINE else "",
    )
    window.iso_edit.setText(fake_iso)
    select_mode(window, InstallMode.WINDOWS_OFFLINE)
    fill_offline_form(window, username="Mario")
    with pytest.raises(BackendError, match="solo da Windows"):
        window.build_request()
