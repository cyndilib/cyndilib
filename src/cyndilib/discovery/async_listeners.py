"""
Async listeners for the |NDI| :term:`Send Listener` and :term:`Receive Listener` API

.. versionadded:: 0.1.4
"""
from __future__ import annotations

import asyncio
from abc import ABC, abstractmethod
from collections.abc import AsyncIterator, ItemsView, Iterator, KeysView, ValuesView
from typing import Generic, Self

from .base_listener import BaseListener
from .recv_listener import RecvListener
from .send_listener import SendListener
from .types import (
    DiscoveredPeerT,
    DiscoveredReceiver,
    DiscoveredSender,
    ListenerEventT,
    PeerEvent,
    ReceiveListenerEvent,
    SendListenerEvent,
)


class AsyncListenerBase(ABC, Generic[DiscoveredPeerT, ListenerEventT]):
    """Base class for async listeners

    Arguments:
        url_address: The URL address to use for the listener.
            Port numbers may be specified using the format ``"address:port"``.
            If no port is specified, the default port of 5959 will be used.
            If None (the default), the URL address from the
            :term:`Discovery Configuration` will be used.
        auto_subscribe: Whether the listener should automatically
            subscribe to discovered peers. Defaults to True.
        max_queue_size: Maximum size of the event queues. Defaults to 100.

    """
    def __init__(
        self,
        url_address: str | None = None,
        auto_subscribe: bool = True,
        max_queue_size: int = 100,
    ) -> None:
        listener_cls = self._get_listener_cls()
        self._listener = listener_cls(
            url_address=url_address,
            auto_subscribe=auto_subscribe,
        )
        self._update_lock = asyncio.Lock()
        self._event_lock = asyncio.Lock()
        self._update_consumer_lock = asyncio.Lock()
        self._event_consumer_lock = asyncio.Lock()
        self._peer_task: asyncio.Task | None = None
        self._listener_task: asyncio.Task | None = None
        self._close_task: asyncio.Task | None = None
        self._peer_event_queue = asyncio.Queue[PeerEvent[DiscoveredPeerT] | None](
            maxsize=max_queue_size,
        )
        self._listener_event_queue = asyncio.Queue[ListenerEventT | None](
            maxsize=max_queue_size,
        )
        self._running = False

    @classmethod
    @abstractmethod
    def _get_listener_cls(cls) -> type[BaseListener[DiscoveredPeerT, ListenerEventT]]:
        raise NotImplementedError()

    async def open(self) -> None:
        """Open the listener and start background tasks
        """
        await self._wait_for_close_task()
        if self._running:
            return
        if self._listener.is_open():
            raise RuntimeError("Listener already open")
        self._running = True
        if self._peer_task is not None or self._listener_task is not None:
            raise RuntimeError("Tasks already running")
        await self._clear_queue(self._peer_event_queue)
        await self._clear_queue(self._listener_event_queue)
        try:
            self._listener.open()
        except:
            self._running = False
            raise
        self._peer_task = asyncio.create_task(self._peer_update_loop())
        self._listener_task = asyncio.create_task(self._listener_event_loop())

    async def close(self) -> None:
        """Close the listener and stop background tasks
        """
        if self._close_task is None:
            self._running = False
            self._close_task = asyncio.create_task(self._close_listener())
        await self._wait_for_close_task()

    async def _wait_for_close_task(self) -> None:
        while (close_task := self._close_task) is not None:
            try:
                await asyncio.shield(close_task)
            finally:
                if close_task.done() and self._close_task is close_task:
                    self._close_task = None

    async def _close_listener(self) -> None:
        peer_task, listener_task = self._peer_task, self._listener_task

        # Unblock producers before waiting for them. A producer may be blocked
        # on a full queue after an active native call returns.
        await self._clear_queue(self._peer_event_queue)
        await self._clear_queue(self._listener_event_queue)

        # Cancelling a task waiting on asyncio.to_thread() does not stop the
        # native listener call in the worker thread. Wait for both worker
        # calls to return before destroying the listener.
        tasks = [task for task in (peer_task, listener_task) if task is not None]
        results = await asyncio.gather(*tasks, return_exceptions=True)
        self._peer_task, self._listener_task = None, None

        # Producers are finished, so sentinels cannot contend with blocked puts.
        await self._clear_queue(self._peer_event_queue)
        await self._clear_queue(self._listener_event_queue)
        await self._peer_event_queue.put(None)
        await self._listener_event_queue.put(None)
        self._listener.close()

        errors = [
            result
            for result in results
            if isinstance(result, Exception)
        ]
        if len(errors) == 1:
            raise errors[0]
        if errors:
            raise ExceptionGroup("Listener background tasks failed", errors)

    def is_open(self) -> bool:
        """Check if listener is open
        """
        return self._running and self._listener.is_open()

    def is_connected(self) -> bool:
        """Check if listener is connected
        """
        return self._listener.is_connected()

    def get_url_address(self) -> str:
        """Get the URL address of the :term:`Discovery Server` that the
        listener is connected to.

        See :meth:`.BaseListener.get_url_address` for details.
        """
        return self._listener.get_url_address()

    def get_peer(self, uuid: str | bytes) -> DiscoveredPeerT | None:
        """Get the discovered peer with the given UUID

        See :meth:`.BaseListener.get_peer` for details.
        """
        return self._listener.get_peer(uuid)

    def get(self, uuid: str | bytes, default: DiscoveredPeerT | None = None) -> DiscoveredPeerT | None:
        """Get the discovered peer with the given UUID or *default* if not found

        See :meth:`.BaseListener.get` for details.
        """
        return self._listener.get(uuid, default)

    def subscribe(self, uuid: bytes) -> None:
        """Subscribe to events from the peer with the given UUID

        See :meth:`.BaseListener.subscribe` for details.
        """
        self._listener.subscribe(uuid)

    def unsubscribe(self, uuid: bytes) -> None:
        """Unsubscribe from events from the peer with the given UUID

        See :meth:`.BaseListener.unsubscribe` for details.
        """
        self._listener.unsubscribe(uuid)

    def keys(self) -> KeysView[bytes]:
        """Get a view of the discovered peer UUID's
        """
        return self._listener.keys()

    def values(self) -> ValuesView[DiscoveredPeerT]:
        """Get a view of the discovered peer instances
        """
        return self._listener.values()

    def items(self) -> ItemsView[bytes, DiscoveredPeerT]:
        """Get a view of the discovered peer UUID's
        and their corresponding discovered peer instances
        """
        return self._listener.items()

    async def wait_for_peer_event(self) -> PeerEvent[DiscoveredPeerT] | None:
        """Wait for the next available peer event

        If the listener is closed while waiting, None is returned.

        If enough peer changes occur between calls, they will be discarded.
        The number of items kept is limited by the *max_queue_size* initialization
        parameter.  If not regularly consuming, the first events received will
        be the oldest and newer events will not be available.

        .. important::
            This method should not be mixed with :meth:`wait_for_peer_event`.
            If both are used, it may block indefinitely.
        """
        async with self._update_consumer_lock:
            event = await self._peer_event_queue.get()
            self._peer_event_queue.task_done()
            return event

    async def wait_for_listener_event(self) -> ListenerEventT | None:
        """Wait for the next listener event

        If the listener is closed while waiting, None is returned.

        .. important::
            This method should not be mixed with :meth:`listener_events`.
            If both are used, it may block.
        """
        async with self._event_consumer_lock:
            event = await self._listener_event_queue.get()
            self._listener_event_queue.task_done()
            return event

    async def peer_events(self) -> AsyncIterator[PeerEvent[DiscoveredPeerT]]:
        """Asyncronously iterate through received peer events

        This is an :term:`asynchronous iterator` and can be used with in an
        :keyword:`async for` loop:

        .. code-block:: python

            async for e in listener.peer_events():
                print(e)

        .. important::
            Only one consumer may use this method or its counterpart
            :meth:`wait_for_peer_event` at a time.
            If more than one attempt is made, it will block indefinitely.
        """
        async with self._update_consumer_lock:
            while self._running:
                event = await self._peer_event_queue.get()
                self._peer_event_queue.task_done()
                if event is None:
                    break
                yield event

    async def listener_events(self) -> AsyncIterator[ListenerEventT]:
        """Asyncronously iterate through received listener events

        This is an :term:`asynchronous iterator` and can be used with in an
        :keyword:`async for` loop:

        .. code-block:: python

            async for e in listener.listener_events():
                print(e)

        .. important::
            Only one consumer may use this method or its counterpart
            :meth:`wait_for_listener_event` at a time.
            If more than one attempt is made, it will block indefinitely.
        """
        async with self._event_consumer_lock:
            while self._running:
                event = await self._listener_event_queue.get()
                self._listener_event_queue.task_done()
                if event is None:
                    break
                yield event

    def __contains__(self, uuid: str | bytes) -> bool:
        return uuid in self._listener

    def __getitem__(self, uuid: str | bytes) -> DiscoveredPeerT:
        return self._listener[uuid]

    def __iter__(self) -> Iterator[DiscoveredPeerT]:
        yield from self._listener

    def __len__(self) -> int:
        return len(self._listener)

    async def _clear_queue(self, queue: asyncio.Queue) -> None:
        while not queue.empty():
            try:
                queue.get_nowait()
            except asyncio.QueueEmpty:
                break

    async def _peer_update_loop(self) -> None:
        """Periodically check for peer changes

        Each iteration first waits for a change to be reported using
        :func:`asyncio.to_thread` for the blocking operation.

        If a change is reported, :meth:`.BaseListener.get_peers` (which is
        non-blocking) is used to get the peer events and place them in the queue.
        """
        wait_timeout = .2
        async def wait_for_change() -> bool:
            changed = await asyncio.to_thread(
                self._listener.wait_for_peer_change, wait_timeout
            )
            return changed

        while self._running:
            async with self._update_lock:
                changed = await wait_for_change()
                if not self._running:
                    break
                if not changed:
                    continue
                events = self._listener.get_peers(return_events=True)
            for e in events:
                try:
                    self._peer_event_queue.put_nowait(e)
                except asyncio.QueueFull:
                    continue

    async def _listener_event_loop(self) -> None:
        """Periodically check for listener events

        Each iteration waits for and retrieves events using
        :meth:`.BaseListener.get_events` (which is blocking). The operation is
        wrapped in :func:`asyncio.to_thread` to avoid blocking the event loop.
        """
        wait_timeout = .2
        async def get_events() -> list[tuple[DiscoveredPeerT, ListenerEventT]]:
            events = await asyncio.to_thread(
                self._listener.get_events, wait_timeout
            )
            return events

        while self._running:
            async with self._event_lock:
                events = await get_events()
                if not self._running:
                    break
            for _peer, event in events:
                await self._listener_event_queue.put(event)
                if not self._running:
                    break

    async def __aenter__(self) -> Self:
        await self.open()
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        await self.close()


class AsyncRecvListener(AsyncListenerBase[DiscoveredReceiver, ReceiveListenerEvent]):
    """Asynchronous version of :class:`.RecvListener`

    Arguments:
        url_address: The URL address to use for the listener.
            Port numbers may be specified using the format ``"address:port"``.
            If no port is specified, the default port of 5959 will be used.
            If None (the default), the URL address from the
            :term:`Discovery Configuration` will be used.
        auto_subscribe: Whether the listener should automatically
            subscribe to discovered peers. Defaults to True.
        max_queue_size: Maximum size of the event queues. Defaults to 100.


    This class can be used as an :term:`asynchronous context manager`, supporting
    use with in an :keyword:`async with` block:

    .. code-block:: python

        async with AsyncRecvListener(...) as listener:
            ...

    Or alternatively, the :meth:`open` and :meth:`close` methods can be used.

    Listener events and peer updates are managed internally.

    Peer updates can be retrieved via :meth:`wait_for_peer_event` or iterating
    over :meth:`peer_events`:

    .. code-block:: python

        async for peer in listener.peer_events():
            ...

    Events can be retrieved via the :meth:`wait_for_peer_event` or iterating
    over the :meth:`listener_events`:

    .. code-block:: python

        async for event in listener.listener_events():
            ...

    Accessing the discovered peers is similar to the
    :class:`synchronous listener<.RecvListener>`, including indexing, iteration,
    containment and length:

    .. code-block:: python

        if b"uuid" in listener:
            ...
        listener[b"uuid"]
        len(listener)
        for peer in listener:
            ...


    """
    @classmethod
    def _get_listener_cls(cls) -> type[RecvListener]:
        return RecvListener


class AsyncSendListener(AsyncListenerBase[DiscoveredSender, SendListenerEvent]):
    """Asynchronous version of :class:`.SendListener`

    Arguments:
        url_address: The URL address to use for the listener.
            Port numbers may be specified using the format ``"address:port"``.
            If no port is specified, the default port of 5959 will be used.
            If None (the default), the URL address from the
            :term:`Discovery Configuration` will be used.
        auto_subscribe: Whether the listener should automatically
            subscribe to discovered peers. Defaults to True.
        max_queue_size: Maximum size of the event queues. Defaults to 100.


    This class can be used as an :term:`asynchronous context manager`, supporting
    use with in an :keyword:`async with` block:

    .. code-block:: python

        async with AsyncSendListener(...) as listener:
            ...

    Or alternatively, the :meth:`open` and :meth:`close` methods can be used.

    Listener events and peer updates are managed internally.

    Peer updates can be retrieved via :meth:`wait_for_peer_event` or iterating
    over :meth:`peer_events`:

    .. code-block:: python

        async for peer in listener.peer_events():
            ...

    Events can be retrieved via the :meth:`wait_for_peer_event` or iterating
    over the :meth:`listener_events`:

    .. code-block:: python

        async for event in listener.listener_events():
            ...

    Accessing the discovered peers is similar to the
    :class:`synchronous listener<.SendListener>`, including indexing, iteration,
    containment and length:

    .. code-block:: python

        if b"uuid" in listener:
            ...
        listener[b"uuid"]
        len(listener)
        for peer in listener:
            ...


    """
    @classmethod
    def _get_listener_cls(cls) -> type[SendListener]:
        return SendListener
