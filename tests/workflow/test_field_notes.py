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
        with self.assertRaisesRegex(ValueError, 'N1'):
            notes.apply_note(self.root, self.ep, 'N2', run, 'human')
        self.assertEqual(notes.apply_note(self.root, self.ep, 'N1', run, 'human')['status'], 'applied')
        self.assertEqual(notes.apply_note(self.root, self.ep, 'N2', run, 'human')['status'], 'applied')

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
