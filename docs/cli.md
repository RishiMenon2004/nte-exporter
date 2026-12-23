# Command line

The command-line exporter runs the same capture as the app, in a terminal. It can also
decode saved captures. To set it up, see [Installation](install.md).

<div align="center">
  <img src="images/cli-demo.png" width="480" alt="Live capture session: instructions, captured pages, and the results summary" />
</div>

## Capture

```powershell
.\nte-history-exporter.exe
```

With no arguments it starts a live capture of pulls and achievements. As in the app,
start it before pressing Start on the game's main menu, because achievements, inventory,
your user UID and your server are only sent at login.

Press any key to stop and save, and again to close. If the user UID or server wasn't
detected, it asks before saving. You can leave both blank, but some trackers won't import
a file without a UID.

Use `--scan` to choose what to capture:

```powershell
.\nte-history-exporter.exe --scan inventory
.\nte-history-exporter.exe --scan pulls,achievements,inventory
```

## Output files

Files are written to `exports/` as `<user_uid>_<type>_<date>_<time>.json`:

| Type | Contents |
| ---- | -------- |
| `Permanent` | Standard Board |
| `Limited` | Limited Character Board |
| `Arc` | Arc Miracle Box |
| `MysteryBox` | Mystery Box |
| `Achievements` | Achievements |
| `Inventory` | Inventory |

Without a user UID, the name starts with `unknown`. [Export format](export-format.md)
describes what's inside.

## Options

| Option | Effect |
| ------ | ------ |
| `--scan <list>` | What to capture, separated by commas: `pulls`, `achievements`, `inventory`. Default: `pulls,achievements`. |
| `--user-uid <uid>` | Use this user UID instead of the detected one. |
| `--copy-clipboard` | Copy the export to the clipboard, if only one banner was captured. |
| `--interface-ip <ip>` | Local IPv4 address to listen on. |
| `--capture-backend <name>` | `auto` (default), `libpcap` or `raw`. See [Architecture](architecture.md#capture). |
| `--debug` | Also write [debug files](capture-diagnostics.md#debug-files). |
| `--live` | Capture live. This is already the default unless you give a file. |
| `--flow-index <n>` | Which UDP flow to decode from a `.flows` file. |

## Decode a mitmproxy file

Pass a `.flows` file to decode it instead of listening:

```powershell
.\nte-history-exporter.exe capture.flows
```

It writes one history file per run, and doesn't read achievements or inventory. To replay
captures made by the exporter itself, see
[Debugging captures](capture-diagnostics.md#replay-a-capture).
