"""Pure process-classification helpers (kept separate for easy testing)."""

import platform
from pathlib import PurePosixPath


def _platform_key(platform_name=None):
    """Return the JSON platform key for the current or explicitly supplied OS."""
    value = (platform_name or platform.system()).strip().lower()
    if value in ("windows", "win32", "win64"):
        return "windows"
    if value in ("linux", "linux2"):
        return "linux"
    return None


def _normalise_process_name(value):
    """Compare executable basenames consistently, including Windows paths."""
    name = str(value or "").strip().strip('"').lower().replace("\\", "/")
    return name.rsplit("/", 1)[-1]


def is_primary_application_process(cmdline):
    """Reject common browser/Electron helper processes, not app main processes."""
    args = [str(arg).lower() for arg in (cmdline or [])]
    helper_markers = (
        "--type=", "-contentproc", "--utility-sub-type=", "--renderer-client-id=",
        "--gpu-process", "--zygote"
    )
    return not any(any(marker in arg for marker in helper_markers) for arg in args[1:])


def identify_application(process_name, cmdline, app_config, platform_name=None):
    """Map a primary process name to an app ID; unknown/unsupported OS -> None."""
    name = _normalise_process_name(process_name)
    platform_key = _platform_key(platform_name)
    if not name or platform_key is None or not is_primary_application_process(cmdline):
        return None

    for app_id, config in app_config.items():
        if app_id == "default":
            continue
        platforms = config.get("platforms", {})
        aliases = platforms.get(platform_key, [])
        # Keep support for older user-created configs during migration.
        if not platforms and platform_key == "linux":
            aliases = config.get("process_names", [])
        names = {_normalise_process_name(item) for item in aliases}
        if name in names:
            return app_id
    return None


def unique_new_app_ids(process_records, app_config, platform_name=None):
    """Classify process records and return each app ID at most once."""
    found = []
    seen = set()
    for process_name, cmdline in process_records:
        app_id = identify_application(process_name, cmdline, app_config, platform_name)
        if app_id is not None and app_id not in seen:
            seen.add(app_id)
            found.append(app_id)
    return found


def is_in_cooldown(last_trigger, app_id, now, cooldown_seconds):
    """Return True when this app triggered too recently."""
    return now - last_trigger.get(app_id, float("-inf")) < cooldown_seconds
