"""Hardware-free, release-armed right-B edge detector."""
class BButtonToggle:
    def __init__(self, debounce_s=0.5, reconnect_s=1.0):
        self.debounce_s = debounce_s
        self.reconnect_s = reconnect_s
        self.reset()

    def reset(self, inhibit_until=0.):
        self.armed = False
        self.pressed = False
        self.last_seen = None
        self.last_edge = float('-inf')
        self.inhibit_until = inhibit_until

    def update(self, pressed, now, *, busy=False):
        if self.last_seen is not None and now - self.last_seen > self.reconnect_s:
            self.armed = False
        self.last_seen = now
        if busy or now < self.inhibit_until:
            self.armed = False
            self.pressed = bool(pressed)
            return False
        if not pressed:
            self.armed = True
            self.pressed = False
            return False
        rising = not self.pressed
        self.pressed = True
        if not self.armed or not rising or now - self.last_edge < self.debounce_s:
            return False
        self.last_edge = now
        self.armed = False
        return True
