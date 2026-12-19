from __future__ import annotations

import re
import secrets
import subprocess
import sys
from pathlib import Path

_KEYCHAIN_ARGS = ("-s", "com.loki.assistant.local-api", "-a", "orchestration")
_ITEM_NOT_FOUND = -25300 % 256  # errSecItemNotFound as a process exit status


class LocalAuthError(RuntimeError):
    pass


def _validated_token(value: str) -> str:
    if not re.fullmatch(r"[0-9a-f]{64}", value):
        raise LocalAuthError("LOKI's local API credential must be 64 lowercase hexadecimal characters.")
    return value


def _security(*args: str, prompt_input: str = "") -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            ["/usr/bin/security", *args],
            input=prompt_input,
            capture_output=True,
            text=True,
            timeout=10,
            start_new_session=True,  # The password prompt reads stdin, not the user's terminal.
        )
    except (OSError, subprocess.TimeoutExpired, UnicodeError):
        raise LocalAuthError("Could not access LOKI's local API credential in Keychain.") from None


def _read_keychain_token(keychain: str) -> str | None:
    result = _security("find-generic-password", *_KEYCHAIN_ARGS, "-w", keychain)
    if result.returncode == _ITEM_NOT_FOUND:
        return None
    if result.returncode:
        raise LocalAuthError("Could not read LOKI's local API credential. Unlock the login Keychain and retry.")
    return _validated_token(result.stdout.removesuffix("\n"))


def load_local_api_token(env_token: str | None) -> str:
    if env_token is not None:
        return _validated_token(env_token)
    if sys.platform != "darwin":
        raise LocalAuthError("Set LOKI_API_TOKEN in the process environment when running without macOS Keychain.")

    keychain = str(Path.home() / "Library/Keychains/login.keychain-db")
    token = _read_keychain_token(keychain)
    if token is not None:
        return token

    default_keychain = _security("default-keychain")
    if default_keychain.returncode or default_keychain.stdout.strip() != f'"{keychain}"':
        raise LocalAuthError("Use the login Keychain as the default or set LOKI_API_TOKEN in the process environment.")
    token = secrets.token_hex(32)
    # A trailing -w prompts twice and adds to the default Keychain. No secret in argv and no overwrite.
    _security("add-generic-password", *_KEYCHAIN_ARGS, "-w", prompt_input=f"{token}\n{token}\n")
    stored_token = _read_keychain_token(keychain)
    if stored_token is None:
        raise LocalAuthError("Could not create LOKI's local API credential. Check the login Keychain and retry.")
    return stored_token
