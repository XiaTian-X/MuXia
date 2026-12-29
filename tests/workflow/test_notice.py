"""临时用户、虚构作品。模拟正式读取器的输出，单独核验文件树和协议入口。"""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from muxia import notice, notice_policy as policy, notice_reader as reader, project, special, stages, storage
from tests.workflow import test_special_commands as commands, test_special_delivery as recovery


class Adoption(unittest.TestCase):
    call = commands.SpecialCommands.call

    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.enterContext(patch.dict(os.environ, HOME=str(self.home), USERPROFILE=str(self.home)))
        self.root = self.home / "合成系列"
        self.scope = self.root, "EP01"
        self.context = self.root, "--episode", "EP01"
        self.verify = self.enterContext(patch.object(reader,"verify",return_value="c"*64))
        self.read = self.enterContext(patch.object(reader,"read",side_effect=self.read_rules))

    def read_rules(self, directory, *, work, stage, series, evidence, previous, expected, **kwargs):
        self.assertEqual(series, "episode" in work)
        self.assertEqual(expected, "c"*64)
        current = ["material/"+k for k in evidence]
        where = {k:special.digest(v) for k,v in work.items()}
        where["evidence"] = special.digest(evidence)
        origin = {k:where.get(k) for k in ("project","episode","version","entry","target")}
        data = dict(schema="notice-review/1", edition=reader.EDITION, source=reader.SOURCE,
                    work=where, refs={}, gaps=[], retired=[], open=current,
                    extent=dict(level=1, dimensions=[], origin=special.digest(origin)))
        return dict(record=dict(data,digest=special.digest(data)),current_open=current,
                    rules=["仅本次上下文持有的模拟正文"], recovered=previous is not None)

    def change(self,*scope,choice="adopt",**kwargs):
        return policy.settings(*scope, choice=choice, expect=policy.settings(*scope)["expect"], **kwargs)

    def consent(self,close=False):
        return self.change(choice="new",directory=self.home/"模拟正式包",run=True,save=True,close=close)

    def new(self,kind="series"):
        project.init_project(self.root,kind=kind)
        project.add_episode(*self.scope)

    def start(self,stage="03",slot="EP01"):
        run = stages.open_stage(self.root,stage,slot)["run_id"]
        stages.answer_stage(self.root,run,"human","合成本轮分工",slot)
        return run

    def book(self):
        return special.Ledger(*self.scope,policy.TOPIC)

    def check(self,*,ticket=None,**kwargs):
        inputs = dict(run="R001",version="v2",entry="wide",paths=["分集/EP01/分镜.yaml"])
        inputs.update(kwargs)
        return notice.check(*self.scope,apply=ticket is not None,expect=ticket,**inputs)

    def test_initial_and_unopened(self):
        self.new()
        self.assertFalse(self.call("special","defaults")["allow_run"])
        self.assertFalse((self.home/".xia").exists())
        self.start()
        self.consent()
        self.assertIsNone(self.book().config)
        self.change(self.root,kind="series",choice="inherit",run=True,save=True)
        self.start("04")
        self.assertFalse(self.book().config)
        with self.assertRaisesRegex(ValueError,"确认"):
            self.change(*self.scope,choice="inherit")
        self.change(*self.scope,choice="inherit",confirm=True,run=True,save=True)
        self.assertTrue(self.book().context()["allow_save"])
        self.read.assert_not_called()

    def test_personal_settings_create_each_private_directory(self):
        if os.name == "posix":
            self.addCleanup(os.umask, os.umask(0o022))
        shared = self.home/".xia"
        local = shared/"muxia"
        self.assertEqual(policy.settings()["mode"], "unset")
        with self.assertRaises(ValueError), policy.personal_lock(existing_only=True):
            self.fail("只读操作不能建锁")
        self.assertFalse(shared.exists())

        self.consent()
        if os.name == "posix":
            for directory in (shared, local):
                self.assertEqual(directory.stat().st_mode & 0o777, 0o700)
        self.assertFalse((shared/"projects.json").exists())
        self.assertTrue(policy.settings()["allow_run"])

    def test_personal_settings_preserve_existing_directories_and_registry(self):
        shared = self.home/".xia"
        local = shared/"muxia"
        shared.mkdir(mode=0o700)
        registry = shared/"projects.json"
        registry.write_bytes(b"unrelated")
        self.consent()
        if os.name == "posix":
            self.assertEqual(shared.stat().st_mode & 0o777, 0o700)
            self.assertEqual(local.stat().st_mode & 0o777, 0o700)
            shared.chmod(0o755)
            local.chmod(0o750)
        before = [p.stat().st_mode for p in (shared, local)]
        self.assertTrue(self.change(choice="manual")["allow_run"])
        self.assertEqual([p.stat().st_mode for p in (shared, local)], before)
        self.assertEqual(registry.read_bytes(), b"unrelated")

    def test_existing_series_leaves_four_records_and_freezes_only_after_real_answer(self):
        self.new()
        self.start()
        project.add_episode(self.root,"EP02")
        # 模拟从上版带入的同名老账。四个实际范围都留在同一份旧账中。
        old = self.book()
        board = "分集/EP01/分镜.yaml"
        src = dict(path=board,sha256=sha256((self.root/board).read_bytes()).hexdigest())
        rows = [dict(branch=dict(version="v1",entry=v,**extra),run="R001",
                     evidence={"input":src},issues={},facts={})
                for v in ("wide","tall") for extra in ({},{"target":"scene"})]
        old._append(dict(base=old.head,at="t",config=dict(edition="draft.14",source="1"*64,
                                                        enabled=True,allow_save=True),reviews=rows))
        old.path.parent.mkdir(parents=True)
        old.path.write_bytes(special.serialize(old))
        before = old.path.read_bytes()
        r = stages.open_stage(self.root,"03","EP02")["run_id"]
        self.consent()
        self.change(self.root,kind="series",choice="inherit",run=True,save=True)
        self.assertEqual(policy.settings(*self.scope)["mode"],"legacy")
        with self.assertRaisesRegex(ValueError,"旧试点"):
            self.change(*self.scope,confirm=True)
        stages.answer_stage(self.root,r,"collaborative","先分工","EP02")
        self.assertFalse(special.discover(self.root,"EP02"))
        stages.answer_stage(self.root,r,"collaborative","补齐","EP02","甲","乙","human","交稿")
        self.assertEqual(special.discover(self.root,"EP02")[0]["kind"],"series")
        self.assertEqual(len(self.book().current),4)
        self.assertEqual(old.path.read_bytes(),before)
        with self.assertRaises(ValueError):
            notice.reference(*self.scope)

    def test_new_project_only_and_explicit_single(self):
        self.consent()
        self.new("single")
        self.change(choice="manual")
        self.start()
        self.assertNotIn("episode",self.check()["reading"]["record"]["work"])
        self.assertTrue(self.check(ticket=self.check()["expect"])["changed"])
        self.assertEqual(notice.reference(*self.scope),reader.STANDARD)
        other = self.home/"后来建的"
        project.init_project(other,kind="series")
        self.assertFalse((other/policy.WORK).exists())
        project.add_episode(self.root,"EP02")
        with self.assertRaises(ValueError):
            self.check()

    def test_preexisting_material_and_unclassified_do_not_guess(self):
        self.consent()
        with self.assertLogs("muxia.notice_policy",level="WARNING") as logs:
            self.new(None)
            self.start()
        self.assertIn("--kind", logs.output[0])
        self.assertIn("未固定", logs.output[-1])
        self.assertFalse(self.book().config)
        self.change(self.root,kind="series")
        project.add_episode(self.root,"EP02")
        (self.root/"分集/EP02/旧稿").write_bytes(b"draft")
        self.start(slot="EP02")
        self.assertFalse(special.discover(self.root,"EP02"))

    def test_only_finder_metadata_does_not_count_as_material(self):
        self.consent()
        self.new()
        meta = self.root/"分集/EP01/.DS_Store"
        meta.write_bytes(b"synthetic")
        self.assertFalse(policy.settings(*self.scope)["started"])
        self.start()
        self.assertTrue(self.book().context()["allow_save"])
        self.assertEqual(meta.read_bytes(),b"synthetic")
        project.add_episode(self.root,"EP02")
        (self.root/"分集/EP02/.DS_Store").mkdir()
        self.start(slot="EP02")
        self.assertFalse(special.discover(self.root,"EP02"))

    def test_single_cannot_claim_existing_series(self):
        self.new()
        self.consent()
        before = policy.settings(self.root)
        project.add_episode(self.root,"EP02")
        with self.assertRaisesRegex(ValueError,"多个分集"):
            policy.settings(self.root,kind="single",choice="adopt",run=True,expect=before["expect"])
        self.assertFalse((self.root/policy.WORK).exists())
        self.assertEqual(self.change(self.root,kind="series",run=True)["kind"],"series")

    def test_preview_lock_is_not_created_or_replaced(self):
        self.new()
        self.consent()
        for path,lock in ((self.root/".muxia.lock",lambda:project.project_lock(self.root, existing_only=True)),
                          (policy._path().with_suffix(".lock"),lambda:policy.personal_lock(existing_only=True))):
            before = path.stat()
            with lock():
                self.assertEqual(path.stat().st_ino,before.st_ino)
            path.unlink()
            with self.assertRaises(ValueError), lock():
                self.fail("只读操作不可补建锁")
            self.assertFalse(path.exists())

    def test_context_previous_version_is_explicit_and_read_only(self):
        self.consent()
        self.new()
        self.start()
        self.check(ticket=self.check()["expect"])
        before = self.book().original
        cmd = ["special","context",*self.context,"--topic",policy.TOPIC,"--previous-version","v2"]
        self.call(*cmd,error=True)
        prior = self.call(*cmd,"--version","v3","--entry","wide")
        self.assertEqual(prior["selection"],"prior")
        self.assertTrue(prior["related"])
        self.assertEqual(self.book().original,before)

    def test_readonly_duplicate_and_changed_basis(self):
        self.consent()
        self.new()
        self.start()
        original = self.book().original
        preview = self.check()
        self.assertEqual(self.book().original,original)
        self.assertTrue(self.check(ticket=preview["expect"])["changed"])
        again = self.check()
        self.assertTrue(again["reading"]["recovered"])
        self.assertFalse(self.check(ticket=again["expect"])["changed"])
        self.assertFalse(self.check(entry="tall")["reading"]["recovered"])
        self.assertTrue(self.check(target="scene")["related"])
        with self.assertRaises(ValueError):
            self.check(paths=["分集/EP02/分镜.yaml"])
        (self.root/"分集/EP01/分镜.yaml").write_text("# another cut",encoding="utf-8")
        with self.assertRaises(ValueError):
            self.check(ticket=again["expect"])
        self.assertTrue(special.select(self.book())["needs_recheck"])
        self.assertEqual(len(self.book().log),2)
        text = self.book().path.read_text(encoding="utf-8")
        for value in ("模拟正文", "receipt", str(self.home)):
            self.assertNotIn(value,text)

    def test_no_rights_inferred_or_restored(self):
        self.consent(close=True)
        self.new()
        self.start()
        before = self.book()
        token = self.check()["expect"]
        self.change(choice="manual",save=False)
        self.assertFalse(self.check()["auto_close_delivery"])
        self.change(choice="new",save=True,close=True)
        self.assertFalse(self.check()["allow_save"])
        with self.assertRaises(ValueError):
            self.check(ticket=token)
        with self.assertRaises(ValueError):
            special.configure(before,expect=before.head,enabled=True,allow_save=True,auto_close_delivery=True)
        with self.assertRaises(ValueError):
            special.save(*self.scope,policy.TOPIC,expect=before.head,config=dict(before.config,enabled=False))
        self.assertEqual(self.book().original,before.original)
        self.change(self.root,choice="inherit")
        self.assertFalse(self.check()["allow_save"])
        self.assertFalse(policy.settings(self.root)["allow_save"])
        self.change(self.root,choice="inherit",save=True,close=True)
        self.change(*self.scope,choice="inherit",confirm=True)
        self.assertFalse(self.check()["allow_save"])
        self.change(*self.scope,choice="inherit",confirm=True,save=True)
        self.assertTrue(self.check()["allow_save"])
        self.assertFalse(self.check()["auto_close_delivery"])
        with self.assertRaises(ValueError):
            self.check(ticket=token)
        self.change(self.root,choice="off")
        self.change(self.root,choice="inherit",run=True,save=True)
        with self.assertRaises(ValueError):
            self.check()
        self.change(*self.scope,choice="inherit",confirm=True)
        with self.assertRaises(ValueError):
            self.check()
        self.change(*self.scope,choice="off")
        self.assertEqual(self.book().context()["state"],"disabled")

    def test_untrusted_or_wrong_source_stops(self):
        self.consent()
        self.new()
        self.start()
        head = self.book().head
        self.verify.return_value = "d"*64
        for callback in (self.check, lambda:notice.reference(*self.scope)):
            with self.assertRaises(ValueError):
                callback()
        self.read.assert_not_called()
        self.assertEqual(head,self.book().head)

    def test_run_only_after_revoke_does_not_regrant_writes(self):
        self.consent(close=True)
        self.new()
        self.start()
        for scope in (self.scope, (self.root,)):
            self.change(*scope,confirm=True,save=False)
            inherited = self.change(*scope,confirm=True,choice="inherit")
            self.assertFalse(inherited["allow_save"])
            self.assertFalse(inherited["auto_close_delivery"])
            result = self.change(*scope,confirm=True,run=True)
            self.assertTrue(result["allow_run"])
            self.assertFalse(result["allow_save"])
            self.assertFalse(result["auto_close_delivery"])
            result = self.change(*scope,confirm=True,save=True)
            self.assertFalse(result["auto_close_delivery"])
            self.change(*scope,confirm=True,choice="inherit")
        self.assertFalse(self.book().context()["allow_save"])

    def test_answer_failure_rolls_back_then_retry(self):
        self.consent()
        self.new()
        r = stages.open_stage(self.root,"02","EP01")["run_id"]
        atomic = storage.atomic_write
        def fail(path, data):
            if path.name=="制作记录.yaml":
                raise OSError("故障")
            atomic(path,data)
        with patch.object(storage,"atomic_write",side_effect=fail), self.assertRaises(OSError):
            stages.answer_stage(self.root,r,"human","合成答复","EP01")
        self.assertFalse(self.book().path.exists())
        self.assertEqual(project.open_record(*self.scope)["stage_runs"][0]["status"],"待答")
        self.start("02")
        self.start("02")
        self.assertEqual(len(self.book().log),1)

    def test_settings_concurrent_and_config_conflict(self):
        self.consent()
        self.new()
        token = policy.settings(self.root)["expect"]
        def change(flag):
            try:
                policy.settings(self.root,choice="adopt",save=flag,expect=token)
                return True
            except ValueError:
                return False
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sum(pool.map(change,[False,True])),1)

    def test_reference_requires_adoption_but_does_not_run(self):
        self.change(choice="new", directory=self.home/"只读包")
        self.new()
        self.start()
        self.assertEqual(self.call("special","reference",*self.context),reader.STANDARD)
        with self.assertRaises(ValueError):
            self.check()
        self.change(*self.scope,choice="off")
        self.call("special","reference",*self.context,error=True)
        self.read.assert_not_called()

    def test_alternate_pilot_name_is_not_new_work(self):
        self.new()
        pilot = special.Ledger(*self.scope,"notice")
        special.configure(pilot,enabled=True,allow_save=False,edition="draft.14",
                          source="1"*64,expect=pilot.head)
        self.consent()
        self.change(self.root,kind="series",choice="inherit",run=True,save=True)
        self.start()
        self.assertFalse(self.book().config)
        self.assertEqual(policy.settings(*self.scope)["mode"],"legacy")
        with self.assertRaises(ValueError):
            self.change(*self.scope,confirm=True,run=True)

    def test_original_recovery_is_separate_and_needs_current_grant(self):
        self.consent(close=True)
        self.new()
        self.run = self.start("07")
        self.file = self.root/"分集/EP01/交付/手剪/原件.mp4"
        self.file.parent.mkdir(parents=True)
        self.file.write_bytes(b"demo")
        rid = recovery.DeliveryRecovery.register(self,version="v2")["id"]
        self.file.unlink()
        q = dict(review=rid,paths=None)
        preview = self.check(**q)
        self.assertEqual(preview["action"],"report-missing")
        self.check(ticket=preview["expect"],**q)
        self.file.write_bytes(b"another clip")
        self.assertIsNone(self.check(**q)["action"])
        self.file.write_bytes(b"demo")
        ticket = self.check(**q)["expect"]
        self.change(self.root,close=False)
        head = self.book().head
        with self.assertRaises(ValueError):
            self.check(ticket=ticket,**q)
        with self.assertRaises(ValueError):
            special.delivery_action(*self.scope,policy.TOPIC,expect=head,version="v2",entry="wide",
                                    review=rid,action="close-restored")
        self.assertIsNone(self.check(**q)["action"])
        self.change(self.root,close=True)
        self.change(*self.scope,choice="inherit",confirm=True)
        self.assertIsNone(self.check(**q)["action"])
        self.change(*self.scope,choice="inherit",confirm=True,close=True)
        self.assertTrue(self.check(ticket=self.check(**q)["expect"],**q)["changed"])
        self.assertFalse(self.check(ticket=self.check(**q)["expect"],**q)["changed"])
        self.assertEqual(sum("closure" in e for e in self.book().log),1)
        self.file.write_bytes(b"replacement")
        self.assertEqual(special.select(self.book())["pending"][0]["status"],"recheck")

    def test_bad_personal_default_never_blocks_init_or_answer(self):
        self.consent()
        self.new()
        pref = policy._path()
        before = pref.read_bytes()
        pref.write_bytes(b"{")
        other = self.home/"不套用"
        with self.assertLogs("muxia.notice_policy",level="WARNING") as logs:
            project.init_project(other,kind="series")
            self.start()
        self.assertEqual(len(logs.output),2)
        self.assertEqual(pref.read_bytes(),b"{")
        self.assertFalse((other/policy.WORK).exists())
        self.assertEqual(project.open_record(*self.scope)["stage_runs"][0]["status"],"进行中")
        self.assertFalse(self.book().path.exists())
        self.read.assert_not_called()
        pref.write_bytes(before)
        self.start("04")
        project.add_episode(other,"EP01")
        self.assertFalse(self.book().config)
        self.assertFalse((other/policy.WORK).exists())

    def test_unbound_copy_continues_without_inheritance(self):
        self.consent()
        self.new()
        moved = self.root.rename(self.home/"旧副本")
        before = (moved/policy.WORK).read_bytes()
        self.root = moved
        with self.assertLogs("muxia.notice_policy",level="WARNING"):
            self.start()
        self.assertEqual((moved/policy.WORK).read_bytes(),before)
        self.assertEqual(project.open_record(moved,"EP01")["stage_runs"][0]["status"],"进行中")
        self.assertFalse(special.discover(moved,"EP01"))

    def test_empty_slot_never_selects_the_work(self):
        self.consent()
        self.new()
        scope = [self.root,"--episode",""]
        policy_file = self.root/policy.WORK
        original = policy_file.read_bytes()
        head = policy.settings(self.root)["expect"]
        for command in ("policy","context","reference"):
            self.call("special",command,*scope,error=True)
        for option in ("off","adopt"):
            self.call("special","policy",*scope,"--set",option,"--expect",head,error=True)
        for slot in (""," ","EP00"):
            with self.assertRaises(ValueError):
                policy.settings(self.root,slot,choice="off",expect=head)
        self.assertEqual(policy_file.read_bytes(),original)

    def test_preview_detects_other_run_before_reporting_gap(self):
        self.consent()
        self.new()
        self.start()
        self.check(ticket=self.check()["expect"])
        self.run = self.start("07")
        self.file = self.root/"分集/EP01/交付/手剪/同名.mp4"
        self.file.parent.mkdir(parents=True)
        self.file.write_bytes(b"demo")
        rid = recovery.DeliveryRecovery.register(self,version="v2")["id"]
        self.file.unlink()
        before = self.book()
        with self.assertRaisesRegex(ValueError,"其他轮次"):
            self.check(run=self.run,paths=None,review=rid)
        with self.assertRaisesRegex(ValueError,"其他轮次"):
            special.delivery_action(*self.scope,policy.TOPIC,expect=before.head,version="v2",entry="wide",
                                    review=rid,action="report-missing")
        self.assertEqual(before.original,self.book().original)

    def test_reference_rechecks_concurrent_decisions(self):
        self.consent()
        self.new()
        self.start()
        def revoke(_):
            self.change(*self.scope,choice="off")
            return "c"*64
        self.verify.side_effect = revoke
        with self.assertRaises(ValueError):
            notice.reference(*self.scope)
        self.verify.side_effect = None
        self.change(*self.scope,choice="inherit",confirm=True)
        def switch_back(_):
            self.change(self.root,choice="off")
            self.change(self.root,choice="inherit")
            self.change(*self.scope,choice="inherit",confirm=True)
            return "c"*64
        self.verify.side_effect = switch_back
        with self.assertRaises(ValueError):
            notice.reference(*self.scope)
        self.read.assert_not_called()

    def test_writes_never_fall_back_to_ordinary_creation(self):
        self.consent()
        with patch.object(policy, "_store", side_effect=OSError("设置未写入")), self.assertRaisesRegex(OSError,"设置未写入"):
            project.init_project(self.root,kind="series")
        self.assertFalse(self.root.exists())
        self.new()
        r = stages.open_stage(self.root,"03","EP01")["run_id"]
        with patch.object(special, "_write_adoption_locked", side_effect=OSError("专项未写入")), self.assertRaisesRegex(OSError,"专项未写入"):
            stages.answer_stage(self.root,r,"human","合成答复","EP01")
        self.assertFalse(self.book().path.exists())
        self.assertEqual(project.open_record(*self.scope)["stage_runs"][0]["status"],"待答")
        self.start()
        self.assertEqual(len(self.book().log),1)
