from __future__ import annotations

import hashlib
import hmac
import json
import mimetypes
import re
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass
from datetime import datetime
from importlib.metadata import entry_points
from pathlib import Path
from urllib.parse import urlsplit
from typing import Annotated, Any, Callable

from pydantic import BaseModel, ConfigDict, Field, StrictInt, StrictStr

from perf_benchmark.core.errors import ProfilePreparationError
from perf_benchmark.core.models import (
    AudioInput,
    ChatInput,
    CompletionInput,
    EmbeddingInput,
    Message,
    RerankInput,
    TextPart,
)
from perf_benchmark.datasets.preparation import (
    CanonicalInputKind,
    CanonicalWorkloadRecord,
    HistoricalTokenUsage,
    MediaLocator,
)
from perf_benchmark.datasets.preparation.profile_contract import (
    ProfileInputBatch,
    ProfileNormalizationResult,
    ProfileNormalizer,
    canonical_result,
    source_values,
)


PROFILE_ENTRY_POINT_GROUP = "perf_benchmark.dataset_profiles"
_PROFILE_IDENTITY_PART = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")


class EmptyProfileSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class ProductionTraceSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    body_allowlist: tuple[StrictStr, ...] = ()
    header_allowlist: tuple[StrictStr, ...] = ()
    max_record_bytes: Annotated[StrictInt, Field(gt=0)] = 1024 * 1024
    hmac_key: Annotated[StrictStr, Field(min_length=1)]


@dataclass(frozen=True, slots=True)
class ProfileCapabilities:
    input_kinds: tuple[CanonicalInputKind, ...]
    unit_kinds: tuple[str, ...]
    media_kinds: tuple[str, ...] = ()
    allows_rejections: bool = False
    tokenizer_required: bool = False
    tokenizer_supported: bool = False

    def __post_init__(self) -> None:
        input_kinds = tuple(self.input_kinds)
        unit_kinds = tuple(self.unit_kinds)
        media_kinds = tuple(self.media_kinds)
        if not input_kinds:
            raise ValueError("Profile capability input kind must not be empty")
        if any(not isinstance(value, CanonicalInputKind) for value in input_kinds):
            raise TypeError("Profile capability input kind must use CanonicalInputKind")
        if not unit_kinds or any(value not in {"independent", "session"} for value in unit_kinds):
            raise ValueError("Profile capability unit kind is invalid")
        if any(value not in {"image", "audio", "video"} for value in media_kinds):
            raise ValueError("Profile capability media kind is invalid")
        if any(
            len(values) != len(set(values))
            for values in (input_kinds, unit_kinds, media_kinds)
        ):
            raise ValueError("Profile capabilities must not contain duplicate values")
        if any(
            not isinstance(value, bool)
            for value in (
                self.allows_rejections,
                self.tokenizer_required,
                self.tokenizer_supported,
            )
        ):
            raise TypeError("Profile capability flags must be boolean")
        object.__setattr__(self, "input_kinds", input_kinds)
        object.__setattr__(self, "unit_kinds", unit_kinds)
        object.__setattr__(self, "media_kinds", media_kinds)


@dataclass(frozen=True, slots=True)
class ProfileDefinition:
    name: str
    version: str
    capabilities: ProfileCapabilities
    factory: Callable[[Mapping[str, Any]], ProfileNormalizer]
    settings_model: type[BaseModel]
    origin: str = "builtin"

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not isinstance(self.version, str):
            raise TypeError("profile identity must use text")
        if not _PROFILE_IDENTITY_PART.fullmatch(
            self.name
        ) or not _PROFILE_IDENTITY_PART.fullmatch(self.version):
            raise ValueError("profile identity must use stable name and version characters")
        if not isinstance(self.capabilities, ProfileCapabilities):
            raise TypeError("Profile capabilities must use ProfileCapabilities")
        if not callable(self.factory):
            raise TypeError("Profile normalizer factory must be callable")
        if not isinstance(self.settings_model, type) or not issubclass(
            self.settings_model, BaseModel
        ):
            raise TypeError("Profile settings model must inherit BaseModel")
        config = getattr(self.settings_model, "model_config", None)
        if not isinstance(config, Mapping) or config.get("strict") is not True:
            raise ValueError("Profile settings model must be strict")
        if config.get("extra") != "forbid":
            raise ValueError("Profile settings model must forbid extra fields")

    def validate_settings(self, values: Mapping[str, Any]) -> Mapping[str, Any]:
        return self.settings_model.model_validate(dict(values)).model_dump(mode="python")

    def create(self, values: Mapping[str, Any]) -> ProfileNormalizer:
        normalizer = self.instantiate(self.validate_settings(values))
        try:
            return self.validate_normalizer(normalizer)
        except BaseException as error:
            if close := getattr(normalizer, "close", None):
                try:
                    close()
                except BaseException:
                    pass
            raise error

    def instantiate(self, settings: Mapping[str, Any]) -> object:
        return self.factory(settings)

    @staticmethod
    def validate_normalizer(normalizer: object) -> ProfileNormalizer:
        if not callable(getattr(normalizer, "normalize", None)):
            raise TypeError("Profile normalizer factory must return a normalizer")
        return normalizer


class OpenAIMessagesRecordNormalizer:
    def normalize(self, batch: ProfileInputBatch) -> ProfileNormalizationResult:
        return canonical_result(
            batch,
            (self._normalize(batch, index) for index in range(batch.records.num_rows)),
            accepted_source_counts=_accepted_one_per_source(batch),
        )

    def _normalize(self, batch: ProfileInputBatch, index: int) -> CanonicalWorkloadRecord:
        source_ref = batch.context.source_references[index]
        row = source_values(batch, index)
        if not isinstance(row, Mapping):
            raise ValueError(f"{source_ref}: expected an object")

        request_id = _required_text(row, "id", source_ref)
        token_name = _required_text(row, "token_name", source_ref)
        created = _required_datetime(row, "created", source_ref)
        usage = row.get("usage")
        if not isinstance(usage, Mapping):
            raise ValueError(f"{source_ref}: usage must be an object")
        prompt_tokens = _required_non_negative_int(usage, "prompt_tokens", source_ref)
        completion_tokens = _required_non_negative_int(usage, "completion_tokens", source_ref)

        messages_value = row.get("messages")
        if not isinstance(messages_value, list) or not messages_value:
            raise ValueError(f"{source_ref}: messages must be a non-empty array")
        messages = tuple(_message(value, source_ref) for value in messages_value)

        tools_value = row.get("tools", ())
        if tools_value is None:
            tools_value = ()
        if not isinstance(tools_value, (list, tuple)) or not all(
            isinstance(item, Mapping) for item in tools_value
        ):
            raise ValueError(f"{source_ref}: tools must be an array of objects")

        conversation_key = row.get("conversation_id")
        if conversation_key is not None and (
            not isinstance(conversation_key, str) or not conversation_key
        ):
            raise ValueError(f"{source_ref}: conversation_id must be non-empty text")
        sequence = row.get("sequence")
        if sequence is not None and (isinstance(sequence, bool) or not isinstance(sequence, int)):
            raise ValueError(f"{source_ref}: sequence must be an integer")
        historical_response = row.get("response_body_content")
        if historical_response is not None and not isinstance(historical_response, str):
            raise ValueError(f"{source_ref}: response_body_content must be text")

        return CanonicalWorkloadRecord(
            source_request_id=request_id,
            model_input=ChatInput(
                messages=messages,
                tools=tuple(dict(item) for item in tools_value),
                tool_choice=row.get("tool_choice"),
            ),
            input_kind=CanonicalInputKind.CHAT,
            source_order=batch.context.source_orders[index],
            user_key=token_name,
            conversation_key=conversation_key,
            turn_ordinal=sequence,
            source_created_at=created,
            source_completed_at=_optional_datetime(row.get("response_completed_at"), source_ref),
            historical_usage=HistoricalTokenUsage(prompt_tokens, completion_tokens),
            requested_output_limit=_optional_non_negative_int(
                row.get("max_tokens"), source_ref
            ),
            historical_response=historical_response,
            metadata={},
        )


class _FunctionRecordNormalizer:
    def __init__(self, normalize: Callable[[ProfileInputBatch, int], CanonicalWorkloadRecord]) -> None:
        self._normalize = normalize

    def normalize(self, batch: ProfileInputBatch) -> ProfileNormalizationResult:
        return canonical_result(
            batch,
            (self._normalize(batch, index) for index in range(batch.records.num_rows)),
            accepted_source_counts=_accepted_one_per_source(batch),
        )


class _MappedRecipeRecordNormalizer:
    def __init__(self, profile: str, spec: object) -> None:
        self.profile = profile
        self.spec = spec

    def normalize(self, batch: ProfileInputBatch) -> ProfileNormalizationResult:
        return canonical_result(
            batch,
            (self._normalize(batch, index) for index in range(batch.records.num_rows)),
            accepted_source_counts=_accepted_one_per_source(batch),
        )

    def _normalize(self, batch: ProfileInputBatch, index: int) -> CanonicalWorkloadRecord:
        source_ref = batch.context.source_references[index]
        source_order = batch.context.source_orders[index]
        row = _row(batch, index)
        mapped = self.spec.map_record(row)
        request_id = row.get("id", row.get("task_id")) or mapped.source_request_id
        return CanonicalWorkloadRecord(
            source_request_id=str(request_id or _stable_id(source_ref)),
            model_input=ChatInput((Message("user", mapped.prompt),)),
            input_kind=CanonicalInputKind.CHAT,
            source_order=source_order,
            historical_usage=HistoricalTokenUsage(
                _optional_non_negative_int(row.get("input_len"), source_ref),
                _optional_non_negative_int(row.get("output_len"), source_ref),
            ),
            historical_response=mapped.answer,
            metadata={
                "recipe": self.profile,
                "answer_chars": None if mapped.answer is None else len(mapped.answer),
            },
        )


class ProductionTraceRecordNormalizer:
    _RESERVED_BODY = frozenset(
        {"messages", "model", "max_tokens", "tools", "tool_choice", "stream", "stream_options"}
    )
    _RESERVED_HEADERS = frozenset(
        {
            "authorization", "proxy-authorization", "cookie", "set-cookie", "content-type",
            "content-length", "connection", "keep-alive", "proxy-authenticate", "te", "trailer",
            "transfer-encoding", "upgrade",
        }
    )

    def __init__(self, settings: Mapping[str, Any]) -> None:
        self.body_allowlist = frozenset(settings["body_allowlist"])
        self.header_allowlist = frozenset(item.lower() for item in settings["header_allowlist"])
        self.max_record_bytes = settings["max_record_bytes"]
        self.hmac_key = settings["hmac_key"].encode()
        forbidden_body = self._RESERVED_BODY.intersection(self.body_allowlist)
        forbidden_headers = self._RESERVED_HEADERS.intersection(self.header_allowlist)
        if forbidden_body or forbidden_headers:
            raise ValueError(
                "production trace allowlist contains reserved fields: "
                f"body={sorted(forbidden_body)}, headers={sorted(forbidden_headers)}"
            )

    def normalize(self, batch: ProfileInputBatch) -> ProfileNormalizationResult:
        return canonical_result(
            batch,
            (self._normalize(batch, index) for index in range(batch.records.num_rows)),
            accepted_source_counts=_accepted_one_per_source(batch),
        )

    def _normalize(self, batch: ProfileInputBatch, index: int) -> CanonicalWorkloadRecord:
        source_ref = batch.context.source_references[index]
        source_order = batch.context.source_orders[index]
        row = _row(batch, index)
        encoded = json.dumps(row, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
        if len(encoded) > self.max_record_bytes:
            raise ValueError(
                f"{source_ref}: production trace record exceeds max_record_bytes"
            )
        body = _mapping(row.get("request_body")) or row
        messages = body.get("messages")
        if not isinstance(messages, list) or not messages:
            raise ValueError(f"{source_ref}: production trace is missing messages")
        unknown_body = set(body).difference(self.body_allowlist).difference(self._RESERVED_BODY)
        if unknown_body:
            raise ValueError(
                f"{source_ref}: production trace body fields are not allowlisted: "
                f"{sorted(unknown_body)}"
            )
        headers = _mapping(row.get("headers")) or {}
        names = tuple(str(key).lower() for key in headers)
        duplicates = {name for name in names if names.count(name) > 1}
        if duplicates:
            raise ValueError(
                f"{source_ref}: duplicate normalized header names: {sorted(duplicates)}"
            )
        normalized_headers = {name: str(value) for name, value in zip(names, headers.values())}
        forbidden = self._RESERVED_HEADERS.intersection(normalized_headers)
        unknown = set(normalized_headers).difference(self.header_allowlist)
        if forbidden or unknown:
            raise ValueError(
                f"{source_ref}: production trace headers rejected; "
                f"reserved={sorted(forbidden)}, not_allowlisted={sorted(unknown)}"
            )
        metadata: dict[str, Any] = {
            "trace_schema_version": "1",
            "trace_redaction_policy": "trace-envelope-v1",
            "trace_digest": hashlib.sha256(encoded).hexdigest(),
            "trace_header_digests": {
                name: hmac.new(self.hmac_key, value.encode(), hashlib.sha256).hexdigest()
                for name, value in sorted(normalized_headers.items())
            },
            "trace_header_names": tuple(sorted(normalized_headers)),
            "trace_body_overrides": {
                key: body[key] for key in sorted(self.body_allowlist) if key in body
            },
        }
        model = row.get("model") or body.get("model")
        if model not in (None, ""):
            metadata["trace_model"] = str(model)
        return CanonicalWorkloadRecord(
            source_request_id=str(
                row.get("request_id")
                or row.get("id")
                or _stable_id(source_ref)
            ),
            model_input=ChatInput(
                tuple(_message(message, source_ref) for message in messages),
                tuple(body.get("tools") or ()),
                body.get("tool_choice"),
            ),
            input_kind=CanonicalInputKind.CHAT,
            source_order=source_order,
            source_created_at=_optional_datetime(
                row.get("timestamp") or row.get("created_at"), source_ref
            ),
            requested_output_limit=_optional_non_negative_int(
                body.get("max_tokens"), source_ref
            ),
            metadata=metadata,
        )


class _ConversationProfileNormalizer:
    def __init__(self, profile: str) -> None:
        self.profile = profile

    def normalize(self, batch: ProfileInputBatch) -> ProfileNormalizationResult:
        counts = {
            batch.context.source_references[index]: len(
                _conversation_pairs(
                    self.profile,
                    source_values(batch, index),
                    batch.context.source_references[index],
                )
            )
            for index in range(batch.records.num_rows)
        }
        return canonical_result(
            batch,
            (
                record
                for index in range(batch.records.num_rows)
                for record in self._normalize_source(batch, index)
            ),
            accepted_source_counts=counts,
        )

    def _normalize_source(
        self, batch: ProfileInputBatch, index: int
    ) -> Iterator[CanonicalWorkloadRecord]:
        source_ref = batch.context.source_references[index]
        source_order = batch.context.source_orders[index]
        row = source_values(batch, index)
        if not isinstance(row, Mapping):
            raise ValueError(f"{source_ref}: expected a conversation object")
        conversation_id = row.get("id", row.get("title"))
        if not isinstance(conversation_id, str) or not conversation_id:
            raise ValueError(f"{source_ref}: conversation identity is required")
        pairs = _conversation_pairs(self.profile, row, source_ref)
        history: list[Message] = []
        for ordinal, (user_text, answer) in enumerate(pairs):
            current = Message("user", user_text)
            messages = (current,) if self.profile == "mt-bench" else (*history, current)
            yield CanonicalWorkloadRecord(
                source_request_id=f"{conversation_id}:{ordinal}",
                model_input=ChatInput(messages),
                input_kind=CanonicalInputKind.CHAT,
                source_order=source_order * 1_000_000 + ordinal,
                conversation_key=conversation_id,
                turn_ordinal=ordinal,
                historical_response=answer,
                metadata={"profile": self.profile},
            )
            if self.profile != "mt-bench":
                if not isinstance(answer, str) or not answer:
                    raise ValueError(
                        f"{source_ref}: recorded conversation requires assistant answers"
                    )
                history.extend((current, Message("assistant", answer)))


class ProfileCatalog:
    def __init__(self, definitions: Iterable[ProfileDefinition]) -> None:
        values = tuple(definitions)
        names = [item.name for item in values]
        if len(names) != len(set(names)):
            raise ValueError("duplicate dataset profile definition")
        self._definitions = {item.name: item for item in values}

    @classmethod
    def discover(cls) -> "ProfileCatalog":
        definitions = list(built_in_profile_definitions())
        discovered = entry_points()
        if hasattr(discovered, "select"):
            points = discovered.select(group=PROFILE_ENTRY_POINT_GROUP)
        elif isinstance(discovered, Mapping):
            points = discovered.get(PROFILE_ENTRY_POINT_GROUP, ())
        else:
            points = ()
        for point in points:
            profile_identity = str(point.name)
            try:
                loaded = point.load()
                definition = (
                    loaded()
                    if callable(loaded) and not isinstance(loaded, ProfileDefinition)
                    else loaded
                )
                if not isinstance(definition, ProfileDefinition):
                    raise TypeError(
                        f"profile entry point {point.name!r} did not return ProfileDefinition"
                    )
                profile_identity = f"{definition.name}@{definition.version}"
                if any(item.name == definition.name for item in definitions):
                    raise ValueError("duplicate dataset profile definition")
            except BaseException as error:
                raise ProfilePreparationError(
                    profile_identity,
                    error,
                    code="profile_discovery_failed",
                    stage="profile_discovery",
                ) from None
            definitions.append(definition)
        return cls(definitions)

    def resolve(self, name: str) -> ProfileDefinition:
        try:
            return self._definitions[name]
        except KeyError as error:
            available = ", ".join(sorted(self._definitions)) or "<none>"
            raise ValueError(f"unknown dataset profile {name!r}; available: {available}") from error

def _create_openai_messages(settings: Mapping[str, Any]) -> OpenAIMessagesRecordNormalizer:
    return OpenAIMessagesRecordNormalizer()


def built_in_profile_definitions() -> tuple[ProfileDefinition, ...]:
    from perf_benchmark.datasets.recipes import DATASET_RECIPES

    definitions = [
        ProfileDefinition(
            name="openai-messages",
            version="2",
            capabilities=ProfileCapabilities(
                input_kinds=(CanonicalInputKind.CHAT,),
                unit_kinds=("independent", "session"),
                media_kinds=("image", "audio", "video"),
            ),
            factory=_create_openai_messages,
            settings_model=EmptyProfileSettings,
        ),
        _direct_definition(
            "openai-completions", CanonicalInputKind.COMPLETION,
            _normalize_completion,
        ),
        _direct_definition(
            "openai-embeddings", CanonicalInputKind.EMBEDDING,
            _normalize_embedding,
        ),
        _direct_definition(
            "openai-rerank", CanonicalInputKind.RERANK,
            _normalize_rerank,
        ),
        _direct_definition(
            "openai-audio", CanonicalInputKind.AUDIO,
            _normalize_audio,
            media_kinds=("audio",),
        ),
        ProfileDefinition(
            name="production-trace",
            version="2",
            capabilities=ProfileCapabilities(
                (CanonicalInputKind.CHAT,), ("independent",),
            ),
            factory=_create_production_trace,
            settings_model=ProductionTraceSettings,
        ),
    ]
    definitions.extend(
        _recipe_definition(
            name,
            spec,
            tokenizer_supported=True,
        )
        for name, spec in DATASET_RECIPES.items()
    )
    definitions.extend(
        ProfileDefinition(
            name=name,
            version="1",
            capabilities=ProfileCapabilities(
                (CanonicalInputKind.CHAT,), ("session",), tokenizer_supported=True,
            ),
            factory=lambda settings, name=name: _create_conversation(name, settings),
            settings_model=EmptyProfileSettings,
        )
        for name in ("sharegpt-multi", "mt-bench", "loogle", "openai-conversation")
    )
    return tuple(definitions)


def _direct_definition(
    name: str,
    input_kind: CanonicalInputKind,
    normalize: Callable[[ProfileInputBatch, int], CanonicalWorkloadRecord],
    *,
    media_kinds: tuple[str, ...] = (),
    tokenizer_required: bool = False,
) -> ProfileDefinition:
    return ProfileDefinition(
        name=name,
        version="1",
        capabilities=ProfileCapabilities(
            (input_kind,), ("independent",), media_kinds=media_kinds,
            tokenizer_required=tokenizer_required,
        ),
        factory=lambda settings: _FunctionRecordNormalizer(normalize),
        settings_model=EmptyProfileSettings,
    )


def _recipe_definition(
    name: str,
    spec: object,
    *,
    tokenizer_supported: bool,
) -> ProfileDefinition:
    return ProfileDefinition(
        name=name,
        version="1",
        capabilities=ProfileCapabilities(
            (CanonicalInputKind.CHAT,), ("independent",),
            tokenizer_supported=tokenizer_supported,
        ),
        factory=lambda settings: _MappedRecipeRecordNormalizer(name, spec),
        settings_model=EmptyProfileSettings,
    )


def _create_production_trace(settings: Mapping[str, Any]) -> ProductionTraceRecordNormalizer:
    return ProductionTraceRecordNormalizer(settings)


def _create_conversation(
    profile: str, settings: Mapping[str, Any]
) -> _ConversationProfileNormalizer:
    return _ConversationProfileNormalizer(profile)


def _normalize_completion(batch: ProfileInputBatch, index: int) -> CanonicalWorkloadRecord:
    source_ref = batch.context.source_references[index]
    row = _row(batch, index)
    body = _mapping(row.get("request_body")) or row
    prompt = body.get("prompt", row.get("prompt"))
    if not isinstance(prompt, str) or not prompt:
        raise ValueError(f"{source_ref}: prompt must be non-empty text")
    usage = _mapping(row.get("usage")) or {}
    return _canonical_independent(
        batch, index,
        CompletionInput(prompt),
        CanonicalInputKind.COMPLETION,
        row,
        usage,
        requested_output_limit=_optional_non_negative_int(
            body.get("max_tokens"), source_ref
        ),
    )


def _normalize_embedding(batch: ProfileInputBatch, index: int) -> CanonicalWorkloadRecord:
    source_ref = batch.context.source_references[index]
    row = _row(batch, index)
    body = _mapping(row.get("request_body")) or row
    value = body.get("input", row.get("input"))
    if isinstance(value, str):
        texts = (value,)
    elif isinstance(value, list) and value and all(isinstance(item, str) for item in value):
        texts = tuple(value)
    else:
        raise ValueError(
            f"{source_ref}: embedding input must be text or text list"
        )
    return _canonical_independent(
        batch, index,
        EmbeddingInput(texts),
        CanonicalInputKind.EMBEDDING,
        row,
        _mapping(row.get("usage")) or {},
    )


def _normalize_rerank(batch: ProfileInputBatch, index: int) -> CanonicalWorkloadRecord:
    source_ref = batch.context.source_references[index]
    row = _row(batch, index)
    body = _mapping(row.get("request_body")) or row
    query, documents = body.get("query"), body.get("documents")
    if not isinstance(query, str) or not query:
        raise ValueError(
            f"{source_ref}: rerank query must be non-empty text"
        )
    if not isinstance(documents, list) or not documents or not all(
        isinstance(item, str) for item in documents
    ):
        raise ValueError(
            f"{source_ref}: rerank documents must be a text list"
        )
    return _canonical_independent(
        batch, index,
        RerankInput(query, tuple(documents)),
        CanonicalInputKind.RERANK,
        row,
        _mapping(row.get("usage")) or {},
    )


def _normalize_audio(batch: ProfileInputBatch, index: int) -> CanonicalWorkloadRecord:
    source_ref = batch.context.source_references[index]
    row = _row(batch, index)
    body = _mapping(row.get("request_body")) or row
    locator = body.get("audio_path") or body.get("content_ref") or body.get("file")
    if not isinstance(locator, str) or not locator:
        raise ValueError(f"{source_ref}: missing audio file reference")
    audio_format = body.get("format") or Path(locator).suffix.lstrip(".")
    if not isinstance(audio_format, str) or not audio_format:
        raise ValueError(f"{source_ref}: missing audio format")
    return _canonical_independent(
        batch, index,
        AudioInput(locator, audio_format),
        CanonicalInputKind.AUDIO,
        row,
        _mapping(row.get("usage")) or {},
    )


def _canonical_independent(
    batch: ProfileInputBatch,
    index: int,
    model_input: object,
    input_kind: CanonicalInputKind,
    row: Mapping[str, Any],
    usage: Mapping[str, Any],
    *,
    requested_output_limit: int | None = None,
) -> CanonicalWorkloadRecord:
    return CanonicalWorkloadRecord(
        source_request_id=str(row.get("id") or _stable_id(batch.context.source_references[index])),
        model_input=model_input,
        input_kind=input_kind,
        source_order=batch.context.source_orders[index],
        user_key=_optional_text(row.get("token_name")),
        source_created_at=_optional_datetime(row.get("created"), batch.context.source_references[index]),
        source_completed_at=_optional_datetime(
            row.get("completed_at"), batch.context.source_references[index]
        ),
        historical_usage=HistoricalTokenUsage(
            _optional_non_negative_int(
                usage.get("prompt_tokens"), batch.context.source_references[index]
            ),
            _optional_non_negative_int(
                usage.get("completion_tokens"), batch.context.source_references[index]
            ),
        ),
        requested_output_limit=requested_output_limit,
    )


def _row(batch: ProfileInputBatch, index: int) -> dict[str, Any]:
    row = source_values(batch, index)
    if not isinstance(row, Mapping):
        raise ValueError(
            f"{batch.context.source_references[index]}: expected an object"
        )
    return dict(row)


def _accepted_one_per_source(batch: ProfileInputBatch) -> dict[str, int]:
    return {source_ref: 1 for source_ref in batch.context.source_references}


def _mapping(value: object) -> dict[str, Any] | None:
    if isinstance(value, Mapping):
        return dict(value)
    if isinstance(value, str):
        try:
            decoded = json.loads(value)
        except json.JSONDecodeError:
            return None
        return dict(decoded) if isinstance(decoded, Mapping) else None
    return None


def _stable_id(source_ref: str) -> str:
    return hashlib.sha256(source_ref.encode()).hexdigest()


def _optional_text(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def _optional_non_negative_int(value: object, source_ref: str) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{source_ref}: expected a non-negative integer")
    return value


def _required_text(row: Mapping[str, Any], field_name: str, source_ref: str) -> str:
    value = row.get(field_name)
    if not isinstance(value, str) or not value:
        raise ValueError(f"{source_ref}: {field_name} must be non-empty text")
    return value


def _required_non_negative_int(
    row: Mapping[str, Any], field_name: str, source_ref: str
) -> int:
    value = row.get(field_name)
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{source_ref}: {field_name} must be a non-negative integer")
    return value


def _required_datetime(row: Mapping[str, Any], field_name: str, source_ref: str) -> datetime:
    value = _optional_datetime(row.get(field_name), source_ref)
    if value is None:
        raise ValueError(f"{source_ref}: {field_name} must be an ISO-8601 timestamp")
    return value


def _optional_datetime(value: object, source_ref: str) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value
    if not isinstance(value, str) or not value:
        raise ValueError(f"{source_ref}: timestamp must be ISO-8601 text")
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as error:
        raise ValueError(f"{source_ref}: invalid ISO-8601 timestamp") from error


def _message(value: object, source_ref: str) -> Message:
    if not isinstance(value, Mapping):
        raise ValueError(f"{source_ref}: each message must be an object")
    role = value.get("role")
    if not isinstance(role, str) or not role:
        raise ValueError(f"{source_ref}: message role must be non-empty text")
    content = _content(value.get("content"), source_ref)
    extra = {str(key): _copy_json(item) for key, item in value.items() if key not in {"role", "content"}}
    return Message(role, content, extra)


def _content(value: object, source_ref: str):
    if isinstance(value, str):
        return value
    if not isinstance(value, list):
        raise ValueError(f"{source_ref}: message content must be text or content parts")
    parts: list[object] = []
    for item in value:
        if not isinstance(item, Mapping):
            raise ValueError(f"{source_ref}: content part must be an object")
        kind = item.get("type")
        if kind in {"text", "input_text"}:
            text = item.get("text")
            if not isinstance(text, str):
                raise ValueError(f"{source_ref}: text content part is missing text")
            parts.append(TextPart(text))
            continue
        media_kind, uri, mime_type = _media(item)
        if media_kind is None or not isinstance(uri, str) or not uri:
            raise ValueError(f"{source_ref}: unsupported content part {kind!r}")
        resolved_uri = _resolve_media_uri(uri, source_ref)
        parts.append(
            MediaLocator(
                media_kind,
                resolved_uri,
                mime_type=mime_type or mimetypes.guess_type(urlsplit(uri).path)[0],
            )
        )
    return tuple(parts)


def _media(value: Mapping[str, Any]) -> tuple[str | None, object, str | None]:
    kind = value.get("type")
    if kind in {"image_url", "input_image"}:
        nested = value.get("image_url")
        uri = nested.get("url") if isinstance(nested, Mapping) else nested
        return "image", uri, _data_uri_mime(uri)
    if kind in {"audio_url", "input_audio"}:
        nested = value.get("audio_url") or value.get("input_audio")
        uri = nested.get("url") or nested.get("data") if isinstance(nested, Mapping) else nested
        media_format = nested.get("format") if isinstance(nested, Mapping) else None
        return "audio", uri, None if not media_format else f"audio/{media_format}"
    if kind in {"video_url", "input_video"}:
        nested = value.get("video_url")
        uri = nested.get("url") if isinstance(nested, Mapping) else nested
        return "video", uri, _data_uri_mime(uri)
    return None, None, None


def _data_uri_mime(value: object) -> str | None:
    if not isinstance(value, str) or not value.startswith("data:"):
        return None
    media_type = value[5:].partition(",")[0].partition(";")[0]
    return media_type or None


def _resolve_media_uri(uri: str, source_ref: str) -> str:
    if uri.startswith("data:") or urlsplit(uri).scheme or Path(uri).is_absolute():
        return uri
    source_path = source_ref
    if ":$" in source_path:
        source_path = source_path.split(":$", 1)[0]
    else:
        prefix, separator, suffix = source_path.rpartition(":")
        if separator and suffix.isdigit():
            source_path = prefix
    path = Path(source_path)
    if not path.is_absolute():
        return uri
    return str((path.parent / uri).resolve())


def _copy_json(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(key): _copy_json(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return tuple(_copy_json(item) for item in value)
    return value


def _conversation_pairs(
    profile: str, row: Mapping[str, Any], source_ref: str
) -> tuple[tuple[str, str | None], ...]:
    if profile == "sharegpt-multi":
        from perf_benchmark.datasets.recipes.common import conversation_pairs

        return tuple(conversation_pairs(row, require_complete=True))
    if profile == "mt-bench":
        turns = row.get("turns")
        if not isinstance(turns, list) or not turns:
            raise ValueError(f"{source_ref}: mt-bench turns must not be empty")
        return tuple((_nonempty_text(item, "mt-bench turn"), None) for item in turns)
    if profile == "loogle":
        document = _nonempty_text(row.get("input"), "loogle input")
        values = row.get("qa_pairs")
        if values in (None, "none", []):
            return ((f"Input: {document} Question: Please summarize the input", document[:1024]),)
        if not isinstance(values, list) or not values:
            raise ValueError(f"{source_ref}: loogle qa_pairs must be a non-empty array")
        pairs = []
        for index, item in enumerate(values):
            if not isinstance(item, Mapping):
                raise ValueError(f"{source_ref}: loogle QA pair must be an object")
            question = _nonempty_text(item.get("Q"), "loogle question")
            answer = _nonempty_text(item.get("A"), "loogle answer")
            prompt = f"Input: {document} Question: {question}" if index == 0 else question
            pairs.append((prompt, answer))
        return tuple(pairs)
    messages = row.get("messages")
    if not isinstance(messages, list) or len(messages) < 2 or len(messages) % 2:
        raise ValueError(f"{source_ref}: messages must contain user/assistant pairs")
    pairs = []
    for index in range(0, len(messages), 2):
        user, assistant = messages[index : index + 2]
        if not isinstance(user, Mapping) or user.get("role") != "user":
            raise ValueError(f"{source_ref}: expected user message at {index}")
        if not isinstance(assistant, Mapping) or assistant.get("role") != "assistant":
            raise ValueError(f"{source_ref}: expected assistant message at {index + 1}")
        pairs.append(
            (
                _nonempty_text(user.get("content"), "user content"),
                _nonempty_text(assistant.get("content"), "assistant content"),
            )
        )
    return tuple(pairs)


def _nonempty_text(value: object, label: str) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError(f"{label} must be non-empty text")
    return value


__all__ = [
    "PROFILE_ENTRY_POINT_GROUP", "ProfileCapabilities",
    "ProfileCatalog", "ProfileDefinition",
    "built_in_profile_definitions",
]
