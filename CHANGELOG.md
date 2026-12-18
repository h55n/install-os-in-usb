# Changelog

All notable changes to this project are listed here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/). Every entry credits the people who did
the work.

## [Unreleased]

Planned work is tracked in the
[milestones](https://github.com/hackinglabs-stack/install-os-in-usb/milestones).

### Added

- **The translation mechanism for v0.5**
  ([#18](https://github.com/hackinglabs-stack/install-os-in-usb/issues/18)). Every
  message, in the window and in the backends alike, can now go through one function,
  `core.i18n.translate()`, with English as the source text and the Italian in a Qt
  Linguist catalog shipped inside the package (`resources/translations/it.ts`), read
  without a compile step. The program still speaks Italian to everybody, as before;
  `INSTALL_OS_IN_USB_LANGUAGE=en` shows the messages already moved to English. The
  first to move were the end-of-installation messages and the advice on getting
  administrator or root rights (fifteen messages; on Windows the English names the
  menu entries as English Windows does, "Run as administrator", "Terminal (Admin)");
  the rest follow a file at a time, and CONTRIBUTING explains how. Tests make sure
  every message has its Italian translation with the same placeholders, and
  `--self-test` that every package carries the catalog.
- **The self-test speaks through the catalog**
  ([#68](https://github.com/hackinglabs-stack/install-os-in-usb/issues/68)). The
  `--self-test` lines, its three failure messages and the "this mode is not
  available yet" fallback in the backend registry now go through
  `core.i18n.translate()`, with English source text and the Italian in `it.ts`.
  With no language asked the output reads as before, except the count of
  translated messages, which grows from 18 to 28 because the ten moved messages
  are new entries; `INSTALL_OS_IN_USB_LANGUAGE=en` prints the English. A test
  covers the messages that run before the catalog is known, where the English
  source text is what the user sees, by
  [@h55n](https://github.com/h55n).

### Fixed

- **The form selects the language it already lists when this computer spells it
  another way.** On a Linux machine set to `it_IT.utf8` (how `locale -a` writes it)
  or to plain `de_DE`, the language list gained a near-duplicate at the top instead
  of selecting `it_IT.UTF-8` / `de_DE.UTF-8`. The machine's setting is now written
  the list's way first: any codeset becomes UTF-8, `@euro` goes, other modifiers
  stay (`sr_RS@latin` → `sr_RS.UTF-8@latin`). The proposed language is also checked
  against offline Debian/Ubuntu mode as well as offline Windows
  ([#57](https://github.com/hackinglabs-stack/install-os-in-usb/issues/57)),
  by [@Pietro00x](https://github.com/Pietro00x) in
  [#65](https://github.com/hackinglabs-stack/install-os-in-usb/pull/65).
- **The wheel on PyPI is built with the pinned setuptools**, like the AppImage, the
  .deb and the Windows package, with hash-checked build tools and a check that
  stops the upload if the wheel was built by another version
  ([#58](https://github.com/hackinglabs-stack/install-os-in-usb/issues/58)),
  by [@Pietro00x](https://github.com/Pietro00x) in
  [#62](https://github.com/hackinglabs-stack/install-os-in-usb/pull/62).

### Documentation

- **Both READMEs now say what VM mode means for the drive on a real PC**: the
  installer only sees the virtual machine (a virtio network card and a SATA disk),
  so some devices, the network especially, may need drivers or firmware afterwards;
  for Debian and Ubuntu the offline mode is the one built for a drive that moves
  between PCs ([#59](https://github.com/hackinglabs-stack/install-os-in-usb/issues/59)),
  by [@Pietro00x](https://github.com/Pietro00x) in
  [#66](https://github.com/hackinglabs-stack/install-os-in-usb/pull/66).

- **Why a drive installed in VM mode can lose its network on another PC.** Both
  architecture documents now say, next to the choice of an AHCI disk, that the
  distribution's installer only ever sees the virtual machine's hardware, so an
  installer that picks firmware by detection can leave out what a real Intel or
  Realtek card needs, and they point at offline Debian/Ubuntu mode for drives that
  move between PCs
  ([#55](https://github.com/hackinglabs-stack/install-os-in-usb/issues/55)),
  by [@Pietro00x](https://github.com/Pietro00x) in
  [#61](https://github.com/hackinglabs-stack/install-os-in-usb/pull/61).

## [0.4.3] – 2026-12-16

**Beta.** The program erases the drive you point it at. Use it only with drives and
data you can afford to lose, and please
[report what happens](https://github.com/hackinglabs-stack/install-os-in-usb/issues/1).

### Added

- **Packages for Fedora and Arch Linux**: `install-os-in-usb-<ver>-1.noarch.rpm`
  and `install-os-in-usb-<ver>-1-any.pkg.tar.zst`, attached to every release.
  `dnf install ./…rpm` and `pacman -U ./…pkg.tar.zst` fetch every dependency from
  the distribution, PySide6 and QEMU included. Both are built by
  `packaging/linux/native/build_native.py` and, before a release gets them, installed
  and started on `fedora:latest` and `archlinux:latest`.

### Fixed

- **The Debian package installs on Debian 12 and Ubuntu 24.04 LTS.** It depended
  on the distribution's PySide6 packages, which those releases do not have, so apt
  refused it there. It now carries PySide6 itself (the AppImage's hash-pinned
  wheels, pruned to what the program loads: about 28 MB) in
  `/usr/lib/install-os-in-usb`, and its `Depends` are the system libraries Qt links
  to, which apt downloads with QEMU and the tools. The file is now
  `install-os-in-usb_<ver>_amd64.deb`. Installed and started in CI on Debian 12 and
  13 and Ubuntu 24.04 and 26.04, with a check that every bundled library finds what
  it links to; and by hand on Ubuntu 24.04.
- **The download links in the READMEs lead to the files again.** They pointed at
  GitHub's "latest release", which skips pre-releases, and every release of this
  project so far is a beta published as one: the links landed on the list of
  releases instead of a file. Each package of the current version is now linked
  directly, and a test fails when a version bump leaves them behind.

## [0.4.2] – 2026-12-16

**Beta.** The program erases the drive you point it at. Use it only with drives and
data you can afford to lose, and please
[report what happens](https://github.com/hackinglabs-stack/install-os-in-usb/issues/1).

Nearly everything below comes from the review of v0.3 and v0.4, fixed by
[@Pietro00x](https://github.com/hackinglabs-stack/install-os-in-usb/pulls?q=author%3APietro00x):
seventeen code issues in
[#45](https://github.com/hackinglabs-stack/install-os-in-usb/pull/45), one commit per issue, and
the packaging ones in [#54](https://github.com/hackinglabs-stack/install-os-in-usb/pull/54).

### Changed

- **The architecture tables list `core/proc.py`, and are one table each again**
  ([#37](https://github.com/hackinglabs-stack/install-os-in-usb/issues/37)), by
  [@Singh-Gurparas](https://github.com/Singh-Gurparas) in
  [#53](https://github.com/hackinglabs-stack/install-os-in-usb/pull/53): a stray blank
  line had split the module table of `docs/architecture.md` and
  `docs/architettura.md` in two. His first contribution, through a `good first issue`.

- **Offline Windows takes the languages and time zones Windows takes**
  ([#36](https://github.com/hackinglabs-stack/install-os-in-usb/issues/36)). The time zone table was 35 entries written by hand, nearly all
  European; it is now generated from Unicode CLDR and the IANA tz database, 598
  names, so `Asia/Kolkata` or `America/Mexico_City` no longer mean choosing UTC and
  fixing it after the first boot. The form offers time zones and languages from
  around the world instead of five European ones, starts from the time zone and
  language of the computer it runs on, and still takes anything typed. Languages
  with a script, a numeric region or a variant are accepted: `sr_RS@latin`,
  `es_419`, `ca_ES@valencia`, `zh-Hans-CN`.
- **VM mode reports what is on the drive, not what it assumes happened**
  ([#33](https://github.com/hackinglabs-stack/install-os-in-usb/issues/33)). Closing the virtual machine without installing used to end with
  "Il disco è pronto per l'avvio". The last line now comes from the boot files that
  were found, and the log says when a Windows ISO was not recognised and so got no
  answer file. A Windows ISO whose `install.wim` is larger than 4 GiB is now
  recognised by its files.
- **More boot loaders are repaired when `EFI/BOOT/BOOTX64.EFI` is missing**
  ([#32](https://github.com/hackinglabs-stack/install-os-in-usb/issues/32)): openSUSE's `shim.efi` and `grub.efi`, systemd-boot, and a loader
  left in `EFI/BOOT` under its own name.
- **One workflow attaches the packages to a release** ([#39](https://github.com/hackinglabs-stack/install-os-in-usb/issues/39)).
  `release-packages.yml` calls the three package workflows and is the only file in
  which a job may write to the repository. The version is read and the tag checked
  in one place, and each package is rebuilt only when something that goes into it
  changes.
- The project wheel is built with one hash-pinned setuptools in all three packages,
  and the Inno Setup compiler the Windows workflow falls back to is checked against
  a pinned SHA-256.
- The AppStream metadata is validated on every build, lintian's report can no
  longer inject workflow commands, and `packaging/` is linted with the rest of the
  code.
- The tests fail when `pyproject.toml`, `__init__.py` and the AppStream `<release>`
  disagree on the version, or when the AppImage and the Windows build pin different
  versions of PySide6.

### Fixed

- **Offline Debian/Ubuntu generates the language you choose**
  ([#56](https://github.com/hackinglabs-stack/install-os-in-usb/issues/56)). It used to write it in `/etc/default/locale` and
  nothing else, and a live image has little more than `C.UTF-8` compiled: the
  installed system would have started with its language pointing at nothing,
  falling back to English. The language is now enabled in `/etc/locale.gen` and
  generated in the installed system, as the distribution's own installer does; if
  that fails, the log says so and how to fix it after the first boot
  (`sudo dpkg-reconfigure locales`), and the installation goes on. Checked against
  Ubuntu 24.04's real `locale-gen`, including `ca_ES.UTF-8@valencia`, which Debian
  and Ubuntu list without its codeset.
- **A Windows image that is not x64 is refused before the drive is erased**
  ([#30](https://github.com/hackinglabs-stack/install-os-in-usb/issues/30)). Windows ignores, without a word, an answer file written for another
  architecture: no local account, and the internal disks of the PCs the drive is
  started on left online.
- **Secure Boot: the whole chain is checked** ([#28](https://github.com/hackinglabs-stack/install-os-in-usb/issues/28)). Offline Linux mode said
  the drive was portable as soon as `BOOTX64.EFI` existed; with Secure Boot that file
  is shim, which needs `grubx64.efi` beside it. Whether it is shim is read from the
  file itself, so the check holds whichever way `grub-install` chose. shim's
  `fbx64.efi` now follows one rule in every mode: removed when the drive starts
  without it, kept when it is what starts the drive.
- **The removable boot loader is written safely** ([#31](https://github.com/hackinglabs-stack/install-os-in-usb/issues/31)): what it loads
  first, the loader itself last, each file complete before it gets its name, and never
  over a file that is already there.
- **A failing `lsblk` is no longer reported as "no EFI partition"** ([#32](https://github.com/hackinglabs-stack/install-os-in-usb/issues/32)).
- **Offline Linux validates the system language** ([#29](https://github.com/hackinglabs-stack/install-os-in-usb/issues/29)). It was the one
  account field left unchecked, and a value with a quote or a line break ended up
  running as root on the installed system. User name, computer name and time zone no
  longer accept a trailing line break either.
- **`grub-install` is given `--uefi-secure-boot` only where it has that option**
  ([#34](https://github.com/hackinglabs-stack/install-os-in-usb/issues/34)), instead of failing at 85% on a system with upstream GRUB. From the
  same issue: a command that exits without reading its input is reported by its own
  error instead of a traceback, and every mode finishes cleaning up (drive given
  back, ISO closed, work directory removed) even when the interface fails while it
  is being told about it.
- **Windows: a space in the path of the ISO or of QEMU's firmware no longer stops
  QEMU from starting** when the program runs without administrator rights
  ([#40](https://github.com/hackinglabs-stack/install-os-in-usb/issues/40)).
- **Windows: an EFI partition that could not be unmounted after the boot-file check
  is reported** ([#35](https://github.com/hackinglabs-stack/install-os-in-usb/issues/35)), instead of staying mounted in a temporary folder with
  nothing said.
- **The restart advice** names an AppImage in `/usr/bin` in quotes, and on Windows
  gives a relative command its full path.
- **A pre-release no longer breaks the `.deb`** ([#41](https://github.com/hackinglabs-stack/install-os-in-usb/issues/41)). The builder refused
  every version that was not final, so the first real pre-release would have left a
  failed workflow on its release page. A version such as `0.5.0rc1` is now packaged
  as `0.5.0~rc1`, which apt sorts before `0.5.0`.
- **Setup no longer installs over a running copy on Windows.** The installer and the
  uninstaller now ask you to close the program first. Until now Setup offered to
  close it for you, and a silent upgrade simply closed it, possibly in the middle of
  writing a drive.
- **Replacing the Qt libraries in the AppImage works as described.**
  `THIRD-PARTY-LICENSES.md` named a command that built a fresh AppImage and ignored
  the folder you had changed. `build-appimage.sh --repack` packs that folder, and
  every build now tries it.
- An Inno Setup older than 6.3 is told so, instead of failing on
  `ArchitecturesAllowed` with a message that explains nothing.

### Legal

- **The Windows package carries the licence of CPython.** It bundles Python and the
  OpenSSL, libffi and bzip2 inside it, which the notice listed as "AppImage only",
  and shipped no licence for them. `licenses\Python-LICENSE.txt` and
  `licenses\PyInstaller-COPYING.txt` are now copied from the Python and the
  PyInstaller each build uses.
- **The AppImage carries the licences of the libraries inside its Python**: OpenSSL,
  SQLite, libffi, ncurses and the others. It shipped 41 licence files of pip, which
  is not in the image, and none of these.
- **The Unicode CLDR data in the time zone table is recorded**: a section of its own
  in `THIRD-PARTY-LICENSES.md`, a stanza in the Debian copyright file, and
  `licenses/Unicode-3.0.txt` inside the AppImage and the Windows package. The notice
  itself is in the generated module, so it was already in every package.
- A package whose licence texts are missing now fails its build.

## [0.4.1] – 2026-12-15

### Fixed

- **Virtual machine mode could not start on any computer with hardware
  acceleration** — which is almost every computer. The accelerator list was
  written `accel=kvm,tcg`, but `-machine` separates its own properties with
  commas and the accelerator list with colons, so QEMU read `tcg` as a machine
  property it does not have and refused to start. It is now `accel=kvm:tcg`
  (`whpx:tcg` on Windows), which is the documented form and keeps the fallback
  to software emulation.

  This has been broken since virtual machine mode was first written, so in
  **every release so far**: v0.1.0, v0.2.0, v0.3.0 and v0.4.0. The one case
  that worked was a Linux computer with no `/dev/kvm`, which falls back to
  plain `tcg` — and that is exactly what the test machines are, which is why
  the tests stayed green. **Found by running v0.4.0 on a real computer**,
  which is the one thing no amount of test coverage here could do.

  Two tests now cover it: one asserts the accelerator list has no commas on
  every kind of host, the other that every `-machine` property is a
  `key=value` pair, built from the real accelerator values rather than copies
  of them.

## [0.4.0] – 2026-12-15

**Beta.** The program erases the drive you point it at and still has not been run on
real hardware by anyone. Use it only with drives and data you can afford to lose, and
please [report what happens](https://github.com/hackinglabs-stack/install-os-in-usb/issues/1).

v0.4 is about packages: nobody should need Python or pip to use the program. All of
it was contributed by [@Pietro00x](https://github.com/hackinglabs-stack/install-os-in-usb/pulls?q=author%3APietro00x) in
[#23](https://github.com/hackinglabs-stack/install-os-in-usb/pull/23), [#24](https://github.com/hackinglabs-stack/install-os-in-usb/pull/24), [#25](https://github.com/hackinglabs-stack/install-os-in-usb/pull/25),
[#26](https://github.com/hackinglabs-stack/install-os-in-usb/pull/26) and [#27](https://github.com/hackinglabs-stack/install-os-in-usb/pull/27).

### Added

- **Windows installer and portable zip** ([#17](https://github.com/hackinglabs-stack/install-os-in-usb/issues/17)): `install-os-in-usb-<ver>-setup.exe`
  adds a Start-menu entry, and `install-os-in-usb-<ver>-windows-x64.zip` is the same
  program to unpack anywhere. Both always start as administrator. QEMU for Windows is
  not bundled; the installer links to it. The executable is not code-signed yet, so
  SmartScreen warns on the first start (**More info**, then **Run anyway**).
- **AppImage** ([#16](https://github.com/hackinglabs-stack/install-os-in-usb/issues/16)): `install-os-in-usb-<ver>-x86_64.AppImage`, for 64-bit
  Linux with glibc 2.34 or newer (Ubuntu 22.04, Debian 12, Fedora 35 and later). QEMU, the UEFI firmware and the partitioning tools still come
  from the distribution.
- **Debian package** ([#16](https://github.com/hackinglabs-stack/install-os-in-usb/issues/16)): `install-os-in-usb_<ver>_all.deb` for Debian 13 and
  Ubuntu 26.04 or newer (Ubuntu 24.04 has no PySide6 packages); `sudo apt install ./install-os-in-usb_<ver>_all.deb` pulls in the
  dependencies.
- Every package is built and smoke-tested (`--version`, `--self-test`) on each pull
  request that touches the code or the packaging, and attached to the GitHub release
  when one is published, after checking that the tag matches the package version.
- **Packaging foundation**: an application icon (an SVG source, with the PNG and the
  multi-size ICO rendered from it) shipped inside the package and read through
  `importlib.resources`; a desktop entry and AppStream metadata under the id
  `io.github.hackinglabs_stack.InstallOsInUsb`; `install-os-in-usb --version`, which
  prints the version without loading Qt; and `install-os-in-usb --self-test`, which
  loads every module, runs each mode's requirement check and builds the window
  offscreen, so a package can prove it starts. Both are useful in a bug report too.

### Changed

- **"Run it as root/administrator" names the build you use.** When an offline mode
  needs rights the program was started without, the message says exactly how to
  restart it: `sudo -E` followed by the AppImage's own path;
  `sudo -E install-os-in-usb`, or `pkexec` with the display variables, for the `.deb`;
  the command's full path for a pip install; **Esegui come amministratore** or the
  Start-menu entry for the Windows executable; and the general advice, as before, when
  running from source. The **Privilegi di amministratore** line of
  **Controlla requisiti** shows the same command.

### Fixed

- **A name Windows could not read no longer costs you the drive**
  ([#22](https://github.com/hackinglabs-stack/install-os-in-usb/pull/22)). The offline Windows mode checked the account's full name for
  line breaks only, so any other character XML cannot carry — the invisible controls,
  a vertical tab of the kind Word puts in the clipboard for Shift+Enter — passed the
  check and ended up in the answer file. The file was then unreadable, and nothing
  noticed until the first boot: Windows reported that it could not process the answer
  file, with the drive already erased and the image already written. Such a name is
  now refused before anything is touched, with a message that says what to do.
- **Console windows no longer flash over the interface on Windows**
  ([#27](https://github.com/hackinglabs-stack/install-os-in-usb/pull/27)), by [@Pietro00x](https://github.com/hackinglabs-stack/install-os-in-usb/pull/27). The programs that write the
  drive are started without a console of their own.

### Legal

- **The packages carry their licence texts** ([#38](https://github.com/hackinglabs-stack/install-os-in-usb/issues/38)). The AppImage and
  the Windows package bundle Qt, PySide6 and, in the AppImage, CPython: they now ship
  the GPLv3 and LGPLv3 texts, the licence files of everything inside the bundled
  Python, and `THIRD-PARTY-LICENSES.md`, which lists what is bundled and explains how
  to replace the Qt libraries with your own build. The Debian package bundles nothing
  and keeps referring to `/usr/share/common-licenses`, as Debian policy asks.

## [0.3.0] – 2026-12-14

**Beta.** The program erases the drive you point it at and has not yet been run on
real hardware by anyone; the new offline Windows mode least of all. Use it only with
drives and data you can afford to lose, and please
[report what happens](https://github.com/hackinglabs-stack/install-os-in-usb/issues/1).

### Added

- **Offline Windows mode**, the engine behind v0.3 ([#15](https://github.com/hackinglabs-stack/install-os-in-usb/issues/15)). From a Windows host,
  Windows 10/11 is applied straight onto the drive with the tools Windows already has:
  `diskpart` (GPT: EFI, MSR, Windows), `DISM /Apply-Image` of one edition of
  `install.wim`/`install.esd` (Pro by default, or the one named in the new **Edizione di
  Windows** field), an answer file in `Windows\Panther` with the account, language,
  region, time zone and computer name from the form, SAN policy 4 applied with
  `DISM /Apply-Unattend`, and `bcdboot /s S: /f UEFI`, which writes the boot files to
  the drive and no boot entry on the PC running the program. Windows Setup never runs,
  so no TPM or Secure Boot bypass is needed. From Linux, Windows still installs through
  VM mode: writing the boot configuration without `bcdboot` needs research of its own.
- **VM mode makes Windows portable** ([#11](https://github.com/hackinglabs-stack/install-os-in-usb/issues/11)). A Windows ISO now runs with a 1.44 MB
  read-only virtual USB stick carrying an `autounattend.xml` that answers none of
  Setup's questions; it stops automatic device encryption (which sealed BitLocker to
  the emulated TPM, so the first real PC asked for the recovery key), turns hibernation
  off and keeps other PCs' internal disks offline. The stick is a FAT12 image built in
  Python, so nothing extra is needed on either host.
- **VM mode checks the boot files afterwards.** Boot entries the installer creates live
  in the virtual machine's own firmware and are thrown away, so after a successful run
  the drive's EFI partition is checked for `EFI\BOOT\BOOTX64.EFI`, and the installed
  loader is copied there when it is missing.
- **Salva registro…** ([#4](https://github.com/hackinglabs-stack/install-os-in-usb/issues/4)): saves the log with a header holding the version,
  operating system, Python and QEMU versions, the mode and its requirements, the ISO
  and the drive. The user's home directory is written as `~`.
- **Disk safety**: a drive too small for the ISO is refused before the confirmation,
  naming both sizes ([#3](https://github.com/hackinglabs-stack/install-os-in-usb/issues/3)); the system's own disk is never listed (on Linux a disk
  holding `/`, `/boot`, swap or a live session's medium, through LVM and LUKS too; on
  Windows the boot and system disks); the drive the ISO is stored on is refused; and
  right before erasing, every backend reads the drive again and stops if the device
  now names a different drive.
- **The package is on PyPI**: `pip install install-os-in-usb`. It installs the
  program, not the system tools it drives — QEMU, the UEFI firmware and the rest
  still have to be installed separately, and the self-contained packages arrive
  with v0.4.

### Changed

- **Offline Debian/Ubuntu boots on more PCs.** With a signed shim and GRUB in the
  image, GRUB is installed with `--uefi-secure-boot`, so the drive also starts with
  Secure Boot on; debconf answers keep the installed system's own GRUB upgrades on the
  removable media path and out of every PC's NVRAM; shim's `fbx64.efi`, which would
  register a boot entry on every PC, is removed; a missing `EFI/BOOT/BOOTX64.EFI` is an
  error; and the initramfs is built generic (`MODULES=most`, and `hostonly="no"` for the
  dracut of Ubuntu 25.10+) instead of for the machine doing the installation.
- Offline Debian/Ubuntu: the first user also joins the `audio`, `video`, `plugdev` and
  `netdev` groups that exist in the image, and a full name with `:` or a newline is
  refused like the other fields ([#20](https://github.com/hackinglabs-stack/install-os-in-usb/issues/20)).
- Offline Debian/Ubuntu: the ISO9660 reader's Rock Ridge/Joliet limit is documented
  with its symptom, and the image is parsed once per run instead of twice
  ([#21](https://github.com/hackinglabs-stack/install-os-in-usb/issues/21)).

- The project is ready to be published on PyPI. The licence is declared as an SPDX
  expression rather than the deprecated classifier, the README links and images are
  absolute so the PyPI page renders them, the Python versions and the changelog,
  documentation and source URLs are declared, and the distributions pass
  `twine check --strict`. A `Publish to PyPI` workflow uploads them through Trusted
  Publishing, with no API token stored anywhere; it refuses to publish when the tag
  and the version in `pyproject.toml` disagree, and it can be run by hand against
  TestPyPI first. Publishing on PyPI is on hold until v0.4 brings the AppImage, the
  `.deb` and the Windows installer, so the workflow is manual for now and nothing
  fires when a release is published.

### Fixed

- VM mode: a swtpm that exits or never creates its socket no longer stops QEMU; the
  run continues without a TPM ([#8](https://github.com/hackinglabs-stack/install-os-in-usb/issues/8)).
- VM mode: the drive is given back on every exit path, exactly once, so an early
  cancel no longer leaves a Windows disk offline and invisible in Explorer
  ([#9](https://github.com/hackinglabs-stack/install-os-in-usb/issues/9)).
- VM mode: the emulated TPM is never used on Windows hosts, where QEMU has no
  `-tpmdev emulator`, and the requirements say why ([#10](https://github.com/hackinglabs-stack/install-os-in-usb/issues/10)).
- Offline Debian/Ubuntu: the progress bar follows unsquashfs' real progress instead of
  counting bar redraws, every progress report carries a message, and the GRUB
  commands' output reaches the log ([#19](https://github.com/hackinglabs-stack/install-os-in-usb/issues/19)).
- Offline Debian/Ubuntu: rebuilding the initramfs fails loudly when the image has
  neither initramfs-tools nor dracut, instead of silently doing nothing.
- lsblk's older `"0"`/`"1"` flags were read as true.
- 20 offline-Linux tests failed on Windows machines without Developer Mode, because
  they created a real symlink.

### Notes

- Nothing in this release has been run on real hardware. The command lines, answer
  files, partition plans and orchestration are covered by 481 tests, none of which
  needs a real drive, administrator rights or a network; the FAT12 answer-file image
  was also checked by mounting it with Linux's vfat driver.
- Offline Windows mode runs from Windows hosts only. From Linux, Windows installs
  through VM mode.
- The README previews were rendered before this release and do not show the
  **Edizione di Windows** field or the **Salva registro…** button.

## [0.2.0] – 2026-12-14

**Beta.** The program erases the drive you point it at and has not yet been run on
real hardware by anyone. Use it only with drives and data you can afford to lose,
and please [report what happens](https://github.com/hackinglabs-stack/install-os-in-usb/issues/1).

### Added

- **Offline Debian/Ubuntu mode**, the engine behind this release, by
  [@flaviomartil](https://github.com/flaviomartil)
  ([#7](https://github.com/hackinglabs-stack/install-os-in-usb/pull/7), closes
  [#5](https://github.com/hackinglabs-stack/install-os-in-usb/issues/5)). The live
  system inside the ISO is written straight onto the drive, with no virtual machine:
  ISO9660 reading without mounting the image, GPT partitioning (ESP + ext4 root),
  `unsquashfs` extraction, account and locale configuration through a chroot, removal
  of the live layer, an `fstab` written by UUID, and a removable UEFI GRUB so the
  drive boots on machines it has never seen. The work directory is placed next to the
  ISO and the free space is checked **before** the drive is touched, so a disk that is
  too small fails while everything is still intact.
- **The offline mode is reachable from the interface**
  ([#14](https://github.com/hackinglabs-stack/install-os-in-usb/issues/14)). Choosing
  it replaces the virtual machine options with the account form — name, user name,
  password, computer name, system language and time zone — and **Controlla requisiti**
  now reports the tools of whichever mode is selected. A password is required: without
  one the account would be created locked.
- `backends/registry.py`, which maps a mode to its engine and its requirements, so the
  window no longer imports backends one by one and v0.3 is one entry rather than a
  change to `gui/app.py`.
- **VM mode: optional Secure Boot firmware**, the other half of the Windows 11
  requirement after the TPM. A checkbox in the advanced options picks a
  Secure-Boot-capable OVMF pair, turns on System Management Mode and protects the
  firmware code image, so Windows 11 installs without the registry bypass. Off by
  default; asking for it without the firmware installed stops the run immediately with
  the package to install, instead of failing half an hour later.
  ([#12](https://github.com/hackinglabs-stack/install-os-in-usb/issues/12))
- A beta notice in the window itself, above everything else, stating the version and
  that the program has not been tested on real hardware.

### Fixed

- The ESP is mounted **after** the system is extracted. Mounting it first left a FAT32
  filesystem inside the tree `unsquashfs` unpacks into; a vfat filesystem cannot hold
  Unix ownership or permissions, so an image carrying a `/boot/efi` entry could make
  `unsquashfs` exit non-zero at around 70%, with the drive already wiped and formatted.
- Seven tests built their expected paths with a forward slash while the code builds
  them with `os.path.join`, which turned the Windows CI job red.

### Notes

- Nothing in this release has been run on real hardware. The command lines and the
  orchestration are covered by 228 tests, none of which needs a real drive, root or a
  network.

## [0.1.0] – 2026-12-13

First public pre-release: **VM mode**. Experimental — it has not been tested on
real hardware yet ([#1](https://github.com/hackinglabs-stack/install-os-in-usb/issues/1)),
so never point it at a drive whose contents matter.

### Added

- Graphical interface (PySide6): ISO and drive selection, requirements check,
  advanced options (memory, CPUs, verbose log), erase confirmation, progress, cancel.
- Removable drive detection on Linux (`lsblk`) and Windows (`Get-Disk`).
- **VM mode**: the operating system's own installer runs inside QEMU with the USB
  drive attached as a raw disk, on UEFI firmware (OVMF) with a per-run copy of the
  variable store.
- Privilege elevation only for the command that touches the disk: `pkexec`/`sudo`
  on Linux, UAC on Windows.
- The drive is released before the run and given back afterwards, including taking
  a Windows disk offline and back online.
- Optional emulated **TPM 2.0** through `swtpm`, so Windows 11 installs without the
  registry bypass
  ([#6](https://github.com/hackinglabs-stack/install-os-in-usb/pull/6), by
  [@flaviomartil](https://github.com/flaviomartil)).
- Bilingual documentation (English/Italian), contributing guide, code of conduct,
  security policy, issue and pull request templates.
- CI on Ubuntu and Windows, Python 3.11 and 3.12.

### Contributors

Thank you to [@flaviomartil](https://github.com/flaviomartil), the project's first
external contributor.

[Unreleased]: https://github.com/hackinglabs-stack/install-os-in-usb/compare/v0.4.3...HEAD
[0.4.3]: https://github.com/hackinglabs-stack/install-os-in-usb/compare/v0.4.2...v0.4.3
[0.4.2]: https://github.com/hackinglabs-stack/install-os-in-usb/compare/v0.4.1...v0.4.2
[0.4.1]: https://github.com/hackinglabs-stack/install-os-in-usb/compare/v0.4.0...v0.4.1
[0.4.0]: https://github.com/hackinglabs-stack/install-os-in-usb/compare/v0.3.0...v0.4.0
[0.3.0]: https://github.com/hackinglabs-stack/install-os-in-usb/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/hackinglabs-stack/install-os-in-usb/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/hackinglabs-stack/install-os-in-usb/releases/tag/v0.1.0
