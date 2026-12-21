"""The streams at the top of an OLE2 compound file — what says which Office
97–2003 format a file is (2026-10-28).

A `.doc`, a `.ppt` and an `.xls` are all compound files, a small file system
inside one file; what tells them apart is the name of a stream in its root
storage (`WordDocument`, `PowerPoint Document`, `Workbook`). The directory
holding those names can sit anywhere in the file, so it is found the way a
reader finds it: from the header, along the allocation table, reading the
directory sectors and the allocation sectors that chain them — a few KB of a
file of any size, never a copy of it.

The office plugin (`mpa_office_plugin`) and its converter
(`mpa_office_convert`) both read it: they are deployed apart and share no
package but the SDK, so the reader lives here. It needs nothing but the
standard library, which keeps the converter's box as small as it was.
"""
from __future__ import annotations

import struct

#: The signature every compound file starts with.
MAGIC = bytes.fromhex("d0cf11e0a1b11ae1")

_END = 0xFFFFFFFE      # ENDOFCHAIN
_NONE = 0xFFFFFFFF     # NOSTREAM, FREESECT
_ENTRY = 128
_STREAM, _ROOT = 2, 5
#: More directory entries than any Office file has; past it, a directory is
#: taken to be damaged rather than walked.
_MAX_ENTRIES = 1 << 16


def is_compound(data: bytes) -> bool:
    return data[:8] == MAGIC


def streams(data: bytes) -> frozenset[str]:
    """The names of the streams in the root storage, lower-cased (the
    applications do not care about case: Apache POI bug 47950 is a Word file
    with `WORDDOCUMENT`). Empty for anything that is not a readable compound
    file."""
    if not is_compound(data) or len(data) < 512:
        return frozenset()
    try:
        return frozenset(_streams(data))
    except (struct.error, ValueError, IndexError):
        return frozenset()


def _streams(data: bytes) -> set[str]:
    shift, = struct.unpack_from("<H", data, 30)
    if shift not in (9, 12):
        raise ValueError("sector size")
    size = 1 << shift
    per = size // 4
    first_dir, = struct.unpack_from("<I", data, 48)
    difat_first, difat_count = struct.unpack_from("<II", data, 68)
    header_fat = struct.unpack_from("<109I", data, 76)

    def at(sector: int) -> int:
        offset = (sector + 1) * size
        if sector >= _END or offset + size > len(data):
            raise ValueError("sector out of the file")
        return offset

    def fat_sector(index: int) -> int:
        """The sector holding the `index`-th block of the allocation table:
        the first 109 are named in the header, the rest along the DIFAT."""
        if index < 109:
            return header_fat[index]
        index -= 109
        sector = difat_first
        for _ in range(difat_count):
            if index < per - 1:
                return struct.unpack_from("<I", data, at(sector) + 4 * index)[0]
            index -= per - 1
            sector = struct.unpack_from("<I", data, at(sector) + 4 * (per - 1))[0]
        raise ValueError("allocation table out of the DIFAT")

    def after(sector: int) -> int:
        block = fat_sector(sector // per)
        return struct.unpack_from("<I", data, at(block) + 4 * (sector % per))[0]

    entries: list[int] = []
    sector, seen = first_dir, set()
    while sector != _END:
        if sector in seen or len(entries) >= _MAX_ENTRIES:
            raise ValueError("directory chain loops")
        seen.add(sector)
        start = at(sector)
        entries.extend(range(start, start + size, _ENTRY))
        sector = after(sector)

    def entry(i: int) -> tuple[str, int, int, int, int]:
        offset = entries[i]
        length, kind = struct.unpack_from("<HB", data, offset + 64)
        left, right, child = struct.unpack_from("<III", data, offset + 68)
        name = data[offset:offset + max(0, min(length, 64) - 2)]
        return name.decode("utf-16-le", "replace"), kind, left, right, child

    _, kind, _, _, child = entry(0)
    if kind != _ROOT:
        raise ValueError("no root entry")
    # The root's children are a tree of siblings; their own children are
    # inside other storages, an embedded object's, and not this file's.
    found: set[str] = set()
    todo, visited = [child], set()
    while todo:
        i = todo.pop()
        if i == _NONE or i in visited:
            continue
        visited.add(i)
        name, kind, left, right, _ = entry(i)
        if kind == _STREAM:
            found.add(name.lower())
        todo += (left, right)
    return found
