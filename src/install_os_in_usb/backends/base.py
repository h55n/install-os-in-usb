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

    The message is shown to the user, so it must be written in the interface
    language (Italian until v0.5 brings internationalisation).
    """


@dataclass(frozen=True)
class UserSettings:
    """Settings for the account created by the offline backends.

    VM mode ignores these: the native installer asks for them itself.
    """

    full_name: str = ""
    username: str = ""
    password: str = ""
    hostname: str = ""
    locale: str = "it_IT.UTF-8"
    timezone: str = "Europe/Rome"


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
