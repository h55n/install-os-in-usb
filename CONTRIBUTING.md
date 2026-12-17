# Contributing to Install OS in USB

🇮🇹 [Versione italiana](CONTRIBUTING.it.md)

Thanks for taking the time to look at this project. It is a small, early-stage
tool, which means almost everything is still open and your help matters.

By participating you agree to follow our [Code of Conduct](CODE_OF_CONDUCT.md).

## We are looking for testers and contributors!

Help us improve Install OS in USB. We are looking for Windows and Linux users
willing to test the software, report bugs, suggest improvements and contribute to
this open-source project. You do not need to be a Python developer: a report
saying whether a drive booted on your machine is one of the most useful things
anyone can send us.

## Where to start

- Issues labelled **[`good first issue`](https://github.com/hackinglabs-stack/install-os-in-usb/labels/good%20first%20issue)**
  are small, self-contained and described step by step. They are the best entry point.
- Issues labelled **[`help wanted`](https://github.com/hackinglabs-stack/install-os-in-usb/labels/help%20wanted)**
  are things we would genuinely like someone to take over.
- **Testing on real hardware is the single most useful contribution.** This tool writes
  bootable systems to USB drives; we cannot test every laptop, firmware and drive.
  Reports of what worked and what did not — with model names and firmware mode — are
  as valuable as code.

You do not need permission to work on an open issue: leave a comment saying you are
on it, so two people don't do the same work.

## Development setup

Requires Python 3.11 or newer.

```bash
git clone https://github.com/YOUR-USERNAME/install-os-in-usb.git
cd install-os-in-usb
python3 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
```

Run the application:

```bash
install-os-in-usb                # or: python -m install_os_in_usb
```

Run the checks that CI will run:

```bash
ruff check src tests
pytest -q
```

Both must pass before a pull request can be merged. CI runs them on Ubuntu and
Windows, with Python 3.11 and 3.12.

### Platform-specific tools

- **Linux**: `qemu-system-x86`, `ovmf`, `squashfs-tools`, `parted`, `polkit`, `udisks2`
- **Windows**: QEMU for Windows; an administrator shell for disk access (offline Windows
  mode uses the built-in `diskpart`, `DISM` and `bcdboot`)

## ⚠ Testing safely

This project partitions and erases block devices. While developing:

- **Never point it at a drive holding data you care about.** Mistakes here are not recoverable.
- Prefer a **loopback file** instead of a real disk for most work:
  ```bash
  truncate -s 32G /tmp/fake-usb.img
  sudo losetup --find --show /tmp/fake-usb.img     # e.g. /dev/loop0
  ```
- Or test inside a virtual machine with a virtual USB disk attached.
- Only use a real USB drive for the final verification, and use a drive you are happy to wipe.

Code that touches disks should be reviewable on its own: keep destructive operations in
small functions, behind explicit confirmation, and log what is about to happen before doing it.

## Making a change

1. **Fork** the repository and create a branch from `main`:
   `git checkout -b fix/disk-detection-windows`
   Prefixes: `feat/`, `fix/`, `docs/`, `refactor/`, `test/`.
2. Keep each pull request focused on one thing. Several small PRs are reviewed far faster
   than one large one. If a change is big or architectural, open an issue first so we can
   agree on the approach before you spend time on it.
3. Write or update tests for what you change. Tests must not require a real disk,
   root privileges or network access.
4. Run `ruff check src tests` and `pytest -q`.
5. Open the pull request and fill in the template. Describe what you changed, why, and
   how you tested it (including hardware, if relevant).

### Commit messages

One line, imperative, explaining what the commit does:

```
Fix USB drive detection on Windows when the bus type is unknown
```

A longer body after a blank line is welcome when the reasoning is not obvious.

### Code style

- `ruff` enforces formatting and linting; line length is 100 characters.
- Type hints on function signatures.
- **Comments, docstrings, identifiers and commit messages are in English**, so that
  contributors anywhere can read the code.
- The user interface is in Italian for everybody until v0.5, and its messages are
  moving to English source text with an Italian translation
  ([#18](https://github.com/hackinglabs-stack/install-os-in-usb/issues/18)). See below.

### Interface text and translations

A **new or changed message** the user can read is written in English and goes
through `translate()`, with its Italian translation in
`src/install_os_in_usb/resources/translations/it.ts`:

```python
from install_os_in_usb.core.i18n import translate

raise BackendError(translate("LinuxOfflineBackend", "No space left on {device}.").format(device=disk))
```

- The first argument is the class or module the message belongs to; the text is
  written out in the call (no f-string), and placeholders have names and are
  filled in with `.format()` after the call.
- Then, from `src/install_os_in_usb/`, add it to the catalog and write the Italian
  between `<translation>` and `</translation>` (with Qt Linguist, or any editor):

  ```bash
  pyside6-lupdate -locations none -no-obsolete -source-language en -target-language it $(git ls-files '*.py') -ts resources/translations/it.ts
  ```

- `pytest -q` tells you if a message has no Italian translation, if a placeholder
  differs, or if `it.ts` keeps a message the code no longer has.
- To see the English text: `INSTALL_OS_IN_USB_LANGUAGE=en install-os-in-usb`.

Older messages are still written in Italian; moving a file over is a welcome,
self-contained contribution. Translations into other languages will be welcome
once every message has moved.

## How pull requests are handled

We want contributing here to be worth your time.

- **A first answer within two days.** Every pull request and issue gets a reply — a
  review, a question, or at least an acknowledgement — within two days.
- **CI for first-time contributors.** GitHub holds the CI run of a first pull request
  until a maintainer approves it; we do that as part of the first review.
- **Reviews say what blocks and what does not.** A review separates the changes needed
  before merging from suggestions that can wait. Non-blocking points become their own
  issues, so they do not hold your pull request back.
- **Merging.** A pull request is merged when CI is green, `ruff check` and `pytest` pass,
  and the blocking points are resolved. We usually squash-merge with a clean commit
  message and keep you as author or co-author.
- **Credit.** Every merged contribution — code, docs, translations, hardware reports —
  is listed in the [Contributors](README.md#contributors) section of the README and
  in the release notes in [CHANGELOG.md](CHANGELOG.md).
- **Stalled work.** If a pull request has had no activity for 30 days after a review,
  we may finish it ourselves; your commits and credit stay.
- **Transparency.** Some reviews and routine maintenance are carried out with the help
  of an AI assistant (Claude Code). Its comments are marked as such and follow the
  rules on this page. You can always ask for a human maintainer.

## Reporting bugs and asking for features

Use the issue templates — they ask for the information we always end up needing
(operating system, ISO, drive, firmware mode, what the log window showed). An issue
without those takes several rounds of questions before anyone can help.

For anything security-sensitive, please do not open a public issue: contact the
maintainers privately (see the Code of Conduct for how to reach us).

## Licence of contributions

This project is released under the **GNU General Public License v3.0**. By submitting a
pull request you agree that your contribution is licensed under the same terms, and that
you have the right to submit it.

Do not add dependencies whose licences are incompatible with GPLv3, and do not include
code copied from projects under incompatible licences.
