"""Low-frequency process-start detector. It does not inspect user activity."""

import time

import psutil
from PySide6.QtCore import QObject, QTimer, Signal

from .process_rules import unique_new_app_ids, is_in_cooldown


class AppLaunchDetector(QObject):
    app_launched = Signal(str)

    def __init__(self, app_config, interval_ms=1800, cooldown_seconds=8.0, parent=None):
        super().__init__(parent)
        self.app_config = app_config
        self.cooldown_seconds = float(cooldown_seconds)
        self._last_trigger = {}
        self._known_processes = self._snapshot()

        self.timer = QTimer(self)
        self.timer.setInterval(int(interval_ms))
        self.timer.timeout.connect(self.poll)
        self.timer.start()

    @staticmethod
    def _snapshot():
        """Return {(pid, create_time): (name, cmdline)} for accessible processes."""
        current = {}
        for process in psutil.process_iter(["pid", "name", "cmdline", "create_time"]):
            try:
                info = process.info
                pid = info.get("pid")
                created = info.get("create_time")
                name = info.get("name") or ""
                if pid is None or created is None or not name:
                    continue
                current[(int(pid), float(created))] = (name, info.get("cmdline") or [])
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess, OSError):
                continue
        return current

    def poll(self):
        current = self._snapshot()
        new_processes = current.keys() - self._known_processes.keys()
        now = time.monotonic()
        new_records = [current[identity] for identity in new_processes]
        for app_id in unique_new_app_ids(new_records, self.app_config):
            if is_in_cooldown(self._last_trigger, app_id, now, self.cooldown_seconds):
                continue
            self._last_trigger[app_id] = now
            self.app_launched.emit(app_id)

        # Replacing the snapshot also forgets exited PIDs; create_time protects
        # against PID reuse, so closing and relaunching an app can trigger again.
        self._known_processes = current

    def stop(self):
        self.timer.stop()
