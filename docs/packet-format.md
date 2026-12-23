# Packet format

What the game sends, worked out from captures. None of it is official, and it can change
with any game update. For how the exporter uses it, see [Architecture](architecture.md).

| Data | Transport | Sent |
| ---- | --------- | ---- |
| [Pull history](#pull-history) | UDP | When a history page is opened |
| [Achievements](#achievements) | TCP | At login |
| [Inventory](#inventory) | UDP | At login, then on each change |

Integers are little-endian unless noted.

## Pull history

The client requests one page at a time, and the server answers with up to 5 records. Only
the last page can have fewer.

### Requests

| | Monopoly boards | Arc | Mystery Box |
| - | --------------- | --- | ----------- |
| Prefix length | 45 bytes | 34 bytes | 54 bytes |
| Constant | `4220` (`0x107c`) | `2060` (`0x080c`) | `2060` (`0x080c`), at offset 26 |
| Page cursor | page × 4, at offset 31 | page × 2, at offset 29 | page × 2, at offset 31 |

- Other data can follow the prefix in the same UDP payload.
- Monopoly requests also carry a selector: `4` for `Lottery_Permanent`, `8` for
  `Lottery_LimitedCharacter`.
- Mystery Box requests had a kind of `2110` (`0x083e`) at offset 35. Since game version
  1.4 there's a pool ID instead, such as `MangHe_bsj2`: a 32-bit length at offset 40,
  then the text as ASCII × 2.

### Responses

- The client can send several requests before the first answer arrives.
- Under load, one response can hold several pages. The observed case had 10 records, with
  an extra header before the second page.
- Records don't always start on a byte boundary, so the decoder tries every bit offset.

### Reward IDs

In Monopoly records the reward ID is text with each character multiplied by 4. Overflow
carries into the next byte, and the last byte is the leftover carry (`00` or `01`) or is
missing. Arc records work the same way, multiplied by 2.

| Bytes | Reward ID |
| ----- | --------- |
| `98bdc9ad7dd9a5b99501` | `fork_vine` |
| `10a58d9539bdc9b585b101` | `DiceNormal` |
| `c4c0cccc00` | `1033`, a character |

Capitalization can differ between packets and the game's data tables, so IDs are looked up
without regard to case.

### Timestamps

Timestamps are 8-byte values counting from year 1, as in .NET, but scaled:

| History | Unix seconds |
| ------- | ------------ |
| Monopoly | `value / 40000000 - 62135596800` |
| Arc | `value / 20000000 - 62135596800` |
| Mystery Box and structured blocks | `value / 10000000 - 62135596800` (standard .NET ticks) |

### Monopoly results

The dice roll is the record's first 32-bit integer divided by 4. A roll of 0 means Points
Gift. The first record on a page can differ in two ways:

- It can have a one-byte prefix and an extra `0x14` field. The real roll is then at offset
  9 in the record.
- It can have a short prefix and a hidden signed flag right after the roll. The flag then
  overrides the roll: `0` is Points Gift and `-4` is Chase Reward.

### Structured blocks

Responses can also contain blocks named after the game's own types:

| Block | History |
| ----- | ------- |
| `FMonopolyLotteryRecordData` | Monopoly boards |
| `FForkLotteryRecordData` | Arc |
| `FGashaponLotteryRecordData` | Mystery Box |

They aren't always byte-aligned. The Monopoly and Arc blocks hold the reward and its
quantity, a secondary reward, the dice roll, the pool ID and a standard .NET timestamp.
The data around them identifies the history, the page and the segment's position.

Mystery Box rows hold the reward ID, quantity, a flag and a .NET timestamp. Since version
1.4 they end with the pool ID and an unidentified 32-bit integer.

## Achievements

Achievements arrive in an LZ4-compressed block over TCP, as `AchievementRecord` entries.
Each has an ID, a numeric progress value and a completion time in .NET ticks. A time of
zero means it isn't completed.

## Inventory

The inventory is standard Unreal Engine channel data. It's split over several packets at
arbitrary bit positions, so it has to be reassembled first (`decoder/unreal_bunch.py`).
All fields are read lowest bit first.

### Packets and bunches

Packet header:

| Bits | Field |
| ---- | ----- |
| 6 | Unknown |
| 4 | Number of history words, minus one |
| 14 | Acknowledged sequence |
| 14 | Packet sequence |
| 32 each | History words |
| 1 | Has timing info. If set: 10 bits, then a flag for 8 more. |

Bunches follow until the end of the packet, which is marked by two nested terminator bits.

Bunch header, in order:

1. Control flag. If set: open flag, close flag, and a 4-bit close reason.
2. Replication paused flag
3. Reliable flag
4. Channel number (packed)
5. Two GUID flags
6. Partial flag
7. 10-bit channel sequence, if reliable
8. Three flags, if partial: initial, custom exports final, final
9. Channel name, if reliable or opening
10. 13-bit length

### Item batches

Items come on the player's channel, in batches of up to 15, or 5 for characters. A batch
is a 16-bit item count, then for each item a leading bit and these fields:

| Field | Type |
| ----- | ---- |
| Item ID | Engine name: a length-prefixed string and a 32-bit number |
| Instance ID | 64-bit integer |
| Quantity | 32-bit integer |
| Always zero | 64-bit integer |
| Acquired time | .NET ticks, UTC |

A number at the end of an engine name is stored separately, plus one: `Food_10` is `Food`
and `11`.

The remaining fields depend on the item. Offsets are in bits from the end of the acquired
time:

| Item | Fields |
| ---- | ------ |
| Character | level 80, ascension 112, arc instance ID 144, awakening 208 |
| Arc | level 96, ascension 128, refinement 160, wearer's instance ID 193 |
| Equipment | level 112, wearer's instance ID 144, main stats 274 (258 before 1.6) |

Equipment main stats are a 16-bit count, then a leading bit and an engine name each. Sub
stats follow in the same form, with a 32-bit float after each name.

A function number comes before the item count and changes between game versions. Batches are
therefore recognized by their items, and accepted only if the count agrees.

A changed item is sent again in the same form with its new total. The player's channel is
reopened on each login, which starts a new inventory.

### Compressed batches

Since game version 1.6 (December 2026), full batches are compressed. Single-item updates
aren't. The compressed data follows the function number at any bit offset, after some bytes
that differ between logins:

| Bytes | Field |
| ----- | ----- |
| 0-1 | Size of everything from two bytes before this field onwards |
| 2-3 | Flags, `03 01` in every compressed batch seen |
| 4-7 | Uncompressed size, in bits |
| 8-11 | Unidentified, probably a checksum |
| 12- | A raw LZ4 block holding the batch, starting at its item count |

One message can hold several, at any position. The decoder looks for the flags, then checks
that the sizes fit and that the block unpacks to exactly the stated size.
