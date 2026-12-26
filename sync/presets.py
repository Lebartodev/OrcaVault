"""Правила обмена обычными пользовательскими JSON OrcaSlicer 2.5.4."""

import hashlib
import json
import math
import re
from uuid import UUID

SYSTEM = {
    "machine": "Voron 2.4 300 0.4 nozzle",
    "process": "0.20mm Standard @Voron",
    "filament": "Generic ABS @System",
}
IDS = {"machine": "printer_settings_id", "process": "print_settings_id", "filament": "filament_settings_id"}
# Поля, для которых дополнительно запрашиваются значения из системной базы Host.
FIELDS = {
    "machine": {
        "z_offset",
        "printer_model",
        "printer_variant",
        "nozzle_diameter",
        "printable_height",
        "printer_extruder_id",
        "printer_extruder_variant",
    },
    "process": {"layer_height", "wall_loops", "print_extruder_id", "print_extruder_variant"},
    "filament": {
        "filament_flow_ratio",
        "nozzle_temperature",
        "filament_id",
        "filament_extruder_variant",
        "filament_type",
        "filament_vendor",
        "filament_colour",
        "pressure_advance",
        "enable_pressure_advance",
    },
}
PRIVATE = {
    "print_host",
    "host_type",
    "printhost_apikey",
    "printhost_cafile",
    "printhost_user",
    "printhost_password",
    "printhost_port",
    "printhost_authorization_type",
    "printhost_ssl_ignore_revoke",
    "printhost_webui",
    "printhost_device",
    "print_host_webui",
}
PRIVATE.update(
    {
        "post_process",
        "post_process_scripts",
        "serial_port",
        "serial_speed",
        "bed_custom_model",
        "bed_custom_texture",
        "physical_printer_settings_id",
    }
)
LOCAL_FIELD = re.compile(
    r"^(?:printhost|print_host|host_|octoprint|bbl_|bambu_cloud|cloud_|wifi_|mqtt_|ftp_|webui|network_|post_process)"
    r"|(?:password|passwd|secret|apikey|api_key|access_code|auth_token|authorization|credential|private_key|certificate)"
    r"|(?:^|_)(?:host|token|ip|url|uri|mac|serial_number|keyfile|cafile|user|username|cookie|address|path)(?:_|$)",
    re.I,
)
SENSITIVE = re.compile(
    r"(?:[a-z][a-z0-9+.-]{0,20}://|(?:^|[\s;])(?:authorization|x-api-key|api[_-]?key|password|"
    r"token|access[_-]?code|secret)\s*[:=]|(?:bearer|basic)\s+\S{8,}|-{5}BEGIN [\w ]*PRIVATE KEY|[a-z]:[\\/])",
    re.I,
)
RESERVED = re.compile(r"^(?:con|prn|aux|nul|conin\$|conout\$|(?:com|lpt)[\d¹²³])(?:\s*\.|$)", re.I)
MAX_PROFILE = 512 * 1024


def require(ok, message):
    if not ok:
        raise ValueError(message)


def digest(value):
    data = json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    return hashlib.sha256(data.encode()).hexdigest()


def uid(value):
    require(isinstance(value, str) and UUID(value).hex == value, "Неверный UUID")
    return value


def key(kind, name):
    require(
        kind in SYSTEM
        and isinstance(name, str)
        and 0 < len(name) <= 180
        and name == name.strip()
        and not name.endswith(".")
        and not RESERVED.match(name)
        and not re.search(r'[<>:"/\\|?*\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]', name)
        and not SENSITIVE.search(name),
        "Недопустимое имя",
    )
    return kind + "/" + name


def private_field(field):
    name = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", field).lower()
    compact = name.replace("_", "")
    return (
        name in PRIVATE
        or bool(LOCAL_FIELD.search(name))
        or bool(re.search(r"(?:^|_)(?:jwt|bearer|auth|oauth|key|ssh|passphrase)(?:_|$)", name))
        or compact.endswith(
            ("accesscode", "token", "apikey", "authkey", "sshkey", "accesskey", "privatekey", "jwt")
        )
    )


def commands(payload):
    return {
        k: v
        for k, v in (payload or {}).items()
        if "gcode" in k.lower().replace("_", "")
        or k
        in (
            "before_layer_change",
            "layer_change",
            "change_filament",
            "toolchange",
            "filament_start_gcode",
            "filament_end_gcode",
            "pause_print",
            "color_change",
        )
    }


def system_parent(kind, name, systems):
    return not name or (name == SYSTEM[kind] and kind in systems) or kind + "/" + name in systems


def _scalar(value):
    if isinstance(value, str):
        return not re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff]", value) and not SENSITIVE.search(
            value
        )
    return type(value) in (bool, int) or (type(value) is float and math.isfinite(value))


def validate(kind, item):
    require(isinstance(item, dict), "Ожидается объект JSON")
    k = key(kind, item.get("name"))
    require(
        item.get("from") == "User"
        and isinstance(item.get("version"), str)
        and re.fullmatch(r"2\.[0-5]\.\d{1,3}(?:\.\d{1,3})?", item["version"]),
        "Неподдерживаемый тип или версия профиля",
    )
    if item.get("inherits", "") != "":
        key(kind, item["inherits"])
    require(item.get(IDS[kind], item["name"]) in (item["name"], [item["name"]]), "Не совпадает ID настроек")
    require(len(item) <= 4096, "Превышено число полей")
    for field, value in item.items():
        require(
            isinstance(field, str)
            and re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_]{0,127}", field)
            and field not in ("constructor", "prototype", "deleted")
            and not private_field(field),
            "Недопустимое поле профиля",
        )
        values = value if isinstance(value, list) else [value]
        require(len(values) <= 4096 and all(_scalar(v) for v in values), "Недопустимое значение поля")
    require(len(json.dumps(item, ensure_ascii=False).encode()) <= MAX_PROFILE, "Профиль слишком большой")
    return k


def public(kind, raw):
    require(isinstance(raw, dict), "Неверный JSON профиля")
    result = {k: v for k, v in raw.items() if not private_field(k)}
    validate(kind, result)
    return result
