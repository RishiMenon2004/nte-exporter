from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import threading
import time
import traceback
import webbrowser
from pathlib import Path
from typing import NoReturn

from nte_history_exporter.constants import EXPORTER_VERSION
from nte_history_exporter.decoder.server_region import SERVER_REGIONS
from nte_history_exporter.gui import self_update, theme, trackers
from nte_history_exporter.gui.reporter import GuiReporter, PromptReply
from nte_history_exporter.live_capture.libpcap import LibpcapUnavailable
from nte_history_exporter.live_capture.runner import DEFAULT_SCANS, SCANS, run_live_capture
from nte_history_exporter.update_check import ReleaseAsset, UpdateInfo, check_for_update

EXPORT_DIR = Path("exports")
WEB_DIR = Path(__file__).resolve().parent / "web"
BACKENDS = ("auto", "libpcap", "raw")
# Parts of an inventory export that direct import leaves out; the file has them.
DROP_OMITS = ("characters", "arcs", "equipment")
SMOKE_TIMEOUT_SECONDS = 60
# webbrowser.open returns before the browser has come forward, so the exports
# folder waits this long; opened any sooner it would end up behind the browser.
BROWSER_SETTLE_SECONDS = 0.6
# Lists the folder behind every open Explorer window and tab, one per line.
LIST_OPEN_FOLDERS_SCRIPT = (
    "[Console]::OutputEncoding = [Text.Encoding]::UTF8;"
    "(New-Object -ComObject Shell.Application).Windows() | ForEach-Object {"
    " try { $_.Document.Folder.Self.Path } catch {} }"
)

TEXT = theme.TEXT


def drop_plaintext(
    drop: dict, payloads: list[str], inventory: str | None = None, achievements: str | None = None
) -> str | None:
    """Group a capture into the document a direct import drop carries.

    ``drop`` is the site's setting from ``trackers.SITES``. Returns None if the
    site takes nothing from this capture.
    """
    exports = [json.loads(payload) for payload in payloads]
    skip_banners = drop.get("skip_banners", ())
    exports = [export for export in exports if export["banner"]["id"] not in skip_banners]
    if inventory is not None and drop.get("inventory"):
        document = json.loads(inventory)
        for section in DROP_OMITS:
            document.pop(section, None)
        exports.append(document)
    if achievements is not None and drop.get("achievements"):
        exports.append(json.loads(achievements))
    if not exports:
        return None
    return json.dumps({"version": 1, "exports": exports}, ensure_ascii=False, separators=(",", ":"))


def format_pages(pages: set[int]) -> str:
    """Collapse page numbers into ranges, e.g. {1, 2, 3, 5} -> "1-3, 5"."""
    ranges: list[str] = []
    ordered = sorted(pages)
    start = prev = None
    for page in ordered + [None]:
        if start is not None and (page is None or page != prev + 1):
            ranges.append(str(start) if start == prev else f"{start}-{prev}")
            start = None
        if page is not None and start is None:
            start = page
        prev = page
    return ", ".join(ranges)


class Bridge:
    """The page's view of the app, exposed to JavaScript as ``pywebview.api``.

    Capture runs on a worker thread and reports through ``self.events``. The
    page calls ``poll()`` on a timer, which turns those events into render
    operations (plain dicts handled by the ``ops`` table in web/app.js), so all
    capture logic stays here. Pywebview runs each JavaScript call on its own
    thread, hence the lock. Names starting with ``_`` are hidden from the page.
    """

    def __init__(self) -> None:
        self.events: queue.Queue = queue.Queue()
        self._window = None
        self._lock = threading.RLock()
        self._ops: list[dict] = []
        self._stop_event = threading.Event()
        self._worker: threading.Thread | None = None
        self._copy_after_capture = False
        self._close_when_done = False
        self._closing_confirmed = False
        self._payloads: list[str] = []  # Exports from the latest capture.
        self._inventory_payload: str | None = None
        self._achievement_payload: str | None = None
        self._pending_exports: list[dict] = []
        self._pending_account: list[tuple[Path, str]] = []  # Achievements and inventory.
        self._account_written = False
        self._pulls_written: set[Path] = set()
        self._files_written = False
        self._rows: dict[str, dict] = {}
        self._pages: dict[str, set[int]] = {}
        self._prompts: dict[int, PromptReply] = {}
        self._next_prompt = 0
        self._update: UpdateInfo | None = None
        self._updating = False
        self._update_percent = -1
        self._maximized = False
        self._restore_bounds: tuple[int, int, int, int] | None = None
        self._ready = threading.Event()

    def _attach(self, window) -> None:
        self._window = window

    # ------------------------------------------------------- called by the page

    def bootstrap(self) -> dict:
        return {
            "text": TEXT,
            "version": EXPORTER_VERSION,
            "platform": os.environ.get("NTE_GUI_PLATFORM") or sys.platform,
            "scans": [{"key": name, "checked": name in DEFAULT_SCANS} for name in SCANS],
            "backends": BACKENDS,
            "trackers": [
                {"key": key, "label": site["label"], "disabled": site.get("disabled")}
                for key, site in trackers.SITES.items()
            ],
        }

    def ready(self) -> None:
        """The page has rendered; start the window-dependent work."""
        self._ready.set()
        use_dark_title_bar(self._window)
        threading.Thread(target=self._check_for_update, daemon=True).start()

    def poll(self) -> list[dict]:
        with self._lock:
            try:
                while True:
                    name, *args = self.events.get_nowait()
                    getattr(self, f"_on_{name}")(*args)
            except queue.Empty:
                pass
            ops, self._ops = self._ops, []
            return ops

    def start_capture(self, settings: dict) -> None:
        chosen = settings.get("scans", DEFAULT_SCANS)
        scans = tuple(name for name in SCANS if name in chosen)
        if not scans:
            return  # The page keeps the button disabled until something is ticked.
        with self._lock:
            if self._capture_running() or self._updating:
                return
            self._rows.clear()
            self._pages.clear()
            self._payloads = []
            self._inventory_payload = None
            self._achievement_payload = None
            self._pending_exports = []
            self._pending_account = []
            self._account_written = False
            self._pulls_written = set()
            self._files_written = False
            self._emit("reset")
            backend = settings.get("backend")
            options = {
                "scans": scans,
                "interface_ip": (settings.get("interface_ip") or "").strip() or None,
                "capture_backend": backend if backend in BACKENDS else "auto",
                "write_debug_csv": bool(settings.get("debug")),
                "user_uid": (settings.get("user_uid") or "").strip() or None,
            }
            self._copy_after_capture = bool(settings.get("copy_clipboard"))
            self._stop_event.clear()
            self._worker = threading.Thread(target=self._run_capture, args=(options,), daemon=True)
            self._worker.start()
            self._emit("state", state="running")

    def stop_capture(self) -> None:
        with self._lock:
            self._request_stop()

    def answer_prompt(self, prompt_id: int, value: str | None) -> None:
        with self._lock:
            reply = self._prompts.pop(prompt_id, None)
        if reply is not None:
            reply.answer((value or "").strip() or None)

    def report_copy(self, copied: bool) -> None:
        with self._lock:
            self._append((TEXT["copied"] if copied else TEXT["copy_failed"], "success" if copied else "warning"))

    def open_exports(self) -> None:
        EXPORT_DIR.mkdir(parents=True, exist_ok=True)
        path = str(EXPORT_DIR.resolve())
        if sys.platform == "win32":
            os.startfile(path)
        elif sys.platform == "darwin":
            subprocess.Popen(["open", path])
        else:
            subprocess.Popen(["xdg-open", path])

    def open_update(self) -> None:
        """Install the update if this build can, or else show its release page."""
        with self._lock:
            if self._update is None or self._updating:
                return
            asset = self_update.find_asset(self._update)
            if asset is None:
                webbrowser.open(self._update.release_url)
            elif self._capture_running():
                self._append((TEXT["update_blocked"], "warning"))
            else:
                self._updating = True
                self._emit("update", text=TEXT["update_downloading"].format(percent=0), busy=True)
                threading.Thread(target=self._run_update, args=(asset,), daemon=True).start()

    def import_drop(self, key: str) -> dict | None:
        """What the page should encrypt and upload for this tracker, if anything."""
        site = trackers.SITES.get(key, {})
        if site.get("disabled"):
            return None
        drop = site.get("drop")
        with self._lock:
            plaintext = self._drop_plaintext(drop) if drop else None
        if plaintext is None:
            return None
        return {"upload_url": drop["upload_url"], "plaintext": plaintext}

    def _drop_plaintext(self, drop: dict) -> str | None:
        return drop_plaintext(drop, self._payloads, self._inventory_payload, self._achievement_payload)

    def report_drop_failed(self, key: str, reason: str) -> None:
        site = trackers.SITES.get(key)
        if site:
            with self._lock:
                self._append((TEXT["drop_failed"].format(site=site["label"], reason=reason), "warning"))

    def open_tracker(self, key: str, fragment: str | None = None) -> None:
        """Open a tracker site: on an uploaded drop if there is one, or else
        with the exports folder alongside it, ready to drag from.

        ``fragment`` is the drop's "<dropId>.<key>". It goes after the # so that
        the decryption key is never sent to a server.
        """
        site = trackers.SITES.get(key)
        if not site:
            return
        if site.get("disabled"):
            with self._lock:
                self._emit(
                    "dialog",
                    kind="alert",
                    title=site["label"],
                    message=site["disabled"],
                    buttons=[{"label": TEXT["dismiss"], "value": "dismiss", "primary": True, "cancel": True}],
                )
            return
        if fragment and "drop" in site:
            webbrowser.open(f"{site['drop']['open_url']}#{fragment}")
            with self._lock:
                self._append((TEXT["drop_sent"].format(site=site["label"]), "success"))
                self._emit("status", text=TEXT["drop_sent"].format(site=site["label"]))
                # Pulls the site took need no file. Anything it didn't take does,
                # and so does account data, since a drop has only part of it.
                skipped = site["drop"].get("skip_banners", ())
                self._write_pull_files(
                    [
                        item
                        for item in self._pending_exports
                        if json.loads(item["payload"])["banner"]["id"] in skipped
                    ]
                )
                self._write_account_files()
            return
        with self._lock:
            if not self._files_written and (self._pending_exports or self._pending_account):
                saved = self._write_pending_exports()
                if saved:
                    self._emit("status", text=TEXT["status_done"].format(count=saved))
        folder_needed = not exports_folder_is_open()
        webbrowser.open(site["url"])
        if folder_needed:
            time.sleep(BROWSER_SETTLE_SECONDS)
            try:
                self.open_exports()
            except OSError:
                pass  # The site is open, which is the main thing.

    def save_exports(self) -> int:
        """Write pending capture exports to disk when the user chooses Save JSON."""
        with self._lock:
            saved = self._write_pending_exports()
            self._emit("status", text=TEXT["status_done"].format(count=saved))
            return saved

    def resolve_close(self, choice: str) -> None:
        """Answer to the dialog raised by ``_on_window_closing``."""
        if choice == "save":
            with self._lock:
                self._close_when_done = True
                self._request_stop()
        elif choice == "discard":
            self._close_window()

    def minimize_window(self) -> None:
        if self._window is not None:
            self._window.minimize()

    def toggle_maximize(self) -> bool:
        if self._window is None:
            return False
        if self._maximized:
            if sys.platform == "darwin" and self._restore_bounds is not None:
                x, y, width, height = self._restore_bounds
                self._window.resize(width, height)
                self._window.move(x, y)
            else:
                self._window.restore()
            self._maximized = False
        else:
            if sys.platform == "darwin":
                self._restore_bounds = (
                    self._window.x,
                    self._window.y,
                    self._window.width,
                    self._window.height,
                )
            self._window.maximize()
            self._maximized = True
        return self._maximized

    def close_window(self) -> None:
        if self._window is None:
            return
        if self._on_window_closing():
            self._close_window()

    # ------------------------------------------------------------ capture flow

    def _capture_running(self) -> bool:
        return self._worker is not None and self._worker.is_alive()

    def _run_capture(self, options: dict) -> None:
        """Runs on the worker thread; reports back only through self.events."""
        try:
            result = run_live_capture(
                **options,
                reporter=GuiReporter(self.events),
                stop_requested=self._stop_event.is_set,
                write_files=False,  # The user chooses between files and a tracker.
            )
        except (LibpcapUnavailable, PermissionError) as exc:
            self.events.put(("failed", str(exc), TEXT["capture_permission_hint"]))
        except Exception as exc:
            self.events.put(("failed", f"{type(exc).__name__}: {exc}", traceback.format_exc()))
        else:
            self.events.put(("finished", result))

    def _run_update(self, asset: ReleaseAsset) -> None:
        """Runs on a worker thread; reports back only through self.events."""
        target = self_update.current_install()
        try:
            downloaded = self_update.download(
                asset, target, lambda percent: self.events.put(("update_progress", percent))
            )
            self.events.put(("update_installing",))
            self_update.install(downloaded, target)
        except Exception as exc:
            self.events.put(("update_failed", str(exc) or type(exc).__name__))
        else:
            self._close_window()

    def _request_stop(self) -> None:
        self._stop_event.set()
        self._emit("state", state="stopping")
        self._emit("status", text=TEXT["status_saving"])

    def _on_window_closing(self) -> bool:
        """Pywebview close hook; returning False keeps the window open."""
        if self._closing_confirmed or not self._capture_running():
            return True
        with self._lock:
            if not self._close_when_done:
                self._emit(
                    "dialog",
                    kind="close",
                    title=TEXT["close_title"],
                    message=TEXT["close_while_running"],
                    buttons=[
                        {"label": TEXT["close_cancel"], "value": "cancel", "cancel": True},
                        {"label": TEXT["close_discard"], "value": "discard"},
                        {"label": TEXT["close_save"], "value": "save", "primary": True},
                    ],
                )
        return False

    def _close_window(self) -> None:
        self._closing_confirmed = True
        # destroy() waits for the UI thread, which may be serving this very call.
        threading.Thread(target=self._window.destroy, daemon=True).start()

    # ---------------------------------------------------------- event handlers

    def _on_log(self, text: str, tag: str) -> None:
        self._append((text, tag))

    def _on_listening(self, local_ip: str, backend: str, detail: str) -> None:
        self._append(("Listening on ", "muted"), (local_ip, "heading"))
        backend_detail = f" ({detail})" if detail and detail != local_ip else ""
        self._append((f"Capture backend: {backend}{backend_detail}", "muted"))
        self._append((TEXT["ready"], "success"))
        self._append(("", "info"))
        self._emit("status", text=TEXT["status_listening"].format(ip=local_ip, backend=backend))

    def _on_page(self, label: str, page: int | None, recaptured: bool) -> None:
        if page is not None:
            self._pages.setdefault(label, set()).add(page)
        action = "recaptured" if recaptured else "page"
        self._append(("+ ", "success"), (label, "info"), (f"  {action} {page}", "muted"))
        if self._rows.get(label, {}).get("tag") == "warning":
            self._set_row(label, None, None)
        else:
            self._set_row(label, "Receiving pages", "")

    def _on_missing(self, label: str, pages: list[int]) -> None:
        page_list = ", ".join(str(page) for page in pages)
        self._append((f"! {label} missing page(s): {page_list}.", "warning"))
        self._append((f"  {TEXT['gap_hint']}", "info"))
        self._set_row(label, f"Missing page(s) {page_list}", "warning")

    def _on_recovered(self, label: str) -> None:
        self._append((f"+ {label} page gap recovered.", "success"))
        self._set_row(label, "Gap recovered", "success")

    def _on_achievements(
        self, in_game_completed: int, in_game_in_progress: int, ps_completed: int, ps_in_progress: int
    ) -> None:
        self._append(("+ ", "success"), ("Achievements captured", "info"))
        self._append((f"    In-game      {in_game_completed} completed, {in_game_in_progress} in progress", "muted"))
        self._append((f"    PlayStation  {ps_completed} completed, {ps_in_progress} in progress", "muted"))
        self._set_row(
            TEXT["achievements_row"],
            f"{in_game_completed + ps_completed} completed, {in_game_in_progress + ps_in_progress} in progress",
            "success",
        )

    def _on_inventory_loading(self) -> None:
        self._append(("+ ", "success"), (TEXT["inventory_loading"], "info"))
        self._set_row(TEXT["inventory_row"], TEXT["inventory_waiting"], "")

    def _on_inventory(
        self, characters: int, arcs: int, equipment: int, items: int, complete: bool = True
    ) -> None:
        if complete:
            self._append(("+ ", "success"), ("Inventory captured", "info"))
        else:
            self._append(("! Inventory only partly captured", "warning"))
        self._append((f"    {characters} characters, {arcs} arcs, {equipment} equipment, {items} other items", "muted"))
        self._set_row(TEXT["inventory_row"], f"{characters + arcs + equipment + items} entries", "success" if complete else "warning")

    def _on_results(self) -> None:
        self._append(("", "info"))
        self._append(("Results", "heading"))

    def _on_summary(self, name: str, decoded: int, exported: int, skipped: int) -> None:
        self._append(
            (f"{name:<30}", "info"),
            (f"decoded {decoded}   ", "muted"),
            (f"exported {exported}   ", "success"),
            (f"skipped {skipped}", "warning" if skipped else "muted"),
        )

    def _on_prompt(self, kind: str, reply: PromptReply) -> None:
        self._next_prompt += 1
        self._prompts[self._next_prompt] = reply
        if kind == "user_uid":
            title, message, choices = TEXT["uid_prompt_title"], TEXT["uid_prompt"], None
        else:
            title, message = TEXT["server_prompt_title"], TEXT["server_prompt"]
            choices = [(server_id, details["name"]) for server_id, details in SERVER_REGIONS.items()]
        self._emit(
            "dialog",
            kind="prompt",
            id=self._next_prompt,
            title=title,
            message=message,
            choices=choices,
            buttons=[
                {"label": TEXT["skip"], "value": "skip", "cancel": True},
                {"label": TEXT["ok"], "value": "submit", "primary": True},
            ],
        )

    def _on_finished(self, result: dict) -> None:
        self._emit("state", state="idle")
        if self._rows.get(TEXT["inventory_row"], {}).get("status") == TEXT["inventory_waiting"]:
            self._set_row(TEXT["inventory_row"], TEXT["inventory_missing"], "warning")
        exports = result["exports"]
        self._payloads = [export["payload"] for export in exports]
        self._inventory_payload = result.get("inventory_payload")
        self._achievement_payload = result.get("achievement_payload")
        self._pending_exports = [
            export for export in exports if export.get("json_path") is not None and isinstance(export.get("payload"), str)
        ]
        account = [
            (result.get(f"{name}_path"), result.get(f"{name}_payload"))
            for name in ("achievement", "inventory")
        ]
        account = [(path, payload) for path, payload in account if path is not None]
        self._pending_account = [
            (path, payload) for path, payload in account if isinstance(payload, str)
        ]
        self._files_written = bool(result.get("written", False))
        pull_banners = _extract_pull_banners(exports)
        if pull_banners:
            self._emit("pulls", banners=pull_banners)
        if self._copy_after_capture and len(exports) == 1:
            # Written by the page; report_copy() logs how that went.
            self._emit("copy", text=exports[0]["payload"])
        elif self._copy_after_capture and len(exports) > 1:
            self._append((TEXT["copy_skipped"], "muted"))
        total = len(exports) + len(account)
        if self._close_when_done:
            saved = self._write_pending_exports() if not self._files_written else total
            self._emit("status", text=TEXT["status_done"].format(count=saved))
            self._close_window()
            return
        if total == 0:
            self._emit("status", text=TEXT["status_done"].format(count=0))
            return
        if self._files_written or not (self._pending_exports or self._pending_account):
            self._emit("status", text=TEXT["status_done"].format(count=total))
            return
        self._emit("status", text=TEXT["status_captured"].format(count=total))
        buttons: list[dict] = [
            {"label": TEXT["export_save_json"], "value": "save", "cancel": True},
        ]
        for key, site in trackers.SITES.items():
            disabled_msg = site.get("disabled")
            btn: dict = {
                "label": TEXT["export_import_site"].format(site=site["label"]),
                "value": f"tracker:{key}",
            }
            if disabled_msg:
                btn["disabled"] = True
                btn["title"] = disabled_msg
            elif "drop" in site and self._drop_plaintext(site["drop"]) is not None:
                btn["primary"] = True
            buttons.append(btn)
        if not any(b.get("primary") for b in buttons):
            buttons[0]["primary"] = True
        self._emit(
            "dialog",
            kind="export_choice",
            title=TEXT["export_choice_title"],
            message=TEXT["export_choice_message"],
            buttons=buttons,
        )

    def _on_failed(self, message: str, detail: str) -> None:
        self._emit("state", state="idle")
        self._append((message, "error"))
        self._append((detail, "muted"))
        self._emit("status", text=TEXT["status_failed"])
        if self._close_when_done:
            self._close_window()
            return
        self._emit(
            "dialog",
            kind="alert",
            title=TEXT["capture_failed_title"],
            message=message,
            buttons=[{"label": TEXT["dismiss"], "value": "dismiss", "primary": True, "cancel": True}],
        )

    def _on_update(self, update: UpdateInfo) -> None:
        self._update = update
        self._emit("update", text=self._update_label(), busy=False)

    def _on_update_progress(self, percent: int) -> None:
        if percent != self._update_percent:
            self._update_percent = percent
            self._emit("update", text=TEXT["update_downloading"].format(percent=percent), busy=True)

    def _on_update_installing(self) -> None:
        self._emit("update", text=TEXT["update_installing"], busy=True)

    def _on_update_failed(self, reason: str) -> None:
        self._updating = False
        self._update_percent = -1
        self._append((TEXT["update_failed"].format(reason=reason), "warning"))
        self._emit("update", text=self._update_label(), busy=False)
        webbrowser.open(self._update.release_url)

    # ----------------------------------------------------------------- helpers

    def _write_pending_exports(self) -> int:
        if self._files_written:
            return len(self._pending_exports) + len(self._pending_account)
        self._write_pull_files(self._pending_exports)
        self._write_account_files()
        self._files_written = True
        return len(self._pending_exports) + len(self._pending_account)

    def _write_pull_files(self, exports: list[dict]) -> None:
        if self._files_written:
            return
        for item in exports:
            path = Path(item["json_path"])
            if path in self._pulls_written:
                continue
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(item["payload"], encoding="utf-8")
            self._append((f"Export written: {path}", "muted"))
            self._pulls_written.add(path)

    def _write_account_files(self) -> None:
        if self._files_written or self._account_written:
            return
        for path, payload in self._pending_account:
            path = Path(path)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(payload, encoding="utf-8")
            self._append((f"Export written: {path}", "muted"))
        self._account_written = True

    def _update_label(self) -> str:
        key = "update_install" if self_update.find_asset(self._update) else "update_available"
        return TEXT[key].format(version=self._update.latest_version)

    def _emit(self, op: str, **fields) -> None:
        self._ops.append({"op": op, **fields})

    def _append(self, *segments: tuple[str, str]) -> None:
        self._emit("log", segments=segments)

    def _set_row(self, label: str, status: str | None, tag: str | None) -> None:
        """Insert or update a captured-list row; None keeps the current status/tag."""
        row = self._rows.setdefault(label, {"status": "", "tag": ""})
        if status is not None:
            row["status"] = status
        if tag is not None:
            row["tag"] = tag
        self._emit("row", label=label, pages=format_pages(self._pages.get(label, set())), **row)

    def _check_for_update(self) -> None:
        update = check_for_update(EXPORTER_VERSION)
        if update:
            self.events.put(("update", update))


def _extract_pull_banners(exports: list[dict]) -> list[dict]:
    """Build lightweight banner/record payloads for the GUI pull list."""
    banners: list[dict] = []
    for item in exports:
        doc = item.get("export")
        if not isinstance(doc, dict):
            payload = item.get("payload")
            if not isinstance(payload, str):
                continue
            try:
                doc = json.loads(payload)
            except json.JSONDecodeError:
                continue
        banner = doc.get("banner") if isinstance(doc, dict) else None
        records = doc.get("records") if isinstance(doc, dict) else None
        if not isinstance(banner, dict) or not banner.get("id") or not isinstance(records, list):
            continue
        banners.append(
            {
                "id": banner["id"],
                "name": banner.get("name") or banner["id"],
                "system": banner.get("system") or "",
                "records": records,
            }
        )
    return banners


def _load_preview_exports(directory: Path) -> list[dict]:
    """Load the newest export JSON per banner from ``directory`` for UI preview."""
    if not directory.is_dir():
        return []
    latest_by_banner: dict[str, tuple[float, dict]] = {}
    for path in directory.glob("*.json"):
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(doc, dict) or doc.get("format") != "nte-history-export":
            continue
        banner = doc.get("banner")
        if not isinstance(banner, dict) or not banner.get("id") or not isinstance(doc.get("records"), list):
            continue
        mtime = path.stat().st_mtime
        banner_id = banner["id"]
        prev = latest_by_banner.get(banner_id)
        if prev is None or mtime > prev[0]:
            latest_by_banner[banner_id] = (mtime, doc)
    return [{"export": doc, "payload": json.dumps(doc, ensure_ascii=False)} for _, doc in latest_by_banner.values()]


def open_explorer_folders() -> list[str]:
    """Folders open in Windows Explorer; empty elsewhere or if Explorer can't be asked."""
    if sys.platform != "win32":
        return []
    try:
        result = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", LIST_OPEN_FOLDERS_SCRIPT],
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
    except (OSError, subprocess.SubprocessError):
        return []
    return [line.strip() for line in result.stdout.splitlines() if line.strip()]


def exports_folder_is_open() -> bool:
    target = os.path.normcase(os.path.normpath(EXPORT_DIR.resolve()))
    return any(os.path.normcase(os.path.normpath(folder)) == target for folder in open_explorer_folders())


def use_dark_title_bar(window) -> None:
    """Ask Windows 10/11 for a dark title bar to match the page; a no-op elsewhere."""
    if sys.platform != "win32":
        return
    try:
        import ctypes

        hwnd = window.native.Handle.ToInt32()
        value = ctypes.c_int(1)
        DWMWA_USE_IMMERSIVE_DARK_MODE = 20
        ctypes.windll.dwmapi.DwmSetWindowAttribute(
            hwnd, DWMWA_USE_IMMERSIVE_DARK_MODE, ctypes.byref(value), ctypes.sizeof(value)
        )
    except Exception:
        pass


def _create_window(webview, bridge: Bridge, hidden: bool = False):
    window = webview.create_window(
        TEXT["window_title"],
        url=str(WEB_DIR / "index.html"),
        js_api=bridge,
        width=theme.WINDOW["size"][0],
        height=theme.WINDOW["size"][1],
        min_size=theme.WINDOW["min_size"],
        background_color=theme.WINDOW["background"],
        text_select=True,
        hidden=hidden,
        frameless=True,
        easy_drag=False,
    )
    bridge._attach(window)
    window.events.closing += bridge._on_window_closing
    return window


def _start_options() -> dict:
    # A local http server gives the page a secure context for the clipboard API.
    # Windows must not fall back to the legacy MSHTML engine, which cannot render the page.
    options: dict = {"http_server": True}
    if sys.platform == "win32":
        options["gui"] = "edgechromium"
    return options


def _show_startup_error(error: Exception) -> None:
    """A windowed build has no console, so report a failed start with a native dialog."""
    message = TEXT["webview_missing"].format(error=error)
    print(message, file=sys.stderr)
    if sys.platform == "win32":
        import ctypes

        MB_ICONERROR = 0x10
        ctypes.windll.user32.MessageBoxW(None, message, TEXT["window_title"], MB_ICONERROR)


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if "--smoke-test" in args:
        return _smoke_test()
    _use_writable_working_dir()
    threading.Thread(target=self_update.remove_leftovers, daemon=True).start()
    try:
        import webview

        bridge = Bridge()
        if "--preview-exports" in args:
            preview = _load_preview_exports(EXPORT_DIR)
            if preview:
                for item in preview:
                    doc = item["export"]
                    banner_name = doc["banner"]["name"]
                    pages = doc.get("scan", {}).get("pages_seen") or []
                    if pages:
                        bridge._pages[banner_name] = set(pages)
                    bridge._set_row(banner_name, f"{len(doc['records'])} pulls loaded", "success")
                bridge._payloads = [item["payload"] for item in preview]
                bridge._emit("pulls", banners=_extract_pull_banners(preview))
        _create_window(webview, bridge)
        webview.start(**_start_options())
    except Exception as exc:
        _show_startup_error(exc)
        return 1
    _exit_now(0)


def _exit_now(code: int) -> NoReturn:
    """End the process once the window is gone, without waiting for other threads.

    pywebview answers each call from the page on its own non-daemon thread. On GTK
    and macOS, one still sending its result to the closed page waits forever, which
    would leave the app running in the background after its window closed.
    """
    for stream in (sys.stdout, sys.stderr):
        try:
            if stream:
                stream.flush()
        except Exception:
            pass
    os._exit(code)


def _use_writable_working_dir() -> None:
    """Move to a folder the user can find, since exports/ is relative to the working directory.

    A macOS .app is started in "/", and a file manager may start a binary in a
    read-only folder; on Windows a double-clicked exe starts next to itself and
    stays there.
    """
    if sys.platform == "darwin" and getattr(sys, "frozen", False):
        target = Path.home() / "Documents" / "NTE History Exporter"
    elif os.access(Path.cwd(), os.W_OK):
        return
    else:
        target = Path.home() / "NTE History Exporter"
    try:
        target.mkdir(parents=True, exist_ok=True)
        os.chdir(target)
    except OSError:
        pass


def _smoke_test() -> int:
    """Load the whole page in a hidden window and exit; used by CI to check packaged builds.

    Passes only if the page's script reached the bridge, which proves the
    webview, the bundled web files and the JavaScript link all work. A windowed
    build has no console and shows a blocking dialog on an uncaught error, so
    failures are turned into exit code 1 instead.
    """
    def say(message: str) -> None:
        # Shows in CI logs; a windowed Windows build has no stderr and prints nothing.
        print(f"smoke test: {message}", file=sys.stderr, flush=True)

    def give_up() -> None:
        say("still running, giving up")
        os._exit(1)

    # A webview that never closes would otherwise keep the build waiting forever.
    watchdog = threading.Timer(SMOKE_TIMEOUT_SECONDS + 30, give_up)
    watchdog.daemon = True
    watchdog.start()
    try:
        import webview

        bridge = Bridge()
        window = _create_window(webview, bridge, hidden=True)
        outcome: list[bool] = []

        def wait_for_page() -> None:
            ready = bridge._ready.wait(SMOKE_TIMEOUT_SECONDS)
            outcome.append(ready)
            say("page is ready" if ready else f"page not ready after {SMOKE_TIMEOUT_SECONDS}s")
            try:
                window.destroy()
                say("window closing")
            except Exception:
                traceback.print_exc()
                os._exit(1)

        say("starting webview")
        webview.start(wait_for_page, **_start_options())
        say("webview stopped")
        _exit_now(0 if outcome == [True] else 1)
    except Exception:
        traceback.print_exc()
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
