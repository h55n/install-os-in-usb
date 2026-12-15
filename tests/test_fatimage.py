"""Tests for the FAT12 answer-file image.

The image is read back with a small, independent FAT12 reader written here
from the on-disk format, so the writer is not checked against itself.  (The
image was also loop-mounted with Linux's vfat driver while it was written.)
The second half checks the details that reader skips and a driver does not.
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


# ----------------------------------------------------------------------
# The details a real FAT driver checks and read_root() above does not
# ----------------------------------------------------------------------
# Windows Setup looks for "autounattend.xml" and for nothing else.  A driver
# that finds a long name it cannot trust - wrong checksum, wrong numbering,
# no "last" flag - drops it in silence and shows the 8.3 alias AUTOUN~1.XML,
# and the answer file is then never read.  read_root() joins the long-name
# parts without looking at any of that, so every test above would pass on
# such an image.  The checks below are the ones Linux's vfat driver makes.
def spec_checksum(short: bytes) -> int:
    """The long-name checksum, written out from the FAT specification."""
    total = 0
    for byte in short:
        total = ((0x80 if total & 1 else 0) + (total >> 1) + byte) & 0xFF
    return total


def layout(image: bytes) -> tuple[int, int, int, int]:
    """``(fat_start, fat_size, root_start, root_entries)`` from the boot sector."""
    (bytes_per_sector, _per_cluster, reserved, fats, root_entries, _total, _media,
     fat_sectors) = struct.unpack_from("<HBHBHHBH", image, 11)
    fat_start = reserved * bytes_per_sector
    root_start = (reserved + fats * fat_sectors) * bytes_per_sector
    return fat_start, fat_sectors * bytes_per_sector, root_start, root_entries


def fat_entry(image: bytes, cluster: int) -> int:
    offset = layout(image)[0] + cluster * 3 // 2
    pair = image[offset] | (image[offset + 1] << 8)
    return (pair >> 4) if cluster % 2 else (pair & 0xFFF)


def long_names(image: bytes) -> dict[str, bytes]:
    """``{long name: 8.3 entry}``, refusing what a real driver would refuse."""
    _fat_start, _fat_size, root_start, root_entries = layout(image)
    names: dict[str, bytes] = {}
    parts: list[bytes] = []
    for index in range(root_entries):
        entry = image[root_start + index * 32 : root_start + (index + 1) * 32]
        if entry[0] == 0:
            break
        if entry[11] == 0x0F:
            parts.append(entry)
            continue
        if entry[11] & 0x08 or not parts:
            assert not parts, "long-name entries followed by something that is not a file"
            continue
        # On disk the last part comes first and carries the 0x40 flag; the
        # numbers then count down to 1 right before the 8.3 entry.
        assert parts[0][0] == len(parts) | 0x40, "first entry is not flagged as the last part"
        assert [part[0] & 0x3F for part in parts] == list(range(len(parts), 0, -1))
        assert all(not part[0] & 0x40 for part in parts[1:]), "more than one 'last' flag"
        units: list[int] = []
        for part in reversed(parts):
            assert part[12] == 0, "long-name entry type must be 0"
            assert part[26:28] == b"\x00\x00", "long-name entry must have no cluster"
            assert part[13] == spec_checksum(entry[:11]), "checksum does not match the 8.3 name"
            units += struct.unpack("<13H", part[1:11] + part[14:26] + part[28:32])
        # The name ends at a 0x0000 and is padded with 0xFFFF, unless it
        # fills its entries exactly.
        end = units.index(0) if 0 in units else len(units)
        assert all(unit == 0xFFFF for unit in units[end + 1 :]), "bad padding after the name"
        assert len(units) - end < 13, "a whole entry of padding"
        names["".join(chr(unit) for unit in units[:end])] = entry
        parts = []
    assert not parts, "long-name entries with no file after them"
    return names


@pytest.mark.parametrize(
    "name",
    [
        "autounattend.xml",  # 16 characters: two entries, the second padded
        "thirteen.char",  # exactly one entry: no terminator, no padding
        "twenty-six-characters.text",  # exactly two entries
        "a.b",  # mixed case alone is a reason for a long name
        "Un nome lungo con spazi e accenti àèìòù.xml",
    ],
)
def test_long_names_are_written_the_way_a_driver_checks_them(name):
    image = fatimage.build_image({"FIRST.TXT": b"1", name: b"data", "LAST.TXT": b"2"})
    assert name in long_names(image)
    assert read_root(image)[name] == b"data"


def test_the_checksum_on_disk_is_the_one_of_the_alias_that_follows():
    image = fatimage.build_image({"autounattend.xml": b"<x/>"})
    entry = long_names(image)["autounattend.xml"]
    assert entry[:11] == b"AUTOUN~1XML"
    _fat_start, _fat_size, root_start, _entries = layout(image)
    # Entry 0 is the volume label; 1 and 2 are the two long-name parts.
    assert image[root_start + 32 + 13] == image[root_start + 64 + 13] == spec_checksum(entry[:11])


@pytest.mark.parametrize(
    ("offset", "what"),
    [(13, "checksum"), (0, "first entry is not flagged"), (12, "type"), (26, "cluster")],
)
def test_the_checks_above_do_fail_on_a_damaged_long_name(offset, what):
    # The point of this section: a wrong byte in a long-name entry must be
    # something these tests can see.  read_root() sees none of these four.
    image = bytearray(fatimage.build_image({"autounattend.xml": b"<x/>"}))
    root_start = layout(bytes(image))[2]
    image[root_start + 32 + offset] ^= 0x15
    assert read_root(bytes(image)) == {"autounattend.xml": b"<x/>"}
    with pytest.raises(AssertionError, match=what):
        long_names(bytes(image))


def test_every_cluster_chain_ends_and_the_rest_of_the_table_is_free():
    files = {"autounattend.xml": b"<unattend/>" * 200, "one.txt": b"x", "empty.txt": b""}
    image = fatimage.build_image(files)
    used: set[int] = set()
    for name, entry in {**long_names(image)}.items():
        cluster, size = struct.unpack_from("<HL", entry, 26)
        chain = []
        while cluster:
            assert 2 <= cluster < fatimage.DATA_CLUSTERS + 2, f"{name}: cluster out of range"
            assert cluster not in used, f"{name}: cluster {cluster} used twice"
            used.add(cluster)
            chain.append(cluster)
            following = fat_entry(image, cluster)
            if following >= 0xFF8:  # end of chain
                break
            cluster = following
        assert len(chain) == -(-size // fatimage.SECTOR), f"{name}: chain length"
        assert not chain or fat_entry(image, chain[-1]) >= 0xFF8, f"{name}: chain has no end"
    assert len(used) == 5 + 1 + 0
    # The two reserved entries, then nothing allocated that no file owns.
    assert fat_entry(image, 0) == 0xF00 | fatimage.MEDIA
    assert fat_entry(image, 1) == 0xFFF
    free = set(range(2, fatimage.DATA_CLUSTERS + 2)) - used
    assert all(fat_entry(image, cluster) == 0 for cluster in free)


def test_the_two_copies_of_the_table_are_identical():
    image = fatimage.build_image({"autounattend.xml": b"<unattend/>" * 500, "b.txt": b"y"})
    fat_start, fat_size, _root_start, _entries = layout(image)
    first = image[fat_start : fat_start + fat_size]
    assert any(first)
    assert image[fat_start + fat_size : fat_start + 2 * fat_size] == first


def test_the_image_takes_exactly_what_fits_and_not_a_byte_more():
    capacity = fatimage.DATA_CLUSTERS * fatimage.SECTOR
    full = bytes(range(256)) * (capacity // 256) + b"\x7f" * (capacity % 256)
    image = fatimage.build_image({"full.bin": full})
    assert len(image) == fatimage.TOTAL_SECTORS * fatimage.SECTOR
    assert read_root(image) == {"full.bin": full}
    # The last cluster is the last sector of the image, and it ends the chain.
    assert image[-fatimage.SECTOR :] == full[-fatimage.SECTOR :]
    assert fat_entry(image, fatimage.DATA_CLUSTERS + 1) >= 0xFF8
    with pytest.raises(ValueError, match="fit"):
        fatimage.build_image({"full.bin": full + b"\x00"})
