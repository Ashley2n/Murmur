import logging
import os
from datetime import date
from pathlib import Path

import pytest

from murmur.config import PathsConfig
from murmur.render import NoteDetails, RenderedNote, RenderFailed, write_note

MEETING_ID = "2026-10-12_1430_a1b2"
TITLE = "Acme Q4 Scope Review"
NOTE_TEXT = "---\nmeeting_id: 2026-10-12_1430_a1b2\n---\n\n# Acme Q4 Scope Review\n\nBody with ünïcode.\n"


def fixed_today() -> date:
    return date(2026, 10, 13)


@pytest.fixture
def vault(tmp_path) -> Path:
    vault = tmp_path / "vault"
    vault.mkdir()
    return vault


@pytest.fixture
def paths(vault) -> PathsConfig:
    return PathsConfig(vault=vault, vault_meetings_subdir="02-Areas/Meetings")


@pytest.fixture
def details(tmp_path) -> NoteDetails:
    return NoteDetails(
        meeting_id=MEETING_ID,
        meeting_date=date(2026, 10, 12),
        meeting_type="general",
        client="Acme",
        confidential=False,
        consent=None,
        meeting_folder=tmp_path / "data" / "meetings" / MEETING_ID,
    )


@pytest.fixture
def note() -> RenderedNote:
    return RenderedNote(title=TITLE, markdown=NOTE_TEXT)


def meetings_folder(vault: Path) -> Path:
    return vault / "02-Areas" / "Meetings"


def test_ac9_note_is_written_under_the_dated_slug_name_with_exact_text(note, details, paths, vault):
    path = write_note(note, details, paths, today=fixed_today)

    assert path == meetings_folder(vault) / "2026-10-12-acme-q4-scope-review.md"
    assert path.read_bytes() == NOTE_TEXT.encode("utf-8")


EXPECTED_README = """---
type: folder-readme
folder: 02-Areas/Meetings
created: 2026-10-13
---

## Purpose

Meeting notes written by Murmur, one per recording.

## Context

Files are named YYYY-MM-DD-<title>.md. Murmur never overwrites a note, so edit them freely. Transcripts stay in the meeting folder under Murmur's data folder.
"""


def test_ac8_missing_meetings_folder_and_readme_are_created_from_the_template(note, details, paths, vault):
    write_note(note, details, paths, today=fixed_today)

    assert (meetings_folder(vault) / "README.md").read_text(encoding="utf-8") == EXPECTED_README


def test_ac8_existing_readme_file_is_left_byte_for_byte_unchanged(note, details, paths, vault):
    meetings_folder(vault).mkdir(parents=True)
    readme = meetings_folder(vault) / "README.md"
    readme.write_bytes(b"my own readme\n")

    write_note(note, details, paths, today=fixed_today)

    assert readme.read_bytes() == b"my own readme\n"


def test_ac8_readme_that_is_a_folder_is_left_alone(note, details, paths, vault):
    (meetings_folder(vault) / "README.md").mkdir(parents=True)

    path = write_note(note, details, paths, today=fixed_today)

    assert (meetings_folder(vault) / "README.md").is_dir()
    assert path.read_text(encoding="utf-8") == NOTE_TEXT


def test_ac8_readme_created_by_someone_else_meanwhile_is_not_an_error(note, details, paths, vault, monkeypatch):
    real_link = os.link

    def someone_else_makes_the_readme_first(source, target):
        if Path(target).name == "README.md":
            Path(target).write_text("theirs\n", encoding="utf-8")
        real_link(source, target)

    monkeypatch.setattr(os, "link", someone_else_makes_the_readme_first)

    path = write_note(note, details, paths, today=fixed_today)

    assert (meetings_folder(vault) / "README.md").read_text(encoding="utf-8") == "theirs\n"
    assert path.read_text(encoding="utf-8") == NOTE_TEXT
    assert not (meetings_folder(vault) / ".README.md.tmp").exists()


def hidden_and_note_files(vault: Path) -> list[str]:
    return sorted(entry.name for entry in meetings_folder(vault).iterdir() if entry.name != "README.md")


@pytest.mark.parametrize("error", [OSError("disk full"), KeyboardInterrupt()])
def test_ac9_failed_link_leaves_no_tmp_and_no_final_file(note, details, paths, vault, monkeypatch, error):
    real_link = os.link

    def link_fails_for_the_note(source, target):
        if Path(target).name != "README.md":
            raise error
        real_link(source, target)

    monkeypatch.setattr(os, "link", link_fails_for_the_note)

    with pytest.raises(type(error)):
        write_note(note, details, paths, today=fixed_today)

    assert hidden_and_note_files(vault) == []


def test_ac9_failed_write_leaves_no_tmp_and_no_final_file(details, paths, vault):
    # A lone surrogate can't be encoded as UTF-8, so the write itself fails part way.
    broken = RenderedNote(title=TITLE, markdown="partial text \udc80")

    with pytest.raises(UnicodeEncodeError):
        write_note(broken, details, paths, today=fixed_today)

    assert hidden_and_note_files(vault) == []


def test_ac9_leftover_tmp_from_an_earlier_crash_is_overwritten(note, details, paths, vault):
    meetings_folder(vault).mkdir(parents=True)
    (meetings_folder(vault) / f".{MEETING_ID}.md.tmp").write_text("old partial note that is much longer\n" * 50)

    path = write_note(note, details, paths, today=fixed_today)

    assert path.read_text(encoding="utf-8") == NOTE_TEXT
    assert hidden_and_note_files(vault) == ["2026-10-12-acme-q4-scope-review.md"]


def render_records(caplog, event: str) -> list[logging.LogRecord]:
    return [record for record in caplog.records if record.name == "murmur.render" and record.getMessage() == event]


def test_ac9_tmp_that_cannot_be_removed_after_the_link_still_returns_the_note(note, details, paths, vault, monkeypatch, caplog):
    real_unlink = Path.unlink

    def unlink_fails_for_the_note_tmp(self, missing_ok=False):
        if self.name == f".{MEETING_ID}.md.tmp":
            raise PermissionError("locked")
        real_unlink(self, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", unlink_fails_for_the_note_tmp)
    caplog.set_level(logging.INFO, logger="murmur.render")

    path = write_note(note, details, paths, today=fixed_today)

    assert path.read_text(encoding="utf-8") == NOTE_TEXT
    [warning] = render_records(caplog, "note_tmp_not_removed")
    assert warning.levelno == logging.WARNING
    assert (warning.meeting_id, warning.stage) == (MEETING_ID, "writing")


def test_ac14_logs_note_written_and_readme_created_with_meeting_id_and_no_title_or_file_name(
    note, details, paths, vault, caplog
):
    caplog.set_level(logging.DEBUG, logger="murmur.render")

    write_note(note, details, paths, today=fixed_today)

    for event in ("meetings_readme_created", "note_written"):
        [record] = render_records(caplog, event)
        assert (record.meeting_id, record.stage) == (MEETING_ID, "writing")
    for record in caplog.records:
        logged = record.getMessage() + repr(record.__dict__)
        assert TITLE not in logged
        assert "acme-q4-scope-review" not in logged
        assert "README" not in logged.replace("meetings_readme_created", "")


def test_ac14_existing_readme_logs_no_readme_created(note, details, paths, vault, caplog):
    meetings_folder(vault).mkdir(parents=True)
    (meetings_folder(vault) / "README.md").write_text("mine\n", encoding="utf-8")
    caplog.set_level(logging.DEBUG, logger="murmur.render")

    write_note(note, details, paths, today=fixed_today)

    assert render_records(caplog, "meetings_readme_created") == []
    assert len(render_records(caplog, "note_written")) == 1


def all_files_under(root: Path) -> list[Path]:
    return sorted(root.rglob("*"))


@pytest.mark.parametrize("make_vault", ["absent", "a_file"])
def test_ac12_missing_vault_raises_vault_missing_and_creates_nothing(note, details, tmp_path, make_vault):
    vault = tmp_path / "vault"
    if make_vault == "a_file":
        vault.write_text("not a folder\n", encoding="utf-8")
    before = all_files_under(tmp_path)

    with pytest.raises(RenderFailed) as failure:
        write_note(note, details, PathsConfig(vault=vault), today=fixed_today)

    assert failure.value.reason == "vault_missing"
    assert failure.value.detail == str(vault)
    assert all_files_under(tmp_path) == before


@pytest.mark.parametrize("subdir", ["../outside", "<absolute>", "", ".", "02-Areas/../.."])
def test_ac12_meetings_subdir_outside_the_vault_raises_and_creates_nothing(note, details, vault, tmp_path, subdir):
    subdir = subdir.replace("<absolute>", str(tmp_path / "elsewhere"))
    before = all_files_under(tmp_path)

    with pytest.raises(RenderFailed) as failure:
        write_note(note, details, PathsConfig(vault=vault, vault_meetings_subdir=subdir), today=fixed_today)

    assert failure.value.reason == "meetings_outside_vault"
    assert failure.value.detail == subdir
    assert all_files_under(tmp_path) == before


def test_ac12_symlinked_meetings_folder_pointing_outside_the_vault_is_refused(note, details, vault, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (vault / "Meetings").symlink_to(outside)

    with pytest.raises(RenderFailed) as failure:
        write_note(note, details, PathsConfig(vault=vault, vault_meetings_subdir="Meetings"), today=fixed_today)

    assert failure.value.reason == "meetings_outside_vault"
    assert list(outside.iterdir()) == []
