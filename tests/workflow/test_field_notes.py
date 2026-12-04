"""从同一集的两份可打印工作单，把现场意见带回正确的源对象。"""
import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from muxia import field_notes as notes, project, stages, storage, views
from muxia.screenplay import dialogue_lines


class FieldWorkflow(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name) / '旧站房'
        project.init_project(self.root)
        project.add_episode(self.root, 'EP01')
        self.ep = 'EP01'
        self.folder = self.root / '分集/EP01'
        self.board = self.folder / '分镜.yaml'
        self.board.write_text(
            'shots:\n'
            '- id: SH01  # 镜号确定后不变\n'
            '  scene: 门口\n  camera: 平视  # 现场自记\n  shoot_order: 2\n'
            '  picture: {method: capture, intent: 看钥匙}\n  line_ids: [L017, L018]\n'
            '- {id: SH02, scene: 站外, picture: {method: generate, intent: 远景}}\n'
            '- {id: SH03, scene: 厅内, shoot_order: 1, picture: {method: composite, intent: 合成底片}}\n',
            encoding='utf-8')
        self.script = self.folder / '剧本.fountain'
        self.script.write_bytes((
            '[[line:L017]]\r\n@兰\r\n你回来了。\r\n\r\n'
            '[[line:L018]]\r\n@兰\r\n（轻）\r\n你回[[不要念的私注]]来了。\r\n').encode('utf-8-sig'))

    def start(self, code, *, new_round=False):
        run = stages.open_stage(self.root, code, self.ep, new_round)
        stages.answer_stage(self.root, run['run_id'], 'human', '这阶段我定稿。', self.ep)
        return run['run_id']

    def export(self, kind, run):
        return views.export_sheet(self.root, run, kind, self.ep)

    def add(self, sheet, nid, target, oid, field, value):
        return notes.add_note(self.root, self.ep, sheet['path'], nid, target, oid,
                              field, value, '纸上原批注：' + str(value))

    def test_both_views_and_annotation_return(self):
        board_run, sheet_run = self.start('03'), self.start('04')
        story, field = self.export('storyboard', board_run), self.export('shooting', sheet_run)
        for result, expected in [(story, ['SH01', 'SH02', 'SH03']), (field, ['SH03', 'SH01'])]:
            content = (self.root / result['path']).read_text()
            self.assertEqual([line.split('|')[1].strip() for line in content.splitlines()
                              if line.startswith('| SH')], expected)
            self.assertIn('L018 · 兰　你回来了。', content)
            self.assertNotIn('不要念的私注', content)
        sheet = self.root / field['path']
        sheet.write_bytes(sheet.read_bytes() + '现场手写：镜头稍低。'.encode())
        original_paper = sheet.read_bytes()
        original_board, original_script = self.board.read_bytes(), self.script.read_bytes()
        self.add(field, 'N1', 'shot', 'SH01', 'camera', '稍低')
        words = self.add(field, 'N2', 'line', 'L018', 'text', '你终于回来了。')
        self.assertEqual(words, self.add(field, 'N2', 'line', 'L018', 'text', '你终于回来了。'))
        self.assertEqual(self.script.read_bytes(), original_script)
        self.assertEqual(self.board.read_bytes(), original_board)
        with self.assertRaises(ValueError):
            notes.apply_note(self.root, self.ep, 'N2', board_run, 'human')
        with self.assertRaises(ValueError):
            notes.apply_note(self.root, self.ep, 'N1', board_run, 'ai')
        # 已定稿的剧本须在新轮取得真实答复。
        first_script = self.start('02')
        stages.finish_stage(self.root, first_script, '分集/EP01/剧本.fountain', self.ep, 'human')
        with self.assertRaises(ValueError):
            notes.apply_note(self.root, self.ep, 'N2', first_script, 'human')
        new = stages.open_stage(self.root, '02', self.ep, True)
        with self.assertRaises(ValueError):
            notes.apply_note(self.root, self.ep, 'N2', new['run_id'], 'human')
        stages.answer_stage(self.root, new['run_id'], 'human', '合并纸面 N2 的第二句。', self.ep)
        notes.apply_note(self.root, self.ep, 'N1', board_run, 'human')
        fixed = notes.apply_note(self.root, self.ep, 'N2', new['run_id'], 'human')
        self.assertEqual(notes.apply_note(self.root, self.ep, 'N2', new['run_id'], 'human'), fixed)
        self.assertEqual(self.script.read_bytes(), original_script.replace(
            '你回[[不要念的私注]]'.encode(), '你终于回[[不要念的私注]]'.encode()))
        self.assertIn('# 现场自记'.encode(), self.board.read_bytes())
        self.assertEqual(self.board.read_bytes(), original_board.replace('平视'.encode(), '"稍低"'.encode()))
        for result in (self.export('storyboard', board_run), self.export('shooting', sheet_run)):
            content = (self.root / result['path']).read_text()
            for item in ('稍低', 'L017 · 兰　你回来了。', 'L018 · 兰　你终于回来了。'):
                self.assertIn(item, content)
        for raw, ext in [(original_script, '.fountain'), (original_board, '.yaml')]:
            self.assertEqual((self.folder / '现场批注原稿' / (hashlib.sha256(raw).hexdigest() + ext)).read_bytes(), raw)
        self.assertEqual(sheet.read_bytes(), original_paper)

    def test_patch_keeps_omitted_dialogue_and_finds_the_visible_marker(self):
        original = ('/*\r\n[[line:L018]]\r\n@兰\r\n删掉的原话。\r\n*/\r\n'
                    '[[line:L017]]\r\n@兰\r\n等。\r\n\r\n'
                    '[[line:L018]]\r\n@兰\r\n你回/*现场：\r\n[[line:OLD]]*/来了。\r\n')
        self.script.write_bytes(original.encode('utf-8-sig'))
        sheet = self.export('shooting',self.start('04'))
        content = (self.root/sheet['path']).read_text(encoding='utf-8')
        self.assertNotIn('删掉的原话',content)
        self.add(sheet,'N1','line','L018','text','你回来了呀。')
        notes.apply_note(self.root,self.ep,'N1',self.start('02'),'human')
        self.assertEqual(self.script.read_bytes(),original.replace('来了。','来了呀。').encode('utf-8-sig'))

    def test_approved_revision_from_indexed_original_keeps_original_bytes(self):
        from muxia import manuscript
        raw = self.script.read_bytes().replace(b'[[line:L017]]\r\n',b'').replace(b'[[line:L018]]\r\n',b'')
        self.script.write_bytes(raw)
        digest = hashlib.sha256(raw).hexdigest()
        run = self.start('02')
        manuscript.bind(self.root,self.ep,run,'human',digest,{'L017':1,'L018':4})
        copied = manuscript.working_copy(self.root,self.ep,run)
        self.assertTrue((self.root/copied['path']).is_file())
        sheet = self.export('storyboard',self.start('03'))
        self.add(sheet,'N8','line','L018','text','你终于回来了。')
        self.assertEqual(self.script.read_bytes(),raw)
        notes.apply_note(self.root,self.ep,'N8',run,'human')
        self.assertEqual((self.folder/'现场批注原稿'/f'{digest}.fountain').read_bytes(),raw)
        lines = manuscript.read_dialogue(self.root,self.ep)
        self.assertEqual((lines['L017']['text'],lines['L018']['text']),('你回来了。','你终于回来了。'))
        self.assertNotIn('dialogue_index',project.open_record(self.root,self.ep))

    def test_stale_item_conflict_and_independent_fields(self):
        run = self.start('03')
        sheet = self.export('storyboard', run)
        self.board.write_bytes(self.board.read_bytes().replace('平视'.encode(), '俯拍'.encode()))
        self.add(sheet, 'N1', 'shot', 'SH01', 'camera', '低机位')
        self.add(sheet, 'N2', 'shot', 'SH01', 'sound', '留现场底声')
        self.add(sheet, 'N3', 'shot', 'SH02', 'check', '核对站名')
        self.add(sheet, 'N4', 'shot', 'SH01', 'shoot_order', '4')
        with self.assertRaisesRegex(ValueError, '已改版'):
            notes.apply_note(self.root, self.ep, 'N1', run, 'human')
        for nid in ('N2', 'N3', 'N4'):
            notes.apply_note(self.root, self.ep, nid, run, 'human')
        doc = views.read_storyboard(self.board)
        self.assertEqual((doc['shots'][0]['camera'],doc['shots'][0]['sound'],doc['shots'][1]['check']),
                         ('俯拍', '留现场底声', '核对站名'))
        self.assertEqual(doc['shots'][0]['shoot_order'], 4)
        self.assertEqual(notes.list_notes(self.root, self.ep)['notes'][0]['status'], 'pending')
        with self.assertRaises(ValueError):
            self.add(sheet, 'N1', 'shot', 'SH01', 'camera', '这不是原批注')

    def test_write_failure_is_recoverable(self):
        run = self.start('03')
        sheet = self.export('storyboard', run)
        self.add(sheet, 'N1', 'shot', 'SH01', 'camera', '半高')
        self.add(sheet, 'N2', 'shot', 'SH03', 'sound', '环境声')
        actual_write = storage.atomic_write

        def fail_final(path, raw):
            if path.name == '现场批注.yaml' and b'status: applied' in raw:
                raise OSError('模拟断电')
            return actual_write(path, raw)

        with patch.object(storage, 'atomic_write', side_effect=fail_final):
            with self.assertRaises(OSError):
                notes.apply_note(self.root, self.ep, 'N1', run, 'human')
        self.assertEqual(views.read_storyboard(self.board)['shots'][0]['camera'], '半高')
        self.assertEqual(notes.list_notes(self.root, self.ep)['notes'][0]['status'], 'applying')
        pending = {row['task']:row['reason'] for row in project.check_project(self.root,self.ep)['pending']}
        self.assertIn('中断',pending['N1'])
        self.assertIn('03 分镜',pending['N2'])
        with self.assertRaisesRegex(ValueError, 'N1'):
            notes.apply_note(self.root, self.ep, 'N2', run, 'human')
        self.assertEqual(notes.apply_note(self.root, self.ep, 'N1', run, 'human')['status'], 'applied')
        self.assertEqual(notes.apply_note(self.root, self.ep, 'N2', run, 'human')['status'], 'applied')
        self.assertNotIn('pending',project.check_project(self.root,self.ep))

    def test_stages_and_scopes(self):
        run = self.start('03')
        sheet = self.export('storyboard', run)
        project.add_episode(self.root, 'EP02')
        with self.assertRaises(ValueError):
            notes.add_note(self.root, 'EP02', sheet['path'], 'N1', 'line', 'L018', 'text', '走了。', '原话')
        with self.assertRaises(ValueError):
            self.export('shooting', run)
        stages.pause_stage(self.root, run, self.ep)
        with self.assertRaises(ValueError):
            self.export('storyboard', run)
        stages.resume_stage(self.root, run, self.ep)
        other = self.root / '分集/EP02/剧本.fountain'
        other.write_bytes(self.script.read_bytes())
        self.script.unlink()
        try:
            self.script.symlink_to(other)
        except (OSError, NotImplementedError) as exc:
            self.skipTest(f'本机没有文件链接权限：{exc}')
        with self.assertRaisesRegex(ValueError, '链接'):
            self.export('storyboard', run)
        with self.assertRaisesRegex(ValueError, '链接'):
            self.export('shooting', self.start('04'))


class NewDialogue(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve() / '批注'
        self.ep = 'EP01'
        project.init_project(self.root)
        project.add_episode(self.root,self.ep)
        self.folder = self.root / '分集/EP01'
        self.board = self.folder / '分镜.yaml'
        self.script = self.folder / '剧本.fountain'
        self.board.write_text('shots:\n  - id: S1\n    scene: 站房\n    picture: {method: capture, intent: 挥手}\n'
                              '    line_ids:\n      - L1  # 原稿\n      - L2\n',encoding='utf-8')
        self.script.write_bytes('[[line:L1]]\r\n@兰\r\n等我。\r\n\r\n[[line:L2]]\r\n@青\r\n等我。\r\n'.encode('utf-8-sig'))

    def start(self, phase):
        rid = stages.open_stage(self.root,phase,self.ep)['run_id']
        stages.answer_stage(self.root,rid,'human','我核对这一项',self.ep)
        return rid

    def propose(self, **anchor):
        from muxia import new_lines
        self.three = self.start('03')
        sheet = views.export_sheet(self.root,self.three,'storyboard',self.ep)['path']
        return new_lines.add(self.root,self.ep,sheet,'N1','S1','L3','兰','马上回来。','现场补一句',**anchor)

    def test_separate_approvals_and_recovery(self):
        raw = self.script.read_bytes()
        board = self.board.read_bytes()
        item = self.propose(after_line='L1')
        self.assertEqual((self.script.read_bytes(),self.board.read_bytes()),(raw,board))
        link = item['storyboard']['id']
        self.assertEqual([row['task'] for row in project.check_project(self.root,self.ep)['pending']],['N1',link])
        with self.assertRaisesRegex(ValueError,'先在剧本'):
            notes.apply_note(self.root,self.ep,link,self.three,'human')
        two = self.start('02')
        actual = notes._save
        def failure(root,episode,data):
            if data['notes'][0]['status'] == 'applied':
                raise OSError('写回中断')
            actual(root,episode,data)
        with patch.object(notes,'_save',side_effect=failure),self.assertRaises(OSError):
            notes.apply_note(self.root,self.ep,'N1',two,'human')
        notes.apply_note(self.root,self.ep,'N1',two,'human')
        self.assertEqual(list(dialogue_lines(self.script.read_text(encoding='utf-8-sig'))),['L1','L3','L2'])
        self.assertEqual(self.board.read_bytes(),board)
        approved = self.script.read_bytes()
        self.script.write_bytes(approved.replace(b'line:L3',b'line:TMP').replace(b'line:L2',b'line:L3')
                                .replace(b'line:TMP',b'line:L2'))
        with self.assertRaisesRegex(ValueError,'台词'):
            notes.apply_note(self.root,self.ep,link,self.three,'human')
        self.script.write_bytes(approved)
        notes.apply_note(self.root,self.ep,link,self.three,'human')
        self.assertIn('# 原稿',self.board.read_text(encoding='utf-8'))
        self.assertEqual(storage.read_yaml(self.board)['shots'][0]['line_ids'],['L1','L3','L2'])
        from muxia import record_pack
        archive = record_pack.pack_project(self.root)
        target = self.root.parent/'副本'
        record_pack.restore_project(target,self.root/archive['path'])
        self.assertEqual(notes.list_notes(target,self.ep),notes.list_notes(self.root,self.ep))

    def test_unwritten_insert_can_be_authorized_again_after_round_changes(self):
        self.propose(after_line='L1')
        two = self.start('02')
        original = self.script.read_bytes()
        save = storage.atomic_write
        def interrupt(path,raw):
            if path == self.script:
                raise OSError('写剧本前中断')
            save(path,raw)
        with patch.object(storage,'atomic_write',side_effect=interrupt),self.assertRaises(OSError):
            notes.apply_note(self.root,self.ep,'N1',two,'human')
        stages.finish_stage(self.root,two,'分集/EP01/剧本.fountain',self.ep,'human')
        fresh = stages.open_stage(self.root,'02',self.ep,new_round=True)['run_id']
        stages.answer_stage(self.root,fresh,'ai','这轮由 AI 合入补词。',self.ep)
        with self.assertRaises(ValueError):
            notes.apply_note(self.root,self.ep,'N1',fresh,'human')
        self.assertEqual(self.script.read_bytes(),original)
        self.script.write_bytes(original+b'\n')
        with self.assertRaisesRegex(ValueError,'另有修改'):
            notes.apply_note(self.root,self.ep,'N1',fresh,'ai')
        self.script.write_bytes(original)
        result = notes.apply_note(self.root,self.ep,'N1',fresh,'ai')
        self.assertEqual(result['merge']['run_id'],fresh)
        self.assertEqual(result['merge']['decided_by'],'ai')
        self.assertEqual(self.script.read_bytes().count(b'[[line:L3]]'),1)

    def test_interrupted_receipt_can_finish_after_script_round_closes(self):
        self.propose(after_line='L1')
        two = self.start('02')
        save = notes._save
        def interrupt(root,episode,data):
            if data['notes'][0]['status'] == 'applied':
                raise OSError('登记中断')
            save(root,episode,data)
        with patch.object(notes,'_save',side_effect=interrupt),self.assertRaises(OSError):
            notes.apply_note(self.root,self.ep,'N1',two,'human')
        actual = self.script.read_bytes()
        stages.finish_stage(self.root,two,'分集/EP01/剧本.fountain',self.ep,'human')
        with self.assertRaises(ValueError):
            notes.apply_note(self.root,self.ep,'N1',two,'ai')
        self.assertEqual(notes.apply_note(self.root,self.ep,'N1',two,'human')['status'],'applied')
        self.assertEqual(self.script.read_bytes(),actual)
        self.script.write_bytes(actual.replace('等我'.encode(),'别等'.encode(),1))
        with self.assertRaisesRegex(ValueError,'锚点'):
            notes.apply_note(self.root,self.ep,'N1-shot',self.three,'human')

    def test_row_insert_preserves_unmarked_dialogue_and_rechecks_position_before_link(self):
        self.board.write_text('shots: [{id: S1, scene: 站房, picture: {method: capture, intent: 挥手}}]',encoding='utf-8')
        original = '@兰\n原话。\n\n站台清空。\n'
        self.script.write_text(original,encoding='utf-8')
        with self.assertRaisesRegex(ValueError,'说话人块'):
            self.propose(after_row=1)
        self.assertEqual(self.script.read_text(encoding='utf-8'),original)
        self.propose(after_row=2)
        notes.apply_note(self.root,self.ep,'N1',self.start('02'),'human')
        merged = self.script.read_text(encoding='utf-8')
        self.script.write_text(original+'\n[[line:L3]]\n@兰\n马上回来。\n',encoding='utf-8')
        with self.assertRaisesRegex(ValueError,'行号'):
            notes.apply_note(self.root,self.ep,'N1-shot',self.three,'human')
        self.script.write_text(merged.replace('站台清空','夜幕降临'),encoding='utf-8')
        notes.apply_note(self.root,self.ep,'N1-shot',self.three,'human')

    def test_first_dialogue_and_stale_anchor(self):
        self.script.write_text('她走向门口。\n',encoding='utf-8')
        self.board.write_text('shots: [{id: S1, scene: 站房, picture: {method: capture, intent: 挥手}}]',encoding='utf-8')
        self.propose(after_row=1)
        two = self.start('02')
        original = self.script.read_bytes()
        self.script.write_text('她已经离开。',encoding='utf-8')
        with self.assertRaisesRegex(ValueError,'锚点'):
            notes.apply_note(self.root,self.ep,'N1',two,'human')
        self.script.write_bytes(original)
        notes.apply_note(self.root,self.ep,'N1',two,'human')
        from muxia import record_pack
        pack = record_pack.pack_project(self.root)
        backup = next(r for r in pack['companions'] if r['purpose'] == '补词行号核对原稿')
        self.assertEqual((self.root/backup['path']).read_bytes(),original)
        self.assertNotIn(backup['path'],pack['included_files'])
        notes.apply_note(self.root,self.ep,'N1-shot',self.three,'human')
        self.assertEqual(storage.read_yaml(self.board)['shots'][0]['line_ids'],['L3'])
        self.assertNotIn(backup,record_pack.pack_project(self.root)['companions'])

    def test_original_row_numbers_and_independent_deciders(self):
        from muxia import manuscript, work_items
        raw = '@兰\r\n等我。\r\n\r\n@青\r\n等我。\r\n'.encode('utf-8-sig')
        self.script.write_bytes(raw)
        two = stages.open_stage(self.root,'02',self.ep)['run_id']
        stages.answer_stage(self.root,two,'collaborative','我定整稿，AI 定新增台词',self.ep,
                            '旧稿','新增台词','human','逐句交回')
        manuscript.bind(self.root,self.ep,two,'human',hashlib.sha256(raw).hexdigest(),{'L1':1,'L2':4})
        work_items.update(self.root,self.ep,two,'decide','L3','ai',kind='line',decided_by='ai',reply='新句交给 AI')
        self.propose(after_row=2)
        with self.assertRaises(ValueError):
            notes.apply_note(self.root,self.ep,'N1',two,'human')
        self.assertEqual(self.script.read_bytes(),raw)
        notes.apply_note(self.root,self.ep,'N1',two,'ai')
        self.assertEqual(list(manuscript.read_dialogue(self.root,self.ep)),['L1','L3','L2'])
        notes.apply_note(self.root,self.ep,'N1-shot',self.three,'human')
        self.assertEqual(storage.read_yaml(self.board)['shots'][0]['line_ids'],['L1','L3','L2'])
