"""读取 v1 明确的创作资料，将可确定字段与尚待核对的历史文字分别交接。"""
from datetime import date
from decimal import Decimal, InvalidOperation
import hashlib
from pathlib import PurePosixPath, PureWindowsPath
import re

from . import storage
from .legacy_defaults import DEFAULTS


ARCHIVE = '旧版制作资料.yaml'
LIVE_PROJECT = {
    '00_项目说明/项目说明.md':'project','01_全局设定/01_剧集总览/剧集总览.md':'overview',
    '01_全局设定/04_故事大纲/全剧大纲.md':'outline','01_全局设定/04_故事大纲/人物关系.md':'relations',
    '01_全局设定/04_故事大纲/各集梗概.md':'summaries','01_全局设定/04_故事大纲/世界观.md':'world',
    '01_全局设定/世界观.md':'world','01_全局设定/项目成本汇总.md':'cost','01_全局设定/片头片尾管理.md':'titles',
    '04_素材库/04_道具清单/道具清单.md':'props',
}
LIVE_EP = {
    '本集概要.md':'synopsis','拍摄计划.md':'plan','素材/实拍/素材归档说明.md':'log','场记.md':'log',
    '拍摄记录.md':'log','现场笔记.md':'log','音频/现场录音/录音记录.md':'recording',
    '音频/配音/配音记录.md':'voice','音频/旁白/旁白脚本.md':'narration','剪辑/剪辑笔记.md':'edit',
    '_审查/审查记录.md':'review','成片/成片记录.md':'delivery','成片/复盘总结.md':'retro','分集制作检查清单.md':'checklist',
}
AI_PROJECT = {
    '01_内容/剧集总览/剧集总览.yaml':'overview','01_内容/确认记录.yaml':'confirmation',
    '04_素材库/AI资产/AI资产索引.yaml':'assets','04_素材库/参考图/参考图索引.yaml':'assets',
    '04_素材库/音乐/音乐索引.yaml':'assets','04_素材库/音效/音效索引.yaml':'assets',
}
AI_EP = {'状态.yaml':'state','分镜.yaml':'story','任务.yaml':'tasks','时间轴.yaml':'edit',
         '成片/成片记录.yaml':'delivery','复盘.yaml':'retro'}
_CARDS = {'live':{'01_全局设定/02_角色设定':'character','01_全局设定/03_场地设定':'location'},
          'ai':{'01_内容/角色':'character','01_内容/场景':'location'}}
_REASON = {
    'review':'旧审查仅作历史证据，需核对当前实际素材、版次与审查者。',
    'delivery':'原成片或发布记录需与实际交付文件和版本核对。',
    'log':'场记及拍摄镜次需与放回的原片、镜号和可用区间核对。',
    'recording':'录音时间、同步备注或偏移需与同一版实际音视频核对。',
    'voice':'试录、选用和台词须与实际录音版本核对。',
    'edit':'旧时间线落点、源入出和素材版本须分别核对，未自动写入可执行剪辑。',
    'state':'旧状态和 Gate 陈述保留供追溯，未替代当前阶段的授权或签核。',
    'assets':'旧素材及许可、用途以历史登记供核对，须放回实际文件后再登记。',
    'confirmation':'旧确认记录保留供核对，未替代本轮分工或外部操作授权。',
}
_TOPS = {
 'character':('role','appearance','reference_images','source_episode','consistency','voice','changes','relationships','goal'),
 'location':('scene','visual','atmosphere_images','generation','used_by','constraints'),
 'overview':('project','episodes','milestones','world','worldbuilding','outline','relationships','props','cost','plan'),
 'confirmation':('需求引导','剧本确认','分镜确认','成片确认','创作引导','设定确认'),
 'state':('episode','shots','batches','gates','cost','blockers'),
 'story':('shots','scenes'),'tasks':('batches','budget'),
 'edit':('episode','total_duration_s','platform_min_video_duration_s','platform_max_video_duration_s',
         'adjustment_strategy','audio_sample_rate','shots','tracks','audio_tracks','subtitles'),
 'delivery':('episode','latest_version','versions','publish_plan','post_data'),
 'retro':('episode','time_spent','cost','problems','improvements','lessons','feedback','reuse','reusable','metrics','material_reuse',
         'cost_breakdown','content_performance','next_episode','effective_prompts','generation_stats','quality_stats'),
 'review':('episode','gate','scope','review_scope','date','asset','asset_key','verdict','review_type','reviewer',
           'review_note','review_time','review_completed','items','records','issues','asset_fingerprint','version'),
 'assets':('assets','images','references','tracks','music','sfx','sounds','items','categories','entries','sound_effects','channels'),
}
_PRIVATE_FIELD = re.compile(r'联系人|地址|住址|电话|联系方式|邮箱|身份证|密钥|凭据|登录|账号|账户|存放位置|备份路径|工程文件路径|出借人|private|personal|credential|password|secret|token|api[_ -]?key|account|local_path|contact|address|phone|e-?mail', re.I)
_PRIVATE_TEXT = re.compile(r'(?:^|[\s：:=(（`])(?:/(?=\S)|[A-Za-z]:[\\/]|~[\\/])|(?:^|[\\/\s：:=])(?:private|personal|local|私密|私人资料|\.\.)[\\/]|[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}|(?<!\d)1[3-9]\d{9}(?!\d)|(?:https?://\S*[?@#])|://(?:localhost|127\.|192\.168\.)|Bearer\s+|(?:sk[-_]|ghp_|github_pat_)[\w-]{12,}|(?:password|token|api[_-]?key|密钥|凭据)\s*[:=：]', re.I)
_PRIVATE_BOUND = re.compile(r'(?:私人|本机|绝对路径|联系人|具体地址|密码|密钥)\s*[:：=]',re.I)
_TEMPLATE = re.compile(r'^(?:（(?:如|填|记录|可|目标|用|描述|日期|平台)|\((?:如|填)|[—-]+$)|(?:第XX集|\{集号\}|YYYY-MM-DD)')
_ID = re.compile(r'^[\w .：（）()-]{1,100}$')
_FIELD = re.compile(r'^\s*(?:[-*]\s*)?\*\*([^*\n]+)\*\*\s*[：:]\s*(.*)$')
_EP = re.compile(r'(?:第(\d{1,4})集|EP(\d{1,4}))')


def _public(text):
    return (isinstance(text,str) and not _PRIVATE_TEXT.search(text) and not _PRIVATE_BOUND.search(text)
            and not any(ord(c)<32 and c not in '\t\r\n' for c in text))


def _value(x):
    text = str(x).strip() if x is not None else ''
    return text if text and _public(text) and not _TEMPLATE.search(text) else ''


def _stock(category, value):
    sig = hashlib.blake2s(value.strip().encode(),digest_size=8).hexdigest()
    return sig in DEFAULTS.get(category,())


def _card_name(name, suffix):
    path = PurePosixPath(name)
    return (path.suffix.lower() == suffix and bool(_ID.fullmatch(path.stem))
            and path.stem.casefold() not in ('readme','private','personal','local') and _public(name))


def _category(source, kind, episode):
    path = PurePosixPath(source)
    if (not _public(source) or PureWindowsPath(source).anchor or path.as_posix()!=source
            or any(p.startswith('.') or ':' in p or p.casefold() in ('local','private','personal','私密') for p in path.parts)):
        return None
    if episode is None:
        fixed = LIVE_PROJECT if kind == 'live' else AI_PROJECT
        if source in fixed:
            return fixed[source]
        directory = path.parent.as_posix()
        if directory in _CARDS[kind] and _card_name(path.name,'.md' if kind=='live' else '.yaml'):
            return _CARDS[kind][directory]
        return None
    for old in [p for p in path.parts if _EP.fullmatch(p)]:
        m=_EP.fullmatch(old)
        if f'EP{int(m[1] or m[2]):02d}'!=episode:
            return None
    if len(path.parts)>=3:
        prefix,old=path.parts[:2]
        if prefix==('03_分集' if kind=='live' else '02_执行') and _EP.fullmatch(old):
            return (LIVE_EP if kind=='live' else AI_EP).get('/'.join(path.parts[2:]))
    if kind=='ai' and path.parent.as_posix()=='05_审查/记录':
        m=re.fullmatch(r'(第\d{1,4}集|EP\d{1,4})_(?:gate|G[0-6](?:_[\w.-]+)?)\.ya?ml',path.name)
        if m:
            number=_EP.fullmatch(m[1])
            if f'EP{int(number[1] or number[2]):02d}'==episode:
                return 'review'
    return None


def validate_archive(data, episode=None):
    storage.validate_data(data,'legacy-materials.json','旧版制作资料.yaml')
    if data['scope']!=(episode or '项目'):
        raise ValueError('旧版制作资料的范围不符')
    sources=set()
    for doc in data['documents']:
        source=doc['source']
        if source in sources or _category(source,data['format'],episode)!=doc['category']:
            raise ValueError('旧版资料来源或分类与本集、模板允许范围不符')
        sources.add(source)
        for item in doc['items']:
            fields=item.get('fields',{})
            if (any(_PRIVATE_FIELD.search(k) for k in fields)
                    or any(not _public(t) for t in [item['locator'],item['section'],item['original'],
                                                     *fields.keys(),*fields.values(),item.get('reason',''),item.get('target','')])):
                raise ValueError('旧版制作资料含本机绑定、私密字段或不可携带的原文')
            if 'timing' in item and item['timing']!=_timing(fields):
                raise ValueError('旧版时间换算与保留的原始字段不同')
            if 'target' in item and not re.fullmatch(r'(?:立项稿\.yaml#(?:premise|audience|constraints|target_duration_s)|'
                    r'系列设定/系列设定\.yaml#(?:characters|world)\.[A-Za-z0-9_]+(?:\.[a-z_]+)?)',item['target']):
                raise ValueError('旧资料映射到未知的现行字段')
    return data


def _entry(category, locator, section, original, fields=None):
    pending=_REASON.get(category)
    item={'locator':locator,'section':section,'original':original,'status':'pending' if pending else 'reference'}
    if fields:
        item['fields']=fields
        if category in ('edit','log','recording','voice'):
            timing=_timing(fields)
            if timing:item['timing']=timing
    if pending:
        item['reason']=pending
    return item


def _milliseconds(value, unit=''):
    """不猜测帧率、无单位数字或录音钟表时刻。"""
    s=str(value).strip().lower()
    if re.fullmatch(r'\d+:\d{2}(?::\d{2})?(?:\.\d{1,3})?',s):
        parts=s.split(':')
        if any(Decimal(x)>=60 for x in parts[1:]):return None
        seconds=Decimal(0)
        for part in parts:seconds=seconds*60+Decimal(part)
        return int(seconds*1000)
    value=re.fullmatch(r'([+-]?\d+(?:\.\d+)?)[ ]*(ms|毫秒|s|秒)?',s)
    if not value or not (value[2] or unit):return None
    try:
        result=Decimal(value[1])*(1 if (value[2] or unit) in ('ms','毫秒') else 1000)
    except InvalidOperation:
        return None
    return int(result) if result==result.to_integral_value() else None


def _timing(fields):
    result={}
    labels={'源入点':'source_in_ms','源出点':'source_out_ms','source_in_ms':'source_in_ms',
            'source_out_ms':'source_out_ms','source_in_s':'source_in_ms','source_out_s':'source_out_ms',
            'source_in':'source_in_ms','source_out':'source_out_ms','成片入点':'timeline_ms',
            '成片出点':'timeline_out_ms','start_time_s':'timeline_ms','end_time_s':'timeline_out_ms',
            'timeline_ms':'timeline_ms','同步偏移':'sync_offset_ms','sync_offset_ms':'sync_offset_ms'}
    for label,value in fields.items():
        title=re.split(r'[(（]',label)[0]
        if title in labels:
            unit='ms' if title.endswith('_ms') or '毫秒' in label or '(ms)' in label else 's' if title.endswith('_s') or '(秒)' in label or '（秒）' in label else ''
            number=_milliseconds(value,unit)
            if number is not None and (number>=0 or labels[title]=='sync_offset_ms'):result[labels[title]]=number
        elif title in ('时间段','成片时间段','源区间','可用源区间'):
            bounds=re.split(r'\s*(?:–|—|~|～|至|-)\s*',value)
            if len(bounds)!=2:continue
            start,end=(_milliseconds(x) for x in bounds)
            if start is not None and end is not None and 0<=start<end:
                names=('source_in_ms','source_out_ms') if '源' in title else ('timeline_ms','timeline_out_ms')
                result.update(dict(zip(names,(start,end))))
    return result


def _markdown(raw,category):
    out=[]
    headings={}
    header=None
    private_depth=None
    private_field=False
    body=raw.decode('utf-8-sig')
    body=re.sub(r'<!--.*?(?:-->|\Z)',lambda m:'\n'*m[0].count('\n'),body,flags=re.S)
    lines=body.splitlines()
    for number,line in enumerate(lines,1):
        text=line.strip()
        if not text:
            header=None
            continue
        m=re.match(r'^(#{1,6})\s+(.+)$',text)
        field=_FIELD.match(line)
        if m or field or text.startswith('|'):
            private_field=bool(field and _PRIVATE_FIELD.search(field[1]))
        if private_field:
            continue
        if m:
            level=len(m[1])
            if private_depth is not None and level <= private_depth:
                private_depth=None
            if _PRIVATE_FIELD.search(m[2]) or not _public(m[2]):
                private_depth=level
            headings={n:h for n,h in headings.items() if n<level}
            if private_depth is None:
                headings[level]=m[2]
        if private_depth is not None:
            continue
        loc=f'行 {number}'
        section=' › '.join(headings.values())
        if text.startswith('|'):
            cells=[c.strip() for c in text.strip('|').split('|')]
            if all(re.fullmatch('[-: ]*',c) for c in cells):
                continue
            next_line=lines[number].strip() if number<len(lines) else ''
            if header is None or (next_line.startswith('|') and re.fullmatch(r'[|:\- ]+',next_line)):
                header=cells
                continue
            if _stock(category,line) or len(cells)!=len(header):
                continue
            fields={k:v for k,v in zip(header,cells) if k and not _PRIVATE_FIELD.search(k)
                    and _public(k) and _value(v)}
            if fields:
                original=line if len(fields)==len(cells) and _public(line) else ' | '.join(f'{k}：{v}' for k,v in fields.items())
                out.append(_entry(category,loc,section,original,fields))
            continue
        header=None
        if _stock(category,line) or not _public(line) or not _value(text):
            continue
        if m:
            if len(m[1])==1:
                name=re.match(r'(?:角色名称|场地名称)[：:]\s*(.+)$',m[2])
                if name and _value(name[1]):
                    out.append(_entry(category,loc,section,line,{'名称': name[1].strip()}))
            # A renamed section can itself carry a substantive episode title or note identifier.
            elif _value(m[2]):
                out.append(_entry(category,loc,section,line))
            continue
        if field:
            if not _PRIVATE_FIELD.search(field[1]) and _value(field[2]):
                out.append(_entry(category,loc,section,line,{field[1]:field[2]}))
        elif not re.fullmatch(r'[-*=`\s]+',text):
            out.append(_entry(category,loc,section,line))
    return out


def _yaml_items(data,category, *, scope=None):
    """Keep the author's scalar wording together with its collection position and explicit row identity."""
    allowed = set(_TOPS.get(category,()))
    out=[]
    def walk(node,path,template_path,context):
        if isinstance(node,dict):
            identity = {k:str(node[k]) for k in ('id','rec','shot','scene','version','gate','episode','role','asset','file',
                         'asset_key','review_scope','sha256','source_in_ms','source_out_ms','start_time_s','end_time_s',
                         'video_source','video_original','voice_over_file','dialogue_file','source_in_s','source_out_s','sync_offset_ms')
                        if k in node and isinstance(node[k],(str,int,float)) and _value(node[k])}
            ctx={**context,**identity}
            for k,v in node.items():
                key=str(k)
                if not _public(key) or _PRIVATE_FIELD.search(key) or key.startswith('_') or key in ('params','headers','credentials'):
                    continue
                walk(v,f'{path}.{key}' if path else key,f'{template_path}.{key}' if template_path else key,ctx)
        elif isinstance(node,list):
            for i,child in enumerate(node):
                walk(child,f'{path}[{i}]',template_path+'[]',context)
        elif isinstance(node,(str,int,float,bool,date)):
            value=_value(node)
            if not value or _stock('ai-'+category,template_path+'='+str(node)):
                return
            part=template_path.split('.')[-1].removesuffix('[]')
            out.append(_entry(category,path,template_path.split('.')[0],value,{**context,part:value}))
    if not isinstance(data,dict):
        raise ValueError('旧版制作资料应为 YAML 映射')
    for key,val in data.items():
        if key in allowed:
            walk(val,key,key,{})
    return out


def _raw_document(read,path,kind,category,scope):
    raw = read(path)
    if raw is None:
        return None
    if path.endswith('.md'):
        items=_markdown(raw,category)
    else:
        info=storage.parse_yaml(raw,path)
        identity=info.get('episode') if isinstance(info,dict) else None
        if isinstance(identity,dict):
            identity=identity.get('id')
        number=_EP.fullmatch(identity) if isinstance(identity,str) else None
        if scope and number and f'EP{int(number[1] or number[2]):02d}'!=scope:
            items=[{'locator':'episode','section':'所属集','original':identity,'status':'pending',
                    'reason':'旧文件内部集号与所属目录不符，原内容留在旧项目，需先确认归属。'}]
        else:
            items=_yaml_items(info,category)
    if not items:
        return None
    return {'category':category,'source':path,'source_sha256':hashlib.sha256(raw).hexdigest(),'items':items}


def _paths(root,fmt,scope,base):
    from .legacy import _safe
    if scope is None:
        paths=dict(LIVE_PROJECT if fmt=='live' else AI_PROJECT)
        for directory,category in _CARDS[fmt].items():
            folder=_safe(root,directory)
            if folder.is_dir():
                for file in sorted(folder.iterdir()):
                    if _card_name(file.name,'.md' if fmt=='live' else '.yaml'):
                        paths[f'{directory}/{file.name}']=category
        return paths
    paths={base+'/'+name:cat for name,cat in (LIVE_EP if fmt=='live' else AI_EP).items()}
    if fmt=='ai':
        folder=_safe(root,'05_审查/记录')
        if folder.is_dir():
            for file in sorted(folder.iterdir()):
                source=file.relative_to(root).as_posix()
                if _category(source,fmt,scope)=='review':
                    paths[source]='review'
    return paths


def _identifier(prefix,source):
    # A spelling edit to the character or scene does not invalidate existing project references.
    return prefix+'_'+hashlib.sha256(source.encode()).hexdigest()[:12]


def _mapped(item,target):
    item.update(status='mapped', target=target)
    item.pop('reason',None)


def _series_projection(docs):
    series={'characters':{},'world':{},'facts':{}}
    basis={}
    for doc in docs:
        category=doc['category']
        if category=='overview':
            world=[it for it in doc['items'] if re.match(r'^(?:project\.)?(?:world|worldbuilding)(?:[.\[]|$)',it['locator'])]
            if world:
                ident=_identifier('WORLD',doc['source'])
                series['world'][ident]={'name':'世界观','description':'\n'.join(it['original'] for it in world)}
                for it in world:_mapped(it,'系列设定/系列设定.yaml#world.'+ident)
                basis[doc['source']]=doc['source_sha256']
        if category not in ('character','location','world','props','relations'):
            continue
        items=doc['items']
        if category in ('character','location'):
            name=next((it for it in items if '名称' in it.get('fields',{}) or
                       it['locator'] in ('role.name','scene.name')),None)
            if name is None:
                for it in items:
                    it.update(status='pending',reason='旧卡没有明确的角色或场地名称，保留原文待认领。')
                continue
            title=name.get('fields',{}).get('名称') or name['original']
            ident=_identifier('CHAR' if category=='character' else 'LOC',doc['source'])
            group='characters' if category=='character' else 'world'
            record={'name':title}
            base=f'系列设定/系列设定.yaml#{group}.{ident}'
            _mapped(name,base+'.name')
            traits,appearance,relations,continuity,descriptions,constraints=[],[],[],[],[],[]
            for it in items:
                fields=it.get('fields',{})
                loc=it['locator']
                def accept(value,bucket,target):
                    if value and value not in bucket: bucket.append(value)
                    _mapped(it,base+'.'+target)
                if category=='character':
                    if '核心目标' in fields or loc in ('goal','role.goal'):
                        record['goal']=fields.get('核心目标') or it['original'];_mapped(it,base+'.goal')
                    elif '性格关键词' in fields or loc.startswith('role.personality['):
                        accept(fields.get('性格关键词') or it['original'],traits,'traits')
                    elif any(k in fields for k in ('体型','发型/发色','常见穿着','显著特征')) or loc=='appearance.zh':
                        accept(it['original'] if loc=='appearance.zh' else '，'.join(f'{k}：{v}' for k,v in fields.items()),appearance,'appearance')
                    elif fields.get('角色') and fields.get('关系'):
                        accept(fields['角色']+'：'+fields['关系'],relations,'relationships')
                    elif loc.startswith('relationships'):
                        accept(it['original'],relations,'relationships')
                    elif '连续性说明' in fields or loc.endswith('.appearance') and loc.startswith('changes['):
                        accept(fields.get('连续性说明') or it['original'],continuity,'continuity')
                else:
                    labels=('场地类型','光线情况','背景环境','空间大小','电源位置','噪音情况')
                    if any(k in fields for k in labels) or loc.startswith('visual.') or loc=='scene.type':
                        value=it['original'] if not it['locator'].startswith('行 ') else '，'.join(f'{k}：{v}' for k,v in fields.items())
                        accept(value,descriptions,'description')
                    elif '限制条件' in fields or '可用时间段' in fields or loc.startswith('constraints'):
                        accept('，'.join(fields.values()) or it['original'],constraints,'constraints')
            if category=='character':
                for k,v in [('goal',record.get('goal')),('traits',traits),('appearance','；'.join(appearance)),
                            ('relationships',relations),('continuity',continuity)]:
                    if v:record[k]=v
            else:
                record['description']='；'.join(descriptions) or title
                if constraints:record['constraints']=constraints
            series[group][ident]=record
            basis[doc['source']]=doc['source_sha256']
        elif category=='props':
            for it in items:
                fields=it.get('fields',{})
                name=fields.get('道具名称')
                if not name or not fields.get('描述'): continue
                ident=_identifier('PROP',doc['source']+'#'+(fields.get('编号') or name))
                record={'name':name,'description':fields['描述']}
                if ident in series['world'] and record!=series['world'][ident]:
                    it.update(status='pending',reason='同一旧道具编号有不同描述。')
                    continue
                series['world'][ident]=record
                _mapped(it,'系列设定/系列设定.yaml#world.'+ident)
                basis[doc['source']]=doc['source_sha256']
        elif category=='world':
            body=[i for i in items if not i['original'].startswith('#')]
            if body:
                ident=_identifier('WORLD',doc['source'])
                series['world'][ident]={'name':'世界观','description':'\n'.join(i['original'] for i in body)}
                for it in body:_mapped(it,'系列设定/系列设定.yaml#world.'+ident)
                basis[doc['source']]=doc['source_sha256']
    by_name={}
    for ident,char in series['characters'].items():by_name.setdefault(char['name'],[]).append(ident)
    for doc in docs:
        if doc['category']!='relations':continue
        pair=None
        for it in doc['items']:
            raw=it['original'].strip().strip('*')
            match=re.fullmatch(r'(.+?)\s*[↔⇄]\s*(.+)',raw)
            if match:pair=tuple(p.strip() for p in match.groups())
            f=it.get('fields',{})
            names=(f.get('角色A'),f.get('角色B')) if f.get('角色A') and f.get('角色B') else pair
            spec=f.get('关系') or (raw.split('：',1)[1] if raw.startswith('- 关系类型：') else '')
            if not names or not spec:continue
            if any(len(by_name.get(n,[])) != 1 for n in names):
                it.update(status='pending',reason='关系的两端无法唯一对应已导入角色卡。')
                continue
            for here,other in (names,names[::-1]):
                rel=series['characters'][by_name[here][0]].setdefault('relationships',[])
                phrase=other+'：'+spec
                if phrase not in rel:rel.append(phrase)
            _mapped(it,'系列设定/系列设定.yaml#characters.'+by_name[names[0]][0]+'.relationships')
            basis[doc['source']]=doc['source_sha256']
    return series,basis


def _brief_projection(docs):
    candidates=[]
    for doc in docs:
        for item in doc['items']:
            text=item['original']
            if doc['category'] in ('outline','project') and item['section'].split(' › ')[-1] in ('故事核心','项目概述') and not text.startswith('#'):
                candidates.append((doc['category']=='outline',doc,item))
            if doc['category']=='overview' and item['locator'] in ('project.premise','project.logline','project.synopsis','outline'):
                candidates.append((True,doc,item))
            if doc['category']=='confirmation' and item['locator']=='需求引导.内容级.主题故事':
                candidates.append((False,doc,item))
    pref=max((x[0] for x in candidates),default=False)
    selected=[(doc,item) for priority,doc,item in candidates if priority==pref]
    basis={}
    for doc,item in selected:
        _mapped(item,'立项稿.yaml#premise')
        basis[doc['source']]=doc['source_sha256']
    brief={'premise':'\n'.join(item['original'] for _,item in selected)}
    for doc in docs:
        if doc['category'] not in ('project','overview','confirmation'):continue
        for it in doc['items']:
            loc,f=it['locator'],it.get('fields',{})
            if loc in ('project.audience','project.target_audience') or f.get('目标观众'):
                brief['audience']=f.get('目标观众') or it['original']
                _mapped(it,'立项稿.yaml#audience')
            elif loc in ('project.episode_duration','需求引导.项目级.单集时长') or '单集时长' in f:
                dur=f.get('单集时长',it['original'])
                match=re.fullmatch(r'(\d+(?:\.\d+)?)\s*(s|秒|分钟|min)',dur,re.I)
                if not match or Decimal(match[1])<=0:continue
                brief['target_duration_s']=float(Decimal(match[1])*(60 if match[2].lower() in ('min','分钟') else 1))
                _mapped(it,'立项稿.yaml#target_duration_s')
            elif loc in ('project.main_aspect','project.budget_per_episode','需求引导.项目级.平台画幅','需求引导.项目级.集数预算') or any(
                    f.get(k) for k in ('制作方式','主画幅','预计集数')):
                val='：'.join(next(iter(f.items()))) if loc.startswith('行 ') and f else loc+'：'+it['original']
                brief.setdefault('constraints',[]).append(val)
                _mapped(it,'立项稿.yaml#constraints')
            else:continue
            basis[doc['source']]=doc['source_sha256']
    return (brief if basis else None),basis


def collect(source,fmt,scope,base=None):
    """返回可参与既有三方重导的文件，及无法安全交接的必要说明。"""
    from .legacy import _bytes,_yaml
    docs=[]
    for relative,category in sorted(_paths(source,fmt,scope,base).items()):
        doc=_raw_document(lambda p:_bytes(source,p),relative,fmt,category,scope)
        if doc:docs.append(doc)
    files={}
    if scope is None:
        series,basis=_series_projection(docs)
        if basis:
            storage.validate_data(series,'series.json','迁移系列设定')
            files['系列设定/系列设定.yaml']=(_yaml(series),basis)
        brief,basis=_brief_projection(docs)
        if brief:
            storage.validate_data(brief,'brief.json','迁移立项稿')
            files['立项稿.yaml']=(_yaml(brief),basis)
    if docs:
        archive={'schema_version':1,'format':fmt,'scope':scope or '项目','documents':docs}
        validate_archive(archive,scope)
        name=f'分集/{scope}/{ARCHIVE}' if scope else '系列设定/'+ARCHIVE
        files[name]=(_yaml(archive),{doc['source']:doc['source_sha256'] for doc in docs})
    return files


def _index_text(text):
    return _public(text) and not _PRIVATE_FIELD.search(text)


def validate_media_source(source,episode):
    """预览旧素材与读取已迁入索引时，按同一公开范围和分集校验位置。"""
    if not _index_text(source):
        raise ValueError('旧版素材引用无效')
    path=PurePosixPath(source)
    if (path.as_posix()!=source or PureWindowsPath(source).anchor or '\\' in source
            or len(path.parts)<4 or path.parts[0] not in ('02_执行','03_分集')
            or path.parts[2] not in ('资产','成片','素材','音频','AI生成素材')
            or any(p.startswith('.') or ':' in p or p.casefold() in ('local','private','personal','私密') for p in path.parts)):
        raise ValueError('旧版素材位置须为旧作品中本集的媒体相对路径')
    m=_EP.fullmatch(path.parts[1])
    if not m or f'EP{int(m[1] or m[2]):02d}'!=episode:
        raise ValueError('旧版素材索引含其他分集的引用')


def validate_index(data,episode):
    """仅允许旧版的公开、集内媒体位置与版本关系；无本机来源根，原始文件仍另行交接。"""
    from . import project
    project._episode_id(episode)
    if (not isinstance(data,dict) or set(data)!={'episode','shot_ids','assets','latest_version','versions'}
            or data['episode']!=episode or not isinstance(data['shot_ids'],dict)
            or not all(isinstance(data[k],list) for k in ('assets','versions'))):
        raise ValueError('旧版素材索引格式或分集错误')
    if data['latest_version'] is not None and not _index_text(data['latest_version']):
        raise ValueError('旧版采用版本不能携带本机绑定')
    if not all(_index_text(k) and _index_text(v) for k,v in data['shot_ids'].items()):
        raise ValueError('旧版镜号映射无效')
    for group in ('assets','versions'):
        for row in data[group]:
            required={'source','present','relation'} if group=='assets' else {'source','present','version'}
            optional={'old_shot','role','shot','camera','take','needs_confirmation','generation','media_version'} if group=='assets' else set()
            if not isinstance(row,dict) or not required<=row.keys() or row.keys()-required-optional:
                raise ValueError('旧版素材索引条目有不受支持的字段')
            if type(row['present']) is not bool:
                raise ValueError('旧版素材引用无效')
            validate_media_source(row['source'],episode)
            if 'relation' in row and row['relation'] not in ('candidate','registered','adopt'):
                raise ValueError('旧版采用关系无效')
            if 'needs_confirmation' in row and type(row['needs_confirmation']) is not bool:
                raise ValueError('旧版待确认标记无效')
            if 'generation' in row and (type(row['generation']) is not int or row['generation'] < 0):
                raise ValueError('旧版素材代次无效')
            if not all(_index_text(v) for k,v in row.items() if k not in ('source','present','generation','needs_confirmation')):
                raise ValueError('旧版素材描述含私密信息或类型无效')
    return data
