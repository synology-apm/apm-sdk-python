"""Integration test fixtures.

--record-mode (from pytest-recording) picks where each test runs:
    none (default)  replay the test's cassette in tests/cassettes/; skip when it is missing
    new_episodes    record against the live APM when the cassette is missing, replay otherwise
    all             record every test against the live APM, overwriting its cassette

A replay of the whole suite also fails when tests/cassettes/ holds a cassette that no test owns.
"""
from __future__ import annotations

import inspect
import os
import pathlib
from collections.abc import AsyncGenerator, Generator, Sequence

import pytest
import pytest_asyncio
from dotenv import load_dotenv

from synology_apm.sdk import APMClient
from synology_apm.sdk.exceptions import APMError
from tests.cassette_lib import _Cassette, cassette_path, install_recording, install_replay, orphan_cassettes

load_dotenv()

# Set on a test item once its call phase has run: whether that phase passed.
_CALL_PASSED = pytest.StashKey[bool]()
# Set on the config when an option such as -k left tests out of the run.
_DESELECTED = pytest.StashKey[bool]()
# Set on the config at the end of the run: the cassette files that no test owns.
_ORPHANS = pytest.StashKey[list[str]]()


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line("markers", "integration: marks tests as integration tests")


@pytest.hookimpl(wrapper=True)
def pytest_runtest_makereport(
    item: pytest.Item, call: pytest.CallInfo[None],
) -> Generator[None, pytest.TestReport, pytest.TestReport]:
    report = yield
    if report.when == "call":
        item.stash[_CALL_PASSED] = report.passed
    return report


def pytest_deselected(items: Sequence[pytest.Item]) -> None:
    if items:
        items[0].config.stash[_DESELECTED] = True


def _whole_suite_collected(session: pytest.Session) -> bool:
    """Whether the run holds every integration test, rather than a selection of them."""
    if session.config.stash.get(_DESELECTED, False) or any("::" in arg for arg in session.config.args):
        return False
    test_files = set(pathlib.Path(__file__).parent.rglob("test_*.py"))
    return test_files <= {item.path for item in session.items}


def pytest_sessionfinish(session: pytest.Session) -> None:
    replaying = (session.config.getoption("--record-mode") or "none") == "none"
    if not replaying or not _whole_suite_collected(session):
        return
    orphans = orphan_cassettes(item.nodeid for item in session.items)
    session.config.stash[_ORPHANS] = orphans
    if orphans and session.exitstatus == pytest.ExitCode.OK:
        session.exitstatus = pytest.ExitCode.TESTS_FAILED


def pytest_terminal_summary(terminalreporter: pytest.TerminalReporter, config: pytest.Config) -> None:
    orphans = config.stash.get(_ORPHANS, [])
    if orphans:
        terminalreporter.section("cassettes without a test", red=True)
        terminalreporter.write_line("Delete these files from tests/cassettes/, or restore their tests:")
        for name in orphans:
            terminalreporter.write_line(name)


def _get_env(key: str) -> str | None:
    return os.environ.get(key, "").strip() or None


@pytest.fixture
def live(request: pytest.FixtureRequest, record_mode: str) -> bool:
    """Whether this test runs against the live APM (True) or replays its cassette (False).

    Live under --record-mode=all, and under --record-mode=new_episodes when the test has no
    cassette yet; replay otherwise.
    """
    return record_mode == "all" or (
        record_mode == "new_episodes" and not cassette_path(request.node.nodeid).exists()
    )


@pytest_asyncio.fixture(scope="function")
async def apm(request: pytest.FixtureRequest, live: bool) -> AsyncGenerator[APMClient, None]:
    """Function-scoped APMClient backed by a per-test cassette.

    Replay (``live`` is False): loads tests/cassettes/<module>__<test>.json and replays its
    interactions without touching the network. A test that passed without making every recorded
    request then fails, unless it takes ``live`` itself: its live-only steps are in the cassette.

    Live (``live`` is True): connects to the APM configured in .env, runs the test, then saves
    the cassette if the test passed; otherwise a previous cassette stays as it was. The client
    uses its default request timeout unless the test carries @pytest.mark.apm_timeout(seconds).
    """
    path = cassette_path(request.node.nodeid)

    if not live:
        # ── Replay ───────────────────────────────────────────────────────────
        if not path.exists():
            pytest.skip("No cassette — run with --record-mode=new_episodes first")
        cassette = _Cassette.load(path)
        client = APMClient("localhost", "user", "pass", verify_ssl=False)
        install_replay(client._session, cassette)
        await client.connect()
        yield client
        await client.disconnect()
        has_live_only_steps = "live" in inspect.signature(request.function).parameters
        if request.node.stash.get(_CALL_PASSED, False) and not has_live_only_steps:
            unused = cassette.unused_requests()
            if unused:
                pytest.fail(
                    f"{path.name} holds recorded requests that the test did not make:\n  " + "\n  ".join(unused),
                    pytrace=False,
                )

    else:
        # ── Record ───────────────────────────────────────────────────────────
        host = _get_env("APM_HOST")
        user = _get_env("APM_USERNAME")
        pwd = _get_env("APM_PASSWORD")
        if not host or not user or not pwd:
            pytest.skip("APM_HOST / APM_USERNAME / APM_PASSWORD not set in .env")

        # Accept a full URL in .env (e.g. "https://apm.corp.com").
        if host and "://" in host:
            host = host.split("://", 1)[1]

        timeout_marker = request.node.get_closest_marker("apm_timeout")
        if timeout_marker is None:
            client = APMClient(host, user, pwd, verify_ssl=False)
        else:
            client = APMClient(host, user, pwd, verify_ssl=False, timeout=float(timeout_marker.args[0]))
        cassette = _Cassette()
        install_recording(client._session, cassette)

        try:
            await client.connect()
        except APMError as exc:
            pytest.skip(f"Cannot connect to APM at {host}: {exc}")
        except Exception as exc:  # noqa: BLE001 -- without a server the test is skipped, whatever the failure
            pytest.skip(f"Server unreachable ({type(exc).__name__}): {exc}")

        yield client
        await client.disconnect()
        if request.node.stash.get(_CALL_PASSED, False):
            cassette.save(path)
