# Development

## Set up

You need Python 3.10 or newer. The command-line exporter has no dependencies; the
GUI needs pywebview.

```bash
git clone https://github.com/RishiMenon2004/nte-exporter.git
cd nte-exporter
python -m venv .venv
```

Activate the environment with `.venv\Scripts\activate` on Windows or
`source .venv/bin/activate` elsewhere, then:

```bash
pip install -e ".[gui]"
```

On Linux this also builds PyGObject, which needs some system packages first. On
Ubuntu:

```bash
sudo apt-get install libgirepository-2.0-dev libcairo2-dev pkg-config gir1.2-gtk-3.0 gir1.2-webkit2-4.1
```

Capturing live traffic also needs Npcap or libpcap, and permission to use it. See
[Installation](install.md).

## Run

| | Command | Windows shortcut |
| - | ------- | ---------------- |
| GUI | `python -m nte_history_exporter.gui` | `run-exporter-gui.cmd` |
| Command line | `python -m nte_history_exporter.cli` | `run-exporter.cmd` |

Exports go to `exports/` in the folder you run from.

## Test

```bash
python -m unittest discover -s tests
```

This is what CI runs. `pytest` works too if you install it.

Tests never touch the network or a real capture. They use synthetic packets from
`tests/fixtures/`, loaded through `tests/support.py`. Read the
[fixture rules](../tests/fixtures/README.md) before adding any.

Every push and pull request also builds and smoke-tests both programs on Windows,
Linux and macOS. The builds are kept for 7 days as downloads on the workflow run.

## Work without the game

- **Decoder changes:** record a capture once, then
  [replay it](capture-diagnostics.md#replay-a-capture) as often as you like.
- **GUI changes:** [feed the window sample events](gui.md#preview-without-the-game).

## Where things are

| Path | What's there |
| ---- | ------------ |
| `src/nte_history_exporter/live_capture/` | Reading packets, matching pages to requests, running a capture |
| `src/nte_history_exporter/decoder/` | Turning payloads into records, UIDs |
| `src/nte_history_exporter/export/` | Building the JSON and debug CSV |
| `src/nte_history_exporter/gui/` | The desktop app |
| `src/nte_history_exporter/cli.py`, `console.py` | The command line and its messages |
| `mappings/` | Names and ranks (generated), and pool definitions (by hand) |
| `tools/` | Capture, replay, mapping and wiki scripts |
| `packaging/` | PyInstaller specs and icons |

[Architecture](architecture.md) explains how these fit together.

## Common changes

| I want to... | Go to |
| ------------ | ----- |
| Add names for new rewards or achievements | [Mapping updates](mapping-updates.md) |
| Add a tracker button | `gui/trackers.py`, [Direct import](direct-import.md#get-your-site-added) |
| Change the look or wording of the app | `gui/web/style.css`, `gui/theme.py`, [Desktop GUI](gui.md#customize) |
| Fix pages that aren't recognized | [Debugging captures](capture-diagnostics.md), then `decoder/` |
| Publish a release | [Building and releasing](packaging.md#release) |

### Update for a new game version

1. Run the [mapping update](mapping-updates.md).
2. In `gui/web/app.js`, update `ACTIVE_BANNERS` (artwork and dates for the Limited
   and Arc tabs) and `MYSTERY_BOX`. Once every date has passed, the app keeps showing
   the last entry.
3. Capture pulls, achievements and inventory from a fresh login. Message layouts have
   changed between versions before, most recently for the inventory in 1.6.

### Add a history pool

A new featured character isn't a new pool, because it shares the existing Limited
Character history. For a genuinely new one:

1. Define it in `POOL_META` in `constants.py`, and in a file in `mappings/` listed in
   `pool_mappings.py`. A test checks that the two agree.
2. Recognize its requests and decode its responses in `decoder/`, and connect both in
   `LiveHistorySession` (`live_capture/session.py`).
3. Add its filename label to `EXPORT_PREFIXES` in `live_capture/runner.py`, and its
   record fields to `_record_for_export` in `export/json_export.py`.
4. Add its tab to `BANNER_TABS` in `gui/web/app.js`.
5. Add synthetic packets and tests, and document it in
   [Export format](export-format.md#pools) and [Packet format](packet-format.md).

## Rules to keep

- **Never change what goes into a UID.** Trackers use UIDs to recognize pulls they
  already have, so a change would duplicate everyone's history.
  `tests/test_uid_compatibility.py` guards this. See
  [how UIDs work](export-format.md#how-uids-work).
- **Only add to the export format.** Removing or redefining a field breaks importers
  and needs a new `format_version`.
- **Never commit real data.** That means packet captures, exports, or anything with an
  account UID. Everything in `exports/` is ignored by Git.
