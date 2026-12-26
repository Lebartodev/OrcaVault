"""Поколение подключения, события Host и таймер. Только выбранное хранилище."""

import time
from client import Client
from files import read, write
from presets import key, require


class Scheduler:
    def __init__(self, root, moons, clock=time.time, changed=lambda: False):
        self.root, self.moons, self.clock = root, moons, clock
        self.changed = changed
        self.generation, self.active = 0, None
        self.printer, self.slot, self.known = None, None, {}
        self.path = root / "route.json"
        if self.path.is_file():
            last = read(self.path)
            self.known = last.get("known", {})
            self.select(last["slot"], last["printer"])

    def select(self, slot, printer):
        if printer is not None:
            key("machine", printer)
        self.generation += 1
        self.active = None
        self.printer, self.slot = printer, slot
        if slot is None:
            write(self.path, dict(slot=None, printer=printer, known=self.known))
            return
        require(slot in self.moons, "Нет подтверждённого адреса")
        generation = self.generation
        client = Client(
            self.root,
            self.moons[slot],
            self.clock,
            current=lambda: self.generation == generation and not self.changed(),
        )
        self.active = client
        if printer and printer != "(system)":
            self.known[printer] = slot
        write(self.path, dict(slot=slot, printer=printer, known=self.known))

    def event(self, event_id, event, name, mode):
        if event == "PresetSelected" and mode in ("printer", "machine") and name != self.printer:
            self.select(self.known.get(name), name)
            if self.active:
                self.active.cycle("switch")
            return
        c = self.active
        if not c or not c.current():
            return
        if event == "PresetSaved":
            if mode == "new":
                c.offer(event_id, name)
            c.cycle("save")

    def tick(self):
        c = self.active
        if c and c.current() and c.due():
            c.cycle("reconnect" if c.s["attempt"] else "timer")

    def host(self, host):
        if self.active and (host["active"] != self.printer or host["slot"] not in (None, self.slot)):
            self.select(None, host["active"])
        c = self.active
        if c:
            changed = (
                c.dirty != host["dirty"] or c.loaded != host["loaded"] or c.s["systems"] != host["systems"]
            )
            c.host(host["systems"], host["dirty"], host["loaded"])
            if changed:
                c.cycle("host")
