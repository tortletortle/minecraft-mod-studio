from __future__ import annotations

import gzip
import struct
from typing import Any


TAG_END = 0
TAG_BYTE = 1
TAG_SHORT = 2
TAG_INT = 3
TAG_LONG = 4
TAG_FLOAT = 5
TAG_DOUBLE = 6
TAG_BYTE_ARRAY = 7
TAG_STRING = 8
TAG_LIST = 9
TAG_COMPOUND = 10


def _string(value: str) -> bytes:
    # Java DataOutput.writeUTF encodes UTF-16 code units and uses C0 80 for NUL.
    units = value.encode("utf-16-be", errors="surrogatepass")
    raw = bytearray()
    for (unit,) in struct.iter_unpack(">H", units):
        if 0 < unit < 0x80:
            raw.append(unit)
        elif unit < 0x800:
            raw.extend((0xC0 | unit >> 6, 0x80 | (unit & 0x3F)))
        else:
            raw.extend((0xE0 | unit >> 12, 0x80 | ((unit >> 6) & 0x3F), 0x80 | (unit & 0x3F)))
    if len(raw) > 65535:
        raise ValueError("NBT string exceeds the 65535-byte limit")
    return struct.pack(">H", len(raw)) + raw


def _tag(tag_type: int, name: str, payload: bytes) -> bytes:
    return bytes((tag_type,)) + _string(name) + payload


def _compound_payload(entries: list[tuple[int, str, bytes]]) -> bytes:
    return b"".join(_tag(tag_type, name, payload) for tag_type, name, payload in entries) + bytes((TAG_END,))


def _int_payload(value: int) -> bytes:
    if type(value) is not int or not -(2**31) <= value < 2**31:
        raise ValueError("NBT int must be a signed 32-bit integer")
    return struct.pack(">i", value)


def _int_list_payload(values: list[int]) -> bytes:
    return bytes((TAG_INT,)) + struct.pack(">i", len(values)) + b"".join(_int_payload(value) for value in values)


def _string_list_payload(values: list[str]) -> bytes:
    return bytes((TAG_STRING,)) + struct.pack(">i", len(values)) + b"".join(_string(value) for value in values)


def _palette_entry(entry: dict[str, Any]) -> bytes:
    name = entry.get("Name")
    if not isinstance(name, str) or not name:
        raise ValueError("palette entries require a block Name")
    tags = [(TAG_STRING, "Name", _string(name))]
    properties = entry.get("Properties", {})
    if properties:
        if not isinstance(properties, dict):
            raise ValueError("palette Properties must be an object")
        property_tags = []
        for key, value in sorted(properties.items()):
            if not isinstance(key, str) or not isinstance(value, str):
                raise ValueError("palette properties must map strings to strings")
            property_tags.append((TAG_STRING, key, _string(value)))
        tags.append((TAG_COMPOUND, "Properties", _compound_payload(property_tags)))
    return _compound_payload(tags)


def _palette_list_payload(entries: list[dict[str, Any]]) -> bytes:
    return bytes((TAG_COMPOUND,)) + struct.pack(">i", len(entries)) + b"".join(_palette_entry(item) for item in entries)


def _block_entry(entry: dict[str, Any]) -> bytes:
    state = entry.get("state")
    pos = entry.get("pos")
    if type(state) is not int or state < 0:
        raise ValueError("block state index must be a non-negative integer")
    if not isinstance(pos, list) or len(pos) != 3 or any(type(value) is not int for value in pos):
        raise ValueError("block position must contain three integers")
    return _compound_payload([
        (TAG_INT, "state", _int_payload(state)),
        (TAG_LIST, "pos", _int_list_payload(pos)),
    ])


def _blocks_list_payload(entries: list[dict[str, Any]]) -> bytes:
    return bytes((TAG_COMPOUND,)) + struct.pack(">i", len(entries)) + b"".join(_block_entry(item) for item in entries)


def encode_structure_nbt(
    data_version: int,
    size: list[int],
    palette: list[dict[str, Any]],
    blocks: list[dict[str, Any]],
    author: str = "Minecraft Mod Studio",
) -> bytes:
    """Encode the modern Java structure NBT root and return a deterministic gzip-compressed .nbt."""
    if type(data_version) is not int or data_version < 1:
        raise ValueError("data_version must be a positive integer")
    if not isinstance(size, list) or len(size) != 3 or any(type(value) is not int or value < 1 for value in size):
        raise ValueError("size must contain three positive integers")
    if not isinstance(palette, list) or not palette:
        raise ValueError("structure palette must not be empty")
    if not isinstance(blocks, list):
        raise ValueError("structure blocks must be an array")
    root = _compound_payload([
        (TAG_INT, "DataVersion", _int_payload(data_version)),
        (TAG_LIST, "size", _int_list_payload(size)),
        (TAG_LIST, "palette", _palette_list_payload(palette)),
        (TAG_LIST, "blocks", _blocks_list_payload(blocks)),
        (TAG_LIST, "entities", bytes((TAG_COMPOUND,)) + struct.pack(">i", 0)),
        (TAG_STRING, "author", _string(author)),
    ])
    raw = bytes((TAG_COMPOUND,)) + _string("") + root
    return gzip.compress(raw, compresslevel=9, mtime=0)
