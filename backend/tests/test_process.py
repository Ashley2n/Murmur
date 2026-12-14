import json
from datetime import UTC, date, datetime

import pytest
import yaml
import keyring.errors
from process_helpers import (
    FIXED_NOW,
    RECORDED_TIMESTAMP,
    TRANSCRIPT_WORDS,
    FakeProviderFactory,
    FakeTranscriber,
    RaisingProviderFactory,
    RaisingTranscriber,
    validation_error_quoting,
    write_recording,
    write_test_config,
)

from murmur.config import load_settings
from murmur.process import (
    ConfidentialRefused,
    ProcessFailed,
    SetupFailed,
    create_meeting_folder,
    process_file,
    running_stage,
)
from murmur.providers.base import ProviderError
from murmur.summarize import SummarizationFailed
from murmur.transcribe import TranscriptionFailed

RECORDED_AT = datetime(2026, 10, 12, 14, 30, tzinfo=UTC)


def tokens(*values):
    remaining = list(values)
    return lambda: remaining.pop(0)


def test_spec0006_ac3_creates_meetings_root_and_meeting_folder(tmp_path):
    meetings_root = tmp_path / "data" / "meetings"

    meeting_id, folder = create_meeting_folder(meetings_root, RECORDED_AT, tokens("a1b2"))

    assert meeting_id == "2026-10-12_1430_a1b2"
    assert folder == meetings_root / meeting_id
    assert folder.is_dir()


def test_spec0006_ac3_existing_folder_draws_a_new_token(tmp_path):
    meetings_root = tmp_path / "meetings"
    (meetings_root / "2026-10-12_1430_a1b2").mkdir(parents=True)
    (meetings_root / "2026-10-12_1430_a1b2" / "keep.txt").write_text("old")

    meeting_id, folder = create_meeting_folder(meetings_root, RECORDED_AT, tokens("a1b2", "c3d4"))

    assert meeting_id == "2026-10-12_1430_c3d4"
    assert folder.is_dir()
    assert (meetings_root / "2026-10-12_1430_a1b2" / "keep.txt").read_text() == "old"


def test_spec0006_ac3_ten_collisions_raise_file_exists_error(tmp_path):
    meetings_root = tmp_path / "meetings"
    (meetings_root / "2026-10-12_1430_a1b2").mkdir(parents=True)
    draws = []

    def same_token():
        draws.append(1)
        return "a1b2"

    with pytest.raises(FileExistsError):
        create_meeting_folder(meetings_root, RECORDED_AT, same_token)

    assert len(draws) == 10
    assert [path.name for path in meetings_root.iterdir()] == ["2026-10-12_1430_a1b2"]


def run_process_file(tmp_path, **overrides):
    recording = write_recording(tmp_path)
    settings = load_settings(write_test_config(tmp_path))
    transcriber = FakeTranscriber()
    provider_factory = FakeProviderFactory()
    progress_lines = []
    arguments = {
        "meeting_type": "general",
        "client": "Acme",
        "confidential": False,
        "settings": settings,
        "transcribe": transcriber,
        "make_provider": provider_factory,
        "now": lambda: FIXED_NOW,
        "token": lambda: "a1b2",
        "progress": progress_lines.append,
    } | overrides
    note_path = process_file(recording, **arguments)
    return note_path, recording, settings, transcriber, provider_factory, progress_lines


def note_frontmatter(note_path):
    return yaml.safe_load(note_path.read_text().split("---\n")[1])


def test_spec0006_ac1_returns_the_note_path_in_the_vault_meetings_folder(tmp_path):
    note_path, _, settings, *_ = run_process_file(tmp_path)

    assert note_path.is_file()
    assert note_path.parent == settings.paths.vault / "02-Areas" / "Meetings"


def test_spec0006_ac1_reports_each_stage_as_it_starts(tmp_path):
    *_, progress_lines = run_process_file(tmp_path)

    assert progress_lines == ["Transcribing…", "Summarizing…", "Writing the note…"]


def test_spec0006_ac2_meeting_id_comes_from_the_file_modified_time(tmp_path):
    note_path, *_ = run_process_file(tmp_path)

    assert note_frontmatter(note_path)["meeting_id"] == "2026-10-12_1430_a1b2"


def test_spec0006_ac3_meeting_folder_holds_exactly_the_three_stage_files(tmp_path):
    _, _, settings, *_ = run_process_file(tmp_path)

    folder = settings.paths.data_root / "meetings" / "2026-10-12_1430_a1b2"
    assert sorted(path.name for path in folder.iterdir()) == ["summary.json", "transcript.json", "transcript.md"]


def test_spec0006_ac3_input_file_is_left_untouched(tmp_path):
    _, recording, *_ = run_process_file(tmp_path)

    assert recording.read_bytes() == b"fake audio bytes"
    assert recording.stat().st_mtime == RECORDED_TIMESTAMP


def test_spec0006_ac4_transcriber_gets_the_file_and_transcription_settings(tmp_path):
    _, recording, settings, transcriber, *_ = run_process_file(tmp_path)

    assert transcriber.calls == [(recording, settings.transcription)]


def test_spec0006_ac4_provider_is_built_for_a_non_confidential_meeting(tmp_path):
    _, _, settings, _, provider_factory, _ = run_process_file(tmp_path)

    assert provider_factory.calls == [{"settings": settings, "confidential": False}]


def test_spec0006_ac4_summary_is_stamped_with_the_injected_now(tmp_path):
    _, _, settings, *_ = run_process_file(tmp_path)

    summary_file = settings.paths.data_root / "meetings" / "2026-10-12_1430_a1b2" / "summary.json"
    assert json.loads(summary_file.read_text())["created_at"] == "2026-10-12T15:30:00Z"


def test_spec0006_ac4_note_shows_meeting_details_and_links_the_transcript(tmp_path):
    note_path, _, settings, *_ = run_process_file(tmp_path, meeting_type="general", client=None)

    frontmatter = note_frontmatter(note_path)
    folder = settings.paths.data_root / "meetings" / "2026-10-12_1430_a1b2"
    assert frontmatter["created"] == date(2026, 10, 12)
    assert frontmatter["meeting_type"] == "general"
    assert frontmatter["client"] is None
    assert frontmatter["confidential"] is False
    assert frontmatter["consent"] is None
    assert f"]({(folder / 'transcript.md').as_uri()})" in note_path.read_text()


def failed_run(tmp_path, **overrides):
    with pytest.raises(ProcessFailed) as failure:
        run_process_file(tmp_path, **overrides)
    return failure.value


MEETINGS_ROOT_NAME = ("data", "meetings")
MEETING_FOLDER_NAME = "2026-10-12_1430_a1b2"


def meeting_folder_of(tmp_path):
    return tmp_path.joinpath(*MEETINGS_ROOT_NAME, MEETING_FOLDER_NAME)


def test_spec0006_ac8_confidential_true_is_refused_before_any_work(tmp_path):
    transcriber = FakeTranscriber()
    provider_factory = FakeProviderFactory()

    failure = failed_run(tmp_path, confidential=True, transcribe=transcriber, make_provider=provider_factory)

    assert isinstance(failure, ConfidentialRefused)
    assert (failure.stage, failure.reason, failure.meeting_folder) == (None, "confidential_refused", None)
    assert provider_factory.calls == []
    assert transcriber.calls == []
    assert not tmp_path.joinpath(*MEETINGS_ROOT_NAME).exists()


def test_spec0006_ac5_recording_gone_before_its_time_is_read_fails_with_nothing_made(tmp_path):
    settings = load_settings(write_test_config(tmp_path))
    provider_factory = FakeProviderFactory()

    with pytest.raises(SetupFailed) as failure:
        process_file(
            tmp_path / "gone.m4a",
            meeting_type="general",
            client=None,
            confidential=False,
            settings=settings,
            transcribe=FakeTranscriber(),
            make_provider=provider_factory,
        )

    assert (failure.value.step, failure.value.reason, failure.value.detail) == (
        "reading_recording",
        "FileNotFoundError",
        "",
    )
    assert failure.value.meeting_folder is None
    assert provider_factory.calls == []
    assert not tmp_path.joinpath(*MEETINGS_ROOT_NAME).exists()


def test_spec0006_ac6_missing_key_fails_at_summarizing_before_folder_or_transcription(tmp_path):
    transcriber = FakeTranscriber()
    error = ProviderError("api_key_missing", "run `murmur set-key openrouter`")

    failure = failed_run(tmp_path, make_provider=RaisingProviderFactory(error), transcribe=transcriber)

    assert (failure.stage, failure.reason, failure.detail) == (
        "summarizing",
        "api_key_missing",
        "run `murmur set-key openrouter`",
    )
    assert failure.meeting_folder is None
    assert transcriber.calls == []
    assert not tmp_path.joinpath(*MEETINGS_ROOT_NAME).exists()


def test_spec0006_ac6_locked_keychain_fails_at_summarizing_with_class_name_and_no_detail(tmp_path):
    error = keyring.errors.KeyringLocked("Keychain locked for murmur")

    failure = failed_run(tmp_path, make_provider=RaisingProviderFactory(error))

    assert (failure.stage, failure.reason, failure.detail) == ("summarizing", "KeyringLocked", "")
    assert not tmp_path.joinpath(*MEETINGS_ROOT_NAME).exists()


def test_spec0006_ac6_os_error_building_the_provider_gives_class_name_and_no_detail(tmp_path):
    error = PermissionError("Operation not permitted: /Users/someone/Library/Keychains")

    failure = failed_run(tmp_path, make_provider=RaisingProviderFactory(error))

    assert (failure.stage, failure.reason, failure.detail) == ("summarizing", "PermissionError", "")
    assert not tmp_path.joinpath(*MEETINGS_ROOT_NAME).exists()


def test_spec0006_ac6_meeting_folder_that_cannot_be_made_fails_with_no_stage(tmp_path):
    meeting_folder_of(tmp_path).mkdir(parents=True)
    transcriber = FakeTranscriber()

    failure = failed_run(tmp_path, transcribe=transcriber)

    assert isinstance(failure, SetupFailed)
    assert (failure.step, failure.reason, failure.detail) == ("creating_meeting_folder", "FileExistsError", "")
    assert failure.meeting_folder is None
    assert transcriber.calls == []


def test_spec0006_ac7_transcription_failure_keeps_the_empty_meeting_folder(tmp_path):
    error = TranscriptionFailed("no_speech", "no speech found in the recording")

    failure = failed_run(tmp_path, transcribe=RaisingTranscriber(error))

    folder = meeting_folder_of(tmp_path)
    assert (failure.stage, failure.reason, failure.detail) == (
        "transcribing",
        "no_speech",
        "no speech found in the recording",
    )
    assert failure.meeting_folder == folder
    assert list(folder.iterdir()) == []


def test_spec0006_ac7_unknown_error_in_a_stage_gives_class_name_and_no_detail(tmp_path):
    failure = failed_run(tmp_path, transcribe=RaisingTranscriber(RuntimeError("Metal device lost")))

    assert (failure.stage, failure.reason, failure.detail) == ("transcribing", "RuntimeError", "")
    assert failure.meeting_folder == meeting_folder_of(tmp_path)


def test_spec0006_ac7_os_error_in_a_stage_gives_class_name_and_its_message(tmp_path):
    error = PermissionError("Operation not permitted: test-recording.m4a")

    failure = failed_run(tmp_path, transcribe=RaisingTranscriber(error))

    assert (failure.stage, failure.reason, failure.detail) == (
        "transcribing",
        "PermissionError",
        "Operation not permitted: test-recording.m4a",
    )


def test_spec0006_ac7_nfr08_validation_error_from_meeting_text_carries_no_detail(tmp_path):
    error = validation_error_quoting(TRANSCRIPT_WORDS)

    failure = failed_run(tmp_path, transcribe=RaisingTranscriber(error))

    assert (failure.stage, failure.reason, failure.detail) == ("transcribing", "ValidationError", "")
    assert TRANSCRIPT_WORDS not in str(failure)


def test_spec0006_ac7_invalid_json_keeps_transcript_and_saves_raw_response(tmp_path):
    failure = failed_run(tmp_path, make_provider=FakeProviderFactory(reply_text="not json at all"))

    folder = meeting_folder_of(tmp_path)
    assert (failure.stage, failure.reason) == ("summarizing", "invalid_json")
    assert failure.meeting_folder == folder
    assert sorted(path.name for path in folder.iterdir()) == ["raw_response.txt", "transcript.json", "transcript.md"]
    assert "not json at all" in (folder / "raw_response.txt").read_text()
    assert not list((tmp_path / "vault").rglob("*.md"))


def test_spec0006_ac7_render_failure_fails_at_writing_and_keeps_stage_files(tmp_path):
    recording = write_recording(tmp_path)
    settings = load_settings(write_test_config(tmp_path))
    (tmp_path / "vault").rmdir()

    with pytest.raises(ProcessFailed) as failure:
        process_file(
            recording,
            meeting_type="general",
            client=None,
            confidential=False,
            settings=settings,
            transcribe=FakeTranscriber(),
            make_provider=FakeProviderFactory(),
            now=lambda: FIXED_NOW,
            token=lambda: "a1b2",
            progress=lambda line: None,
        )

    folder = meeting_folder_of(tmp_path)
    assert (failure.value.stage, failure.value.reason) == ("writing", "vault_missing")
    assert failure.value.meeting_folder == folder
    assert sorted(path.name for path in folder.iterdir()) == ["summary.json", "transcript.json", "transcript.md"]


def test_spec0006_ac7_ctrl_c_during_a_stage_carries_the_meeting_folder(tmp_path):
    with pytest.raises(KeyboardInterrupt) as interrupt:
        run_process_file(tmp_path, transcribe=RaisingTranscriber(KeyboardInterrupt()))

    assert interrupt.value.meeting_folder == meeting_folder_of(tmp_path)


def test_spec0006_ac7_raw_response_is_saved_only_for_invalid_json(tmp_path):
    error = SummarizationFailed("provider_error", "upstream 502", raw_replies=["a reply"])

    with pytest.raises(ProcessFailed) as failure:
        with running_stage("summarizing", tmp_path):
            raise error

    assert (failure.value.stage, failure.value.reason) == ("summarizing", "provider_error")
    assert list(tmp_path.iterdir()) == []


def test_spec0006_ac7_raw_response_that_cannot_be_saved_keeps_the_invalid_json_failure(tmp_path):
    missing_folder = tmp_path / "gone"
    error = SummarizationFailed("invalid_json", "reply was not JSON", raw_replies=["not json"])

    with pytest.raises(ProcessFailed) as failure:
        with running_stage("summarizing", missing_folder):
            raise error

    assert (failure.value.stage, failure.value.reason, failure.value.detail) == (
        "summarizing",
        "invalid_json",
        "reply was not JSON",
    )
    assert failure.value.raw_response_error == "FileNotFoundError"
    assert failure.value.meeting_folder == missing_folder
