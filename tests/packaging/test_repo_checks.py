"""验证开发检查的用例选择、报告和发行限制。"""
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
import sys
import os
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import check_repo
from tests.packaging import test_release


class RepoChecks(unittest.TestCase):
    def test_test_runner_isolates_user_settings_and_restores_environment(self):
        before = dict(os.environ)
        def inside(release, offline):
            self.assertEqual(os.environ["HOME"], os.environ["USERPROFILE"])
            self.assertNotEqual(os.environ["HOME"], before.get("HOME"))
            self.assertFalse((Path.home()/".xia").exists())
            self.assertNotIn("MUXIA_TEST_NOTICE_SKILL", os.environ)
        with patch.dict(os.environ, MUXIA_TEST_NOTICE_SKILL="unused"), \
                patch.object(check_repo, "_run_tests", side_effect=inside) as run:
            check_repo.check_tests(False, offline=True)
            run.assert_called_once()
            self.assertEqual(os.environ["MUXIA_TEST_NOTICE_SKILL"], "unused")
        self.assertEqual(dict(os.environ),before)

    def test_offline_keeps_local_packaging_checks_and_same_named_tests(self):
        class LocalCheck(unittest.TestCase):
            def test_recover_actual_file_and_origin(self):
                pass

        packaging = test_release.ReleaseTests
        local = packaging("test_incomplete_notices_block_both_packages")
        needs_git = packaging("test_historical_tests_use_the_release_tag_even_if_worktree_differs")
        same_name = LocalCheck("test_recover_actual_file_and_origin")
        suite = unittest.TestSuite([unittest.TestSuite([local, needs_git]), same_name])
        report = StringIO()
        with redirect_stdout(report):
            kept = list(check_repo._offline_cases(suite))
        self.assertEqual(kept, [local, same_name])
        self.assertIn(needs_git.id(), report.getvalue())
        self.assertIn("Git", report.getvalue())

    def test_runtime_skip_reports_reason_and_blocks_release(self):
        class MissingTool(unittest.TestCase):
            @unittest.skip("缺少虚构工具")
            def test_example(self):
                pass

        for release in (False, True):
            with self.subTest(release=release):
                case = MissingTool("test_example")
                report = StringIO()
                with patch.object(unittest.defaultTestLoader, "discover", return_value=unittest.TestSuite([case])), \
                        patch.object(check_repo, "ROOT", Path(__file__).parent), \
                        redirect_stdout(report), redirect_stderr(StringIO()):
                    if release:
                        with self.assertRaisesRegex(ValueError, "跳过 1"):
                            check_repo.check_tests(True)
                    else:
                        check_repo.check_tests(False)
                self.assertIn(case.id(), report.getvalue())
                self.assertIn("缺少虚构工具", report.getvalue())
