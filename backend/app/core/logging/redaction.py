"""统一隐藏日志中的常见凭据。"""

import re


masked = "[已脱敏]"
private_key = re.compile(
    r"password|passwd|^pwd$|secret|credential|authorization|cookie|api[_-]?key|"
    r"(?:access|refresh)[_-]?token|^token$|database_url|connection_string|密码|口令|密钥",
    re.I,
)
authorization = re.compile(r"\b(?:Bearer|Basic)\s+[^\s,;\"'}]+", re.I)
assignment = re.compile(
    r"((?:password|passwd|pwd|secret|token|authorization|(?:set[-_])?cookie|api[_ -]?key|密码|密钥|口令)"
    r"[\"']?\s*[=:：]\s*)(?!\[已脱敏\])(?:\"[^\"]*\"|'[^']*'|[^\s,;，；}\]]+)",
    re.I,
)
tokens = (
    re.compile(r"\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\b"),
    re.compile(r"\bsk-[A-Za-z0-9_-]{12,}\b", re.I),
    re.compile(r"(?<=://)[^\s:/@]+:[^\s/@]+(?=@)"),
)


def redact(value, secrets: tuple[str, ...]):
    if isinstance(value, dict):
        return {
            str(key): masked if private_key.search(str(key)) else redact(item, secrets)
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [redact(item, secrets) for item in value]
    if not isinstance(value, str):
        return value
    for secret in secrets:
        value = value.replace(secret, masked)
    value = authorization.sub(masked, value)
    value = assignment.sub(r"\1" + masked, value)
    for pattern in tokens:
        value = pattern.sub(masked, value)
    return value
