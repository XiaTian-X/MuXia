"""以虚构原稿和媒体字节核对分项签核、退回后的下游约束及历史读取。"""
import hashlib
import json
from pathlib import Path
import zipfile
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from muxia import asset_review, creative, delivery, media, project, publish, record_pack, render, speech, stages, storage, takes, timeline, views, work_items


class Decisions(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve() / "短片"
        self.ep = "EP01"
        project.init_project(self.root)
        project.add_episode(self.root, self.ep)
        self.folder = self.root / "分集" / self.ep

    def start(self, phase, episode=None):
        episode = episode or self.ep
        rid = stages.open_stage(self.root, phase, episode)["run_id"]
        stages.answer_stage(self.root, rid, "collaborative", "本轮一起完成", episode,
                            "我核定整轮", "AI 协助制作", "human", "按作品原件交回")
        return rid

    def decide(self, run, kind, key, actor="ai", owner="human"):
        return work_items.update(self.root, self.ep, run, "decide", key, owner, kind=kind,
                                 decided_by=actor, reply=f"{owner} 负责 {key}，本项由 {actor} 定稿")

    def review(self, run, path, verdict, obj="内容"):
        return stages.review_artifact(self.root, self.ep, run, path, obj, "human", verdict, "核对示例原件")

    def write(self, name, data):
        target = self.folder / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data if isinstance(data, bytes) else project._record_bytes(data))
        return target.relative_to(self.root).as_posix()

    def setup_sheets(self):
        self.write("剧本.fountain", "[[line:L1]]\n@甲\n站房到了。".encode())
        self.write("提示词/语音任务.yaml", {"tasks": [
            {"id":"A", "lines":[{"line":"L1"}], "target":{"mode":"generic"}}]})
        self.write("提示词/创作任务.yaml", {"tasks": [
            {"id":"A", "kind":"image", "brief":"旧站房", "target":{"mode":"generic"}},
            {"id":"B", "kind":"video", "brief":"窗外天亮", "target":{"mode":"generic"},
             "references":[{"role":"first_frame", "task":"A"}]}]})
        run = self.start("04")
        picture = creative.export_sheet(self.root,self.ep,run,"A")
        voice = views.export_sheet(self.root,run,"voice",self.ep,task_id="A")
        return run,picture,voice

    def test_same_identifier_independent_deciders_and_stage_receipt(self):
        run, image, voice = self.setup_sheets()
        a = self.decide(run,"voice","A")
        self.assertEqual(a,self.decide(run,"voice","A"))
        self.decide(run,"image","A",actor="human")
        with self.assertRaisesRegex(ValueError,"定稿人"):
            creative.adopt(self.root,self.ep,run,"A",image["sha256"],"ai")
        creative.adopt(self.root,self.ep,run,"A",image["sha256"],"human")
        with self.assertRaisesRegex(ValueError,"定稿人"):
            stages.adopt_voice(self.root,self.ep,run,"A",voice["sha256"],"human")
        with self.assertRaisesRegex(ValueError,"定稿人"):
            stages.finish_stage(self.root,run,voice["path"],self.ep,"human")
        alias = self.write("重命名.md",(self.root/voice["path"]).read_bytes())
        with self.assertRaisesRegex(ValueError,"工单原件"):
            stages.finish_stage(self.root,run,alias,self.ep,"human")
        stages.adopt_voice(self.root,self.ep,run,"A",voice["sha256"],"ai")
        with self.assertRaisesRegex(ValueError,"定稿人"):
            stages.finish_stage(self.root,run,voice["path"],self.ep,"ai")
        receipt = stages.finish_stage(self.root,run,voice["path"],self.ep,"human")
        self.assertEqual(receipt["decided_by"],"human")
        record = project.open_record(self.root,self.ep)
        self.assertEqual(len(record["voice_adoptions"]),1)
        self.assertEqual(record["voice_adoptions"][0]["decided_by"],"ai")
        self.assertEqual(record["voice_adoptions"][0]["decision_ref"],1)
        archive = record_pack.pack_project(self.root)
        restored = self.root.parent / "搬家"
        record_pack.restore_project(restored, self.root / archive["path"])
        self.assertEqual(project.open_record(restored,self.ep),record)
        record["voice_adoptions"][0]["decision_ref"] = 2
        with self.assertRaisesRegex(ValueError,"定稿人"):
            project._validate_record(record,"测试",self.ep)

    def test_assignment_changes_remain_local_to_kind_episode_and_collaboration(self):
        run, image, _ = self.setup_sheets()
        self.decide(run,"image","A")
        self.decide(run,"image","A",actor="human")
        with self.assertRaisesRegex(ValueError,"定稿人"):
            creative.adopt(self.root,self.ep,run,"A",image["sha256"],"ai")
        self.decide(run,"image","A")
        creative.adopt(self.root,self.ep,run,"A",image["sha256"],"ai")
        project.add_episode(self.root,"EP02")
        self.start("04","EP02")
        self.assertEqual(stages.decider_for(project.open_record(self.root,"EP02")["stage_runs"][0],"image","A"),"human")
        with self.assertRaisesRegex(ValueError,"类型"):
            self.decide(run,"picture","A")
        stages.revise_stage(self.root,run,"human","剩下由人负责",self.ep)
        with self.assertRaisesRegex(ValueError,"协作"):
            self.decide(run,"voice","A")
        renewed = stages.revise_stage(self.root,run,"collaborative","恢复协作",self.ep,"人定稿","AI 起草","human","交原件")
        self.assertEqual(stages.decider_for(renewed,"image","A"),"human")
        old = project.open_record(self.root,self.ep)["creative_adoptions"][0]
        self.assertEqual(old["decision_ref"],3)
        stages.finish_stage(self.root,run,image["path"],self.ep,"human")

    def test_reviews_follow_bytes_across_aliases_interleaved_rounds_and_upstream(self):
        four, image, voice = self.setup_sheets()
        other = self.start("07")
        alias = self.write("其他位置/拷贝.md",(self.root/image["path"]).read_bytes())
        self.review(other,alias,"pending","字形")
        self.review(four,image["path"],"registered","字形")
        with self.assertRaisesRegex(ValueError,"字形"):
            creative.adopt(self.root,self.ep,four,"A",image["sha256"],"human")
        stages.adopt_voice(self.root,self.ep,four,"A",voice["sha256"],"human")
        self.review(four,image["path"],"approve","字形")
        creative.adopt(self.root,self.ep,four,"A",image["sha256"],"human")
        before = creative.export_sheet(self.root,self.ep,four,"B")
        self.review(other,alias,"revise","字形")
        self.review(four,image["path"],"approve","颜色")
        self.assertFalse(creative.export_sheet(self.root,self.ep,four,"B")["ready"])
        self.assertTrue(project.check_project(self.root,self.ep)["pending"])
        self.review(four,image["path"],"approve","字形")
        self.assertEqual(creative.export_sheet(self.root,self.ep,four,"B"),before)
        self.review(other,voice["path"],"revise","旁白")
        five = self.start("05")
        with patch.object(speech,"_speak") as speak:
            with self.assertRaisesRegex(ValueError,"旁白"):
                speech.synthesize(self.root,self.ep,five,"A","L1",voice["sha256"],"模拟")
            speak.assert_not_called()
        self.review(other,voice["path"],"approve","旁白")
        self.assertNotIn("pending",project.check_project(self.root,self.ep))

    def test_assigned_work_requires_owner_hand_in_and_separate_approval(self):
        run = self.start("02")
        key = "D"
        def action(name,actor,**kwargs):
            return work_items.update(self.root,self.ep,run,name,key,actor,**kwargs)
        action("assign","human",description="整理对白")
        self.decide(run,"work",key)
        path = self.write("交回.md",b"example")
        action("finish","human",artifact=path)
        with self.assertRaisesRegex(ValueError,"分项"):
            stages.finish_stage(self.root,run,path,self.ep,"human")
        with self.assertRaisesRegex(ValueError,"分项"):
            action("approve","human",artifact=path)
        action("approve","ai",artifact=path)
        self.review(run,path,"revise")
        with self.assertRaisesRegex(ValueError,"返工"):
            stages.finish_stage(self.root,run,path,self.ep,"human")
        self.review(run,path,"approve")
        stages.finish_stage(self.root,run,path,self.ep,"human")

    def test_shot_review_and_take_selection_follow_separate_stage_delegations(self):
        self.write("分镜.yaml",{"shots":[{"id":"S1","scene":"站台","picture":{"method":"capture","intent":"等车"}}]})
        four,five,six = self.start("04"),self.start("05"),self.start("06")
        self.decide(five,"shot","S1")
        self.decide(six,"picture","S1")
        sheet = views.export_sheet(self.root,four,"shooting",self.ep)
        path = self.write("素材/片段.bin",b"video")
        info = {"duration_ms":1000,"streams":["video"],"streams_ms":{"video":1000}}
        with patch.object(media,"_probe",return_value=info):
            source = media.register(self.root,self.ep,five,"C","v1",path,"capture",shot="S1")
        def review(actor):
            return asset_review.review(self.root,self.ep,five,"R1","C","v1","video",source["sha256"],
                                       "human",actor,"usable","已核")
        with self.assertRaisesRegex(ValueError,"定稿人"):
            review("human")
        self.assertEqual(review("ai")["decision_ref"],1)
        takes.add(self.root,self.ep,five,"human",sheet["path"],"T","S1","镜次二","picture","C","v1",
                  source["sha256"],100,500,"现场意见")
        with self.assertRaisesRegex(ValueError,"定稿人"):
            takes.apply(self.root,self.ep,"T",six,"human")
        self.review(five,path,"pending")
        with self.assertRaisesRegex(ValueError,"待核"):
            takes.apply(self.root,self.ep,"T",six,"ai")
        self.review(five,path,"approve")
        takes.apply(self.root,self.ep,"T",six,"ai")
        for run in (five,six):
            stages.revise_stage(self.root,run,"human","后续由本人",self.ep)
        self.assertEqual(media.check(self.root,self.ep),[])
        self.assertEqual(takes.apply(self.root,self.ep,"T",six,"ai")["status"],"applied")
        with self.assertRaisesRegex(ValueError,"定稿人"):
            media.select(self.root,self.ep,six,"picture","S1","C","v1","ai")

    def test_movie_review_required_outside_delivery_and_again_before_publication(self):
        seven,eight = self.start("07"),self.start("08")
        raw = b"\0\0\0\x18ftypmp42"
        for name in ("临时/改名.mp4","临时/改名.md","交付/未审.mov"):
            path = self.write(name,raw)
            with self.assertRaisesRegex(ValueError,"审查"):
                stages.finish_stage(self.root,seven,path,self.ep,"human")
        movie = self.write("交付/手剪/成片.mp4",raw)
        info = dict(container="mp4",duration_ms=1000,video_codec="h264",width=32,height=32,fps="25",decoded=True)
        with patch.object(delivery,"_technical",return_value=info):
            review = delivery.review(self.root,self.ep,seven,"v1",movie,"human","human","approve",
                                     "模拟画面","模拟静音",silent=True,edit_note="外部成片")
        package = delivery.prepare(self.root,self.ep,eight,review["id"],"YouTube","标题","说明","human")
        self.review(eight,package["path"],"pending","权利")
        with self.assertRaisesRegex(ValueError,"权利"):
            publish.prepare(self.root,self.ep,eight,package["id"],"UC"+"a"*22,"private","模拟许可","human")
        self.review(eight,package["path"],"approve","权利")
        request = publish.prepare(self.root,self.ep,eight,package["id"],"UC"+"a"*22,"private","模拟许可","human")
        self.review(eight,movie,"revise")
        with patch.object(publish.remote,"call") as call, patch.object(publish.remote,"bearer") as auth:
            with self.assertRaisesRegex(ValueError,"返工"):
                publish.send(self.root,self.ep,eight,request["id"])
            call.assert_not_called()
            auth.assert_not_called()
        copied = self.write("旧渠道资料.yaml",(self.root/package["path"]).read_bytes())
        with self.assertRaisesRegex(ValueError,"交付原件"):
            stages.finish_stage(self.root,eight,copied,self.ep,"human")
        with self.assertRaisesRegex(ValueError,"返工"):
            delivery.record_publication(self.root,self.ep,eight,package["id"],"sample","human")
        with self.assertRaisesRegex(ValueError,"返工"):
            stages.finish_stage(self.root,seven,movie,self.ep,"human")
        self.review(eight,movie,"approve")
        stages.finish_stage(self.root,seven,movie,self.ep,"human")
        self.review(eight,movie,"pending")
        self.assertEqual(stages.finish_stage(self.root,seven,movie,self.ep,"human")["status"],"已完成")

    def test_filtered_copy_keeps_return_and_review_on_copy_does_not_approve_original(self):
        run = self.start("03")
        six = self.start("06")
        path = self.write("分镜.yaml", "# 私有注释\nshots: [{id: S1, scene: 站台, picture: {method: capture, intent: 等车}}]\n".encode())
        original = (self.root/path).read_bytes()
        original_sha = hashlib.sha256(original).hexdigest()
        self.review(run,path,"revise","景别")
        archive = record_pack.pack_project(self.root)
        copied = self.root.parent/"接收"
        record_pack.restore_project(copied,self.root/archive["path"])
        self.assertEqual((self.root/path).read_bytes(),original)
        self.assertNotIn("私有注释",(copied/path).read_text())
        copy_sha = media._digest(copied/path)
        self.assertNotEqual(copy_sha, original_sha)
        record = project.open_record(copied,self.ep)
        self.assertEqual(record["stage_runs"][0]["assessments"][0]["artifact"]["sha256"],original_sha)
        self.assertIn("景别",stages.review_issue(record,copy_sha))
        self.assertIn("景别",str(timeline.plan(copied,self.ep,six)["pending"]))
        with self.assertRaisesRegex(ValueError,"景别"):
            stages.finish_stage(copied,run,path,self.ep,"human")
        self.assertEqual(record_pack.pack_project(copied)["sha256"],archive["sha256"])
        stages.review_artifact(copied,self.ep,run,path,"景别","human","registered","只收到副本")
        self.assertIn("景别",stages.review_issue(project.open_record(copied,self.ep),copy_sha))
        stages.review_artifact(copied,self.ep,run,path,"景别","human","approve","已核对副本")
        self.assertNotIn("pending",project.check_project(copied,self.ep))
        self.assertNotIn("景别",str(timeline.plan(copied,self.ep,six)["pending"]))
        self.assertIn("景别",stages.review_issue(project.open_record(copied,self.ep),original_sha))
        repacked = record_pack.pack_project(copied)
        other = self.root.parent/"再次接收"
        record_pack.restore_project(other,copied/repacked["path"])
        stages.finish_stage(other,run,path,self.ep,"human")

    def test_legacy_filtered_and_unproven_yaml_copies_require_review(self):
        run = self.start("03")
        path = self.write("分镜.yaml", b"# private\nshots: [{id: S1, scene: test, picture: {method: capture, intent: test}}]\n")
        self.review(run,path,"pending")
        current = record_pack.pack_project(self.root)
        with zipfile.ZipFile(self.root/current["path"]) as archive:
            files = {name:archive.read(name) for name in archive.namelist()}
        manifest = json.loads(files.pop("交接清单.json"))
        self.assertEqual(manifest["version"],5)
        key = "分集/EP01/制作记录.yaml"
        data = storage.parse_yaml(files[key],key)
        row = data["stage_runs"][0]["assessments"][0]
        del row["sequence"],row["filtered_copies"]
        files[key] = project._record_bytes(data)
        broken = self.root.parent / "筛选声明不一致.zip"
        broken.write_bytes(record_pack._make_zip(files,manifest["project_id"],5,manifest["filtered_sources"]))
        with self.assertRaisesRegex(ValueError,"筛选副本"):
            record_pack.restore_project(self.root.parent / "不一致",broken)
        for label, filters in (("filtered",manifest["filtered_sources"]), ("uncertain",{})):
            old = self.root.parent / (label+".zip")
            old.write_bytes(record_pack._make_zip(files,manifest["project_id"],4,filters))
            restored = self.root.parent / label
            record_pack.restore_project(restored,old)
            inherited = project.open_record(restored,self.ep)["stage_runs"][0]["assessments"][0]
            self.assertEqual(inherited["filtered_copies"][0]["relation"],label)
            with self.assertRaisesRegex(ValueError,"待核"):
                stages.finish_stage(restored,run,path,self.ep,"human")

    def test_returned_edit_cannot_render_or_become_review_basis(self):
        run = self.start("06")
        path = self.write("剪辑.yaml",{"timebase":"ms","placements":[]})
        self.review(run,path,"revise","剪辑时码")
        with patch.object(render.subprocess,"run") as external:
            with self.assertRaisesRegex(ValueError,"剪辑时码"):
                render.roughcut(self.root,self.ep,run)
            with self.assertRaisesRegex(ValueError,"剪辑时码"):
                delivery._edit_basis(self.root,self.ep,{})
            external.assert_not_called()
