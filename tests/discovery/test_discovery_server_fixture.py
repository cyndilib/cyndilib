from __future__ import annotations

import subprocess
import sys

import pytest

from . import conftest


def test_server_stdout_without_newline_times_out_and_cleans_up(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    create_process = subprocess.Popen
    process: subprocess.Popen | None = None

    def start_process(*args, **kwargs):
        nonlocal process
        process = create_process(
            [sys.executable, "-c", "import time; time.sleep(30)"],
            **kwargs,
        )
        return process

    monkeypatch.setattr(conftest.subprocess, "Popen", start_process)
    monkeypatch.setattr(conftest, "SERVER_STARTUP_TIMEOUT", 0.1)
    server = conftest.discovery_server.__wrapped__(
        conftest.HostAddress("127.0.0.1", 5959)
    )
    with pytest.raises(TimeoutError, match="did not start"):
        next(server)

    assert process is not None
    assert process.returncode is not None
