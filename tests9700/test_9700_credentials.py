# SPDX-License-Identifier: GPL-3.0-or-later
# IC7760 Control - Copyright (C) 2026 the IC7760 Control contributors
"""Password store round-trip, using an in-memory keyring so the real store is untouched."""
import keyring
from keyring.backend import KeyringBackend

from ic9700ctl import credentials


class MemoryKeyring(KeyringBackend):
    priority = 1

    def __init__(self):
        super().__init__()
        self.store = {}

    def get_password(self, service, username):
        return self.store.get((service, username))

    def set_password(self, service, username, password):
        self.store[(service, username)] = password

    def delete_password(self, service, username):
        self.store.pop((service, username))


def test_save_load_delete():
    old = keyring.get_keyring()
    mem = MemoryKeyring()
    keyring.set_keyring(mem)
    try:
        assert credentials.get_password("10.0.0.5", "op") is None
        credentials.set_password("10.0.0.5", "op", "s3cret")
        assert credentials.get_password("10.0.0.5", "op") == "s3cret"
        assert credentials.get_password("10.0.0.6", "op") is None      # per radio
        credentials.delete_password("10.0.0.5", "op")
        assert credentials.get_password("10.0.0.5", "op") is None
        credentials.delete_password("10.0.0.5", "op")                   # deleting twice is fine
    finally:
        keyring.set_keyring(old)
