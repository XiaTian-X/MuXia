"""提交与发行共用的已知明文凭据特征，只返回命中类型。"""
import re


SIGNATURES = {
    "私钥": rb"-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY(?: BLOCK)?-----",
    "访问令牌": (
        rb"\b(?:gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{30,}"
        rb"|glpat-[A-Za-z0-9_-]{20,}|sk-[A-Za-z0-9_-]{24,}"
        rb"|xox[baprs]-[A-Za-z0-9-]{20,}|AIza[0-9A-Za-z_-]{35}"
        rb"|(?:AKIA|ASIA)[A-Z0-9]{16})\b"
    ),
    "明文授权头": rb"(?i)\bauthorization[\"']?\s*[:=]\s*[\"']?bearer[ \t]+[A-Za-z0-9._~+/=-]{16,}",
    "明文凭据赋值": (
        rb"(?im)(?:^|[{,])[ \t]*(?:export[ \t]+)?[\"']?(?:[a-z0-9_.-]+[_-])?"
        rb"(?:api[_-]?key|access[_-]?key|secret[_-]?key|access[_-]?token|api[_-]?token"
        rb"|auth[_-]?token|refresh[_-]?token|client[_-]?secret|token|password|passwd)"
        rb"""[\"']?[ \t]*[:=][ \t]*[\"']?[A-Za-z0-9+/=_!@#%~-]{8,}(?:[\"'\s,;}\]]|$)"""
    ),
}
CHECKS = [(label, re.compile(pattern)) for label, pattern in SIGNATURES.items()]


def secret_reason(content):
    return next((label for label, check in CHECKS if check.search(content)), None)
