import socket

import keyring
import keyring.backend
import pytest
from render_helpers import MEETINGS_SUBDIR

from murmur.config import PathsConfig

# Tests carrying one of these markers talk to the real world on purpose (opt in, R9).
REAL_MARKERS = ("real_model", "real_network")


def is_real_test(request) -> bool:
    return any(request.node.get_closest_marker(marker) for marker in REAL_MARKERS)


@pytest.fixture(autouse=True)
def block_network(request, monkeypatch):
    """R9, spec 0002 AC-13: unit tests never touch the network. Only real tests may connect."""
    if is_real_test(request):
        return

    def refuse_connect(self, *args, **kwargs):
        raise RuntimeError(
            "Network access in a unit test (R9). Mark it `real_model` or `real_network` if it is meant to."
        )

    monkeypatch.setattr(socket.socket, "connect", refuse_connect)


class RefuseKeychain(keyring.backend.KeyringBackend):
    """Stands in for the macOS Keychain so a test that forgot to fake it fails loudly (AC-13)."""

    priority = 1

    def _refuse(self, *args, **kwargs):
        raise RuntimeError("Keychain access in a unit test (R9). Inject a fake keyring or `get_password`.")

    get_password = set_password = delete_password = _refuse


@pytest.fixture(autouse=True)
def block_keychain(request):
    """R7, spec 0002 AC-13: the default run never reads or writes the real Keychain."""
    if is_real_test(request):
        yield
        return

    previous = keyring.get_keyring()
    keyring.set_keyring(RefuseKeychain())
    yield
    keyring.set_keyring(previous)


@pytest.fixture
def vault(tmp_path):
    """Spec 0005: an empty vault folder in a temp dir."""
    vault = tmp_path / "vault"
    vault.mkdir()
    return vault


@pytest.fixture
def paths(vault):
    """Spec 0005: paths with the vault above and the default meetings subdir."""
    return PathsConfig(vault=vault, vault_meetings_subdir=MEETINGS_SUBDIR)
