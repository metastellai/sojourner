"""Recorder-only interpretation of native and factory teleoperation signals."""
import json


class TeleopState:
    def __init__(self, timeout):
        self.timeout = timeout
        self.native_enabled = False
        self.main_mode = None
        self.observed_at = None
        self.last_disable_at = None

    def note_enable(self, enabled, observed_at):
        self.native_enabled = enabled
        if not enabled:
            self.last_disable_at = observed_at
            if self.observed_at is None or self.observed_at <= observed_at:
                self.main_mode = None
                self.observed_at = None

    def note_web_comm(self, payload, observed_at):
        event = json.loads(payload)
        content = event.get('content') if isinstance(event, dict) else None
        mode = content.get('main_mode') if isinstance(content, dict) else None
        if type(mode) is not int or mode < 0:
            return False
        if ((self.last_disable_at is not None and observed_at <= self.last_disable_at)
                or (self.observed_at is not None and observed_at < self.observed_at)):
            return False
        self.main_mode, self.observed_at = mode, observed_at
        return True

    def factory_stop_reason(self, now):
        if self.observed_at is None or not 0 <= now - self.observed_at < self.timeout:
            return 'factory_web_comm_stale'
        if self.main_mode == 0:
            return 'factory_main_mode_zero'
        return None

    def enabled(self, mode, now):
        if mode == 'factory':
            return self.factory_stop_reason(now) is None
        return self.native_enabled
