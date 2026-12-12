from __future__ import annotations

import sys
import time
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from .conftest import DummyReceiver, DummySender, HostAddress

from cyndilib import FourCC, get_ndi_version
from cyndilib.discovery import RecvListener, SendListener
from cyndilib.discovery.types import (
    DiscoveredReceiver,
    DiscoveredSender,
    ListenerEventName,
)

pytestmark = pytest.mark.xdist_group(name="discovery-server")

MAX_PEER_EVENT_WAIT = 10
MAX_EVENT_WAIT = 10

EXPECTED_SENDER_EVENTS_BASE = (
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

EXPECTED_RECEIVER_EVENTS_BASE = (
    "source-url",
    "source-name",
    "connection-state",
    "sdk-version",
)


def wait_for_peer_event(
    listener: SendListener | RecvListener,
    event_name: ListenerEventName,
    peer_uuid: bytes | None = None,
    stream_name: str | None = None,
):
    deadline = time.monotonic() + MAX_PEER_EVENT_WAIT
    while time.monotonic() < deadline:
        if not listener.wait_for_peer_change(0.2):
            continue
        for event, peer in listener.get_peers(return_events=True):
            if peer_uuid is not None and peer.uuid != peer_uuid:
                continue
            if stream_name is not None and peer.stream_name != stream_name:
                continue
            if event == event_name:
                return peer
    raise TimeoutError(f"Timed out waiting for peer event {event_name}")


def get_expected_sender_event_value(
    event_name: str,
    peer: DiscoveredSender,
    dummy_sender: DummySender,
    num_receivers: int,
) -> str | None:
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
        return str(dummy_sender.audio_frame.num_channels)
    elif event_name == "audio-sample-rate":
        return str(dummy_sender.audio_frame.sample_rate)
    elif event_name == "video-present":
        return "true"
    elif event_name == "video-resolution":
        return f"{dummy_sender.video_frame.xres}x{dummy_sender.video_frame.yres}"
    elif event_name == "video-frame-rate":
        frame_rate = dummy_sender.video_frame.get_frame_rate()
        return f"{frame_rate.numerator}/{frame_rate.denominator}"
    elif event_name == "video-frame-type":
        return "progressive"
    elif event_name == "video-has-alpha":
        fourcc = dummy_sender.video_frame.get_fourcc()
        alpha_formats = (FourCC.UYVA, FourCC.RGBA, FourCC.BGRA, FourCC.PA16)
        return "true" if fourcc in alpha_formats else "false"
    elif event_name == "sdk-version":
        return get_ndi_version().split()[-1]
    return None


def get_expected_receiver_event_value(
    event_name: str,
    peer: DiscoveredReceiver,
    dummy_receiver: DummyReceiver,
) -> str | None:
    if event_name in ("source-url", "source-name"):
        return ""
    elif event_name == "connection-state":
        return "connected" if dummy_receiver.connected else "disconnected"
    elif event_name == "sdk-version":
        return get_ndi_version().split()[-1]
    return None


def test_send_listener(
    discovery_server: HostAddress,
    dummy_sender: DummySender,
) -> None:
    listener = SendListener(url_address=discovery_server.url_address)
    with listener:
        with dummy_sender:
            peer = wait_for_peer_event(
                listener,
                "added",
                stream_name=dummy_sender.name,
            )
            peer_uuid = peer.uuid
        removed_peer = wait_for_peer_event(listener, "removed", peer_uuid)
        assert removed_peer.uuid == peer_uuid


def test_send_listener_with_sender_first(
    discovery_server: HostAddress,
    dummy_sender: DummySender,
) -> None:
    listener = SendListener(url_address=discovery_server.url_address)
    dummy_sender.open()
    try:
        with listener:
            peer = wait_for_peer_event(
                listener,
                "added",
                stream_name=dummy_sender.name,
            )
            peer_uuid = peer.uuid

            dummy_sender.close()
            removed_peer = wait_for_peer_event(listener, "removed", peer_uuid)
            assert removed_peer.uuid == peer_uuid
    finally:
        dummy_sender.close()


def test_send_listener_events(
    discovery_server: HostAddress,
    dummy_sender: DummySender,
) -> None:
    listener = SendListener(url_address=discovery_server.url_address)
    with listener, dummy_sender:
        peer = wait_for_peer_event(
            listener,
            "added",
            stream_name=dummy_sender.name,
        )
        peer_uuid = peer.uuid
        received_event_names = set()
        incorrect_events = {}
        deadline = time.monotonic() + MAX_EVENT_WAIT
        while time.monotonic() < deadline:
            for event_peer, event in listener.get_events(0.2):
                if event.uuid != peer_uuid:
                    incorrect_events.setdefault(event.name, []).append(event)
                    continue
                peer = listener[event.uuid]
                expected_value = get_expected_sender_event_value(
                    event_name=event.name,
                    peer=peer,
                    dummy_sender=dummy_sender,
                    num_receivers=0,
                )
                if expected_value is not None and expected_value != event.value:
                    incorrect_events.setdefault(event.name, []).append(event)
                    continue
                received_event_names.add(event.name)
                if received_event_names >= set(EXPECTED_SENDER_EVENTS_BASE):
                    break
            if received_event_names >= set(EXPECTED_SENDER_EVENTS_BASE):
                break
        assert received_event_names >= set(EXPECTED_SENDER_EVENTS_BASE)


def test_recv_listener(
    discovery_server: HostAddress,
    dummy_receiver: DummyReceiver,
) -> None:
    listener = RecvListener(url_address=discovery_server.url_address)
    with listener:
        with dummy_receiver:
            peer = wait_for_peer_event(
                listener,
                "added",
                stream_name=dummy_receiver.name,
            )
            peer_uuid = peer.uuid
        removed_peer = wait_for_peer_event(listener, "removed", peer_uuid)
        assert removed_peer.uuid == peer_uuid


@pytest.mark.skipif(sys.platform == "win32", reason="Skipped on Windows")
def test_recv_listener_events(
    discovery_server: HostAddress,
    dummy_receiver: DummyReceiver,
) -> None:
    listener = RecvListener(url_address=discovery_server.url_address)
    with listener, dummy_receiver:
        peer = wait_for_peer_event(
            listener,
            "added",
            stream_name=dummy_receiver.name,
        )
        peer_uuid = peer.uuid
        received_event_names = set()
        incorrect_events = {}
        deadline = time.monotonic() + MAX_EVENT_WAIT
        while time.monotonic() < deadline:
            for event_peer, event in listener.get_events(0.2):
                if event.uuid != peer_uuid:
                    incorrect_events.setdefault(event.name, []).append(event)
                    continue
                peer = listener[event.uuid]
                expected_value = get_expected_receiver_event_value(
                    event_name=event.name,
                    peer=peer,
                    dummy_receiver=dummy_receiver,
                )
                if expected_value is not None and event.value != expected_value:
                    incorrect_events.setdefault(event.name, []).append(event)
                    continue
                received_event_names.add(event.name)
                if received_event_names >= set(EXPECTED_RECEIVER_EVENTS_BASE):
                    break
            if received_event_names >= set(EXPECTED_RECEIVER_EVENTS_BASE):
                break
        assert received_event_names >= set(EXPECTED_RECEIVER_EVENTS_BASE)
