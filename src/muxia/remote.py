"""云端适配器共用的 HTTPS 收发。凭据只在本机读取，重定向不会携带授权头。"""
from contextlib import contextmanager
import http.client
import json
import os
from pathlib import Path
import re
import socket
import ssl
import subprocess
from urllib.parse import urlsplit


class RemoteError(ValueError):
    pass


def safe_url(url, hosts, *, subdomains=False):
    if not isinstance(url, str) or any(ord(c) <= 32 for c in url):
        raise RemoteError('平台地址格式无效')
    parts = urlsplit(url)
    if (parts.scheme != 'https' or parts.username is not None or parts.password is not None
            or parts.fragment or parts.port not in (None, 443)
            or not any(parts.hostname == h or (subdomains and (parts.hostname or '').endswith('.' + h)) for h in hosts)):
        raise RemoteError('响应中的地址与已配置的平台不符')
    return parts


@contextmanager
def response(method, url, hosts, headers=None, body=None, *, subdomains=False):
    parts = safe_url(url, hosts, subdomains=subdomains)
    conn = http.client.HTTPSConnection(parts.hostname, timeout=90, context=ssl.create_default_context())
    target = parts.path or '/'
    if parts.query:
        target += '?' + parts.query
    try:
        conn.request(method, target, body=body, headers=headers or {})
        yield conn.getresponse()
    except (OSError, http.client.HTTPException, socket.timeout) as exc:
        raise RemoteError('平台收发中断，请以本地请求号查询实际结果') from None
    finally:
        conn.close()


def call(method, url, hosts, headers=None, body=None, *, ok=(200, 201, 202)):
    headers = dict(headers or {})
    if isinstance(body, dict):
        body = json.dumps(body, ensure_ascii=False, allow_nan=False).encode()
        headers['Content-Type'] = 'application/json; charset=utf-8'
    with response(method, url, hosts, headers, body) as reply:
        if reply.status not in ok:
            raise RemoteError(f'平台返回 HTTP {reply.status}，请核对账号范围或已有任务')
        raw = reply.read(4*1024*1024 + 1)
        if len(raw) > 4*1024*1024:
            raise RemoteError('平台的结构化响应过大')
        try:
            data = json.loads(raw) if raw else {}
        except (ValueError, UnicodeError):
            raise RemoteError('平台返回了无法解析的回执') from None
        if not isinstance(data, dict):
            raise RemoteError('平台回执须为结构化对象')
        return reply.status, {k.lower(): v for k, v in reply.getheaders()}, data


def download(url, hosts, dest, *, subdomains=False):
    with response('GET', url, hosts, subdomains=subdomains) as reply:
        if reply.status != 200:
            raise RemoteError(f'素材尚未下载，HTTP {reply.status}')
        length = reply.getheader('Content-Length')
        if length is not None and not re.fullmatch(r'[0-9]+',length):
            raise RemoteError('平台文件的长度信息无效')
        with Path(dest).open('xb') as stream:
            for block in iter(lambda: reply.read(1024*1024),b''):
                stream.write(block)
            if length is not None and stream.tell() != int(length):
                raise RemoteError('平台文件传输不完整，请使用原订单重新回收')


def bearer(variable):
    if not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', variable):
        raise ValueError('请填写保存令牌的环境变量名称')
    value = os.environ.get(variable)
    if not value or any(ord(c) < 33 for c in value):
        raise ValueError(f'请在本机为 {variable} 配置有效的访问令牌')
    return {'Authorization': 'Bearer ' + value}


def cli_json(argv, *, json_output=True):
    try:
        result = subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True, timeout=600,
                                env={**os.environ, 'AWS_PAGER': '', 'AWS_CLI_AUTO_PROMPT': 'off'})
    except (OSError, subprocess.SubprocessError):
        raise RemoteError('官方 CLI 未配置或调用中断，请查询已有请求') from None
    if result.returncode:
        raise RemoteError('官方 CLI 未返回成功回执，请核对平台记录与本机配置')
    if not json_output:
        return {}
    try:
        data = json.loads(result.stdout)
    except (ValueError, UnicodeError):
        raise RemoteError('CLI 返回了无法解析的回执') from None
    if not isinstance(data, dict):
        raise RemoteError('CLI 回执须为结构化对象')
    return data
