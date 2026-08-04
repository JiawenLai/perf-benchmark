import re


_SENSITIVE = re.compile(
    r"\b(?:token|cookie|hmac[_ -]?key)\b|access[_ -]?token|api[_ -]?key|"
    r"authorization|credentials?|password|secret|"
    r"(?:prompt|request|response)[_ -]?(?:body|content|data|payload|text)|"
    r"\b(?:prompt|response)\b",
    re.IGNORECASE,
)


def is_sensitive_key(key: str) -> bool:
    return _SENSITIVE.search(key) is not None
