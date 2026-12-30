"""Проверка профилей. Только синтетика и loopback."""

import json
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from files import profile_path, read, scan, write
from presets import key, public, validate

from .fixtures import SYSTEM, SYSTEM_KEYS, fixture
from .test_engine import F as ABS
from .test_engine import Stand, loaded

M = "machine/Ворон 2.4 (0.4) @ Workshop"
P = "process/0.18mm — Качество + 15%"
F = "filament/ABS-GF [Black] #2"
CODE = "; synthetic only\n; {if layer_num == 1} [temperature] {endif}\n"


def make(c, name, base=False, **fields):
    kind, title = name.split("/")
    write(profile_path(c.root, name, base), fixture(kind, title, **fields))


class Formats(TestCase):
    def test_create_does_not_replace_concurrent_file(self):
        from unittest.mock import patch

        with TemporaryDirectory() as tmp:
            path = Path(tmp).resolve() / "profile.json"
            exists = Path.exists

            def concurrent_create(target):
                result = exists(target)
                if target == path and not result:
                    target.write_bytes(b"other writer")
                return result

            with patch.object(Path, "exists", concurrent_create), self.assertRaises(FileExistsError):
                write(path, {"new": True}, create=True)
            self.assertEqual(path.read_bytes(), b"other writer")

    def test_first_json_read_does_not_open_an_unnamed_file_for_writing(self):
        # У Orca отдельный кэш Python. Запись через дескриптор вызывает запрос без пути.
        probe = """
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from files import read

def audit(event, args):
    if event == "open" and isinstance(args[0], int):
        print(args[1])

sys.addaudithook(audit)
assert read(Path(sys.argv[2])) == {"value": 42}
"""
        with TemporaryDirectory() as tmp:
            path = Path(tmp).resolve() / "profile.json"
            path.write_bytes(b'\xef\xbb\xbf{"value":42}')
            result = subprocess.run(
                [
                    sys.executable,
                    "-I",
                    "-S",
                    "-X",
                    f"pycache_prefix={tmp}",
                    "-c",
                    probe,
                    Path(__file__).resolve().parents[1] / "sync",
                    path,
                ],
                capture_output=True,
                check=True,
                timeout=15,
            )
            self.assertEqual(result.stdout, b"")
            path.write_bytes(b"\xef\xbb\xbf" + path.read_bytes())
            with self.assertRaises(ValueError):
                read(path)

    def test_json_types_do_not_merge_silently(self):
        from rules import merge

        _, conflicts = merge(dict(x=[0]), dict(x=[1]), dict(x=[True]))
        self.assertIn("x", conflicts)

    def test_windows_names(self):
        for bad in (
            "..",
            "CON",
            "con.txt",
            "a\\b",
            "A/B",
            "A:stream",
            "nul.",
            "x ",
            "a?",
            "LPT2",
            "\x01",
            "COM1 ",
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                key("machine", bad)
        self.assertEqual(key("process", P.split("/")[1]), P)

    def test_private_fields_and_command_text(self):
        raw = fixture(
            "machine",
            "Printer",
            print_host="local.test",
            api_key="sample",
            wifi_password="fake",
            post_process=["local-only"],
            machine_start_gcode=CODE,
        )
        result = public("machine", raw)
        self.assertEqual(result["machine_start_gcode"], CODE)
        for k in ("print_host", "api_key", "wifi_password", "post_process"):
            self.assertNotIn(k, result)
            with self.assertRaises(ValueError):
                validate("machine", dict(result, **{k: raw[k]}))
        for value in ("; Authorization: Bearer synthetic", "https://example.invalid", "bad\x00value"):
            with self.assertRaises(ValueError):
                public("machine", dict(raw, machine_start_gcode=value))

    def test_invalid_native_json_is_not_silently_normalized(self):
        for item in (
            {"nested": {"value": "x"}},
            {"unusable": float("inf")},
            {"bad": [None]},
            {"__proto__": "x"},
            {"invalid field": True},
        ):
            with self.assertRaises(ValueError):
                public("process", fixture("process", "Process", **item))


class Extended(Stand):
    def test_enrolling_a_child_includes_an_unlinked_regular_parent(self):
        child = "filament/OV ASA"
        make(self.a, child, inherits="OV ABS", filament_type=["ASA"])
        self.seed([child])
        for client in (self.a, self.b):
            self.assertEqual(set(client.by_key()), {ABS, child})
            row = client.h.latest(client.by_key()[child])
            self.assertEqual(row["dep"], client.by_key()[ABS])
            self.assertEqual(client.h.effective(row)["inherits"], "OV ABS")

    def test_unreadable_local_child_protects_a_regular_parent_on_drop(self):
        self.seed([ABS])
        profile_path(self.b.root, "filament/Unknown", False).write_text("{", encoding="utf-8")
        profile_path(self.a.root, ABS, False).unlink()
        self.sync(self.a)
        self.a.decide_remove([self.a.by_key()[ABS]], "drop", True)
        self.sync(self.a)
        self.sync(self.b, closed=True)
        self.assertIn(ABS, loaded(self.b.root))
        self.assertIn(ABS, self.b.errors)

    def test_retained_child_preserves_entire_parent_chain_on_drop(self):
        self.check_retained_child()

    def test_unshareable_child_preserves_entire_parent_chain(self):
        self.check_retained_child(notes="https://example.invalid")

    def check_retained_child(self, **fields):
        names = ["process/Top", "process/Middle", P]
        make(self.a, names[0], True)
        make(self.a, names[1], True, inherits="Top")
        make(self.a, P, inherits="Middle")
        self.seed([P])
        a, b = self.a, self.b
        make(b, "process/Other", inherits="Middle", **fields)
        for i, k in enumerate(names):
            profile_path(a.root, k, i < 2).unlink()
        self.sync(a)
        a.decide_remove([a.by_key()[k] for k in names], "drop", True)
        self.sync(a)
        self.sync(b, closed=True)
        self.assertIn("process/Top", loaded(b.root))
        self.assertIn("process/Middle", loaded(b.root))
        self.assertNotIn(P, loaded(b.root))

    def test_credentials_never_enter_queue_or_remote_history(self):
        private = dict.fromkeys(
            (
                "accessToken",
                "refreshToken",
                "jwt",
                "auth_key",
                "ssh_key",
                "clientSecret",
                "PASSWORD",
                "ACCESSCODE",
                "accesscode",
                "accessCode",
                "access_code",
            ),
            "test-only-credential",
        )
        make(self.a, M, **private)
        self.a.enroll([M])
        self.a.capture()
        self.assertNotIn("test-only-credential", json.dumps(self.a.s))
        self.sync(self.a)
        self.assertNotIn("test-only-credential", json.dumps(self.moon.inventory()))
        self.assertEqual(read(profile_path(self.a.root, M, False))["accessToken"], "test-only-credential")

    def test_change_inherited_commands_requires_review_of_parent_revisions(self):
        make(self.a, "process/First", True, before_layer_change="; first")
        make(self.a, "process/Second", True, before_layer_change="; second")
        make(self.a, P, inherits="First")
        keys = [P, "process/Second"]
        a, b = self.a, self.b
        a.enroll(keys)
        self.sync(a)
        b.enroll(keys)
        for _ in range(3):
            self.sync(b)
            for pid, review in list(b.reviews.items()):
                b.approve_code(pid, review["token"], True)
            b = self.restart(b)
        self.assertFalse(b.errors)
        pid = b.by_key()[P]
        make(a, P, inherits="Second")
        self.sync(a)
        self.sync(b, closed=True)
        self.assertEqual(read(profile_path(b.root, P, False))["inherits"], "First")
        self.assertEqual(b.reviews[pid]["after"]["before_layer_change"], "; second")
        token = b.reviews[pid]["token"]
        make(a, "process/Second", True, before_layer_change="; third")
        self.sync(a)
        with self.assertRaises(ValueError):
            b.approve_code(pid, token, True)

    def test_change_of_system_base_requires_explicit_review(self):
        make(self.a, P)
        self.seed([P])
        a, b = self.a, self.b
        for c in (a, b):
            c.host([*SYSTEM_KEYS, "process/Custom System"])
        make(a, P, inherits="Custom System")
        self.sync(a)
        self.sync(b, closed=True)
        self.assertEqual(read(profile_path(b.root, P, False))["inherits"], SYSTEM["process"])
        self.assertEqual(b.reviews[b.by_key()[P]]["after"]["inherits"], "Custom System")

    def test_three_types_roundtrip_large_profile(self):
        make(
            self.a,
            M,
            printable_area=["0x0", "300x0", "300x300", "0x300"],
            nozzle_diameter=["0.4"],
            print_host="device.invalid",
            printhost_apikey="sample-only",
            printer_notes="Моя тестовая машина",
        )
        make(
            self.a,
            P,
            sparse_infill_density="15%",
            outer_wall_speed="145",
            option_with_units="1.25 mm/s",
            descriptions=["Слой №" + str(i) for i in range(35)],
            advanced_factor=1.2,
            plugin_flag=True,
            custom_numeric=8,
            notes="Ж" * 40000,
        )
        make(
            self.a,
            F,
            nozzle_temperature=["250", "255"],
            compatible_printers=[M.split("/")[1]],
            filament_flow_ratio=["0.98"],
            filament_notes="первый\nвторой",
        )
        self.seed([M, P, F])
        self.assertNotIn("sample-only", json.dumps(self.moon.inventory()))
        self.assertNotIn("device.invalid", json.dumps(self.a.s))
        for k in (M, P, F):
            self.assertEqual(scan(self.a.root)[0][k]["payload"], scan(self.b.root)[0][k]["payload"])
        m = profile_path(self.b.root, M, False)
        write(m, dict(read(m), z_offset="0.07", print_host="second.invalid"))
        self.sync(self.b)
        self.a = self.restart(self.a)
        saved = read(profile_path(self.a.root, M, False))
        self.assertEqual(saved["z_offset"], "0.07")
        self.assertEqual(saved["print_host"], "device.invalid")
        self.assertEqual(saved["printhost_apikey"], "sample-only")
        self.assertNotIn("second.invalid", json.dumps(self.moon.inventory()))

    def test_review_bound_to_remote_revision_and_disk(self):
        make(self.a, M, machine_start_gcode=CODE)
        self.a.enroll([M])
        self.sync(self.a)
        self.b.enroll([M])
        self.sync(self.b, closed=True)
        b = self.b
        pid = b.by_key()[M]
        self.assertNotIn(M, loaded(b.root))
        self.assertNotIn(pid, b.pending)
        stale = b.reviews[pid]
        make(self.a, M, machine_start_gcode=CODE + "; revision 2")
        self.sync(self.a)
        with self.assertRaises(ValueError):
            b.approve_code(pid, stale["token"], True)
        self.sync(b)
        token = b.reviews[pid]["token"]
        with self.assertRaises(ValueError):
            b.approve_code(pid, token, False)
        b.approve_code(pid, token, True)
        b = self.restart(b)
        self.assertIn(M, loaded(b.root))
        self.assertEqual(read(profile_path(b.root, M, False))["machine_start_gcode"], CODE + "; revision 2")
        make(self.a, M, machine_start_gcode=CODE + "; revision 3")
        self.sync(self.a)
        self.sync(b, closed=True)
        self.assertIn(pid, b.reviews)
        self.assertNotIn("revision 3", read(profile_path(b.root, M, False))["machine_start_gcode"])

    def test_multiple_parents_and_alternative_system(self):
        systems = [*SYSTEM_KEYS, "process/Другая системная база"]
        make(self.a, "process/Base one", True, inherits="Другая системная база", wall_loops="4")
        make(self.a, "process/Base two", True, inherits="Base one", layer_height="0.2")
        make(self.a, P, inherits="Base two", layer_height="0.18")
        with self.assertRaises(ValueError):
            self.a.enroll([P])
        for c in (self.a, self.b):
            c.host(systems)
            c.enroll([P])
            self.sync(c, closed=True)
        self.assertEqual(len(self.b.links), 3)
        self.assertEqual(scan(self.b.root)[0][P]["payload"]["inherits"], "Base two")
        self.assertNotIn("process/Другая системная база", self.b.by_key())

    def test_duplicate_keys(self):
        target = profile_path(self.a.root, M, False)
        target.write_text('{"one": 1, "one": 2}', encoding="utf-8")
        with self.assertRaises(ValueError):
            read(target)
