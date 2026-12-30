"""Minimal protobuf wire-format codec.

Messages are kept as an ordered list of raw fields, so a message can be edited
and written back without losing fields this project does not know about.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass

VARINT, FIXED64, BYTES, FIXED32 = 0, 1, 2, 5


class WireError(ValueError):
    """The data is not a valid protobuf message."""


@dataclass
class Field:
    number: int
    wire: int
    value: int | bytes


def read_varint(buf: bytes, pos: int) -> tuple[int, int]:
    result = shift = 0
    while True:
        if pos >= len(buf):
            raise WireError("truncated varint")
        byte = buf[pos]
        pos += 1
        result |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return result, pos
        shift += 7
        if shift > 63:
            raise WireError("varint too long")


def write_varint(value: int) -> bytes:
    value &= (1 << 64) - 1
    out = bytearray()
    while value > 0x7F:
        out.append(value & 0x7F | 0x80)
        value >>= 7
    out.append(value)
    return bytes(out)


def parse(buf: bytes) -> list[Field]:
    fields = []
    pos = 0
    while pos < len(buf):
        key, pos = read_varint(buf, pos)
        number, wire = key >> 3, key & 7
        if number == 0:
            raise WireError("field number 0")
        if wire == VARINT:
            value, pos = read_varint(buf, pos)
        elif wire in (BYTES, FIXED32, FIXED64):
            if wire == BYTES:
                size, pos = read_varint(buf, pos)
            else:
                size = 4 if wire == FIXED32 else 8
            if pos + size > len(buf):
                raise WireError("truncated field")
            value = bytes(buf[pos : pos + size])
            pos += size
        else:
            raise WireError(f"unsupported wire type {wire}")
        fields.append(Field(number, wire, value))
    return fields


def serialize(fields: list[Field]) -> bytes:
    out = bytearray()
    for f in fields:
        out += write_varint(f.number << 3 | f.wire)
        if f.wire == VARINT:
            out += write_varint(f.value)
        else:
            if f.wire == BYTES:
                out += write_varint(len(f.value))
            out += f.value
    return bytes(out)


def zigzag(value: int) -> int:
    return value >> 1 ^ -(value & 1)


def signed(value: int) -> int:
    return value - (1 << 64) if value >> 63 else value


def uint(number: int, value: int) -> Field:
    return Field(number, VARINT, value)


def text(number: int, value: str) -> Field:
    return Field(number, BYTES, value.encode())


def message(number: int, fields: list[Field]) -> Field:
    return Field(number, BYTES, serialize(fields))


def float32(number: int, value: float) -> Field:
    return Field(number, FIXED32, struct.pack("<f", value))
