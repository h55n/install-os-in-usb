"""What the package builds need to know about the project, read in one place.

``pyproject.toml`` says which version this is, who publishes the program and
where it lives.  The AppImage, the .deb and the Windows build, and the
workflows that run them, each used to read that file in their own way, with
their own idea of a valid version, and to repeat the publisher's name and
address.  They all ask this module now.

Imported, by ``build_deb.py`` and the PyInstaller spec::

    project = project_metadata.load()
    project.version, project.publisher, project.homepage

Run, by the shell and PowerShell scripts, it prints one field per line::

    python packaging/project_metadata.py version
    python packaging/project_metadata.py publisher homepage

and by the workflows, through ``.github/actions/package-version``::

    python packaging/project_metadata.py --github-output --tag v0.4.0 version

``--tag`` refuses a release tag that is not this version, and
``--github-output`` also hands the fields to the workflow as step outputs.

Standard library only, Python 3.11 or newer: this runs before anything is
installed.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
import tomllib
import uuid
from pathlib import Path
from typing import NamedTuple

ROOT = Path(__file__).resolve().parents[1]


class MetadataError(Exception):
    """pyproject.toml, or a tag, that no package can be built from."""


class Project(NamedTuple):
    name: str
    #: As written in pyproject.toml, which is also the wheel's and the
    #: program's spelling: 0.5.0 or 0.5.0rc1.
    version: str
    #: The same version as dpkg and AppStream have to read it: 0.5.0~rc1.
    debian_version: str
    publisher: str
    contact: str
    #: "Name <address>", the form Debian's control and copyright files take.
    maintainer: str
    homepage: str
    #: The SPDX expression, GPL-3.0-or-later.
    license: str


# A final version, or one with a pre-release suffix, spelled the way PEP 440
# normalises it and setuptools writes it in the wheel's name: 0.5.0, 0.5.0a1,
# 0.5.0b2, 0.5.0rc1.
PACKAGED_VERSION = re.compile(
    r"(?P<release>(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*))*)"
    r"(?:(?P<stage>a|b|rc)(?P<number>0|[1-9][0-9]*))?"
)

# The spellings PEP 440 accepts for those same versions, as a tag may have
# them: v0.5.0-rc1, 0.5.0.RC.1, v0.5.0beta2.
TAGGED_VERSION = re.compile(
    r"v?(?P<release>[0-9]+(?:\.[0-9]+)*)"
    r"(?:[-_.]?(?P<stage>alpha|a|beta|b|preview|pre|rc|c)[-_.]?(?P<number>[0-9]+)?)?",
    re.IGNORECASE,
)
STAGES = {"alpha": "a", "a": "a", "beta": "b", "b": "b"}  # every other one is rc


def debian_version(version: str) -> str:
    """The project's version as dpkg has to read it: ``0.5.0rc1`` -> ``0.5.0~rc1``.

    dpkg sorts ``0.5.0rc1`` after ``0.5.0``, so a release candidate packaged
    under its Python spelling would never be upgraded to the final version.
    A tilde sorts before everything, the end of the version included, which is
    how Debian writes a pre-release: ``0.5.0~a1`` < ``0.5.0~b1`` < ``0.5.0~rc1``
    < ``0.5.0``, the same order PEP 440 gives them.

    The other way out of issue #41 was not to build a package when GitHub
    marks the release as a pre-release.  This project publishes its betas
    that way with a final version number (v0.2.0 and v0.4.0 both), so that
    rule would have left every release so far without a .deb.

    Only what sorts the same in both worlds is translated.  A ``.dev`` release
    comes before the alphas in PEP 440, but ``~dev`` sorts after ``~a`` and
    ``~b``; ``.post`` and ``+local`` have no Debian spelling that holds
    against every other version either.  Those are refused, as is a spelling
    PEP 440 would normalise (``0.5.0-rc1``), because the wheel's name and the
    program's ``--version`` have to agree with the packages letter for letter.
    The rule is the same for all three packages, so that one release never
    exists as an AppImage and not as a .deb.
    """
    match = PACKAGED_VERSION.fullmatch(version)
    if match is None:
        raise MetadataError(
            f"version {version}: only a final version (0.5.0) or a pre-release "
            "written as PEP 440 normalises it (0.5.0a1, 0.5.0b1, 0.5.0rc1) can be "
            "packaged; .dev, .post and +local versions have no Debian spelling "
            "that dpkg sorts the same way"
        )
    if match["stage"] is None:
        return version
    return f"{match['release']}~{match['stage']}{match['number']}"


def version_of_tag(tag: str) -> str | None:
    """The version a release tag stands for, spelled as pyproject.toml spells it.

    ``v0.4.0`` is ``0.4.0``; ``v0.5.0-rc1`` and ``v0.5.0rc1`` are both
    ``0.5.0rc1``, because PEP 440 reads them as the same version and a release
    that is already published cannot be given another tag.  ``None`` when the
    tag is not such a version at all.
    """
    match = TAGGED_VERSION.fullmatch(tag)
    if match is None:
        return None
    release = ".".join(str(int(part)) for part in match["release"].split("."))
    if match["stage"] is None:
        return release
    stage = STAGES.get(match["stage"].lower(), "rc")
    return f"{release}{stage}{int(match['number'] or 0)}"


def check_tag(tag: str, version: str) -> None:
    """Refuse a release whose tag is not the version being packaged.

    A package named 0.3.0 attached to the v0.4.0 release would hand people the
    wrong program under the right title, and on PyPI a wrong upload cannot be
    taken back.
    """
    if version_of_tag(tag) != version:
        raise MetadataError(f"Tag {tag} does not match the package version {version}")


def load(root: Path = ROOT) -> Project:
    """Read pyproject.toml; refuse it if a package cannot be made from it."""
    with (root / "pyproject.toml").open("rb") as file:
        project = tomllib.load(file)["project"]
    try:
        author = project["authors"][0]
        found = Project(
            name=project["name"],
            version=project["version"],
            debian_version=debian_version(project["version"]),
            publisher=author["name"],
            contact=author["email"],
            maintainer=f"{author['name']} <{author['email']}>",
            homepage=project["urls"]["Homepage"],
            license=project["license"],
        )
    except (KeyError, IndexError, TypeError) as error:
        raise MetadataError(
            "pyproject.toml: the packages need project.name, version, license (as text), "
            f"authors[0].name and .email, and urls.Homepage ({error!r} is missing)"
        ) from error
    for field, value in found._asdict().items():
        # Every value ends up on a line of its own in a control file, a
        # version resource or a workflow output.
        if not isinstance(value, str) or not value.strip() or not value.isprintable():
            raise MetadataError(f"pyproject.toml: {field} must be one line of text, not {value!r}")
    return found


def write_outputs(path: str, values: dict[str, str]) -> None:
    """Append step outputs for GitHub Actions.

    In the delimiter form, where a value is only ever a value: with
    ``name=value`` lines, a value containing a line break would have defined a
    second output.  ``load`` does not let such a value through; this does not
    rely on it.
    """
    with open(path, "a", encoding="utf-8", newline="\n") as out:
        for name, value in values.items():
            delimiter = f"ghadelimiter_{uuid.uuid4()}"
            if delimiter in name or delimiter in value:
                raise MetadataError(f"output {name} contains its own delimiter")
            out.write(f"{name}<<{delimiter}\n{value}\n{delimiter}\n")


def main(argv: list[str] | None = None) -> int:
    fields = [name.replace("_", "-") for name in Project._fields]
    parser = argparse.ArgumentParser(
        description="Print fields of the project's metadata, one per line."
    )
    parser.add_argument(
        "fields", nargs="+", choices=fields, metavar="FIELD", help=", ".join(fields)
    )
    parser.add_argument("--tag", help="fail unless this release tag is the project's version")
    parser.add_argument(
        "--github-output",
        action="store_true",
        help="also write the fields to the file GITHUB_OUTPUT names, as step outputs",
    )
    args = parser.parse_args(argv)
    try:
        project = load()
        if args.tag is not None:
            check_tag(args.tag, project.version)
        values = {field: getattr(project, field.replace("-", "_")) for field in args.fields}
        if args.github_output:
            if not os.environ.get("GITHUB_OUTPUT"):
                raise MetadataError("--github-output needs the GITHUB_OUTPUT of a workflow step")
            write_outputs(os.environ["GITHUB_OUTPUT"], values)
    except MetadataError as error:
        print(f"project_metadata: {error}", file=sys.stderr)
        if os.environ.get("GITHUB_ACTIONS") == "true":
            # An annotation on the run's page; "%" starts an escape there.
            print("::error::" + str(error).replace("%", "%25").replace("\n", "%0A"))
        return 1
    for value in values.values():
        print(value)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
