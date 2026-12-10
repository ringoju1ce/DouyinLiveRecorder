"""Track monitor threads until recording cleanup has completed."""
import threading


class MonitorRegistry:
    def __init__(self):
        self._lock = threading.Lock()
        self._events = {}

    @property
    def count(self):
        with self._lock:
            return sum(not event.is_set() for event in self._events.values())

    def contains(self, url):
        with self._lock:
            return url in self._events

    def reconcile(self, active_urls):
        with self._lock:
            for url, event in self._events.items():
                if url not in active_urls:
                    event.set()

    def rename(self, old_url, new_url):
        with self._lock:
            if old_url in self._events and new_url not in self._events:
                self._events[new_url] = self._events.pop(old_url)

    def start(self, url, target, args):
        with self._lock:
            if url in self._events:
                return False
            event = threading.Event()
            self._events[url] = event

        def run():
            try:
                target(*args, event)
            finally:
                with self._lock:
                    for key, value in list(self._events.items()):
                        if value is event:
                            del self._events[key]

        try:
            threading.Thread(target=run, daemon=True).start()
        except Exception:
            with self._lock:
                if self._events.get(url) is event:
                    del self._events[url]
            raise
        return True
