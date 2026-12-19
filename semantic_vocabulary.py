from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from functools import lru_cache
from types import MappingProxyType
from typing import Any, Mapping

from web_agent.context import (
    current_web_agent_context_receipt,
    current_web_agent_context_identity,
    current_web_agent_domain_pack,
    current_web_agent_domain_pack_key,
)
from web_agent.domain_packs import NO_DOMAIN_PACK
from web_agent.resources import (
    WEB_AGENT_CORE_VOCABULARY_PATH,
    canonical_resource_digest,
    load_web_agent_core_semantic_vocabulary,
)


VOCABULARY_PATH = WEB_AGENT_CORE_VOCABULARY_PATH
_SEMANTIC_VOCABULARY_CACHE: ContextVar[
    tuple[tuple[Any, ...], Mapping[str, Any]] | None
] = ContextVar("semantic_vocabulary_cache", default=None)


def _freeze(value: Any) -> Any:
    if isinstance(value, Mapping):
        return MappingProxyType({str(key): _freeze(item) for key, item in value.items()})
    if isinstance(value, (list, tuple)):
        return tuple(_freeze(item) for item in value)
    return value


def _copy_mutable(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(key): _copy_mutable(item) for key, item in value.items()}
    if isinstance(value, tuple):
        return [_copy_mutable(item) for item in value]
    return value


def _trusted_resource_signature() -> tuple[Any, ...]:
    try:
        stat = VOCABULARY_PATH.stat()
    except OSError:
        return (str(VOCABULARY_PATH.resolve()), "unavailable")
    return (
        str(VOCABULARY_PATH.resolve()),
        int(stat.st_mtime_ns),
        int(getattr(stat, "st_ctime_ns", 0)),
        int(stat.st_size),
    )


@lru_cache(maxsize=8)
def _load_core_vocabulary_snapshot(
    resource_signature: tuple[Any, ...],
) -> tuple[str, Mapping[str, Any]]:
    del resource_signature
    payload = load_web_agent_core_semantic_vocabulary()
    return canonical_resource_digest(payload), _freeze(payload)


def _string_list(value: Any) -> list[str]:
    if not isinstance(value, (list, tuple)):
        return []
    return [str(item).strip() for item in value if str(item).strip()]


def _merge_unique(target: list[str], values: Any) -> None:
    for value in _string_list(values):
        if value not in target:
            target.append(value)


def _merge_vocabulary_layers(
    base: Mapping[str, Any],
    profile_name: str | None,
    profile: Mapping[str, Any] | None,
) -> Mapping[str, Any]:
    merged: dict[str, Any] = {
        "activeProfiles": [],
        "keywordGroups": {},
        "tagRules": [],
        "relationNameReplacements": {},
        "relationshipKeywords": [],
        "relationshipCandidateTags": [],
        "relationshipAffinityRules": [],
    }
    layers = [base]
    if profile_name:
        if not isinstance(profile, Mapping):
            raise ValueError(f"未知或无效的语义词汇包：{profile_name}")
        merged["activeProfiles"].append(profile_name)
        layers.append(profile)

    seen_rules: set[tuple[str, str]] = set()
    for layer in layers:
        keyword_groups = (
            layer.get("keywordGroups")
            if isinstance(layer.get("keywordGroups"), Mapping)
            else {}
        )
        for group, values in keyword_groups.items():
            target = merged["keywordGroups"].setdefault(str(group), [])
            _merge_unique(target, values)
        for rule in layer.get("tagRules") or []:
            if not isinstance(rule, Mapping):
                continue
            keyword = str(rule.get("keyword") or "").strip()
            tag = str(rule.get("tag") or "").strip()
            if not keyword or not tag or (keyword, tag) in seen_rules:
                continue
            seen_rules.add((keyword, tag))
            merged["tagRules"].append({**rule, "keyword": keyword, "tag": tag})
        replacements = layer.get("relationNameReplacements")
        if isinstance(replacements, Mapping):
            merged["relationNameReplacements"].update({
                str(source): str(target)
                for source, target in replacements.items()
                if str(source)
            })
        _merge_unique(merged["relationshipKeywords"], layer.get("relationshipKeywords"))
        _merge_unique(merged["relationshipCandidateTags"], layer.get("relationshipCandidateTags"))
        for rule in layer.get("relationshipAffinityRules") or []:
            if not isinstance(rule, Mapping):
                continue
            keyword = str(rule.get("keyword") or "").strip()
            if not keyword or any(item.get("keyword") == keyword for item in merged["relationshipAffinityRules"]):
                continue
            merged["relationshipAffinityRules"].append(dict(rule))
    return _freeze(merged)


_PLAN_SNAPSHOT: ContextVar[tuple | None] = ContextVar("plan_vocabulary_snapshot", default=None)


@contextmanager
def planning_vocabulary_snapshot():
    """Resolve the immutable vocabulary once. Nested workspace changes never inherit it."""
    vocabulary = _resolve_vocabulary()
    signature = _trusted_resource_signature()
    cached = _SEMANTIC_VOCABULARY_CACHE.get()
    if not cached or cached[0][0] != signature:
        raise ValueError("语义资源更新中，请重新分析")
    token = _PLAN_SNAPSHOT.set((current_web_agent_context_identity(), vocabulary))
    try:
        yield
        if _trusted_resource_signature() != signature:
            raise ValueError("语义资源已变化，请重新分析")
    finally:
        _PLAN_SNAPSHOT.reset(token)


def _current_semantic_vocabulary() -> Mapping[str, Any]:
    pinned = _PLAN_SNAPSHOT.get()
    if pinned is not None and pinned[0] == current_web_agent_context_identity():
        return pinned[1]
    return _resolve_vocabulary()


def _resolve_vocabulary() -> Mapping[str, Any]:
    while True:
        resource_signature = _trusted_resource_signature()
        core_digest, payload = _load_core_vocabulary_snapshot(resource_signature)
        if resource_signature == _trusted_resource_signature():
            break
        _load_core_vocabulary_snapshot.cache_clear()

    base = payload.get("base") if isinstance(payload.get("base"), Mapping) else {}
    receipt = current_web_agent_context_receipt()
    scope = receipt.get("scope") if receipt and isinstance(receipt.get("scope"), Mapping) else {}
    domain_receipt = (
        receipt.get("domainPack")
        if receipt and isinstance(receipt.get("domainPack"), Mapping)
        else {}
    )
    active_pack_key = current_web_agent_domain_pack_key()
    profile_name = (
        active_pack_key
        if active_pack_key is not None and active_pack_key != NO_DOMAIN_PACK
        else None
    )
    cache_key = (
        resource_signature,
        core_digest,
        str(receipt.get("contextDigest") or "") if receipt else "",
        str(scope.get("userWorkspaceKey") or ""),
        str(scope.get("workspaceKey") or ""),
        str(profile_name or NO_DOMAIN_PACK),
        str(domain_receipt.get("scopeDigest") or ""),
        str(domain_receipt.get("resourceDigest") or ""),
        str(domain_receipt.get("packDigest") or ""),
    )
    cached = _SEMANTIC_VOCABULARY_CACHE.get()
    if cached and cached[0] == cache_key:
        return cached[1]

    profile: Mapping[str, Any] | None = None
    if profile_name:
        pack = current_web_agent_domain_pack()
        profile_value = (
            pack.get("vocabulary")
            if pack and "semantic-vocabulary" in pack.get("capabilities", [])
            else None
        )
        profile = profile_value if isinstance(profile_value, Mapping) else None
    merged = _merge_vocabulary_layers(base, profile_name, profile)
    _SEMANTIC_VOCABULARY_CACHE.set((cache_key, merged))
    return merged


def load_semantic_vocabulary() -> dict[str, Any]:
    return _copy_mutable(_current_semantic_vocabulary())


def semantic_keywords(group: str) -> tuple[str, ...]:
    groups = _current_semantic_vocabulary().get("keywordGroups") or {}
    return tuple(_string_list(groups.get(group)))


def semantic_tag_rules() -> tuple[dict[str, Any], ...]:
    return tuple(dict(rule) for rule in _current_semantic_vocabulary().get("tagRules") or [])


def relation_name_replacements() -> dict[str, str]:
    return dict(_current_semantic_vocabulary().get("relationNameReplacements") or {})


def relationship_shared_keywords() -> tuple[str, ...]:
    return tuple(_string_list(_current_semantic_vocabulary().get("relationshipKeywords")))


def relationship_candidate_tags() -> tuple[str, ...]:
    return tuple(_string_list(_current_semantic_vocabulary().get("relationshipCandidateTags")))


def relationship_affinity_rules() -> tuple[dict[str, Any], ...]:
    return tuple(dict(item) for item in _current_semantic_vocabulary().get("relationshipAffinityRules") or [])
