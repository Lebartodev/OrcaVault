"""Один установочный .py, два экземпляра Pages и локальный Moonraker без внешнего исполнителя."""

import sys
import time
import tomllib
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import current_thread, main_thread
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from assets import VERSION
from files import profile_path, read, write
from package import build, bundle
from store import Store

from .fixtures import SYSTEM, fixture, prepare
from .simulator import initialize, stand
from .test_engine import ALL, D, P


def presets(data, kind, account="default"):
    collection = SimpleNamespace(edited_preset=lambda: SimpleNamespace(is_dirty=False))
    entries = {SYSTEM[kind]: SimpleNamespace(is_system=True, config_value=lambda _: None)}
    for path in (data / "user" / account / kind).rglob("*.json"):
        entries[path.stem] = SimpleNamespace(
            name=path.stem,
            file=str(path),
            is_system=False,
            is_user=lambda: True,
            is_from_bundle=lambda: False,
            config_value=read(path).get,
            config_keys=read(path).keys,
        )
    collection.find_preset = entries.get
    collection.preset_names = entries.keys
    return collection


class Pages:
    def __init__(self, data, source, *, account="default", storage="orcavault"):
        self.storage = data / "orca_plugins/plugin_data" / storage
        self.storage.mkdir(parents=True, exist_ok=True)
        machine = presets(data, "machine", account)
        self.active = machine.find_preset("OV Machine" if data.name == "A" else "OV Link")
        self.bundle = SimpleNamespace(
            printers=machine,
            prints=presets(data, "process", account),
            filaments=presets(data, "filament", account),
            current_printer_preset=lambda: self.active,
        )
        self.exiting = False
        self.dirty = False
        self.replies, self.rights, registry = [], [], []
        self.notices = []
        self.ui = SimpleNamespace(
            NotificationLevel=SimpleNamespace(RegularNotificationLevel="regular"),
            push_notification=lambda level, text: self.notices.append((current_thread(), level, text)),
        )
        self.saved = SimpleNamespace(name="PresetSaved")
        fake = SimpleNamespace(
            base=object,
            pages=SimpleNamespace(PagesPluginCapabilityBase=object),
            plugin=lambda cls: cls,
            register_capability=registry.append,
            request_permissions=lambda **kw: self.rights.append(kw),
            LifecycleEvent=SimpleNamespace(PresetSaved=self.saved, PresetSelected=SimpleNamespace()),
            host=SimpleNamespace(
                ui=self.ui,
                plugin=SimpleNamespace(storage=self.plugin_storage),
                preset_bundle=self.preset_bundle,
                plater=lambda: SimpleNamespace(is_presets_dirty=lambda: self.dirty),
                app_info=lambda: {"language": "en"},
            ),
        )
        scope = {}
        with patch.dict(sys.modules, orca=fake):
            exec(source, scope)
        scope["Package"]().register_capabilities()
        self.page = registry[0]()
        self.page.post_message = self.replies.append
        self.page.on_load()

    def plugin_storage(self):
        if self.storage is None:
            raise RuntimeError("Cloud plugin storage is unavailable without a logged-in user")
        return str(self.storage)

    def preset_bundle(self):
        if self.exiting:
            raise RuntimeError("OrcaSlicer application is not initialized")
        return self.bundle

    def call(self, action, **args):
        prev = self.replies[-1] if self.replies else {}
        request = dict(
            action=action, stamp=prev.get("stamp"), generation=prev.get("generation"), confirmed=True
        )
        count = len(self.replies)
        if action != "hello":
            request.update(requestId=count + 1)
        self.page.on_message({**request, **args})
        end = time.monotonic() + 5
        while len(self.replies) == count and time.monotonic() < end:
            time.sleep(0.005)
            self.page.on_message(dict(action="poll"))
        if len(self.replies) == count:
            raise AssertionError("Нет ответа Pages")
        msg = self.replies[-1]
        if msg.get("requestId") != request.get("requestId"):
            raise AssertionError("Устаревший ответ Pages")
        return msg

    def close(self, exiting=True):
        self.exiting = exiting
        self.page.on_unload()
        worker = self.page.worker and self.page.worker.thread
        if worker:
            worker.join(timeout=3)
            if worker.is_alive():
                raise AssertionError("Поток не остановлен")


class PackageCase(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.code = bundle()
        cls.source = compile(cls.code, "orcavault.py", "exec")

    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory())).resolve() / "Тест Orca"
        self.home.mkdir()
        self.vault = uuid4().hex
        initialize(self.home, self.vault)
        _, self.server = self.enterContext(stand(self.home, self.vault, namespace="orcavault"))
        for name in "AB":
            prepare(self.home / name, self.vault, self.server.server_port)

    def open(self, name, **options):
        app = Pages(self.home / name, self.source, **options)
        self.addCleanup(app.close)
        return app

    def enroll(self, name, **options):
        app = self.open(name, **options)
        hello = app.call("hello")
        self.assertNotIn("disabled", hello)
        self.assertTrue(hello["native"])
        self.assertFalse(app.call("status")["bound"])
        self.assertTrue(app.call("connect", mode="orca")["online"])
        result = app.call("enable", keys=ALL)
        self.assertNotIn("error", result)
        return app


class NativePackage(PackageCase):
    def test_sync_and_edit_filament_inheriting_from_a_linked_regular_profile(self):
        key = "filament/OV ASA"
        parent = "filament/OV ABS"
        write(profile_path(self.home / "A", parent, False), fixture("filament", "OV ABS", inherits=""))
        child = fixture("filament", "OV ASA", inherits="OV ABS", filament_type=["ASA"])
        write(profile_path(self.home / "A", key, False), child)
        a = self.enroll("A")
        selected = a.call("selection", keys=[key], detach={})
        self.assertNotIn("error", selected)
        rows = {r["key"]: r for r in selected["rows"]}
        self.assertTrue(rows[parent]["locked"])
        self.assertEqual(rows[parent]["version"], 1)
        self.assertEqual(rows[key]["remote"], child)
        self.assertEqual(rows[key]["state"], "same")

        b = self.open("B")
        b.call("connect", mode="orca")
        self.assertEqual(b.call("selection", keys=[key], detach={})["pending"], 2)
        self.assertTrue(b.call("manual")["exitChecked"])
        b.close()
        for k in (parent, key):
            self.assertEqual(read(profile_path(self.home / "B", k, False)), rows[k]["local"])
            self.assertFalse(profile_path(self.home / "B", k, True).exists())

        b = self.open("B")
        self.assertEqual(b.call("status")["pending"], 0)
        preset = b.bundle.filaments.find_preset("OV ASA")
        updated = dict(child, nozzle_temperature=["265"])
        write(Path(preset.file), updated)
        preset.config_keys, preset.config_value = updated.keys, updated.get
        b.page.on_lifecycle_event(b.saved, SimpleNamespace(name="OV ASA", msg="overwrite"))
        self.assertFalse(b.call("manual")["errors"])
        received = a.call("manual")
        self.assertEqual(received["pending"], 1)
        a.close()
        self.assertEqual(read(profile_path(self.home / "A", key, False)), updated)

    def test_pages_shows_only_usable_local_profiles_and_preserves_remote_copies(self):
        a = self.open("A")
        a.bundle.prints.find_preset("OV Child").is_compatible = False
        a.bundle.filaments.find_preset("OV ABS").is_compatible = True
        a.bundle.prints.find_preset("OV Spare").is_visible = False
        path = self.home / "A/user/default/process/wrong.json"
        original = read(path.with_name("OV Spare.json"))
        write(path, dict(original, name="Фигурки", print_settings_id="Фигурки", inherits="Missing base"))
        write(
            path.with_name("Not loaded.json"),
            dict(original, name="Not loaded", print_settings_id="Not loaded"),
        )
        path.with_name("Corrupt.json").write_text("{", encoding="utf-8")
        before = path.read_bytes()
        state = a.call("connect", mode="orca")
        rows = {r["key"]: r for r in state["rows"]}
        self.assertEqual(set(rows), {"machine/OV Machine", P, D, "filament/OV ABS"})
        self.assertEqual(rows["process/OV Child"].get("availability"), "incompatible")
        self.assertEqual(rows["filament/OV ABS"]["availability"], "compatible")
        self.assertFalse(state["errors"])
        self.assertFalse(any("process/" in event[2] for event in state["log"]))
        self.assertEqual(path.read_bytes(), before)
        self.assertIn("process/wrong", a.page.worker.service.router.active.errors)
        a.bundle.prints.find_preset("OV Child").is_compatible = True
        a.bundle.prints.find_preset("OV Spare").is_visible = True
        child = next(r for r in a.call("status")["rows"] if r["key"] == P)
        self.assertEqual(child["availability"], "compatible")
        self.assertTrue(a.call("selection", keys=[P], detach={})["online"])
        b = self.open("B")
        copies = {r["key"]: r for r in b.call("connect", mode="orca")["rows"]}
        self.assertEqual(copies[P]["state"], "remote")
        self.assertEqual(b.call("selection", keys=[P], detach={})["pending"], 2)

    def test_other_printer_shows_shared_and_exclusive_profiles_without_switching(self):
        root = self.home / "A/user/default"
        alt = "OV Alt"
        write(root / "machine/OV Alt.json", fixture("machine", alt, inherits="OV Machine"))
        for kind, name in (("process", "Soft"), ("filament", "TPU")):
            write(root / kind / f"{name}.json", fixture(kind, name, compatible_printers=[alt]))
        write(root / "process/Other.json", fixture("process", "Other", compatible_printers=["Unrelated"]))
        app = self.open("A")
        for name in ("OV Child", "OV Parent", "OV Spare"):
            app.bundle.prints.find_preset(name).is_compatible = True
        app.bundle.prints.find_preset("Soft").is_compatible = False
        app.bundle.filaments.find_preset("TPU").is_compatible = False
        # Host возвращает и унаследованные значения в сериализованном виде.
        app.bundle.prints.find_preset("OV Child").config_value = {
            "compatible_printers": '"OV Machine";"Third; printer"',
        }.get
        app.bundle.filaments.find_preset("OV ABS").config_value = {
            "compatible_printers": '"OV Machine"',
            "compatible_prints": "Soft",
        }.get
        app.bundle.prints.find_preset("OV Spare").config_value = {
            "compatible_printers_condition": "nozzle_diameter[0] == 0.4"
        }.get
        app.bundle.prints.find_preset("OV Parent").is_visible = False
        state = app.call("status")
        self.assertFalse(state["bound"])
        expected = {
            "process/OV Child": "compatible",
            "process/OV Spare": "checkInOrca",
            "process/Soft": "compatible",
            "filament/TPU": "compatible",
            "filament/OV ABS": "dependsOnPrint",
        }
        self.assertEqual(state["previews"], {"machine/OV Alt": expected})
        self.assertFalse(self.server.posts)
        connected = app.call("connect", mode="orca")
        self.assertEqual(connected["previews"], state["previews"])
        rows = {r["key"]: r for r in connected["rows"]}
        self.assertEqual(rows["process/Soft"]["availability"], "incompatible")
        self.assertEqual(app.active.name, "OV Machine")
        before = list(self.server.posts)
        app.active = app.bundle.printers.find_preset(alt)
        switched = app.call("status")
        self.assertFalse(switched["bound"])
        self.assertEqual(switched["active"], alt)
        self.assertEqual(set(switched["previews"]), {"machine/OV Machine"})
        self.assertNotIn("filament/TPU", switched["previews"]["machine/OV Machine"])
        self.assertFalse(any(row.get("remote") for row in switched["rows"]))
        self.assertEqual(self.server.posts, before)

    def test_hidden_base_is_reviewable_only_as_a_dependency(self):
        a = self.open("A")
        a.bundle.prints.find_preset("OV Parent").is_visible = False
        state = a.call("connect", mode="orca")
        self.assertNotIn(D, {row["key"] for row in state["rows"]})
        self.assertEqual(state.get("dependencies", {}).get(D, {}).get("key"), D)
        result = a.call("selection", keys=[P], detach={})
        self.assertTrue(result["online"])
        self.assertEqual(len(result["versions"]), 2)
        self.assertNotIn(D, {row["key"] for row in result["rows"]})

    def test_broken_linked_file_is_not_listed_or_treated_as_deleted(self):
        a = self.enroll("A")
        path = profile_path(self.home / "A", P, False)
        original = path.read_bytes()
        posts = list(self.server.posts)
        path.write_text("{", encoding="utf-8")
        result = a.call("manual")
        self.assertNotIn(P, {row["key"] for row in result["rows"]})
        self.assertIn(P, result["errors"])
        self.assertFalse(result["trash"])
        path.write_bytes(original)
        result = a.call("manual")
        self.assertTrue(next(row["pid"] for row in result["rows"] if row["key"] == P))
        self.assertEqual(self.server.posts, posts)

    def test_confirm_cleanup_once_for_both_pcs(self):
        a = self.enroll("A")
        state = a.call("status")
        self.assertFalse(state["compact"])
        self.assertEqual(state["limit"], 25)
        before = self.server.posts.copy()
        a.call("limit", limit=10, cleanup=True, confirmed=False)
        self.assertEqual(self.server.posts, before)
        a.call("status")
        result = a.call("limit", limit=10, cleanup=True)
        self.assertTrue(result["compact"])
        self.assertEqual(result["limit"], 10)
        b = self.open("B")
        remote = b.call("connect", mode="orca")
        self.assertTrue(remote["compact"])
        self.assertEqual(remote["limit"], 10)
        self.assertEqual(remote["versions"], result["versions"])
        self.assertEqual(self.server.posts.count("limit"), 1)

    def test_artifact(self):
        head = self.code.split("# ///\n", 1)[0].splitlines()[1:]
        meta = tomllib.loads("\n".join(line.removeprefix("# ") for line in head))
        self.assertEqual(meta["tool"]["orcaslicer"]["plugin"]["version"], VERSION)
        self.assertEqual(meta["dependencies"], [])
        self.assertNotIn(str(Path.cwd()), self.code)
        for name in SYSTEM.values():
            self.assertNotIn(name, self.code)
        self.assertEqual(bundle(), self.code)
        app = self.open("A")
        self.assertEqual(app.rights, [{"threading": True}])
        self.assertIn("OrcaVault", app.page.get_ui())
        self.assertNotIn("__PAGE__", app.page.get_ui())
        self.assertEqual(app.call("hello")["detected"], f"http://127.0.0.1:{self.server.server_port}")
        self.assertFalse(self.server.posts)

    def test_build_for_plugin_hub_matches_local_package(self):
        with patch("package.ROOT", self.home), patch("package.bundle", return_value=self.code):
            build()
        dist = self.home / "dist"
        local = (dist / "orcavault.py").read_bytes()
        self.assertEqual(local, self.code.encode("utf-8"))
        self.assertEqual((dist / "cloud" / VERSION / "orcavault_win_x86_64.py").read_bytes(), local)

    def test_cloud_install_reads_only_signed_in_profiles_and_resumes_queue(self):
        account = str(uuid4())
        data = self.home / "A"
        root = data / ".orcavault"
        profiles = data / "user/default"
        profiles.rename(profiles.parent / account)
        profiles.mkdir()
        opts = dict(account=account, storage=f"_subscribed/{account}/plugin-1")
        self.check_update(**opts)
        self.assertEqual(read(root / "installation.json")["account"], account)
        self.assertTrue(profile_path(root, P, False).is_relative_to(data / "user" / account))
        self.assertFalse(list(profiles.iterdir()))

    def test_cloud_rejects_another_accounts_presets_before_initialization(self):
        app = self.open("A", storage="_subscribed/12345/plugin-1")
        self.assertIn("disabled", app.call("hello"))
        self.assertIn("error", app.call("connect", mode="orca"))
        self.assertFalse((self.home / "A/.orcavault/installation.json").exists())
        self.assertFalse(self.server.posts)

    def test_cloud_account_switch_blocks_existing_session(self):
        folder = self.home / "A/user/default"
        folder.rename(folder.with_name("12345"))
        app = self.open("A", account="12345", storage="_subscribed/12345/plugin-1")
        self.assertNotIn("disabled", app.call("hello"))
        self.assertTrue(app.call("connect", mode="orca")["online"])
        app.page.on_message(dict(action="status", requestId=77))
        app.storage = app.storage.parents[1] / "54321/plugin-1"
        app.storage.mkdir(parents=True)
        end = time.monotonic() + 3
        while app.replies[-1].get("requestId") != 77 and time.monotonic() < end:
            app.page.on_message(dict(action="poll"))
            time.sleep(0.005)
        self.assertEqual(app.replies[-1], {"requestId": 77, "error": "cloudAccount"})
        self.assertEqual(app.call("status")["error"], "cloudAccount")
        self.assertEqual(app.call("hello")["disabled"], "cloudAccount")
        self.assertEqual(read(self.home / "A/.orcavault/installation.json")["account"], "12345")

    def test_cloud_logout_hides_results_until_original_account_returns(self):
        folder = self.home / "A/user/default"
        folder.rename(folder.with_name("12345"))
        app = self.open("A", account="12345", storage="_subscribed/12345/plugin-1")
        self.assertTrue(app.call("connect", mode="orca")["online"])
        original, app.storage = app.storage, None
        app.page.on_message({"action": "observe"})
        self.assertEqual(app.replies[-1], {"error": "cloudAccount"})
        self.assertEqual(app.call("hello")["disabled"], "cloudAccount")
        app.storage = original
        self.assertNotIn("disabled", app.call("hello"))
        self.assertTrue(app.call("status")["online"])

    def test_restart_notification_once_on_main_thread_and_only_for_downloads(self):
        a = self.enroll("A")
        self.assertEqual(a.notices, [])
        b = self.open("B")
        b.call("hello")
        b.call("prefs", lang="ru", theme="dark")
        b.call("connect", mode="orca")
        self.assertEqual(b.notices, [])
        state = b.call("enable", keys=ALL)
        self.assertEqual(state["pending"], 4)
        self.assertEqual(len(b.notices), 1)
        thread, level, text = b.notices[0]
        self.assertIs(thread, main_thread())
        self.assertEqual(level, "regular")
        self.assertEqual(
            text, "OrcaVault · Получены изменения профилей. Чтобы применить их, перезапустите OrcaSlicer."
        )
        b.page.on_message({"action": "observe"})
        b.call("manual")
        b.call("status")
        self.assertEqual(len(b.notices), 1)
        b.close()
        reopened = self.open("B")
        self.assertEqual(reopened.call("status")["pending"], 0)
        self.assertFalse(reopened.notices)

    def test_background_notice_without_visiting_the_tab_and_without_ui_api(self):
        a = self.enroll("A")
        self.enroll("B").close()
        b = self.open("B")
        b.call("status")
        path = profile_path(self.home / "A", P, False)
        write(path, dict(read(path), layer_height="0.19"))
        self.assertTrue(a.call("manual")["online"])
        worker = b.page.worker
        with worker.gate:
            worker.service.router.active.s["retry"] = 1
        end = time.monotonic() + 4
        while not b.notices and time.monotonic() < end:
            b.page.on_message({"action": "observe"})
            time.sleep(0.03)
        self.assertEqual(len(b.notices), 1)
        self.assertEqual(
            b.notices[0][2], "OrcaVault · Profile changes received. Restart OrcaSlicer to apply them."
        )
        b.close(exiting=False)
        reopened = self.open("B")
        del reopened.ui.push_notification
        self.assertEqual(reopened.call("status")["pending"], 1)
        self.assertTrue(reopened.call("manual")["online"])
        reopened.close()
        self.assertEqual(read(profile_path(self.home / "B", P, False))["layer_height"], "0.19")

    def test_roundtrip_exit_reconnect_and_background_save(self):
        a = self.enroll("A")
        b = self.enroll("B")
        child = profile_path(self.home / "B", P, False)
        self.assertFalse(child.exists())
        b.close(exiting=False)
        self.assertFalse(child.exists(), "Отключение не должно применять изменения")
        b = self.open("B")
        self.assertEqual(b.call("status")["pending"], 4)
        b.close()
        self.assertEqual(read(child)["layer_height"], "0.16")
        b = self.open("B")
        self.assertEqual(b.call("status")["pending"], 0)
        write(child, dict(read(child), layer_height="0.18"))
        b.page.on_lifecycle_event(b.saved, SimpleNamespace(name="OV Child", msg="overwrite"))
        self.assertTrue(b.call("status")["online"])
        self.assertEqual(a.call("manual")["pending"], 1)
        a.close()
        self.assertEqual(read(profile_path(self.home / "A", P, False))["layer_height"], "0.18")
        state = self.open("A").call("status")
        self.assertTrue(state["online"])
        self.assertFalse(state["pending"] or state["queued"] or state["errors"])
        self.assertEqual({row["key"] for row in state["rows"] if row["pid"]}, {*ALL, D})
        self.assertEqual(len([k for k in self.server.posts if not k.startswith("device_")]), 5)

    def test_two_devices_review_offline_edits_after_restart(self):
        def save_offline(app, folder, **changes):
            path = profile_path(self.home / folder, P, False)
            saved = dict(read(path), **changes)
            write(path, saved)
            preset = app.bundle.prints.find_preset("OV Child")
            preset.config_value, preset.config_keys = saved.get, saved.keys
            app.page.on_lifecycle_event(app.saved, SimpleNamespace(name="OV Child", msg="overwrite"))
            self.assertEqual(app.call("status")["queued"], 1)

        a = self.enroll("A")
        self.enroll("B").close()
        b = self.open("B")
        self.assertTrue(b.call("status")["online"])
        self.server.offline = True
        save_offline(a, "A", layer_height="0.12", wall_loops="4")
        save_offline(b, "B", layer_height="0.14", sparse_infill_density="22%")
        b.close()
        b = self.open("B")
        self.assertEqual(b.call("status")["queued"], 1)

        self.server.offline = False
        self.assertFalse(a.call("manual")["queued"])
        state = b.call("manual")
        self.assertEqual(state["queued"], 1)
        ((pid, review),) = state["conflicts"].items()
        self.assertEqual(set(review["fields"]), {"layer_height"})
        self.assertEqual(review["result"]["wall_loops"], "4")
        self.assertEqual(review["result"]["sparse_infill_density"], "22%")
        self.assertEqual(review["ours"]["layer_height"], "0.14")
        self.assertEqual(review["theirs"]["layer_height"], "0.12")
        result = b.call("resolve", pid=pid, refs=review["refs"], choices={"layer_height": "left"})
        self.assertFalse(result["conflicts"] or result["queued"] or result["errors"])
        self.assertEqual(a.call("manual")["pending"], 1)
        a.close()
        b.close()
        for folder in ("A", "B"):
            applied = read(profile_path(self.home / folder, P, False))
            self.assertEqual(applied["layer_height"], "0.14")
            self.assertEqual(applied["wall_loops"], "4")
            self.assertEqual(applied["sparse_infill_density"], "22%")

    def test_update_preserves_offline_save_and_publishes_it_once(self):
        self.check_update()

    def check_update(self, previous=None, **options):
        root = self.home / "A/.orcavault"
        # Для отдельной приёмки можно передать исходный файл предыдущего релиза.
        if previous is None:
            previous = self.code.replace(VERSION, "0.9.9")
        head = previous.split("# ///\n", 1)[0].splitlines()[1:]
        meta = tomllib.loads("\n".join(line.removeprefix("# ") for line in head))
        previous_version = meta["tool"]["orcaslicer"]["plugin"]["version"]
        self.assertNotEqual(previous_version, VERSION)
        with patch.object(self, "source", previous):
            old = self.enroll("A", **options)
        before = old.call("prefs", lang="ru", theme="dark")
        self.server.offline = True
        child = profile_path(root, P, False)
        write(child, dict(read(child), layer_height="0.19"))
        self.assertEqual(old.call("manual")["queued"], 1)
        old.close(exiting=False)
        self.assertEqual(read(root / "installation.json")["version"], previous_version)
        queue = Store(root, self.vault).data["queue"]
        self.server.posts.clear()

        updated = self.open("A", **options)
        after = updated.call("status")
        self.assertEqual(read(root / "installation.json")["version"], VERSION)
        for key in ("device", "prefs", "address"):
            self.assertEqual(after[key], before[key])
        self.assertEqual(after["queued"], 1)
        self.assertFalse(after["hasInventory"])
        self.assertEqual(Store(root, self.vault).data["queue"], queue)
        self.assertFalse(self.server.posts)

        self.server.offline = False
        self.assertEqual(updated.call("manual")["queued"], 0)
        updated.close()
        state = self.open("A", **options).call("status")
        self.assertTrue(state["online"])
        self.assertTrue(state["hasInventory"])
        self.assertFalse(state["queued"] or state["errors"])
        self.assertEqual({row["key"] for row in state["rows"] if row["pid"]}, {*ALL, D})
        revisions = [key for key in self.server.posts if not key.startswith("device_")]
        self.assertEqual(revisions, [queue[0]["row"]["op"]])

    def test_exit_check_samples_host_again_after_worker_reply(self):
        self.enroll("A")
        b = self.enroll("B")
        self.assertTrue(b.call("manual").get("exitChecked"))
        b.page.on_message(dict(action="manual", requestId=77))
        # Правка возникла после снимка для HTTP, до выдачи результата в Pages.
        b.dirty = True
        end = time.monotonic() + 3
        while b.replies[-1].get("requestId") != 77 and time.monotonic() < end:
            b.page.on_message(dict(action="poll"))
            time.sleep(0.005)
        self.assertEqual(b.replies[-1].get("requestId"), 77)
        self.assertFalse(b.replies[-1].get("exitChecked"))
        b.close()
        self.assertFalse(profile_path(self.home / "B", P, False).exists())

    def test_network_success_does_not_refresh_stale_host(self):
        self.enroll("A")
        b = self.enroll("B")
        self.assertEqual(b.call("status")["pending"], 4)
        b.page.observed -= 16
        b.close()
        self.assertFalse(profile_path(self.home / "B", P, False).exists())
        b = self.open("B")
        self.assertEqual(b.call("status")["pending"], 4)
        b.dirty = True
        b.page.on_message({"action": "observe"})
        b.close()
        self.assertFalse(profile_path(self.home / "B", P, False).exists())

    def test_dirty_and_late_reply(self):
        self.enroll("A")
        b = self.enroll("B")
        b.dirty = True
        self.assertTrue(b.call("status")["dirty"])
        b.page.on_message(dict(action="status", requestId=77))
        b.active.config_value = lambda _: "invalid/user:password"
        end = time.monotonic() + 3
        while b.replies[-1].get("requestId") != 77 and time.monotonic() < end:
            b.page.on_message(dict(action="poll"))
            time.sleep(0.005)
        self.assertEqual(b.replies[-1], {"requestId": 77, "error": "Подключение сменилось"})
        self.assertNotIn("password", str(b.call("hello")))
        b.close()
        self.assertFalse(profile_path(self.home / "B", P, False).exists())
