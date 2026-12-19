from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from copy import deepcopy
from dataclasses import dataclass
from typing import Any, Iterator, Mapping, Sequence, TypedDict, cast

from web_agent.domain_packs import (
    NO_DOMAIN_PACK,
    WebAgentDomainPackProvider,
    WebAgentDomainPackScope,
    normalize_web_agent_domain_pack_key,
    require_web_agent_domain_pack,
    resolve_web_agent_domain_pack,
)
from web_agent.resources import (
    WEB_AGENT_CONTEXT_SCHEMA,
    WEB_AGENT_IDENTITY,
    canonical_resource_digest,
    web_agent_core_semantic_receipt,
)


class WebAgentContextReceipt(TypedDict):
    schema: str
    agentIdentity: str
    contextDigest: str
    scope: dict[str, str]
    coreSemantics: dict[str, Any]
    domainPack: dict[str, Any] | None


@dataclass(frozen=True)
class ResolvedWebAgentContext:
    receipt: WebAgentContextReceipt
    domain_pack: dict[str, Any] | None


_ACTIVE_WEB_AGENT_CONTEXT: ContextVar[ResolvedWebAgentContext | None] = ContextVar(
    "active_web_agent_context",
    default=None,
)


def _domain_pack_receipt(pack: dict[str, Any] | None) -> dict[str, Any] | None:
    if not pack:
        return None
    return {
        "snapshotSchema": str(pack.get("snapshotSchema") or ""),
        "providerKey": str(pack.get("providerKey") or ""),
        "sourceType": str(pack.get("sourceType") or ""),
        "readOnly": bool(pack.get("readOnly")),
        "scope": deepcopy(pack.get("scope") if isinstance(pack.get("scope"), Mapping) else {}),
        "scopeDigest": str(pack.get("scopeDigest") or ""),
        "packKey": str(pack.get("packKey") or ""),
        "name": str(pack.get("name") or ""),
        "version": str(pack.get("version") or ""),
        "revision": str(pack.get("revision") or ""),
        "capabilities": sorted({
            str(item)
            for item in pack.get("capabilities") or []
            if str(item)
        }),
        "manifestDigest": str(pack.get("manifestDigest") or ""),
        "resourceDigest": str(pack.get("resourceDigest") or ""),
        "packDigest": str(pack.get("packDigest") or ""),
    }


def build_web_agent_context(
    pack_key: Any = NO_DOMAIN_PACK,
    *,
    user_workspace_key: str,
    workspace_key: str,
    providers: Sequence[WebAgentDomainPackProvider] | None = None,
) -> ResolvedWebAgentContext:
    scope = WebAgentDomainPackScope(
        user_workspace_key=str(user_workspace_key),
        workspace_key=str(workspace_key),
    )
    normalized_key = normalize_web_agent_domain_pack_key(pack_key)
    pack = require_web_agent_domain_pack(
        normalized_key,
        scope=scope,
        providers=providers,
    )
    return _build_context_from_pack(scope, pack)


def _build_context_from_pack(
    scope: WebAgentDomainPackScope, pack: dict[str, Any] | None,
) -> ResolvedWebAgentContext:
    core_semantics = web_agent_core_semantic_receipt()
    domain_pack = _domain_pack_receipt(pack)
    digest_payload = {
        "schema": WEB_AGENT_CONTEXT_SCHEMA,
        "agentIdentity": WEB_AGENT_IDENTITY,
        "scope": scope.public(),
        "coreSemantics": core_semantics,
        "domainPack": domain_pack,
    }
    receipt: WebAgentContextReceipt = {
        **digest_payload,
        "contextDigest": canonical_resource_digest(digest_payload),
    }
    return ResolvedWebAgentContext(
        receipt=deepcopy(receipt),
        domain_pack=deepcopy(pack) if pack else None,
    )


def build_web_agent_context_receipt(
    pack_key: Any = NO_DOMAIN_PACK,
    *,
    user_workspace_key: str,
    workspace_key: str,
    providers: Sequence[WebAgentDomainPackProvider] | None = None,
) -> WebAgentContextReceipt:
    return deepcopy(build_web_agent_context(
        pack_key,
        user_workspace_key=user_workspace_key,
        workspace_key=workspace_key,
        providers=providers,
    ).receipt)


def validate_web_agent_context_receipt(value: Any) -> WebAgentContextReceipt:
    if not isinstance(value, Mapping):
        raise ValueError("WebAgent 上下文回执必须是对象")
    if set(value) != {
        "schema",
        "agentIdentity",
        "contextDigest",
        "scope",
        "coreSemantics",
        "domainPack",
    }:
        raise ValueError("WebAgent 上下文回执字段不完整或包含未知字段")
    if value.get("schema") != WEB_AGENT_CONTEXT_SCHEMA:
        raise ValueError("WebAgent 上下文回执 schema 无效")
    if value.get("agentIdentity") != WEB_AGENT_IDENTITY:
        raise ValueError("WebAgent 上下文回执身份无效")
    scope = value.get("scope")
    core_semantics = value.get("coreSemantics")
    domain_pack = value.get("domainPack")
    if (
        not isinstance(scope, Mapping)
        or set(scope) != {"userWorkspaceKey", "workspaceKey"}
        or any(
            not isinstance(scope.get(key), str) or not str(scope.get(key)).strip()
            for key in ("userWorkspaceKey", "workspaceKey")
        )
        or any(str(scope.get(key)) != str(scope.get(key)).strip() for key in ("userWorkspaceKey", "workspaceKey"))
        or not isinstance(core_semantics, Mapping)
        or (domain_pack is not None and not isinstance(domain_pack, Mapping))
    ):
        raise ValueError("WebAgent 上下文回执内容无效")
    if isinstance(domain_pack, Mapping):
        expected_scope_digest = canonical_resource_digest({
            "schema": "abcd-web-agent-domain-pack-scope/v1",
            "scope": dict(scope),
        })
        if (
            domain_pack.get("scope") != dict(scope)
            or domain_pack.get("scopeDigest") != expected_scope_digest
        ):
            raise ValueError("WebAgent 上下文回执中的领域包作用域无效")
    normalized = deepcopy(dict(value))
    digest_payload = {
        "schema": normalized["schema"],
        "agentIdentity": normalized["agentIdentity"],
        "scope": normalized["scope"],
        "coreSemantics": normalized["coreSemantics"],
        "domainPack": normalized["domainPack"],
    }
    if normalized.get("contextDigest") != canonical_resource_digest(digest_payload):
        raise ValueError("WebAgent 上下文回执摘要无效")
    return cast(WebAgentContextReceipt, normalized)


@contextmanager
def activate_web_agent_context(
    pack_key: Any = NO_DOMAIN_PACK,
    *,
    user_workspace_key: str,
    workspace_key: str,
    providers: Sequence[WebAgentDomainPackProvider] | None = None,
    expected_context_digest: str = "",
) -> Iterator[WebAgentContextReceipt]:
    resolved = build_web_agent_context(
        pack_key,
        user_workspace_key=user_workspace_key,
        workspace_key=workspace_key,
        providers=providers,
    )
    with _use_web_agent_context(resolved, expected_context_digest) as receipt:
        yield receipt


@contextmanager
def activate_configured_web_agent_context(
    pack_key: Any, *, user_workspace_key: str, workspace_key: str,
) -> Iterator[WebAgentContextReceipt]:
    """Use the available configured pack for the explicit workspace scope."""
    scope = WebAgentDomainPackScope(user_workspace_key, workspace_key)
    resolution = resolve_web_agent_domain_pack(pack_key, scope=scope)
    pack = resolution.snapshot if resolution.status == "active" else None
    with _use_web_agent_context(_build_context_from_pack(scope, pack)) as receipt:
        yield receipt


@contextmanager
def _use_web_agent_context(
    resolved: ResolvedWebAgentContext, expected_context_digest: str = "",
) -> Iterator[WebAgentContextReceipt]:
    expected_digest = str(expected_context_digest or "").strip()
    actual_digest = resolved.receipt["contextDigest"]
    if expected_digest and expected_digest != actual_digest:
        raise ValueError(
            "WebAgent 上下文已变化：提交时与执行时的公共语义或领域包摘要不一致"
        )
    token = _ACTIVE_WEB_AGENT_CONTEXT.set(resolved)
    try:
        yield deepcopy(resolved.receipt)
    finally:
        _ACTIVE_WEB_AGENT_CONTEXT.reset(token)


@contextmanager
def activate_web_agent_context_receipt(
    value: Any,
    *,
    providers: Sequence[WebAgentDomainPackProvider] | None = None,
) -> Iterator[WebAgentContextReceipt]:
    receipt = validate_web_agent_context_receipt(value)
    scope = receipt["scope"]
    domain_pack = receipt["domainPack"]
    pack_key = (
        str(domain_pack.get("packKey") or NO_DOMAIN_PACK)
        if isinstance(domain_pack, Mapping)
        else NO_DOMAIN_PACK
    )
    with activate_web_agent_context(
        pack_key,
        user_workspace_key=scope["userWorkspaceKey"],
        workspace_key=scope["workspaceKey"],
        providers=providers,
        expected_context_digest=receipt["contextDigest"],
    ) as active_receipt:
        yield active_receipt


def current_web_agent_context_identity() -> tuple[str, str, str] | None:
    """Immutable identity for a request-local lookup, never an authorization."""
    active = _ACTIVE_WEB_AGENT_CONTEXT.get()
    if active is None:
        return None
    scope = active.receipt["scope"]
    return scope["userWorkspaceKey"], scope["workspaceKey"], active.receipt["contextDigest"]


def current_web_agent_context_receipt() -> WebAgentContextReceipt | None:
    active = _ACTIVE_WEB_AGENT_CONTEXT.get()
    return deepcopy(active.receipt) if active else None


def current_web_agent_domain_pack() -> dict[str, Any] | None:
    active = _ACTIVE_WEB_AGENT_CONTEXT.get()
    return deepcopy(active.domain_pack) if active and active.domain_pack else None


def current_web_agent_domain_pack_key() -> str | None:
    active = _ACTIVE_WEB_AGENT_CONTEXT.get()
    if not active:
        return None
    domain_pack = active.receipt.get("domainPack")
    return str(domain_pack.get("packKey") or "") if domain_pack else NO_DOMAIN_PACK


def web_agent_has_capability(capability: str) -> bool:
    active = _ACTIVE_WEB_AGENT_CONTEXT.get()
    pack = active.domain_pack if active else None
    requested = str(capability or "").strip().lower()
    return bool(requested and pack and requested in pack.get("capabilities", []))


def build_web_agent_prompt_context() -> dict[str, Any]:
    active = _ACTIVE_WEB_AGENT_CONTEXT.get()
    if not active or not active.domain_pack:
        return {}
    pack = active.domain_pack
    return deepcopy({
        "packKey": pack["packKey"],
        "name": pack["name"],
        "version": pack["version"],
        "providerKey": pack.get("providerKey", ""),
        "sourceType": pack.get("sourceType", ""),
        "capabilities": list(pack.get("capabilities") or []),
        "manifestDigest": pack.get("manifestDigest", ""),
        "resourceDigest": pack.get("resourceDigest", ""),
        "packDigest": pack.get("packDigest", ""),
        "contextDigest": active.receipt["contextDigest"],
        "guidance": pack.get("guidance", ""),
        "entities": [
            {
                "entityKey": entity.get("entityKey"),
                "name": entity.get("name"),
                "grain": entity.get("grain"),
                "roles": [
                    {"roleKey": role.get("roleKey"), "name": role.get("name")}
                    for role in entity.get("roles", [])
                    if isinstance(role, dict)
                ],
            }
            for entity in (pack.get("entities") or {}).get("entities", [])
            if isinstance(entity, dict)
        ],
        "metrics": [
            {
                "metricKey": metric.get("metricKey"),
                "name": metric.get("name"),
                "recipeKind": metric.get("recipeKind"),
                "description": metric.get("description"),
            }
            for metric in (pack.get("metrics") or {}).get("metrics", [])
            if isinstance(metric, dict)
        ],
        "relationshipRecipes": [
            {"recipeKey": recipe.get("recipeKey"), "name": recipe.get("name")}
            for recipe in (pack.get("relationshipRecipes") or {}).get(
                "relationshipRecipes",
                [],
            )
            if isinstance(recipe, dict)
        ],
        "analysisRecipes": [
            {
                "analysisKey": recipe.get("analysisKey"),
                "name": recipe.get("name"),
                "kind": recipe.get("kind"),
            }
            for recipe in (pack.get("analysisRecipes") or {}).get(
                "analysisRecipes",
                [],
            )
            if isinstance(recipe, dict)
        ],
    })


def web_agent_domain_provenance(
    resource_type: str = "",
    recipe_key: str = "",
    capability: str = "",
) -> dict[str, Any]:
    active = _ACTIVE_WEB_AGENT_CONTEXT.get()
    if not active or not active.domain_pack:
        return {}
    pack = active.domain_pack
    normalized_resource_type = str(resource_type or "").strip()
    provenance = {
        "schemaVersion": 1,
        "packKey": str(pack.get("packKey") or ""),
        "packName": str(pack.get("name") or ""),
        "packVersion": str(pack.get("version") or ""),
        "providerKey": str(pack.get("providerKey") or ""),
        "sourceType": str(pack.get("sourceType") or ""),
        "contextDigest": str(active.receipt.get("contextDigest") or ""),
        "packDigest": str(pack.get("packDigest") or ""),
        "resourceDigest": str(pack.get("resourceDigest") or ""),
    }
    if normalized_resource_type:
        provenance["resourceType"] = normalized_resource_type
        provenance["resourceDigest"] = str(
            (pack.get("resourceDigests") or {}).get(normalized_resource_type)
            or provenance["resourceDigest"]
        )
    if recipe_key:
        provenance["recipeKey"] = str(recipe_key)
    if capability:
        provenance["capability"] = str(capability)
    return provenance
