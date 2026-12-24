import fnmatch
import re
from pathlib import Path

SECRET_FILE_PATTERNS = (
    ".env",
    ".env.*",
    "*.pem",
    "*.key",
    "*.p12",
    "*.pfx",
    "id_rsa",
    "id_rsa.*",
    "id_ed25519",
    "id_ed25519.*",
    ".netrc",
    ".git-credentials",
    "*secret*",
    "*credentials*",
    "*.kdbx",
)
HARMLESS_ENV_BASENAMES = frozenset(
    {".env.example", ".env.sample", ".env.template"}
)
SENSITIVE_CHILD_NAMES = frozenset(
    {".ssh", ".gnupg", ".aws", ".kube", ".password-store", ".docker", ".mozilla"}
)
_GIT_CREDENTIAL_URL_RE = re.compile(
    r"https?://[^/\s:@]+(?::[^/\s@]*)?@|^\s*(?:password|token)\s*=",
    re.IGNORECASE | re.MULTILINE,
)


def has_secret_name(name: str) -> bool:
    lowered = name.lower()
    if lowered in HARMLESS_ENV_BASENAMES:
        return False
    return any(fnmatch.fnmatch(lowered, pattern.lower()) for pattern in SECRET_FILE_PATTERNS)


def git_config_has_credentials(path: Path) -> bool:
    if path.name.lower() != "config" or ".git" not in path.parts:
        return False
    try:
        if not path.is_file():
            return False
        text = path.read_text(encoding="utf-8", errors="replace")[:65536]
    except OSError:
        return False
    return bool(_GIT_CREDENTIAL_URL_RE.search(text))


def has_secret_word(name: str) -> bool:
    return "secret" in name.lower() or "credentials" in name.lower()


def is_secret_path(path: Path, root: Path | None = None) -> bool:
    if any(part in SENSITIVE_CHILD_NAMES for part in path.parts[:-1]) or has_secret_name(path.name):
        return True
    parts = path.relative_to(root).parts if root and path.is_relative_to(root) else path.parts
    if any(part.lower() in (".env", ".git-credentials") or has_secret_word(part) for part in parts[:-1]):
        return True
    return git_config_has_credentials(path)
