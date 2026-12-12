import keyring
import keyring.backend
import keyring.errors
import pytest

from murmur.cli import main

FAKE_KEY = "sk-or-v1-test-key-123"


class MemoryKeyring(keyring.backend.KeyringBackend):
    """In-memory Keychain for tests (R9): records what would have been stored."""

    priority = 1

    def __init__(self):
        super().__init__()
        self.saved: dict[tuple[str, str], str] = {}

    def get_password(self, service, username):
        return self.saved.get((service, username))

    def set_password(self, service, username, password):
        self.saved[(service, username)] = password

    def delete_password(self, service, username):
        self.saved.pop((service, username), None)


class FailingKeyring(MemoryKeyring):
    def set_password(self, service, username, password):
        # A badly behaved backend that echoes the secret; the CLI must still not print it.
        raise keyring.errors.PasswordSetError(f"could not store {password}")


@pytest.fixture
def memory_keyring():
    backend = MemoryKeyring()
    keyring.set_keyring(backend)
    return backend


def test_ac10_set_key_stores_stripped_key_in_keychain(memory_keyring, capsys):
    exit_code = main(["set-key", "openrouter"], getpass=lambda prompt: f"  {FAKE_KEY}\n")

    assert exit_code == 0
    assert memory_keyring.saved == {("murmur", "openrouter"): FAKE_KEY}
    assert capsys.readouterr().out.strip() == "Saved the openrouter key in the Keychain."


def test_ac10_set_key_asks_with_hidden_input(memory_keyring):
    prompts = []

    main(["set-key", "openrouter"], getpass=lambda prompt: prompts.append(prompt) or FAKE_KEY)

    # getpass is the hidden-input prompt; one call means the key was never read with input().
    assert len(prompts) == 1


@pytest.mark.parametrize("typed", ["", "   ", "\n"])
def test_ac10_set_key_empty_input_stores_nothing(memory_keyring, typed):
    exit_code = main(["set-key", "openrouter"], getpass=lambda prompt: typed)

    assert exit_code == 1
    assert memory_keyring.saved == {}


def test_ac10_set_key_keyring_error_exits_1_without_printing_key(capsys):
    keyring.set_keyring(FailingKeyring())

    exit_code = main(["set-key", "openrouter"], getpass=lambda prompt: FAKE_KEY)

    output = capsys.readouterr()
    assert exit_code == 1
    assert FAKE_KEY not in output.out + output.err
    assert "Keychain" in output.err


def test_ac10_set_key_rejects_unknown_provider(memory_keyring):
    with pytest.raises(SystemExit) as exit_info:
        main(["set-key", "anthropic"], getpass=lambda prompt: FAKE_KEY)

    assert exit_info.value.code == 2
    assert memory_keyring.saved == {}


def test_no_command_shows_usage_error():
    with pytest.raises(SystemExit) as exit_info:
        main([])

    assert exit_info.value.code == 2
