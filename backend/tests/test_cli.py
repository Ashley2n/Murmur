import functools
import logging
import subprocess
import sys
from pathlib import Path

import keyring
import keyring.backend
import keyring.errors
import pytest
from process_helpers import (
    FIXED_NOW,
    SUMMARY_WORDS,
    TRANSCRIPT_WORDS,
    FakeProviderFactory,
    FakeTranscriber,
    write_recording,
    write_test_config,
)

from murmur.cli import main
from murmur.process import process_file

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


@pytest.fixture
def process_run(tmp_path, monkeypatch):
    """A real config in tmp_path plus `process_file` wired to fakes (no Whisper, no network)."""
    monkeypatch.setenv("MURMUR_CONFIG", str(write_test_config(tmp_path)))
    recording = write_recording(tmp_path)
    fake_process = functools.partial(
        process_file,
        transcribe=FakeTranscriber(),
        make_provider=FakeProviderFactory(),
        now=lambda: FIXED_NOW,
        token=lambda: "a1b2",
    )
    return recording, fake_process


def test_spec0006_ac1_process_prints_only_the_note_path_and_exits_0(process_run, tmp_path, capsys):
    recording, fake_process = process_run

    exit_code = main(["process", str(recording)], process=fake_process)

    output = capsys.readouterr()
    note_path = Path(output.out.strip())
    assert exit_code == 0
    assert output.out == f"{note_path}\n"
    assert note_path.is_absolute()
    assert note_path.is_file()
    assert note_path.parent == tmp_path / "vault" / "02-Areas" / "Meetings"


def test_spec0006_ac1_process_prints_stage_lines_on_stderr(process_run, capsys):
    recording, fake_process = process_run

    main(["process", str(recording)], process=fake_process)

    assert capsys.readouterr().err.splitlines() == ["Transcribing…", "Summarizing…", "Writing the note…"]


def test_spec0006_ac1_process_passes_type_client_and_defaults(tmp_path, monkeypatch):
    monkeypatch.setenv("MURMUR_CONFIG", str(write_test_config(tmp_path)))
    calls = []

    def spy_process(audio_path, **arguments):
        calls.append((audio_path, arguments))
        return Path("/vault/note.md")

    main(["process", "a.m4a"], process=spy_process)
    main(["process", "b.m4a", "--type", "client_call", "--client", "Acme"], process=spy_process)

    assert [(path, args["meeting_type"], args["client"], args["confidential"]) for path, args in calls] == [
        (Path("a.m4a"), "general", None, False),
        (Path("b.m4a"), "client_call", "Acme", False),
    ]


@pytest.fixture
def spy_process_settings(tmp_path, monkeypatch):
    monkeypatch.setenv("MURMUR_CONFIG", str(write_test_config(tmp_path)))
    seen = []

    def spy_process(audio_path, *, settings, **arguments):
        seen.append(settings)
        return Path("/vault/note.md")

    return spy_process, seen


def test_spec0006_ac1_process_loads_settings_from_murmur_config(spy_process_settings, tmp_path):
    spy_process, seen = spy_process_settings

    main(["process", "a.m4a"], process=spy_process)

    assert seen[0].paths.vault == tmp_path / "vault"


def test_spec0006_ac9_process_sets_up_warning_logging_once(spy_process_settings, monkeypatch):
    spy_process, _ = spy_process_settings
    logging_calls = []
    monkeypatch.setattr(logging, "basicConfig", lambda **kwargs: logging_calls.append(kwargs))

    main(["process", "a.m4a"], process=spy_process)

    assert logging_calls == [{"level": logging.WARNING}]


def test_spec0006_ac9_set_key_does_not_set_up_logging(memory_keyring, monkeypatch):
    logging_calls = []
    monkeypatch.setattr(logging, "basicConfig", lambda **kwargs: logging_calls.append(kwargs))

    main(["set-key", "openrouter"], getpass=lambda prompt: FAKE_KEY)

    assert logging_calls == []


def test_spec0006_ac9_process_output_and_logs_hold_no_meeting_text(process_run, capsys, caplog):
    recording, fake_process = process_run
    caplog.set_level(logging.DEBUG)

    main(["process", str(recording)], process=fake_process)

    output = capsys.readouterr()
    everything = output.out + output.err + caplog.text
    assert TRANSCRIPT_WORDS not in everything
    assert SUMMARY_WORDS not in everything


def test_spec0006_set_key_never_loads_whisper():
    # A fresh interpreter, because this test run has already imported the pipeline.
    script = (
        "import sys\n"
        "from murmur.cli import main\n"
        "main(['set-key', 'openrouter'], getpass=lambda prompt: '')\n"
        "print(sorted(name for name in ('murmur.process', 'mlx_whisper') if name in sys.modules))\n"
    )

    result = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, check=True)

    assert result.stdout.strip() == "[]"
