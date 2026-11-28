import asyncio
import gc
import shlex
import subprocess
import tempfile
from collections.abc import AsyncGenerator
from fractions import Fraction
from typing import NamedTuple

import numpy as np
import pytest
import pytest_asyncio

from cyndilib import (
    AudioSendFrame,
    FourCC,
    Receiver,
    RecvBandwidth,
    RecvColorFormat,
    Sender,
    Source,
    VideoSendFrame,
)
from cyndilib.discovery.run_server import get_run_server_path


class HostAddress(NamedTuple):
    """Host and port address
    """
    host: str
    """Host IP"""
    port: int
    """Port number"""
    @property
    def url_address(self) -> str:
        """Host and port formatted as string
        """
        return f"{self.host}:{self.port}"



@pytest.fixture
def discovery_server_address(unused_tcp_port: int) -> HostAddress:
    """A unique discovery server address per test
    """
    return HostAddress("127.0.0.1", unused_tcp_port)



@pytest_asyncio.fixture
async def discovery_server(
    discovery_server_address: HostAddress
) -> AsyncGenerator[HostAddress, None]:
    """A running discovery server with a unique address per test

    Returns the server address
    """
    host, port = discovery_server_address
    cmd = get_run_server_path()
    cmd_str = f"-bind {host} -port {port}"
    with tempfile.TemporaryFile() as stderr:
        proc = await asyncio.create_subprocess_exec(
            str(cmd), *shlex.split(cmd_str),
            stdout=subprocess.PIPE,
            stderr=stderr,
        )
        try:
            assert proc.stdout is not None
            async with asyncio.timeout(10):
                while True:
                    line = await proc.stdout.readline()
                    if not line:
                        stderr.seek(0)
                        error = stderr.read().decode(errors="replace").strip()
                        raise RuntimeError(
                            f"Discovery server closed stdout before startup: {error}"
                        )
                    print(line)
                    if b"Running server on port: " in line:
                        break
            yield discovery_server_address
        finally:
            if proc.returncode is None:
                try:
                    proc.terminate()
                except ProcessLookupError:
                    pass
            await proc.wait()



@pytest.fixture
def ndi_group(request: pytest.FixtureRequest, worker_id: str) -> str:
    """A unique NDI group per test"""
    name = request.node.nodeid.split('::')[-1]
    return f"group_{worker_id}_{name}"

@pytest.fixture
def sender_name(request: pytest.FixtureRequest, worker_id: str) -> str:
    """A unique sender name per test"""
    name = request.node.nodeid.split('::')[-1]
    return f"sender_{worker_id}_{name}"


@pytest.fixture
def receiver_name(request: pytest.FixtureRequest, worker_id: str) -> str:
    """A unique receiver name per test"""
    name = request.node.nodeid.split('::')[-1]
    return f"receiver_{worker_id}_{name}"



class DummyAsyncSender:
    """A Sender for use in async tests

    This repeatedly sends blank video and audio frames so the SDK can detect it.

    Arguments:
        name: sender name
        server: The address of the discovery server to use
        group: NDI group to use
    """
    MAX_STARTUP_WAIT = 10
    """Maximum time to wait for startup"""
    def __init__(self, name: str, server: HostAddress, group: str) -> None:
        self.name = name
        self.server = server
        self.group = group
        self.video_frames_sent = 0
        self.audio_frames_sent = 0
        self._running = False
        self._send_task: asyncio.Task|None = None
        self.ready_event = asyncio.Event()

        w, h = 640, 360
        cw, ch = w >> 1, h
        n = w*h + (cw*ch * 2)
        video_data = np.zeros(n, dtype=np.uint8)

        # Set UV to default values
        video_data[0::2] = 128
        # Set Y to black
        video_data[1::2] = 16
        self.video_data = video_data
        self.audio_data = np.zeros((2, 1600), dtype=np.float32)

        vf = self.video_frame = VideoSendFrame()
        vf.set_resolution(w, h)
        vf.set_frame_rate(Fraction(30, 1))
        vf.set_fourcc(FourCC.UYVY)

        vf_buffer_size = vf.get_data_size()
        assert vf_buffer_size == video_data.size

        af = self.audio_frame = AudioSendFrame()
        af.sample_rate = 48000
        af.num_channels = 2
        af.set_max_num_samples(1600)

        self.sender = Sender(
            self.name,
            ndi_groups=self.group,
            discovery={
                "enabled": True,
                "url_address": server.url_address,
                "use_default_url_address": False,
            },
        )
        self.sender.set_video_frame(vf)
        self.sender.set_audio_frame(af)

    async def _send_loop(self):
        with self.sender:
            while True:
                if not self._running:
                    break
                await asyncio.to_thread(
                    self.sender.write_video_and_audio,
                    self.video_data,
                    self.audio_data
                )
                self.video_frames_sent += 1
                self.audio_frames_sent += 1
                if self.video_frames_sent == 2:
                    self.ready_event.set()

    async def open(self) -> None:
        """Open the sender and begin sending frames

        The :attr:`ready_event` will be set once two frames have been sent.
        This allows tests to wait until the sender is ready.
        """
        if self._running:
            return
        assert self._send_task is None
        self._running = True
        self._send_task = asyncio.create_task(self._send_loop())
        try:
            async with asyncio.timeout(self.MAX_STARTUP_WAIT):
                await self.ready_event.wait()
        except TimeoutError:
            self._running = False
            t = self._send_task
            self._send_task = None
            async with asyncio.timeout(1):
                await t
            raise

    async def close(self) -> None:
        """Stop sending and close the sender
        """
        if not self._running:
            return
        self._running = False
        t = self._send_task
        self._send_task = None
        if t:
            await t
        self.ready_event.clear()

    async def __aenter__(self):
        await self.open()
        return self

    async def __aexit__(self, exc_type, exc, tb):
        await self.close()


@pytest.fixture
def dummy_async_sender(
    discovery_server_address: HostAddress,
    sender_name: str,
    ndi_group: str
) -> DummyAsyncSender:
    """A dummy async sender for tests"""
    return DummyAsyncSender(
        name=sender_name,
        server=discovery_server_address,
        group=ndi_group,
    )




class DummyAsyncReceiver:
    def __init__(self, name: str, server: HostAddress, group: str) -> None:
        self.name = name
        self.server = server
        self.group = group
        self.receiver: Receiver | None = None
        self.source: Source | None = None

    @property
    def connected(self) -> bool:
        return self.receiver.is_connected() if self.receiver else False

    async def open(self):
        self.receiver = Receiver(
            recv_name=self.name,
            color_format=RecvColorFormat.UYVY_RGBA,
            bandwidth=RecvBandwidth.highest,
            discovery={
                "enabled": True,
                "allow_monitoring": True,
                "url_address": self.server.url_address,
                "use_default_url_address": False,
            },
        )

    async def close(self):
        self.receiver = None
        gc.collect()

    async def __aenter__(self):
        await self.open()
        return self

    async def __aexit__(self, exc_type, exc, tb):
        await self.close()




@pytest.fixture
def dummy_async_receiver(
    discovery_server_address: HostAddress,
    receiver_name: str,
    ndi_group: str
) -> DummyAsyncReceiver:
    return DummyAsyncReceiver(
        name=receiver_name,
        server=discovery_server_address,
        group=ndi_group,
    )
