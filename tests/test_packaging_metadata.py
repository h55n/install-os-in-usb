"""Tests for ``packaging/project_metadata.py``.

It is the one place the package builds and their workflows read
``pyproject.toml`` through, so it decides which versions can be packaged, how
a pre-release is spelled for dpkg, and whether a release tag belongs to the
version in the tree.  It is not part of the installed program and is loaded
from its file.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def load_module():
    path = ROOT / "packaging" / "project_metadata.py"
    spec = importlib.util.spec_from_file_location("project_metadata", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


metadata = load_module()

PYPROJECT = """\
[project]
name = "install-os-in-usb"
version = "{version}"
license = "GPL-3.0-or-later"
authors = [{{name = "{publisher}", email = "info@example.org"}}]

[project.urls]
Homepage = "https://example.org/install-os-in-usb"
"""


def write_pyproject(folder: Path, version: str = "0.5.0", publisher: str = "Example APS") -> Path:
    text = PYPROJECT.format(version=version, publisher=publisher)
    (folder / "pyproject.toml").write_text(text, encoding="utf-8")
    return folder


# --- which versions can be packaged, and how dpkg has to read them


@pytest.mark.parametrize("version", ["0.4.0", "1.0", "2", "10.20.30.40"])
def test_a_final_version_is_packaged_as_it_is(version):
    assert metadata.debian_version(version) == version


@pytest.mark.parametrize(
    ("version", "packaged"),
    [
        ("0.5.0a1", "0.5.0~a1"),
        ("0.5.0b2", "0.5.0~b2"),
        ("0.5.0rc1", "0.5.0~rc1"),
        ("1.0rc10", "1.0~rc10"),
        ("0.5.0a0", "0.5.0~a0"),
    ],
)
def test_a_pre_release_gets_the_tilde_debian_writes(version, packaged):
    assert metadata.debian_version(version) == packaged


@pytest.mark.parametrize(
    "version",
    [
        # No Debian spelling that sorts as PEP 440 does.
        "0.5.0.dev1",
        "0.5.0.post1",
        "0.5.0+local",
        "0.5.0rc1.dev2",
        "0.5.0rc1.post1",
        "1!0.5.0",
        # Spellings PEP 440 accepts but normalises: the wheel would be named
        # 0.5.0rc1 and the packages something else.
        "0.5.0-rc1",
        "0.5.0.rc1",
        "0.5.0RC1",
        "0.5.0c1",
        "0.5.0alpha1",
        "0.5.0rc",
        "0.5.0rc01",
        "0.05.0",
        "v0.5.0",
        # Not versions at all.
        "",
        "0.5.",
        "0.5.0~rc1",
        "0.5.0\n",
        "0.5.0 ",
        # Digits, but not the ones a version is written with.
        "\u0660.\u0665.\u0660",
    ],
)
def test_a_version_that_cannot_be_packaged_is_refused(version):
    with pytest.raises(metadata.MetadataError) as error:
        metadata.debian_version(version)
    assert "0.5.0rc1" in str(error.value)  # the message shows what is accepted


# --- the release tag


@pytest.mark.parametrize(
    ("tag", "version"),
    [
        ("v0.4.0", "0.4.0"),
        ("0.4.0", "0.4.0"),
        ("v0.5.0rc1", "0.5.0rc1"),
        ("v0.5.0-rc1", "0.5.0rc1"),
        ("v0.5.0-rc.1", "0.5.0rc1"),
        ("v0.5.0.RC1", "0.5.0rc1"),
        ("v0.5.0c1", "0.5.0rc1"),
        ("v0.5.0-pre1", "0.5.0rc1"),
        ("v0.5.0-alpha.2", "0.5.0a2"),
        ("v0.5.0beta3", "0.5.0b3"),
        ("v0.5.0rc", "0.5.0rc0"),
        ("v0.05.00", "0.5.0"),
        ("v1.0", "1.0"),
    ],
)
def test_a_tag_stands_for_the_version_pep_440_reads_in_it(tag, version):
    assert metadata.version_of_tag(tag) == version
    metadata.check_tag(tag, version)


@pytest.mark.parametrize(
    "tag", ["", "v", "main", "release-0.4.0", "v0.4.0-final", "v0.4.0.dev1", "v0.4.0 ", "0.4.0\n"]
)
def test_a_tag_that_is_not_such_a_version_stands_for_nothing(tag):
    assert metadata.version_of_tag(tag) is None


@pytest.mark.parametrize(
    ("tag", "version"),
    [
        ("v0.4.0", "0.3.0"),
        ("v0.4.0", "0.4.0rc1"),
        ("v0.4.0rc1", "0.4.0"),
        ("v0.4.0rc1", "0.4.0rc2"),
        ("v0.4", "0.4.0"),
        ("main", "0.4.0"),
    ],
)
def test_a_tag_for_another_version_is_refused(tag, version):
    with pytest.raises(metadata.MetadataError) as error:
        metadata.check_tag(tag, version)
    assert str(error.value) == f"Tag {tag} does not match the package version {version}"


# --- reading pyproject.toml


def test_the_fields_come_from_pyproject(tmp_path):
    project = metadata.load(write_pyproject(tmp_path, "0.5.0rc1"))
    assert project == metadata.Project(
        name="install-os-in-usb",
        version="0.5.0rc1",
        debian_version="0.5.0~rc1",
        publisher="Example APS",
        contact="info@example.org",
        maintainer="Example APS <info@example.org>",
        homepage="https://example.org/install-os-in-usb",
        license="GPL-3.0-or-later",
    )


def test_this_project_can_be_packaged():
    project = metadata.load()
    assert project.name == "install-os-in-usb"
    assert metadata.debian_version(project.version) == project.debian_version


def test_a_version_that_cannot_be_packaged_stops_the_reading(tmp_path):
    with pytest.raises(metadata.MetadataError, match=r"0\.5\.0\.dev1"):
        metadata.load(write_pyproject(tmp_path, "0.5.0.dev1"))


def test_a_field_the_packages_need_must_be_there(tmp_path):
    write_pyproject(tmp_path)
    path = tmp_path / "pyproject.toml"
    path.write_text(path.read_text(encoding="utf-8").replace("Homepage", "Home"), encoding="utf-8")
    with pytest.raises(metadata.MetadataError, match=r"urls\.Homepage"):
        metadata.load(tmp_path)


def test_a_field_must_be_one_line(tmp_path):
    """Each value becomes a line of a control file or a workflow output."""
    with pytest.raises(metadata.MetadataError, match="publisher"):
        metadata.load(write_pyproject(tmp_path, publisher="Example\\nMaintainer: someone else"))


# --- as a program


def test_it_prints_one_field_per_line(capsys):
    project = metadata.load()
    assert metadata.main(["version"]) == 0
    assert capsys.readouterr().out == f"{project.version}\n"
    assert metadata.main(["publisher", "homepage", "debian-version"]) == 0
    assert capsys.readouterr().out.splitlines() == [
        project.publisher,
        project.homepage,
        project.debian_version,
    ]


def test_the_right_tag_passes_and_the_wrong_one_fails(capsys, monkeypatch):
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    project = metadata.load()
    assert metadata.main(["--tag", f"v{project.version}", "version"]) == 0
    capsys.readouterr()

    assert metadata.main(["--tag", "v0.0.1", "version"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""  # nothing a script could take for the version
    assert f"Tag v0.0.1 does not match the package version {project.version}" in captured.err


def test_in_a_workflow_the_failure_is_an_annotation(capsys, monkeypatch):
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    assert metadata.main(["--tag", "100%0Av0.0.1", "version"]) == 1
    out = capsys.readouterr().out
    assert out.startswith("::error::Tag 100%250Av0.0.1 does not match")
    assert out.count("\n") == 1


def parse_outputs(text: str) -> dict[str, str]:
    """Read a GITHUB_OUTPUT file the way the runner does."""
    outputs = {}
    lines = iter(text.split("\n"))
    for line in lines:
        if not line:
            continue
        name, _, delimiter = line.partition("<<")
        assert delimiter, f"not in the delimiter form: {line!r}"
        value = []
        for following in lines:
            if following == delimiter:
                break
            value.append(following)
        outputs[name] = "\n".join(value)
    return outputs


def test_the_fields_become_step_outputs(tmp_path, capsys, monkeypatch):
    output = tmp_path / "output"
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    project = metadata.load()
    assert metadata.main(["--github-output", "version", "debian-version"]) == 0
    assert parse_outputs(output.read_text(encoding="utf-8")) == {
        "version": project.version,
        "debian-version": project.debian_version,
    }
    assert capsys.readouterr().out.splitlines() == [project.version, project.debian_version]


def test_a_value_cannot_define_a_second_output(tmp_path):
    """What ``echo "version=$version" >> "$GITHUB_OUTPUT"`` allowed: a value
    with a line break in it wrote a line of its own into the file."""
    output = tmp_path / "output"
    hostile = "0.4.0\ninjected=yes"
    metadata.write_outputs(str(output), {"version": hostile})
    assert parse_outputs(output.read_text(encoding="utf-8")) == {"version": hostile}


def test_outputs_need_a_workflow_step(capsys, monkeypatch):
    monkeypatch.delenv("GITHUB_OUTPUT", raising=False)
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    assert metadata.main(["--github-output", "version"]) == 1
    assert "GITHUB_OUTPUT" in capsys.readouterr().err
