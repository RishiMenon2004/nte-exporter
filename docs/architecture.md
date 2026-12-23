# Architecture

The exporter only listens. It never sends anything to the game: it watches the
traffic the game already makes, picks out the parts it knows, and writes them as JSON.

```mermaid
flowchart TD
    B["Capture backend<br/>Npcap, libpcap or raw sockets"] --> R["run_live_capture()"]
    R -- every packet --> S["LiveHistorySession<br/>matches history pages to requests"]
    R -- incoming TCP --> A["Achievement decoder"]
    R -- incoming UDP --> I["InventoryCollector"]
    S --> D["History decoders, then UIDs"]
    D --> J["JSON export"]
    A --> J
    I --> J
    M["mappings/*.json"] -. names and ranks .-> D
    M -. names and ranks .-> J
    J --> C["Command line: writes files"]
    J --> G["GUI: asks what to do"]
```

`run_live_capture()` in `live_capture/runner.py` is the center of it. Both programs
call it, so they capture and export in exactly the same way.

## Capture

`open_capture_backend()` in `live_capture/backends.py` returns an object that yields
parsed IPv4 packets to and from the local address, or `None` when nothing arrived, so
the loop can check whether to stop.

| Setting | Behavior |
| ------- | -------- |
| `auto` | Npcap or libpcap. On Windows, falls back to raw sockets if Npcap is unavailable. |
| `libpcap` | Npcap or libpcap only |
| `raw` | Windows raw sockets only. Needs Administrator, and can't report dropped packets. |

Both are called through `ctypes`, so there's nothing to compile or bundle.

## Pull history

The game asks for history one page at a time.

1. **Match.** `LiveHistorySession` recognizes each outgoing page request and queues it.
   An incoming packet on the same connection that decodes as history is paired with the
   requests it answers. The queue is needed because the game can send several requests
   before any answer arrives, and one answer can hold several pages.
2. **Report gaps.** After each match, missing pages are reported so the player can
   reopen the board while the capture is still running. A page captured again replaces
   the earlier copy.
3. **Select.** When the capture stops, only the unbroken run of pages from page 1 is
   kept (`decoder/boundary.py`).
4. **Decode.** The kept pages become rows, with names and ranks from `mappings/`.
5. **Identify.** Rows with the same timestamp are numbered and given UIDs.
   [Export format](export-format.md#how-uids-work) explains why this needs page 1.

### Two decoders

Monopoly (character board) and Arc pages can be read in two ways:

- The **primary decoder** finds records by known byte patterns (`decoder/protocol.py`,
  `decoder/arc.py`).
- The **structured decoder** reads the game's own named data blocks
  (`decoder/structured_protocol.py`).

The primary decoder decides which records exist. Structured data only adds to them,
such as exact quantities and the pool ID, and only when the row count, reward ID and raw
timestamp all agree. Anything malformed or ambiguous is ignored.

If the primary decoder finds nothing in the whole run, the structured rows are used
instead. In that case, `StructuredProtocolAssembler` first puts the segments in order,
drops retransmissions, and merges partial copies only where the overlap is unique.
Otherwise it keeps the copy it trusts and records a warning. It never runs on a history
that the primary decoder could read.

Mystery Box pages are always read from their structured block (`decoder/mystery_box.py`).

## Account data

The game sends these only while logging in.

| Data | Travels over | Code |
| ---- | ------------ | ---- |
| Achievements | TCP, LZ4-compressed | `decoder/achievement.py` |
| Inventory | UDP, split across Unreal Engine bunches | `decoder/unreal_bunch.py`, `decoder/inventory.py` |
| Account server | The first TCP connection | `decoder/server_region.py` |
| User UID | Several known records | `decoder/user_uid.py` |

The inventory has no end marker, so it counts as complete once no batch has arrived for
2 seconds. If the user UID or server wasn't seen, the user is asked for it before
exporting.

## Export

`export/json_export.py` builds each document from decoded rows. Decoder-only fields, such
as byte offsets, stay in the debug CSV and never reach the JSON.

`run_live_capture()` returns every document as text. The command line has it write the
files too. The GUI passes `write_files=False` and lets the user choose; see
[After a capture](gui.md#after-a-capture).

## Front ends

The runner reports progress and asks questions through a `reporter`: the `console`
module for the command line, or `GuiReporter` for the app. A new kind of message needs a
function in both.

The command line stops on a key press. The GUI passes a `stop_requested` function
instead.

## Other inputs

These feed saved traffic through the same `LiveHistorySession` and decoders:

- `tools/replay_payloads.py` replays a
  [recorded capture](capture-diagnostics.md#replay-a-capture).
- `adapters/mitmproxy_flows.py` reads a mitmproxy `.flows` file.
