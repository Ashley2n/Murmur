"""The public entry `render_note`: naming collisions, same-meeting reuse and the end-to-end path (spec 0005 T4)."""

import logging
import os
from datetime import date
from pathlib import Path

import pytest

from murmur.config import PathsConfig
from murmur.render import RenderFailed, render_note
from test_render_markdown import FIXTURES, make_details, make_summary, make_transcript

MEETING_ID = "2026-10-12_1430_a1b2"
OTHER_MEETING_ID = "2026-10-12_1500_c0de"
NOTE_NAME = "2026-10-12-acme-q4-scope-review.md"
TMP_NAME = f".{MEETING_ID}.md.tmp"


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
def folder(vault) -> Path:
    return vault / "02-Areas" / "Meetings"


def render(paths, **detail_overrides) -> Path:
    return render_note(make_summary(), make_transcript(), make_details(**detail_overrides), paths, today=fixed_today)


def names_in(folder: Path) -> list[str]:
    return sorted(entry.name for entry in folder.iterdir())


def test_render_note_writes_the_golden_note_and_creates_the_readme(paths, folder):
    path = render(paths)

    assert path == folder / NOTE_NAME
    assert path.read_bytes() == (FIXTURES / "general-note.md").read_bytes()
    assert names_in(folder) == [NOTE_NAME, "README.md"]


@pytest.mark.parametrize(
    ("summary_overrides", "reason"),
    [
        ({"prompt_version": "general@0"}, "prompt_version_mismatch"),
        ({"content": {"title": "No other fields"}}, "invalid_summary"),
    ],
)
def test_ac11_bad_summary_raises_before_anything_is_written_to_the_vault(paths, vault, summary_overrides, reason):
    summary = make_summary(**summary_overrides)

    with pytest.raises(RenderFailed) as raised:
        render_note(summary, make_transcript(), make_details(), paths, today=fixed_today)

    assert raised.value.reason == reason
    assert list(vault.iterdir()) == []


def render_records(caplog, event: str) -> list[logging.LogRecord]:
    return [record for record in caplog.records if record.name == "murmur.render" and record.getMessage() == event]


def assert_no_title_or_file_name_logged(caplog):
    for record in caplog.records:
        logged = record.getMessage() + repr(record.__dict__)
        assert "Acme Q4 Scope Review" not in logged
        assert "acme-q4-scope-review" not in logged


def test_ac14_render_note_logs_note_written_with_meeting_id_and_no_title(paths, caplog):
    caplog.set_level(logging.DEBUG, logger="murmur.render")

    render(paths)

    [record] = render_records(caplog, "note_written")
    assert (record.meeting_id, record.stage) == (MEETING_ID, "writing")
    assert_no_title_or_file_name_logged(caplog)


def test_ac2_a_note_from_another_meeting_is_left_unchanged_and_the_new_one_gets_suffix_2(paths, folder):
    folder.mkdir(parents=True)
    theirs = b"---\nmeeting_id: 2026-10-12_0900_ffff\n---\n\nEdited by hand.\n"
    (folder / NOTE_NAME).write_bytes(theirs)

    path = render(paths)

    assert path == folder / "2026-10-12-acme-q4-scope-review-2.md"
    assert path.read_bytes() == (FIXTURES / "general-note.md").read_bytes()
    assert (folder / NOTE_NAME).read_bytes() == theirs


def test_ac2_a_name_taken_between_check_and_link_moves_to_the_next_suffix(paths, folder, monkeypatch):
    real_link = os.link
    raced = []

    def first_note_name_is_taken_at_link_time(source, target):
        if Path(target).name == NOTE_NAME and not raced:
            raced.append(target)
            raise FileExistsError(target)
        real_link(source, target)

    monkeypatch.setattr(os, "link", first_note_name_is_taken_at_link_time)

    path = render(paths)

    assert path == folder / "2026-10-12-acme-q4-scope-review-2.md"
    assert names_in(folder) == ["2026-10-12-acme-q4-scope-review-2.md", "README.md"]


def test_ac2_every_name_up_to_suffix_99_taken_raises_name_collision_and_changes_nothing(paths, folder):
    folder.mkdir(parents=True)
    (folder / "README.md").write_text("mine\n", encoding="utf-8")
    taken = [NOTE_NAME] + [f"2026-10-12-acme-q4-scope-review-{suffix}.md" for suffix in range(2, 100)]
    for name in taken:
        (folder / name).write_text(f"not ours {name}\n", encoding="utf-8")
    before = {name: (folder / name).read_bytes() for name in names_in(folder)}

    with pytest.raises(RenderFailed) as raised:
        render(paths)

    assert raised.value.reason == "name_collision"
    assert "acme" not in raised.value.detail
    assert {name: (folder / name).read_bytes() for name in names_in(folder)} == before


def test_ac2_suffix_1_is_never_used(paths, folder):
    folder.mkdir(parents=True)
    (folder / NOTE_NAME).write_text("not ours\n", encoding="utf-8")
    (folder / "2026-10-12-acme-q4-scope-review-2.md").write_text("not ours\n", encoding="utf-8")

    path = render(paths)

    assert path.name == "2026-10-12-acme-q4-scope-review-3.md"
    assert not (folder / "2026-10-12-acme-q4-scope-review-1.md").exists()


def test_ac2_suffix_goes_after_the_60_character_slug_cut(paths, folder):
    long_title = "Extraordinarily comprehensive quarterly infrastructure modernization planning retrospective discussion"
    summary = make_summary(content=None)
    summary.content["title"] = long_title
    folder.mkdir(parents=True)
    first = render_note(summary, make_transcript(), make_details(), paths, today=fixed_today)

    second = render_note(summary, make_transcript(), make_details(meeting_id=OTHER_MEETING_ID), paths, today=fixed_today)

    assert first.name == "2026-10-12-extraordinarily-comprehensive-quarterly-infrastructure.md"
    assert second.name == "2026-10-12-extraordinarily-comprehensive-quarterly-infrastructure-2.md"


def note_of(meeting_id: str, body: str = "Edited by hand.\n") -> str:
    return f"---\ntitle: Something\nmeeting_id: {meeting_id}\n---\n\n{body}"


def test_ac10_rerun_for_the_same_meeting_returns_the_existing_note_and_writes_nothing(paths, folder):
    first = render(paths)
    first.write_text(note_of(MEETING_ID), encoding="utf-8")
    before = {name: (folder / name).read_bytes() for name in names_in(folder)}

    again = render(paths)

    assert again == first
    assert {name: (folder / name).read_bytes() for name in names_in(folder)} == before


def test_ac10_a_plain_rerun_of_the_rendered_note_reuses_it(paths, folder):
    first = render(paths)

    assert render(paths) == first
    assert names_in(folder) == [NOTE_NAME, "README.md"]


def test_ac10_crash_and_rerun_reuses_the_note_deletes_the_tmp_and_skips_files_that_are_not_ours(
    paths, folder, caplog
):
    folder.mkdir(parents=True)
    ours = folder / "2026-10-12-renamed-by-hand.md"
    ours.write_text(note_of(MEETING_ID), encoding="utf-8")
    (folder / TMP_NAME).write_text("partial", encoding="utf-8")
    not_ours = {
        "2026-10-12-a-no-frontmatter.md": b"Just text, meeting_id: 2026-10-12_1430_a1b2\n",
        "2026-10-12-b-broken-yaml.md": b"---\nmeeting_id: [unclosed\n---\n\nbody\n",
        "2026-10-12-c-not-a-mapping.md": b"---\n- 2026-10-12_1430_a1b2\n---\n\nbody\n",
        "2026-10-12-d-not-utf8.md": b"---\nmeeting_id: 2026-10-12_1430_a1b2\xff\n---\n\nbody\n",
        "2026-10-12-e-other-meeting.md": note_of(OTHER_MEETING_ID).encode("utf-8"),
    }
    for name, data in not_ours.items():
        (folder / name).write_bytes(data)
    (folder / "2026-10-12-f-a-folder.md").mkdir()
    caplog.set_level(logging.DEBUG, logger="murmur.render")

    path = render(paths)

    assert path == ours
    assert ours.read_text(encoding="utf-8") == note_of(MEETING_ID)
    assert {name: (folder / name).read_bytes() for name in not_ours} == not_ours
    assert names_in(folder) == sorted([*not_ours, "2026-10-12-f-a-folder.md", ours.name])
    [record] = render_records(caplog, "note_reused")
    assert (record.meeting_id, record.stage) == (MEETING_ID, "writing")
    assert render_records(caplog, "note_written") == []
    assert_no_title_or_file_name_logged(caplog)
    assert all("renamed-by-hand" not in record.getMessage() + repr(record.__dict__) for record in caplog.records)


def test_ac10_two_notes_with_this_meeting_id_return_the_first_in_sorted_name_order(paths, folder):
    folder.mkdir(parents=True)
    (folder / "2026-10-12-zeta.md").write_text(note_of(MEETING_ID), encoding="utf-8")
    (folder / "2026-10-12-alpha.md").write_text(note_of(MEETING_ID), encoding="utf-8")

    assert render(paths) == folder / "2026-10-12-alpha.md"


def test_ac10_a_note_with_this_meeting_id_under_another_date_is_not_reused(paths, folder):
    folder.mkdir(parents=True)
    (folder / "2026-10-11-moved.md").write_text(note_of(MEETING_ID), encoding="utf-8")

    assert render(paths) == folder / NOTE_NAME


def test_ac10_an_unreadable_file_is_skipped(paths, folder):
    folder.mkdir(parents=True)
    locked = folder / "2026-10-12-locked.md"
    locked.write_text(note_of(MEETING_ID), encoding="utf-8")
    locked.chmod(0)
    try:
        path = render(paths)
    finally:
        locked.chmod(0o644)

    assert path == folder / NOTE_NAME


def test_ac9_failed_link_through_render_note_leaves_no_tmp_and_no_note(paths, folder, monkeypatch):
    real_link = os.link

    def link_fails_for_the_note(source, target):
        if Path(target).name != "README.md":
            raise OSError("disk full")
        real_link(source, target)

    monkeypatch.setattr(os, "link", link_fails_for_the_note)

    with pytest.raises(OSError, match="disk full"):
        render(paths)

    assert names_in(folder) == ["README.md"]


def test_ac9_tmp_that_cannot_be_removed_after_the_link_returns_the_note_and_warns(paths, folder, monkeypatch, caplog):
    real_unlink = Path.unlink

    def unlink_fails_for_the_note_tmp(self, missing_ok=False):
        if self.name == TMP_NAME:
            raise PermissionError("locked")
        real_unlink(self, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", unlink_fails_for_the_note_tmp)
    caplog.set_level(logging.INFO, logger="murmur.render")

    path = render(paths)

    assert path.read_bytes() == (FIXTURES / "general-note.md").read_bytes()
    [warning] = render_records(caplog, "note_tmp_not_removed")
    assert warning.levelno == logging.WARNING
    assert (warning.meeting_id, warning.stage) == (MEETING_ID, "writing")


def test_ac10_leftover_tmp_that_cannot_be_removed_on_reuse_warns_and_still_returns_the_note(
    paths, folder, monkeypatch, caplog
):
    first = render(paths)
    (folder / TMP_NAME).write_text("partial", encoding="utf-8")
    real_unlink = Path.unlink

    def unlink_fails_for_the_note_tmp(self, missing_ok=False):
        if self.name == TMP_NAME:
            raise PermissionError("locked")
        real_unlink(self, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", unlink_fails_for_the_note_tmp)
    caplog.set_level(logging.INFO, logger="murmur.render")

    assert render(paths) == first
    [warning] = render_records(caplog, "note_tmp_not_removed")
    assert warning.levelno == logging.WARNING
    assert (warning.meeting_id, warning.stage) == (MEETING_ID, "writing")
    assert len(render_records(caplog, "note_reused")) == 1
