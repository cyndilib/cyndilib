from typing import NamedTuple

import pytest

from cyndilib.discovery.types import DiscoveredReceiver, DiscoveredSender


class PeerName(NamedTuple):
    name: str
    host: str
    stream: str


@pytest.fixture(params=[
    PeerName("Host-A (Stream A)", "Host-A", "Stream A"),
    PeerName("Host-B (Stream (B))", "Host-B", "Stream (B)"),
    PeerName("Host-C ((Stream C))", "Host-C", "(Stream C)"),
    PeerName("Host-D ((Stream) D)", "Host-D", "(Stream) D"),
])
def peer_name(request: pytest.FixtureRequest) -> PeerName:
    return request.param



def test_peer_name_parsing(peer_name: PeerName):
    sender = DiscoveredSender(
        name=peer_name.name,
        uuid=b'',
        address='',
        metadata='',
        port=0,
        groups=[],
        events_subscribed=False,
    )
    receiver = DiscoveredReceiver(
        name=peer_name.name,
        uuid=b'',
        input_uuid=b'',
        input_name='',
        address='',
        stream_types=(),
        commands=(),
        events_subscribed=False,
    )

    assert sender.host_name == receiver.host_name == peer_name.host
    assert sender.stream_name == receiver.stream_name == peer_name.stream
