from __future__ import annotations

import hashlib
import json
import math
import re
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Protocol, Sequence

from equivalence_templates import validate_rules as validate_equivalence_rules
from domain_recipe_compiler import DomainRecipeError, validate_recipe_resources
from web_agent.resources import (
    WEB_AGENT_BUILTIN_DOMAIN_PACKS_ROOT,
    WEB_AGENT_BUILTIN_SOURCE_KEY,
    canonical_resource_digest,
)
from workspace_paths import path_is_symlink_or_junction


NO_DOMAIN_PACK = "none"
DOMAIN_PACK_SNAPSHOT_SCHEMA = "abcd-web-agent-domain-pack/v1"
PACK_KEY_PATTERN = re.compile(r"^[a-z0-9][a-z0-9-]{1,62}[a-z0-9]$")
SEMVER_PATTERN = re.compile(
    r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)"
    r"(?:-((?:0|[1-9]\d*|\d*[A-Za-z-][0-9A-Za-z-]*)"
    r"(?:\.(?:0|[1-9]\d*|\d*[A-Za-z-][0-9A-Za-z-]*))*))?"
    r"(?:\+([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?$",
    re.ASCII,
)
MAX_MANIFEST_BYTES = 64 * 1024
MAX_RESOURCE_BYTES = 512 * 1024
MAX_GUIDANCE_BYTES = 128 * 1024
MANIFEST_FIELDS = {
    "schemaVersion",
    "packKey",
    "name",
    "version",
    "description",
    "sort",
    "capabilities",
    "resources",
}
RESOURCE_FILES = {
    "vocabulary": "vocabulary.json",
    "guidance": "guidance.md",
    "entities": "entities.json",
    "metrics": "metrics.json",
    "relationshipRecipes": "relationship_recipes.json",
    "analysisRecipes": "analysis_recipes.json",
}
RESOURCE_CAPABILITIES = {
    "semantic-vocabulary": "vocabulary",
    "agent-guidance": "guidance",
    "semantic-entities": "entities",
    "metric-recipes": "metrics",
    "relationship-recipes": "relationshipRecipes",
    "analysis-recipes": "analysisRecipes",
}
SUPPORTED_CAPABILITIES = frozenset((*RESOURCE_CAPABILITIES, "refund-analysis"))
PACK_SUMMARY_FIELDS = (
    "snapshotSchema",
    "packKey",
    "name",
    "version",
    "description",
    "capabilities",
    "sort",
    "manifestDigest",
    "resourceDigest",
    "packDigest",
    "providerKey",
    "sourceType",
    "readOnly",
    "revision",
    "scope",
    "scopeDigest",
)
PACK_SNAPSHOT_FIELDS = {
    *PACK_SUMMARY_FIELDS,
    "vocabulary",
    "guidance",
    "entities",
    "metrics",
    "relationshipRecipes",
    "analysisRecipes",
    "resourceDigests",
}
VOCABULARY_FIELDS = {
    "fieldEquivalences",
    "schemaVersion",
    "keywordGroups",
    "tagRules",
    "relationNameReplacements",
    "relationshipKeywords",
    "relationshipCandidateTags",
    "relationshipAffinityRules",
}
TAG_RULE_FIELDS = {"keyword", "tag", "defaultAnalysisField", "promoteTextToDimension"}
AFFINITY_RULE_FIELDS = {"keyword", "score", "reason"}


class WebAgentDomainPackError(ValueError):
    code = "DOMAIN_PACK_INVALID"

    def __init__(self, message: str, *, code: str | None = None) -> None:
        super().__init__(message)
        self.code = code or self.code


class WebAgentDomainPackUnavailable(WebAgentDomainPackError):
    code = "DOMAIN_PACK_UNAVAILABLE"


@dataclass(frozen=True)
class WebAgentDomainPackScope:
    user_workspace_key: str
    workspace_key: str

    def __post_init__(self) -> None:
        if not isinstance(self.user_workspace_key, str) or not self.user_workspace_key.strip():
            raise WebAgentDomainPackError(
                "领域增强包作用域缺少 userWorkspaceKey",
                code="DOMAIN_PACK_SCOPE_INVALID",
            )
        if not isinstance(self.workspace_key, str) or not self.workspace_key.strip():
            raise WebAgentDomainPackError(
                "领域增强包作用域缺少 workspaceKey",
                code="DOMAIN_PACK_SCOPE_INVALID",
            )
        object.__setattr__(self, "user_workspace_key", self.user_workspace_key.strip())
        object.__setattr__(self, "workspace_key", self.workspace_key.strip())

    def public(self) -> dict[str, str]:
        return {
            "userWorkspaceKey": self.user_workspace_key,
            "workspaceKey": self.workspace_key,
        }


@dataclass(frozen=True)
class WebAgentDomainPackResolution:
    requested_key: str
    status: str
    snapshot: dict[str, Any] | None
    diagnostics: tuple[dict[str, Any], ...] = ()

    def public(self, *, include_snapshot: bool = False) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "requestedKey": self.requested_key,
            "status": self.status,
            "diagnostics": [dict(item) for item in self.diagnostics],
        }
        if include_snapshot and self.snapshot:
            payload["snapshot"] = dict(self.snapshot)
        elif self.snapshot:
            payload["pack"] = {
                field: self.snapshot.get(field)
                for field in PACK_SUMMARY_FIELDS
            }
        else:
            payload["pack"] = None
        return payload


class WebAgentDomainPackProvider(Protocol):
    provider_key: str
    source_type: str
    read_only: bool
    priority: int

    def list_snapshots(
        self,
        scope: WebAgentDomainPackScope,
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]: ...

    def resolve_snapshot(
        self,
        pack_key: str,
        scope: WebAgentDomainPackScope,
    ) -> dict[str, Any] | None: ...


def normalize_web_agent_domain_pack_key(value: Any) -> str:
    key = str(value or "").strip().lower()
    return key or NO_DOMAIN_PACK


def _read_text(path: Path, *, max_bytes: int) -> str:
    if not path.is_file() or path_is_symlink_or_junction(path):
        raise WebAgentDomainPackError(f"领域增强包资源不存在或不是普通文件：{path.name}")
    size = path.stat().st_size
    if size > max_bytes:
        raise WebAgentDomainPackError(f"领域增强包资源过大：{path.name}")
    return path.read_text(encoding="utf-8")


def _read_json(path: Path, *, max_bytes: int) -> dict[str, Any]:
    try:
        payload = json.loads(_read_text(path, max_bytes=max_bytes))
    except json.JSONDecodeError as error:
        raise WebAgentDomainPackError(f"领域增强包 JSON 无效：{path.name}") from error
    if not isinstance(payload, dict):
        raise WebAgentDomainPackError(f"领域增强包 JSON 必须是对象：{path.name}")
    return payload


def _resource_path(pack_dir: Path, relative_value: Any) -> Path:
    relative = str(relative_value or "").strip()
    if not relative:
        raise WebAgentDomainPackError("领域增强包资源路径不能为空")
    relative_path = Path(relative)
    if relative_path.is_absolute():
        raise WebAgentDomainPackError(f"领域增强包资源必须使用包内相对路径：{relative}")
    unresolved = pack_dir / relative_path
    cursor = pack_dir
    for part in relative_path.parts:
        cursor = cursor / part
        if path_is_symlink_or_junction(cursor):
            raise WebAgentDomainPackError(f"领域增强包资源不能经过链接或联接点：{relative}")
    candidate = unresolved.resolve()
    pack_root = pack_dir.resolve()
    if candidate == pack_root or pack_root not in candidate.parents:
        raise WebAgentDomainPackError(f"领域增强包资源不能越过包目录：{relative}")
    return candidate


def _string_list(
    value: Any,
    *,
    label: str,
    max_items: int = 512,
    max_length: int = 160,
) -> list[str]:
    if not isinstance(value, list):
        raise WebAgentDomainPackError(f"{label} 必须是数组")
    if len(value) > max_items:
        raise WebAgentDomainPackError(f"{label} 数量超过上限")
    normalized: list[str] = []
    for item in value:
        if not isinstance(item, str):
            raise WebAgentDomainPackError(f"{label} 只能包含字符串")
        text = item.strip()
        if not text or len(text) > max_length:
            raise WebAgentDomainPackError(f"{label} 包含空值或过长文本")
        if text in normalized:
            raise WebAgentDomainPackError(f"{label} 包含重复值：{text}")
        normalized.append(text)
    return normalized


def _validate_vocabulary(payload: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise WebAgentDomainPackError("领域词汇必须是对象")
    unknown = sorted(set(payload) - VOCABULARY_FIELDS)
    if unknown:
        raise WebAgentDomainPackError(f"领域词汇包含未知字段：{', '.join(unknown)}")
    if type(payload.get("schemaVersion")) is not int or payload["schemaVersion"] != 1:
        raise WebAgentDomainPackError("领域词汇 schemaVersion 必须为 1")

    keyword_groups = payload.get("keywordGroups")
    if not isinstance(keyword_groups, dict):
        raise WebAgentDomainPackError("领域词汇 keywordGroups 必须是对象")
    normalized_groups: dict[str, list[str]] = {}
    for group, values in keyword_groups.items():
        group_key = str(group or "").strip()
        if not group_key or len(group_key) > 80:
            raise WebAgentDomainPackError("领域词汇 keywordGroups 包含无效键")
        normalized_groups[group_key] = _string_list(
            values,
            label=f"领域词汇 keywordGroups.{group_key}",
        )

    tag_rules = payload.get("tagRules")
    if not isinstance(tag_rules, list) or len(tag_rules) > 512:
        raise WebAgentDomainPackError("领域词汇 tagRules 必须是受限数组")
    normalized_tag_rules: list[dict[str, Any]] = []
    seen_tag_rules: set[tuple[str, str]] = set()
    for rule in tag_rules:
        if not isinstance(rule, dict):
            raise WebAgentDomainPackError("领域词汇 tagRules 只能包含对象")
        unknown_rule_fields = sorted(set(rule) - TAG_RULE_FIELDS)
        if unknown_rule_fields:
            raise WebAgentDomainPackError(
                f"领域词汇 tagRules 包含未知字段：{', '.join(unknown_rule_fields)}"
            )
        keyword = str(rule.get("keyword") or "").strip()
        tag = str(rule.get("tag") or "").strip()
        if not keyword or not tag or len(keyword) > 160 or len(tag) > 80:
            raise WebAgentDomainPackError("领域词汇 tagRules 缺少有效 keyword/tag")
        identity = (keyword, tag)
        if identity in seen_tag_rules:
            raise WebAgentDomainPackError(f"领域词汇 tagRules 重复：{keyword}/{tag}")
        seen_tag_rules.add(identity)
        normalized_rule: dict[str, Any] = {"keyword": keyword, "tag": tag}
        for flag in ("defaultAnalysisField", "promoteTextToDimension"):
            if flag in rule:
                if type(rule[flag]) is not bool:
                    raise WebAgentDomainPackError(f"领域词汇 tagRules.{flag} 必须是布尔值")
                normalized_rule[flag] = rule[flag]
        normalized_tag_rules.append(normalized_rule)

    replacements = payload.get("relationNameReplacements")
    if not isinstance(replacements, dict) or len(replacements) > 512:
        raise WebAgentDomainPackError("领域词汇 relationNameReplacements 必须是受限对象")
    normalized_replacements: dict[str, str] = {}
    for source, target in replacements.items():
        source_text = str(source or "").strip()
        target_text = str(target or "").strip()
        if not source_text or not target_text or len(source_text) > 160 or len(target_text) > 160:
            raise WebAgentDomainPackError("领域词汇 relationNameReplacements 包含无效映射")
        normalized_replacements[source_text] = target_text

    affinity_rules = payload.get("relationshipAffinityRules")
    if not isinstance(affinity_rules, list) or len(affinity_rules) > 256:
        raise WebAgentDomainPackError("领域词汇 relationshipAffinityRules 必须是受限数组")
    normalized_affinity_rules: list[dict[str, Any]] = []
    seen_affinity_keywords: set[str] = set()
    for rule in affinity_rules:
        if not isinstance(rule, dict):
            raise WebAgentDomainPackError("领域词汇 relationshipAffinityRules 只能包含对象")
        unknown_rule_fields = sorted(set(rule) - AFFINITY_RULE_FIELDS)
        if unknown_rule_fields:
            raise WebAgentDomainPackError(
                "领域词汇 relationshipAffinityRules 包含未知字段："
                + ", ".join(unknown_rule_fields)
            )
        keyword = str(rule.get("keyword") or "").strip()
        reason = str(rule.get("reason") or "").strip()
        score = rule.get("score")
        if (
            not keyword
            or keyword in seen_affinity_keywords
            or not isinstance(score, (int, float))
            or isinstance(score, bool)
            or not math.isfinite(float(score))
            or float(score) < 0
            or float(score) > 100
            or len(reason) > 500
        ):
            raise WebAgentDomainPackError("领域词汇 relationshipAffinityRules 包含无效规则")
        seen_affinity_keywords.add(keyword)
        normalized_affinity_rules.append({
            "keyword": keyword,
            "score": score,
            "reason": reason,
        })

    vocabulary = {
        "schemaVersion": 1,
        "keywordGroups": normalized_groups,
        "tagRules": normalized_tag_rules,
        "relationNameReplacements": normalized_replacements,
        "relationshipKeywords": _string_list(
            payload.get("relationshipKeywords"),
            label="领域词汇 relationshipKeywords",
        ),
        "relationshipCandidateTags": _string_list(
            payload.get("relationshipCandidateTags"),
            label="领域词汇 relationshipCandidateTags",
        ),
        "relationshipAffinityRules": normalized_affinity_rules,
    }
    if "fieldEquivalences" in payload:
        try:
            vocabulary["fieldEquivalences"] = validate_equivalence_rules(payload["fieldEquivalences"])
        except ValueError as error:
            raise WebAgentDomainPackError(f"领域词汇 fieldEquivalences 无效：{error}") from error
    return vocabulary


def _validate_atomic_pack_files(pack_dir: Path) -> None:
    expected = {"manifest.json", *RESOURCE_FILES.values()}
    actual = {item.name for item in pack_dir.iterdir()}
    missing = sorted(expected - actual)
    unexpected = sorted(actual - expected)
    if missing:
        raise WebAgentDomainPackError(f"领域增强包缺少原子资源：{', '.join(missing)}")
    if unexpected:
        raise WebAgentDomainPackError(f"领域增强包包含合同外文件：{', '.join(unexpected)}")


def _validate_provider_snapshot_contract(
    snapshot: Any,
    *,
    provider: WebAgentDomainPackProvider,
    scope: WebAgentDomainPackScope,
    requested_key: str = "",
) -> dict[str, Any]:
    if not isinstance(snapshot, dict):
        raise WebAgentDomainPackError(
            f"领域增强包 Provider {provider.provider_key} 返回了无效快照",
            code="DOMAIN_PACK_PROVIDER_INVALID",
        )
    if set(snapshot) != PACK_SNAPSHOT_FIELDS:
        raise WebAgentDomainPackError(
            f"领域增强包 Provider {provider.provider_key} 返回的快照字段不完整或包含未知字段",
            code="DOMAIN_PACK_PROVIDER_INVALID",
        )
    normalized = deepcopy(snapshot)
    if normalized.get("snapshotSchema") != DOMAIN_PACK_SNAPSHOT_SCHEMA:
        raise WebAgentDomainPackError(
            f"领域增强包 Provider {provider.provider_key} 返回的快照 schema 无效",
            code="DOMAIN_PACK_PROVIDER_INVALID",
        )
    expected_scope = scope.public()
    if normalized.get("scope") != expected_scope:
        raise WebAgentDomainPackError(
            f"领域增强包 Provider {provider.provider_key} 返回的快照作用域与请求不一致",
            code="DOMAIN_PACK_PROVIDER_SCOPE_MISMATCH",
        )
    expected_scope_digest = canonical_resource_digest({
        "schema": "abcd-web-agent-domain-pack-scope/v1",
        "scope": expected_scope,
    })
    if normalized.get("scopeDigest") != expected_scope_digest:
        raise WebAgentDomainPackError(
            f"领域增强包 Provider {provider.provider_key} 返回的快照作用域摘要无效",
            code="DOMAIN_PACK_PROVIDER_SCOPE_MISMATCH",
        )
    pack_key = normalize_web_agent_domain_pack_key(normalized.get("packKey"))
    if (
        pack_key == NO_DOMAIN_PACK
        or not PACK_KEY_PATTERN.fullmatch(pack_key)
        or (requested_key and pack_key != requested_key)
    ):
        raise WebAgentDomainPackError(
            f"领域增强包 Provider {provider.provider_key} 返回了错误的 packKey：{pack_key}",
            code="DOMAIN_PACK_PROVIDER_INVALID",
        )
    if str(normalized.get("providerKey") or "") != provider.provider_key:
        raise WebAgentDomainPackError(
            f"领域增强包 {pack_key} 的 providerKey 与来源不一致",
            code="DOMAIN_PACK_PROVIDER_INVALID",
        )
    if str(normalized.get("sourceType") or "") != provider.source_type:
        raise WebAgentDomainPackError(
            f"领域增强包 {pack_key} 的 sourceType 与来源不一致",
            code="DOMAIN_PACK_PROVIDER_INVALID",
        )
    if type(normalized.get("readOnly")) is not bool or normalized["readOnly"] != provider.read_only:
        raise WebAgentDomainPackError(
            f"领域增强包 {pack_key} 的 readOnly 与来源不一致",
            code="DOMAIN_PACK_PROVIDER_INVALID",
        )
    name = str(normalized.get("name") or "").strip()
    version = str(normalized.get("version") or "").strip()
    description = str(normalized.get("description") or "").strip()
    sort_value = normalized.get("sort")
    revision = normalized.get("revision")
    capabilities = normalized.get("capabilities")
    if (
        not name
        or len(name) > 120
        or not SEMVER_PATTERN.fullmatch(version)
        or len(description) > 1000
        or type(sort_value) is not int
        or sort_value < 0
        or sort_value > 10000
        or not isinstance(capabilities, list)
        or capabilities != sorted(set(capabilities))
        or any(
            not isinstance(item, str)
            or item not in SUPPORTED_CAPABILITIES
            or not PACK_KEY_PATTERN.fullmatch(item)
            for item in capabilities
        )
        or isinstance(revision, bool)
        or not isinstance(revision, (str, int))
        or not str(revision).strip()
    ):
        raise WebAgentDomainPackError(
            f"领域增强包 {pack_key} 的基础元数据无效",
            code="DOMAIN_PACK_PROVIDER_INVALID",
        )

    normalized["packKey"] = pack_key
    normalized["name"] = name
    normalized["version"] = version
    normalized["description"] = description
    normalized["capabilities"] = list(capabilities)
    normalized["vocabulary"] = _validate_vocabulary(normalized["vocabulary"])
    guidance = normalized.get("guidance")
    if not isinstance(guidance, str) or not guidance.strip() or len(guidance.encode("utf-8")) > MAX_GUIDANCE_BYTES:
        raise WebAgentDomainPackError(
            f"领域增强包 {pack_key} 的 guidance 无效",
            code="DOMAIN_PACK_PROVIDER_INVALID",
        )
    normalized["guidance"] = guidance.strip()
    try:
        normalized.update(validate_recipe_resources({
            key: normalized[key]
            for key in ("entities", "metrics", "relationshipRecipes", "analysisRecipes")
        }))
    except DomainRecipeError as error:
        raise WebAgentDomainPackError(
            str(error),
            code="DOMAIN_PACK_PROVIDER_INVALID",
        ) from error
    for resource_key in ("metrics", "relationshipRecipes", "analysisRecipes"):
        list_key = resource_key
        for recipe in normalized[resource_key].get(list_key, []):
            capability = str(recipe.get("capability") or "")
            if capability and capability not in capabilities:
                recipe_key = (
                    recipe.get("metricKey")
                    or recipe.get("recipeKey")
                    or recipe.get("analysisKey")
                )
                raise WebAgentDomainPackError(
                    f"领域增强包配方 {recipe_key} 引用未声明 capability：{capability}",
                    code="DOMAIN_PACK_PROVIDER_INVALID",
                )

    expected_manifest_digest = canonical_resource_digest({
        "schemaVersion": 1,
        "packKey": pack_key,
        "name": name,
        "version": version,
        "description": description,
        "sort": sort_value,
        "capabilities": capabilities,
        "resources": dict(RESOURCE_FILES),
    })
    expected_resource_digests = {
        resource_key: (
            f"sha256:{hashlib.sha256(normalized[resource_key].encode('utf-8')).hexdigest()}"
            if isinstance(normalized[resource_key], str)
            else canonical_resource_digest(normalized[resource_key])
        )
        for resource_key in RESOURCE_FILES
    }
    expected_resource_digest = canonical_resource_digest(expected_resource_digests)
    expected_pack_digest = canonical_resource_digest({
        "manifestDigest": expected_manifest_digest,
        "resourceDigests": expected_resource_digests,
    })
    if (
        normalized.get("manifestDigest") != expected_manifest_digest
        or normalized.get("resourceDigests") != expected_resource_digests
        or normalized.get("resourceDigest") != expected_resource_digest
        or normalized.get("packDigest") != expected_pack_digest
    ):
        raise WebAgentDomainPackError(
            f"领域增强包 {pack_key} 的摘要合同无效",
            code="DOMAIN_PACK_PROVIDER_INVALID",
        )
    return normalized


def _validate_provider_diagnostics(
    value: Any,
    *,
    provider: WebAgentDomainPackProvider,
) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        raise WebAgentDomainPackError(
            f"领域增强包 Provider {provider.provider_key} 返回了无效诊断",
            code="DOMAIN_PACK_PROVIDER_INVALID",
        )
    diagnostics: list[dict[str, Any]] = []
    for item in value:
        if not isinstance(item, Mapping):
            raise WebAgentDomainPackError(
                f"领域增强包 Provider {provider.provider_key} 返回了无效诊断",
                code="DOMAIN_PACK_PROVIDER_INVALID",
            )
        provider_key = str(item.get("providerKey") or provider.provider_key)
        code = str(item.get("code") or "").strip()
        error = str(item.get("error") or "").strip()
        if provider_key != provider.provider_key or not code or not error:
            raise WebAgentDomainPackError(
                f"领域增强包 Provider {provider.provider_key} 返回了无效诊断",
                code="DOMAIN_PACK_PROVIDER_INVALID",
            )
        diagnostics.append({
            "code": code,
            "providerKey": provider.provider_key,
            "path": str(item.get("path") or ""),
            "error": error,
        })
    return diagnostics


def _load_directory_snapshot(
    pack_dir: Path,
    *,
    provider_key: str,
    source_type: str,
    read_only: bool,
    scope: WebAgentDomainPackScope,
    include_resources: bool,
) -> dict[str, Any]:
    if path_is_symlink_or_junction(pack_dir):
        raise WebAgentDomainPackError("领域增强包目录不能是链接或联接点")
    _validate_atomic_pack_files(pack_dir)
    manifest = _read_json(pack_dir / "manifest.json", max_bytes=MAX_MANIFEST_BYTES)
    unknown_manifest_fields = sorted(set(manifest) - MANIFEST_FIELDS)
    if unknown_manifest_fields:
        raise WebAgentDomainPackError(
            f"领域增强包 manifest 包含未知字段：{', '.join(unknown_manifest_fields)}"
        )
    if type(manifest.get("schemaVersion")) is not int or manifest["schemaVersion"] != 1:
        raise WebAgentDomainPackError("领域增强包 schemaVersion 必须为 1")

    pack_key = normalize_web_agent_domain_pack_key(manifest.get("packKey"))
    if pack_key == NO_DOMAIN_PACK or not PACK_KEY_PATTERN.fullmatch(pack_key):
        raise WebAgentDomainPackError(f"领域增强包键无效：{pack_key}")
    if pack_key != pack_dir.name:
        raise WebAgentDomainPackError(f"领域增强包目录名必须与 packKey 一致：{pack_key}")

    name = str(manifest.get("name") or "").strip()
    version = str(manifest.get("version") or "").strip()
    description = str(manifest.get("description") or "").strip()
    if not name or len(name) > 120:
        raise WebAgentDomainPackError("领域增强包必须声明有效 name")
    if not SEMVER_PATTERN.fullmatch(version):
        raise WebAgentDomainPackError("领域增强包 version 必须是 SemVer")
    if len(description) > 1000:
        raise WebAgentDomainPackError("领域增强包 description 过长")

    capability_values = manifest.get("capabilities")
    if not isinstance(capability_values, list):
        raise WebAgentDomainPackError("领域增强包 capabilities 必须是数组")
    capabilities = sorted({
        str(item).strip().lower()
        for item in capability_values
        if str(item).strip()
    })
    invalid_capabilities = [
        item
        for item in capabilities
        if not PACK_KEY_PATTERN.fullmatch(item) or item not in SUPPORTED_CAPABILITIES
    ]
    if invalid_capabilities:
        raise WebAgentDomainPackError(f"领域增强包 capability 不受支持：{invalid_capabilities[0]}")

    resource_values = manifest.get("resources")
    if not isinstance(resource_values, dict):
        raise WebAgentDomainPackError("领域增强包 resources 必须是对象")
    if set(resource_values) != set(RESOURCE_FILES):
        missing = sorted(set(RESOURCE_FILES) - set(resource_values))
        unknown = sorted(set(resource_values) - set(RESOURCE_FILES))
        details = []
        if missing:
            details.append(f"缺少 {', '.join(missing)}")
        if unknown:
            details.append(f"未知 {', '.join(unknown)}")
        raise WebAgentDomainPackError("领域增强包 resources 必须完整：" + "；".join(details))
    resources = {
        key: str(resource_values.get(key) or "").strip()
        for key in RESOURCE_FILES
    }
    for resource_key, expected_file in RESOURCE_FILES.items():
        if resources[resource_key] != expected_file:
            raise WebAgentDomainPackError(
                f"领域增强包资源 {resource_key} 必须固定为 {expected_file}"
            )
        capability = next(
            (
                capability_key
                for capability_key, mapped_resource in RESOURCE_CAPABILITIES.items()
                if mapped_resource == resource_key
            ),
            "",
        )
        if capability and capability not in capabilities:
            raise WebAgentDomainPackError(
                f"领域增强包资源 {resource_key} 缺少能力声明 {capability}"
            )

    sort_value = manifest.get("sort", 100)
    if type(sort_value) is not int or sort_value < 0 or sort_value > 10000:
        raise WebAgentDomainPackError("领域增强包 sort 必须是 0 到 10000 的整数")

    normalized_manifest = {
        "schemaVersion": 1,
        "packKey": pack_key,
        "name": name,
        "version": version,
        "description": description,
        "sort": sort_value,
        "capabilities": capabilities,
        "resources": resources,
    }
    manifest_digest = canonical_resource_digest(normalized_manifest)
    scope_payload = scope.public()
    loaded: dict[str, Any] = {
        "snapshotSchema": DOMAIN_PACK_SNAPSHOT_SCHEMA,
        "packKey": pack_key,
        "name": name,
        "version": version,
        "description": description,
        "capabilities": capabilities,
        "sort": sort_value,
        "manifestDigest": manifest_digest,
        "providerKey": provider_key,
        "sourceType": source_type,
        "readOnly": read_only,
        "revision": version,
        "scope": scope_payload,
        "scopeDigest": canonical_resource_digest({
            "schema": "abcd-web-agent-domain-pack-scope/v1",
            "scope": scope_payload,
        }),
    }
    if not include_resources:
        return loaded

    resource_digests: dict[str, str] = {}
    for resource_key in (
        "vocabulary",
        "entities",
        "metrics",
        "relationshipRecipes",
        "analysisRecipes",
    ):
        value = _read_json(
            _resource_path(pack_dir, resources[resource_key]),
            max_bytes=MAX_RESOURCE_BYTES,
        )
        loaded[resource_key] = _validate_vocabulary(value) if resource_key == "vocabulary" else value
    guidance = _read_text(
        _resource_path(pack_dir, resources["guidance"]),
        max_bytes=MAX_GUIDANCE_BYTES,
    ).strip()
    if not guidance:
        raise WebAgentDomainPackError("领域增强包 guidance.md 不能为空")
    loaded["guidance"] = guidance

    try:
        loaded.update(validate_recipe_resources({
            key: loaded[key]
            for key in ("entities", "metrics", "relationshipRecipes", "analysisRecipes")
        }))
    except DomainRecipeError as error:
        raise WebAgentDomainPackError(str(error)) from error
    for resource_key, list_key in (
        ("metrics", "metrics"),
        ("relationshipRecipes", "relationshipRecipes"),
        ("analysisRecipes", "analysisRecipes"),
    ):
        for recipe in loaded[resource_key].get(list_key, []):
            capability = str(recipe.get("capability") or "")
            if capability and capability not in capabilities:
                recipe_key = (
                    recipe.get("metricKey")
                    or recipe.get("recipeKey")
                    or recipe.get("analysisKey")
                )
                raise WebAgentDomainPackError(
                    f"领域增强包配方 {recipe_key} 引用未声明 capability：{capability}"
                )

    for resource_key in (*RESOURCE_FILES.keys(),):
        value = loaded.get(resource_key)
        resource_digests[resource_key] = (
            f"sha256:{hashlib.sha256(value.encode('utf-8')).hexdigest()}"
            if isinstance(value, str)
            else canonical_resource_digest(value)
        )
    resource_digest = canonical_resource_digest(resource_digests)
    loaded["resourceDigests"] = resource_digests
    loaded["resourceDigest"] = resource_digest
    loaded["packDigest"] = canonical_resource_digest({
        "manifestDigest": manifest_digest,
        "resourceDigests": resource_digests,
    })
    return loaded


@dataclass(frozen=True)
class DirectoryWebAgentDomainPackProvider:
    root: Path
    provider_key: str
    source_type: str = "builtin"
    read_only: bool = True
    priority: int = 100

    def list_snapshots(
        self,
        scope: WebAgentDomainPackScope,
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        snapshots: list[dict[str, Any]] = []
        diagnostics: list[dict[str, Any]] = []
        if path_is_symlink_or_junction(self.root):
            return snapshots, [{
                "code": "DOMAIN_PACK_PROVIDER_ROOT_REJECTED",
                "providerKey": self.provider_key,
                "path": "",
                "error": "领域增强包 Provider 根目录不能是链接或联接点",
            }]
        if not self.root.is_dir():
            return snapshots, diagnostics
        for pack_dir in sorted(self.root.iterdir(), key=lambda item: item.name):
            if path_is_symlink_or_junction(pack_dir):
                diagnostics.append({
                    "code": "DOMAIN_PACK_LINK_REJECTED",
                    "providerKey": self.provider_key,
                    "path": pack_dir.name,
                    "error": "领域增强包目录不能是链接或联接点",
                })
                continue
            if not pack_dir.is_dir():
                continue
            try:
                snapshots.append(_load_directory_snapshot(
                    pack_dir,
                    provider_key=self.provider_key,
                    source_type=self.source_type,
                    read_only=self.read_only,
                    scope=scope,
                    include_resources=True,
                ))
            except Exception as error:
                diagnostics.append({
                    "code": getattr(error, "code", "DOMAIN_PACK_PROVIDER_FAILED"),
                    "providerKey": self.provider_key,
                    "path": pack_dir.name,
                    "error": str(error),
                })
        return snapshots, diagnostics

    def resolve_snapshot(
        self,
        pack_key: str,
        scope: WebAgentDomainPackScope,
    ) -> dict[str, Any] | None:
        if path_is_symlink_or_junction(self.root):
            raise WebAgentDomainPackError(
                "领域增强包 Provider 根目录不能是链接或联接点",
                code="DOMAIN_PACK_PROVIDER_ROOT_REJECTED",
            )
        pack_dir = self.root / pack_key
        if not pack_dir.is_dir() or path_is_symlink_or_junction(pack_dir):
            return None
        return _load_directory_snapshot(
            pack_dir,
            provider_key=self.provider_key,
            source_type=self.source_type,
            read_only=self.read_only,
            scope=scope,
            include_resources=True,
        )


BUILTIN_WEB_AGENT_DOMAIN_PACK_PROVIDER = DirectoryWebAgentDomainPackProvider(
    root=WEB_AGENT_BUILTIN_DOMAIN_PACKS_ROOT,
    provider_key=WEB_AGENT_BUILTIN_SOURCE_KEY,
)


def configured_web_agent_domain_pack_providers(
    scope: WebAgentDomainPackScope,
) -> tuple[WebAgentDomainPackProvider, ...]:
    """Build the trusted provider set for one explicit WebAgent scope."""
    del scope
    return (BUILTIN_WEB_AGENT_DOMAIN_PACK_PROVIDER,)


def _ordered_providers(
    providers: Sequence[WebAgentDomainPackProvider] | None,
    *,
    scope: WebAgentDomainPackScope,
) -> tuple[WebAgentDomainPackProvider, ...]:
    selected = (
        configured_web_agent_domain_pack_providers(scope)
        if providers is None
        else tuple(providers)
    )
    for provider in selected:
        provider_key = str(getattr(provider, "provider_key", "") or "")
        source_type = str(getattr(provider, "source_type", "") or "")
        priority = getattr(provider, "priority", None)
        if (
            not PACK_KEY_PATTERN.fullmatch(provider_key)
            or not PACK_KEY_PATTERN.fullmatch(source_type)
            or type(getattr(provider, "read_only", None)) is not bool
            or type(priority) is not int
        ):
            raise WebAgentDomainPackError(
                "领域增强包 Provider 合同无效",
                code="DOMAIN_PACK_PROVIDER_INVALID",
            )
    provider_keys = [provider.provider_key for provider in selected]
    if len(provider_keys) != len(set(provider_keys)):
        raise WebAgentDomainPackError(
            "领域增强包 Provider key 重复",
            code="DOMAIN_PACK_PROVIDER_CONFLICT",
        )
    return tuple(sorted(selected, key=lambda provider: (provider.priority, provider.provider_key)))


def list_web_agent_domain_pack_catalog(
    *,
    scope: WebAgentDomainPackScope,
    providers: Sequence[WebAgentDomainPackProvider] | None = None,
) -> dict[str, Any]:
    resolved_scope = scope
    diagnostics: list[dict[str, Any]] = []
    snapshots_by_key: dict[str, dict[str, Any]] = {}
    conflicting_keys: set[str] = set()
    invalid_keys: set[str] = set()
    catalog_blocked = False
    for provider in _ordered_providers(providers, scope=resolved_scope):
        try:
            provider_result = provider.list_snapshots(resolved_scope)
            if (
                not isinstance(provider_result, tuple)
                or len(provider_result) != 2
                or not isinstance(provider_result[0], list)
                or not isinstance(provider_result[1], list)
            ):
                raise WebAgentDomainPackError(
                    f"领域增强包 Provider {provider.provider_key} 返回了无效目录快照",
                    code="DOMAIN_PACK_PROVIDER_INVALID",
                )
            snapshots = provider_result[0]
            provider_diagnostics = _validate_provider_diagnostics(
                provider_result[1],
                provider=provider,
            )
        except Exception as error:
            catalog_blocked = True
            diagnostics.append({
                "code": getattr(error, "code", "DOMAIN_PACK_PROVIDER_FAILED"),
                "providerKey": provider.provider_key,
                "path": "",
                "error": str(error),
            })
            continue
        diagnostics.extend(provider_diagnostics)
        invalid_keys.update(
            str(item.get("path") or "")
            for item in provider_diagnostics
            if str(item.get("path") or "")
        )
        for raw_snapshot in snapshots:
            try:
                snapshot = _validate_provider_snapshot_contract(
                    raw_snapshot,
                    provider=provider,
                    scope=resolved_scope,
                )
            except WebAgentDomainPackError as error:
                pack_key = normalize_web_agent_domain_pack_key(
                    raw_snapshot.get("packKey") if isinstance(raw_snapshot, dict) else ""
                )
                if pack_key != NO_DOMAIN_PACK:
                    invalid_keys.add(pack_key)
                diagnostics.append({
                    "code": error.code,
                    "providerKey": provider.provider_key,
                    "path": pack_key,
                    "error": str(error),
                })
                continue
            pack_key = str(snapshot["packKey"])
            existing = snapshots_by_key.get(pack_key)
            if existing is not None:
                conflicting_keys.add(pack_key)
                diagnostics.append({
                    "code": "DOMAIN_PACK_KEY_CONFLICT",
                    "providerKey": provider.provider_key,
                    "path": pack_key,
                    "error": (
                        f"领域增强包键 {pack_key} 同时由 "
                        f"{existing.get('providerKey')} 与 {provider.provider_key} 提供"
                    ),
                })
                continue
            snapshots_by_key[pack_key] = snapshot
    if catalog_blocked:
        snapshots_by_key.clear()
    for pack_key in conflicting_keys | invalid_keys:
        snapshots_by_key.pop(pack_key, None)
    packs = [
        {field: snapshot.get(field) for field in PACK_SUMMARY_FIELDS}
        for snapshot in snapshots_by_key.values()
    ]
    packs.sort(key=lambda item: (
        int(item.get("sort") or 100),
        str(item.get("name") or ""),
        str(item.get("packKey") or ""),
    ))
    return {
        "scope": resolved_scope.public(),
        "packs": packs,
        "diagnostics": diagnostics,
    }


def resolve_web_agent_domain_pack(
    pack_key: Any,
    *,
    scope: WebAgentDomainPackScope,
    providers: Sequence[WebAgentDomainPackProvider] | None = None,
) -> WebAgentDomainPackResolution:
    normalized_key = normalize_web_agent_domain_pack_key(pack_key)
    if normalized_key == NO_DOMAIN_PACK:
        return WebAgentDomainPackResolution(normalized_key, "none", None)
    if not PACK_KEY_PATTERN.fullmatch(normalized_key):
        return WebAgentDomainPackResolution(
            normalized_key,
            "invalid",
            None,
            ({
                "code": "DOMAIN_PACK_KEY_INVALID",
                "path": normalized_key,
                "error": f"领域增强包键无效：{normalized_key}",
            },),
        )
    resolved_scope = scope
    matches: list[dict[str, Any]] = []
    diagnostics: list[dict[str, Any]] = []
    failed_provider_keys: list[str] = []
    for provider in _ordered_providers(providers, scope=resolved_scope):
        try:
            raw_snapshot = provider.resolve_snapshot(normalized_key, resolved_scope)
            snapshot = (
                _validate_provider_snapshot_contract(
                    raw_snapshot,
                    provider=provider,
                    scope=resolved_scope,
                    requested_key=normalized_key,
                )
                if raw_snapshot is not None
                else None
            )
        except Exception as error:
            failed_provider_keys.append(provider.provider_key)
            diagnostics.append({
                "code": getattr(error, "code", "DOMAIN_PACK_PROVIDER_FAILED"),
                "providerKey": provider.provider_key,
                "path": normalized_key,
                "error": str(error),
            })
            continue
        if snapshot:
            matches.append(snapshot)
    if len(matches) > 1 or (matches and failed_provider_keys):
        providers_in_conflict = [
            *(str(item.get("providerKey") or "") for item in matches),
            *failed_provider_keys,
        ]
        diagnostics.append({
            "code": "DOMAIN_PACK_KEY_CONFLICT",
            "path": normalized_key,
            "error": (
                f"领域增强包键 {normalized_key} 由多个 Provider 提供："
                + ", ".join(providers_in_conflict)
            ),
        })
        return WebAgentDomainPackResolution(
            normalized_key,
            "conflict",
            None,
            tuple(diagnostics),
        )
    if matches:
        return WebAgentDomainPackResolution(
            normalized_key,
            "active",
            matches[0],
            tuple(diagnostics),
        )
    status = "invalid" if diagnostics else "missing"
    if not diagnostics:
        diagnostics.append({
            "code": "DOMAIN_PACK_NOT_FOUND",
            "path": normalized_key,
            "error": f"领域增强包不存在：{normalized_key}",
        })
    return WebAgentDomainPackResolution(
        normalized_key,
        status,
        None,
        tuple(diagnostics),
    )


def require_web_agent_domain_pack(
    pack_key: Any,
    *,
    scope: WebAgentDomainPackScope,
    providers: Sequence[WebAgentDomainPackProvider] | None = None,
) -> dict[str, Any] | None:
    resolution = resolve_web_agent_domain_pack(
        pack_key,
        scope=scope,
        providers=providers,
    )
    if resolution.status == "none":
        return None
    if resolution.status != "active" or not resolution.snapshot:
        detail = resolution.diagnostics[0]["error"] if resolution.diagnostics else "领域增强包不可用"
        raise WebAgentDomainPackUnavailable(
            str(detail),
            code=f"DOMAIN_PACK_{resolution.status.upper()}",
        )
    return resolution.snapshot
