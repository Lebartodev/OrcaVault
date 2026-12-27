"""Точка входа однофайлового плагина Pages. Объекты Orca живут только в callbacks."""

from queue import Empty
from threading import current_thread, main_thread
from time import monotonic
from uuid import uuid4

import orca
from adapter import snapshot
from native_runtime import (
    ACCOUNT_ERROR,
    LEGACY_ERROR,
    STATE_ERROR,
    WORKER_ERROR,
    NativeWorker,
    storage_context,
)
from transport import RemoteMoon
from working_copy import WorkingCopies

INSTALLED = True
PAGE = "__PAGE__"
VERSION = "__VERSION__"
THREAD_ERROR = "Разрешите фоновый поток OrcaVault в менеджере плагинов"
HOST_TIMEOUT = 15
CLOUD_ACCOUNT = "cloudAccount"


def printer_address(raw):
    if not raw:
        return "", False
    try:
        value = raw.strip()
        address = value if "://" in value else "http://" + value
        return RemoteMoon(address).address, False
    except (ValueError, AttributeError):
        # Никогда не передаём во вкладку некорректный адрес с путём или реквизитами.
        return "", True


def orca_exiting():
    # В MSIX 2.5.4 wxApp обнуляется до вызова PluginManager::shutdown.
    # Не разыменовываем Plater и не считаем обычное отключение плагина выходом.
    try:
        orca.host.preset_bundle()
    except RuntimeError as exc:
        return str(exc) == "OrcaSlicer application is not initialized"
    return False


class VaultPage(orca.pages.PagesPluginCapabilityBase):
    def get_name(self):
        return "OrcaVault"

    def get_ui(self):
        return PAGE

    def on_load(self):
        self.copies = WorkingCopies()
        self.worker = None
        self.observed = self.notified = self.exit_check = None
        self.language = "en"
        self._event("Startup", "", "")

    def _notify_restart(self):
        if current_thread() is not main_thread() or self.worker.stopped:
            return
        notice = self.worker.restart_notice
        if not notice:
            self.notified = None
            return
        epoch, vault, language, online = notice
        if not online or self.worker.epoch != epoch or vault == self.notified:
            return
        self.notified = vault
        if language not in ("ru", "en"):
            language = self.language
        text = (
            "OrcaVault · Получены изменения профилей. Чтобы применить их, перезапустите OrcaSlicer."
            if language.lower().startswith("ru")
            else "OrcaVault · Profile changes received. Restart OrcaSlicer to apply them."
        )
        try:
            ui = orca.host.ui
            ui.push_notification(ui.NotificationLevel.RegularNotificationLevel, text)
        except Exception:
            # При недоступном Plater инструкция остаётся во вкладке.
            pass

    def _check_storage(self):
        if self.worker is None:
            self.storage = orca.host.plugin.storage()
            data, owner = storage_context(self.storage)
            self.worker = NativeWorker(data, VERSION, owner)
        elif self.worker.cloud_account and self.storage != orca.host.plugin.storage():
            raise ValueError(ACCOUNT_ERROR)

    def _capture(self, saved=None):
        self._check_storage()
        startup = current_thread() is not main_thread()
        host = snapshot({}, native=True, startup=startup)
        host["session"] = self.copies.session
        host["address"], host["mismatch"] = printer_address(host["address"])
        try:
            self.worker.start(host["accounts"])
        except PermissionError as exc:
            if self.worker.service:
                raise ValueError(THREAD_ERROR) from exc
            raise
        self.worker.observe(host)
        if saved or host["loaded"].keys() - self.copies.initial.keys():
            self.copies.observe(self.worker.root, orca.host.preset_bundle(), host, saved)
        if not startup:
            self.observed = monotonic()
            self.language = host["language"]
            self._notify_restart()
        return host

    def _failure(self, exc):
        self.observed = None
        if self.worker:
            self.worker.invalidate()
        message = str(exc)
        if message.startswith("Cloud plugin storage is unavailable"):
            return CLOUD_ACCOUNT
        if message == ACCOUNT_ERROR and self.worker and self.worker.cloud_account:
            return CLOUD_ACCOUNT
        if message in (ACCOUNT_ERROR, LEGACY_ERROR, WORKER_ERROR, THREAD_ERROR):
            return message
        return STATE_ERROR

    def _event(self, event, name, mode):
        if event != "Observe":
            self.exit_check = None
        try:
            host = self._capture(name if event == "PresetSaved" else None)
            self.worker.submit(dict(event=(uuid4().hex, event, name, mode)), host)
        except Exception as exc:
            return self._failure(exc)

    def on_lifecycle_event(self, event, ctx):
        if event in (orca.LifecycleEvent.PresetSaved, orca.LifecycleEvent.PresetSelected):
            self._event(event.name, ctx.name, ctx.msg)
        elif event.name == "ProjectDirtyChanged":
            self._event(event.name, "", "")

    def _verify_exit(self, epoch, reply):
        if not self.exit_check or self.exit_check[0] != reply["requestId"]:
            return
        _, before = self.exit_check
        self.exit_check = None
        if not reply.get("online") or not reply.get("pending") or reply.get("dirty"):
            return
        # Пока шёл HTTP, пользователь мог изменить пресет, не переключая принтер.
        current = self._capture()
        if current["dirty"] or current["loaded"] != before:
            self.worker.invalidate()
        elif self.worker.epoch == epoch and self.worker.inbox.empty():
            reply["exitChecked"] = True

    def _poll(self):
        if not self.worker:
            return
        try:
            epoch, reply = self.worker.outbox.get_nowait()
        except Empty:
            return
        try:
            self._check_storage()
            active = orca.host.preset_bundle().current_printer_preset()
            address, invalid = printer_address(active.config_value("print_host"))
            same_host = self.worker.context and self.worker.context[:3] == (active.name, address, invalid)
            if not same_host:
                self.worker.invalidate()
            if self.worker.epoch != epoch:
                reply = dict(requestId=reply["requestId"], error="Подключение сменилось")
            else:
                self._verify_exit(epoch, reply)
                if self.worker.epoch != epoch:
                    reply = dict(requestId=reply["requestId"], error="Данные изменились. Обновите список")
        except Exception as exc:
            reply = dict(requestId=reply["requestId"], error=self._failure(exc))
        self._notify_restart()
        self.post_message(reply)

    def on_message(self, request):
        action = request.get("action")
        if action == "observe":
            # Только потеря аккаунта должна прервать открытую форму или подтверждение.
            if self._event("Observe", "", "") == CLOUD_ACCOUNT:
                self.post_message(dict(error=CLOUD_ACCOUNT))
            return
        if action == "poll":
            self._poll()
            return
        if action == "hello":
            hello = dict(
                hello=True, native=True, installed=True, active="", detected="", addresses={}, slot=None
            )
            try:
                hello["language"] = orca.host.app_info().get("language", "en")
                host = self._capture()
                hello.update(active=host["active"], detected=host["address"])
            except Exception as exc:
                hello["disabled"] = self._failure(exc)
            self.post_message(hello)
            return
        try:
            host = self._capture()
            self.exit_check = (request.get("requestId"), host["loaded"]) if action == "manual" else None
            self.worker.submit(request, host)
        except Exception as exc:
            self.post_message(dict(requestId=request.get("requestId"), error=self._failure(exc)))

    def on_unload(self):
        if self.worker:
            # Таймер сети не продлевает срок снимка Host. На выходе Plater уже недоступен.
            fresh = self.observed is not None and 0 <= monotonic() - self.observed < HOST_TIMEOUT
            self.worker.stop(fresh and orca_exiting())


@orca.plugin
class Package(orca.base):
    def register_capabilities(self):
        orca.request_permissions(threading=True)
        orca.register_capability(VaultPage)
