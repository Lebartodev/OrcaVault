"""Автоматический запуск Pages с форматом данных 0.5.2 и 0.5.3 без старого адаптера."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from uuid import uuid4

from assets import VERSION
from files import read, scan, write
from history import revision
from package import bundle
from presets import digest
from store import Store
from transport import RemoteMoon

from .fixtures import prepare
from .simulator import initialize, stand
from .test_engine import F
from .test_package import Pages


class NativeUpgrade(TestCase):
    def test_existing_selection_and_outbox_resume_without_connect(self):
        home = Path(self.enterContext(TemporaryDirectory())).resolve()
        vault, device, pid = (uuid4().hex for _ in range(3))
        initialize(home, vault)
        _, server = self.enterContext(stand(home, vault, namespace="orcavault"))
        address = f"http://127.0.0.1:{server.server_port}"
        data = home / "A"
        prepare(data, vault, server.server_port)
        root = data / ".orcavault"
        marker = root / "installation.json"
        write(marker, dict(device=device, account="default", version="0.5.2", sha256=None))
        write(root / "bindings.json", {vault: dict(address=address, auth="trusted")})
        write(
            root / "route.json",
            dict(printer="OV Machine", slot=vault, known={"OV Machine": vault}, manual=[]),
        )

        # Задаём сохранённые поля явно, не пересоздаём очередь через новую версию клиента.
        local = scan(root)[0][F]["payload"]
        old = dict(local, nozzle_temperature=["249"])
        base = revision(vault, pid, device, 1780000000, "save", "filament", old)
        change = revision(vault, pid, device, 1780000001, "save", "filament", local, [base])
        for row in (base, change):
            row["orca"] = "2.5.4"
            del row["checksum"]
            row["checksum"] = digest(row)
        moon = RemoteMoon(address, vault, writable=True)
        moon.put(base["op"], base)
        store = Store(root, vault)
        store.data["links"][pid] = dict(key=F, base=base, content=old, folder=False, fresh=False)
        store.data["queue"] = [dict(row=change, saved=local, attempts=0, status="waiting")]
        store.commit(lambda _: None)

        source = compile(bundle(), "orcavault.py", "exec")
        for offline in (True, False, False):
            server.offline = offline
            page = Pages(data, source)
            try:
                state = page.call("status")
            finally:
                page.close(exiting=False)
            self.assertEqual(state["device"], device)
            self.assertEqual(state["online"], not offline)
            self.assertEqual({r["key"]: r["pid"] for r in state["rows"] if r["pid"]}, {F: pid})
            queue = store.data["queue"] if offline else []
            self.assertEqual(Store(root, vault).data["queue"], queue)
            self.assertEqual(server.posts.count(change["op"]), 0 if offline else 1)
        self.assertEqual(
            read(marker), dict(device=device, account="default", version=VERSION, sha256=None, native=True)
        )
        self.assertEqual(moon.inventory()[change["op"]], change)
        self.assertEqual(len(state["versions"][pid]), 2)
