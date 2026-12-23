from __future__ import annotations

import struct
import unittest

from nte_history_exporter.decoder.inventory import (
    DOTNET_EPOCH_TICKS,
    DOTNET_TICKS_PER_SECOND,
    InventoryCollector,
)
from nte_history_exporter.decoder.lz4_block import decompress
from nte_history_exporter.decoder.unreal_bunch import (
    MAX_BUFFERED_BUNCHES,
    BunchError,
    ChannelAssembler,
    parse_bunches,
)
from nte_history_exporter.export.json_export import build_inventory_export_json

TICKS = DOTNET_EPOCH_TICKS + 1_790_000_000 * DOTNET_TICKS_PER_SECOND
CONNECTION = ("198.51.100.1", 40000, 50000)
PLAYER_CHANNEL = 3
CHARACTER_ID, ARC_ID, MODULE_ID = 2**63 + 11, 2**62 + 7, 2**61 + 5


class Bits:
    """Writes fields lowest bit first, as the game does."""

    def __init__(self):
        self.value = 0
        self.length = 0

    def add(self, value, count):
        self.value |= (value & ((1 << count) - 1)) << self.length
        self.length += count
        return self

    def name(self, text, number=0):
        raw = text.encode() + b"\0"
        self.add(len(raw), 32).add(int.from_bytes(raw, "little"), len(raw) * 8)
        return self.add(number, 32)

    def pad_to(self, start, offset):
        return self.add(0, start + offset - self.length)


def item(text, instance_id, quantity=1, number=0, write_tail=None):
    def write(bits):
        bits.add(0, 1).name(text, number)
        bits.add(instance_id, 64).add(quantity, 32).add(0, 64).add(TICKS, 64)
        start = bits.length
        if write_tail:
            write_tail(bits, start)
        else:
            bits.add(0, 321)

    return write


def character_tail(bits, start):
    bits.pad_to(start, 80).add(70, 32).add(5, 32).add(ARC_ID, 64).add(2, 32).add(0, 400)


def arc_tail(bits, start):
    bits.pad_to(start, 96).add(60, 32).add(4, 32).add(3, 32).add(1, 1).add(CHARACTER_ID, 64)
    bits.add(0, 258)


def module_tail(bits, start, stats_offset=258):
    bits.pad_to(start, 112).add(20, 32).add(CHARACTER_ID, 64).pad_to(start, stats_offset)
    bits.add(1, 16).add(0, 1).name("AtkAdd")
    bits.add(2, 16)
    for stat, value in (("CritBase", 0.051), ("FutureStat", 12.0)):
        bits.add(0, 1).name(stat).add(struct.unpack("<I", struct.pack("<f", value))[0], 32)
    bits.add(0, 194)


def module_tail_v16(bits, start):
    module_tail(bits, start, stats_offset=274)


def pack(contents, prefix="ce428583"):
    """Wrap a batch the way 1.6 does, with literals only and one short match."""
    raw = contents.value.to_bytes((contents.length + 7) // 8, "little")
    # A match needs earlier output: repeat the last of the first bytes it can.
    split = next(i for i in range(1, len(raw) - 9) if raw[i : i + 4] == raw[i - 1 : i] * 4)

    def sequence(literals, match=b""):
        extra = len(literals) - 15
        if extra < 0:
            return bytes([len(literals) << 4]) + literals + match
        return b"\xf0" + b"\xff" * (extra // 255) + bytes([extra % 255]) + literals + match

    block = sequence(raw[:split], b"\x01\x00") + sequence(raw[split + 4 :])
    data = struct.pack("<4sHHII", bytes.fromhex(prefix), 14 + len(block), 0x103, contents.length, 7)
    data += block
    bits = Bits().add(0b10110, 5).add(int.from_bytes(data, "little"), len(data) * 8)
    return bits.add(0, 137)


def batch(*items, count=None):
    bits = Bits().add(0b1011, 5)  # Deliberately not byte-aligned.
    bits.add(0, 71).add(len(items) if count is None else count, 16)
    for write in items:
        write(bits)
    return bits


def packets(message, first_sequence, *, opens=False, part_bits=1500, channel=PLAYER_CHANNEL):
    """Split a message into partial bunches, one per packet."""
    offsets = range(0, message.length, part_bits)
    result = []
    for index, offset in enumerate(offsets):
        size = min(part_bits, message.length - offset)
        bits = Bits().add(0, 6).add(0, 4).add(0, 28).add(0xFFFFFFFF, 32).add(0, 1)
        first, last = index == 0, index == len(offsets) - 1
        if opens and first:
            bits.add(0b011, 3)  # control, open, no close
        else:
            bits.add(0, 1)
        bits.add(0, 1).add(1, 1).add(channel << 1, 8).add(0, 2).add(1, 1)
        bits.add((first_sequence + index) % 1024, 10)
        bits.add(first, 1).add(0, 1).add(last, 1).add(1, 1).add(102 << 1, 8)
        bits.add(size, 13).add(message.value >> offset, size)
        bits.add(0b11, 2)  # the two end markers
        result.append(bits.value.to_bytes(bits.length // 8 + 1, "little"))
    return result


def inventory_messages():
    return [
        batch(
            item("1036", CHARACTER_ID, write_tail=character_tail),
            item("fork_Time", ARC_ID, write_tail=arc_tail),
            item("Nature_orange", MODULE_ID, write_tail=module_tail),
        ),
        batch(
            item("Fons", 900, 2_354_709),
            item("Food", 901, 7, number=11),
            *(item(f"Unknown{index}", 1000 + index) for index in range(13)),
        ),
    ]


def login_packets(first_sequence=1020):
    result = packets(Bits().add(0, 200), first_sequence, opens=True)
    for message in inventory_messages():
        result += packets(message, first_sequence + len(result))
    return result


def collect(payloads):
    collector = InventoryCollector()
    for payload in payloads:
        collector.feed(CONNECTION, payload)
    collector.finish()
    return collector.snapshot()


class InventoryDecodingTests(unittest.TestCase):
    def test_decodes_batches_split_over_packets_and_sequence_wrap(self):
        payloads = login_packets()
        self.assertGreater(len(payloads), 6)
        snapshot = collect(payloads)

        self.assertEqual(snapshot.lost_bunches, 0)
        self.assertEqual(len(snapshot.items), 18)
        (character,) = snapshot.of_kind("character")
        self.assertEqual((character.level, character.ascension, character.awakening), (70, 5, 2))
        self.assertEqual(character.arc_instance_id, ARC_ID)
        (arc,) = snapshot.of_kind("arc")
        self.assertEqual((arc.level, arc.ascension, arc.refinement), (60, 4, 3))
        self.assertEqual(arc.owner_instance_id, CHARACTER_ID)
        (module,) = snapshot.of_kind("equipment")
        self.assertEqual((module.level, module.main_stats), (20, ("AtkAdd",)))
        self.assertEqual(
            [(stat.stat_id, stat.value) for stat in module.sub_stats],
            [("CritBase", 0.051), ("FutureStat", 12.0)],
        )

    def test_decodes_packed_batches_from_game_version_1_6(self):
        character, arc = (
            item("1036", CHARACTER_ID, write_tail=character_tail),
            item("fork_Time", ARC_ID, write_tail=arc_tail),
        )
        old = batch(character, arc, item("Nature_orange", MODULE_ID, write_tail=module_tail))
        new = batch(character, arc, item("Nature_orange", MODULE_ID, write_tail=module_tail_v16))
        rest = inventory_messages()[1]

        def login(*messages):
            payloads = packets(Bits().add(0, 200), 0, opens=True)
            for message in messages:
                payloads += packets(message, len(payloads))
            return collect(payloads)

        # The bytes before the header differ between logins; both of these are real.
        for prefix in ("ce428583", "cc028683"):
            with self.subTest(prefix=prefix):
                packed = login(pack(new, prefix), pack(rest, prefix))
                self.assertEqual(packed.items, login(old, rest).items)

    def test_reads_every_packed_batch_in_a_message(self):
        first = pack(batch(item("Fons", 900, 5), item("Food", 901, 7, number=11)))
        second = pack(batch(item("Coin", 902, 3)))
        combined = Bits().add(0, 1600).add(first.value, first.length)
        combined.add(0, 3).add(second.value, second.length)
        payloads = login_packets()
        payloads += packets(combined, 1020 + len(payloads))
        quantities = {i.item_id: i.quantity for i in collect(payloads).items}
        self.assertEqual([quantities[k] for k in ("Fons", "Food_10", "Coin")], [5, 7, 3])

    def test_rejects_a_damaged_packed_batch(self):
        packed = pack(inventory_messages()[1])
        packed.value ^= 1 << (5 + 8 * 8)  # The unpacked length.
        self.assertIsNone(collect(packets(packed, 7)))

    def test_rejoins_names_that_end_in_a_number(self):
        quantities = {i.item_id: i.quantity for i in collect(login_packets()).items}
        self.assertEqual(quantities["Food_10"], 7)
        self.assertEqual(quantities["Fons"], 2_354_709)

    def test_reordered_and_resent_packets_give_the_same_inventory(self):
        payloads = login_packets()
        shuffled = [payloads[0], *reversed(payloads[1:]), *payloads]
        self.assertEqual(
            {i.instance_id: i for i in collect(shuffled).items},
            {i.instance_id: i for i in collect(payloads).items},
        )

    def test_later_updates_replace_quantities_and_drop_used_up_items(self):
        payloads = login_packets()
        update = batch(item("Fons", 900, 10), item("Unknown0", 1000, 0))
        payloads += packets(update, 1020 + len(payloads))
        quantities = {i.item_id: i.quantity for i in collect(payloads).items}
        self.assertEqual(quantities["Fons"], 10)
        self.assertNotIn("Unknown0", quantities)

    def test_logging_in_again_starts_a_fresh_inventory(self):
        old = batch(item("OldItem", 5000))
        first = login_packets(0)
        first += packets(old, len(first))
        snapshot = collect(first + login_packets(600))
        self.assertNotIn("OldItem", {i.item_id for i in snapshot.items})
        self.assertEqual(len(snapshot.items), 18)

    def test_reports_packets_missing_from_the_capture(self):
        payloads = login_packets()
        del payloads[2]
        payloads += packets(inventory_messages()[0], 1020 + len(payloads) + 1)
        snapshot = collect(payloads)
        self.assertEqual(snapshot.lost_bunches, 1)
        export = build_inventory_export_json(snapshot)
        self.assertEqual(export["scan"]["warnings"][0]["code"], "INVENTORY_DATA_LOST")

    def test_item_changes_alone_are_not_an_inventory(self):
        self.assertIsNone(collect(packets(batch(item("Fons", 900, 5)), 7)))

    def test_rejects_a_batch_whose_count_disagrees(self):
        collector = InventoryCollector()
        payloads = packets(batch(item("Fons", 900, 5), count=2), 7)
        self.assertFalse(any([collector.feed(CONNECTION, payload) for payload in payloads]))


class Lz4BlockTests(unittest.TestCase):
    def test_decompresses_literals_and_overlapping_matches(self):
        self.assertEqual(decompress(b"\x32abc\x03\x00\x10d", 10), b"abcabcabcd")
        # 1 literal, then a match of 4 + 15 + 5 bytes.
        self.assertEqual(decompress(b"\x1fa\x01\x00\x05\x10b", 26), b"a" * 25 + b"b")

    def test_rejects_invalid_blocks(self):
        for block, size in (
            (b"", 0),
            (b"\x50ab", 5),  # cut off
            (b"\x10a\x05\x00\x10b", 6),  # match before the start
            (b"\x10a\x00\x00\x10b", 6),  # zero offset
            (b"\x20ab", 3),  # wrong size
        ):
            with self.subTest(block=block):
                self.assertIsNone(decompress(block, size))


class BunchTests(unittest.TestCase):
    def test_unrelated_traffic_is_rejected(self):
        for payload in (b"", b"\0" * 40, b"\xff" * 40, b"M-SEARCH * HTTP/1.1\r\n\r\n"):
            with self.subTest(payload=payload), self.assertRaises(BunchError):
                parse_bunches(payload)
            self.assertEqual(ChannelAssembler().feed(payload), [])

    def test_a_permanent_gap_does_not_block_the_channel(self):
        assembler = ChannelAssembler()
        message = Bits().add(1, 32)
        sequences = [0, *range(2, MAX_BUFFERED_BUNCHES + 4)]
        received = sum(
            len(assembler.feed(packets(message, sequence)[0])) for sequence in sequences
        )
        self.assertEqual(received, len(sequences))
        self.assertEqual(assembler.lost, {(PLAYER_CHANNEL, 0): 1})


class InventoryExportTests(unittest.TestCase):
    def test_export_links_equipment_and_uses_display_names(self):
        export = build_inventory_export_json(
            collect(login_packets()), user_uid="123", server_id="23003"
        )

        self.assertEqual(export["format"], "nte-inventory-export")
        self.assertEqual(export["account_region"], "EU")
        self.assertEqual(
            export["scan"],
            {"characters": 1, "arcs": 1, "equipment": 1, "items": 15, "warnings": []},
        )
        self.assertEqual(export["characters"][0]["name"], "Zankou")
        self.assertEqual(export["characters"][0]["arc_instance_id"], str(ARC_ID))
        self.assertEqual(export["arcs"][0]["equipped_by"], "1036")
        module = export["equipment"][0]
        self.assertEqual((module["slot"], module["rank"]), ("cartridge", "S"))
        self.assertEqual(module["equipped_by"], "1036")
        self.assertEqual(
            module["sub_stats"][0],
            {"id": "CritBase", "name": "CRIT Rate", "percent": True, "value": 0.051},
        )

    def test_unmapped_items_and_stats_still_export(self):
        export = build_inventory_export_json(collect(login_packets()))
        unknown = next(record for record in export["items"] if record["id"] == "Unknown3")
        self.assertIsNone(unknown["name"])
        self.assertEqual(unknown["quantity"], 1)
        self.assertEqual(export["equipment"][0]["sub_stats"][1]["value"], 12.0)
