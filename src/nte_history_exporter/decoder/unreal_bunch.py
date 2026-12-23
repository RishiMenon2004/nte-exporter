"""Reassemble reliable Unreal Engine channel data from the game's UDP packets.

Larger server messages are split into partial bunches at arbitrary bit
positions, so they can only be read after following the engine's own framing.
See docs/packet-format.md.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field

CHANNEL_SEQUENCE_RANGE = 1024
MIN_PACKET_BYTES = 12
# Give up on a missing bunch once this many later ones have arrived. The game
# resends what it lost itself, but not what only this capture dropped.
MAX_BUFFERED_BUNCHES = 256


class BunchError(ValueError):
    pass


@dataclass(frozen=True)
class Bunch:
    channel: int
    sequence: int | None  # None for unreliable bunches.
    opens: bool
    partial: bool
    initial: bool
    final: bool
    data: int
    bit_length: int


@dataclass(frozen=True)
class Message:
    """One complete reliable message; ``data`` holds its bits, lowest first."""

    channel: int
    generation: int
    data: int
    bit_length: int


class _BitReader:
    def __init__(self, value: int, length: int) -> None:
        self.value = value
        self.length = length
        self.position = 0

    def bits(self, count: int) -> int:
        end = self.position + count
        if end > self.length:
            raise BunchError("packet ends inside a field")
        value = (self.value >> self.position) & ((1 << count) - 1)
        self.position = end
        return value

    def packed_int(self) -> int:
        value = 0
        for index in range(5):
            byte = self.bits(8)
            value |= (byte >> 1) << (7 * index)
            if not byte & 1:
                return value
        raise BunchError("packed integer is too long")


def parse_bunches(payload: bytes) -> list[Bunch]:
    """Split one server packet into bunches, or raise BunchError."""
    if len(payload) < MIN_PACKET_BYTES:
        raise BunchError("packet is too short")
    # Two nested layers each mark the end of their data with a single 1 bit.
    value = int.from_bytes(payload, "little")
    value ^= 1 << max(value.bit_length() - 1, 0)
    reader = _BitReader(value, value.bit_length() - 1)

    reader.bits(6)
    history_words = reader.bits(4) + 1
    reader.bits(14 + 14)  # acknowledged and own packet sequence
    reader.bits(32 * history_words)
    if reader.bits(1):  # packet timing info
        reader.bits(10)
        if reader.bits(1):
            reader.bits(8)

    bunches = []
    while reader.position < reader.length:
        bunches.append(_parse_bunch(reader))
    return bunches


def _parse_bunch(reader: _BitReader) -> Bunch:
    opens = False
    if reader.bits(1):  # control bunch
        opens = bool(reader.bits(1))
        if reader.bits(1):
            reader.bits(4)  # close reason
    reader.bits(1)  # replication paused
    reliable = reader.bits(1)
    channel = reader.packed_int()
    reader.bits(2)  # package map exports, must-be-mapped GUIDs
    partial = bool(reader.bits(1))
    sequence = reader.bits(10) if reliable else None
    initial = final = False
    if partial:
        initial = bool(reader.bits(1))
        reader.bits(1)  # custom exports final
        final = bool(reader.bits(1))
    if reliable or opens:
        if not reader.bits(1):
            raise BunchError("channel name is not an engine name")
        reader.packed_int()
    bit_length = reader.bits(13)
    data = reader.bits(bit_length)
    return Bunch(channel, sequence, opens, partial, initial, final, data, bit_length)


@dataclass
class _Channel:
    generation: int
    next_sequence: int
    opened_at: int | None = None
    buffered: dict[int, Bunch] = field(default_factory=dict)
    parts: list[Bunch] | None = None


class ChannelAssembler:
    """Reassembles the reliable messages of one server connection in order."""

    def __init__(self) -> None:
        self._channels: dict[int, _Channel] = {}
        # Bunches missing from the capture, per (channel, generation).
        self.lost: dict[tuple[int, int], int] = {}
        # How often each channel number was opened.
        self.opened: Counter[int] = Counter()

    def feed(self, payload: bytes) -> list[Message]:
        """Add one inbound packet; returns the messages it completed."""
        try:
            bunches = parse_bunches(payload)
        except BunchError:
            return []
        messages: list[Message] = []
        for bunch in bunches:
            if bunch.sequence is not None:
                messages += self._add(bunch)
        return messages

    def flush(self) -> list[Message]:
        """Release bunches still waiting behind a gap once capture has ended."""
        messages: list[Message] = []
        for number, channel in self._channels.items():
            while channel.buffered:
                self._skip_gap(number, channel)
                messages += self._drain(number, channel)
        return messages

    def _add(self, bunch: Bunch) -> list[Message]:
        channel = self._channels.get(bunch.channel)
        if channel is None:
            channel = _Channel(0, bunch.sequence)
            self._channels[bunch.channel] = channel
        distance = (bunch.sequence - channel.next_sequence) % CHANNEL_SEQUENCE_RANGE
        already_seen = distance >= CHANNEL_SEQUENCE_RANGE // 2
        if bunch.opens and distance and bunch.sequence != channel.opened_at:
            channel = _Channel(channel.generation + 1, bunch.sequence)
            self._channels[bunch.channel] = channel
        elif already_seen:
            return []
        if bunch.opens and channel.opened_at != bunch.sequence:
            channel.opened_at = bunch.sequence
            self.opened[bunch.channel] += 1
        channel.buffered.setdefault(bunch.sequence, bunch)
        messages = self._drain(bunch.channel, channel)
        if len(channel.buffered) > MAX_BUFFERED_BUNCHES:
            self._skip_gap(bunch.channel, channel)
            messages += self._drain(bunch.channel, channel)
        return messages

    def _drain(self, number: int, channel: _Channel) -> list[Message]:
        messages = []
        while (bunch := channel.buffered.pop(channel.next_sequence, None)) is not None:
            channel.next_sequence = (channel.next_sequence + 1) % CHANNEL_SEQUENCE_RANGE
            if not bunch.partial:
                channel.parts = None
                messages.append(self._message(number, channel, [bunch]))
                continue
            if bunch.initial:
                channel.parts = []
            if channel.parts is None:
                continue  # The start of this message was lost.
            channel.parts.append(bunch)
            if bunch.final:
                messages.append(self._message(number, channel, channel.parts))
                channel.parts = None
        return messages

    def _skip_gap(self, number: int, channel: _Channel) -> None:
        distance = min(
            (sequence - channel.next_sequence) % CHANNEL_SEQUENCE_RANGE
            for sequence in channel.buffered
        )
        key = (number, channel.generation)
        self.lost[key] = self.lost.get(key, 0) + distance
        channel.next_sequence = (channel.next_sequence + distance) % CHANNEL_SEQUENCE_RANGE
        channel.parts = None

    @staticmethod
    def _message(number: int, channel: _Channel, parts: list[Bunch]) -> Message:
        data = length = 0
        for part in parts:
            data |= part.data << length
            length += part.bit_length
        return Message(number, channel.generation, data, length)
