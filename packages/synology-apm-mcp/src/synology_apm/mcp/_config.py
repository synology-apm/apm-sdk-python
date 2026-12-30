"""Credential loading for the MCP server.

Connection settings are resolved via the SDK's shared `resolve_connection()`
(env vars → ~/.config/synology-apm/config.toml, the same profile store and
keyring entries synology-apm-cli uses). APM_MCP_MODE is MCP-specific and resolved here.
"""
from __future__ import annotations

import os
import sys

from synology_apm.mcp._errors import log_error, startup_error
from synology_apm.mcp._security import OperationMode
from synology_apm.sdk import (
    AuthenticationError,
    KeyringUnavailableError,
    ResolvedConnection,
    resolve_connection,
)


def resolve_mode() -> OperationMode:
    """Return APM_MCP_MODE (default "operator"), or exit if it's not a recognized mode.

    Unlike missing credentials, an unrecognized mode ends the process: without knowing which
    mode was intended there is no sensible tool set to register.
    """
    try:
        return OperationMode(os.environ.get("APM_MCP_MODE", OperationMode.OPERATOR).strip())
    except ValueError as exc:
        startup_error(f"APM_MCP_MODE: {exc}")


def load_credentials(*, profile: str | None = None) -> ResolvedConnection:
    """Return the resolved connection settings.

    Raises:
        AuthenticationError: No usable connection settings could be resolved -- missing
            host/username, missing password, or the profile's keyring-stored password
            could not be read. The message is also printed to stderr, for a manually launched
            server.
    """
    try:
        resolved = resolve_connection(profile=profile)
    except KeyringUnavailableError as exc:
        msg = (
            f"{exc} Set APM_PASSWORD instead, or run `uvx synology-apm-cli config set "
            "--save-password plaintext`."
        )
        log_error(msg)
        raise AuthenticationError(msg) from exc

    if not resolved.is_complete():
        msg = (
            "Missing credentials. Run `uvx synology-apm-cli config set --profile <name>` to configure the profile "
            "(<name> is the profile the server uses: APM_PROFILE, else default), "
            "set APM_HOST, APM_USERNAME, APM_PASSWORD, APM_NO_VERIFY_SSL env vars directly, "
            "or select a different configured profile via APM_PROFILE."
        )
        log_error(msg)
        raise AuthenticationError(msg)
    if not resolved.password:
        msg = (
            "No password found. Run `uvx synology-apm-cli config set --profile <name>` to store one "
            "(<name> is the profile the server uses: APM_PROFILE, else default), set "
            "APM_PASSWORD directly, or select a different configured profile via APM_PROFILE."
        )
        log_error(msg)
        raise AuthenticationError(msg)

    return resolved


def resolve_startup_state(
    profile: str | None = None,
) -> tuple[ResolvedConnection, OperationMode, AuthenticationError | None]:
    """Return (connection settings, mode, config_error) for run().

    config_error is None on success. Without usable settings, the ResolvedConnection is an empty
    placeholder and build_lifespan() (_server.py) makes every tool call fail with config_error.
    """
    mode = resolve_mode()
    try:
        resolved = load_credentials(profile=profile)
        config_error = None
    except AuthenticationError as exc:
        resolved = ResolvedConnection(host="", username="", password="", verify_ssl=True)
        config_error = exc
        print(
            "Continuing in degraded mode: the server will start and wait for an MCP "
            "client, but every tool call will return the error above until reconfigured.",
            file=sys.stderr,
        )
    return resolved, mode, config_error
