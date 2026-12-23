# Export format

The exporter writes up to three kinds of JSON file. Tell them apart by `format`:

| `format` | Contents | Files |
| -------- | -------- | ----- |
| `nte-history-export` | [Pull history](#pull-history) | One per banner |
| `nte-achievement-export` | [Achievements](#achievements) | One |
| `nte-inventory-export` | [Inventory](#inventory) | One |

All three are at `format_version` 1. New fields can be added without changing the
version, so ignore any you don't know.

## Importing pulls

The short version:

1. **Use `uid` as the key.** It's the same every time a pull is exported, so skip any
   you already have. If you store several accounts, key on `user_uid` plus `uid`.
2. **Group by `pool_group_id`**, not by banner name. See [Pools](#pools).
3. **On Monopoly boards, count only `result_type` `dice` as pulls.** Points Gift and
   Chase Reward rows are extra rewards.
4. **Keep the order of `records`.** They're newest first (in Mystery Box files, within
   each `pool_id`). Many share a timestamp, so sorting by time alone loses their order; use
   `timestamp_group_ordinal`, where 0 is the newest.
5. **Show `scan.warnings`** to the user. See [Warnings](#warnings).

Don't use `banner.name`, `reward_name`, `reward_type` or `reward_rank` as keys. They come
from the exporter's mapping files and can change. For a reward newer than the mappings,
the name and rank are empty.

## Shared fields

Every file has these:

| Field | Meaning |
| ----- | ------- |
| `format`, `format_version` | The kind of file and its version |
| `game` | `Neverness to Everness` |
| `source` | `live_capture`, `packet_capture` (decoded from a mitmproxy file) or `replay` (developer tool) |
| `capture_source` | What supplied the packets, such as `npcap`, `libpcap` or `windows_packet` |
| `exporter` | Exporter name and version |
| `scan` | Counts and details of the capture |
| `user_uid` | Game account UID. Left out if unknown. |
| `server_id` | Account server. Left out if unknown. |
| `account_region` | `AS`, `NA_SA`, `EU` or `SE`. Left out if the server is unknown or unrecognized. |

## Pull history

```json
{
  "format": "nte-history-export",
  "format_version": 1,
  "game": "Neverness to Everness",
  "source": "live_capture",
  "capture_source": "npcap",
  "exporter": {
    "name": "nte-history-exporter",
    "version": "0.6.2"
  },
  "banner": {
    "id": "Lottery_LimitedCharacter",
    "name": "Limited Character Board",
    "system": "Monopoly",
    "shared_pity": true
  },
  "scan": {
    "mode": "stable_only",
    "boundary_policy": "export_ordinal_stable_groups",
    "decoded_records": 25,
    "exported_records": 25,
    "skipped_records": 0,
    "warnings": [],
    "pages_seen": [1, 2, 3, 4, 5]
  },
  "user_uid": "100000000000",
  "server_id": "23003",
  "account_region": "EU",
  "records": []
}
```

Mystery Box files have `scan.pools` instead of `scan.pages_seen`. It lists the pages and
record count for each pool.

### Pools

`banner.id` and each record's `pool_group_id` hold the same value:

| ID | Banner | System |
| -- | ------ | ------ |
| `Lottery_Permanent` | Standard Board | Monopoly |
| `Lottery_LimitedCharacter` | Limited Character Board | Monopoly |
| `Arc_MiracleBox` | Arc Miracle Box | Gashapon |
| `Gashapon_MysteryBox` | Mystery Box | Gashapon |

A pool is a shared history, not one event. A new limited character still uses
`Lottery_LimitedCharacter`. To find the event a pull came from, use `pool_id`.

### Records

| Field | Boards | Arc | Mystery Box | Meaning |
| ----- | :----: | :-: | :---------: | ------- |
| `uid` | ✓ | ✓ | ✓ | Permanent ID of this record |
| `pool_group_id` | ✓ | ✓ | ✓ | The [pool](#pools) |
| `pool_id` | ✓ | ✓ | ✓ | The event it came from, such as `Lottery_LingKe`, or `null` if it couldn't be read |
| `timestamp` | ✓ | ✓ | ✓ | Time as the game shows it. See [Times](#times). |
| `timestamp_group_ordinal` | ✓ | ✓ | ✓ | Position among records with the same raw timestamp. 0 is the newest. |
| `reward_id` | ✓ | ✓ | ✓ | The game's ID for the reward |
| `reward_name`, `reward_rank` | ✓ | ✓ | ✓ | Display name, and `S`, `A` or `B` |
| `reward_type` | ✓ | ✓ | ✓ | Such as `character`, `arc`, `item` or `cosmetic` |
| `result_type` | ✓ | | ✓ | `dice`, `points_gift` or `chase_reward`. Always `single_pull` for Mystery Box. |
| `roll_result` | ✓ | | | The dice roll. `0` for Points Gift and `-4` for Chase Reward. |
| `quantity` | ✓ | | ✓ | How many were received. A Mystery Box record is one pull whatever its quantity. |
| `source_type` | | ✓ | ✓ | `miracle_box` or `mystery_box` |

`reward_id` uses the capitalization from the mapping files when the reward is known, and
the game's own otherwise, so compare IDs without regard to case.

A board record:

```json
{
  "uid": "7aae34232160e950ecc7b5da38812caa",
  "pool_group_id": "Lottery_LimitedCharacter",
  "pool_id": "Lottery_LingKe",
  "timestamp": "2026-06-10 13:32:17",
  "timestamp_group_ordinal": 0,
  "roll_result": 5,
  "result_type": "dice",
  "reward_type": "character",
  "reward_id": "1033",
  "reward_name": "Adler",
  "reward_rank": "A",
  "quantity": 1
}
```

An Arc record:

```json
{
  "uid": "75c42ad1171d1d0f72b2c8d8307f7230",
  "pool_group_id": "Arc_MiracleBox",
  "pool_id": "ForkLottery_LingKe",
  "timestamp": "2026-06-10 23:46:29",
  "timestamp_group_ordinal": 0,
  "reward_type": "arc",
  "reward_id": "fork_nonos",
  "reward_name": "First Step to Success",
  "reward_rank": "B",
  "source_type": "miracle_box"
}
```

A Mystery Box record:

```json
{
  "uid": "2610c6e96afd64aa4a53fb9e8cebe031",
  "pool_group_id": "Gashapon_MysteryBox",
  "pool_id": "MangHe_bsj2",
  "timestamp": "2026-07-08 19:09:33",
  "timestamp_group_ordinal": 0,
  "result_type": "single_pull",
  "reward_type": "item",
  "reward_id": "vehicle039",
  "reward_name": "Draco",
  "reward_rank": "S",
  "quantity": 1,
  "source_type": "mystery_box"
}
```

### Warnings

Each entry in `scan.warnings` has a `code` and a readable `reason`.

| Code | Meaning |
| ---- | ------- |
| `PAGE_GAP_DETECTED` | A page was missed, so every page after it was left out. The records in the file are fine. |
| `DID_NOT_START_AT_PAGE_1` | Page 1 was never captured. UIDs in this file may be wrong, so ask the user to capture again. |

### How UIDs work

The game doesn't appear to send an ID for each pull, so the exporter makes one: the
first 32 hex characters of the SHA-256 of this text.

```text
nte|<system>|<pool_group_id>|<raw timestamp>|<timestamp_group_ordinal>
```

`<system>` is `monopoly` or `gashapon`. The raw timestamp is the 8 bytes from the packet
as hex, and isn't in the export, so use `uid` as it is instead of recalculating it.

This works because history always loads newest first, starting at page 1. If page 1 was
captured and no page is missing, the newest record of every timestamp is known to be
number 0, and scrolling further can only add records after the ones already numbered. So:

- A UID never changes, even for a 10-pull that was only partly captured. Capturing
  deeper later adds the rest.
- Pages after a gap are dropped, because their numbering can't be trusted.
- Reward, dice result and quantity aren't part of the UID, so fixing how they're decoded
  doesn't change it.

A 10-pull that spans two pages can carry slightly different raw timestamps. The exporter
gives the whole pull the first one before numbering.

## Achievements

```json
{
  "format": "nte-achievement-export",
  "format_version": 1,
  "scan": {
    "in_game": {
      "total_achievements": 367,
      "completed_achievements": 310,
      "in_progress_achievements": 57
    },
    "playstation": {
      "total_achievements": 35,
      "completed_achievements": 31,
      "in_progress_achievements": 4
    }
  },
  "categories": {
    "battle": [
      {
        "id": "Battle_25",
        "platform": "in_game",
        "status": "in_progress",
        "progress": 20,
        "completed": false,
        "completed_at": null,
        "name": "Devil Within II",
        "description": "Trigger Hexed ×50.",
        "quality": "high",
        "target": 50,
        "rewards": [
          {"item_id": "Annulith", "amount": 10}
        ]
      }
    ]
  }
}
```

The [shared fields](#shared-fields) are left out of this example.

- `categories` groups records by the start of their ID, in lower case.
- `platform` is `in_game` or `playstation`. PlayStation trophies aren't in the in-game
  list.
- `status` is `completed` or `in_progress`. An achievement made of several steps can be in
  progress with a `progress` of 0, because the game doesn't send the individual steps.
- `completed_at` is in UTC, or `null`.
- `name`, `description`, `quality`, `target` and `rewards` are missing for achievements
  newer than the mapping files.

**An achievement that isn't in the file isn't necessarily locked.** The file only has what
the game sent, and it doesn't say why one is absent.

## Inventory

This example shows one record per section:

```json
{
  "format": "nte-inventory-export",
  "format_version": 1,
  "scan": {
    "characters": 20,
    "arcs": 286,
    "equipment": 717,
    "items": 291,
    "warnings": []
  },
  "characters": [
    {
      "instance_id": "1000000000000000001",
      "id": "1036",
      "name": "Zankou",
      "rank": "S",
      "level": 80,
      "ascension": 6,
      "awakening": 1,
      "arc_instance_id": "1000000000000000002",
      "acquired_at": "2026-08-19 04:00:00"
    }
  ],
  "arcs": [
    {
      "instance_id": "1000000000000000002",
      "id": "fork_Time",
      "name": "Marching Beyond Time",
      "rank": "S",
      "level": 80,
      "ascension": 6,
      "refinement": 1,
      "equipped_by": "1036",
      "acquired_at": "2026-05-20 06:00:00"
    }
  ],
  "equipment": [
    {
      "instance_id": "1000000000000000003",
      "id": "cell4_style6_1_Orange",
      "name": "Type IV Module",
      "rank": "S",
      "slot": "module",
      "level": 20,
      "equipped_by": "1036",
      "main_stats": [
        {"id": "AtkAdd", "name": "ATK", "percent": false},
        {"id": "HPMaxAdd", "name": "HP", "percent": false}
      ],
      "sub_stats": [
        {"id": "CritBase", "name": "CRIT Rate", "percent": true, "value": 0.024}
      ],
      "acquired_at": "2026-05-12 12:00:00"
    }
  ],
  "items": [
    {
      "instance_id": "1000000000000000004",
      "id": "Annulith",
      "name": "Annulith",
      "category": "capital",
      "quality": "orange",
      "quantity": 2710,
      "acquired_at": "2026-05-08 00:00:00"
    }
  ]
}
```

The [shared fields](#shared-fields) are left out of this example.

- `instance_id` identifies one owned copy. It's a 64-bit number written as a string,
  because JavaScript would round it.
- `equipped_by` is the `id` of the character wearing it, or `null`.
- `slot` is `module` or `cartridge`.
- `value` is a fraction when `percent` is true, so `0.024` is 2.4%. Main stats have no
  value because the game doesn't send one.
- `category` and `quality` are the game's own item type and color.
- `name`, `rank`, `slot`, `category`, `quality` and `percent` come from the mapping files,
  and are `null` for anything newer than them.

`scan.warnings` can contain:

| Code | Meaning |
| ---- | ------- |
| `INVENTORY_INCOMPLETE` | The capture stopped while the inventory was still loading, so items are missing. |
| `INVENTORY_DATA_LOST` | Part of the login was missed, so items may be missing. |

With either one, don't treat an absent item as zero.

## Times

`acquired_at` and `completed_at` are in UTC. Pull timestamps are written as the game shows
them, which has been observed to be 8 hours ahead of UTC. None of them include a time
zone.
