import asyncio
from collections import deque
from contextlib import asynccontextmanager


class RequestSlots:
    def __init__(self, config):
        self.config = config
        self.changed = asyncio.Condition()
        self.waiting = {}
        self.active = 0
        self.active_guests = 0

    def next_user(self):
        limit = self.config.value.concurrency
        if self.active >= limit:
            return None
        if "owner" in self.waiting:
            return "owner"
        if self.active_guests >= max(1, limit - 1):
            return None
        return next(iter(self.waiting), None)

    def remove(self, user, ticket):
        queue = self.waiting.pop(user)
        queue.remove(ticket)
        if queue:
            self.waiting[user] = queue

    @asynccontextmanager
    async def slot(self, user):
        user = user or "owner"
        guest = user != "owner"
        ticket = object()
        async with self.changed:
            self.waiting.setdefault(user, deque()).append(ticket)
            try:
                await self.changed.wait_for(
                    lambda: self.next_user() == user and self.waiting[user][0] is ticket
                )
            except BaseException:
                self.remove(user, ticket)
                self.changed.notify_all()
                raise
            self.remove(user, ticket)
            self.active += 1
            self.active_guests += guest
            self.changed.notify_all()
        try:
            yield
        finally:
            async with self.changed:
                self.active -= 1
                self.active_guests -= guest
                self.changed.notify_all()
