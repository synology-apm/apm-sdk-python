"""Unit tests for the integration suite's conftest: when cassettes are recorded, replayed and refused.

Each test runs pytest in a subprocess on a throwaway suite, ``suite/``, that holds a copy of
tests/integration/conftest.py. The suite's APM is an aiointercept fake and its cassettes are in
a temporary directory.
"""
from __future__ import annotations

import json
import pathlib
from typing import Any

import pytest

from tests.unit.sdk.conftest import HOST

pytest_plugins = ["pytester"]

_REPO = pathlib.Path(__file__).parents[2]

_FAKE_APM = '''
import pathlib

import pytest_asyncio
from aiointercept import aiointercept

import tests.cassette_lib as cassette_lib
from tests.unit.sdk.conftest import BASE_URL, LOGIN_OK, LOGIN_URL, LOGOUT_OK

cassette_lib.CASSETTES_DIR = pathlib.Path(__file__).parent / "cassettes"


@pytest_asyncio.fixture(autouse=True)
async def fake_apm():
    async with aiointercept(mock_external_urls=True) as m:
        m.get(LOGIN_URL, payload=LOGIN_OK)
        m.get(f"{BASE_URL}/api/v1/infra/backup_server/me", payload={"id": "server-1", "role": "LEADER"})
        m.get(f"{BASE_URL}/first", payload={"value": 1})
        m.get(f"{BASE_URL}/second", payload={"value": 2})
        m.get(f"{BASE_URL}/api/v1/preference/logout", payload=LOGOUT_OK)
        yield
'''

_PASSING = '''
async def test_calls(apm):
    assert await apm._session.get("/first") == {"value": 1}
    assert await apm._session.get("/second") == {"value": 2}
'''


class _Suite:
    """A throwaway integration suite, run in a subprocess."""

    def __init__(self, pytester: pytest.Pytester) -> None:
        self._pytester = pytester
        self.cassettes = pytester.path / "cassettes"
        self.dir = pytester.mkdir("suite")
        pytester.makeconftest(_FAKE_APM)
        (self.dir / "conftest.py").write_text((_REPO / "tests/integration/conftest.py").read_text())

    def write(self, source: str, module: str = "test_sample") -> None:
        (self.dir / f"{module}.py").write_text(source)

    def run(self, *args: str) -> pytest.RunResult:
        return self._pytester.runpytest_subprocess(
            "--import-mode=importlib", "-o", "asyncio_mode=auto", "-p", "no:cacheprovider", *args,
        )

    def cassette(self, name: str = "test_sample__test_calls") -> pathlib.Path:
        return self.cassettes / f"{name}.json"

    def recorded_paths(self) -> list[Any]:
        interactions = json.loads(self.cassette().read_text())["interactions"]
        return [entry.get("path", entry["kind"]) for entry in interactions]


@pytest.fixture
def suite(pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch) -> _Suite:
    monkeypatch.setenv("PYTHONPATH", str(_REPO))
    monkeypatch.setenv("PYTHONDONTWRITEBYTECODE", "1")
    monkeypatch.setenv("APM_HOST", HOST)
    monkeypatch.setenv("APM_USERNAME", "user")
    monkeypatch.setenv("APM_PASSWORD", "pass")
    return _Suite(pytester)


# ── Recording ────────────────────────────────────────────────────────────────


def test_a_passing_test_is_recorded_and_replays(suite: _Suite) -> None:
    suite.write(_PASSING)
    suite.run("suite", "--record-mode=new_episodes").assert_outcomes(passed=1)
    assert suite.recorded_paths() == [
        "login", "/api/v1/infra/backup_server/me", "/first", "/second", "/api/v1/preference/logout",
    ]
    suite.run("suite", "--record-mode=none").assert_outcomes(passed=1)


_FAILING_MIDWAY = '''
async def test_calls(apm):
    assert await apm._session.get("/first") == {"value": 1}
    raise RuntimeError("stopped midway")
'''
_SKIPPING_MIDWAY = '''
import pytest

async def test_calls(apm):
    await apm._session.get("/first")
    pytest.skip("nothing to test")
'''
_ERROR_AFTER_CONNECT = '''
import pytest

@pytest.fixture
def broken(apm):
    raise RuntimeError("setup failed")

async def test_calls(broken):
    pass
'''


@pytest.mark.parametrize(
    ("source", "outcome"),
    [(_FAILING_MIDWAY, "failed"), (_SKIPPING_MIDWAY, "skipped"), (_ERROR_AFTER_CONNECT, "errors")],
    ids=["failed", "skipped", "setup-error"],
)
@pytest.mark.parametrize("previous", [None, "previous recording"])
def test_a_recording_that_does_not_pass_leaves_the_cassette_as_it_was(
    suite: _Suite, source: str, outcome: str, previous: str | None,
) -> None:
    if previous is not None:
        suite.cassettes.mkdir()
        suite.cassette().write_text(previous)
    suite.write(source)
    suite.run("suite", "--record-mode=all").assert_outcomes(**{outcome: 1})
    assert (suite.cassette().read_text() if suite.cassette().exists() else None) == previous


# ── Unused recorded requests ─────────────────────────────────────────────────


_WITHOUT_SECOND = '''
async def test_calls(apm):
    assert await apm._session.get("/first") == {"value": 1}
'''
_SECOND_ONLY_WHEN_LIVE = '''
async def test_calls(apm, live):
    assert await apm._session.get("/first") == {"value": 1}
    if live:
        await apm._session.get("/second")
'''


def test_replay_fails_naming_the_recorded_requests_that_were_not_made(suite: _Suite) -> None:
    suite.write(_PASSING)
    suite.run("suite", "--record-mode=new_episodes")
    suite.write(_WITHOUT_SECOND)
    result = suite.run("suite", "--record-mode=none")
    assert result.ret == pytest.ExitCode.TESTS_FAILED
    result.assert_outcomes(passed=1, errors=1)
    result.stdout.fnmatch_lines(["*recorded requests that the test did not make*", "*GET /second"])
    result.stdout.no_fnmatch_line("*GET /first")


def test_replay_accepts_unused_requests_of_a_test_with_live_only_steps(suite: _Suite) -> None:
    suite.write(_SECOND_ONLY_WHEN_LIVE)
    suite.run("suite", "--record-mode=new_episodes")
    assert "/second" in suite.recorded_paths()
    suite.run("suite", "--record-mode=none").assert_outcomes(passed=1)


def test_a_failing_replay_does_not_report_unused_requests(suite: _Suite) -> None:
    suite.write(_PASSING)
    suite.run("suite", "--record-mode=new_episodes")
    suite.write(_FAILING_MIDWAY)
    suite.run("suite", "--record-mode=none").assert_outcomes(failed=1)


# ── Default mode ─────────────────────────────────────────────────────────────


def test_replay_is_the_default_mode(suite: _Suite) -> None:
    suite.write(_PASSING)
    suite.run("suite").assert_outcomes(skipped=1)
    assert not suite.cassettes.exists()
    suite.run("suite", "--record-mode=new_episodes")
    suite.run("suite").assert_outcomes(passed=1)


# ── Cassettes without a test ─────────────────────────────────────────────────


@pytest.fixture
def orphaned_suite(suite: _Suite) -> _Suite:
    """A recorded suite of two modules with one more cassette, which no test owns."""
    suite.write(_PASSING)
    suite.write(_PASSING, module="test_other")
    suite.run("suite", "--record-mode=new_episodes").assert_outcomes(passed=2)
    suite.cassette("test_sample__test_removed").write_text("{}")
    return suite


@pytest.mark.parametrize("args", [(), ("suite",), ("suite", "--record-mode=none")], ids=" ".join)
def test_replaying_the_whole_suite_fails_naming_cassettes_without_a_test(
    orphaned_suite: _Suite, args: tuple[str, ...],
) -> None:
    result = orphaned_suite.run(*args)
    assert result.ret == pytest.ExitCode.TESTS_FAILED
    result.assert_outcomes(passed=2)
    result.stdout.fnmatch_lines(["*cassettes without a test*", "test_sample__test_removed.json"])
    result.stdout.no_fnmatch_line("test_sample__test_calls.json")


@pytest.mark.parametrize("args", [
    ("suite/test_sample.py",),
    ("suite/test_sample.py::test_calls", "suite/test_other.py::test_calls"),
    ("suite", "-k", "test_sample"),
    ("suite", "--deselect", "suite/test_other.py::test_calls"),
    ("suite", "--ignore=suite/test_other.py"),
    ("suite", "--record-mode=new_episodes"),
], ids=" ".join)
def test_a_subset_or_a_recording_run_does_not_check_for_cassettes_without_a_test(
    orphaned_suite: _Suite, args: tuple[str, ...],
) -> None:
    result = orphaned_suite.run(*args)
    assert result.ret == pytest.ExitCode.OK
    result.stdout.no_fnmatch_line("*without a test*")
