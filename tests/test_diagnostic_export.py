from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path
import threading
from unittest.mock import Mock
from uuid import uuid4
from zipfile import ZipFile

import pytest

from live_subtitles import __version__, diagnostic_export as export
from live_subtitles.subtitles import CaptionArchive


@pytest.fixture
def folders(tmp_path):
    logs, srt, downloads = (tmp_path / name for name in ("logs", "课堂", "Загрузки"))
    logs.mkdir()
    (logs / "application.log").write_bytes(b"application")
    return logs, srt, downloads


def lesson(directory, number):
    archive = CaptionArchive(directory, lambda _: pytest.fail("SRT write failed"))
    if number:
        assert archive.save(1, 0., 1., f"Пример {number}")
        assert archive.save(1, 0., 1., f"Пример {number}", f"示例 {number}")
    return archive.bilingual.path


def test_every_recording_with_both_srt_files_rotated_logs_and_snapshot(folders):
    logs, srt, downloads = folders
    extras = ["application.log.1", "worker-102.log.2", "fault-gui-51.log", "fault-worker-102.log",
              "launcher-12.log", "demo.log"]
    for name in extras + ["other.log", "sample.wav", "arbitrary.srt", "settings.json", "earlier.zip"]:
        (logs / name).write_bytes(b"data")
    (logs / "worker-111.log").mkdir()
    current = lesson(srt, 1)
    other = lesson(srt, 2)
    os.utime(other, (2_000_000_000, 2_000_000_000))
    bundle = export.create_bundle(logs, srt, current, downloads, {"gui": {"displayed_subtitles": 1}})
    assert bundle.path.parent == downloads and bundle.path.suffix == ".zip"
    assert bundle.subtitles and not bundle.incomplete
    with ZipFile(bundle.path) as zipped:
        assert zipped.testzip() is None
        summary = json.loads(zipped.read("summary.json"))
        assert summary["version"] == __version__ and summary["metrics"]["gui"]["displayed_subtitles"] == 1
        assert len(summary["recordings"]) == 2 and summary["latest_srt"] == current.name
        expected = {"summary.json", "general/application.log", *("general/" + name for name in extras)}
        for entry in summary["recordings"]:
            prefix = entry["folder"] + "/subtitles/"
            expected.update(prefix + name for name in entry["subtitles"])
            for name in entry["subtitles"]:
                assert zipped.read(prefix + name) == (srt / name).read_bytes()
        assert set(zipped.namelist()) == expected and len(expected) == 6 + len(extras)
    assert other.exists() and (logs / "application.log").read_bytes() == b"application"


def test_restart_exports_earlier_sessions_even_if_mtime_changed_and_never_overwrites(folders):
    logs, srt, downloads = folders
    old = lesson(srt, 1)
    os.utime(old, (100, 100))
    latest = lesson(srt, 2)
    empty = lesson(srt, 0)
    (srt / "unrelated.srt").write_text("ignored")
    bundles = [export.create_bundle(logs, srt, current, downloads, {}) for current in (empty, None)]
    assert bundles[0].path != bundles[1].path
    for bundle in bundles:
        with ZipFile(bundle.path) as zipped:
            summary = json.loads(zipped.read("summary.json"))
            assert len(summary["recordings"]) == 3
            assert sum(name.endswith(".srt") for name in zipped.namelist()) == 4
            assert {name.split("/")[-1] for name in zipped.namelist() if name.endswith(".srt")} == {old.name, latest.name}


def test_send_logs_without_subtitles_and_report_unreadable_files(folders, monkeypatch):
    logs, srt, downloads = folders
    (logs / "worker-5.log").write_bytes(b"locked")
    read = Path.read_bytes

    def locked(path):
        if path.name == "worker-5.log":
            raise PermissionError
        return read(path)

    monkeypatch.setattr(Path, "read_bytes", locked)
    bundle = export.create_bundle(logs, srt, None, downloads, {}, threads_saved=False)
    assert not bundle.subtitles and bundle.incomplete
    with ZipFile(bundle.path) as zipped:
        assert zipped.read("general/application.log") == b"application"
        assert json.loads(zipped.read("summary.json"))["unreadable"] == ["worker-5.log"]


def test_missing_logs_or_blocked_destination_leave_existing_file_untouched(folders):
    logs, srt, downloads = folders
    downloads.write_bytes(b"existing")
    with pytest.raises(OSError):
        export.create_bundle(logs, srt, None, downloads, {})
    with pytest.raises(OSError):
        export.create_bundle(downloads, srt, None, logs, {})
    assert downloads.read_bytes() == b"existing" and not list(logs.glob("*.zip"))


def test_background_export_selects_completed_zip_only(folders, monkeypatch):
    logs, srt, downloads = folders
    monkeypatch.setattr(export, "log_directory", lambda: logs)
    monkeypatch.setattr(export, "downloads_directory", lambda: downloads)
    launch = Mock()
    monkeypatch.setattr(export.subprocess, "Popen", launch)
    entered, release = threading.Event(), threading.Event()
    original = export.create_bundle

    def delayed(*args, **kwargs):
        entered.set()
        assert release.wait(5)
        return original(*args, **kwargs)

    monkeypatch.setattr(export, "create_bundle", delayed)
    future = export.start_export(srt, None, {}, True, False)
    try:
        assert entered.wait(5) and not future.done()
        launch.assert_not_called()
    finally:
        release.set()
    result = future.result(timeout=5)
    assert result.path.exists() and not result.subtitles
    if os.name == "nt":
        assert launch.call_args.args[0][-2:] == ["/select,", str(result.path)]


def test_split_midnight_rotation_restarted_worker_and_same_second_starts(folders):
    logs, srt, downloads = folders
    srt.mkdir()
    day = datetime(2026, 12, 28, 14, 30)
    first, second, yesterday = "a" * 32, "b" * 32, "c" * 32
    for sid, stamp in ((first, "20261228-080000"), (second, "20261228-080000"),
                       (yesterday, "20261227-235959")):
        (srt / f"subtitles-{stamp}-{sid}.srt").write_text(sid)
    (logs / "application.log.1").write_text(
        "2026-12-27 23:59:59,999 INFO old-app\nold-stack\n"
        "2026-12-28 08:00:00,001 INFO pid=11 thread=MainThread session=- Subtitle session start requested\n"
        f"2026-12-28 08:00:00,020 INFO pid=11 session=- Worker process started; pid=21; session={first}\n")
    (logs / "application.log").write_text(
        "2026-12-28 08:00:00,120 INFO pid=11 session=- first-only\nframe1\nframe2\n"
        "2026-12-28 08:00:00,310 INFO pid=11 session=- Subtitle session stopped; reason=stop\n"
        f"2026-12-28 08:00:00,560 INFO pid=11 session=- Worker process started; pid=22; session={second}\n"
        "2026-12-28 08:01:10,330 INFO pid=11 session=- second-only\n")
    (logs / "worker-11.log").write_text(
        f"2026-12-27 23:59:59,999 INFO pid=99 session={yesterday} old-worker\n"
        f"2026-12-28 08:00:00,123 INFO pid=21 session={first} first-worker\n"
        f"2026-12-28 08:00:00,600 INFO pid=22 session={second} second-worker\n")
    fault = logs / "fault-worker-22.log"
    fault.write_bytes(b"stack for 22")
    os.utime(fault, (day.timestamp(), day.timestamp()))
    previous = logs / "fault-worker-99.log"
    previous.write_bytes(b"old-fault")
    os.utime(previous, (100, 100))
    bundle = export.create_bundle(logs, srt, None, downloads, {}, now=day)
    with ZipFile(bundle.path) as zipped:
        rows = json.loads(zipped.read("summary.json"))["recordings"]
        assert [r["folder"] for r in rows] == ["01_08-00-00", "02_08-00-00"]
        one, two = [b"".join(zipped.read(k) for k in zipped.namelist() if k.startswith(r["folder"] + "/"))
                    for r in rows]
        assert first.encode() in one and second.encode() not in one
        assert b"first-only\nframe1\nframe2" in one.replace(b"\r\n", b"\n") and b"first-worker" in one
        assert b"Subtitle session start requested" in one and b"second" not in one
        assert b"second-only" in two and b"second-worker" in two and b"stack for 22" in two
        assert b"first" not in two and b"old-" not in b"".join(zipped.read(k) for k in zipped.namelist())


def test_legacy_match_unambiguous_only_and_russian_only_archive(folders):
    logs, srt, downloads = folders
    (srt / "russian").mkdir(parents=True)
    first = "subtitles-20261228-083002-" + "1" * 32 + ".srt"
    (srt / "russian" / first).write_bytes(b"ru-only")
    for sid in ("2", "3"):
        (srt / ("subtitles-20261228-100000-" + sid * 32 + ".srt")).write_bytes(b"ambiguous")
    (logs / "application.log").write_text(
        f"2026-12-28 08:30:01,992 INFO pid=1 session=- Worker process started; pid=11; session={'a'*32}\n"
        f"2026-12-28 10:00:00,123 INFO pid=2 session=- Worker process started; pid=12; session={'b'*32}\n")
    bundle = export.create_bundle(logs, srt, None, downloads, {}, now=datetime(2026, 12, 28, 12))
    with ZipFile(bundle.path) as zipped:
        summary = json.loads(zipped.read("summary.json"))
        assert len(summary["recordings"]) == 3
        assert zipped.read("01_08-30-01/subtitles/russian/" + first) == b"ru-only"
        assert b"pid=11" in zipped.read("01_08-30-01/logs/application.log")
        assert b"pid=12" in zipped.read("general/application.log")


def test_no_fallback_to_previous_day_even_if_current_and_newest(folders):
    logs, srt, downloads = folders
    srt.mkdir()
    prior = srt / ("subtitles-20261227-183000-" + "1" * 32 + ".srt")
    prior.write_bytes(b"previous-day")
    (logs / "application.log").write_text(
        "2026-12-27 22:20:30,000 INFO previous-day\n"
        "2026-12-28 00:00:01,100 INFO today\n")
    bundle = export.create_bundle(logs, srt, prior, downloads, {}, now=datetime(2026, 12, 28, 1))
    assert not bundle.subtitles
    with ZipFile(bundle.path) as zipped:
        assert b"previous-day" not in b"".join(zipped.read(k) for k in zipped.namelist())
        assert b"today" in zipped.read("general/application.log")
        assert json.loads(zipped.read("summary.json"))["recordings"] == []


def test_new_session_uses_worker_id_on_both_archives_even_without_readable_logs(folders):
    logs, srt, downloads = folders
    sid = uuid4()
    archive = CaptionArchive(srt, lambda _: pytest.fail("SRT write failed"), session_id=sid)
    assert archive.save(1, 0., 1., "Урок")
    assert archive.save(1, 0., 1., "Урок", "课堂")
    assert archive.source.path.name == archive.bilingual.path.name
    assert archive.source.path.name.endswith(f"-{sid.hex}.srt")
    result = export.create_bundle(logs / "unavailable", srt, archive.bilingual.path, downloads, {})
    assert result.subtitles and result.incomplete
    with ZipFile(result.path) as zipped:
        summary = json.loads(zipped.read("summary.json"))
        assert summary["unreadable"] == ["logs"]
        assert [r["session"] for r in summary["recordings"]] == [sid.hex]


def test_recordings_with_no_subtitles_are_exported_separately(folders):
    logs, srt, downloads = folders
    first, second = uuid4().hex, uuid4().hex
    (logs / "worker-122.log").write_text(
        f"2026-12-28 11:00:07,222 INFO pid=3 session={first} Worker started\n"
        f"2026-12-28 12:03:01,011 INFO pid=4 session={second} Worker started\n")
    result = export.create_bundle(logs, srt, None, downloads, {}, now=datetime(2026, 12, 28, 13))
    assert not result.subtitles
    with ZipFile(result.path) as zipped:
        assert first.encode() in zipped.read("01_11-00-07/logs/worker-122.log")
        assert second.encode() in zipped.read("02_12-03-01/logs/worker-122.log")
