"""在临时 HOME 内用同卷改名模拟迁址，原账、当前授权和一次性确认分别核实。"""
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from muxia import identity, notice_policy as policy, notice_reader as reader, project, special, special_locations
from tests.workflow import test_notice, test_notice_reader, test_special_commands


class LocationMigration(unittest.TestCase):
    call = test_special_commands.SpecialCommands.call
    change = test_notice.Adoption.change
    start = test_notice.Adoption.start
    book = test_notice.Adoption.book
    check = test_notice.Adoption.check
    response = test_notice_reader.NoticeReader.response

    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.enterContext(patch.dict(os.environ, HOME=str(self.home), USERPROFILE=str(self.home)))
        self.root = self.home / "虚构系列"
        self.other = self.home / "迁移后"
        self.store = self.home / ".xia/muxia/special-locations/positions.json"
        self.skill = self.home / "规则包"
        manifest = []
        for name in reader._FILES:
            path = self.skill / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(name.encode())
            manifest.append(f"{sha256(path.read_bytes()).hexdigest()}  {name}\n")
        self.enterContext(patch.object(reader, "BUNDLE", sha256("".join(manifest).encode()).hexdigest()))
        self.change(choice="new", directory=self.skill, run=True, save=True, close=True)
        project.init_project(self.root, kind="series")
        project.add_episode(self.root, "EP01")
        self.enterContext(patch("muxia.location_apfs.fingerprint", side_effect=self.fingerprint))
        if os.name != "posix":
            self.enterContext(patch("muxia.special_locations._private", return_value=None))

    @staticmethod
    def fingerprint(path, info, salt):
        return sha256(f"{info.st_ino}-{salt}".encode()).hexdigest()

    @property
    def scope(self):
        return self.root, "EP01"

    def original(self):
        files = {p.relative_to(self.root): p.read_bytes() for p in self.root.rglob("*") if p.is_file()}
        return policy._path().read_bytes(), files

    def location(self, *options, error=False, ticket=None):
        args = ["special", "location", self.root, *options]
        if ticket is not None:
            args.extend(["--apply", "--expect", ticket])
        return self.call(*args, error=error)

    def confirm(self, *options):
        ticket = self.location(*options)["expect"]
        return self.location(*options, ticket=ticket)["changed"]

    def test_enrollment_does_not_rewrite_sources_or_fall_back_on_damage(self):
        self.start()
        original = self.original()
        self.location("--previous-device", self.root.stat().st_dev + 1, error=True)
        preview = self.location()
        self.assertFalse(self.store.exists())
        self.assertTrue(self.location(ticket=preview["expect"])["changed"])
        raw = self.store.read_bytes()
        self.assertFalse(self.confirm())
        self.assertEqual(self.store.read_bytes(), raw)
        self.assertEqual(self.original(), original)
        self.store.write_bytes(b"{")
        self.location(error=True)
        self.call("special", "policy", self.root, error=True)
        self.assertEqual(self.store.read_bytes(), b"{")
        self.assertEqual(self.original(), original)

    def test_round_trip_invalidates_settings_and_notice_previews(self):
        self.start()
        self.assertTrue(self.confirm())
        original = self.original()
        old_policy = policy.settings(*self.scope)["expect"]
        # 真实核验包目录和文件。只模拟读取器子进程，不执行合成包的脚本。
        with patch.object(reader.subprocess, "Popen") as self.launch:
            self.launch.return_value.returncode = 0
            self.launch.return_value.communicate.side_effect = self.response
            old_check = self.check()["expect"]
            start = self.root
            for dest in (self.other, start):
                previous = self.root
                self.root = self.root.rename(dest)
                self.call("special", "policy", self.root, error=True)
                self.assertTrue(self.confirm("--from", previous))
                self.assertEqual(self.original(), original)
                self.assertTrue(policy.settings(*self.scope)["auto_close_delivery"])
            with self.assertRaises(ValueError):
                policy.settings(*self.scope, choice="off", confirm=True, expect=old_policy)
            with self.assertRaises(ValueError):
                self.check(ticket=old_check)
            self.assertEqual(self.original(), original)
            self.assertTrue(self.check(ticket=self.check()["expect"])["changed"])
        self.assertEqual(len(self.book().log), 2)

    def test_prior_authorized_history_cannot_replace_pinned_revocation(self):
        self.start()
        path = self.book().path
        enabled = path.read_bytes()
        self.change(*self.scope, choice="off")
        self.confirm()
        old = self.root
        self.root = old.rename(self.other)
        self.confirm("--from",old)
        self.assertFalse(policy.settings(*self.scope)["allow_run"])
        path = self.book().path
        path.write_bytes(enabled)
        with self.assertRaisesRegex(ValueError, "历史回退"):
            policy.settings(*self.scope)
        path.unlink()
        self.location(error=True)
        with self.assertRaisesRegex(ValueError, "缺失"):
            self.book()

    def test_missing_disabled_pilot_cannot_be_replaced_by_inheritance(self):
        pilot = special.Ledger(*self.scope, "notice")
        special.configure(pilot, enabled=False, allow_save=False, edition="draft.14",
                          source="1"*64, expect=pilot.head)
        self.confirm()
        old = self.root
        self.root = old.rename(self.other)
        self.confirm("--from",old)
        path = self.root / pilot.path.relative_to(old)
        away = path.rename(self.home/"暂时移开的账本")
        self.assertEqual(special.discover(*self.scope)[0]["state"], "inconsistent")
        with self.assertLogs("muxia.notice_policy",level="WARNING"):
            self.start()
        self.assertFalse((path.parent/"video-notice.json").exists())
        self.location(error=True)
        away.rename(path)
        self.assertEqual(policy.settings(*self.scope)["mode"],"legacy")
        self.assertFalse(policy.settings(*self.scope)["allow_save"])
        project.add_episode(self.root, "EP02")
        self.start(slot="EP02")
        self.assertTrue(policy.settings(self.root, "EP02")["allow_save"])

    def test_missing_pin_and_prior_episode_ticket_do_not_fall_back(self):
        self.start()
        self.confirm()
        ticket = identity.plan(self.root)
        old = self.root
        self.root = old.rename(self.other)
        self.confirm("--from",old)
        with self.assertRaisesRegex(ValueError,"预览"):
            identity.apply(self.root,ticket)
        self.assertTrue(self.book().config["enabled"])
        self.root = self.root.rename(old)
        self.store.unlink()
        with self.assertRaisesRegex(ValueError,"凭证缺失"):
            policy.settings(*self.scope)
        self.location(error=True)

    def test_recover_original_device_then_drift_again_without_writes(self):
        # 第一次以虚构旧设备号生成三个层级及正式包的原始证据。
        old = self.home.stat().st_dev + 7
        def original(path, info, **kwargs):
            return str(path), old
        def episode(root, slot, folder, info):
            return str(folder), old
        with patch.object(special_locations,"coordinates",original), \
                patch.object(special_locations,"episode_coordinates",episode):
            # 生成另一个完整历史环境，不向真实项目写入任何授权。
            self.home = self.home / "原工作环境"
            self.home.mkdir()
            self.enterContext(patch.dict(os.environ, HOME=str(self.home), USERPROFILE=str(self.home)))
            self.store = special_locations._file()
            self.root = self.home / "另一部"
            project.init_project(self.root,kind="series")
            project.add_episode(*self.scope)
            self.change(choice="new", directory=self.skill, run=True, save=True, close=True)
            self.change(self.root, kind="series", run=True, save=True, close=True)
            self.start()
        before = self.original()
        self.location(error=True)
        self.location("--previous-device",old + 1,error=True)
        self.confirm("--previous-device",old)
        activated = self.store.read_bytes()
        head = self.book().head
        self.assertEqual(policy.live(self.book(), verify=True)[0].keys(), set(policy.RIGHTS))
        real_stat = Path.stat
        affected = {self.home, self.root, self.root/"分集/EP01", self.skill}

        def shifted(path, *a, **kw):
            result = real_stat(path, *a, **kw)
            if path not in affected:
                return result
            class Observation:
                st_dev = old + 8
                def __getattr__(self, key):
                    return getattr(result,key)
            return Observation()

        with patch.object(Path,"stat",shifted):
            self.assertNotEqual(head, self.book().head)
            self.assertTrue(policy.settings(*self.scope)["auto_close_delivery"])
            self.assertEqual(policy.live(self.book(),verify=True)[0].keys(),set(policy.RIGHTS))
            self.assertFalse(self.location()["needs_write"])
        self.assertEqual(self.store.read_bytes(),activated)
        self.assertEqual(self.original(),before)
        with patch("muxia.location_apfs.fingerprint",return_value="0"*64):
            self.location(error=True)
            with self.assertRaises(ValueError):
                self.book()
        self.assertEqual(self.store.read_bytes(),activated)

    def test_block_copy_and_replacement_before_or_after_preview(self):
        self.start()
        self.confirm()
        before = self.store.read_bytes()
        source = self.root
        self.root = source.rename(self.other)
        preview = self.location("--from", source)
        shutil.copytree(self.root, source)
        self.location("--from", source, error=True)
        self.location("--from", source, ticket=preview["expect"], error=True)
        self.call("special", "policy", source, error=True)
        self.assertEqual(self.store.read_bytes(), before)
        # 即使旧址空闲，复制来的同 ID 同内容目录也不能接替原件。
        source.rename(self.home / "副本")
        self.root.rename(self.home / "留存原件")
        (self.home / "副本").rename(self.root)
        self.location("--from", source, error=True)
        self.location("--from", source, ticket=preview["expect"], error=True)
        self.assertEqual(self.store.read_bytes(), before)

    def test_source_changes_and_revocation_during_migration(self):
        self.start()
        self.confirm()
        old = self.root
        self.root = old.rename(self.other)
        before = self.store.read_bytes()
        ticket = self.location("--from", old)["expect"]
        entry = self.skill / "SKILL.md"
        original = entry.read_bytes()
        entry.write_bytes(b"another source")
        self.location("--from", old, ticket=ticket, error=True)
        self.assertEqual(self.store.read_bytes(), before)
        entry.write_bytes(original)
        ticket = self.location("--from", old)["expect"]
        self.change(choice="new", save=False)
        revoked_state = self.store.read_bytes()
        self.assertEqual(json.loads(revoked_state)["works"], json.loads(before)["works"])
        self.assertNotEqual(json.loads(revoked_state)["policy"], json.loads(before)["policy"])
        self.location("--from", old, ticket=ticket, error=True)
        self.assertEqual(self.store.read_bytes(), revoked_state)
        revoked = self.original()
        self.assertTrue(self.confirm("--from", old))
        self.assertEqual(self.original(), revoked)
        for view in (policy.settings(), policy.settings(self.root), policy.settings(*self.scope)):
            self.assertTrue(view["allow_run"])
            self.assertFalse(view["allow_save"] or view["auto_close_delivery"])
        self.change(choice="new", save=True, close=True)
        self.assertFalse(policy.settings(*self.scope)["allow_save"])

    def test_restore_one_old_file_never_undoes_revocation(self):
        self.start()
        self.confirm()
        for args, path, options in [
                (self.scope, self.book().path, dict(choice="off")),
                ((self.root,), policy._path(self.root), dict(choice="adopt", save=False)),
                ((), policy._path(), dict(choice="new", run=False))]:
            with self.subTest(layer=len(args)):
                enabled = path.read_bytes()
                self.change(*args, **options)
                self.assertFalse(policy.settings(*args)["allow_save"])
                revoked = path.read_bytes()
                marker = self.store.read_bytes()
                path.write_bytes(enabled)
                with self.assertRaises(ValueError):
                    policy.settings(*args)
                self.location(error=True)
                self.assertEqual(self.store.read_bytes(), marker)
                path.write_bytes(revoked)
                self.assertFalse(policy.settings(*args)["allow_save"])

    def test_interrupted_revoke_never_accepts_old_grant(self):
        self.start()
        self.confirm()
        path = policy._path(self.root)
        original = path.read_bytes()
        replace = os.replace

        def interrupted(a, b):
            if Path(b) == path:
                raise OSError("中断")
            replace(a, b)

        with patch.object(os, "replace", side_effect=interrupted), self.assertRaises(OSError):
            self.change(self.root, choice="off")
        self.assertEqual(path.read_bytes(), original)
        with self.assertRaisesRegex(ValueError,"未完成"):
            policy.settings(*self.scope)
        self.location(error=True)
        pending = path.with_name("." + path.name + ".pending")
        wanted = next(iter(json.loads(self.store.read_bytes())["works"].values()))["policy"]
        self.assertEqual(sha256(pending.read_bytes()).hexdigest(), wanted)
        pending.replace(path)
        self.assertFalse(policy.settings(*self.scope)["allow_run"])

    def test_substituted_episode_blocks_confirmation_and_original_can_return(self):
        self.start()
        self.confirm()
        before = self.original()
        pin = self.store.read_bytes()
        old = self.root
        self.root = old.rename(self.other)
        ticket = self.location("--from", old)["expect"]
        slot = self.root / "分集/EP01"
        kept = slot.rename(self.home / "原集")
        shutil.copytree(kept, slot)
        self.location("--from", old, ticket=ticket, error=True)
        self.location("--from", old, error=True)
        self.assertEqual(self.store.read_bytes(), pin)
        # 中途停止：同卷放回实际分集与原作品目录，旧凭证仍能用于原址。
        slot.rename(self.home / "复制集")
        kept.rename(slot)
        self.root = self.root.rename(old)
        self.assertTrue(policy.settings(*self.scope)["allow_save"])
        self.assertEqual(self.original(), before)
        self.assertEqual(self.store.read_bytes(), pin)

    def test_same_machine_restore_can_rebind_identity_but_not_special_access(self):
        from muxia import record_pack
        identity.apply(self.root, identity.plan(self.root))
        self.start()
        self.confirm()
        archive = self.root / record_pack.pack_project(self.root)["path"]
        original = self.original()
        anchor = self.store.read_bytes()
        uid = identity.current(*self.scope)["episode_id"]
        restored = record_pack.restore_project(self.other, archive)
        self.assertTrue(restored["valid"])
        row = self.call("status", self.other)["episode_identity"]["episodes"]["EP01"]
        self.assertEqual((row["status"], row["episode_id"]), ("needs_rebind", uid))
        with self.assertRaises(ValueError):
            identity.current(self.other, "EP01")
        identity.apply(self.other, identity.plan(self.other, rebind=True))
        self.assertEqual(identity.current(self.other, "EP01")["episode_id"], uid)
        self.assertTrue(project.check_project(self.other)["valid"])
        self.call("special", "policy", self.other, error=True)
        self.call("special", "location", self.other, error=True)
        with self.assertRaises(ValueError):
            special.Ledger(self.other, "EP01", "video-notice")
        self.assertTrue(policy.settings(*self.scope)["allow_save"])
        self.assertEqual(self.original(), original)
        self.assertEqual(self.store.read_bytes(), anchor)

    def test_new_slot_needs_confirmation_at_source_before_move(self):
        identity.apply(self.root, identity.plan(self.root))
        self.confirm()
        project.add_episode(self.root, "EP02")
        original = self.original()
        anchor = self.store.read_bytes()
        source = self.root
        self.root = source.rename(self.other)
        self.location("--from", source, error=True)
        with self.assertRaises(ValueError):
            identity.plan(self.root, rebind=True)
        self.assertEqual(self.store.read_bytes(), anchor)
        self.root = self.root.rename(source)
        self.assertTrue(self.confirm())
        self.root = source.rename(self.other)
        self.assertTrue(self.confirm("--from", source))
        self.assertEqual(self.original(), original)

    def test_permanent_identity_old_pilot_and_later_episode(self):
        identity.apply(self.root, identity.plan(self.root))
        prior = identity.current(*self.scope)
        project.add_episode(self.root, "EP02")
        pilot = special.Ledger(*self.scope, "notice")
        special.configure(pilot, enabled=True, allow_save=True, edition="draft.14",
                          source="1"*64, expect=pilot.head)
        self.start()
        self.start(slot="EP02")
        pilot = special.Ledger(*self.scope, "notice")
        original = self.original()
        self.confirm()
        old = self.root
        self.root = old.rename(self.other)
        self.assertTrue(self.confirm("--from", old))
        self.assertEqual(self.original(), original)
        self.assertEqual(identity.current(*self.scope), prior)
        self.assertEqual(identity.overview(self.root)["episodes"]["EP02"], {"status": "unregistered"})
        self.assertEqual(policy.settings(*self.scope)["mode"], "legacy")
        self.assertFalse(self.book().config)
        self.assertTrue(policy.settings(self.root, "EP02")["allow_save"])
        moved = special.Ledger(*self.scope, "notice")
        self.assertEqual(moved.document(), pilot.document())
        with self.assertRaises(ValueError):
            special.configure(moved, enabled=False, allow_save=False, expect=pilot.head)
        self.assertEqual(self.original(), original)
        special.configure(moved, enabled=False, allow_save=False, expect=moved.head)
        after = special.Ledger(*self.scope, "notice")
        self.assertEqual(after.log[:-1], pilot.log)
        self.assertEqual(after.log[-1]["base"], pilot.document()["head"])


class PlatformBoundary(unittest.TestCase):
    call = test_special_commands.SpecialCommands.call

    def test_unavailable_volume_does_not_write_or_disable_legacy_reads(self):
        home = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.enterContext(patch.dict(os.environ, HOME=str(home), USERPROFILE=str(home)))
        root = home / "单集"
        project.init_project(root, kind="single")
        project.add_episode(root, "EP01")
        pilot = special.Ledger(root, "EP01", "notice")
        special.configure(pilot, enabled=True, allow_save=False, edition="draft.14",
                          source="1"*64, expect=pilot.head)
        before = pilot.path.read_bytes()
        if sys.platform == "darwin":
            self.enterContext(patch("muxia.location_apfs.fingerprint", side_effect=ValueError("不能取证")))
        self.call("special", "location", root, error=True)
        self.assertFalse((home / ".xia").exists())
        self.assertEqual(pilot.path.read_bytes(), before)
        self.assertTrue(special.Ledger(root, "EP01", "notice").config["enabled"])
