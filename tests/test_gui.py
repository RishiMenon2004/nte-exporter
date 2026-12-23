import json
import os
import queue
import re
import threading
from types import SimpleNamespace

from tests.support import *  # noqa: F401,F403
from nte_history_exporter.gui import theme, trackers
from nte_history_exporter.gui.app import Bridge, format_pages
from nte_history_exporter.gui.reporter import GuiReporter, PromptReply
from nte_history_exporter.live_capture.runner import run_live_capture
from tests.test_inventory import CONNECTION, login_packets


def drain(events: queue.Queue) -> list[tuple]:
    items = []
    while not events.empty():
        items.append(events.get_nowait())
    return items


class IdleCapture:
    name = "npcap"
    detail = r"\Device\NPF_test"
    fallback_reason = ""

    def __init__(self):
        self.closed = False

    def packets(self):
        while True:
            yield None

    def stats(self):
        return None

    def close(self):
        self.closed = True


class GuiReporterTests(unittest.TestCase):
    def test_runner_stops_on_callback_and_reports_through_queue(self):
        events = queue.Queue()
        capture = IdleCapture()
        polls = []

        def stop_requested():
            polls.append(None)
            return len(polls) >= 3

        with patch(
            "nte_history_exporter.live_capture.runner.open_capture_backend",
            return_value=capture,
        ):
            result = run_live_capture(
                interface_ip="192.0.2.1",
                reporter=GuiReporter(events),
                stop_requested=stop_requested,
            )

        self.assertTrue(capture.closed)
        self.assertEqual(result["exports"], [])
        self.assertEqual(len(polls), 3)
        names = [event[0] for event in drain(events)]
        self.assertEqual(names[0], "listening")
        self.assertIn("results", names)

    def test_runner_reports_no_pages_problem(self):
        events = queue.Queue()
        with patch(
            "nte_history_exporter.live_capture.runner.open_capture_backend",
            return_value=IdleCapture(),
        ):
            run_live_capture(interface_ip="192.0.2.1", reporter=GuiReporter(events), stop_requested=lambda: True)

        self.assertIn(("log", "No history pages were captured.", "warning"), drain(events))

    def run_login_capture(self, *scans):
        class LoginCapture(IdleCapture):
            name, detail, fallback_reason = "npcap", "", None

            def packets(self):
                for payload in login_packets():
                    yield SimpleNamespace(
                        protocol="udp",
                        payload=payload,
                        src_ip=CONNECTION[0],
                        src_port=CONNECTION[1],
                        dst_ip="192.0.2.1",
                        dst_port=CONNECTION[2],
                    )
                yield None

        events = queue.Queue()
        with (
            patch(
                "nte_history_exporter.live_capture.runner.open_capture_backend",
                return_value=LoginCapture(),
            ),
            patch("nte_history_exporter.live_capture.runner.INVENTORY_SETTLE_SECONDS", 0),
        ):
            result = run_live_capture(
                scans=scans,
                interface_ip="192.0.2.1",
                user_uid="123",
                reporter=GuiReporter(events),
                stop_requested=lambda: False,
                write_files=False,
            )
        return result, drain(events)

    def test_inventory_scan_captures_the_inventory_at_login(self):
        result, events = self.run_login_capture("inventory")

        self.assertRegex(result["inventory_path"].name, r"^123_Inventory_\d{8}_\d{6}")
        self.assertFalse(result["inventory_path"].exists())
        export = json.loads(result["inventory_payload"])
        self.assertEqual(export["scan"]["equipment"], 1)
        self.assertEqual([e for e in events if e[0] == "inventory"], [("inventory", 1, 1, 1, 15, True)])
        self.assertEqual([e[0] for e in events].count("inventory_loading"), 1)

    def test_stopping_before_the_inventory_has_loaded(self):
        payloads = login_packets()
        for count, warning in (
            (1, "  The capture stopped before it arrived"),
            (len(payloads), None),
        ):
            sent = []

            class LoginCapture(IdleCapture):
                def packets(self):
                    for payload in payloads[:count]:
                        sent.append(payload)
                        yield SimpleNamespace(
                            protocol="udp",
                            payload=payload,
                            src_ip=CONNECTION[0],
                            src_port=CONNECTION[1],
                            dst_ip="192.0.2.1",
                            dst_port=CONNECTION[2],
                        )
                    sent.append(None)
                    yield None

            events = queue.Queue()
            with (
                self.subTest(count=count),
                patch(
                    "nte_history_exporter.live_capture.runner.open_capture_backend",
                    return_value=LoginCapture(),
                ),
            ):
                result = run_live_capture(
                    scans=("inventory",),
                    interface_ip="192.0.2.1",
                    user_uid="123",
                    reporter=GuiReporter(events),
                    stop_requested=lambda: len(sent) > count,
                    write_files=False,
                )
                seen = drain(events)
                self.assertIn(("inventory_loading",), seen)
                if warning:
                    self.assertIsNone(result["inventory_payload"])
                    self.assertTrue(
                        any(e[0] == "log" and warning.strip() in e[1] for e in seen), seen
                    )
                else:
                    warnings = json.loads(result["inventory_payload"])["scan"]["warnings"]
                    self.assertEqual([w["code"] for w in warnings], ["INVENTORY_INCOMPLETE"])
                    self.assertIn(("inventory", 1, 1, 1, 15, False), seen)

    def test_inventory_row_shows_loading_then_missing(self):
        bridge = Bridge()
        bridge.events.put(("inventory_loading",))
        bridge.events.put(("finished", {"exports": []}))
        rows = [op["status"] for op in bridge.poll() if op["op"] == "row"]
        self.assertEqual(
            rows, [theme.TEXT["inventory_waiting"], theme.TEXT["inventory_missing"]]
        )

    def test_pull_scan_ignores_the_inventory(self):
        result, events = self.run_login_capture("pulls")

        self.assertIsNone(result["inventory_path"])
        self.assertNotIn("inventory", [event[0] for event in events])
        self.assertIn(("log", "No history pages were captured.", "warning"), events)

    def test_pages_are_only_collected_when_scanning_pulls(self):
        class HistoryCapture(IdleCapture):
            def packets(self):
                yield from fixture_packets("replay")

        for scans in (("pulls",), ("inventory",), ("achievements", "inventory")):
            events = queue.Queue()
            with (
                self.subTest(scans=scans),
                patch(
                    "nte_history_exporter.live_capture.runner.open_capture_backend",
                    return_value=HistoryCapture(),
                ),
                patch.object(GuiReporter, "prompt_server_id", return_value=None),
            ):
                result = run_live_capture(
                    scans=scans,
                    interface_ip=load_network_fixture()["local_ip"],
                    user_uid="123",
                    reporter=GuiReporter(events),
                    stop_requested=lambda: False,
                    write_files=False,
                )
                names = [event[0] for event in drain(events)]
                self.assertEqual(bool(result["exports"]), "pulls" in scans)
                self.assertEqual("page" in names, "pulls" in scans)

    def test_missing_login_data_is_reported_for_each_scan(self):
        for scans, message in (
            (("inventory",), "Your inventory was not captured."),
            (("achievements",), "Your achievements were not captured."),
            (("achievements", "inventory"), "Your achievements and inventory were not captured."),
        ):
            events = queue.Queue()
            with (
                self.subTest(scans=scans),
                patch(
                    "nte_history_exporter.live_capture.runner.open_capture_backend",
                    return_value=IdleCapture(),
                ),
            ):
                run_live_capture(
                    scans=scans,
                    interface_ip="192.0.2.1",
                    reporter=GuiReporter(events),
                    stop_requested=lambda: True,
                )
                logs = [event[1] for event in drain(events) if event[0] == "log"]
                self.assertIn(message, logs)
                self.assertNotIn("No history pages were captured.", logs)

    def test_runner_rejects_an_unknown_or_empty_scan(self):
        for scans in ((), ("pulls", "nonsense")):
            with self.subTest(scans=scans), self.assertRaises(ValueError):
                run_live_capture(scans=scans, interface_ip="192.0.2.1")

    def test_cli_scan_list(self):
        from nte_history_exporter import cli

        self.assertEqual(cli.parse_scans("inventory, pulls"), ("pulls", "inventory"))
        with patch("sys.stderr"):
            for argv in (["--scan", "nonsense"], ["--scan", ""], ["--scan", "pulls", "x.flows"]):
                with self.subTest(argv=argv), self.assertRaises(SystemExit):
                    cli.main(argv)

    def test_prompt_blocks_until_answered(self):
        events = queue.Queue()
        reporter = GuiReporter(events)
        answers = []
        worker = threading.Thread(target=lambda: answers.append(reporter.prompt_server_id()))
        worker.start()

        name, kind, reply = events.get(timeout=2)
        self.assertEqual((name, kind), ("prompt", "server_id"))
        self.assertTrue(worker.is_alive())
        reply.answer("23003")
        worker.join(timeout=2)

        self.assertEqual(answers, ["23003"])

    def test_page_only_uses_defined_text_keys(self):
        from nte_history_exporter.gui import app, theme

        page = (app.WEB_DIR / "index.html").read_text(encoding="utf-8")
        script = (app.WEB_DIR / "app.js").read_text(encoding="utf-8")
        keys = set(re.findall(r'data-text="(\w+)"', page)) | set(re.findall(r"TEXT\.(\w+)", script))
        self.assertTrue(keys)
        self.assertEqual(keys - set(theme.TEXT), set())

    def test_working_dir_moves_only_when_needed(self):
        from nte_history_exporter.gui import app

        with TemporaryDirectory() as tmp:
            # Resolve symlinks: on macOS the temp dir is under /var -> /private/var,
            # and Path.cwd() reports the resolved path.
            home = Path(tmp).resolve()
            start = Path.cwd()
            try:
                with patch.object(app.Path, "home", return_value=home):
                    with patch.object(app.sys, "platform", "win32"), patch.object(app.os, "access", return_value=True):
                        app._use_writable_working_dir()
                        self.assertEqual(Path.cwd(), start)

                    with patch.object(app.sys, "platform", "linux"), patch.object(app.os, "access", return_value=False):
                        app._use_writable_working_dir()
                        self.assertEqual(Path.cwd(), home / "NTE History Exporter")

                    with patch.object(app.sys, "platform", "darwin"), patch.object(app.sys, "frozen", True, create=True):
                        app._use_writable_working_dir()
                        self.assertEqual(Path.cwd(), home / "Documents" / "NTE History Exporter")
            finally:
                os.chdir(start)

    def test_format_pages_collapses_ranges(self):
        self.assertEqual(format_pages({1, 2, 3, 5, 7, 8}), "1-3, 5, 7-8")
        self.assertEqual(format_pages({4}), "4")
        self.assertEqual(format_pages(set()), "")


class BridgeTests(unittest.TestCase):
    def setUp(self):
        self.bridge = Bridge()

    def ops(self, *names):
        for event in names:
            self.bridge.events.put(event)
        return self.bridge.poll()

    def test_rows_collect_pages_and_keep_a_gap_warning(self):
        self.ops(("page", "Arc Miracle Box", 1, False), ("page", "Arc Miracle Box", 2, False))
        self.ops(("missing", "Arc Miracle Box", [3]))
        rows = [op for op in self.ops(("page", "Arc Miracle Box", 4, False)) if op["op"] == "row"]

        self.assertEqual(
            rows,
            [
                {
                    "op": "row",
                    "label": "Arc Miracle Box",
                    "pages": "1-2, 4",
                    "status": "Missing page(s) 3",
                    "tag": "warning",
                }
            ],
        )

        recovered = [op for op in self.ops(("recovered", "Arc Miracle Box")) if op["op"] == "row"]
        self.assertEqual((recovered[0]["status"], recovered[0]["tag"]), ("Gap recovered", "success"))

    def test_prompt_answer_reaches_the_waiting_reply(self):
        reply = PromptReply()
        dialog = self.ops(("prompt", "server_id", reply))[0]

        self.assertEqual((dialog["op"], dialog["kind"]), ("dialog", "prompt"))
        self.assertTrue(dialog["choices"])
        self.bridge.answer_prompt(dialog["id"], " 23003 ")
        self.assertEqual(reply.wait(), "23003")

        skipped = PromptReply()
        dialog = self.ops(("prompt", "user_uid", skipped))[0]
        self.assertIsNone(dialog["choices"])
        self.bridge.answer_prompt(dialog["id"], None)
        self.assertIsNone(skipped.wait())

    def test_clipboard_copy_only_for_a_single_export(self):
        self.bridge._copy_after_capture = True
        finished = lambda count: ("finished", {"exports": [{"payload": "{}"}] * count, "achievement_path": None})

        self.assertIn({"op": "copy", "text": "{}"}, self.ops(finished(1)))
        self.assertFalse([op for op in self.ops(finished(2)) if op["op"] == "copy"])

    def test_closing_during_capture_asks_first(self):
        release = threading.Event()
        self.bridge._worker = threading.Thread(target=release.wait, daemon=True)
        self.bridge._worker.start()
        self.addCleanup(release.set)

        self.assertFalse(self.bridge._on_window_closing())
        dialogs = [op for op in self.bridge.poll() if op["op"] == "dialog"]
        self.assertEqual([dialog["kind"] for dialog in dialogs], ["close"])

        self.bridge.resolve_close("save")
        self.assertTrue(self.bridge._stop_event.is_set())
        self.assertFalse(self.bridge._on_window_closing())
        self.assertFalse([op for op in self.bridge.poll() if op["op"] == "dialog"])

    def test_closing_while_idle_is_allowed(self):
        self.assertTrue(self.bridge._on_window_closing())

    def test_tracker_buttons_open_only_configured_sites(self):
        keys = [site["key"] for site in self.bridge.bootstrap()["trackers"]]
        self.assertEqual(keys, list(trackers.SITES))

        with (
            patch("nte_history_exporter.gui.app.webbrowser.open") as opened,
            patch("nte_history_exporter.gui.app.exports_folder_is_open", return_value=True),
        ):
            self.bridge.open_tracker("chiz_pink")
            self.bridge.open_tracker("https://example.invalid/")

        opened.assert_called_once_with(trackers.SITES["chiz_pink"]["url"])

    def test_tracker_button_opens_the_exports_folder_only_if_needed(self):
        order = []
        with (
            patch("nte_history_exporter.gui.app.webbrowser.open", side_effect=lambda url: order.append("browser")),
            patch("nte_history_exporter.gui.app.exports_folder_is_open", return_value=False),
            patch("nte_history_exporter.gui.app.time.sleep"),
            patch.object(self.bridge, "open_exports", side_effect=lambda: order.append("folder")),
        ):
            self.bridge.open_tracker("chiz_pink")
        self.assertEqual(order, ["browser", "folder"])

        with (
            patch("nte_history_exporter.gui.app.webbrowser.open"),
            patch("nte_history_exporter.gui.app.exports_folder_is_open", return_value=True),
            patch.object(self.bridge, "open_exports") as folder,
        ):
            self.bridge.open_tracker("chiz_pink")
        folder.assert_not_called()

    def test_tracker_still_opens_if_the_folder_cannot(self):
        with (
            patch("nte_history_exporter.gui.app.webbrowser.open") as browser,
            patch("nte_history_exporter.gui.app.exports_folder_is_open", return_value=False),
            patch("nte_history_exporter.gui.app.time.sleep"),
            patch.object(self.bridge, "open_exports", side_effect=OSError("no file manager")),
        ):
            self.bridge.open_tracker("chiz_pink")
        browser.assert_called_once()

    def test_tracker_opens_an_uploaded_drop_without_the_folder(self):
        with (
            patch("nte_history_exporter.gui.app.webbrowser.open") as browser,
            patch("nte_history_exporter.gui.app.exports_folder_is_open") as folder_check,
        ):
            self.bridge.open_tracker("chiz_pink", "drop-id.secret-key")

        open_url = trackers.SITES["chiz_pink"]["drop"]["open_url"]
        browser.assert_called_once_with(f"{open_url}#drop-id.secret-key")
        folder_check.assert_not_called()
        logged = [op for op in self.bridge.poll() if op["op"] == "log"]
        self.assertEqual(logged[0]["segments"][0][1], "success")

    def test_failed_drop_reports_why(self):
        self.bridge.report_drop_failed("chiz_pink", "HTTP 413")
        logged = [op for op in self.bridge.poll() if op["op"] == "log"]
        self.assertIn("HTTP 413", logged[0]["segments"][0][0])

    def test_import_drop_holds_every_export_from_the_latest_capture(self):
        self.assertIsNone(self.bridge.import_drop("chiz_pink"))

        exports = [{"payload": '{\n  "banner": {"id": "a"}\n}'}, {"payload": '{"banner": {"id": "é"}}'}]
        self.ops(("finished", {"exports": exports, "achievement_path": None}))
        drop = self.bridge.import_drop("chiz_pink")

        self.assertEqual(drop["upload_url"], trackers.SITES["chiz_pink"]["drop"]["upload_url"])
        self.assertEqual(drop["plaintext"], '{"version":1,"exports":[{"banner":{"id":"a"}},{"banner":{"id":"é"}}]}')

    def test_mystery_box_exports_are_not_sent_to_chiz_pink(self):
        limited = {"payload": '{"banner": {"id": "Lottery_LimitedCharacter"}}'}
        mystery = {"payload": '{"banner": {"id": "Gashapon_MysteryBox"}}'}

        self.ops(("finished", {"exports": [mystery, limited], "achievement_path": None}))
        exports = json.loads(self.bridge.import_drop("chiz_pink")["plaintext"])["exports"]
        self.assertEqual([export["banner"]["id"] for export in exports], ["Lottery_LimitedCharacter"])

        self.ops(("finished", {"exports": [mystery], "achievement_path": None}))
        self.assertIsNone(self.bridge.import_drop("chiz_pink"))

    def test_disabled_tracker_shows_message_instead_of_opening(self):
        notice = "NTEWiz is down for now."
        with (
            patch.dict(trackers.SITES, ntewiz={**trackers.SITES["ntewiz"], "disabled": notice}),
            patch("nte_history_exporter.gui.app.webbrowser.open") as browser,
            patch.object(self.bridge, "open_exports") as folder,
        ):
            boot_trackers = {site["key"]: site for site in self.bridge.bootstrap()["trackers"]}
            self.bridge.open_tracker("ntewiz")

        self.assertEqual(boot_trackers["ntewiz"]["disabled"], notice)
        self.assertIsNone(boot_trackers["chiz_pink"]["disabled"])
        browser.assert_not_called()
        folder.assert_not_called()
        dialogs = [op for op in self.bridge.poll() if op["op"] == "dialog"]
        self.assertEqual(len(dialogs), 1)
        self.assertEqual(dialogs[0]["kind"], "alert")
        self.assertEqual(dialogs[0]["title"], "NTEWiz")
        self.assertEqual(dialogs[0]["message"], notice)

    def test_import_drop_is_only_for_sites_that_support_it(self):
        exports = [{"payload": '{"banner": {"id": "a"}}'}]
        self.ops(("finished", {"exports": exports, "achievement_path": None}))
        self.assertIsNone(self.bridge.import_drop("ntewiz"))
        self.assertIsNone(self.bridge.import_drop("https://example.invalid/"))

    def test_new_capture_clears_the_exports_to_send(self):
        self.ops(("finished", {"exports": [{"payload": "{}"}], "achievement_path": None}))
        with patch("nte_history_exporter.gui.app.run_live_capture", return_value={"exports": [], "achievement_path": None}):
            self.bridge.start_capture({})
            self.assertIsNone(self.bridge.import_drop("chiz_pink"))
            self.bridge._worker.join(5)

    def test_scan_choice_reaches_the_runner(self):
        for settings, scans, writes in (
            ({}, ("pulls", "achievements"), False),
            ({"scans": ["inventory", "pulls", "nonsense"]}, ("pulls", "inventory"), False),
            ({"scans": ["inventory"]}, ("inventory",), False),
            ({"scans": ["inventory", "achievements"]}, ("achievements", "inventory"), False),
            ({"scans": ["achievements"]}, ("achievements",), False),
        ):
            with (
                self.subTest(settings=settings),
                patch(
                    "nte_history_exporter.gui.app.run_live_capture",
                    return_value={"exports": [], "achievement_path": None},
                ) as run,
            ):
                self.bridge.start_capture(settings)
                self.bridge._worker.join(5)
                self.assertEqual(run.call_args.kwargs["scans"], scans)
                self.assertEqual(run.call_args.kwargs["write_files"], writes)

    def test_capture_needs_a_scan(self):
        self.bridge.start_capture({"scans": []})
        self.assertIsNone(self.bridge._worker)
        self.assertEqual(self.bridge.poll(), [])

    def finish_with_inventory(self, tmp, exports=(), achievements=False):
        inventory = {
            "format": "nte-inventory-export",
            "scan": {"items": 1, "equipment": 1, "warnings": [{"code": "INVENTORY_INCOMPLETE"}]},
            "user_uid": "123",
            "characters": [{"id": "1036"}],
            "arcs": [{"id": "fork_Time"}],
            "equipment": [{"id": "cell"}],
            "items": [{"id": "gold", "quantity": 5}],
        }
        result = {
            "exports": list(exports),
            "inventory_path": Path(tmp) / "inventory.json",
            "inventory_payload": json.dumps(inventory),
            "written": False,
        }
        if achievements:
            result["achievement_path"] = Path(tmp) / "achievements.json"
            result["achievement_payload"] = '{"format": "nte-achievement-export"}'
        return inventory, self.ops(("finished", result))

    def test_inventory_only_capture_can_be_sent_to_chiz_pink(self):
        with TemporaryDirectory() as tmp:
            inventory, ops = self.finish_with_inventory(tmp, achievements=True)
            (dialog,) = [op for op in ops if op["op"] == "dialog"]
            primary = [button["value"] for button in dialog["buttons"] if button.get("primary")]
            self.assertEqual((dialog["kind"], primary), ("export_choice", ["tracker:chiz_pink"]))

            drop = json.loads(self.bridge.import_drop("chiz_pink")["plaintext"])
            sent = {
                key: value
                for key, value in inventory.items()
                if key not in ("characters", "arcs", "equipment")
            }
            achievements = {"format": "nte-achievement-export"}
            self.assertEqual(drop, {"version": 1, "exports": [sent, achievements]})

            with patch("nte_history_exporter.gui.app.webbrowser.open"):
                self.bridge.open_tracker("chiz_pink", "drop-id.secret")
            saved = json.loads((Path(tmp) / "inventory.json").read_text(encoding="utf-8"))
            self.assertEqual(saved, inventory)
            self.assertTrue((Path(tmp) / "achievements.json").exists())

    def test_achievements_only_capture_can_be_sent_to_chiz_pink(self):
        document = {"format": "nte-achievement-export", "categories": {"battle": [{"id": "é"}]}}
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "achievements.json"
            ops = self.ops(
                (
                    "finished",
                    {
                        "exports": [],
                        "achievement_path": path,
                        "achievement_payload": json.dumps(document),
                        "written": False,
                    },
                )
            )
            (dialog,) = [op for op in ops if op["op"] == "dialog"]
            primary = [button["value"] for button in dialog["buttons"] if button.get("primary")]
            self.assertEqual(primary, ["tracker:chiz_pink"])
            drop = json.loads(self.bridge.import_drop("chiz_pink")["plaintext"])
            self.assertEqual(drop, {"version": 1, "exports": [document]})

            with patch("nte_history_exporter.gui.app.webbrowser.open"):
                self.bridge.open_tracker("chiz_pink", "drop-id.secret")
            self.assertEqual(json.loads(path.read_text(encoding="utf-8")), document)

    def test_inventory_follows_the_pulls_in_a_drop(self):
        mystery = {"payload": '{"banner": {"id": "Gashapon_MysteryBox"}}'}
        limited = {"payload": '{"banner": {"id": "Lottery_LimitedCharacter"}}'}
        with TemporaryDirectory() as tmp:
            self.finish_with_inventory(tmp, exports=[mystery, limited])
            exports = json.loads(self.bridge.import_drop("chiz_pink")["plaintext"])["exports"]
        self.assertEqual(
            [export.get("format") or export["banner"]["id"] for export in exports],
            ["Lottery_LimitedCharacter", "nte-inventory-export"],
        )

    def test_account_data_is_only_sent_to_sites_that_take_it(self):
        site = trackers.SITES["chiz_pink"]
        for taken, formats in (
            ((), None),
            (("inventory",), ["nte-inventory-export"]),
            (("achievements",), ["nte-achievement-export"]),
        ):
            drop = {key: site["drop"][key] for key in ("upload_url", "open_url", *taken)}
            with (
                self.subTest(taken=taken),
                TemporaryDirectory() as tmp,
                patch.dict(trackers.SITES, chiz_pink={**site, "drop": drop}),
            ):
                self.finish_with_inventory(tmp, achievements=True)
                sent = self.bridge.import_drop("chiz_pink")
                if formats is None:
                    self.assertIsNone(sent)
                else:
                    exports = json.loads(sent["plaintext"])["exports"]
                    self.assertEqual([export["format"] for export in exports], formats)

    def test_a_new_capture_forgets_the_last_account_data(self):
        with (
            TemporaryDirectory() as tmp,
            patch(
                "nte_history_exporter.gui.app.run_live_capture",
                return_value={"exports": [], "achievement_path": None},
            ),
        ):
            self.finish_with_inventory(tmp, achievements=True)
            self.bridge.start_capture({"scans": ["pulls"]})
            self.bridge._worker.join(5)
            self.assertIsNone(self.bridge.import_drop("chiz_pink"))

    def test_saved_inventory_needs_no_export_choice(self):
        ops = self.ops(
            ("inventory", 20, 286, 717, 291),
            (
                "finished",
                {
                    "exports": [],
                    "inventory_path": Path("inventory.json"),
                    "inventory_payload": "{}",
                    "written": True,
                },
            ),
        )
        rows = {op["label"]: op["status"] for op in ops if op["op"] == "row"}
        self.assertEqual(
            rows, {"Inventory": "1314 entries"}
        )
        self.assertFalse([op for op in ops if op["op"] == "dialog"])
        self.assertIn({"op": "status", "text": theme.TEXT["status_done"].format(count=1)}, ops)

    def test_exports_folder_match_ignores_case_and_trailing_slash(self):
        from nte_history_exporter.gui import app

        with TemporaryDirectory() as tmp:
            exports = Path(tmp).resolve() / "exports"
            with patch.object(app, "EXPORT_DIR", exports):
                with patch.object(app, "open_explorer_folders", return_value=[str(exports).upper() + os.sep]):
                    self.assertEqual(app.exports_folder_is_open(), os.name == "nt")
                with patch.object(app, "open_explorer_folders", return_value=[str(exports) + "-old"]):
                    self.assertFalse(app.exports_folder_is_open())

    def test_failed_capture_shows_the_message(self):
        ops = self.ops(("failed", "Npcap not found.", "hint"))

        self.assertEqual(ops[0], {"op": "state", "state": "idle"})
        self.assertIn({"op": "status", "text": theme.TEXT["status_failed"]}, ops)
        self.assertEqual(ops[-1]["message"], "Npcap not found.")

    def test_finished_capture_emits_pulls_for_captured_banners(self):
        doc = {
            "banner": {"id": "Lottery_LimitedCharacter", "name": "Limited Character Board", "system": "Monopoly"},
            "records": [{"uid": "u1", "reward_name": "Ellie", "reward_rank": "S", "result_type": "dice", "roll_result": 6}],
        }
        ops = self.ops(
            (
                "finished",
                {
                    "exports": [{"export": doc, "payload": json.dumps(doc)}],
                    "achievement_path": None,
                },
            )
        )
        pulls_ops = [op for op in ops if op["op"] == "pulls"]
        self.assertEqual(len(pulls_ops), 1)
        self.assertEqual(pulls_ops[0]["banners"][0]["id"], "Lottery_LimitedCharacter")
        self.assertEqual(pulls_ops[0]["banners"][0]["records"][0]["reward_name"], "Ellie")

    def test_load_preview_exports_picks_newest_file_per_banner(self):
        from nte_history_exporter.gui.app import _load_preview_exports

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            older = root / "old_Limited.json"
            newer = root / "new_Limited.json"
            arc = root / "Arc.json"
            older.write_text(
                json.dumps({"format": "nte-history-export", "banner": {"id": "Lottery_LimitedCharacter"}, "records": [{"uid": "old"}]}),
                encoding="utf-8",
            )
            newer.write_text(
                json.dumps({"format": "nte-history-export", "banner": {"id": "Lottery_LimitedCharacter"}, "records": [{"uid": "new"}]}),
                encoding="utf-8",
            )
            arc.write_text(
                json.dumps({"format": "nte-history-export", "banner": {"id": "Arc_MiracleBox"}, "records": [{"uid": "a1"}]}),
                encoding="utf-8",
            )
            os.utime(older, (1000, 1000))
            os.utime(newer, (2000, 2000))

            loaded = {item["export"]["banner"]["id"]: item["export"]["records"] for item in _load_preview_exports(root)}
            self.assertEqual(loaded["Lottery_LimitedCharacter"], [{"uid": "new"}])
            self.assertEqual(loaded["Arc_MiracleBox"], [{"uid": "a1"}])

    def test_deferred_export_prompts_and_skips_disk_for_chiz_pink_drop(self):
        with TemporaryDirectory() as tmp:
            json_path = Path(tmp) / "limited.json"
            doc = {
                "banner": {"id": "Lottery_LimitedCharacter", "name": "Limited Character Board", "system": "Monopoly"},
                "records": [{"uid": "u1"}],
            }
            payload = json.dumps(doc)
            ops = self.ops(
                (
                    "finished",
                    {
                        "exports": [{"export": doc, "payload": payload, "json_path": json_path, "written": False}],
                        "achievement_path": None,
                        "achievement_payload": None,
                        "written": False,
                    },
                )
            )
            dialogs = [op for op in ops if op["op"] == "dialog" and op["kind"] == "export_choice"]
            self.assertEqual(len(dialogs), 1)
            self.assertFalse(json_path.exists())

            with patch("nte_history_exporter.gui.app.webbrowser.open") as browser:
                self.bridge.open_tracker("chiz_pink", "drop-id.secret")
            browser.assert_called_once()
            self.assertFalse(json_path.exists())

            saved = self.bridge.save_exports()
            self.assertEqual(saved, 1)
            self.assertTrue(json_path.exists())
            self.assertEqual(json_path.read_text(encoding="utf-8"), payload)

    def test_direct_import_still_saves_account_files(self):
        with TemporaryDirectory() as tmp:
            pulls, achievements = Path(tmp) / "limited.json", Path(tmp) / "achievements.json"
            doc = {"banner": {"id": "Lottery_LimitedCharacter", "name": "Limited"}, "records": []}
            self.ops(
                (
                    "finished",
                    {
                        "exports": [{"export": doc, "payload": json.dumps(doc), "json_path": pulls}],
                        "achievement_path": achievements,
                        "achievement_payload": "{}",
                        "written": False,
                    },
                )
            )
            with patch("nte_history_exporter.gui.app.webbrowser.open"):
                self.bridge.open_tracker("chiz_pink", "drop-id.secret")
            self.assertTrue(achievements.exists())
            self.assertFalse(pulls.exists())
            self.assertEqual(self.bridge.save_exports(), 2)

    def test_direct_import_saves_pulls_the_site_does_not_take(self):
        with TemporaryDirectory() as tmp:
            names = {"Lottery_LimitedCharacter": "limited.json", "Gashapon_MysteryBox": "mystery.json"}
            exports = [
                {"payload": json.dumps({"banner": {"id": banner}, "records": []}), "json_path": Path(tmp) / name}
                for banner, name in names.items()
            ]
            self.ops(("finished", {"exports": exports, "written": False}))
            with patch("nte_history_exporter.gui.app.webbrowser.open"):
                self.bridge.open_tracker("chiz_pink", "drop-id.secret")
                self.bridge.open_tracker("chiz_pink", "drop-id.secret")
            self.assertEqual([path.name for path in Path(tmp).iterdir()], ["mystery.json"])
            written = [op for op in self.bridge.poll() if op["op"] == "log" and "mystery.json" in str(op)]
            self.assertEqual(len(written), 1)

            self.assertEqual(self.bridge.save_exports(), 2)
            self.assertEqual(len(list(Path(tmp).iterdir())), 2)

    def test_non_drop_tracker_writes_pending_exports_before_opening(self):
        with TemporaryDirectory() as tmp:
            json_path = Path(tmp) / "limited.json"
            doc = {"banner": {"id": "Lottery_LimitedCharacter", "name": "Limited Character Board"}, "records": []}
            payload = json.dumps(doc)
            ops = self.ops(
                (
                    "finished",
                    {
                        "exports": [{"export": doc, "payload": payload, "json_path": json_path, "written": False}],
                        "achievement_path": None,
                        "achievement_payload": None,
                        "written": False,
                    },
                )
            )
            self.assertFalse(json_path.exists())
            (dialog,) = [op for op in ops if op["op"] == "dialog"]
            (button,) = [b for b in dialog["buttons"] if b["value"] == "tracker:ntewiz"]
            self.assertFalse(button.get("disabled"))
            with (
                patch("nte_history_exporter.gui.app.webbrowser.open") as browser,
                patch("nte_history_exporter.gui.app.exports_folder_is_open", return_value=True),
            ):
                self.bridge.open_tracker("ntewiz", None)
            browser.assert_called_once_with(trackers.SITES["ntewiz"]["url"])
            self.assertTrue(json_path.exists())


if __name__ == "__main__":
    unittest.main()
