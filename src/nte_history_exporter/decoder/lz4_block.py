"""Decompress raw LZ4 blocks, the format the game packs large messages with."""

from __future__ import annotations

MIN_MATCH = 4


def decompress(block: bytes, size: int) -> bytes | None:
    """Unpack a block, or return None unless it yields exactly ``size`` bytes."""
    output = bytearray()
    position = 0
    try:
        while True:
            token = block[position]
            length, position = _length(block, position + 1, token >> 4)
            literals = block[position : position + length]
            if len(literals) != length:
                return None
            output += literals
            position += length
            if position == len(block):  # The last sequence is literals only.
                return bytes(output) if len(output) == size else None
            offset = block[position] | block[position + 1] << 8
            length, position = _length(block, position + 2, token & 15)
            length += MIN_MATCH
            if not 0 < offset <= len(output) or len(output) + length > size:
                return None
            # A match may overlap the bytes it is producing.
            pattern = bytes(output[-offset:][:length])
            output += (pattern * (length // len(pattern) + 1))[:length]
    except IndexError:
        return None


def _length(block: bytes, position: int, value: int) -> tuple[int, int]:
    if value == 15:
        while True:
            extra = block[position]
            position += 1
            value += extra
            if extra != 255:
                break
    return value, position
