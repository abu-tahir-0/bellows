import asyncio
import signal
import threading
from unittest.mock import AsyncMock, MagicMock

from click.testing import CliRunner
import pytest

import bellows.cli
from bellows.cli import util
from bellows.cli.main import main

# Just being able to import is a small test..


@pytest.fixture
def py314_event_loop(monkeypatch):
    """Emulate Python 3.14, where `asyncio.get_event_loop()` raises if no loop runs."""

    def get_event_loop():
        try:
            return asyncio.get_running_loop()
        except RuntimeError:
            raise RuntimeError(
                "There is no current event loop in thread %r."
                % threading.current_thread().name
            ) from None

    monkeypatch.setattr(asyncio, "get_event_loop", get_event_loop)


def make_context():
    ctx = MagicMock()
    ctx.obj = {
        "device": "/dev/null",
        "baudrate": 57600,
        "flow_control": None,
        "database_file": "test.db",
    }
    return ctx


def test_background_wrapper_without_current_event_loop(py314_event_loop):
    calls = []

    async def command():
        calls.append(asyncio.get_running_loop())

    util.background(command)()

    assert len(calls) == 1


def test_background_command(py314_event_loop):
    runner = CliRunner()
    result = runner.invoke(main, ["-d", "/dev/null", "backup"])

    assert result.exit_code == 0, result.output
    assert "The bellows backup/restore command set has been removed." in result.output


def test_app_wrapper_without_current_event_loop(py314_event_loop, monkeypatch):
    app = MagicMock()
    app.shutdown = AsyncMock()
    setup_application = AsyncMock(return_value=app)
    monkeypatch.setattr(util, "setup_application", setup_application)

    ctx = make_context()
    calls = []

    async def command(ctx):
        calls.append(ctx.obj["app"])

    util.app(command)(ctx)

    assert calls == [app]
    setup_application.assert_awaited_once()
    app.shutdown.assert_awaited_once()


def test_devices_command(py314_event_loop, tmp_path):
    database = tmp_path / "app.db"
    database.touch()

    runner = CliRunner()
    result = runner.invoke(main, ["-d", "/dev/null", "devices", "-D", str(database)])

    assert result.exit_code == 0, result.output


@pytest.mark.parametrize(
    ("command", "start_name", "stop_name"),
    [
        ("tone", "mfglibStartTone", "mfglibStopTone"),
        ("stream", "mfglibStartStream", "mfglibStopStream"),
    ],
)
def test_mfglib_command_cleanup_on_interrupt(
    py314_event_loop, monkeypatch, command, start_name, stop_name
):
    ezsp = MagicMock()
    ezsp.mfglibStart = AsyncMock(return_value=[0])
    ezsp.mfglibSetChannel = AsyncMock(return_value=[0])
    ezsp.mfglibSetPower = AsyncMock(return_value=[0])
    setattr(ezsp, stop_name, AsyncMock())
    ezsp.mfglibEnd = AsyncMock()
    ezsp.disconnect = AsyncMock()

    async def start(*args):
        # Interrupt the command while it is sleeping
        asyncio.get_running_loop().call_later(0, signal.raise_signal, signal.SIGINT)
        return [0]

    setattr(ezsp, start_name, AsyncMock(side_effect=start))
    monkeypatch.setattr(util, "setup", AsyncMock(return_value=ezsp))

    runner = CliRunner()
    result = runner.invoke(main, ["-d", "/dev/null", command, "-c", "15", "-p", "0"])

    assert result.exit_code == 0, result.output
    assert "Started transmitting" in result.output
    assert "Streamed on channel 15 for" in result.output
    getattr(ezsp, stop_name).assert_awaited_once()
    ezsp.mfglibEnd.assert_awaited_once()
    ezsp.disconnect.assert_awaited_once()
