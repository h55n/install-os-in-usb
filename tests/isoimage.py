"""A tiny ISO9660 image writer, so the parsers are tested on real bytes."""

from __future__ import annotations

from install_os_in_usb.backends.linux_offline import SECTOR_SIZE


def _record(
    name: bytes, extent: int, size: int, directory: bool, multi_extent: bool = False
) -> bytes:
    length = 33 + len(name)
    if length % 2:
        length += 1
    record = bytearray(length)
    record[0] = length
    record[2:6] = extent.to_bytes(4, "little")
    record[6:10] = extent.to_bytes(4, "big")
    record[10:14] = size.to_bytes(4, "little")
    record[14:18] = size.to_bytes(4, "big")
    # Bit 1: a directory.  Bit 7: more extents of the same file follow.
    record[25] = (0x02 if directory else 0) | (0x80 if multi_extent else 0)
    record[32] = len(name)
    record[33 : 33 + len(name)] = name
    return bytes(record)


def build_iso(
    path, files: dict[str, bytes], label: str = "", multi_extent: tuple[str, ...] = ()
) -> str:
    """Write a minimal ISO9660 image containing ``files`` and return its path.

    ``multi_extent`` names the files to flag as continuing in another extent,
    which is how a file over 4 GiB - ``sources/install.wim`` on a current
    Windows image - appears in a directory.
    """
    tree: dict = {}
    for file_path, content in files.items():
        node = tree
        parts = file_path.split("/")
        for part in parts[:-1]:
            node = node.setdefault(part, {})
        node[parts[-1]] = content

    directory_lba: dict[str, int] = {}
    file_lba: dict[str, int] = {}
    next_lba = 20

    def assign_directories(node: dict, current: str) -> None:
        nonlocal next_lba
        directory_lba[current] = next_lba
        next_lba += 1
        for name, child in node.items():
            if isinstance(child, dict):
                assign_directories(child, f"{current}/{name}" if current else name)

    assign_directories(tree, "")
    for file_path in sorted(files):
        file_lba[file_path] = next_lba
        next_lba += 1

    directory_data: dict[str, bytes] = {}

    def build_directory(node: dict, current: str, parent_lba: int) -> bytes:
        records = [
            _record(b"\x00", directory_lba[current], 0, True),
            _record(b"\x01", parent_lba, 0, True),
        ]
        for name, child in node.items():
            child_path = f"{current}/{name}" if current else name
            if isinstance(child, dict):
                size = len(directory_data[child_path])
                records.append(
                    _record(name.upper().encode(), directory_lba[child_path], size, True)
                )
            else:
                records.append(
                    _record(
                        f"{name.upper()};1".encode(), file_lba[child_path], len(child),
                        False, child_path in multi_extent,
                    )
                )
        data = b"".join(records)
        return data + b"\x00" * (-len(data) % SECTOR_SIZE)

    def fill(node: dict, current: str, parent_lba: int) -> None:
        for name, child in node.items():
            if isinstance(child, dict):
                child_path = f"{current}/{name}" if current else name
                fill(child, child_path, directory_lba[current])
        directory_data[current] = build_directory(node, current, parent_lba)

    fill(tree, "", directory_lba[""])

    image = bytearray(SECTOR_SIZE * (next_lba + 1))
    pvd = bytearray(SECTOR_SIZE)
    pvd[0] = 1
    pvd[1:6] = b"CD001"
    pvd[6] = 1
    pvd[40:72] = label.encode("ascii").ljust(32)
    pvd[156 : 156 + 34] = _record(
        b"\x00", directory_lba[""], len(directory_data[""]), True
    )
    image[16 * SECTOR_SIZE : 17 * SECTOR_SIZE] = pvd
    for directory, data in directory_data.items():
        start = directory_lba[directory] * SECTOR_SIZE
        image[start : start + len(data)] = data
    for file_path, content in files.items():
        start = file_lba[file_path] * SECTOR_SIZE
        image[start : start + len(content)] = content
    path.write_bytes(image)
    return str(path)
