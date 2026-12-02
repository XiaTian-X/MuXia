"""Stage decisions, episode isolation and delivery receipts through the project API."""
import hashlib
import json
import shutil
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from muxia import project, stages, storage, views


class StageTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / '旧站房'
        project.init_project(self.root)
        project.add_episode(self.root, 'EP01')

    def artifact(self, relative, content=b'material'):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        return path

    def test_nine_stages_and_three_modes(self):
        focuses = storage.read_yaml(storage.ROOT / 'rules/reviews.yaml')
        self.assertEqual(set(focuses), {f'{i:02}' for i in range(1, 10)})
        for number in range(1, 10):
            stage = f'{number:02}'
            episode = None if number == 1 else 'EP01'
            for round_number, mode in enumerate(['human', 'collaborative', 'ai'], 1):
                with self.subTest(stage=stage, mode=mode):
                    run = stages.open_stage(self.root, stage, episode, new_round=round_number > 1)
                    self.assertEqual((run['round'], run['scope'], run['status']),
                                     (round_number, episode or '项目', '待答'))
                    self.assertIsNone(run['mode'])
                    self.assertIsNone(run['user_reply'])
                    self.assertTrue(run['question'])
                    self.assertTrue(run['deliverable'])
                    self.assertEqual(run['review_focus'], focuses[stage])
                    self.assertEqual(stages.open_stage(self.root, stage, episode), run)
                    options = dict(human_work='写对白', ai_work='写旁白',
                                   final_decider='human', handoff='合稿时交接') if mode == 'collaborative' else {}
                    reply = {'human': '我来定稿，只登记。', 'collaborative': '我们分写，合稿我定。',
                             'ai': '这一阶段由 AI 独立定稿。'}[mode]
                    started = stages.answer_stage(self.root, run['run_id'], mode, reply, episode, **options)
                    self.assertEqual(started['status'], '进行中')
                    self.assertEqual(started, stages.answer_stage(self.root, run['run_id'], mode, reply,
                                                                  episode, **options))
                    self.assertEqual(stages.open_stage(self.root, stage, episode), started)
                    area = Path('系列设定') if number == 1 else Path('分集/EP01')
                    name = (area / f'交回-{stage}-{mode}.md').as_posix()
                    content = f'确认为第 {number} 阶段的交付稿。'.encode()
                    self.artifact(name, content)
                    actor = 'ai' if mode == 'ai' else 'human'
                    with self.assertRaises(ValueError):
                        stages.finish_stage(self.root, run['run_id'], name, episode,
                                            decided_by='human' if actor == 'ai' else 'ai')
                    done = stages.finish_stage(self.root, run['run_id'], name, episode, decided_by=actor)
                    self.assertEqual((done['status'], done['decided_by']), ('已完成', actor))
                    self.assertEqual(done['artifact']['sha256'], hashlib.sha256(content).hexdigest())
                    self.assertEqual(done['artifact']['path'], name)
                    self.assertEqual(done, stages.finish_stage(self.root, run['run_id'], name,
                                                               episode, decided_by=actor))
                    with self.assertRaises(ValueError):
                        stages.open_stage(self.root, stage, episode)
        self.assertEqual(len(project.open_record(self.root)['stage_runs']), 3)
        self.assertEqual(len(project.open_record(self.root, 'EP01')['stage_runs']), 24)

    def test_review_focus_stays_with_opening_round(self):
        original = stages.open_stage(self.root, '07', 'EP01')
        self.assertIn('整版', original['review_focus'])
        source = self.root.parent / '新版规则'
        shutil.copytree(storage.ROOT / 'rules', source / 'rules')
        rules_path = source / 'rules/reviews.yaml'
        rules = storage.read_yaml(rules_path)
        rules['07'] = '本版新增片尾字幕核对。'
        rules_path.write_text(json.dumps(rules, ensure_ascii=False), encoding='utf-8')
        with patch.object(storage, 'ROOT', source):
            self.assertEqual(stages.open_stage(self.root, '07', 'EP01'), original)
            run_id = original['run_id']
            stages.answer_stage(self.root, run_id, 'ai', '你审本次文字稿并定稿。', 'EP01')
            name = '分集/EP01/文字稿核对.md'
            self.artifact(name, '本次交回的文字稿核对意见。'.encode())
            stages.finish_stage(self.root, run_id, name, 'EP01', 'ai')
            new = stages.open_stage(self.root, '07', 'EP01', new_round=True)
            self.assertEqual(new['review_focus'], rules['07'])
            # 旧开发包保存的待答轮次可续作，不能替它补写当时不存在的约定。
            project.edit_record(self.root, 'EP01', lambda r: r['stage_runs'][-1].pop('review_focus'))
            self.assertNotIn('review_focus', stages.open_stage(self.root, '07', 'EP01'))
            self.assertEqual(project.open_record(self.root, 'EP01')['stage_runs'][0]['review_focus'],
                             original['review_focus'])

    def test_partial_cooperation_recovery_and_conflicts(self):
        run = stages.open_stage(self.root, '02', 'EP01')['run_id']

        def answer(reply, **options):
            return stages.answer_stage(self.root, run, 'collaborative', reply, 'EP01', **options)

        partial = answer('我写原对白。', human_work='原对白')
        self.assertEqual(set(partial['missing_fields']), {'ai_work', 'final_decider', 'handoff'})
        self.assertEqual(partial, project.open_record(self.root, 'EP01')['stage_runs'][0])
        self.assertEqual(partial, stages.open_stage(self.root, '02', 'EP01'))
        self.assertEqual(partial, answer('我写原对白。', human_work='原对白'))
        self.artifact('分集/EP01/对白.md')
        with self.assertRaises(ValueError):
            stages.finish_stage(self.root, run, '分集/EP01/对白.md', 'EP01', decided_by='human')
        with self.assertRaises(ValueError):
            answer('原分工有误。', human_work='另一段')
        with self.assertRaises(ValueError):
            stages.answer_stage(self.root, run, 'ai', '换个模式。', 'EP01')
        started = answer('你写旁白，合稿我定。', ai_work='旁白', final_decider='human', handoff='通读合稿')
        self.assertEqual((started['status'], started['human_work'], started['final_decider']),
                         ('进行中', '原对白', 'human'))
        self.assertEqual(started['user_reply'], '我写原对白。')
        self.assertEqual(started['additional_replies'], ['你写旁白，合稿我定。'])
        with self.assertRaises(ValueError):
            answer('变更定稿人。', final_decider='ai')
        self.assertEqual(project.open_record(self.root, 'EP01')['stage_runs'][0], started)

    def test_episode_scope_and_validation(self):
        project.add_episode(self.root, 'EP02')
        for stage, episode in [('00', None), ('10', 'EP01'), (1, None), ('01', 'EP01'),
                               ('02', None), ('02', '../EP01'), ('02', 'EP77')]:
            with self.subTest(stage=stage, episode=episode), self.assertRaises((ValueError, OSError)):
                stages.open_stage(self.root, stage, episode)
        runs = [stages.open_stage(self.root, '02', e) for e in ('EP01', 'EP02')]
        self.assertEqual([r['run_id'] for r in runs], ['R001', 'R001'])
        for mode, reply in [('magic', '我来。'), ('human', ''), ('ai', '  ')]:
            with self.assertRaises(ValueError):
                stages.answer_stage(self.root, 'R001', mode, reply, 'EP01')
        with self.assertRaises(ValueError):
            stages.answer_stage(self.root, 'R002', 'human', '我来。', 'EP01')
        with self.assertRaises(ValueError):
            stages.answer_stage(self.root, 'R001', 'human', '我来。', 'EP01', final_decider='ai')
        with self.assertRaises(ValueError):
            stages.answer_stage(self.root, 'R001', 'human', '我来。', 'EP01', ai_work='另写结尾')
        stages.answer_stage(self.root, 'R001', 'human', '我来。', 'EP01')
        self.assertIsNone(project.open_record(self.root, 'EP02')['stage_runs'][0]['user_reply'])
        self.artifact('分集/EP02/原稿.md')
        self.artifact('分集/EP01/空.md', b'')
        for name in ['分集/EP02/原稿.md', '分集/EP01/空.md', '分集/EP01/缺失.md',
                     '项目.yaml', '.muxia.lock', '分集/EP01/制作记录.yaml', '分集/EP01', '../外部.md']:
            with self.subTest(artifact=name), self.assertRaises(ValueError):
                stages.finish_stage(self.root, 'R001', name, 'EP01', decided_by='human')

    def test_human_original_and_changed_version(self):
        stages.open_stage(self.root, '02', 'EP01')
        stages.answer_stage(self.root, 'R001', 'human', '请按原字原句登记。', 'EP01')
        name = '分集/EP01/用户原稿.fountain'
        content = b'\xef\xbb\xbf' + '同一句。\r\n同一句。\r\n'.encode()
        original = self.artifact(name, content)
        with self.assertRaises(ValueError):
            stages.finish_stage(self.root, 'R001', name, 'EP01')
        result = stages.finish_stage(self.root, 'R001', name, 'EP01', decided_by='human')
        self.assertEqual(original.read_bytes(), content)
        original.write_bytes('创作者交来新版。'.encode())
        with self.assertRaises(ValueError):
            stages.finish_stage(self.root, 'R001', name, 'EP01', decided_by='human')
        self.assertEqual(project.open_record(self.root, 'EP01')['stage_runs'], [result])
        next_round = stages.open_stage(self.root, '02', 'EP01', new_round=True)
        self.assertEqual((next_round['run_id'], next_round['round'], next_round['status']),
                         ('R002', 2, '待答'))

    def test_mid_round_handoff_preserves_original_and_other_episode(self):
        project.add_episode(self.root, 'EP02')
        run = stages.open_stage(self.root, '02', 'EP01')['run_id']
        other = stages.open_stage(self.root, '02', 'EP02')
        with self.assertRaises(ValueError):
            stages.revise_stage(self.root, run, 'ai', '接手吧。', 'EP01')
        stages.answer_stage(self.root, run, 'human', '对白我自己写。', 'EP01')
        with self.assertRaises(ValueError):
            stages.revise_stage(self.root, run, 'collaborative', '改成合作。', 'EP01', ai_work='动作')
        self.assertEqual(project.open_record(self.root, 'EP01')['stage_runs'][0]['mode'], 'human')
        options = dict(human_work='保留我原写的对白', ai_work='动作和旁白', final_decider='ai',
                       handoff='以我交回的原对白为准，由 AI 合稿定版')
        def handoff():
            return stages.revise_stage(self.root, run, 'collaborative', '这一场换成你来合稿。', 'EP01', **options)
        changed = handoff()
        self.assertEqual(changed, handoff())
        self.assertEqual((changed['round'], changed['final_decider'], len(changed['revisions'])), (1, 'ai', 1))
        self.assertEqual(changed['revisions'][0]['previous'],
                         {'mode': 'human', 'user_reply': '对白我自己写。', 'final_decider': 'human'})
        amended = stages.revise_stage(self.root, run, 'collaborative', '你只加最后一段动作。', 'EP01',
                                      ai_work='最后一段动作')
        self.assertEqual(amended['handoff'], options['handoff'])
        self.assertEqual(amended['revisions'][-1]['previous']['ai_work'], '动作和旁白')
        self.assertEqual(project.open_record(self.root, 'EP02')['stage_runs'], [other])
        name = '分集/EP01/合稿.fountain'
        self.artifact(name)
        with self.assertRaises(ValueError):
            stages.finish_stage(self.root, run, name, 'EP01', decided_by='human')
        stages.finish_stage(self.root, run, name, 'EP01', decided_by='ai')
        with self.assertRaises(ValueError):
            stages.revise_stage(self.root, run, 'ai', '再改一次。', 'EP01')

    def test_hand_edited_stage_history(self):
        ep = 'EP01'
        record = project.open_record(self.root, ep)
        pending = stages.open_stage(self.root, '02', ep)
        run_id = pending['run_id']
        partial = stages.answer_stage(self.root, run_id, 'collaborative', '我写对白。', ep, human_work='对白')
        joint = stages.answer_stage(self.root, run_id, 'collaborative', '你写动作，我合稿。', ep,
                                    ai_work='动作', final_decider='human', handoff='合稿')
        solo = stages.revise_stage(self.root, run_id, 'human', '我接手全稿。', ep)
        name = '分集/EP01/原稿.txt'
        self.artifact(name)
        signed = stages.finish_stage(self.root, run_id, name, ep, 'human')
        variants = [
            [dict(pending, status='进行中')], [dict(joint, mode='human')], [dict(solo, scope='EP02')],
            [dict(solo, stage='01')], [dict(solo, round=2)], [dict(partial, missing_fields=['human_work'])],
            [solo, dict(pending, run_id='R002', round=2)], [dict(signed, decided_by='ai')],
            [{k: v for k, v in signed.items() if k != 'artifact'}],
            [dict(solo, revisions=[dict(solo['revisions'][0], user_reply='错贴的答复')])],
        ]
        for path in ('../外部.txt', 'D:/原稿.txt', '分集/EP02/原稿.txt', '项目.yaml', '分集/EP01/制作记录.yaml'):
            variants.append([dict(signed, artifact=dict(signed['artifact'], path=path))])
        path = self.root / '分集/EP01/制作记录.yaml'
        for runs in variants:
            with self.subTest(runs=runs):
                edited = json.dumps(dict(record, stage_runs=runs), ensure_ascii=False).encode()
                path.write_bytes(edited)
                with self.assertRaises(ValueError):
                    project.check_project(self.root)
                with self.assertRaises(ValueError):
                    stages.open_stage(self.root, '04', ep)
                self.assertEqual(path.read_bytes(), edited)

    def test_pause_and_resume_each_open_state(self):
        run = stages.open_stage(self.root, '01')['run_id']
        original = project.open_record(self.root)['stage_runs'][0]
        brief = self.artifact('立项稿.yaml', 'premise: 候车室里的告别\n'.encode())
        for prev_status in ['待答', '进行中']:
            if prev_status == '进行中':
                original = stages.answer_stage(self.root, run, 'ai', '立项由 AI 定稿。')
            paused = stages.pause_stage(self.root, run)
            self.assertEqual((paused['status'], paused['paused_from']), ('暂缓', prev_status))
            self.assertEqual(paused, stages.pause_stage(self.root, run))
            self.assertEqual(paused, stages.open_stage(self.root, '01'))
            for call in [lambda: stages.answer_stage(self.root, run, 'ai', '立项由 AI 定稿。'),
                         lambda: stages.finish_stage(self.root, run, '立项稿.yaml', decided_by='ai'),
                         lambda: stages.revise_stage(self.root, run, 'ai', '改交付物。'),
                         lambda: views.export_sheet(self.root, run, 'brief')]:
                with self.assertRaises(ValueError):
                    call()
            self.assertEqual(original, stages.resume_stage(self.root, run))
            self.assertEqual(original, stages.resume_stage(self.root, run))
            if prev_status == '待答':
                self.assertIsNone(original['user_reply'])
                with self.assertRaises(ValueError):
                    stages.finish_stage(self.root, run, '立项稿.yaml', decided_by='ai')
        stages.finish_stage(self.root, run, '立项稿.yaml', decided_by='ai')
        self.assertEqual(brief.read_text(), 'premise: 候车室里的告别\n')
        for action in (stages.pause_stage, stages.resume_stage):
            with self.assertRaises(ValueError):
                action(self.root, run)

    def test_pause_partial_cooperation_keeps_missing_fields(self):
        run = stages.open_stage(self.root, '02', 'EP01')['run_id']
        partial = stages.answer_stage(self.root, run, 'collaborative', '我只写对白。', 'EP01', human_work='对白')
        stages.pause_stage(self.root, run, 'EP01')
        self.assertEqual(partial, stages.resume_stage(self.root, run, 'EP01'))
        started = stages.answer_stage(self.root, run, 'collaborative', '你写旁白，我通读。', 'EP01',
                                      ai_work='旁白', handoff='合稿通读', final_decider='human')
        self.assertEqual(started['status'], '进行中')

    def test_known_templates_require_actual_content(self):
        for stage, episode, name in [('01', None, '立项稿.yaml'), ('03', 'EP01', '分集/EP01/分镜.yaml')]:
            with self.subTest(stage=stage):
                run = stages.open_stage(self.root, stage, episode)
                stages.answer_stage(self.root, run['run_id'], 'ai', '这一阶段你定。', episode)
                before = (self.root / name).read_bytes()
                with self.assertRaises(ValueError):
                    stages.finish_stage(self.root, run['run_id'], name, episode, decided_by='ai')
                self.assertEqual((self.root / name).read_bytes(), before)
                self.assertEqual(project.open_record(self.root, episode)['stage_runs'][0]['status'], '进行中')

    def test_internal_link_cannot_register_other_episode(self):
        project.add_episode(self.root, 'EP02')
        run = stages.open_stage(self.root, '02', 'EP01')
        stages.answer_stage(self.root, run['run_id'], 'human', '我交原稿。', 'EP01')
        other = self.artifact('分集/EP02/原稿.md')
        alias = self.root / '分集/EP01/同名.md'
        try:
            alias.symlink_to(other)
        except (NotImplementedError, OSError) as exc:
            self.skipTest(f'创建文件链接不可用：{exc}')
        with self.assertRaises(ValueError):
            stages.finish_stage(self.root, run['run_id'], '分集/EP01/同名.md', 'EP01', decided_by='human')
        self.assertEqual(other.read_bytes(), b'material')

    def test_parallel_open_allocates_one_round(self):
        with ThreadPoolExecutor(max_workers=4) as executor:
            runs = list(executor.map(lambda _: stages.open_stage(self.root, '03', 'EP01'), range(4)))
        self.assertTrue(all(r == runs[0] for r in runs))
        self.assertEqual(project.open_record(self.root, 'EP01')['stage_runs'], [runs[0]])


if __name__ == '__main__':
    unittest.main()
