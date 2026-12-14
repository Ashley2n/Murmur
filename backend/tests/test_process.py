import json
from datetime import UTC, date, datetime

import pytest
import yaml
from process_helpers import (
    FIXED_NOW,
    RECORDED_TIMESTAMP,
    FakeProviderFactory,
    FakeTranscriber,
    write_recording,
    write_test_config,
)

from murmur.config import load_settings
from murmur.process import create_meeting_folder, process_file
from murmur.providers.base import ProviderError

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


def test_spec0006_adr009_confidential_reaches_the_router_before_any_work(tmp_path):
    def refusing_router(settings, *, confidential):
        assert confidential is True
        raise ProviderError("confidential_refused", "never to a cloud provider")

    transcriber = FakeTranscriber()
    with pytest.raises(ProviderError):
        run_process_file(tmp_path, confidential=True, make_provider=refusing_router, transcribe=transcriber)

    assert transcriber.calls == []
    assert not (tmp_path / "data" / "meetings").exists()
