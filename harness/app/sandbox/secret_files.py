import fnmatch
import re
from pathlib import Path

SECRET_WORDS = ("secret", "credentials")
SECRET_NAME_PATTERNS = (
    ".env",
    ".env.*",
    "*.env",
    ".envrc",
    "*.pem",
    "*.key",
    "*.p8",
    "*.p12",
    "*.pfx",
    "*.jks",
    "*.keystore",
    "*.ppk",
    "*.kdbx",
    "*.ovpn",
    "id_rsa",
    "id_rsa.*",
    "id_dsa",
    "id_dsa.*",
    "id_ecdsa",
    "id_ecdsa.*",
    "id_ecdsa_sk",
    "id_ed25519",
    "id_ed25519.*",
    "id_ed25519_sk",
    ".netrc",
    "_netrc",
    ".git-credentials",
    ".npmrc",
    ".pypirc",
    ".pgpass",
    ".my.cnf",
    ".dockercfg",
    ".htpasswd",
    ".s3cfg",
    ".boto",
    ".vault-token",
    ".terraformrc",
    "*.tfstate",
    "kubeconfig",
)
SECRET_FILE_PATTERNS = (*SECRET_NAME_PATTERNS, *(f"*{word}*" for word in SECRET_WORDS))
HARMLESS_ENV_BASENAMES = frozenset(
    {".env.example", ".env.sample", ".env.template", "example.env", "sample.env", "template.env"}
)
SENSITIVE_CHILD_NAMES = frozenset(
    {
        ".ssh",
        ".gnupg",
        ".aws",
        ".azure",
        ".gcloud",
        ".kube",
        ".password-store",
        ".docker",
        ".mozilla",
        ".thunderbird",
    }
)
GIT_CONFIG_NAMES = frozenset({"config", "config.worktree"})
MAX_GIT_CONFIG_BYTES = 1_000_000
_SECRET_NAME_RE = re.compile("|".join(fnmatch.translate(pattern) for pattern in SECRET_NAME_PATTERNS))
_GIT_CREDENTIAL_URL_RE = re.compile(
    r"https?://[^/\s:@]+(?::[^/\s@]*)?@|^\s*(?:password|token)\s*=",
    re.IGNORECASE | re.MULTILINE,
)


def has_known_secret_name(name: str) -> bool:
    lowered = name.lower()
    return lowered not in HARMLESS_ENV_BASENAMES and _SECRET_NAME_RE.match(lowered) is not None


def has_secret_word(name: str) -> bool:
    return any(word in name.lower() for word in SECRET_WORDS)


def has_secret_name(name: str) -> bool:
    return has_known_secret_name(name) or (has_secret_word(name) and name.lower() not in HARMLESS_ENV_BASENAMES)


def git_config_has_credentials(path: Path) -> bool:
    if path.name.lower() not in GIT_CONFIG_NAMES:
        return False
    try:
        if not path.is_file():
            return False
        with path.open("rb") as fh:
            text = fh.read(MAX_GIT_CONFIG_BYTES).decode("utf-8", errors="replace")
    except OSError:
        return False
    return bool(_GIT_CREDENTIAL_URL_RE.search(text))


def is_secret_path(path: Path, root: Path | None = None) -> bool:
    if any(part in SENSITIVE_CHILD_NAMES for part in path.parts[:-1]) or has_secret_name(path.name):
        return True
    parts = path.relative_to(root).parts if root and path.is_relative_to(root) else path.parts
    if any(part.lower() in (".env", ".git-credentials") or has_secret_word(part) for part in parts[:-1]):
        return True
    return git_config_has_credentials(path)
