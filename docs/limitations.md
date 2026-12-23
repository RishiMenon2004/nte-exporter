# Limitations

The exporter is a prototype. These are the gaps we know about.

## Pull history

- Only the [four listed banners](export-format.md#pools) are supported.
- If a page is missed and not captured again, every page after it is left out.
- Rewards newer than the exporter are exported with their ID, but without a name or rank
  until the [mappings are updated](mapping-updates.md).
- Mystery Box history is one list, with each pull's event in `pool_id`. Grouping them is
  left to trackers.

## Achievements

- Only achievements the game sends at login are exported. There's no way to tell whether a
  missing one is locked, not started or unavailable.
- Achievements made of several steps can show a progress of 0, because the individual steps
  aren't sent.

## Inventory

- It's only sent at login, so a capture started in game won't have it until you log in
  again.
- Items used up during a capture, such as an arc spent as material, can still be listed.
  Changed quantities and new items are picked up.
- Equipment main stats have no values, because the game doesn't send them. They depend on
  the item and its level.
- Locked and discarded markings and character skill levels aren't read.
