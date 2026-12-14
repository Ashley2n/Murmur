"""Spec 0002 AC-13: prove the conftest guards actually stop network and Keychain access."""

import socket

import keyring
import pytest


def test_ac13_unit_test_cannot_open_a_connection():
    with pytest.raises(RuntimeError, match="Network access"):
        socket.create_connection(("127.0.0.1", 9))


def test_ac13_unit_test_cannot_read_the_keychain():
    with pytest.raises(RuntimeError, match="Keychain access"):
        keyring.get_password("murmur", "openrouter")


def test_ac13_unit_test_cannot_write_the_keychain():
    with pytest.raises(RuntimeError, match="Keychain access"):
        keyring.set_password("murmur", "openrouter", "not-a-real-key")
