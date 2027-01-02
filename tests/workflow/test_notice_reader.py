"""隔离撤权时序和前版恢复。显式指定完整正式包时用同组输入实跑，否则只模拟协议。"""
from hashlib import sha256
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from muxia import notice, notice_policy as policy, notice_reader as reader, special, special_evidence, storage
from tests.workflow import test_notice
from tests.workflow.test_special_evidence import handle_metadata


class NoticeBundle(unittest.TestCase):
    def test_verify_real_files_before_and_after_content_change(self):
        # 默认 CI 没有正式包。只替换期望摘要，保留实际的目录、打开和整包核对。
        root = Path(self.enterContext(TemporaryDirectory())).resolve()
        manifest = []
        for name in reader._FILES:
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            data = name.encode()
            path.write_bytes(data)
            manifest.append(f"{sha256(data).hexdigest()}  {name}\n")
        with patch.object(reader, "BUNDLE", sha256("".join(manifest).encode()).hexdigest()):
            self.assertEqual(len(reader.verify(root)), 64)
            with patch.object(storage, "_WINDOWS_SPLIT_CTIME", True):
                with handle_metadata(dict(st_ctime_ns=100)):
                    self.assertEqual(len(reader.verify(root)), 64)
                with handle_metadata(dict(st_ctime_ns=100), dict(st_ctime_ns=200)), \
                        self.assertRaisesRegex(ValueError, "读取期间"):
                    reader.verify(root)
            (root / "SKILL.md").write_bytes(b"skill.md")
            with self.assertRaisesRegex(ValueError, "整包摘要"):
                reader.verify(root)


class NoticeReader(unittest.TestCase):
    new = test_notice.Adoption.new
    change = test_notice.Adoption.change
    start = test_notice.Adoption.start
    check = test_notice.Adoption.check
    book = test_notice.Adoption.book

    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.enterContext(patch.dict(os.environ, HOME=str(self.home), USERPROFILE=str(self.home)))
        self.root = self.home/"虚构系列"
        self.scope = self.root, "EP01"
        folder = os.environ.get("MUXIA_TEST_NOTICE_SKILL")
        if not folder:
            folder = self.home/"模拟包"
            self.enterContext(patch.object(reader,"_bundle",return_value=("c"*64, {})))
            self.launch = self.enterContext(patch.object(reader.subprocess,"Popen"))
            self.launch.return_value.returncode = 0
            self.launch.return_value.communicate.side_effect = self.response
        self.change(choice="new",directory=folder,run=True,save=True)
        self.new()
        self.start()

    def response(self, payload, timeout):
        """从实际命令参数和标准输入恢复。仅实现本例走到的协议分支。"""
        args = self.launch.call_args.args[0]
        raw = json.loads(args[args.index("--work")+1])
        work = {key:special.digest(value) for key,value in raw.items()}
        context = json.loads(payload)
        history = {r["work"]["version"]:r for r in context["records"]}
        previous = special.digest(context.get("previous_version"))
        recovery, level = "none", 1
        baseline = {}
        if work["version"] in history:
            baseline = history[work["version"]]
            recovery, level = "current", baseline["extent"]["level"]
        elif previous in history:
            baseline = history[previous]
            recovery, level = "prior", 4
        materials = {row["id"]:dict(unresolved=True) for row in context["materials"]}
        opened = set(baseline.get("open", [])) | {"material/"+name for name in materials}
        origin = {k:work.get(k) for k in ("project","episode","version","entry","target")}
        record = dict(schema="notice-review/1",edition=reader.EDITION,source=reader.SOURCE,
                      work=work,refs={},gaps=[],retired=[],open=sorted(opened),
                      extent=dict(level=level,dimensions=[],origin=special.digest(origin)))
        data = dict(edition=reader.EDITION,source=reader.SOURCE,reused=[],recheck=dict(level=level),
                    record=dict(record,digest=special.digest(record)),
                    handoff=dict(materials=materials,recovery=recovery,excluded={}))
        return json.dumps(data).encode(), b""

    def interrupted(self, *, after=1, scope=(), **query):
        original = special_evidence.hashlib.file_digest
        opened = special_evidence._open
        at_revoke = []
        def digest(*args, **kwargs):
            result = original(*args, **kwargs)
            if hashing.call_count == after:
                self.change(*scope, choice="off")
                at_revoke.append(opens.call_count)
            return result

        before = self.book().original
        with patch.object(special_evidence, "_open", wraps=opened) as opens, \
                patch.object(special_evidence.hashlib, "file_digest", side_effect=digest) as hashing, \
                patch.object(reader.subprocess, "Popen") as launch:
            with self.assertRaises(ValueError):
                self.check(**query)
            self.assertEqual(at_revoke, [opens.call_count])
            launch.assert_not_called()
        self.assertEqual(self.book().original, before)

    def two_files(self):
        files = ["分集/EP01/分镜.yaml", "分集/EP01/另稿.txt"]
        (self.root/files[1]).write_bytes(b"second")
        return files

    def test_preview_stops_before_second_file(self):
        self.interrupted(paths=self.two_files())

    def test_confirmation_stops_before_second_file(self):
        paths = self.two_files()
        self.interrupted(paths=paths, ticket=self.check(paths=paths)["expect"], scope=(self.root,))

    def test_stop_before_reopening_path_during_inspection(self):
        self.interrupted(paths=self.two_files(), after=3)

    def test_stop_while_recovering_prior_evidence(self):
        self.commit(paths=self.two_files(), version="v1")
        self.interrupted(previous="v1")
        # 授权变动不改变已有记录，原查账入口不要求运行读取器。
        self.assertEqual(self.book().context()["state"], "disabled")

    def test_revoke_before_movie_after_review_registration(self):
        run = self.start("07")
        movie = self.root/"分集/EP01/交付/手剪/原件.mp4"
        movie.parent.mkdir(parents=True)
        movie.write_bytes(b"registered")
        item = test_notice.recovery.DeliveryRecovery.register
        review = item(SimpleNamespace(file=movie, root=self.root, run=run), version="v2")
        self.interrupted(paths=None, run=run, review=review["id"])

    def test_revoke_after_reader_before_final_reopen(self):
        ticket = self.check()["expect"]
        before = self.book().original
        read = reader.read
        at_revoke = []
        def withdraw(*args, **kwargs):
            result = read(*args, **kwargs)
            self.change(choice="off")
            at_revoke.append(opens.call_count)
            return result
        with patch.object(reader, "read", withdraw), \
                patch.object(special_evidence, "_open", wraps=special_evidence._open) as opens:
            with self.assertRaises(ValueError):
                self.check(ticket=ticket)
            self.assertEqual(at_revoke, [opens.call_count])
        self.assertEqual(self.book().original, before)

    def test_revoke_after_evidence_before_reader(self):
        original = notice._evidence
        for scope in (self.scope, (self.root,), ()):
            def withdraw(*args):
                evidence = original(*args)
                self.change(*scope,choice="off")
                return evidence
            with self.subTest(layer=len(scope)), patch.object(notice,"_evidence",withdraw), \
                    patch.object(reader,"read") as read:
                with self.assertRaises(ValueError):
                    self.check()
                read.assert_not_called()
            if scope:
                self.change(*scope,choice="inherit",confirm=True,run=True,save=True)
                if len(scope) == 1:
                    self.change(*self.scope,choice="inherit",confirm=True,run=True,save=True)

    def test_revoke_while_preparing_reader_never_starts_process(self):
        original = reader.read
        def revoke(*args, **kwargs):
            self.change(*self.scope,choice="off")
            return original(*args, **kwargs)
        with patch.object(reader,"read",revoke), patch.object(reader.subprocess,"Popen") as launch:
            with self.assertRaises(ValueError):
                self.check()
            launch.assert_not_called()

    def test_missing_lock_does_not_create_a_replacement(self):
        lock = policy._path().with_suffix(".lock")
        lock.unlink()
        with patch.object(reader.subprocess,"Popen") as launch:
            with self.assertRaisesRegex(ValueError,"锁"):
                self.check()
            launch.assert_not_called()
        self.assertFalse(lock.exists())

    def test_original_changes_while_waiting(self):
        original = reader.read
        before = self.book().head
        def replace(*args, **kwargs):
            result = original(*args, **kwargs)
            (self.root/"分集/EP01/分镜.yaml").write_bytes(b"another edition")
            return result
        with patch.object(reader,"read",replace), self.assertRaisesRegex(ValueError,"原件"):
            self.check()
        self.assertEqual(before,self.book().head)

    def commit(self, **query):
        ticket = self.check(**query)["expect"]
        return self.check(ticket=ticket, **query)

    def test_prior_record_full_review_and_original_issue_owner(self):
        first = self.commit(version="v1")
        item = first["pending"][0]
        path = "分集/EP01/另稿.txt"
        (self.root/path).write_bytes(b"new")
        next_cut = dict(previous="v1",paths=[path])
        second = self.commit(**next_cut)
        self.assertEqual(second["reading"]["handoff"]["recovery"],"prior")
        self.assertEqual(second["reading"]["recheck"]["level"],4)
        self.assertEqual([row["branch"] for row in second["related"]],[first["branch"]])
        self.assertNotIn(item["id"],[row["id"] for row in second["pending"]])
        self.assertIn(item["id"],second["reading"]["history_only"])
        again = self.commit(paths=[path])
        self.assertEqual(again["reading"]["handoff"]["recovery"],"current")
        self.assertEqual(again["reading"]["recheck"]["level"],4)
        self.assertFalse(again["changed"])
        special.save(*self.scope,policy.TOPIC,expect=again["head"],closure=dict(
            branch=first["branch"],issue=item["id"],actor="human",proof=first["evidence"],reason="已核对原稿"))
        last = self.commit(version="v3",previous="v2",paths=[path])
        self.assertIn(item["id"],last["reading"]["history_only"])
        self.assertNotIn(item["id"],[r["id"] for r in last["pending"]+last["related"]])
        self.assertEqual(special.select(self.book())["current"]["linked"][item["id"]]["branch"],first["branch"])

    def test_no_prior_across_entry_or_target(self):
        self.commit(version="v1")
        for query in (dict(entry="tall"), dict(target="shot")):
            response = self.check(previous="v1",**query)
            self.assertTrue(response["parent_missing"])
            self.assertEqual(response["reading"]["handoff"]["recovery"],"none")
        with self.assertRaises(ValueError):
            self.check(previous="v2")

    def test_same_path_different_versions_keep_separate_decisions(self):
        first = self.commit(version="v1")
        issue = first["pending"][0]["id"]
        special.save(*self.scope,policy.TOPIC,expect=first["head"],closure=dict(
            branch=first["branch"],issue=issue,actor="human",proof=first["evidence"],reason="仅原版本"))
        (self.root/"分集/EP01/分镜.yaml").write_bytes(b"v2")
        second = self.commit(previous="v1")
        self.assertEqual(second["reading"]["handoff"]["recovery"],"prior")
        self.assertEqual(second["reading"]["recheck"]["level"],4)
        self.assertEqual(second["pending"][0]["id"],issue)
        self.assertEqual(second["pending"][0]["status"],"pending")
        self.assertEqual(second["related"][0]["branch"],first["branch"])
        self.assertEqual(second["related"][0]["status"],"reopened")
        self.assertFalse(self.commit()["changed"])

    def test_legacy_implicit_parent_needs_explicit_confirmation(self):
        for entry in ("wide","tall"):
            self.commit(version="v1",entry=entry)
            self.commit(previous="v1",entry=entry)
        # 旧账曾自动给同名的另一画幅写入前版号。必须明确该画幅的前版才可续核。
        book = self.book()
        # 只改造合成旧档的摘要链，不能把现场并发确认值写入历史。
        document = book.document()
        document["head"] = special.digest(book.identity)
        for event in document["log"]:
            event.pop("scoped_parents",None)
            event["base"] = document["head"]
            document["head"] = special.digest(event)
        book.path.write_text(json.dumps(document), encoding="utf-8")
        with self.assertRaisesRegex(ValueError,"previous-version"):
            self.check(entry="tall")
        self.assertEqual(self.book().document(),document)
        result = self.commit(previous="v1",entry="tall")
        self.assertFalse(result["parent_uncertain"])
        self.assertTrue(result["changed"])
        self.assertFalse(self.commit(entry="tall")["changed"])
