# Packet Format Notes

This prototype supports separate Monopoly, Arc/Gashapon, Mystery Box history,
achievement, and inventory decoders.

## Achievements

The account's achievement component arrives in an inbound TCP game-data block
during login. The block is LZ4-decoded and contains `AchievementRecord` entries.
Each record provides an achievement ID, an unsigned numeric progress value, and
a .NET completion timestamp. A non-zero timestamp marks a completed record.
Every observed record without completion ticks is treated as in progress;
compound achievements can have server-side checklist progress while exposing a
numeric value of zero.

Only records present in the network response are exported. Display metadata is
looked up case-insensitively in `mappings/achievements.json`, because captured
and asset-table ID casing can differ. Missing metadata never prevents export.

## Inventory

The inventory arrives over the UDP game connection during login. It is standard
Unreal Engine channel data and, unlike history pages, is split over several
packets at arbitrary bit positions, so `decoder/unreal_bunch.py` reassembles it
first. All fields are read lowest bit first.

Packet header, in bits: 6 unknown, 4 for the history word count minus one, 14
acknowledged sequence, 14 packet sequence, the 32-bit history words, then a flag
for timing info (10 bits, plus a flag for 8 more). Bunches follow until the end of
the packet, which is marked by two nested terminator bits.

Bunch header: control flag (then open and close flags, and a 4-bit close reason),
replication paused, reliable, packed channel number, two GUID flags, partial, a
10-bit channel sequence if reliable, three partial flags (initial, custom exports
final, final), the channel name if reliable or opening, and a 13-bit length.

Items come in batches of up to 15 (5 for characters) on the player's channel:

- a 16-bit item count, then for each item a leading bit and its fields;
- the item ID as an engine name: a length-prefixed string and a 32-bit number. A
  trailing number is split off and stored plus one, so `Food_10` is `Food`, `11`;
- instance ID (u64), quantity (u32), an always-zero u64, and the acquired time as
  .NET ticks in UTC.

Since game version 1.6 (December 2026), full batches are compressed; single-item
updates are not. The packed data follows the function number at any bit offset,
after bytes that differ between logins:

| Bytes | Field |
| ----- | ----- |
| 0-1 | Size of everything from two bytes before this field onwards |
| 2-3 | Flags, `03 01` in every packed batch seen |
| 4-7 | Unpacked size in bits |
| 8-11 | Unidentified, probably a checksum |
| 12- | A raw LZ4 block holding the batch, starting at its item count |

A message can hold more than one, at any position. The decoder looks for the flags,
then requires the sizes to fit and the block to unpack to exactly the stated size.

The rest depends on the item. Bit offsets from the end of the acquired time:

| Item | Fields |
| ---- | ------ |
| Character | level 80, ascension 112, arc instance ID 144, awakening 208 |
| Arc | level 96, ascension 128, refinement 160, wearer's instance ID 193 |
| Equipment | level 112, wearer's instance ID 144, main stats 274 (258 before 1.6) |

Equipment main stats are a 16-bit count followed by a leading bit and engine name
each. Sub stats follow in the same form with a 32-bit float after each name.

The function number before the count changes between game versions, so batches are
recognized by their items and accepted only if the count agrees. Later changes to
an item resend it in the same form with its new total. The player's channel is
reopened on every login, which starts a new inventory.

## Decoder strategy

Both history paths now recognize the structured `FMonopolyLotteryRecordData`
and `FForkLotteryRecordData` blocks, including blocks packed at a non-byte
alignment. Structured fields include the item/count pair, pool ID, secondary
reward data, roll result, and standard .NET timestamp. Monopoly rows end with
the banner ID (e.g. `Lottery_LingKe`, `Lottery_Permanent`).

The structured parser is deliberately compatibility-gated:

- The established decoder remains the primary path.
- Structured rows enrich primary rows only when row count, reward ID, and raw
  timestamp agree. Enrichment supplies exact quantities, missing roll details,
  pool diagnostics, and secondary reward diagnostics.
- If the primary decoder returns no records but a complete structured block is
  valid, the structured records are converted into the same internal row shape
  as a fallback.
- Malformed, incomplete, mismatched, or ambiguous structured data is ignored;
  it cannot overwrite a successfully decoded primary row.

Structured protocol envelopes identify a history stream, page, query side, and
segment index. For an all-structured fallback run, the snapshot assembler:

- orders segments by their protocol index while retaining row order inside
  every segment;
- ignores exact retransmissions;
- starts a new generation when an existing segment index changes;
- replaces an older snapshot only when the new generation covers at least the
  same segment range;
- merges a partial generation only when its suffix has one unique overlap with
  the proven snapshot; and
- retains the proven snapshot and records an assembly warning when a merge is
  ambiguous.

Assembly never runs on a history run containing a successfully decoded primary
row. Such runs retain their existing packet/page order exactly. Timestamp-group
ordinals and UIDs are calculated only after any fallback assembly, using the
same inputs and algorithms as before.

`decoder_mode`, `structured_protocol_view`, `structured_pool_id`,
`structured_generation_index`, `structured_assembly`,
`structured_assembly_warning_count`, `secondary_reward_id`, and
`secondary_quantity` are research/debug CSV fields.
They are intentionally omitted from the public JSON export, whose format stays
at version 1.

## Monopoly

- History is fetched over the UDP game connection.
- A client history-page request has a 45-byte request prefix. UDP payloads may
  contain additional coalesced transport data after that prefix.
- History request constant: `4220` / `0x107c`.
- Request selector `4`: `Lottery_Permanent`.
- Request selector `8`: `Lottery_LimitedCharacter`.
- Request page cursor: `page_number * 4`.
- Normal server responses contain 5 history records.
- The client can pipeline several page requests before responses arrive.
- Under load, one server response can contain multiple consecutive pages. The
  observed format contained 10 records representing two five-record pages,
  with an internal response header before the second page's first record.
- Some batched responses begin at a non-byte-aligned position in the UDP
  payload. The decoder tests all LSB bit offsets; captures have been observed
  where the record stream begins five bits into the byte stream.
- The final page may contain fewer than 5 records.

Decoded fields:

- `roll_result = first u32 / 4`
- `roll_result = 0` means Points Gift
- Some page-first records include a one-byte page prefix and an extra `0x14`
  field before the real dice u32. In that shape, the real dice u32 is at offset
  9 within the record chunk, not the earlier `0x14` field.
- Some page-first records have a short prefix before the record body. For these, a hidden signed source flag immediately after the visible dice field overrides the visible dice:
  - `source_flag = 0` means Points Gift
  - `source_flag = -4` means Chase Reward
- Timestamp is an 8-byte little-endian value
- `unix_seconds = little_endian_u64(timestamp_raw) / 40000000 - 62135596800`
- Reward keys are the reward id string encoded one character per byte as
  `ASCII * 4` with carry chaining into the next byte. The final byte is the
  pending carry (`00` or `01`) acting as a terminator, or is omitted.
  Examples: `98bdc9ad7dd9a5b99501` decodes to `fork_vine`,
  `10a58d9539bdc9b585b101` to `DiceNormal`, `c4c0cccc00` to character id `1033`.
  Arc/Gashapon history uses the same scheme at `ASCII * 2`.
- The decoder decodes the key to its id string and looks up display metadata
  in `mappings/arcs.json`, `mappings/characters.json`, and `mappings/items.json`.
  Lookups are case-insensitive across Monopoly, Arc, and Mystery Box decoders;
  known IDs are emitted using mapping-canonical casing.
  Achievement display metadata is generated separately in
  `mappings/achievements.json`.
  Unknown rewards still export their decoded id with empty name/rank.

Page and row numbers are research metadata only. They must not be used for permanent dedupe because they shift when new history appears.

Timestamp groups keep all records with the same raw timestamp together for UID ordinal generation. For boundary/group-size detection, only `result_type = dice` rows count as pull-set members; Points Gift and Chase Reward rows stay in the group but do not increase the dice-only group count.

Pages are anchored to the continuous run starting at page 1 (history always loads page 1 first), so the newest timestamp group's ordinal 0 is always captured. Ordinals are assigned in scan order (newest first), so ordinal 0 of a timestamp group is its newest record and any unseen continuation rows can only append after the captured ones with higher ordinals. Every exported UID is therefore stable, including a partially captured oldest 10-pull, so all decoded rows are exported. If page 1 itself was not captured, the run falls back to the longest continuous block and emits `DID_NOT_START_AT_PAGE_1`.

## Arc / Gashapon

- Arc history uses a separate 34-byte request prefix and may likewise have
  coalesced transport data after it.
- Request constant: `2060` / `0x080c`.
- Cursor step: `2`.
- Pool: `Arc_MiracleBox`.
- Each response page normally contains 5 records.
- Arc timestamps use `unix_seconds = little_endian_u64(timestamp_raw) / 20000000 - 62135596800`.
- Arc pulls are treated as 10-pull timestamp groups. Like Monopoly, every captured group is exported, including the oldest one even if the scan stopped mid-10-pull (its captured prefix is ordinal-stable).
- Arc rows use the same `reward_type`, `reward_id`, `reward_name`, `reward_rank`, and `reward_key_hex` fields as Monopoly rows.

## Mystery Box

- Mystery Box requests use a 54-byte prefix.
- Request constant: `2060` / `0x080c` at offset 26.
- Request kind: `2110` / `0x083e` at offset 35.
- Request cursor: offset 31, with a step of `2`; page is `cursor / 2`.
- v1.4+: the kind is replaced by a pool ID string (`ASCII * 2`) at offset 40,
  e.g. `MangHe_bsj2`.
- Responses contain an `FGashaponLotteryRecordData` structured block.
- Each row contains the reward ID, exact quantity, a record flag, and a standard .NET timestamp.
- v1.4+: each row also ends with the pool ID and an unknown u32.
- Every row is one single pull regardless of its reward quantity.
- A full response page contains 5 rows; the final page may contain 1–4 rows.
- History is exported under `Gashapon_MysteryBox`, with all pools in one file.
