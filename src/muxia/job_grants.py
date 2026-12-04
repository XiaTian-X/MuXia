"""生成授权的公开限额、原机凭据及跨分集核销。写操作由调用方持作品锁。"""
from datetime import datetime, timezone
from decimal import Decimal, localcontext
import hashlib
import os
import re

from . import media, project, storage


def digest(text):
    if not isinstance(text, str) or not text.strip():
        raise ValueError('需要非空的实际授权、报价或结算依据')
    return hashlib.sha256(text.strip().encode()).hexdigest()


def amount(value):
    if not isinstance(value, str) or not re.fullmatch(r'(?:0|[1-9][0-9]{0,14})(?:\.[0-9]{1,8})?', value):
        raise ValueError('金额须用非负十进制字符串，整数至多 15 位，小数至多 8 位')
    return value.rstrip('0').rstrip('.') if '.' in value else value


def _time(value):
    if not isinstance(value, str) or not re.fullmatch(
            r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,6})?(?:Z|[+-](?:[01]\d|2[0-3]):[0-5]\d)', value):
        raise ValueError('授权截止时间须包含日期、时间和时区，如 2030-01-01T18:00:00+08:00')
    return datetime.fromisoformat(value).astimezone(timezone.utc)


def terms(authorization, grant, expires_at, count_only, limit, unit):
    identity = digest(authorization)
    result = {'id': identity if grant is None else grant, 'authorization_sha256': identity,
              'mode': 'count' if count_only else 'pending'}
    if expires_at is not None:
        result['expires_at'] = _time(expires_at).isoformat()
    if limit is not None or unit is not None:
        if count_only or not unit:
            raise ValueError('金额授权须同时提供总额和单位，与只限次数的授权分开')
        result.update(mode='money', limit=amount(limit), unit=unit)
    return result


def quotation(ceiling, basis):
    return {'ceiling': amount(ceiling), 'basis_sha256': digest(basis)}


def _scope(job):
    return (job['grant'], job['platform'], job['entry'], job['operation'], job['max_requests'],
            job.get('executor'))


def issued(job):
    return job['status'] not in ('prepared', 'cancelled')


def validate_terms(jobs):
    """同一授权跨轮次、跨分集计数。结算超出上界仍须如实入账。"""
    grants, names, counts = {}, {}, {}
    for job in jobs:
        grant = job.get('grant')
        if not grant:
            continue
        key = grant['authorization_sha256']
        if names.setdefault(grant['id'], key) != key or grants.setdefault(key, _scope(job)) != _scope(job):
            raise ValueError('同一授权的编号、账号、操作和额度须一致，请核对原授权')
        if 'expires_at' in grant:
            _time(grant['expires_at'])
        counts[key] = counts.get(key, 0) + int(issued(job))
        if counts[key] > job['max_requests']:
            raise ValueError('本次授权的提交次数已用完，需要新的实际授权')
        priced = grant['mode'] == 'money'
        if 'quote' in job and not priced:
            raise ValueError('单次报价须对应有单位和总额的授权')
        if issued(job) and priced and 'quote' not in job:
            raise ValueError('送出记录缺少用于预留的单次费用上界')
        if issued(job) and grant['mode'] == 'pending':
            raise ValueError('送出须明确只限次数或提供可核对的费用上界')
        if 'settlement' in job:
            if not issued(job) or (priced and job['settlement']['unit'] != grant['unit']):
                raise ValueError('账单须对应已尝试送出的委托，单位与原授权一致')


def summary(job, siblings):
    grant = job['grant']
    spent = [other for other in siblings if issued(other)]
    result = {'id': grant['id'], 'mode': grant['mode'], 'max_requests': job['max_requests'],
              'used_requests': len(spent), 'revoked': any(other.get('revoked') for other in siblings),
              'expired': 'expires_at' in grant and _time(grant['expires_at']) <= datetime.now(timezone.utc)}
    if grant['mode'] == 'money':
        with localcontext() as context:
            context.prec = 32
            reserved = actual = Decimal(0)
            exceeded = False
            for other in spent:
                ceiling = Decimal(other['quote']['ceiling'])
                if 'settlement' in other:
                    bill = Decimal(other['settlement']['actual'])
                    actual += bill
                    exceeded |= bill > ceiling
                else:
                    reserved += ceiling
            result.update(limit=grant['limit'], unit=grant['unit'], reserved=format(reserved,'f'),
                          actual=format(actual,'f'), ceiling_exceeded=exceeded)
    return result


def check_capacity(job, siblings, *, retry=False):
    grant = job['grant']
    totals = summary(job, siblings)
    if totals['revoked']:
        raise ValueError('本份授权已撤回，请凭新的实际授权另行准备')
    if totals['expired']:
        raise ValueError('原授权已到期，请根据新的实际授权另行准备')
    if grant['mode'] == 'pending':
        raise ValueError('请撤回未发委托，以新的实际授权和 key 重新准备，明确 --count-only 或 --limit 和 --unit')
    if totals['used_requests'] + int(not retry) > job['max_requests']:
        raise ValueError('本次授权的提交次数已用完，需要新的实际授权')
    if grant['mode'] != 'money':
        return
    if 'quote' not in job:
        raise ValueError('请用 job quote 登记可核实的单次费用上界及依据，再送出')
    # 预留在取得真实账单前持续占用，包括失败、失联、已回收但尚未结算的订单。
    with localcontext() as context:
        context.prec = 32
        if totals['ceiling_exceeded']:
            raise ValueError('已有账单超过核准的单次上界，请停止使用该授权并核对费用')
        total = Decimal(totals['actual']) + Decimal(totals['reserved'])
        if not retry:
            total += Decimal(job['quote']['ceiling'])
        if total > Decimal(grant['limit']):
            raise ValueError(f'实扣与未结预留合计将达 {total} {grant["unit"]}，超过授权总额')


def _owner(root):
    directory = storage.project_location(root)
    stat = directory.stat()
    host = os.uname().nodename if hasattr(os, 'uname') else os.environ.get('COMPUTERNAME')
    if not host:
        raise ValueError('无法识别原执行设备，请核对授权')
    return media._fingerprint([host, os.path.normcase(str(directory)), stat.st_dev, stat.st_ino])


def _proof(job):
    # 查回执、回收素材可在其他设备继续。只有影响发送权和额度的变化需要原机同步。
    return media._fingerprint([job['request_id'], job['events'][:1], job.get('quote'),
                               job.get('settlement'), job.get('revoked')])


class Permit:
    """原机授权按真实答复存一份。恢复公开账本或复制目录后只允许核对历史。"""

    def __init__(self, root, project_id, grant, records, *, authorization=None):
        if not grant:
            raise ValueError('旧委托仅供对账，请凭新的实际授权另设 key 准备')
        key = grant['authorization_sha256']
        self.path = media._file(root, f'private/生成授权/{key}.yaml')
        self.siblings = []
        for job in records:
            other = job.get('grant')
            if not other:
                if digest(job['authorization']) == key:
                    raise ValueError('已存在同一原话的旧委托，请核对历史并取得新的实际授权')
                continue
            if other['id'] == grant['id'] and other['authorization_sha256'] != key:
                raise ValueError('此授权编号已经用于另一份约定')
            if other['authorization_sha256'] == key:
                self.siblings.append(job)
        owner = _owner(root)
        if self.path.exists():
            local = storage.read_yaml(self.path)
            storage.validate_data(local, 'job-grant-local.json', '本机生成授权')
        elif authorization is not None and not self.siblings:
            local = {'project_id': project_id, 'owner': owner, 'authorization': authorization, 'requests': {}}
        else:
            raise ValueError('缺少原机执行许可。请回原设备对账或凭新的实际授权另设 key')
        if local['project_id'] != project_id or local['owner'] != owner or digest(local['authorization']) != key:
            raise ValueError('本机授权与原作品目录、设备或约定不符，请回原设备对账或另获授权')
        # 两次落盘之间中断，依据公共记录是否已替换完成提交或沿用旧凭据。
        saved = local['requests']
        current = {j['request_id']: j for j in self.siblings}
        pending = local.pop('pending', None)
        if pending:
            request = pending['request']
            if request in current and _proof(current[request]) == pending['entry']['proof']:
                saved[request] = pending['entry']
        if saved.keys() != current.keys():
            raise ValueError('原机授权与现有委托清单不一致，请恢复完整记录并对账')
        for request, job in current.items():
            receipt = saved[request]
            if (receipt['proof'] != _proof(job)
                    or 'quote' in job and digest(receipt.get('basis')) != job['quote']['basis_sha256']
                    or 'settlement' in job and digest(receipt.get('evidence')) != job['settlement']['evidence_sha256']):
                raise ValueError('原机凭据与公开记录不同，请核对送出和费用记录')
        self.local = local

    def _save(self):
        storage.validate_data(self.local, 'job-grant-local.json', '本机生成授权')
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        storage.atomic_write(self.path, project._record_bytes(self.local))

    def commit(self, job, save_public, *, basis=None, evidence=None):
        request = job['request_id']
        receipt = dict(self.local['requests'].get(request, {}), proof=_proof(job))
        if basis is not None:
            receipt['basis'] = basis
        if evidence is not None:
            receipt['evidence'] = evidence
        self.local['pending'] = {'request': request, 'entry': receipt}
        self._save()
        save_public()
        self.local['requests'][request] = receipt
        self.local.pop('pending')
        self._save()
