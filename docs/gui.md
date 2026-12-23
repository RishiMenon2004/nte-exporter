# Desktop GUI

The app is an HTML page in a [pywebview](https://pywebview.flowrl.com/) window, wrapped
around the same capture code as the command line. To run it from source, see
[Development](development.md#run). To install a release, see [Installation](install.md).

<img src="images/gui-demo.png" width="640" alt="GUI during a capture: settings panel, captured banners list, and activity log" />

## How it fits together

Python makes the decisions, and the page only draws them.

| File in `src/nte_history_exporter/gui/` | What it does |
| ---- | ------------ |
| `app.py` | `Bridge` (everything the page can call), the capture thread and event handlers |
| `reporter.py` | `GuiReporter`, which turns capture progress into events |
| `theme.py` | Every piece of text in the window, and the window size |
| `trackers.py` | Tracker sites and what each one accepts |
| `self_update.py` | Replaces the app with a newer release |
| `web/index.html`, `app.js`, `style.css` | The page's structure, drawing and looks |

From capture to screen:

1. The capture runs on its own thread. `GuiReporter` puts each message on a queue, such as
   `("page", "Standard Board", 3, False)`.
2. The page calls `poll()` every 80 ms.
3. `Bridge.poll` passes each event to its `_on_<name>` handler. Handlers update the state
   and return drawing instructions, such as `{"op": "row", "label": ..., "status": ...}`.
4. The `ops` table in `app.js` draws them.

Every public method of `Bridge` can be called from the page, so start private helpers with
`_`. When the capture needs an answer, such as a missing user UID, its thread waits until
the page calls `answer_prompt`.

## After a capture

Captures aren't written straight to disk. `Bridge` holds them while a dialog asks what to
do:

| Choice | Result |
| ------ | ------ |
| **Save JSON** | Writes every file |
| **Import to** a site with direct import | Sends what the site accepts, then writes achievements, inventory and any pulls it doesn't accept |
| **Import to** any other site, or when nothing could be sent | Writes every file, then opens the site and the exports folder |

Pulls the site accepted aren't written, because it already has them. For Chiz.Pink, that's
everything except Mystery Box.

The tracker buttons above the captured list do the same as the dialog's, and keep working
until the next capture starts.

## Customize

There's no hot reload, so restart the app to see a change.

**Text** is in `TEXT` in `theme.py`. Keep placeholders such as `{count}` when you reword
something. `data-text="key"` in `index.html` fills an element from it. The results shown
after a capture come from `live_capture/runner.py`, which the command line shares.

**Colors, spacing and corner sizes** are CSS variables in `:root` at the top of
`style.css`. Use those variables instead of fixed values in other rules.

**Fonts** are in `web/fonts/`: Syne for headings, Barlow Condensed for everything else. To
add one, put the file there with its license and declare it with `@font-face`.

**Window size** is `WINDOW` in `theme.py`. If you add to the sidebar, check it at the
minimum size, where both buttons must stay visible.

**Log colors** come from the tag on each piece of text, which becomes a CSS class under
`.log`:

```python
self._append(("Nice pull! ", "highlight"), ("Limited Character Board", "muted"))
```

## Extend

### Add a setting

1. Add the input to `index.html`.
2. Send its value from the `submit` handler in `app.js`, and list it in `updateControls()`
   so it locks during a capture.
3. Read it in `Bridge.start_capture`.

### Show a new kind of event

1. Add a method to `GuiReporter` that calls `self._emit("my_event", ...)`. If the runner
   calls it, add the same function to `console.py`.
2. Add `_on_my_event(self, ...)` to `Bridge`.
3. If it needs a new way to draw, call `self._emit("my_op", ...)` there and add `my_op` to
   `ops` in `app.js`.

`tests/test_gui.py` shows how to run a capture with a fake backend and check the events.

### Add a tracker button

Add an entry with a `label` and `url` to `SITES` in `trackers.py`. The page only passes the
entry's key, so it can't open anything that isn't listed.

| Setting | Effect |
| ------- | ------ |
| `drop` | Turns on [direct import](direct-import.md#get-your-site-added) |
| `disabled` | Grays out the button and shows this message instead |

To test against a local copy of Chiz.Pink, set `NTE_CHIZ_PINK_URL=http://localhost:3000`.

## Preview without the game

To see real exports in the banner tabs, run this with some history files in `exports/`:

```bash
python -m nte_history_exporter.gui --preview-exports
```

To show a capture in progress, put sample events on the queue:

```python
import webview
from nte_history_exporter.gui import app

bridge = app.Bridge()
app._create_window(webview, bridge)
bridge.events.put(("listening", "192.0.2.10", "npcap", ""))
for page in range(1, 6):
    bridge.events.put(("page", "Standard Board", page, False))
bridge.events.put(("missing", "Arc Miracle Box", [3]))
bridge.events.put(("achievements", 212, 38, 41, 6))
bridge.events.put(("inventory", 20, 286, 717, 291))
webview.start(**app._start_options())
```

To open the browser's developer tools with the window, add `debug=True` to
`webview.start`.

## Updates

When GitHub has a newer release, a button appears in the title bar. In a packaged app,
`self_update.py`:

1. Downloads this system's file from the release.
2. Checks it against the SHA-256 that GitHub publishes.
3. Swaps it with the running app, then starts the new one.

`asset_name()` has to match the file names in `.github/workflows/release.yml`.

If anything goes wrong before the swap, the installed app is left alone, the log says why,
and the release page opens instead. The page also opens when running from source, or if the
release has no file for this system. Updates wait until a running capture has finished, and
never touch the command-line version.
