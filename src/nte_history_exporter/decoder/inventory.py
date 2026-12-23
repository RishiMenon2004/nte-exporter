"""Decode the account's inventory, which the server sends while logging in.

Items arrive in counted batches on the player's own channel. Every item starts
with the same fields; characters, arcs and equipment continue with their own.
See docs/packet-format.md.
"""

from __future__ import annotations

import re
import struct
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Iterator

from nte_history_exporter.decoder.lz4_block import decompress
from nte_history_exporter.decoder.unreal_bunch import ChannelAssembler, Message

DOTNET_EPOCH_TICKS = 621_355_968_000_000_000
DOTNET_TICKS_PER_SECOND = 10_000_000
MIN_TICKS = DOTNET_EPOCH_TICKS + 1_500_000_000 * DOTNET_TICKS_PER_SECOND
MAX_TICKS = DOTNET_EPOCH_TICKS + 4_102_444_800 * DOTNET_TICKS_PER_SECOND

# A length-prefixed, null-terminated ASCII name. The lookahead lets candidates
# overlap, so a chance match can't hide a real name behind it.
NAME = re.compile(rb"(?=([\x02-\x7f])\0\0\0([!-~]{1,126})\0)")
# Name number, instance ID, quantity, expiry ticks, acquired ticks.
ITEM_FIELDS = struct.Struct("<IQIQQ")
MAX_NAME_NUMBER = 1_000_000
MAX_STATS = 16
# The player's own channel, which only opens while logging in.
PLAYER_CHANNEL = 3

# Size, flags, unpacked size in bits, checksum. The size also counts the two
# bytes before it, which differ between logins; the flags never have.
PACKED_HEADER = struct.Struct("<H2sII")
PACKED_FLAGS = b"\x03\x01"
MAX_UNPACKED_BITS = 8 << 20

# Bit offsets from the end of the common item fields.
CHARACTER_LEVEL = 80
CHARACTER_ASCENSION = 112
CHARACTER_ARC = 144
CHARACTER_AWAKENING = 208
ARC_LEVEL = 96
ARC_ASCENSION = 128
ARC_REFINEMENT = 160
ARC_OWNER = 193
EQUIPMENT_LEVEL = 112
EQUIPMENT_OWNER = 144
EQUIPMENT_STATS = (258, 274)  # Before and since game version 1.6.


@dataclass(frozen=True)
class SubStat:
    stat_id: str
    value: float


@dataclass(frozen=True)
class InventoryItem:
    kind: str  # "character", "arc", "equipment" or "item"
    item_id: str
    instance_id: int
    quantity: int
    acquired_ticks: int
    level: int | None = None
    ascension: int | None = None
    awakening: int | None = None
    refinement: int | None = None
    arc_instance_id: int | None = None
    owner_instance_id: int | None = None
    main_stats: tuple[str, ...] = ()
    sub_stats: tuple[SubStat, ...] = ()

    @property
    def acquired_at(self) -> str:
        seconds = (self.acquired_ticks - DOTNET_EPOCH_TICKS) / DOTNET_TICKS_PER_SECOND
        return datetime.fromtimestamp(seconds, timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


@dataclass(frozen=True)
class InventorySnapshot:
    items: tuple[InventoryItem, ...]
    lost_bunches: int
    complete: bool = True  # False if the capture stopped while it was loading.

    def of_kind(self, kind: str) -> list[InventoryItem]:
        return [item for item in self.items if item.kind == kind]


class InventoryCollector:
    """Follows the server's connections and keeps the latest state of each item."""

    def __init__(self) -> None:
        self._connections: dict[tuple, ChannelAssembler] = {}
        # Items per login: the player's channel is reopened each time.
        self._logins: dict[tuple, dict[int, InventoryItem]] = {}

    def feed(self, connection: tuple, payload: bytes) -> bool:
        """Add one inbound UDP payload; returns whether it completed any items."""
        assembler = self._connections.setdefault(connection, ChannelAssembler())
        return self._store(connection, assembler.feed(payload))

    @property
    def logins(self) -> int:
        """How many logins have started, whether or not their items arrived."""
        return sum(assembler.opened[PLAYER_CHANNEL] for assembler in self._connections.values())

    def finish(self) -> None:
        for connection, assembler in self._connections.items():
            self._store(connection, assembler.flush())

    def snapshot(self) -> InventorySnapshot | None:
        """The latest login's inventory, or None if no login was captured."""
        for key in reversed(self._logins):
            items = self._logins[key]
            # The active team is also sent by itself, before the inventory. A
            # capture started in game only sees single items as they change.
            kinds = {item.kind for item in items.values()}
            if "character" in kinds and "item" in kinds and len(items) > 15:
                connection, channel, generation = key
                lost = self._connections[connection].lost.get((channel, generation), 0)
                owned = tuple(item for item in items.values() if item.quantity)
                return InventorySnapshot(owned, lost)
        return None

    def _store(self, connection: tuple, messages: list[Message]) -> bool:
        found = False
        for message in messages:
            items = parse_item_batch(message)
            if not items:
                items = [item for part in unpack(message) for item in parse_item_batch(part)]
            if items:
                key = (connection, message.channel, message.generation)
                self._logins.setdefault(key, {}).update(
                    (item.instance_id, item) for item in items
                )
                found = True
        return found


def unpack(message: Message) -> Iterator[Message]:
    """Decompress a message's packed parts, used for larger batches since 1.6.

    There can be several, at any position. The flags are too short to be sure
    of, so the sizes must also fit and the block unpack to exactly them.
    """
    size = message.bit_length // 8 + 1
    for shift in range(8):
        view = (message.data >> shift).to_bytes(size, "little")
        flags_at = view.find(PACKED_FLAGS, 2)
        while 0 <= flags_at <= size - PACKED_HEADER.size:
            start = flags_at - 2
            packed_size, _flags, bits, _checksum = PACKED_HEADER.unpack_from(view, start)
            block_start = start + PACKED_HEADER.size
            end = start - 2 + packed_size
            if block_start < end <= size and 0 < bits <= MAX_UNPACKED_BITS:
                data = decompress(view[block_start:end], (bits + 7) // 8)
                if data is not None:
                    yield Message(
                        message.channel, message.generation, int.from_bytes(data, "little"), bits
                    )
            flags_at = view.find(PACKED_FLAGS, flags_at + 1)


def parse_item_batch(message: Message) -> list[InventoryItem]:
    """Decode a message's items, or nothing unless its item count agrees."""
    heads = _item_heads(message)
    if not heads:
        return []
    # A 16-bit count and the first item's leading bit precede the first name.
    count_position = heads[0][0] - 17
    if count_position < 0 or _bits(message.data, count_position, 16) != len(heads):
        return []
    items = []
    for index, (_start, fields_end, item_id, values) in enumerate(heads):
        end = heads[index + 1][0] if index + 1 < len(heads) else message.bit_length
        tail = _bits(message.data, fields_end, end - fields_end)
        items.append(_make_item(item_id, values, tail, end - fields_end))
    return items


def _item_heads(message: Message) -> list[tuple[int, int, str, tuple]]:
    heads = []
    size = message.bit_length // 8 + 1
    for shift in range(8):
        view = (message.data >> shift).to_bytes(size, "little")
        for match in NAME.finditer(view):
            raw = match.group(2)
            fields_start = match.start() + 4 + len(raw) + 1
            fields_end = (fields_start + ITEM_FIELDS.size) * 8 + shift
            if match.group(1)[0] != len(raw) + 1 or fields_end > message.bit_length:
                continue
            number, instance_id, quantity, _expiry, ticks = ITEM_FIELDS.unpack_from(
                view, fields_start
            )
            if (
                instance_id
                and number <= MAX_NAME_NUMBER
                and MIN_TICKS <= ticks <= MAX_TICKS
            ):
                heads.append(
                    (
                        match.start() * 8 + shift,
                        fields_end,
                        _join_name(raw, number),
                        (instance_id, quantity, ticks),
                    )
                )
    return sorted(heads)


def _make_item(item_id: str, values: tuple, tail: int, length: int) -> InventoryItem:
    instance_id, quantity, ticks = values
    kind = "item"
    details: dict = {}
    if item_id.isdigit() and length >= CHARACTER_AWAKENING + 32:
        kind = "character"
        details = {
            "level": _bits(tail, CHARACTER_LEVEL, 32),
            "ascension": _bits(tail, CHARACTER_ASCENSION, 32),
            "arc_instance_id": _bits(tail, CHARACTER_ARC, 64) or None,
            "awakening": _bits(tail, CHARACTER_AWAKENING, 32),
        }
    elif item_id.casefold().startswith("fork_") and length >= ARC_OWNER + 64:
        kind = "arc"
        details = {
            "level": _bits(tail, ARC_LEVEL, 32),
            "ascension": _bits(tail, ARC_ASCENSION, 32),
            "refinement": _bits(tail, ARC_REFINEMENT, 32),
            "owner_instance_id": _bits(tail, ARC_OWNER, 64) or None,
        }
    elif stats := _equipment_stats(tail, length):
        kind = "equipment"
        details = {
            "level": _bits(tail, EQUIPMENT_LEVEL, 32),
            "owner_instance_id": _bits(tail, EQUIPMENT_OWNER, 64) or None,
            "main_stats": stats[0],
            "sub_stats": stats[1],
        }
    return InventoryItem(kind, item_id, instance_id, quantity, ticks, **details)


def _equipment_stats(
    tail: int, length: int
) -> tuple[tuple[str, ...], tuple[SubStat, ...]] | None:
    """Read main and sub stats; only equipment has at least one main stat."""
    for start in EQUIPMENT_STATS:
        if stats := _read_stats(tail, start, length):
            return stats
    return None


def _read_stats(
    tail: int, start: int, length: int
) -> tuple[tuple[str, ...], tuple[SubStat, ...]] | None:
    main_count = _bits(tail, start, 16)
    position = start + 16
    if not 0 < main_count <= MAX_STATS:
        return None
    main_stats = []
    for _ in range(main_count):
        name, position = _read_name(tail, position + 1, length)
        if name is None:
            return None
        main_stats.append(name)
    sub_count = _bits(tail, position, 16)
    position += 16
    if sub_count > MAX_STATS:
        return None
    sub_stats = []
    for _ in range(sub_count):
        name, position = _read_name(tail, position + 1, length)
        if name is None or position + 32 > length:
            return None
        value = struct.unpack("<f", _bits(tail, position, 32).to_bytes(4, "little"))[0]
        # The value is a 32-bit float, so more digits than this are noise.
        sub_stats.append(SubStat(name, float(f"{value:.6g}")))
        position += 32
    return tuple(main_stats), tuple(sub_stats)


def _read_name(data: int, position: int, length: int) -> tuple[str | None, int]:
    size = _bits(data, position, 32)
    end = position + 32 + size * 8
    if not 2 <= size <= 127 or end + 32 > length:
        return None, position
    raw = _bits(data, position + 32, size * 8).to_bytes(size, "little")
    if raw[-1] or not raw[:-1].isascii() or not raw[:-1].decode("ascii").isprintable():
        return None, position
    return _join_name(raw[:-1], _bits(data, end, 32)), end + 32


def _join_name(raw: bytes, number: int) -> str:
    """Unreal sends a name such as Food_10 as "Food" and the number 11."""
    name = raw.decode("ascii")
    return f"{name}_{number - 1}" if number else name


def _bits(data: int, position: int, count: int) -> int:
    return (data >> position) & ((1 << count) - 1)
