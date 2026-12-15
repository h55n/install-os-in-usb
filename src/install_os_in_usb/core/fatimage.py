"""A FAT12 "superfloppy" image with a few files in its root, built in memory.

VM mode needs to hand Windows Setup an answer file.  Setup looks for
``autounattend.xml`` at the root of removable drives, so the file travels on a
small virtual USB stick.  Building the image here avoids depending on
``mkfs.vfat``/``mtools`` (absent on Windows hosts) or on QEMU's experimental
``vvfat`` driver.

The layout is the classic 1.44 MB floppy: 512-byte sectors, one sector per
cluster, two FATs of nine sectors, 224 root entries.  Long names are written
with VFAT long-name entries, so ``autounattend.xml`` keeps its full name.
"""

from __future__ import annotations

import struct

SECTOR = 512
TOTAL_SECTORS = 2880
RESERVED_SECTORS = 1
FAT_COUNT = 2
FAT_SECTORS = 9
ROOT_ENTRIES = 224
ROOT_SECTORS = ROOT_ENTRIES * 32 // SECTOR
DATA_START = RESERVED_SECTORS + FAT_COUNT * FAT_SECTORS + ROOT_SECTORS
DATA_CLUSTERS = TOTAL_SECTORS - DATA_START
MEDIA = 0xF0

_ATTR_ARCHIVE = 0x20
_ATTR_VOLUME = 0x08
_ATTR_LFN = 0x0F
_LFN_CHARS = 13
_NAME_LENGTH = 8
_EXTENSION_LENGTH = 3
# 1980-01-01, the FAT epoch: a fixed date keeps the image reproducible.
_FAT_DATE = (0 << 9) | (1 << 5) | 1
_FAT12_END = 0xFFF


def short_name(name: str, index: int) -> bytes:
    """An 8.3 alias such as ``AUTOUN~1XML`` (11 bytes, space padded)."""
    stem, _, extension = name.upper().rpartition(".")
    if not stem:
        stem, extension = extension, ""
    keep = "".join(c for c in stem if c.isalnum())
    ext = "".join(c for c in extension if c.isalnum())[:_EXTENSION_LENGTH]
    fits = len(keep) <= _NAME_LENGTH and len(extension) <= _EXTENSION_LENGTH
    if fits and keep == stem and ext == extension:
        base = keep
    else:
        suffix = f"~{index}"
        base = keep[: _NAME_LENGTH - len(suffix)] + suffix
    return base.ljust(8).encode("ascii") + ext.ljust(3).encode("ascii")


def lfn_checksum(short: bytes) -> int:
    """The checksum every long-name entry carries of its 8.3 alias."""
    total = 0
    for byte in short:
        total = (((total & 1) << 7) + (total >> 1) + byte) & 0xFF
    return total


def _needs_long_name(name: str, short: bytes) -> bool:
    stem, _, ext = name.rpartition(".")
    rebuilt = (stem or ext).upper() + ("." + ext.upper() if stem else "")
    plain = short[:8].decode().rstrip() + ("." + short[8:].decode().rstrip() if stem else "")
    return rebuilt != plain or name != name.upper()


def _lfn_entries(name: str, short: bytes) -> list[bytes]:
    """Long-name entries, last part first, as they must appear on disk."""
    units = [*name.encode("utf-16-le")]
    chars = [units[i] | (units[i + 1] << 8) for i in range(0, len(units), 2)]
    if len(chars) % _LFN_CHARS:
        chars.append(0x0000)
        chars += [0xFFFF] * (-len(chars) % _LFN_CHARS)
    parts = [chars[i : i + _LFN_CHARS] for i in range(0, len(chars), _LFN_CHARS)]
    checksum = lfn_checksum(short)
    entries = []
    for number, part in enumerate(parts, start=1):
        sequence = number | (0x40 if number == len(parts) else 0)
        entry = bytearray(32)
        entry[0] = sequence
        entry[1:11] = struct.pack("<5H", *part[0:5])
        entry[11] = _ATTR_LFN
        entry[13] = checksum
        entry[14:26] = struct.pack("<6H", *part[5:11])
        entry[28:32] = struct.pack("<2H", *part[11:13])
        entries.append(bytes(entry))
    return list(reversed(entries))


def _directory_entry(short: bytes, attributes: int, cluster: int, size: int) -> bytes:
    return struct.pack(
        "<11sBBBHHHHHHHL",
        short,
        attributes,
        0,  # reserved
        0,  # creation time, tenths of a second
        0,  # creation time
        _FAT_DATE,  # creation date
        _FAT_DATE,  # last access date
        0,  # high cluster word (always 0 on FAT12)
        0,  # modification time
        _FAT_DATE,  # modification date
        cluster,
        size,
    )


def _set_fat12(fat: bytearray, cluster: int, value: int) -> None:
    offset = cluster * 3 // 2
    if cluster % 2 == 0:
        fat[offset] = value & 0xFF
        fat[offset + 1] = (fat[offset + 1] & 0xF0) | ((value >> 8) & 0x0F)
    else:
        fat[offset] = (fat[offset] & 0x0F) | ((value << 4) & 0xF0)
        fat[offset + 1] = (value >> 4) & 0xFF


def _boot_sector(label: bytes) -> bytes:
    sector = bytearray(SECTOR)
    sector[0:3] = b"\xeb\x3c\x90"
    sector[3:11] = b"MSWIN4.1"
    struct.pack_into(
        "<HBHBHHBHHHLL",
        sector,
        11,
        SECTOR,
        1,  # sectors per cluster
        RESERVED_SECTORS,
        FAT_COUNT,
        ROOT_ENTRIES,
        TOTAL_SECTORS,
        MEDIA,
        FAT_SECTORS,
        18,  # sectors per track
        2,  # heads
        0,  # hidden sectors
        0,  # large sector count (unused below 65536 sectors)
    )
    sector[36] = 0x00  # drive number
    sector[38] = 0x29  # extended boot signature
    sector[39:43] = b"IOUS"  # volume serial number
    sector[43:54] = label
    sector[54:62] = b"FAT12   "
    sector[510:512] = b"\x55\xaa"
    return bytes(sector)


def build_image(files: dict[str, bytes], label: str = "ANSWERS") -> bytes:
    """Return a FAT12 floppy image holding ``files`` in its root directory."""
    clusters_needed = sum(max(1, -(-len(data) // SECTOR)) for data in files.values())
    if clusters_needed > DATA_CLUSTERS:
        raise ValueError("files do not fit in a 1.44 MB image")
    volume_label = label.upper().encode("ascii")[:11].ljust(11)

    image = bytearray(TOTAL_SECTORS * SECTOR)
    image[0:SECTOR] = _boot_sector(volume_label)
    fat = bytearray(FAT_SECTORS * SECTOR)
    _set_fat12(fat, 0, 0xF00 | MEDIA)
    _set_fat12(fat, 1, _FAT12_END)

    entries = [_directory_entry(volume_label, _ATTR_VOLUME, 0, 0)]
    next_cluster = 2
    for index, (name, data) in enumerate(files.items(), start=1):
        alias = short_name(name, index)
        if _needs_long_name(name, alias):
            entries += _lfn_entries(name, alias)
        count = max(1, -(-len(data) // SECTOR))
        first = next_cluster if data else 0
        for offset in range(count if data else 0):
            cluster = next_cluster + offset
            _set_fat12(fat, cluster, _FAT12_END if offset == count - 1 else cluster + 1)
            start = (DATA_START + cluster - 2) * SECTOR
            chunk = data[offset * SECTOR : (offset + 1) * SECTOR]
            image[start : start + len(chunk)] = chunk
        if data:
            next_cluster += count
        entries.append(_directory_entry(alias, _ATTR_ARCHIVE, first, len(data)))

    if len(entries) > ROOT_ENTRIES:
        raise ValueError("too many files for the root directory")
    for copy in range(FAT_COUNT):
        start = (RESERVED_SECTORS + copy * FAT_SECTORS) * SECTOR
        image[start : start + len(fat)] = fat
    root_start = (RESERVED_SECTORS + FAT_COUNT * FAT_SECTORS) * SECTOR
    root = b"".join(entries)
    image[root_start : root_start + len(root)] = root
    return bytes(image)


def write_image(path: str, files: dict[str, bytes], label: str = "ANSWERS") -> str:
    """Write :func:`build_image` to ``path`` and return the path."""
    with open(path, "wb") as handle:
        handle.write(build_image(files, label))
    return path
