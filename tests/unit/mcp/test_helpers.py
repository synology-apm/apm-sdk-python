"""Tests for _helpers.py: resolve_* and pagination utilities."""
from __future__ import annotations

import asyncio
from unittest.mock import MagicMock

import pytest

from synology_apm.sdk import ProtectionPlan, ResourceNotFoundError
from tests.unit.factories import make_backup_server
from tests.unit.mcp.conftest import (
    make_export_activity,
    make_m365_workload,
    make_protection_plan,
)


class TestListResult:
    @pytest.mark.asyncio
    async def test_returns_items_and_total(self, mock_apm: MagicMock) -> None:
        from synology_apm.mcp._helpers import list_result

        bs = make_backup_server()
        mock_apm.backup_servers.list.return_value = ([bs], 1)

        result = await list_result(mock_apm.backup_servers.list(limit=100), lambda x: x.to_dict())
        assert result["total"] == 1
        assert len(result["items"]) == 1
        assert result["items"][0]["name"] == "apm-server-01"

    @pytest.mark.asyncio
    async def test_empty_list(self, mock_apm: MagicMock) -> None:
        from synology_apm.mcp._helpers import list_result

        mock_apm.backup_servers.list.return_value = ([], 0)

        result = await list_result(mock_apm.backup_servers.list(limit=100), lambda x: x.to_dict())
        assert result["total"] == 0
        assert result["items"] == []

    @pytest.mark.asyncio
    async def test_truncated_flag_when_items_less_than_total(self, mock_apm: MagicMock) -> None:
        from synology_apm.mcp._helpers import list_result

        bs = make_backup_server()
        mock_apm.backup_servers.list.return_value = ([bs], 5)

        result = await list_result(mock_apm.backup_servers.list(limit=1), lambda x: x.to_dict())
        assert result["total"] == 5
        assert len(result["items"]) == 1
        assert result["truncated"] is True

    @pytest.mark.asyncio
    async def test_no_truncated_flag_when_all_items_returned(self, mock_apm: MagicMock) -> None:
        from synology_apm.mcp._helpers import list_result

        bs = make_backup_server()
        mock_apm.backup_servers.list.return_value = ([bs], 1)

        result = await list_result(mock_apm.backup_servers.list(limit=100), lambda x: x.to_dict())
        assert "truncated" not in result

    @pytest.mark.asyncio
    async def test_none_total_infers_truncated_from_full_page(self, mock_apm: MagicMock) -> None:
        """Some endpoints (e.g. log listing) never report a real total; when the
        coroutine's total is None, list_result() falls back to inferring truncation
        from a full page."""
        from synology_apm.mcp._helpers import list_result

        bs = make_backup_server()
        mock_apm.backup_servers.list.return_value = ([bs] * 25, None)

        result = await list_result(
            mock_apm.backup_servers.list(limit=25),
            lambda x: x.to_dict(),
            limit=25,
        )
        assert result["total"] is None
        assert result["truncated"] is True

    @pytest.mark.asyncio
    async def test_none_total_no_truncated_when_page_not_full(self, mock_apm: MagicMock) -> None:
        from synology_apm.mcp._helpers import list_result

        bs = make_backup_server()
        mock_apm.backup_servers.list.return_value = ([bs], None)

        result = await list_result(
            mock_apm.backup_servers.list(limit=25),
            lambda x: x.to_dict(),
            limit=25,
        )
        assert result["total"] is None
        assert "truncated" not in result

    @pytest.mark.asyncio
    async def test_no_truncated_flag_on_last_page_with_offset(self, mock_apm: MagicMock) -> None:
        """offset=90, limit=10, total=95 -> 5 items on the true last page must not be
        flagged truncated."""
        from synology_apm.mcp._helpers import list_result

        bs = make_backup_server()
        mock_apm.backup_servers.list.return_value = ([bs] * 5, 95)

        result = await list_result(
            mock_apm.backup_servers.list(limit=10, offset=90),
            lambda x: x.to_dict(),
            offset=90,
        )
        assert result["total"] == 95
        assert "truncated" not in result

    @pytest.mark.asyncio
    async def test_truncated_flag_with_offset_when_more_remain(self, mock_apm: MagicMock) -> None:
        from synology_apm.mcp._helpers import list_result

        bs = make_backup_server()
        mock_apm.backup_servers.list.return_value = ([bs] * 10, 95)

        result = await list_result(
            mock_apm.backup_servers.list(limit=10, offset=80),
            lambda x: x.to_dict(),
            offset=80,
        )
        assert result["truncated"] is True


class TestGetResult:
    @pytest.mark.asyncio
    async def test_serializes_single_item(self, mock_apm: MagicMock) -> None:
        from synology_apm.mcp._helpers import get_result

        bs = make_backup_server()
        mock_apm.backup_servers.get.return_value = bs

        result = await get_result(mock_apm.backup_servers.get("srv-001"), lambda x: x.to_dict())
        assert result["name"] == "apm-server-01"
        assert result["backup_server_id"] == "srv-001"




class TestToEnumList:
    def test_none_returns_none(self) -> None:
        from synology_apm.mcp._helpers import to_enum_list
        from synology_apm.sdk import LogLevel

        assert to_enum_list(LogLevel, None) is None

    def test_empty_list_returns_none(self) -> None:
        from synology_apm.mcp._helpers import to_enum_list
        from synology_apm.sdk import LogLevel

        assert to_enum_list(LogLevel, []) is None

    def test_converts_valid_values(self) -> None:
        from synology_apm.mcp._helpers import to_enum_list
        from synology_apm.sdk import LogLevel

        assert to_enum_list(LogLevel, ["info", "warning"]) == [LogLevel.INFO, LogLevel.WARNING]

    def test_invalid_value_raises(self) -> None:
        from synology_apm.mcp._helpers import to_enum_list
        from synology_apm.sdk import LogLevel

        with pytest.raises(ValueError, match="'bogus' is not a valid LogLevel"):
            to_enum_list(LogLevel, ["bogus"])


class TestParseDtOptional:
    @pytest.mark.parametrize(("value", "expected"), [
        ("2026-07-14T02:00:00", "2026-07-14T02:00:00+00:00"),
        ("2026-07-14", "2026-07-14T00:00:00+00:00"),
        ("2026-07-14T02:00:00Z", "2026-07-14T02:00:00+00:00"),
        ("2026-07-14T02:00:00+08:00", "2026-07-14T02:00:00+08:00"),
    ], ids=["no-offset", "date-only", "utc", "offset-kept"])
    def test_value_without_an_offset_is_utc(self, value: str, expected: str) -> None:
        from synology_apm.mcp._helpers import parse_dt_optional

        parsed = parse_dt_optional(value, "since")
        assert parsed is not None
        assert parsed.isoformat() == expected

    @pytest.mark.parametrize("value", [None, ""])
    def test_no_value(self, value: str | None) -> None:
        from synology_apm.mcp._helpers import parse_dt_optional

        assert parse_dt_optional(value, "since") is None


class TestMapBounded:
    @pytest.mark.asyncio
    async def test_few_calls_at_a_time_and_results_in_input_order(self) -> None:
        from synology_apm.mcp._helpers import map_bounded

        running = peak = 0

        async def double(value: int) -> int:
            nonlocal running, peak
            running += 1
            peak = max(peak, running)
            await asyncio.sleep(0.001 * (value % 3))
            running -= 1
            return value * 2

        assert await map_bounded(double, range(50)) == [value * 2 for value in range(50)]
        assert peak == 8

    @pytest.mark.asyncio
    async def test_a_failure_ends_the_work(self) -> None:
        from synology_apm.mcp._helpers import map_bounded

        started: list[int] = []
        finished: list[int] = []

        async def fail_on_first(value: int) -> None:
            started.append(value)
            await asyncio.sleep(0)
            if value == 0:
                raise ResourceNotFoundError("not found", "RetirementPlan", "plan-0")
            await asyncio.sleep(0.01)
            finished.append(value)

        with pytest.raises(ResourceNotFoundError):
            await map_bounded(fail_on_first, range(50))
        await asyncio.sleep(0.03)
        assert (started, finished) == (list(range(8)), [])

    @pytest.mark.asyncio
    async def test_no_items(self) -> None:
        from synology_apm.mcp._helpers import map_bounded

        assert await map_bounded(asyncio.sleep, []) == []


class TestResolvePlanFilter:
    @pytest.mark.asyncio
    async def test_lookups_are_bounded_and_keep_the_order_of_the_ids(self, mock_apm: MagicMock) -> None:
        from synology_apm.mcp._helpers import resolve_plan_filter

        running = peak = 0

        async def get(plan_id: str) -> ProtectionPlan:
            nonlocal running, peak
            running += 1
            peak = max(peak, running)
            await asyncio.sleep(0)
            running -= 1
            return make_protection_plan(plan_id=plan_id)

        mock_apm.plans.get.side_effect = get
        ids = [f"plan-{number}" for number in range(30)]

        plans = await resolve_plan_filter(mock_apm, ids)

        assert plans is not None
        assert [plan.plan_id for plan in plans] == ids
        assert peak == 8


class TestResolveExportActivity:
    @pytest.mark.asyncio
    async def test_resolves_matching_activity(self, mock_apm: MagicMock) -> None:
        from synology_apm.mcp._helpers import resolve_export_activity

        act = make_export_activity(activity_id="exp-001")
        wl = make_m365_workload()
        mock_apm.m365.exchange_export.list.return_value = ([act], 1)

        result = await resolve_export_activity(mock_apm.m365.exchange_export, wl, "exp-001")
        assert result.activity_id == "exp-001"
        mock_apm.m365.exchange_export.list.assert_called_once_with(wl, offset=0)

    @pytest.mark.asyncio
    async def test_raises_resource_not_found_when_absent(self, mock_apm: MagicMock) -> None:
        from synology_apm.mcp._helpers import resolve_export_activity

        wl = make_m365_workload()
        mock_apm.m365.exchange_export.list.return_value = ([], 0)

        with pytest.raises(ResourceNotFoundError) as exc_info:
            await resolve_export_activity(mock_apm.m365.exchange_export, wl, "exp-missing")
        assert exc_info.value.resource_type == "M365ExportActivity"
        assert exc_info.value.resource_id == "exp-missing"

    @pytest.mark.asyncio
    async def test_finds_activity_beyond_the_first_page(self, mock_apm: MagicMock) -> None:
        from synology_apm.mcp._helpers import resolve_export_activity

        wl = make_m365_workload()
        page1 = [make_export_activity(activity_id=f"exp-{i}", execution_id=f"exec-{i}") for i in range(500)]
        page2 = [make_export_activity(activity_id="exp-500", execution_id="exec-500")]
        mock_apm.m365.exchange_export.list.side_effect = [
            (page1, 501),
            (page2, 501),
        ]

        result = await resolve_export_activity(mock_apm.m365.exchange_export, wl, "exp-500")
        assert result.activity_id == "exp-500"
        assert mock_apm.m365.exchange_export.list.call_count == 2
        _, second_kwargs = mock_apm.m365.exchange_export.list.call_args_list[1]
        assert second_kwargs["offset"] == 500

    @pytest.mark.asyncio
    async def test_raises_resource_not_found_after_exhausting_all_pages(self, mock_apm: MagicMock) -> None:
        from synology_apm.mcp._helpers import resolve_export_activity

        act = make_export_activity(activity_id="exp-0", execution_id="exec-exp-0")
        wl = make_m365_workload()
        mock_apm.m365.exchange_export.list.side_effect = [
            ([act], 1),
        ]

        with pytest.raises(ResourceNotFoundError):
            await resolve_export_activity(mock_apm.m365.exchange_export, wl, "exp-missing")
        mock_apm.m365.exchange_export.list.assert_called_once()


class TestCoerceJsonEncodedList:
    def test_json_array_string_of_strings_is_parsed(self) -> None:
        from synology_apm.mcp._helpers import coerce_json_encoded_list

        assert coerce_json_encoded_list('["mon","wed"]') == ["mon", "wed"]

    def test_json_array_string_of_dicts_is_parsed(self) -> None:
        """Mirrors the update_machine_file_server `selectors` shape."""
        from synology_apm.mcp._helpers import coerce_json_encoded_list

        raw = '[{"path": "", "excluded_paths": []}, {"path": "/share2", "excluded_paths": []}]'
        assert coerce_json_encoded_list(raw) == [
            {"path": "", "excluded_paths": []},
            {"path": "/share2", "excluded_paths": []},
        ]

    def test_non_string_value_passes_through_unchanged(self) -> None:
        from synology_apm.mcp._helpers import coerce_json_encoded_list

        value = ["mon", "wed"]
        assert coerce_json_encoded_list(value) is value

    @pytest.mark.parametrize(
        "raw",
        ["[1,2", '{"a":1}', '"just a string"', "42"],
        ids=["malformed_json", "json_object", "json_quoted_string", "json_number"],
    )
    def test_non_list_value_passes_through_unchanged(self, raw: str) -> None:
        """So real pydantic validation still reports the original error downstream."""
        from synology_apm.mcp._helpers import coerce_json_encoded_list

        assert coerce_json_encoded_list(raw) == raw


class TestIsGiven:
    @pytest.mark.parametrize(("value", "given"), [
        (None, False), ("", False), ([], False), (False, True), (0, True), ("a", True), (["a"], True),
    ])
    def test_only_none_and_empty_values_are_not_given(self, value: object, given: bool) -> None:
        from synology_apm.mcp._helpers import is_given

        assert is_given(value) is given
