"""作品内的只读资料盘点。区分引用、内容相同和原件身份，不推断删除许可。"""
from collections import defaultdict
import csv
import hashlib
import io
import json
import os
from pathlib import PurePosixPath
import posixpath
import re
import stat
from urllib.parse import unquote
import zipfile
import zlib

from . import storage
from .library_files import children, context, digest, folded, measure, opened, unique

_HASH = re.compile('[a-fA-F0-9]{64}')
_SUM = re.compile(r'^([a-fA-F0-9]{64})[ \t]+\*?(.+)$')
_PATH = re.compile(r'[\w./-]+\.[a-zA-Z][a-zA-Z0-9]{0,11}')
_DECIMAL = re.compile(r'[+-]?(?:[0-9]*\.[0-9]+|[0-9]+\.?)(?:[Ee][+-]?\d+)?%?')
_INLINE = re.compile(r'data:[^,\s]{0,160};base64,[a-zA-Z0-9+/=]+', re.I)
_BREAK = re.compile(r'[^\w./%-]+')
_TEXT = {'.json', '.yaml', '.yml', '.csv', '.tsv', '.md', '.txt', '.sha256',
         '.html', '.htm', '.svg', '.py', '.js', '.css', '.fountain', '.cjs', '.mjs',
         '.xml', '.fcpxml', '.toml', '.jsonl', '.ndjson', '.srt', '.vtt'}
_HISTORY = {'assessments', 'previous_revisions', 'history', 'historical', '历史引用', '历史', '旧稿'}
_PATH_KEYS = {'asset', 'path', 'file', 'src', 'source', 'relative', 'relative_path', '文件', '路径'}


def _entries(root, name, by_hash, warnings):
    members, names, total = [], set(), 0
    try:
        with opened(root, name) as (stream, _), zipfile.ZipFile(stream) as archive:
            for item in archive.infolist():
                key = folded(item.filename)
                if (item.orig_filename != item.filename or key in names or
                        item.filename.startswith('/') or '\\' in key or ':' in key or
                        '..' in key.split('/') or stat.S_ISLNK(item.external_attr >> 16)):
                    raise ValueError('路径、链接或同名成员异常')
                names.add(key)
                if item.is_dir():
                    continue
                total += item.file_size
                if len(names) > 100000 or total > 32*1024**3 or item.flag_bits & 1:
                    raise ValueError('加密、成员过多或超出本次读取上限')
                with archive.open(item) as member:
                    h = hashlib.file_digest(member, 'sha256').hexdigest()
                members.append(dict(member=item.filename, size=item.file_size, sha256=h,
                                    matches=[p for p in by_hash.get(h, ()) if p != name]))
    except (OSError, ValueError, RuntimeError, zipfile.BadZipFile, EOFError, zlib.error, NotImplementedError) as exc:
        warnings.append(dict(path=name, reason=f'压缩包未核完，须保留原件（{type(exc).__name__}）'))
        return dict(path=name, complete=False, members=members, unmatched=None)
    return dict(path=name, complete=True, members=members,
                unmatched=[m['member'] for m in members if not m['matches']])


def _facts(source, raw, warnings):
    """产出路径或纯摘要线索。引用只和已枚举的名字连接，从不按引用打开文件。"""
    suffix = PurePosixPath(source).suffix.lower()
    text = raw.decode('utf-8-sig')
    parts = PurePosixPath(source).parts
    board = len(parts)==3 and parts[0]=='分集' and parts[2]=='分镜.yaml'
    series = source=='系列设定/系列设定.yaml'

    if suffix in {'.svg','.html','.htm','.js','.mjs','.cjs','.css'} and 'base64' in text.lower():
        text, count = _INLINE.subn(' ', text)
        if count:
            warnings.append(dict(path=source, reason='内联数据未作为路径解析', inline=count))

    def tokens(value):
        for word in _BREAK.split(value):
            if '.' in word and len(word) <= 1024 and _PATH.fullmatch(unquote(word)):
                yield word, None, 'mention', ''

    def visit(obj, kind='reference', scope='', depth=0):
        if depth > 64:
            raise ValueError('嵌套太深')
        if isinstance(obj, list):
            for v in obj:
                yield from visit(v, kind, scope, depth+1)
        elif isinstance(obj, dict):
            sid = str(obj.get('id', scope))
            h = obj.get('sha256', obj.get('version'))
            # 上版相对输入以其所在目录为基点，不能退回本版同名文件。
            base = obj.get('source')
            inputs = obj.get('inputs')
            previous = (isinstance(base, str) and base and isinstance(inputs, dict) and inputs and
                        all(isinstance(v, str) and _HASH.fullmatch(v) for v in inputs.values()))
            if previous:
                prefix = base if base.startswith(('.', '分集/', '共享素材/', '系列设定/', '/')) else '../'+base
                for name, expected in inputs.items():
                    yield posixpath.join(prefix, str(name)), expected.lower(), 'dependency', sid
            h = h.lower() if isinstance(h, str) and _HASH.fullmatch(h) else None
            for k, v in obj.items():
                key = str(k)
                if previous and key in ('source','inputs'):
                    continue
                subkind = kind
                if key in _HISTORY and kind not in ('board','snapshot'):
                    subkind = 'history'
                elif key == 'references' and kind == 'reference' and board:
                    subkind = 'board'
                elif key == 'assets' and parts[-1]=='素材索引.yaml' and kind=='reference':
                    subkind = 'original'
                if len(key)<1024 and _PATH.fullmatch(key) and isinstance(v, str) and _HASH.fullmatch(v):
                    yield key, v.lower(), 'manifest', sid
                elif isinstance(v, str) and _HASH.fullmatch(v):
                    if key.lower().endswith('sha256') and not (key == 'sha256' and
                            any(isinstance(obj.get(field), str) and '.' in obj[field] for field in _PATH_KEYS)):
                        yield None, v.lower(), 'hash', key
                elif isinstance(v, str) and (key in _PATH_KEYS or key.endswith(('_path','_file'))):
                    if not _DECIMAL.fullmatch(v) and ('/' in v or '.' in v):
                        yield v, h, subkind, sid
                else:
                    yield from visit(v, subkind, sid, depth+1)
        elif isinstance(obj, str):
            if _DECIMAL.fullmatch(obj.strip()):
                return
            if len(obj)<1024 and _PATH.fullmatch(obj) or ('/' in obj and '\n' not in obj and len(obj) < 1024 and
                                       re.search(r'\.[a-zA-Z0-9]{1,12}$', obj)):
                yield obj, None, kind, scope
            else:
                yield from tokens(obj)

    if suffix == '.json':
        yield from visit(json.loads(text, object_pairs_hook=unique))
    elif suffix in ('.yaml', '.yml'):
        # 只把在册入口当作现行表。旁存的分镜和设定另列留底线索，不解除现行入口的保护。
        node = storage.parse_yaml(raw, source)
        name = PurePosixPath(source).name
        snapshot = (('分镜' in name and not board) or ('系列设定' in name and not series))
        yield from visit(node, 'snapshot' if snapshot else 'reference')
    elif suffix in ('.csv', '.tsv'):
        reader = csv.reader(io.StringIO(text), delimiter=',' if suffix == '.csv' else '\t')
        first = next(reader, [])
        header = [key.strip() for key in first]
        inventory = '复盘' in parts[:-1] and {'作品根下路径','SHA-256','同内容组'} <= set(header)
        # 包内成员属于 ZIP 的命名空间，不能当作工作区中的独立文件。
        internal = {i for i, title in enumerate(header) if title in {'包内路径','成员路径','ZIP成员路径','ZIP 包内路径'}}
        if not inventory and not internal:
            yield from visit(first)
        for row in reader:
            if inventory:
                values = dict(zip(header, row))
                name, expected = values.get('作品根下路径',''), values.get('SHA-256','')
                if name:
                    yield name, expected.lower() if _HASH.fullmatch(expected) else None, 'snapshot', ''
            else:
                yield from visit([v for i,v in enumerate(row) if i not in internal])
    else:
        for line in text.splitlines():
            m = _SUM.match(line.strip())
            if m:
                yield m[2], m[1].lower(), 'manifest', ''
            else:
                yield from tokens(line)


def _lookup(name, source, episode, index):
    # 作品路径可能含字面的 %20，也可能来自 URL。两种写法均命中时不能擅自取舍。
    plain = name.strip()
    paths, state = _resolve(plain, source, episode, index)
    decoded = unquote(plain)
    if decoded == plain:
        return paths, state
    other, fallback = _resolve(decoded, source, episode, index)
    hits = list(dict.fromkeys(p for p in paths + other if folded(p) in index))
    if hits:
        return hits, 'matched' if len(hits) == 1 else 'ambiguous'
    return other, fallback


def _resolve(name, source, episode, index):
    value = name.replace('\\','/')
    if not value or value.startswith(('/', '~')) or ':' in value:
        return [], 'external'
    base = posixpath.dirname(source)
    if value.startswith(('系列设定/', '共享素材/', '分集/')):
        bases = ['']
    elif value.startswith(('./', '../')):
        bases = [base]
    else:
        bases = [base, '分集/'+episode, '']
    possibilities = list(dict.fromkeys(posixpath.normpath(posixpath.join(b, value)) for b in bases))
    if possibilities[0].split('/')[0] == '..':
        return [], 'outside'
    hits = list(dict.fromkeys(index[folded(p)] for p in possibilities if folded(p) in index))
    if hits:
        return hits, 'matched' if len(hits) == 1 else 'ambiguous'
    return [possibilities[0]], 'missing'


def _names(root, slot, warnings):
    roots = [f'分集/{slot}', '系列设定', '共享素材']
    names = ['项目.yaml', '立项稿.yaml']
    for name in roots:
        path = root/name
        if not os.path.lexists(path):
            continue
        if path.resolve() != path or not path.is_dir():
            warnings.append(dict(path=name, reason='非实际目录，跳过'))
            continue
        names.extend(p for p, folder in children(root, path, slot, strict=False, warnings=warnings) if not folder)
    return sorted(names)


def unchanged(root, slot, stamps):
    """长时间读取之后、隔离之前，再核文件的增删、替换和改动。"""
    warnings = []
    names = _names(root, slot, warnings)
    return not warnings and names == sorted(stamps) and all(
        storage.file_stamp((root/name).lstat()) == stamps[name] for name in names)


def scan(root, slot, *, inventory=None):
    work, location = context(root, slot)
    files, stamps, warnings, facts = {}, {}, [], set()
    by_hash = defaultdict(list)
    for name in _names(root, slot, warnings):
        if not os.path.lexists(root/name):
            warnings.append(dict(path=name, reason='文件缺失'))
            continue
        suffix = PurePosixPath(name).suffix.lower()
        try:
            textual = suffix in _TEXT or name.endswith('SHA256SUMS')
            item, stamp, raw = measure(root, name, collect=16*1024*1024 if textual else 0)
            stamps[name] = stamp
            by_hash[item['sha256']].append(name)
            files[name] = dict(**item, roles=[])
            if textual:
                if raw is None:
                    warnings.append(dict(path=name, reason='文本超过 16 MiB，未作通用解析',
                                         large_html=suffix in ('.html','.htm')))
                else:
                    for value, sha, kind, note in _facts(name, raw, warnings):
                        facts.add((name, value, sha, kind, note))
        except (ValueError, TypeError, OSError, RecursionError, csv.Error, RuntimeError):
            warnings.append(dict(path=name, reason='无法完整读取或解析，须另核'))
    index = {folded(n): n for n in files}
    if len(files) != len(index):
        warnings.append(dict(path=f'分集/{slot}', reason='存在仅大小写或规范化形式不同的路径'))
    references, missing = [], []
    for source, value, sha, kind, note in sorted(facts, key=repr):
        if value is None:
            targets = by_hash.get(sha, [])
            status = 'content_only' if targets else 'unmatched_hash'
        else:
            targets, status = _lookup(value, source, slot, index)
        for path in targets or [None]:
            if path == source:
                continue
            if kind == 'mention' and (not path or path not in files):
                continue
            state = status
            if sha and path in files and files[path]['sha256'] != sha:
                state = 'changed'
            cross = bool(path and posixpath.dirname(path) != posixpath.dirname(source))
            row = dict(source=source, path=path, kind=kind, status=state, sha256=sha,
                       context=note, cross_directory=cross)
            references.append(row)
            if state not in ('matched', 'content_only'):
                missing.append(row)
            if path in files:
                roles = files[path]['roles']
                for tag in ([kind, 'cross_directory'] if cross else [kind]):
                    if tag not in roles:
                        roles.append(tag)
    archives = []
    for name, item in files.items():
        if name.lower().endswith('.zip'):
            archives.append(_entries(root, name, by_hash, warnings))
            item['roles'].append('archive')
        if not item['roles']:
            item['roles'].append('unknown')
    groups = [dict(sha256=h, size=files[paths[0]]['size'], paths=paths,
                   duplicate_bytes=(len(paths)-1)*files[paths[0]]['size'])
              for h, paths in by_hash.items() if len(paths) > 1]
    if inventory is not None:
        inventory.update(stamps)
    return dict(scope=work, files=files, file_count=len(files), bytes=sum(i['size'] for i in files.values()),
                duplicate_bytes=sum(i['duplicate_bytes'] for i in groups), duplicates=groups, archives=archives,
                references=references, unresolved=missing, warnings=warnings,
                notice='仅核本集、系列设定、共享素材和项目入口。未匹配不等于丢失或可删。未搜索外部位置。'), \
        digest([work, location, stamps, files, references, warnings])
