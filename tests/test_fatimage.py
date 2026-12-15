"""Tests for the FAT12 answer-file image.

The image is read back with a small, independent FAT12 reader written here
from the on-disk format, so the writer is not checked against itself.  (The
image was also loop-mounted with Linux's vfat driver while it was written.)
"""

from __future__ import annotations

import struct

import pytest

from install_os_in_usb.core import fatimage


def read_root(image: bytes) -> dict[str, bytes]:
    """Return {long or short name: content} for every file in the root."""
    (bytes_per_sector, per_cluster, reserved, fats, root_entries, _total, _media,
     fat_sectors) = struct.unpack_from("<HBHBHHBH", image, 11)
    assert image[510:512] == b"\x55\xaa"
    fat_start = reserved * bytes_per_sector
    root_start = (reserved + fats * fat_sectors) * bytes_per_sector
    data_start = root_start + root_entries * 32
    cluster_size = per_cluster * bytes_per_sector

    def next_cluster(cluster: int) -> int:
        offset = fat_start + cluster * 3 // 2
        pair = image[offset] | (image[offset + 1] << 8)
        return (pair >> 4) if cluster % 2 else (pair & 0xFFF)

    files: dict[str, bytes] = {}
    pending: list[str] = []
    for index in range(root_entries):
        entry = image[root_start + index * 32 : root_start + (index + 1) * 32]
        if entry[0] == 0:
            break
        if entry[11] == 0x0F:  # long-name part, last part first
            raw = entry[1:11] + entry[14:26] + entry[28:32]
            chars = struct.unpack("<13H", raw)
            part = "".join(chr(c) for c in chars if c not in (0x0000, 0xFFFF))
            pending.insert(0, part)
            continue
        if entry[11] & 0x08:  # volume label
            continue
        short = entry[:8].decode().rstrip() + "." + entry[8:11].decode().rstrip()
        name = "".join(pending) or short
        pending = []
        cluster, size = struct.unpack_from("<HL", entry, 26)
        content = b""
        while cluster and cluster < 0xFF8 and len(content) < size:
            start = data_start + (cluster - 2) * cluster_size
            content += image[start : start + cluster_size]
            cluster = next_cluster(cluster)
        files[name] = content[:size]
    return files


def test_the_image_has_the_size_of_a_floppy():
    image = fatimage.build_image({"a.txt": b"x"})
    assert len(image) == fatimage.TOTAL_SECTORS * fatimage.SECTOR
    assert image[54:62] == b"FAT12   "


def test_files_read_back_with_their_long_names():
    xml = b"<unattend/>" * 200  # 2200 bytes: five clusters
    image = fatimage.build_image({"autounattend.xml": xml, "README.TXT": b"ciao"})
    assert read_root(image) == {"autounattend.xml": xml, "README.TXT": b"ciao"}


def test_an_empty_file_has_no_cluster():
    assert read_root(fatimage.build_image({"empty.txt": b""})) == {"empty.txt": b""}


def test_the_label_is_written_in_the_boot_sector():
    image = fatimage.build_image({"a": b"1"}, label="answers")
    assert image[43:54] == b"ANSWERS    "


def test_short_names_follow_the_8_3_rules():
    assert fatimage.short_name("autounattend.xml", 1) == b"AUTOUN~1XML"
    assert fatimage.short_name("README.TXT", 1) == b"README  TXT"


def test_the_long_name_checksum_matches_the_specification():
    # Computed by hand with the rotate-right-and-add rule of the FAT spec.
    total = 0
    for byte in b"AUTOUN~1XML":
        total = (((total & 1) << 7) + (total >> 1) + byte) & 0xFF
    assert fatimage.lfn_checksum(b"AUTOUN~1XML") == total


def test_too_much_data_is_refused():
    with pytest.raises(ValueError, match="fit"):
        fatimage.build_image({"big.bin": b"\x00" * (2 * 1024 * 1024)})


def test_write_image_writes_the_file(tmp_path):
    path = tmp_path / "answers.img"
    fatimage.write_image(str(path), {"autounattend.xml": b"<x/>"})
    assert read_root(path.read_bytes()) == {"autounattend.xml": b"<x/>"}
