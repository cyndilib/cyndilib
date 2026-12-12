from __future__ import annotations

import asyncio
import gc
import queue
import shlex
import socket
import subprocess
import tempfile
import threading
import time
from collections.abc import AsyncGenerator
from fractions import Fraction
from typing import BinaryIO, NamedTuple, Self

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

SERVER_STARTUP_TIMEOUT = 10


class HostAddress(NamedTuple):
    host: str
    port: int

    @property
    def url_address(self) -> str:
        return f"{self.host}:{self.port}"


@pytest.fixture
def discovery_server_address() -> HostAddress:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    return HostAddress("127.0.0.1", port)


@pytest.fixture
def discovery_server(discovery_server_address: HostAddress):
    """Run a discovery server directly in a subprocess."""
    with tempfile.TemporaryFile() as stderr:
        proc: subprocess.Popen | None = None
        reader: threading.Thread | None = None
        try:
            proc = subprocess.Popen(
                [
                    str(get_run_server_path()),
                    "-bind",
                    discovery_server_address.host,
                    "-port",
                    str(discovery_server_address.port),
                ],
                stdout=subprocess.PIPE,
                stderr=stderr,
            )
            if proc.stdout is None:
                raise RuntimeError("Discovery server stdout was not captured")
            lines: queue.Queue[bytes | None] = queue.Queue()

            def read_stdout(stdout: BinaryIO) -> None:
                try:
                    for line in stdout:
                        lines.put(line)
                finally:
                    lines.put(None)

            reader = threading.Thread(
                target=read_stdout,
                args=(proc.stdout,),
                name="DiscoveryServerStdout",
                daemon=True,
            )
            reader.start()

            deadline = time.monotonic() + SERVER_STARTUP_TIMEOUT
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError(
                        f"Discovery server did not start within "
                        f"{SERVER_STARTUP_TIMEOUT} seconds"
                    )
                try:
                    line = lines.get(timeout=remaining)
                except queue.Empty as exc:
                    raise TimeoutError(
                        f"Discovery server did not start within "
                        f"{SERVER_STARTUP_TIMEOUT} seconds"
                    ) from exc
                if line is None:
                    stderr.seek(0)
                    error = stderr.read().decode(errors="replace").strip()
                    raise RuntimeError(
                        f"Discovery server exited during startup: {error}"
                    )
                if b"Running server on port: " in line:
                    break

            yield discovery_server_address
        finally:
            if proc is not None:
                if proc.poll() is None:
                    try:
                        proc.terminate()
                    except ProcessLookupError:
                        pass
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=5)
                if proc.stdout is not None:
                    proc.stdout.close()
                if reader is not None:
                    reader.join(timeout=5)


@pytest.fixture
def ndi_group(request: pytest.FixtureRequest, worker_id: str) -> str:
    name = request.node.nodeid.split("::")[-1]
    return f"group_{worker_id}_{name}"


@pytest.fixture
def sender_name(request: pytest.FixtureRequest, worker_id: str) -> str:
    name = request.node.nodeid.split("::")[-1]
    return f"sender_{worker_id}_{name}"


@pytest.fixture
def receiver_name(request: pytest.FixtureRequest, worker_id: str) -> str:
    name = request.node.nodeid.split("::")[-1]
    return f"receiver_{worker_id}_{name}"


class DummySender:
    MAX_STARTUP_WAIT = 10

    def __init__(self, name: str, server: HostAddress, group: str) -> None:
        self.name = name
        self.server = server
        self.group = group
        self.video_frames_sent = 0
        self.audio_frames_sent = 0
        self._running = False
        self._thread: threading.Thread | None = None
        self.ready_event = threading.Event()
        self._thread_error: BaseException | None = None

        width, height = 640, 360
        chroma_width, chroma_height = width >> 1, height
        video_data = np.zeros(
            width * height + chroma_width * chroma_height * 2,
            dtype=np.uint8,
        )
        video_data[0::2] = 128
        video_data[1::2] = 16
        self.video_data = video_data
        self.audio_data = np.zeros((2, 1600), dtype=np.float32)

        self.video_frame = VideoSendFrame()
        self.video_frame.set_resolution(width, height)
        self.video_frame.set_frame_rate(Fraction(30, 1))
        self.video_frame.set_fourcc(FourCC.UYVY)
        assert self.video_frame.get_data_size() == video_data.size

        self.audio_frame = AudioSendFrame()
        self.audio_frame.sample_rate = 48000
        self.audio_frame.num_channels = 2
        self.audio_frame.set_max_num_samples(1600)

        self.sender = Sender(
            self.name,
            ndi_groups=self.group,
            discovery={
                "enabled": True,
                "url_address": server.url_address,
                "use_default_url_address": False,
            },
        )
        self.sender.set_video_frame(self.video_frame)
        self.sender.set_audio_frame(self.audio_frame)

    def _send_loop(self) -> None:
        try:
            with self.sender:
                while self._running:
                    self.sender.write_video_and_audio(
                        self.video_data,
                        self.audio_data,
                    )
                    self.video_frames_sent += 1
                    self.audio_frames_sent += 1
                    if self.video_frames_sent == 2:
                        self.ready_event.set()
                    time.sleep(1 / 30)
        except Exception as exc:  # noqa: BLE001
            self._thread_error = exc
            self.ready_event.set()

    def open(self) -> None:
        if self._running:
            return
        assert self._thread is None
        self._running = True
        self._thread = threading.Thread(
            target=self._send_loop,
            name=f"DummySender-{self.name}",
            daemon=True,
        )
        self._thread.start()
        if not self.ready_event.wait(self.MAX_STARTUP_WAIT):
            self.close()
            raise TimeoutError("Dummy sender did not start")
        if self._thread_error is not None:
            raise self._thread_error

    def close(self) -> None:
        if not self._running:
            return
        self._running = False
        thread, self._thread = self._thread, None
        if thread is not None:
            thread.join(timeout=5)
            if thread.is_alive():
                raise RuntimeError("Dummy sender thread did not stop")
        self.ready_event.clear()
        if self._thread_error is not None:
            raise self._thread_error

    def __enter__(self) -> Self:
        self.open()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()


@pytest.fixture
def dummy_sender(
    discovery_server_address: HostAddress,
    sender_name: str,
    ndi_group: str,
) -> DummySender:
    return DummySender(
        name=sender_name,
        server=discovery_server_address,
        group=ndi_group,
    )


class DummyReceiver:
    def __init__(self, name: str, server: HostAddress, group: str) -> None:
        self.name = name
        self.server = server
        self.group = group
        self.receiver: Receiver | None = None

    @property
    def connected(self) -> bool:
        return self.receiver.is_connected() if self.receiver else False

    def open(self) -> None:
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

    def close(self) -> None:
        self.receiver = None
        gc.collect()

    def __enter__(self) -> Self:
        self.open()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()


@pytest.fixture
def dummy_receiver(
    discovery_server_address: HostAddress,
    receiver_name: str,
    ndi_group: str,
) -> DummyReceiver:
    return DummyReceiver(
        name=receiver_name,
        server=discovery_server_address,
        group=ndi_group,
    )


@pytest_asyncio.fixture
async def discovery_server_async(
    discovery_server_address: HostAddress,
) -> AsyncGenerator[HostAddress, None]:
    """Run the discovery server for async listener tests."""
    host, port = discovery_server_address
    cmd = get_run_server_path()
    cmd_str = f"-bind {host} -port {port}"
    with tempfile.TemporaryFile() as stderr:
        proc = await asyncio.create_subprocess_exec(
            str(cmd),
            *shlex.split(cmd_str),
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


class DummyAsyncSender:
    """A Sender for use in async discovery listener tests."""

    MAX_STARTUP_WAIT = 10

    def __init__(self, name: str, server: HostAddress, group: str) -> None:
        self.name = name
        self.server = server
        self.group = group
        self.video_frames_sent = 0
        self.audio_frames_sent = 0
        self._running = False
        self._send_task: asyncio.Task | None = None
        self.ready_event = asyncio.Event()

        width, height = 640, 360
        chroma_width, chroma_height = width >> 1, height
        video_data = np.zeros(
            width * height + (chroma_width * chroma_height * 2),
            dtype=np.uint8,
        )
        video_data[0::2] = 128
        video_data[1::2] = 16
        self.video_data = video_data
        self.audio_data = np.zeros((2, 1600), dtype=np.float32)

        vf = self.video_frame = VideoSendFrame()
        vf.set_resolution(width, height)
        vf.set_frame_rate(Fraction(30, 1))
        vf.set_fourcc(FourCC.UYVY)
        assert vf.get_data_size() == video_data.size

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

    async def _send_loop(self) -> None:
        with self.sender:
            while self._running:
                await asyncio.to_thread(
                    self.sender.write_video_and_audio,
                    self.video_data,
                    self.audio_data,
                )
                self.video_frames_sent += 1
                self.audio_frames_sent += 1
                if self.video_frames_sent == 2:
                    self.ready_event.set()

    async def open(self) -> None:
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
            task, self._send_task = self._send_task, None
            if task is not None:
                await task
            raise

    async def close(self) -> None:
        if not self._running:
            return
        self._running = False
        task, self._send_task = self._send_task, None
        if task is not None:
            await task
        self.ready_event.clear()

    async def __aenter__(self) -> Self:
        await self.open()
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        await self.close()


@pytest.fixture
def dummy_async_sender(
    discovery_server_address: HostAddress,
    sender_name: str,
    ndi_group: str,
) -> DummyAsyncSender:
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

    async def open(self) -> None:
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

    async def close(self) -> None:
        self.receiver = None
        gc.collect()

    async def __aenter__(self) -> Self:
        await self.open()
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        await self.close()


@pytest.fixture
def dummy_async_receiver(
    discovery_server_address: HostAddress,
    receiver_name: str,
    ndi_group: str,
) -> DummyAsyncReceiver:
    return DummyAsyncReceiver(
        name=receiver_name,
        server=discovery_server_address,
        group=ndi_group,
    )
