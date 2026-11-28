import asyncio
import sys

import pytest

from . import conftest


@pytest.mark.asyncio
@pytest.mark.parametrize("keep_running", [False, True])
async def test_server_stdout_eof_reports_error_and_cleans_up(
    monkeypatch: pytest.MonkeyPatch, keep_running: bool
) -> None:
    create_process = asyncio.create_subprocess_exec
    process = None

    async def start_process(*args, **kwargs):
        nonlocal process
        kwargs["stderr"].write(b"x" * 100000 + b" startup failure")
        kwargs["stderr"].flush()
        kwargs["stdout"] = asyncio.subprocess.DEVNULL
        code = f"import time; time.sleep({30 if keep_running else 0})"
        process = await create_process(sys.executable, "-c", code, **kwargs)
        stdout = asyncio.StreamReader()
        stdout.feed_eof()
        process.stdout = stdout
        return process

    monkeypatch.setattr(conftest.asyncio, "create_subprocess_exec", start_process)
    server = conftest.discovery_server.__wrapped__(conftest.HostAddress("127.0.0.1", 5959))
    with pytest.raises(RuntimeError, match="startup failure"):
        await asyncio.wait_for(anext(server), timeout=5)

    assert process is not None
    assert process.returncode is not None
