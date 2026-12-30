"""Tests for file I/O helpers in examples/apm_import_export.py."""
from __future__ import annotations

import csv
import os
import stat
from pathlib import Path

import pytest
from _apm_import_export.credentials import (
    FILE_SERVER_CREDENTIALS,
    STORAGE_CREDENTIALS,
    Credentials,
    Key,
    load_credentials,
    rewrite_credentials,
)
from _apm_import_export.document import load_document

# ── load_document ────────────────────────────────────────────────────────────────


def test_load_yaml_valid(tmp_path: Path) -> None:
    """A valid YAML file with version 1 is returned as a dict."""
    p = tmp_path / "config.yaml"
    p.write_text("version: 1\nprotection_plans: []\n", encoding="utf-8")
    result = load_document(str(p))
    assert result == {"version": 1, "protection_plans": []}


@pytest.mark.parametrize(
    ("content", "error_match"),
    [
        ("- item1\n- item2\n", "mapping at the top level"),
        ("protection_plans: []\n", "Unsupported YAML schema version"),
        ("version: 2\nprotection_plans: []\n", "Unsupported YAML schema version"),
    ],
    ids=["not-a-mapping", "missing-version", "wrong-version"],
)
def test_load_yaml_invalid_raises_value_error(
    tmp_path: Path, content: str, error_match: str
) -> None:
    """An invalid top-level shape or unsupported/missing schema version raises ValueError."""
    p = tmp_path / "bad.yaml"
    p.write_text(content, encoding="utf-8")
    with pytest.raises(ValueError, match=error_match):
        load_document(str(p))


# ── load_credentials: permissions ───────────────────────────────────────────────────


def test_load_credentials_permissions_group_readable(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A file with mode 0o644 prints a WARNING to stderr containing 'chmod 600'."""
    p = tmp_path / "creds.csv"
    p.write_text("endpoint,login_user,password\n", encoding="utf-8")
    os.chmod(p, 0o644)
    load_credentials(FILE_SERVER_CREDENTIALS, str(p))
    err = capsys.readouterr().err
    assert "WARNING" in err
    assert "chmod 600" in err


def test_load_credentials_permissions_private(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A file with mode 0o600 produces no stderr output."""
    p = tmp_path / "creds.csv"
    p.write_text("endpoint,login_user,password\n", encoding="utf-8")
    os.chmod(p, 0o600)
    load_credentials(FILE_SERVER_CREDENTIALS, str(p))
    err = capsys.readouterr().err
    assert err == ""


# ── load_credentials: content ──────────────────────────────


def _write_cred_csv(path: Path, content: str) -> None:
    """Write credential CSV content and set permissions to 0o600."""
    path.write_text(content, encoding="utf-8")
    os.chmod(path, 0o600)


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        (
            "endpoint,login_user,password\nhost,user,pass\n",
            {("host", "user"): {"password": "pass"}},
        ),
        (
            "endpoint,login_user,password\n"
            "# this is a comment\n"
            "\n"
            "host,user,secret\n",
            {("host", "user"): {"password": "secret"}},
        ),
        (
            "endpoint,login_user,password,extra\nhost,user,pass,ignored\n",
            {("host", "user"): {"password": "pass"}},
        ),
    ],
    ids=["happy-path", "skips-comments-and-blanks", "extra-columns-ignored"],
)
def test_load_fs_credentials_parses_rows(
    tmp_path: Path, content: str, expected: dict[Key, dict[str, str]]
) -> None:
    """A well-formed FS credentials CSV is parsed into a dict: comments/blank lines are
    skipped, and columns beyond the required three are ignored."""
    p = tmp_path / "fs.csv"
    _write_cred_csv(p, content)
    result = load_credentials(FILE_SERVER_CREDENTIALS, str(p)).rows
    assert result == expected


def test_load_fs_credentials_bom(tmp_path: Path) -> None:
    """A UTF-8 BOM at the start of the file is handled transparently."""
    p = tmp_path / "fs_bom.csv"
    p.write_text("endpoint,login_user,password\nhost,user,pass\n", encoding="utf-8-sig")
    os.chmod(p, 0o600)
    result = load_credentials(FILE_SERVER_CREDENTIALS, str(p)).rows
    assert result == {("host", "user"): {"password": "pass"}}


def test_load_fs_credentials_missing_required_column(tmp_path: Path) -> None:
    p = tmp_path / "bad_fs.csv"
    _write_cred_csv(p, "endpoint,login_user\nhost,user\n")
    with pytest.raises(ValueError, match="must have a header row"):
        load_credentials(FILE_SERVER_CREDENTIALS, str(p))


@pytest.mark.parametrize(
    ("row", "error_match"),
    [
        (",user,pass", "endpoint must not be empty"),
        ("host,,pass", "login_user must not be empty"),
    ],
    ids=["empty-endpoint", "empty-login-user"],
)
def test_load_fs_credentials_empty_required_field(
    tmp_path: Path, row: str, error_match: str
) -> None:
    """An empty required field on a data row raises ValueError naming the field."""
    p = tmp_path / "fs.csv"
    _write_cred_csv(p, f"endpoint,login_user,password\n{row}\n")
    with pytest.raises(ValueError, match=error_match):
        load_credentials(FILE_SERVER_CREDENTIALS, str(p))


@pytest.mark.parametrize(
    ("content", "expected_relink_key"),
    [
        (
            "storage_type,endpoint,vault_name,access_key,secret_key,relink_encryption_key\n"
            "s3,https://s3.example.com,MyBucket,AK,SK,EK\n",
            "EK",
        ),
        (
            "storage_type,endpoint,vault_name,access_key,secret_key\n"
            "s3,https://s3.example.com,MyBucket,AK,SK\n",
            "",
        ),
    ],
    ids=["happy-path", "optional-relink-key-missing"],
)
def test_load_rs_credentials_parses_rows(
    tmp_path: Path, content: str, expected_relink_key: str
) -> None:
    """A well-formed RS credentials CSV is parsed into a dict; a missing optional
    relink_encryption_key column defaults to '' rather than raising."""
    p = tmp_path / "rs.csv"
    _write_cred_csv(p, content)
    result = load_credentials(STORAGE_CREDENTIALS, str(p)).rows
    assert result == {
        ("s3", "https://s3.example.com", "MyBucket"): {
            "access_key": "AK",
            "secret_key": "SK",
            "relink_encryption_key": expected_relink_key,
            "tenant_id": "",
            "client_id": "",
            "secret": "",
        }
    }


def test_load_rs_credentials_missing_required_column(tmp_path: Path) -> None:
    p = tmp_path / "bad_rs.csv"
    _write_cred_csv(
        p,
        "storage_type,endpoint,vault_name,access_key\n"
        "s3,https://s3.example.com,MyBucket,AK\n",
    )
    with pytest.raises(ValueError, match="must have a header row"):
        load_credentials(STORAGE_CREDENTIALS, str(p))


def test_load_rs_credentials_empty_vault_name_raises(tmp_path: Path) -> None:
    """A data row with an empty vault_name raises ValueError naming the row."""
    p = tmp_path / "empty_vault_rs.csv"
    _write_cred_csv(
        p,
        "storage_type,endpoint,vault_name,access_key,secret_key\n"
        "s3,https://s3.example.com,,AK,SK\n",
    )
    with pytest.raises(ValueError, match="row 2: vault_name must not be empty"):
        load_credentials(STORAGE_CREDENTIALS, str(p))


# ── rewrite_credentials ─────────────────────────────────────────────────────


def _make_initial_rs_csv(
    path: Path, creds: dict[Key, dict[str, str]]
) -> None:
    """Write an RS credentials CSV that rewrite_credentials can rename to .bak."""
    with open(path, "w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(
            fh,
            fieldnames=[
                "storage_type",
                "endpoint",
                "vault_name",
                "access_key",
                "secret_key",
                "relink_encryption_key",
            ],
        )
        writer.writeheader()
        for (storage_type, endpoint, vault_name), vals in creds.items():
            writer.writerow(
                {
                    "storage_type": storage_type,
                    "endpoint": endpoint,
                    "vault_name": vault_name,
                    "access_key": vals.get("access_key", ""),
                    "secret_key": vals.get("secret_key", ""),
                    "relink_encryption_key": vals.get("relink_encryption_key", ""),
                }
            )
    os.chmod(path, 0o600)


def _sample_rs_creds() -> dict[Key, dict[str, str]]:
    return {
        ("s3", "https://s3.example.com", "MyBucket"): {
            "access_key": "AK",
            "secret_key": "SK",
            "relink_encryption_key": "EK",
            "tenant_id": "",
            "client_id": "",
            "secret": "",
        }
    }


def test_rewrite_credentials_roundtrip(tmp_path: Path) -> None:
    """Written credentials round-trip correctly through load_credentials."""
    p = tmp_path / "rs.csv"
    creds = _sample_rs_creds()
    _make_initial_rs_csv(p, creds)
    rewrite_credentials(STORAGE_CREDENTIALS, Credentials(str(p), creds), "20260101")
    result = load_credentials(STORAGE_CREDENTIALS, str(p)).rows
    assert result == creds


def test_rewrite_credentials_keeps_owner_only_mode(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The rewritten credential file stays owner-only, so reloading it does not warn."""
    p = tmp_path / "rs.csv"
    creds = _sample_rs_creds()
    _make_initial_rs_csv(p, creds)
    rewrite_credentials(STORAGE_CREDENTIALS, Credentials(str(p), creds), "20260101")
    assert stat.S_IMODE(os.stat(p).st_mode) == 0o600
    load_credentials(STORAGE_CREDENTIALS, str(p))
    assert "readable by group or others" not in capsys.readouterr().err


def test_rewrite_credentials_creates_bak(tmp_path: Path) -> None:
    """The original file is renamed to .<suffix>.bak after writing."""
    p = tmp_path / "rs.csv"
    creds = _sample_rs_creds()
    _make_initial_rs_csv(p, creds)
    rewrite_credentials(STORAGE_CREDENTIALS, Credentials(str(p), creds), "20260101")
    bak = tmp_path / "rs.csv.20260101.bak"
    assert bak.exists()


def test_rewrite_credentials_tmp_cleaned_up(tmp_path: Path) -> None:
    """The .tmp working file does not exist after a successful write."""
    p = tmp_path / "rs.csv"
    creds = _sample_rs_creds()
    _make_initial_rs_csv(p, creds)
    rewrite_credentials(STORAGE_CREDENTIALS, Credentials(str(p), creds), "20260101")
    tmp = tmp_path / "rs.csv.tmp"
    assert not tmp.exists()
