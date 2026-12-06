# SPDX-License-Identifier: GPL-3.0-or-later
# IC7760 Control - Copyright (C) 2026 the IC7760 Control contributors
"""Radio network passwords, kept in the operating system's credential store
(Windows Credential Manager, macOS Keychain, Linux Secret Service) via `keyring`.
Never written to the settings file or the log."""
from __future__ import annotations

import logging
import sys

SERVICE = "IC7760 Control"
log = logging.getLogger("icomctl.secrets")


def _kr():
    try:
        import keyring
        from keyring.backends import fail
        if isinstance(keyring.get_keyring(), fail.Keyring):
            return None
        return keyring
    except Exception:
        return None


def available() -> bool:
    return _kr() is not None


def store_name() -> str:
    return {"win32": "Windows Credential Manager", "darwin": "macOS Keychain"}.get(
        sys.platform, "system keyring")


def _account(host: str, user: str) -> str:
    return f"{user}@{host}"


def get_password(host: str, user: str) -> str | None:
    kr = _kr()
    if kr is None or not host or not user:
        return None
    try:
        return kr.get_password(SERVICE, _account(host, user))
    except Exception as e:
        log.warning("could not read saved password: %s", type(e).__name__)
        return None


def set_password(host: str, user: str, password: str) -> None:
    kr = _kr()
    if kr is None or not host or not user:
        return
    try:
        kr.set_password(SERVICE, _account(host, user), password)
        log.info("password saved for %s", _account(host, user))
    except Exception as e:
        log.warning("could not save password: %s", type(e).__name__)


def delete_password(host: str, user: str) -> None:
    kr = _kr()
    if kr is None or not host or not user:
        return
    try:
        kr.delete_password(SERVICE, _account(host, user))
        log.info("saved password removed for %s", _account(host, user))
    except Exception:
        pass   # nothing saved
