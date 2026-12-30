"""The failure every comparison with a snapshot of ``tests/compat/`` reports."""
from __future__ import annotations

from pathlib import Path

import pytest

from tests.compat import describe


def assert_no_changes(path: Path, changes: list[str]) -> None:
    """Fail with the changes against the snapshot at ``path`` and what to do about them."""
    if changes:
        name = path.relative_to(Path(describe.__file__).parent).as_posix()
        pytest.fail(
            f"The public surface differs from tests/compat/{name}:\n\n{describe.format_diff(changes)}\n\n"
            "Restore the released interface. If the change is intended, regenerate the snapshots with\n"
            f"    {describe.WRITE_COMMAND}\n"
            "and justify the regeneration in the commit message.",
            pytrace=False,
        )
