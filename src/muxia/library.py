"""本机资料库。所有写操作先核实预览，不接入审批或外部服务。"""
from pathlib import Path

from .library_files import physical
from .library_inspect import scan


def add_commands(top, leaf):
    group = top.add_parser('library', help='盘点原件、保存版本、整理角色与隔离可重建缓存')
    sub = group.add_subparsers(dest='action', required=True)
    for action, help_text in (
        ('inspect', '只读盘点本集、系列设定及共享素材'),
        ('save', '将指定目录保存到作品外的增量库'),
        ('restore', '从版本库或整理副本还原相对路径'),
        ('export', '将已保存的版本展开为带清单的独立目录'),
        ('organize', '在新目录分开现用角色图片与历史原件'),
        ('peaks', '从本集 WAV 原件生成可复核的波形索引'),
        ('quarantine', '只隔离已重建核准的波形索引'),
        ('recover', '将波形索引从隔离副本放回空缺的原路径'),
    ):
        if action in ('restore', 'export'):
            p = sub.add_parser(action, help=help_text)
            p.add_argument('--json', action='store_true')
            p.add_argument('--expect', help='核对另存的清单摘要')
        else:
            p = leaf(sub, action, help_text, episodes='required')
        if action != 'inspect':
            p.add_argument('--apply', metavar='摘要', help='使用刚才返回的 preview_sha256 确认，省略只预览')
        if action in ('save', 'restore', 'export'):
            p.add_argument('--store', type=Path, required=action!='restore', help='独立资料库')
            p.add_argument('--version', required=action!='restore', help='不可复用的版号')
        if action in ('restore', 'recover'):
            p.add_argument('--bundle', type=Path, required=action=='recover', help='完整独立副本目录')
        if action in ('restore','export','organize','quarantine'):
            p.add_argument('--out', type=Path, required=True, help='作品外尚不存在的目录')
        if action in ('save','peaks','quarantine'):
            p.add_argument('--source', required=True, help='本次选中的作品内相对路径')
        if action == 'save':
            p.add_argument('--include', action='append', default=[], help='另带依赖文件或目录，按作品根填写，可重复')
        if action == 'organize':
            p.add_argument('--current', action='append', required=True, help='保留在现用目录的图片或整版目录，按作品相对路径，可重复')
            p.add_argument('--archive', action='append', required=True, help='仅在副本归档的同级旧图或整版目录，可重复')


def dispatch(args):
    import wave
    from . import special_evidence
    try:
        return _dispatch(args)
    except (special_evidence._Unstable, RecursionError, RuntimeError, EOFError, wave.Error) as exc:
        raise ValueError('资料不完整、读取不稳定或路径有冲突') from exc


def _dispatch(args):
    from . import library_versions, library_cache
    if args.action in ('restore', 'export'):
        return library_versions.expand(args)
    root = physical(args.project)
    if args.action == 'inspect':
        report, _ = scan(root, args.episode)
        report['cache'] = library_cache.candidates(root, args.episode, report)
        return report
    if args.action == 'save':
        return library_versions.save(root, args)
    if args.action == 'organize':
        return library_versions.organize(root, args)
    return library_cache.process(root, args)


def show(data):
    if 'archives' in data:
        print(f"已盘点 {data['file_count']} 个文件，共 {data['bytes']} 字节。"
              f"重复逻辑量 {data['duplicate_bytes']} 字节，未估算释放空间。")
        print(f"引用待核 {len(data['unresolved'])} 项，读取警告 {len(data['warnings'])} 项。")
        for entry in data['archives']:
            result = f"包外未匹配 {len(entry['unmatched'])} 项" if entry['complete'] else '未核完'
            print(f"{entry['path']} · {result}")
        print(data['notice'])
        print('用 --json 查看逐项路径、重复组、缓存证据及引用来源。')
        return
    print('已完成' if data['applied'] else '只读预览，尚未执行')
    for key, label in [('source','来源'),('version','版本'),('file_count','文件数'),
                       ('added_bytes','新增原件字节'),('output','位置'),('manifest_sha256','清单 SHA-256'),
                       ('notice','说明')]:
        if key in data:
            print(label, data[key])
    for key,label in [('current','现用'),('archive','历史归档'),('include','另带')]:
        for name in data.get(key,[]):
            print(label, name)
    if data.get('warnings'):
        print('有',len(data['warnings']),'个未完整分析的条目，先用 --json 查看 warnings。')
    if not data['applied']:
        print('核实对象及范围后，在同一命令追加 --apply', data['preview_sha256'])
