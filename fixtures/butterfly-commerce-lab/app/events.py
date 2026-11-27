"""In-process event bus used by the commerce lab."""
from __future__ import annotations


class EventBus:
    """Synchronous publish/subscribe bus."""

    def __init__(self) -> None:
        self._subscribers = {}

    def publish(self, topic, **payload):
        handlers = self._subscribers.get(topic, [])
        for handler in handlers:
            handler(**payload)
        return len(handlers)

    def subscribe(self, topic):
        def decorator(handler):
            self._subscribers.setdefault(topic, []).append(handler)
            return handler

        return decorator


bus = EventBus()
