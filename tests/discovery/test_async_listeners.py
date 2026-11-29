from __future__ import annotations

import asyncio
import sys
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from conftest import DummyAsyncReceiver, DummyAsyncSender, HostAddress

from cyndilib import FourCC, get_ndi_version
from cyndilib.discovery import AsyncRecvListener, AsyncSendListener
from cyndilib.discovery.async_listeners import AsyncListenerBase
from cyndilib.discovery.events.types import ReceiverEventName, SenderEventName
from cyndilib.discovery.types import (
    DiscoveredPeerT,
    DiscoveredReceiver,
    DiscoveredSender,
    ListenerEvent,
    ListenerEventName,
    ListenerEventT,
)

pytestmark = pytest.mark.xdist_group(name="discovery-server")
"""Mark discovery server tests so they run on the same xdist worker
"""

MAX_PEER_EVENT_WAIT = 10
"""Maximum time to wait for peer events"""

MAX_EVENT_WAIT = 10
"""Maximum time to wait for events"""


EXPECTED_SENDER_EVENTS_BASE: tuple[SenderEventName, ...] = (
    "source-name",
    "source-url",
    "audio-present",
    "audio-codec",
    "audio-channels",
    "audio-sample-rate",
    "video-present",
    "video-codec",
    "video-resolution",
    "video-frame-rate",
    "video-frame-type",
    "video-has-alpha",
    "video-color-primaries",
    "video-transfer-function",
    "video-matrix-coefficients",
    "sdk-version",
)
"""Minimal event names expected from a running sender"""

EXPECTED_RECEIVER_EVENTS_BASE: tuple[ReceiverEventName, ...] = (
    "source-url",
    "source-name",
    "connection-state",
    "sdk-version",
)
"""Minimal event names expected from a running receiver"""

def get_expected_receiver_event_value(
    event_name: ReceiverEventName,
    peer: DiscoveredReceiver,
    dummy_receiver: DummyAsyncReceiver,
) -> str | None:
    """Return expected value for a receiver event

    If the event has a known value, return it. Otherwise None.
    """
    if event_name == "source-url":
        if not dummy_receiver.source:
            return ''
        return None
    elif event_name == "source-name":
        if dummy_receiver.source:
            return dummy_receiver.source.stream_name
        return ''
    elif event_name == "connection-state":
        return "connected" if dummy_receiver.connected else "disconnected"
    elif event_name == "sdk-version":
        # NDI version string is like "NDI SDK LINUX 12:51:52 Apr 13 2026 6.3.2.0"
        version_string = get_ndi_version()
        return version_string.split()[-1]
    return None


def get_expected_sender_event_value(
    event_name: SenderEventName,
    peer: DiscoveredSender,
    dummy_sender: DummyAsyncSender,
    num_receivers: int
) -> str | None:
    """Return expected value for a sender event

    If the event has a known value, return it. Otherwise None.
    """
    video_frame = dummy_sender.video_frame
    audio_frame = dummy_sender.audio_frame
    if event_name == "source-name":
        return peer.name
    elif event_name == "connection-state":
        return "connected" if num_receivers > 0 else "disconnected"
    elif event_name == "connected-receivers":
        return str(num_receivers)
    elif event_name == "audio-present":
        return "true"
    elif event_name == "audio-codec":
        return "pcm"
    elif event_name == "audio-channels":
        return str(audio_frame.num_channels)
    elif event_name == "audio-sample-rate":
        return str(audio_frame.sample_rate)
    elif event_name == "video-present":
        return "true"
    elif event_name == "video-resolution":
        return f"{video_frame.xres}x{video_frame.yres}"
    elif event_name == "video-frame-rate":
        fr = video_frame.get_frame_rate()
        return f"{fr.numerator}/{fr.denominator}"
    elif event_name == "video-frame-type":
        return "progressive"
    elif event_name == "video-has-alpha":
        fourcc = video_frame.get_fourcc()
        fourcc_with_alpha = (FourCC.UYVA, FourCC.RGBA, FourCC.BGRA, FourCC.PA16)
        return "true" if fourcc in fourcc_with_alpha else "false"
    elif event_name == "sdk-version":
        # NDI version string is like "NDI SDK LINUX 12:51:52 Apr 13 2026 6.3.2.0"
        version_string = get_ndi_version()
        return version_string.split()[-1]
    return None


async def wait_for_peer_event(
    listener: AsyncListenerBase[DiscoveredPeerT, ListenerEventT],
    event_name: ListenerEventName,
    peer_uuid: bytes | None = None,
    stream_name: str | None = None
) -> DiscoveredPeerT:
    """Wait for a specific peer event and return the peer

    Arguments:
        listener: The async listener
        event_name: The event to wait for
        peer_uuid: Optional peer UUID to match
        stream_name: Optional stream name to match
    """
    async with asyncio.timeout(MAX_PEER_EVENT_WAIT):
        while True:
            peer_event = await listener.wait_for_peer_event()
            assert peer_event is not None
            ev_name, peer = peer_event
            if peer_uuid is not None and peer.uuid != peer_uuid:
                continue
            if stream_name is not None and peer.stream_name != stream_name:
                continue
            if ev_name == event_name:
                return peer


@pytest.mark.asyncio
async def test_send_listener(
    discovery_server: HostAddress,
    dummy_async_sender: DummyAsyncSender
) -> None:
    """Test send listener detection and removal
    """
    listener = AsyncSendListener(
        url_address=discovery_server.url_address
    )
    async with listener:
        async with dummy_async_sender:
            peer = await wait_for_peer_event(listener, "added", stream_name=dummy_async_sender.name)
            peer_uuid = peer.uuid
        removed_peer = await wait_for_peer_event(listener, "removed", peer_uuid)
        assert removed_peer.uuid == peer_uuid


@pytest.mark.asyncio
async def test_send_listener_with_sender_first(
    discovery_server: HostAddress,
    dummy_async_sender: DummyAsyncSender
) -> None:
    """Test send listener with sender opened first
    """
    listener = AsyncSendListener(
        url_address=discovery_server.url_address
    )
    await dummy_async_sender.open()
    try:
        async with listener:
            peer = await wait_for_peer_event(listener, "added", stream_name=dummy_async_sender.name)
            peer_uuid = peer.uuid

            await dummy_async_sender.close()
            removed_peer = await wait_for_peer_event(listener, "removed", peer_uuid)
            assert removed_peer.uuid == peer_uuid
    finally:
        await dummy_async_sender.close()


@pytest.mark.asyncio
async def test_send_listener_events(
    discovery_server: HostAddress,
    dummy_async_sender: DummyAsyncSender
) -> None:
    """Test send listener events
    """
    listener = AsyncSendListener(
        url_address=discovery_server.url_address
    )
    async with listener, dummy_async_sender:
        peer = await wait_for_peer_event(listener, "added", stream_name=dummy_async_sender.name)
        peer_uuid = peer.uuid
        received_event_names: set[SenderEventName] = set()
        received_events: set[ListenerEvent[SenderEventName]] = set()
        incorrect_events: dict[SenderEventName, list[ListenerEvent[SenderEventName]]] = {}
        try:
            async with asyncio.timeout(MAX_EVENT_WAIT):
                async for event in listener.listener_events():
                    if event.uuid != peer_uuid:
                        incorrect_events.setdefault(event.name, []).append(event)
                        continue
                    peer = listener[event.uuid]
                    expected_value = get_expected_sender_event_value(
                        event_name=event.name,
                        peer=peer,
                        dummy_sender=dummy_async_sender,
                        num_receivers=0,
                    )
                    if expected_value is not None and expected_value != event.value:
                        incorrect_events.setdefault(event.name, []).append(event)
                        continue
                    received_event_names.add(event.name)
                    received_events.add(event)
                    if received_event_names >= set(EXPECTED_SENDER_EVENTS_BASE):
                        break
        except TimeoutError:
            # This is allowed to pass through since `received_event_names` is
            # checked below.
            print(f"Timeout waiting for events: {incorrect_events=}")
        assert received_event_names >= set(EXPECTED_SENDER_EVENTS_BASE)



@pytest.mark.asyncio
async def test_recv_listener(
    discovery_server: HostAddress,
    dummy_async_receiver: DummyAsyncReceiver
) -> None:
    """Test recv listener detection and removal
    """
    listener = AsyncRecvListener(
        url_address=discovery_server.url_address
    )
    async with listener:
        async with dummy_async_receiver:
            peer = await wait_for_peer_event(listener, "added", stream_name=dummy_async_receiver.name)
            peer_uuid = peer.uuid
        removed_peer = await wait_for_peer_event(listener, "removed", peer_uuid)
        assert removed_peer.uuid == peer_uuid



@pytest.mark.asyncio
@pytest.mark.skipif(sys.platform == "win32", reason="Skipped on Windows")
async def test_recv_listener_events(
    discovery_server: HostAddress,
    dummy_async_receiver: DummyAsyncReceiver
) -> None:
    """Test recv listener events
    """
    listener = AsyncRecvListener(
        url_address=discovery_server.url_address
    )
    async with listener, dummy_async_receiver:
        peer = await wait_for_peer_event(listener, "added", stream_name=dummy_async_receiver.name)
        peer_uuid = peer.uuid
        received_event_names: set[ReceiverEventName] = set()
        received_events: set[ListenerEvent[ReceiverEventName]] = set()
        incorrect_events: dict[ReceiverEventName, list[ListenerEvent[ReceiverEventName]]] = {}
        try:
            async with asyncio.timeout(MAX_EVENT_WAIT):
                async for event in listener.listener_events():
                    if event.uuid != peer_uuid:
                        incorrect_events.setdefault(event.name, []).append(event)
                        continue
                    peer = listener[event.uuid]
                    expected_value = get_expected_receiver_event_value(
                        event_name=event.name,
                        peer=peer,
                        dummy_receiver=dummy_async_receiver,
                    )
                    if expected_value is not None and event.value != expected_value:
                        incorrect_events.setdefault(event.name, []).append(event)
                        continue
                    received_event_names.add(event.name)
                    received_events.add(event)
                    if received_event_names >= set(EXPECTED_RECEIVER_EVENTS_BASE):
                        break
        except TimeoutError:
            # This is allowed to pass through since `received_event_names` is
            # checked below.
            print(f"Timeout waiting for events: {incorrect_events=}")
        assert received_event_names >= set(EXPECTED_RECEIVER_EVENTS_BASE)
