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
    RaisingProviderFactory,
    RaisingTranscriber,
    validation_error_quoting,
    write_recording,
    write_test_config,
)

from murmur.cli import main
from murmur.process import ConfidentialRefused, ProcessFailed, process_file
from murmur.providers.base import ProviderError
from murmur.transcribe import TranscriptionFailed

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


@pytest.fixture
def spy_process_run(tmp_path, monkeypatch):
    """A real config and recording, plus a spy in place of `process_file` that records its arguments."""
    monkeypatch.setenv("MURMUR_CONFIG", str(write_test_config(tmp_path)))
    recording = write_recording(tmp_path)
    calls = []

    def spy_process(audio_path, **arguments):
        calls.append((audio_path, arguments))
        return Path("/vault/note.md")

    return recording, spy_process, calls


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


def test_spec0006_ac1_process_passes_type_client_and_defaults(spy_process_run):
    recording, spy_process, calls = spy_process_run

    main(["process", str(recording)], process=spy_process)
    main(["process", str(recording), "--type", "general", "--client", "Acme"], process=spy_process)

    assert [(path, args["meeting_type"], args["client"], args["confidential"]) for path, args in calls] == [
        (recording, "general", None, False),
        (recording, "general", "Acme", False),
    ]


def test_spec0006_ac1_process_loads_settings_from_murmur_config(spy_process_run, tmp_path):
    recording, spy_process, calls = spy_process_run

    main(["process", str(recording)], process=spy_process)

    assert calls[0][1]["settings"].paths.vault == tmp_path / "vault"


def test_spec0006_ac9_process_sets_up_warning_logging_once(spy_process_run, monkeypatch):
    recording, spy_process, _ = spy_process_run
    logging_calls = []
    monkeypatch.setattr(logging, "basicConfig", lambda **kwargs: logging_calls.append(kwargs))

    main(["process", str(recording)], process=spy_process)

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


def no_meetings_folder(tmp_path):
    return not (tmp_path / "data" / "meetings").exists()


def test_spec0006_ac8_confidential_is_refused_before_the_config_loads(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("MURMUR_CONFIG", str(tmp_path / "no-such-config.toml"))
    recording = write_recording(tmp_path)
    transcriber = FakeTranscriber()
    provider_factory = FakeProviderFactory()
    fake_process = functools.partial(process_file, transcribe=transcriber, make_provider=provider_factory)

    exit_code = main(["process", str(recording), "--confidential"], process=fake_process)

    assert exit_code == 2
    assert capsys.readouterr().err == "--confidential is not available yet (feature 16); nothing was processed.\n"
    assert transcriber.calls == []
    assert provider_factory.calls == []
    assert no_meetings_folder(tmp_path)


def test_spec0006_ac8_confidential_is_checked_before_the_file(spy_process_run, capsys):
    _, spy_process, calls = spy_process_run

    exit_code = main(["process", "missing.m4a", "--confidential"], process=spy_process)

    assert exit_code == 2
    assert capsys.readouterr().err.startswith("--confidential is not available yet")
    assert calls == []


def test_spec0006_ac8_confidential_refusal_never_loads_whisper(tmp_path):
    script = (
        "import sys\n"
        "from murmur.cli import main\n"
        f"code = main(['process', {str(tmp_path / 'a.m4a')!r}, '--confidential'])\n"
        "print(code, sorted(name for name in ('murmur.process', 'mlx_whisper') if name in sys.modules))\n"
    )

    result = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, check=True)

    assert result.stdout.strip() == "2 []"


@pytest.mark.parametrize("make_path", [lambda tmp_path: tmp_path / "missing.m4a", lambda tmp_path: tmp_path])
def test_spec0006_ac5_path_that_is_not_a_file_exits_2(spy_process_run, tmp_path, capsys, make_path):
    _, spy_process, calls = spy_process_run
    path = make_path(tmp_path)

    exit_code = main(["process", str(path)], process=spy_process)

    assert exit_code == 2
    assert capsys.readouterr().err == f"No such file: {path}\n"
    assert calls == []


def test_spec0006_ac5_missing_file_is_checked_before_the_type(spy_process_run, tmp_path, capsys):
    _, spy_process, _ = spy_process_run

    main(["process", str(tmp_path / "missing.m4a"), "--type", "nope"], process=spy_process)

    assert capsys.readouterr().err.startswith("No such file:")


def test_spec0006_ac5_unknown_type_prints_the_available_types_and_exits_2(spy_process_run, capsys):
    recording, spy_process, calls = spy_process_run

    exit_code = main(["process", str(recording), "--type", "standup"], process=spy_process)

    err = capsys.readouterr().err
    assert exit_code == 2
    assert err.startswith("no prompt template for 'standup'; available: ")
    assert "general" in err
    assert len(err.splitlines()) == 1
    assert calls == []


@pytest.mark.parametrize(
    ("config_text", "error_class"),
    [
        (None, "FileNotFoundError"),
        ("this is [not toml", "TOMLDecodeError"),
        ("surprise = 1\n", "ValidationError"),
    ],
)
def test_spec0006_ac5_config_that_cannot_load_exits_2(tmp_path, monkeypatch, capsys, config_text, error_class):
    config = tmp_path / "config.toml"
    if config_text is not None:
        config.write_text(config_text)
    monkeypatch.setenv("MURMUR_CONFIG", str(config))
    recording = write_recording(tmp_path)
    calls = []

    exit_code = main(["process", str(recording)], process=lambda *args, **kwargs: calls.append(args))

    err = capsys.readouterr().err
    assert exit_code == 2
    assert err.startswith(f"Could not load the config: {error_class}: ")
    assert len(err.splitlines()) == 1
    assert calls == []


@pytest.mark.parametrize("typed", ["", "   "])
def test_spec0006_ac5_blank_client_counts_as_no_client(spy_process_run, typed):
    recording, spy_process, calls = spy_process_run

    main(["process", str(recording), "--client", typed], process=spy_process)

    assert calls[0][1]["client"] is None


def test_spec0006_ac5_client_is_used_stripped_and_known_client_gets_no_note(spy_process_run, capsys):
    recording, spy_process, calls = spy_process_run

    main(["process", str(recording), "--client", "  Acme  "], process=spy_process)

    assert calls[0][1]["client"] == "Acme"
    assert "Note:" not in capsys.readouterr().err


@pytest.mark.parametrize("typed", ["Ac\nme", "Ac\rme"])
def test_spec0006_ac5_client_with_a_line_break_exits_2(spy_process_run, capsys, typed):
    recording, spy_process, calls = spy_process_run

    exit_code = main(["process", str(recording), "--client", typed], process=spy_process)

    assert exit_code == 2
    assert capsys.readouterr().err == "--client must be one line\n"
    assert calls == []


def test_spec0006_ac5_unknown_client_is_accepted_with_a_note(spy_process_run, capsys):
    recording, spy_process, calls = spy_process_run

    exit_code = main(["process", str(recording), "--client", "Globex"], process=spy_process)

    assert exit_code == 0
    assert calls[0][1]["client"] == "Globex"
    assert "Note: client Globex is not in config.toml clients.\n" in capsys.readouterr().err


def run_with_fakes(tmp_path, monkeypatch, *, transcriber=None, provider_factory=None, token=lambda: "a1b2"):
    monkeypatch.setenv("MURMUR_CONFIG", str(write_test_config(tmp_path)))
    recording = write_recording(tmp_path)
    fake_process = functools.partial(
        process_file,
        transcribe=transcriber or FakeTranscriber(),
        make_provider=provider_factory or FakeProviderFactory(),
        now=lambda: FIXED_NOW,
        token=token,
    )
    return main(["process", str(recording)], process=fake_process)


def test_spec0006_ac6_missing_key_exits_1_with_reason_and_detail_and_no_folder(tmp_path, monkeypatch, capsys):
    transcriber = FakeTranscriber()
    error = ProviderError("api_key_missing", "run `murmur set-key openrouter`\nsecond line")

    exit_code = run_with_fakes(
        tmp_path, monkeypatch, transcriber=transcriber, provider_factory=RaisingProviderFactory(error)
    )

    output = capsys.readouterr()
    assert exit_code == 1
    assert output.out == ""
    assert output.err == "Failed at summarizing: api_key_missing\nrun `murmur set-key openrouter`\n"
    assert transcriber.calls == []
    assert no_meetings_folder(tmp_path)


def test_spec0006_ac6_locked_keychain_prints_class_name_without_detail(tmp_path, monkeypatch, capsys):
    error = keyring.errors.KeyringLocked("Keychain locked")

    exit_code = run_with_fakes(tmp_path, monkeypatch, provider_factory=RaisingProviderFactory(error))

    assert exit_code == 1
    assert capsys.readouterr().err == "Failed at summarizing: KeyringLocked\n"


def test_spec0006_ac6_os_error_building_the_provider_prints_class_name_without_detail(tmp_path, monkeypatch, capsys):
    error = PermissionError("Operation not permitted: /Users/someone/Library/Keychains")

    exit_code = run_with_fakes(tmp_path, monkeypatch, provider_factory=RaisingProviderFactory(error))

    assert exit_code == 1
    assert capsys.readouterr().err == "Failed at summarizing: PermissionError\n"
    assert no_meetings_folder(tmp_path)


def test_spec0006_ac5_recording_gone_after_the_check_exits_1_with_nothing_made(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("MURMUR_CONFIG", str(write_test_config(tmp_path)))
    recording = write_recording(tmp_path)

    def process_after_the_file_vanished(audio_path, **arguments):
        audio_path.unlink()
        return process_file(audio_path, transcribe=FakeTranscriber(), make_provider=FakeProviderFactory(), **arguments)

    exit_code = main(["process", str(recording)], process=process_after_the_file_vanished)

    assert exit_code == 1
    assert capsys.readouterr().err == "Could not read the recording: FileNotFoundError\n"
    assert no_meetings_folder(tmp_path)


def test_spec0006_ac6_meeting_folder_that_cannot_be_made_exits_1(tmp_path, monkeypatch, capsys):
    (tmp_path / "data" / "meetings" / "2026-10-12_1430_a1b2").mkdir(parents=True)
    transcriber = FakeTranscriber()

    exit_code = run_with_fakes(tmp_path, monkeypatch, transcriber=transcriber)

    assert exit_code == 1
    assert capsys.readouterr().err == "Could not create the meeting folder: FileExistsError\n"
    assert transcriber.calls == []


def test_spec0006_ac7_stage_failure_prints_stage_reason_detail_and_folder(tmp_path, monkeypatch, capsys):
    error = TranscriptionFailed("no_speech", "no speech found\nin the recording")

    exit_code = run_with_fakes(tmp_path, monkeypatch, transcriber=RaisingTranscriber(error))

    folder = tmp_path / "data" / "meetings" / "2026-10-12_1430_a1b2"
    assert exit_code == 1
    assert capsys.readouterr().err.splitlines()[-3:] == [
        "Failed at transcribing: no_speech",
        "no speech found",
        f"Meeting folder: {folder}",
    ]


def test_spec0006_ac7_unknown_error_prints_class_name_and_folder_only(tmp_path, monkeypatch, capsys):
    exit_code = run_with_fakes(tmp_path, monkeypatch, transcriber=RaisingTranscriber(RuntimeError("GPU gone")))

    folder = tmp_path / "data" / "meetings" / "2026-10-12_1430_a1b2"
    assert exit_code == 1
    assert capsys.readouterr().err.splitlines()[-2:] == ["Failed at transcribing: RuntimeError", f"Meeting folder: {folder}"]


def test_spec0006_ac7_invalid_json_keeps_transcript_and_raw_response(tmp_path, monkeypatch, capsys):
    exit_code = run_with_fakes(tmp_path, monkeypatch, provider_factory=FakeProviderFactory(reply_text="not json"))

    folder = tmp_path / "data" / "meetings" / "2026-10-12_1430_a1b2"
    err = capsys.readouterr().err
    assert exit_code == 1
    assert "Failed at summarizing: invalid_json\n" in err
    assert sorted(path.name for path in folder.iterdir()) == ["raw_response.txt", "transcript.json", "transcript.md"]
    assert not list((tmp_path / "vault").rglob("*.md"))


def test_spec0006_ac7_unsaved_raw_response_is_named_after_the_invalid_json_failure(spy_process_run, capsys):
    recording, _, _ = spy_process_run
    folder = Path("/data/meetings/2026-10-12_1430_a1b2")

    def failing_process(audio_path, **arguments):
        raise ProcessFailed("summarizing", "invalid_json", "reply was not JSON", folder, "PermissionError")

    exit_code = main(["process", str(recording)], process=failing_process)

    assert exit_code == 1
    assert capsys.readouterr().err.splitlines() == [
        "Failed at summarizing: invalid_json",
        "reply was not JSON",
        "Could not save raw_response.txt: PermissionError",
        f"Meeting folder: {folder}",
    ]


def test_spec0006_ac7_nfr08_validation_error_text_never_reaches_output_or_logs(
    tmp_path, monkeypatch, capsys, caplog
):
    caplog.set_level(logging.DEBUG)
    error = validation_error_quoting(TRANSCRIPT_WORDS)
    assert TRANSCRIPT_WORDS in str(error)  # the leak this test guards against is real

    exit_code = run_with_fakes(tmp_path, monkeypatch, transcriber=RaisingTranscriber(error))

    output = capsys.readouterr()
    assert exit_code == 1
    assert "Failed at transcribing: ValidationError" in output.err
    assert TRANSCRIPT_WORDS not in output.out + output.err + caplog.text


def test_spec0006_ac7_nfr08_summary_failure_output_holds_no_meeting_text(tmp_path, monkeypatch, capsys, caplog):
    caplog.set_level(logging.DEBUG)

    run_with_fakes(tmp_path, monkeypatch, provider_factory=FakeProviderFactory(reply_text=f"not json {SUMMARY_WORDS}"))

    output = capsys.readouterr()
    everything = output.out + output.err + caplog.text
    assert TRANSCRIPT_WORDS not in everything
    assert SUMMARY_WORDS not in everything


def test_spec0006_ac8_process_file_refusal_maps_to_the_confidential_message(spy_process_run, capsys):
    recording, _, _ = spy_process_run

    def refusing_process(audio_path, **arguments):
        raise ConfidentialRefused()

    exit_code = main(["process", str(recording)], process=refusing_process)

    assert exit_code == 2
    assert capsys.readouterr().err == "--confidential is not available yet (feature 16); nothing was processed.\n"


def test_spec0006_ac7_ctrl_c_before_the_folder_exits_130(spy_process_run, capsys):
    recording, _, _ = spy_process_run

    def interrupted_process(audio_path, **arguments):
        raise KeyboardInterrupt

    exit_code = main(["process", str(recording)], process=interrupted_process)

    assert exit_code == 130
    assert capsys.readouterr().err == "Interrupted.\n"


def test_spec0006_ac7_ctrl_c_during_a_stage_names_the_meeting_folder(tmp_path, monkeypatch, capsys):
    exit_code = run_with_fakes(tmp_path, monkeypatch, transcriber=RaisingTranscriber(KeyboardInterrupt()))

    folder = tmp_path / "data" / "meetings" / "2026-10-12_1430_a1b2"
    assert exit_code == 130
    assert capsys.readouterr().err.splitlines()[-2:] == ["Interrupted.", f"Meeting folder: {folder}"]


def test_spec0006_ac10_running_twice_on_one_file_gives_two_meetings_and_two_notes(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("MURMUR_CONFIG", str(write_test_config(tmp_path)))
    recording = write_recording(tmp_path)
    fake_process = functools.partial(
        process_file, transcribe=FakeTranscriber(), make_provider=FakeProviderFactory(), now=lambda: FIXED_NOW
    )

    first = main(["process", str(recording)], process=fake_process)
    second = main(["process", str(recording)], process=fake_process)

    note_paths = capsys.readouterr().out.splitlines()
    meeting_folders = list((tmp_path / "data" / "meetings").iterdir())
    assert (first, second) == (0, 0)
    assert len(set(note_paths)) == 2
    assert all(Path(path).is_file() for path in note_paths)
    assert len(meeting_folders) == 2
