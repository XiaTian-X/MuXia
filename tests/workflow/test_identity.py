"""分集永久编号、展示顺序、本机重绑、换机和旧项目兼容。"""
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout
from copy import deepcopy
import hashlib
import io
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import UUID
import zipfile

from muxia import cli, identity, legacy, project, record_pack, stages, storage, work_items


class EpisodeIdentity(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.root = self.base / '两集作品'
        self.pid = project.init_project(self.root)['project_id']
        for slot in ('EP01','EP02'):
            project.add_episode(self.root,slot)
        self.book = self.root / identity.FILE
        self.local = self.root / identity.LOCAL

    def contents(self):
        return {p.relative_to(self.root):p.read_bytes() for p in self.root.rglob('*') if p.is_file()}

    def test_status_distinguishes_slots_labels_and_restored_bindings(self):
        def status(root, *args):
            with redirect_stdout(io.StringIO()) as out:
                self.assertEqual(cli.main(['status',str(root),*args,'--json']),0)
            return json.loads(out.getvalue())['data']
        self.assertNotIn('episode_identity',status(self.root))
        identity.apply(self.root,identity.plan(self.root,{'EP01':'第二集','EP02':'第一集'}))
        project.add_episode(self.root,'EP03')
        before = self.contents()
        rows = status(self.root)['episode_identity']['episodes']
        self.assertEqual(rows['EP03'],{'status':'unregistered'})
        self.assertEqual(rows['EP01']['label'],'第二集')
        self.assertEqual(rows['EP01']['status'],'bound')
        self.assertEqual(status(self.root,'--episode','EP01')['episode_identity']['episodes'],{'EP01':rows['EP01']})
        self.assertEqual(self.contents(),before)
        folder = self.base/'还原'
        record_pack.restore_project(folder,self.root/record_pack.pack_project(self.root)['path'])
        restored = status(folder)['episode_identity']['episodes']
        self.assertEqual(restored['EP01'],{**rows['EP01'],'status':'needs_rebind'})
        self.assertFalse((folder/identity.LOCAL).exists())

    def test_preview_read_only_registration_swap_and_old_ticket(self):
        before = self.contents()
        with self.assertRaisesRegex(ValueError,'尚未登记'):
            identity.current(self.root,'EP01')
        with patch.object(identity,'uuid4',side_effect=[UUID(int=1),UUID(int=2)]):
            ticket = identity.plan(self.root)
        self.assertEqual(before,self.contents())
        tampered = deepcopy(ticket)
        tampered['episodes']['EP01']['label'] = '未经确认的新号'
        with self.assertRaises(ValueError):
            identity.apply(self.root,tampered)
        result = identity.apply(self.root,ticket)
        self.assertEqual(identity.apply(self.root,ticket),result)
        self.assertEqual(result['revision'],1)
        first = identity.current(self.root,'EP01')
        self.assertEqual((first['project_id'],first['episode_id'],first['label']),(self.pid,str(UUID(int=1)),'EP01'))
        swap = identity.plan(self.root,{'EP01':'EP02','EP02':'EP01'})
        identity.apply(self.root,swap)
        current = identity.current(self.root,'EP01')
        self.assertEqual(current['episode_id'],first['episode_id'])
        self.assertEqual((current['revision'],current['label']),(2,'EP02'))
        identity.apply(self.root,identity.plan(self.root,{'EP01':'EP01','EP02':'EP02'}))
        with self.assertRaises(ValueError):
            identity.apply(self.root,swap)
        self.assertEqual(len(storage.read_yaml(self.book)['history']),3)
        same = self.contents()
        identity.apply(self.root,identity.plan(self.root))
        self.assertEqual(self.contents(),same)
        for path,raw in before.items():
            self.assertEqual((self.root/path).read_bytes(),raw)

    def test_complete_labels_new_episode_and_conflicting_previews(self):
        for labels in ({'EP01':'一'}, {'EP01':'一','EP02':'一'}, {'EP01':'Ａ','EP02':'a'},
                       {'EP01':1,'EP02':2}, {'EP01':'','EP02':'二'}):
            with self.subTest(labels=labels),self.assertRaises(ValueError):
                identity.plan(self.root,labels)
        stale = identity.plan(self.root)
        project.add_episode(self.root,'EP03')
        with self.assertRaises(ValueError):
            identity.apply(self.root,stale)
        a,b = identity.plan(self.root),identity.plan(self.root)
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _:identity.apply(self.root,a),range(2)))
        self.assertEqual(results[0],results[1])
        with self.assertRaises(ValueError):
            identity.apply(self.root,b)
        previous = identity.current(self.root,'EP02')
        project.add_episode(self.root,'EP04')
        self.assertEqual(stages.open_stage(self.root,'02','EP04')['status'],'待答')
        with self.assertRaises(ValueError):
            identity.current(self.root,'EP04')
        self.assertEqual(identity.current(self.root,'EP02'),previous)
        self.assertEqual([item['episode'] for item in project.check_project(self.root)['pending']],['EP04'])
        self.assertNotIn('pending',project.check_project(self.root,'EP02'))
        updated = identity.apply(self.root,identity.plan(self.root))
        self.assertEqual(updated['episodes']['EP02']['episode_id'],previous['episode_id'])
        self.assertEqual(updated['revision'],2)

    def test_directory_replacement_missing_slot_and_lost_or_rolled_back_table(self):
        identity.apply(self.root,identity.plan(self.root))
        old = self.book.read_bytes()
        swap = identity.plan(self.root,{'EP01':'二','EP02':'一'})
        folder = self.root/'分集/EP01'
        saved = self.base/'旧目录'
        folder.rename(saved)
        with self.assertRaisesRegex(ValueError,'已登记'):
            project.add_episode(self.root,'EP01')
        shutil.copytree(saved,folder)
        with self.assertRaises(ValueError):
            identity.apply(self.root,swap)
        with self.assertRaisesRegex(ValueError,'重绑'):
            identity.current(self.root,'EP01')
        with self.assertRaises(ValueError):
            record_pack.pack_project(self.root)
        identity.apply(self.root,identity.plan(self.root,rebind=True))
        self.assertEqual(self.book.read_bytes(),old)
        identity.apply(self.root,identity.plan(self.root,{'EP01':'二','EP02':'一'}))
        self.book.write_bytes(old)
        with self.assertRaises(ValueError):
            identity.plan(self.root,rebind=True)
        self.book.unlink()
        with self.assertRaises(ValueError):
            identity.plan(self.root)

    def test_same_volume_on_another_machine_needs_explicit_rebinding(self):
        with patch.object(identity,'_host',return_value='fictional-host-a'):
            identity.apply(self.root,identity.plan(self.root))
            original = identity.current(self.root,'EP01')
            before = self.book.read_bytes()
            self.assertNotIn(b'fictional-host-a',before + self.local.read_bytes())
        with patch.object(identity,'_host',return_value='fictional-host-b'):
            with self.assertRaisesRegex(ValueError,'重绑'):
                identity.current(self.root,'EP01')
            identity.apply(self.root,identity.plan(self.root,rebind=True))
            current = identity.current(self.root,'EP01')
            self.assertNotEqual(current.pop('binding_sha256'),original.pop('binding_sha256'))
            self.assertEqual(current,original)
            self.assertEqual(self.book.read_bytes(),before)

    def test_retry_after_public_write_keeps_original_uuid(self):
        save = storage.atomic_write
        def fail_local(path,raw):
            if path == self.local:
                raise OSError('写本机位置时中断')
            save(path,raw)
        for labels in (None,{'EP01':'乙','EP02':'甲'}):
            ticket = identity.plan(self.root,labels)
            with patch.object(storage,'atomic_write',side_effect=fail_local),self.assertRaises(OSError):
                identity.apply(self.root,ticket)
            saved = self.book.read_bytes()
            with self.assertRaises(ValueError):
                identity.current(self.root,'EP02')
            result = identity.apply(self.root,ticket)
            self.assertEqual(self.book.read_bytes(),saved)
            self.assertEqual(result['episodes'],ticket['episodes'])
            self.assertEqual(identity.current(self.root,'EP02')['revision'],result['revision'])

    def archive(self):
        return self.root / record_pack.pack_project(self.root)['path']

    def rewrite(self,archive,mutate):
        with zipfile.ZipFile(archive) as source:
            files = {key:source.read(key) for key in source.namelist()}
        manifest = json.loads(files.pop('交接清单.json'))
        mutate(manifest,files)
        manifest['files'] = {key:hashlib.sha256(raw).hexdigest() for key,raw in files.items()}
        output = self.base/'改写.zip'
        with zipfile.ZipFile(output,'w') as destination:
            destination.writestr('交接清单.json',json.dumps(manifest))
            for name,raw in files.items():
                destination.writestr(name,raw)
        return output

    def test_v6_restore_rebind_and_repack(self):
        identity.apply(self.root,identity.plan(self.root))
        identity.apply(self.root,identity.plan(self.root,{'EP01':'下篇','EP02':'上篇'}))
        original = identity.current(self.root,'EP01')
        archive = self.archive()
        with zipfile.ZipFile(archive) as source:
            self.assertEqual(json.loads(source.read('交接清单.json'))['version'],6)
            self.assertEqual(source.read(identity.FILE),self.book.read_bytes())
            self.assertFalse(any(name.startswith('private/') for name in source.namelist()))
            self.assertNotIn(str(self.root).encode(),source.read(identity.FILE))
        moved = self.base/'新位置'
        result = record_pack.restore_project(moved,archive)
        self.assertEqual(len(result['pending']),2)
        with self.assertRaises(ValueError):
            identity.current(moved,'EP01')
        with self.assertRaises(ValueError):
            identity.plan(moved)
        ticket = identity.plan(moved,rebind=True)
        identity.apply(moved,ticket)
        actual = identity.current(moved,'EP01')
        self.assertNotEqual(actual.pop('binding_sha256'),original.pop('binding_sha256'))
        self.assertEqual(actual,original)
        self.assertNotIn('pending',project.check_project(moved))
        self.assertEqual(record_pack.pack_project(moved)['sha256'],hashlib.sha256(archive.read_bytes()).hexdigest())

    def test_old_archives_stay_unregistered_and_v6_rejects_misbound_history(self):
        original = self.archive()
        for version in range(1,6):
            old = self.rewrite(original,lambda manifest,files:manifest.update(version=version))
            target = self.base/f'旧版{version}'
            self.assertTrue(record_pack.restore_project(target,old)['valid'])
            self.assertFalse((target/identity.FILE).exists())
        identity.apply(self.root,identity.plan(self.root))
        current = self.archive()
        def mutate_book(files, edit):
            book = storage.parse_yaml(files[identity.FILE],identity.FILE)
            edit(book)
            files[identity.FILE] = project._record_bytes(book)
        def duplicate(book):
            rows = book['history'][0]['changes']
            rows['EP02']['episode_id'] = rows['EP01']['episode_id']
        for change in (
            lambda m,f:m.update(version=5),
            lambda m,f:f.pop(identity.FILE),
            lambda m,f:f.pop('分集/EP01/制作记录.yaml'),
            lambda m,f:mutate_book(f,lambda b:b.update(project_id='别的作品')),
            lambda m,f:mutate_book(f,lambda b:b['history'][0].update(revision=2)),
            lambda m,f:mutate_book(f,duplicate),
        ):
            bad = self.rewrite(current,change)
            target = self.base/'不应落盘'
            with self.assertRaises(ValueError):
                record_pack.restore_project(target,bad)
            self.assertFalse(target.exists())

    def test_rebind_does_not_allocate_missing_ids_in_restored_copies(self):
        original = identity.apply(self.root, identity.plan(self.root))
        project.add_episode(self.root, 'EP03')
        archive = self.archive()
        for name in ('甲', '乙'):
            moved = self.base / name
            record_pack.restore_project(moved, archive)
            with self.assertRaisesRegex(ValueError, '重绑'):
                identity.plan(moved, {'EP01':'一', 'EP02':'二', 'EP03':'三'}, rebind=True)
            with patch.object(identity, 'uuid4', side_effect=AssertionError('重绑不得补号')):
                ticket = identity.plan(moved, rebind=True)
                self.assertEqual(ticket['episodes'], original['episodes'])
                self.assertEqual(identity.apply(moved, ticket), original)
                self.assertEqual(identity.apply(moved, ticket), original)
            self.assertEqual((moved / identity.FILE).read_bytes(), self.book.read_bytes())
            self.assertEqual(identity.overview(moved)['episodes']['EP03']['status'], 'unregistered')
            self.assertEqual(identity.current(moved, 'EP01')['revision'], 1)
            preview = identity.plan(moved, rebind=True)
            project.add_episode(moved, 'EP04')
            with self.assertRaises(ValueError):
                identity.apply(moved, preview)
        self.assertEqual(identity.apply(self.root, identity.plan(self.root))['revision'], 2)

    def test_legacy_manuscript_and_local_notes_are_not_identity_records(self):
        name = '分集身份.yaml'
        manuscript = self.root / name
        notes = self.root / 'private/分集位置.yaml'
        notes.parent.mkdir(exist_ok=True)
        raw = '分集别称: 原创排期稿\r\n'.encode()
        manuscript.write_bytes(raw)
        notes.write_bytes(b'local notes')
        run = stages.open_stage(self.root, '01')['run_id']
        stages.answer_stage(self.root, run, 'human', '我来定稿')
        def handin(action, **kwargs):
            return work_items.update(self.root, None, run, action, 'draft', 'human', **kwargs)
        handin('assign', description='排期稿')
        initial = handin('finish', artifact=name)
        self.assertIsNone(identity.overview(self.root))
        self.assertTrue(project.check_project(self.root)['valid'])
        project.add_episode(self.root, 'EP03')
        with zipfile.ZipFile(self.archive()) as archive:
            self.assertNotIn(name, archive.namelist())
            self.assertLess(json.loads(archive.read('交接清单.json'))['version'], 6)
        identity.apply(self.root, identity.plan(self.root))
        self.assertEqual(handin('finish', artifact=name), initial)
        handin('approve', artifact=name)
        receipt = stages.finish_stage(self.root, run, name, decided_by='human')
        self.assertEqual(stages.finish_stage(self.root, run, name, decided_by='human'), receipt)
        self.assertEqual(manuscript.read_bytes(), raw)
        self.assertEqual(notes.read_bytes(), b'local notes')
        with zipfile.ZipFile(self.archive()) as archive:
            self.assertIn(identity.FILE, archive.namelist())
            self.assertNotIn(name, archive.namelist())
            self.assertFalse(any(path.startswith('private/') for path in archive.namelist()))

    def test_cli_both_output_forms_and_existing_project_key(self):
        path = self.root/'项目.yaml'
        info = storage.read_yaml(path)
        info['project_id'] = 'legacy-project'
        path.write_bytes(project._record_bytes(info))
        def call(action,*args):
            stream = io.StringIO()
            with redirect_stdout(stream):
                status = cli.main(['episode',action,str(self.root),*args])
            self.assertEqual(status,0)
            return stream.getvalue()
        ticket = self.base/'预览.json'
        ticket.write_text(call('identity-plan','--json'),encoding='utf-8')
        call('identity-apply','--ticket',str(ticket))
        labels = self.base/'展示号.yaml'
        labels.write_text('EP01: 下篇\nEP02: 上篇\n',encoding='utf-8')
        ticket.write_text(call('identity-plan','--labels',str(labels)),encoding='utf-8')
        call('identity-apply','--ticket',str(ticket))
        current = json.loads(call('identity','--episode','EP01','--json'))['data']
        self.assertEqual((current['project_id'],current['label']),('legacy-project','下篇'))

    def test_identity_files_are_not_new_stage_deliverables_but_older_receipts_still_read(self):
        identity.apply(self.root,identity.plan(self.root))
        run = stages.open_stage(self.root,'01')['run_id']
        stages.answer_stage(self.root,run,'human','我来定稿')
        for name in (identity.FILE,identity.LOCAL):
            with self.subTest(name=name),self.assertRaisesRegex(ValueError,'管理文件'):
                stages.finish_stage(self.root,run,name,decided_by='human')
        # 旧版本允许同名普通文件作为成果。原来的签核和重复读取仍可核对。
        raw = self.book.read_bytes()
        receipt = {'path':identity.FILE,'sha256':hashlib.sha256(raw).hexdigest(),'size_bytes':len(raw)}
        project.edit_record(self.root,None,lambda data:data['stage_runs'][0].update(
            status='已完成',decided_by='human',artifact=receipt))
        self.assertEqual(stages.finish_stage(self.root,run,identity.FILE,decided_by='human')['artifact'],receipt)

    def test_migration_keeps_identity_and_can_update_one_of_two_episodes(self):
        source, target = self.base/'旧作',self.base/'新作'
        scripts = source/'01_内容/剧本'
        scripts.mkdir(parents=True)
        for number in ('01','02'):
            (source/f'02_执行/第{number}集').mkdir(parents=True)
            (scripts/f'第{number}集.fountain').write_text('站房。',encoding='utf-8')
        legacy.apply_migration(source,target)
        self.assertFalse((target/identity.FILE).exists())
        identity.apply(target,identity.plan(target))
        first = identity.current(target,'EP01')
        (scripts/'第01集.fountain').write_text('站房外。',encoding='utf-8')
        self.assertEqual(legacy.apply_migration(source,target)['state'],'updated')
        self.assertEqual((target/'分集/EP01/剧本.fountain').read_text(encoding='utf-8'),'站房外。')
        self.assertEqual(identity.current(target,'EP01'),first)
        (target/'分集/EP01').rename(self.base/'原集')
        (scripts/'第01集.fountain').write_text('又改稿。',encoding='utf-8')
        self.assertEqual(legacy.apply_migration(source,target)['state'],'conflicts')
        self.assertFalse((target/'分集/EP01').exists())
