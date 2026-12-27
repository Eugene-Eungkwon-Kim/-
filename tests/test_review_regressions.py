"""검토에서 재현한 결함의 회귀 테스트. 앞의 네 건은 사용자가 파일을 잃는 경우다."""

import errno
import json
import os
import shutil
import subprocess
import sys
import time
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

import cleanup
from helpers import TempTreeTestCase, make_mp4, write
from phonesort import adb
from phonesort.dates import video_date
from phonesort.journal import JOURNAL_NAME, Journal
from phonesort.organizer import Organizer

ROOT = Path(__file__).resolve().parents[1]
JAN = datetime(2024, 1, 15, 14, 30, 22)
FEB = datetime(2024, 2, 1, 9, 0, 0)


def contents(root: Path) -> list[bytes]:
    return [p.read_bytes() for p in root.rglob("*") if p.is_file() and p.name != JOURNAL_NAME]


class DataLossTest(TempTreeTestCase):
    def organize(self, source=None, **kwargs):
        return Organizer(source or self.source, self.dest, log=self.quiet, **kwargs).run()

    def test_cleanup_keeps_a_file_whose_twin_sits_in_a_cache_folder(self):
        write(self.source / "cache" / "abc.jpg", b"only-photo", JAN)
        real = write(self.source / "Documents" / "contract.jpg", b"only-photo", FEB)

        data = cleanup.scan(self.source)
        groups, _ = cleanup.find_duplicates(cleanup.duplicate_candidates(data))
        cleanup.apply_cleanup(self.source, data, groups)

        self.assertTrue(real.exists())

    def test_reorganizing_the_result_never_deletes_the_only_copy(self):
        write(self.source / "a" / "IMG_1.jpg", b"photo", JAN)
        write(self.source / "b" / "IMG_1.jpg", b"photo", JAN)
        self.organize()
        for extra in (self.dest / "중복").rglob("*.jpg"):
            extra.unlink()

        self.organize(source=self.dest / "사진", delete_duplicates=True)

        self.assertEqual(contents(self.dest), [b"photo"])

    def test_a_keeper_edited_since_the_move_is_not_trusted(self):
        write(self.source / "a" / "IMG_1.jpg", b"OLD-content", JAN)
        write(self.source / "b" / "IMG_1.jpg", b"OLD-content", JAN)
        self.organize()
        moved = next((self.dest / "사진").rglob("*.jpg"))
        moved.write_bytes(b"NEW-content")
        for extra in (self.dest / "중복").rglob("*.jpg"):
            extra.unlink()
        write(self.source / "restored" / "IMG_1_backup.jpg", b"OLD-content", JAN)

        self.organize(delete_duplicates=True)

        self.assertIn(b"OLD-content", contents(self.dest) + contents(self.source))

    def test_a_copy_that_is_the_keeper_itself_is_left_alone(self):
        only = write(self.source / "IMG_1.jpg", b"photo", JAN)
        organizer = Organizer(self.source, self.dest, log=self.quiet, delete_duplicates=True)

        organizer._handle_duplicates({only: only}, {}, {only: only})

        self.assertTrue(only.exists())


class ResumeTest(TempTreeTestCase):
    def organize(self):
        return Organizer(self.source, self.dest, log=self.quiet).run()

    def test_a_new_photo_reusing_a_name_is_organized(self):
        first = write(self.source / "DCIM" / "IMG_0001.jpg", b"first", JAN)
        self.organize()
        write(first, b"second-shot", FEB)

        stats = self.organize()

        self.assertEqual((stats.moved, stats.skipped), (1, 0))

    def test_the_same_file_put_back_is_still_skipped(self):
        first = write(self.source / "DCIM" / "IMG_0001.jpg", b"first", JAN)
        self.organize()
        write(first, b"first", JAN)

        self.assertEqual(self.organize().skipped, 1)

    def test_journal_cut_inside_a_korean_character_still_reads(self):
        self.dest.mkdir(parents=True, exist_ok=True)
        path = self.dest / JOURNAL_NAME
        line = json.dumps({"action": "move", "source": "사진"}, ensure_ascii=False).encode()
        path.write_bytes(line[: line.index("사".encode()) + 1])

        with Journal(path) as journal:
            journal.record("move", Path("next.jpg"))

        self.assertEqual(Journal(path).completed_sources(), {"next.jpg"})


class AndroidPullTest(TempTreeTestCase):
    def test_a_failed_pull_is_set_aside_and_reported(self):
        def fake(*args, **_):
            if args[0] == "pull":
                write(Path(args[-1]) / "big.mp4", b"trunc")
                return 1, "connection reset"
            return 0, "/sdcard/DCIM"

        with mock.patch.object(adb, "adb", fake), mock.patch.object(adb, "ANDROID_PATHS", ["/sdcard/DCIM"]):
            raw_root, pulled, failed = adb.pull_all(self.dest)

        visible = [p for p in raw_root.rglob("*.mp4")
                   if not any(part.startswith(".") for part in p.relative_to(raw_root).parts)]
        self.assertEqual((pulled, failed, visible), (0, ["/sdcard/DCIM"], []))
        self.assertEqual(len(list(raw_root.rglob("big.mp4"))), 1)


@unittest.skipUnless(hasattr(time, "tzset"), "프로세스 시간대를 바꿀 수 있는 OS 에서만")
class VideoTimeTest(TempTreeTestCase):
    def setUp(self):
        super().setUp()
        self.zone = mock.patch.dict(os.environ, {"TZ": "Asia/Seoul"})
        self.zone.start()
        time.tzset()
        self.addCleanup(time.tzset)
        self.addCleanup(self.zone.stop)

    def test_mvhd_utc_time_is_shown_as_local_time(self):
        clip = self.src("clip.mp4", make_mp4(datetime(2023, 12, 31, 20, 0, 0)))

        self.assertEqual(video_date(clip), datetime(2024, 1, 1, 5, 0, 0))


class CrossDeviceMoveTest(TempTreeTestCase):
    """다른 드라이브로 옮기다 디스크가 차는 상황. rename 이 안 되면 복사가 된다."""

    def organize_with(self, copy):
        cross = OSError(errno.EXDEV, "cross-device")
        with mock.patch("os.rename", side_effect=cross), mock.patch("shutil.copy2", copy):
            return Organizer(self.source, self.dest, log=self.quiet).run()

    def test_a_failed_copy_leaves_no_truncated_file_and_keeps_the_source(self):
        photo = self.src("IMG_1.jpg", b"0123456789", JAN)

        def disk_full(source, target, **_):
            Path(target).write_bytes(b"0123")
            raise OSError(errno.ENOSPC, "No space left on device")

        stats = self.organize_with(disk_full)

        self.assertEqual((stats.errors, photo.read_bytes()), (1, b"0123456789"))
        self.assertEqual(contents(self.dest), [])

    def test_a_short_copy_without_an_error_keeps_the_source(self):
        photo = self.src("IMG_1.jpg", b"0123456789", JAN)

        stats = self.organize_with(lambda source, target, **_: Path(target).write_bytes(b"0123"))

        self.assertEqual((stats.errors, photo.exists()), (1, True))
        self.assertEqual(contents(self.dest), [])

    def test_a_good_copy_arrives_and_removes_the_source(self):
        photo = self.src("IMG_1.jpg", b"0123456789", JAN)

        stats = self.organize_with(shutil.copy2)

        self.assertEqual((stats.moved, photo.exists()), (1, False))
        self.assertEqual(contents(self.dest), [b"0123456789"])


class CommandLineTest(TempTreeTestCase):
    def run_script(self, *args, encoding="utf-8", cwd=None):
        env = {**os.environ, "PYTHONIOENCODING": encoding, "PYTHONDONTWRITEBYTECODE": "1"}
        return subprocess.run([sys.executable, str(ROOT / args[0]), *args[1:]], env=env,
                              cwd=cwd or self.source, capture_output=True, timeout=60)

    def test_cp949_output_does_not_stop_a_run_halfway(self):
        write(self.source / "p" / "b_😀.jpg", b"one", JAN)
        write(self.source / "p" / "c.jpg", b"two", JAN)

        done = self.run_script("organize.py", "p", "out", encoding="cp949")

        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(list((self.source / "p").glob("*.jpg")), [])

    def test_cp949_output_does_not_crash_the_reports(self):
        write(self.source / "p" / "a.jpg", b"one", JAN)

        done = self.run_script("cleanup.py", "p", encoding="cp949")

        self.assertEqual(done.returncode, 0, done.stderr)

    def test_run_py_passes_on_failure_from_any_directory(self):
        done = self.run_script("run.py", "organize", "missing", "out")

        self.assertNotEqual(done.returncode, 0)
        self.assertNotIn(b"can't open file", done.stderr)


if __name__ == "__main__":
    unittest.main()
