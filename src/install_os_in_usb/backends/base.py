"""Common types shared by every installation backend."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from enum import StrEnum


class InstallMode(StrEnum):
    """Installation engine requested by the user."""

    VM = "vm"
    LINUX_OFFLINE = "linux_offline"
    WINDOWS_OFFLINE = "windows_offline"


class BackendError(RuntimeError):
    """Raised when a backend cannot carry out the installation.

    The message is shown to the user.  New messages are written in English
    through :func:`install_os_in_usb.core.i18n.translate`, with their Italian
    translation in ``resources/translations/it.ts``; the older ones are still
    written in Italian until they are moved over (#18).
    """


# What the form offers for the two fields below.  Both are editable, so these
# are suggestions and not limits; the first of each is the default.  Every
# entry has to be one both offline backends accept, which the tests check
# against the backends themselves rather than against a copy of the list.
OFFERED_LOCALES: tuple[str, ...] = (
    "it_IT.UTF-8", "en_US.UTF-8", "en_GB.UTF-8", "de_DE.UTF-8", "fr_FR.UTF-8",
    "es_ES.UTF-8", "es_MX.UTF-8", "pt_PT.UTF-8", "pt_BR.UTF-8", "nl_NL.UTF-8",
    "pl_PL.UTF-8", "ro_RO.UTF-8", "el_GR.UTF-8", "tr_TR.UTF-8", "uk_UA.UTF-8",
    "ru_RU.UTF-8", "ar_EG.UTF-8", "hi_IN.UTF-8", "zh_CN.UTF-8", "zh_TW.UTF-8",
    "ja_JP.UTF-8", "ko_KR.UTF-8",
)
# Around the world, west of Rome last: a drive made here may be meant for
# somebody anywhere.  Names as the tz database spells them today.
OFFERED_TIME_ZONES: tuple[str, ...] = (
    "Europe/Rome", "Europe/London", "Europe/Dublin", "Europe/Lisbon", "Europe/Madrid",
    "Europe/Paris", "Europe/Brussels", "Europe/Amsterdam", "Europe/Berlin", "Europe/Zurich",
    "Europe/Vienna", "Europe/Stockholm", "Europe/Warsaw", "Europe/Athens",
    "Europe/Bucharest", "Europe/Helsinki", "Europe/Kyiv", "Europe/Istanbul",
    "Europe/Moscow",
    "Africa/Casablanca", "Africa/Lagos", "Africa/Cairo", "Africa/Nairobi",
    "Africa/Johannesburg",
    "Asia/Dubai", "Asia/Tehran", "Asia/Karachi", "Asia/Kolkata", "Asia/Dhaka",
    "Asia/Bangkok", "Asia/Jakarta", "Asia/Shanghai", "Asia/Hong_Kong", "Asia/Singapore",
    "Asia/Manila", "Asia/Seoul", "Asia/Tokyo",
    "Australia/Perth", "Australia/Sydney", "Pacific/Auckland", "Pacific/Honolulu",
    "America/Anchorage", "America/Los_Angeles", "America/Denver", "America/Chicago",
    "America/New_York", "America/Toronto", "America/Mexico_City", "America/Bogota",
    "America/Lima", "America/Santiago", "America/Argentina/Buenos_Aires",
    "America/Sao_Paulo",
    "UTC",
)


@dataclass(frozen=True)
class UserSettings:
    """Settings for the account created by the offline backends.

    VM mode ignores these: the native installer asks for them itself.
    """

    full_name: str = ""
    username: str = ""
    password: str = ""
    hostname: str = ""
    locale: str = OFFERED_LOCALES[0]
    timezone: str = OFFERED_TIME_ZONES[0]


@dataclass(frozen=True)
class DiskIdentity:
    """What the user saw when they picked the drive.

    Device names are not identities: unplug one stick and plug in another and
    ``/dev/sdb`` or ``PhysicalDrive2`` now names a different drive.  Backends
    compare this with a fresh reading right before they erase anything.
    Empty or zero fields are unknown and are not compared.
    """

    model: str = ""
    size_bytes: int = 0
    serial: str = ""


@dataclass(frozen=True)
class InstallRequest:
    """Everything a backend needs in order to run an installation."""

    iso_path: str
    disk_device: str
    mode: InstallMode = InstallMode.VM
    memory_mb: int = 4096
    cpus: int = 2
    # VM mode only: ask for Secure Boot firmware, which Windows 11 requires
    # alongside the TPM.  Ignored by the offline backends, which write the
    # drive directly instead of booting an installer.
    secure_boot: bool = False
    user: UserSettings = field(default_factory=UserSettings)
    # The drive as it was when the user confirmed; ``None`` skips the check
    # (tests, and callers that have no listing to compare with).
    expected_disk: DiskIdentity | None = None
    # Windows offline mode only: which edition of install.wim/esd to apply,
    # matched against the image names ("Pro", "Home"...).  Empty picks Pro
    # when the image has it, otherwise the first edition.
    windows_edition: str = ""


@dataclass(frozen=True)
class Requirement:
    """A single external dependency a backend needs.

    ``optional`` dependencies improve the experience when present but must not
    stop an installation when they are missing.
    """

    name: str
    found: bool
    detail: str = ""
    optional: bool = False


# Called by a backend to report progress: (percentage or None, message).
# None means "keep the current value"; the GUI then shows a busy indicator.
ProgressCallback = Callable[[int | None, str], None]
