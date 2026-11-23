import socket

import pytest


@pytest.fixture(autouse=True)
def block_network(request, monkeypatch):
    """R9, AC-8: unit tests never touch the network. Only `real_model` tests may connect."""
    if request.node.get_closest_marker("real_model"):
        return

    def refuse_connect(self, *args, **kwargs):
        raise RuntimeError("Network access in a unit test (R9). Mark it `real_model` if it is meant to.")

    monkeypatch.setattr(socket.socket, "connect", refuse_connect)
