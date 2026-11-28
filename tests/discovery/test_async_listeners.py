from __future__ import annotations

import asyncio
import sys
import warnings
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from conftest import DummyAsyncReceiver, DummyAsyncSender, HostAddress

from cyndilib import FourCC, get_ndi_version
from cyndilib.discovery import AsyncRecvListener, AsyncSendListener
from cyndilib.discovery.events.types import ReceiverEventName, SenderEventName
from cyndilib.discovery.types import DiscoveredReceiver, DiscoveredSender, ListenerEvent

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
            async with asyncio.timeout(MAX_PEER_EVENT_WAIT):
                peer_event = await listener.wait_for_peer_event()
            assert peer_event is not None
            event_name, peer = peer_event
            assert event_name == "added"
            assert peer.stream_name == dummy_async_sender.name
            peer_uuid = peer.uuid
        async with asyncio.timeout(MAX_PEER_EVENT_WAIT):
            peer_event = await listener.wait_for_peer_event()
        assert peer_event is not None
        event_name, peer = peer_event
        assert event_name == "removed"
        assert peer.uuid == peer_uuid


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
            async with asyncio.timeout(MAX_PEER_EVENT_WAIT):
                peer_event = await listener.wait_for_peer_event()
            assert peer_event is not None
            event_name, peer = peer_event
            assert event_name == "added"
            assert peer.stream_name == dummy_async_sender.name
            peer_uuid = peer.uuid

            await dummy_async_sender.close()
            async with asyncio.timeout(MAX_PEER_EVENT_WAIT):
                peer_event = await listener.wait_for_peer_event()
            assert peer_event is not None
            event_name, peer = peer_event
            assert event_name == "removed"
            assert peer.uuid == peer_uuid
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
        async with asyncio.timeout(MAX_PEER_EVENT_WAIT):
            peer_event = await listener.wait_for_peer_event()
        assert peer_event is not None
        event_name, peer = peer_event
        assert event_name == "added"
        assert peer.stream_name == dummy_async_sender.name
        peer_uuid = peer.uuid
        received_event_names: set[SenderEventName] = set()
        received_events: set[ListenerEvent[SenderEventName]] = set()
        got_video_present = False
        async with asyncio.timeout(MAX_EVENT_WAIT):
            async for event in listener.listener_events():
                assert event.uuid == peer_uuid
                received_event_names.add(event.name)
                received_events.add(event)
                peer = listener[event.uuid]
                expected_value = get_expected_sender_event_value(
                    event_name=event.name,
                    peer=peer,
                    dummy_sender=dummy_async_sender,
                    num_receivers=0,
                )
                # On certain platforms, video-present may appear first with a
                # value of "false".  Wait for it to be true.
                if event.name == "video-present":
                    got_video_present = event.value == "true"
                elif expected_value is not None and event.value != expected_value:
                    warnings.warn(
                        f"Event {event.name} expected {expected_value}, got {event.value}"
                    )
                if received_event_names >= set(EXPECTED_SENDER_EVENTS_BASE) and got_video_present:
                    break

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
            async with asyncio.timeout(MAX_PEER_EVENT_WAIT):
                peer_event = await listener.wait_for_peer_event()
            assert peer_event is not None
            event_name, peer = peer_event
            assert event_name == "added"
            assert peer.stream_name == dummy_async_receiver.name
            peer_uuid = peer.uuid
        async with asyncio.timeout(MAX_PEER_EVENT_WAIT):
            peer_event = await listener.wait_for_peer_event()
        assert peer_event is not None
        event_name, peer = peer_event
        assert event_name == "removed"
        assert peer.uuid == peer_uuid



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
        async with asyncio.timeout(MAX_PEER_EVENT_WAIT):
            peer_event = await listener.wait_for_peer_event()
        assert peer_event is not None
        event_name, peer = peer_event
        assert event_name == "added"
        assert peer.stream_name == dummy_async_receiver.name
        peer_uuid = peer.uuid
        received_event_names: set[ReceiverEventName] = set()
        received_events: set[ListenerEvent[ReceiverEventName]] = set()
        async with asyncio.timeout(MAX_EVENT_WAIT):
            async for event in listener.listener_events():
                assert event.uuid == peer_uuid
                received_event_names.add(event.name)
                received_events.add(event)
                peer = listener[event.uuid]
                expected_value = get_expected_receiver_event_value(
                    event_name=event.name,
                    peer=peer,
                    dummy_receiver=dummy_async_receiver,
                )
                if expected_value is not None and event.value != expected_value:
                    warnings.warn(
                        f"Event {event.name} expected {expected_value}, got {event.value}"
                    )
                if received_event_names >= set(EXPECTED_RECEIVER_EVENTS_BASE):
                    break
