# Mapping updates

Packets contain IDs, not names. The names, ranks and other details in exports come from
JSON files in `mappings/`, which are generated from the game's data tables in
[`Waifus-Grace/NTE_Assets`](https://github.com/Waifus-Grace/NTE_Assets). Update them when a
new game version adds rewards, achievements or items.

| File | Contents |
| ---- | -------- |
| `arcs.json`, `characters.json`, `items.json` | Rewards from pulls |
| `achievements.json` | Achievements |
| `inventory.json` | Everything else a player can own |
| `stats.json` | Equipment stats |

The other files in `mappings/` (`permanent_board.json`, `limited_character_board.json`,
`arc_miracle_box.json` and `mystery_box.json`) define the history pools. They're written by
hand, and the update never touches them.

## Update on GitHub

Run **Update mappings** from the repository's Actions tab.

- **Use workflow from:** the branch to update.
- **source_ref:** the NTE_Assets branch, tag or commit to read. Defaults to `main`.

It rebuilds the files, runs the tests, and opens a pull request with a report of the
changes. Running it again updates the same pull request. If nothing changed, it doesn't
open one.

This needs **Allow GitHub Actions to create and approve pull requests** turned on in the
repository settings.

## Update locally

1. Build the new files. This doesn't change `mappings/`:

   ```bash
   python tools/update_mappings.py
   ```

2. Review `mapping-update-report.json` in `build/mapping-update/`. It lists everything
   added, changed and removed.
3. Apply and test:

   ```bash
   python tools/update_mappings.py --apply
   python -m unittest discover -s tests
   ```

| Option | Effect |
| ------ | ------ |
| `--source-ref <ref>` | Read a specific branch, tag or commit |
| `--assets-root <folder>` | Read a local copy of NTE_Assets, without the network |
| `--output-dir <folder>` | Put the new files somewhere else |
| `--check` | Exit with status 1 if `mappings/` is out of date |

## What to expect

**The result is a snapshot, not a merge.** If NTE_Assets removes or renames something, so
does the update. Check removals in the report.

**UIDs aren't affected.** They don't use names, ranks or reward IDs, so an update never
changes the identity of a pull. Files that were already exported stay as they are.

**A missing name can stop the update.** Names come only from
`Localization/en/game.json`. For rewards and achievements, a missing or ambiguous entry is
an error. The names inside the data tables are never used instead.

## Where each file comes from

Ranks come from item quality: orange is `S`, purple is `A` and blue is `B`.

| Output | Source |
| ------ | ------ |
| `arcs.json` | Every row of `DT_ForkItemData` |
| `characters.json` | Every row of `DT_Character` |
| `achievements.json` | Every row of `DT_AchievementConfigInfo` |
| `stats.json` | Every row of `DT_AttributeStaticData` |
| `inventory.json` | The item, currency, vehicle, equipment, food, fishing and heist tables. Rows without an English name are skipped, because many are unreleased. |
| `items.json` | Rewards listed in `GachaIllustrate`, plus every Mystery Box reward in `DT_GashaponLotteryGlobal` |

Special cases in `items.json`:

- Character awakenings are left out, because they aren't rewards of their own.
- Glider IDs take their capitalization from the appearance table.
- Vehicle liveries are matched by illustration name and icon. A row whose icon belongs to a
  different reward is treated as an unreleased placeholder and skipped.
- Mystery Box outfits, avatar frames and business cards are `cosmetic`. Everything else from
  Mystery Box, including vehicle keys and currency, is `item`.

The rules are in `src/nte_history_exporter/mapping_update.py`.
