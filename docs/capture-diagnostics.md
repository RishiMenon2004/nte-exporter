# Debugging captures

Use this when pages aren't recognized or records look wrong. The usual loop is to capture
once with debug files on, find the reason, then replay the capture while you fix the
decoder.

## Debug files

Tick **Write debug files** under **Advanced** in the app, or run the command line with
`--debug`. These are written to `exports/`:

| File | Contents | Safe to share? |
| ---- | -------- | -------------- |
| `Capture_*.diagnostics.json` | What was recognized and rejected, and why | Yes |
| `Capture_*.payloads.json` | Recorded packets, for replaying | [Only with care](#before-you-share-payloads) |
| `<user_uid>_<type>_*.csv` | Every decoded row, with raw bytes and offsets | No, it has your UID in its name and your pull history |

The two `Capture_*` files are written even if nothing could be exported.

## Read the diagnostics report

Start with `reason_counts`, which totals the problems. Then look at `events` to see what
happened in order, and `pending_requests` for pages that were never answered.

| Reason | Meaning |
| ------ | ------- |
| `NO_HISTORY_MARKER` | A packet arrived on the right connection but has nothing that looks like history. Often harmless, since other game traffic shares the connection. |
| `RESPONSE_TOO_SHORT` | A packet on that connection was too small to be a history page. Also often harmless. |
| `HISTORY_MARKER_PARSE_FAILED` | The packet does contain history, but no decoder could read it. **After a game update, look here first.** |
| `RESPONSE_KIND_MISMATCH` | The packet decoded as a different banner from the one requested. |
| `REQUEST_REPLACED` | The page was asked for again before the first request was answered. |

If there are no `HISTORY_REQUEST_RECOGNIZED` events at all, the requests themselves
weren't recognized. Either the [wrong network interface](install.md#nothing-is-captured)
was used or the request format has changed.

The report holds counts, page numbers and packet lengths, but no packet contents, IP
addresses, ports, times or user UIDs. It keeps the first 200 events; counts continue after
that, and `events_omitted` says how many were left out.

## Replay a capture

```powershell
python tools/replay_payloads.py exports/Capture_20261224_120000.payloads.json --debug
```

This runs the recorded packets through the same decoders and writes new exports. With
`--debug` it also writes the CSV. Achievements can't be replayed, because they arrive over
TCP and only UDP is recorded.

Only the game's own connections are recorded. They're recognized by the engine's message
framing, not by decoding history, so this still works when an update breaks the decoders.
`omitted_packets` in the file counts what was left out. If the file has no packets at all,
the game's connection wasn't seen or the framing itself has changed.

To record packets without exporting anything:

```powershell
python tools/capture_payloads.py --out exports/capture.json
```

`replay_payloads.py` reads `exports/capture.json` if you don't name a file.

### Before you share payloads

Some details are replaced when the file is written:

| Original | Replaced with |
| -------- | ------------- |
| Your IP address | `192.0.2.1` |
| Other IP addresses | `198.51.100.x` |
| Ports | `50000` and up for yours, `40000` and up for others |
| Your user UID, at any bit position | `100000000000` |
| Packet times | Seconds since the first packet |

Everything else is kept as the game sent it, so the file can still contain private data:

- **Game data stays readable**, including your pulls and inventory.
- **Your user UID could remain** where it's split between two packets or inside compressed
  data.
- **Recordings from version 0.6.2 and earlier are less private.** They include UDP traffic
  from every program on the computer, such as DNS lookups, and only replace the user UID
  where it lines up with whole bytes.

Share it privately with someone you trust, not in a public issue. For tests, build a small
synthetic packet instead; see the [fixture rules](../tests/fixtures/README.md).

## Decode a mitmproxy file

The command line can also read a mitmproxy `.flows` file, with the same `--debug` option.
See [Command line](cli.md#decode-a-mitmproxy-file).
