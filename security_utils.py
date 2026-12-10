import json
import re
from typing import Any
from urllib.parse import unquote_plus, urlsplit


REDACTED_SECRET_VALUE = "__REDACTED_LOCAL_SECRET__"
SENSITIVE_CONFIG_KEY_RE = re.compile(
    r"(api[_-]?key|access[_-]?token|refresh[_-]?token|token|secret|password|passwd|pwd|passphrase|cookie|authorization|auth[_-]?header|private[_-]?key|signing[_-]?key|encryption[_-]?key|decryption[_-]?key|master[_-]?key|credential|signature|dsn|connection[_-]?strings?|database[_-]?(?:url|uri)|jdbc[_-]?(?:url|uri)|(?:mongo(?:db)?|postgres(?:ql)?|mysql|maria(?:db)?|redis|odbc)[_-]?(?:url|uri|dsn))",
    re.IGNORECASE,
)
URL_VALUE_RE = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*://[^\s\"'<>]+")
VALUE_ASSIGNMENT_KEY_RE = re.compile(
    r"(?:^|[?&#;,\s{])['\"]?([A-Za-z0-9_.%+-]+)['\"]?\s*(?:=|:)",
)
SENSITIVE_NORMALIZED_KEYS = {
    "auth",
    "basicauth",
    "bearer",
    "bearercredential",
    "clientcertificate",
    "keystore",
    "keypair",
    "pfx",
    "pkcs12",
    "sig",
    "xamzcredential",
    "xamzsecuritytoken",
    "xamzsignature",
    "xgoogcredential",
    "xgoogsecuritytoken",
    "xgoogsignature",
    "awsaccesskeyid",
    "awssecretaccesskey",
    "awssessiontoken",
    "sastoken",
    "sessionid",
}
NON_SENSITIVE_NORMALIZED_KEYS = {
    "connectorkey",
    "dashboardkey",
    "fieldkey",
    "foreignkey",
    "modulekey",
    "objectkey",
    "partitionkey",
    "primarykey",
    "relationkey",
    "relationshipkey",
    "routingkey",
    "sortkey",
    "tablekey",
    "targettablekey",
    "userworkspacekey",
    "viewkey",
    "workflowkey",
    "workspacekey",
}
PRIVATE_KEY_MATERIAL_RE = re.compile(
    r"-----BEGIN (?:[A-Z0-9]+ )?PRIVATE KEY-----",
    re.IGNORECASE,
)
AUTHORIZATION_VALUE_RE = re.compile(r"^\s*(?:Basic|Bearer)\s+\S+", re.IGNORECASE)


def is_sensitive_config_key(value: str) -> bool:
    decoded = unquote_plus(str(value or ""))
    normalized = re.sub(r"[^a-z0-9]", "", decoded.lower())
    return bool(
        normalized in SENSITIVE_NORMALIZED_KEYS
        or (normalized.endswith("key") and normalized not in NON_SENSITIVE_NORMALIZED_KEYS)
        or SENSITIVE_CONFIG_KEY_RE.search(decoded)
    )


def string_contains_embedded_secret(value: str) -> bool:
    if PRIVATE_KEY_MATERIAL_RE.search(value) or AUTHORIZATION_VALUE_RE.search(value):
        return True
    for assignment in VALUE_ASSIGNMENT_KEY_RE.finditer(value):
        if is_sensitive_config_key(assignment.group(1)):
            return True
    for match in URL_VALUE_RE.finditer(value):
        candidate = match.group(0).rstrip(".,;:!?)]}>")
        try:
            parsed = urlsplit(candidate)
        except ValueError:
            return True
        authority = candidate.split("://", 1)[1]
        authority = re.split(r"[/\\?#]", authority, maxsplit=1)[0]
        if "@" in authority:
            return True
        for component in (parsed.query, parsed.fragment):
            for assignment in re.split(r"[&;]", component):
                raw_key = assignment.split("=", 1)[0]
                key = unquote_plus(raw_key).strip()
                if key and is_sensitive_config_key(key):
                    return True
    return False


def redact_sensitive_config(value: Any, parent_key: str = "") -> Any:
    if is_sensitive_config_key(parent_key):
        return REDACTED_SECRET_VALUE
    if isinstance(value, dict):
        return {str(key): redact_sensitive_config(item, str(key)) for key, item in value.items()}
    if isinstance(value, list):
        return [redact_sensitive_config(item, parent_key) for item in value]
    if isinstance(value, str) and string_contains_embedded_secret(value):
        return REDACTED_SECRET_VALUE
    return value


def restore_redacted_config_values(imported: Any, existing: Any) -> Any:
    if imported == REDACTED_SECRET_VALUE:
        return existing if existing not in (None, "") else imported
    if isinstance(imported, dict) and isinstance(existing, dict):
        return {
            str(key): restore_redacted_config_values(value, existing.get(key))
            for key, value in imported.items()
        }
    if isinstance(imported, list) and isinstance(existing, list):
        return [
            restore_redacted_config_values(value, existing[index] if index < len(existing) else None)
            for index, value in enumerate(imported)
        ]
    return imported


def redact_json_text(value: Any) -> str:
    try:
        parsed = json.loads(str(value or ""))
    except json.JSONDecodeError:
        return json.dumps(REDACTED_SECRET_VALUE)
    if not isinstance(parsed, dict):
        return json.dumps(REDACTED_SECRET_VALUE)
    return json.dumps(redact_sensitive_config(parsed), ensure_ascii=False, separators=(",", ":"))
