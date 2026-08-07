from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from importlib.metadata import entry_points
from typing import Any, Callable

from perf_benchmark.core.models import (
    AudioInput,
    ChatInput,
    CompletionInput,
    EmbeddingInput,
    MediaReference,
    Message,
    NormalizedRequest,
    RerankInput,
    TextPart,
)
from perf_benchmark.datasets.preparation import (
    CanonicalInputKind,
    CanonicalWorkloadRecord,
    HistoricalTokenUsage,
    MediaLocator,
    NormalizationRejection,
)
from perf_benchmark.datasets.preparation.loaders import PhysicalBatch, PhysicalRecord
from perf_benchmark.datasets.io.readers import RawRecord


PROFILE_ENTRY_POINT_GROUP = "perf_benchmark.dataset_profiles"


class ProfileProbeConclusion(str, Enum):
    MATCH = "match"
    INCONCLUSIVE = "inconclusive"
    NO_MATCH = "no-match"


@dataclass(frozen=True, slots=True)
class DatasetProbe:
    records: tuple[PhysicalRecord, ...]


@dataclass(frozen=True, slots=True)
class ProfileProbeResult:
    conclusion: ProfileProbeConclusion
    evidence: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class ProfileCapabilities:
    input_kinds: tuple[CanonicalInputKind, ...]
    unit_kinds: tuple[str, ...]
    media_kinds: tuple[str, ...] = ()
    allows_rejections: bool = False
    tokenizer_required: bool = False


@dataclass(frozen=True, slots=True)
class NormalizationBatch:
    records: tuple[CanonicalWorkloadRecord, ...]
    rejections: tuple[NormalizationRejection, ...] = ()


@dataclass(frozen=True, slots=True)
class ProfileDefinition:
    name: str
    version: str
    capabilities: ProfileCapabilities
    probe: Callable[[DatasetProbe], ProfileProbeResult]
    create: Callable[[Mapping[str, Any]], Any]
    origin: str = "builtin"

    def __post_init__(self) -> None:
        if not self.name or not self.version:
            raise ValueError("profile identity must not be empty")


class OpenAIMessagesRecordNormalizer:
    def normalize(self, batch: PhysicalBatch) -> NormalizationBatch:
        return NormalizationBatch(tuple(self._normalize(record) for record in batch.records))

    def _normalize(self, physical: PhysicalRecord) -> CanonicalWorkloadRecord:
        source_ref = physical.source_ref
        row = physical.value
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

        return CanonicalWorkloadRecord(
            source_request_id=request_id,
            model_input=ChatInput(
                messages=messages,
                tools=tuple(dict(item) for item in tools_value),
                tool_choice=row.get("tool_choice"),
            ),
            input_kind=CanonicalInputKind.CHAT,
            source_order=physical.source_order,
            user_key=token_name,
            conversation_key=conversation_key,
            turn_ordinal=sequence,
            source_created_at=created,
            source_completed_at=_optional_datetime(row.get("response_completed_at"), source_ref),
            historical_usage=HistoricalTokenUsage(prompt_tokens, completion_tokens),
            historical_response=_copy_json(row.get("response_body_content")),
            metadata={"source_ref": source_ref},
        )


class _LegacyCanonicalNormalizer:
    """Temporary implementation adapter contained entirely inside the Profile seam."""

    def __init__(self, normalizer: object) -> None:
        self.normalizer = normalizer

    def normalize(self, batch: PhysicalBatch) -> NormalizationBatch:
        records = tuple(
            _canonical_from_normalized(
                self.normalizer.normalize(RawRecord(item.value, item.source_ref)),
                source_order=item.source_order,
            )
            for item in batch.records
        )
        return NormalizationBatch(records)


class _ConversationProfileNormalizer:
    def __init__(self, profile: str) -> None:
        self.profile = profile

    def normalize(self, batch: PhysicalBatch) -> NormalizationBatch:
        records: list[CanonicalWorkloadRecord] = []
        for physical in batch.records:
            records.extend(self._normalize_source(physical))
        return NormalizationBatch(tuple(records))

    def _normalize_source(self, physical: PhysicalRecord) -> tuple[CanonicalWorkloadRecord, ...]:
        row = physical.value
        if not isinstance(row, Mapping):
            raise ValueError(f"{physical.source_ref}: expected a conversation object")
        conversation_id = row.get("id", row.get("title"))
        if not isinstance(conversation_id, str) or not conversation_id:
            raise ValueError(f"{physical.source_ref}: conversation identity is required")
        pairs = _conversation_pairs(self.profile, row, physical.source_ref)
        history: list[Message] = []
        records = []
        for ordinal, (user_text, answer) in enumerate(pairs):
            current = Message("user", user_text)
            messages = (current,) if self.profile == "mt-bench" else (*history, current)
            records.append(
                CanonicalWorkloadRecord(
                    source_request_id=f"{conversation_id}:{ordinal}",
                    model_input=ChatInput(messages),
                    input_kind=CanonicalInputKind.CHAT,
                    source_order=physical.source_order * 1_000_000 + ordinal,
                    conversation_key=conversation_id,
                    turn_ordinal=ordinal,
                    historical_response=answer,
                    metadata={"profile": self.profile},
                )
            )
            if self.profile != "mt-bench":
                if not isinstance(answer, str) or not answer:
                    raise ValueError(
                        f"{physical.source_ref}: recorded conversation requires assistant answers"
                    )
                history.extend((current, Message("assistant", answer)))
        return tuple(records)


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
            loaded = point.load()
            definition = loaded() if callable(loaded) and not isinstance(loaded, ProfileDefinition) else loaded
            if not isinstance(definition, ProfileDefinition):
                raise TypeError(f"profile entry point {point.name!r} did not return ProfileDefinition")
            definitions.append(definition)
        return cls(definitions)

    def resolve(self, name: str) -> ProfileDefinition:
        try:
            return self._definitions[name]
        except KeyError as error:
            available = ", ".join(sorted(self._definitions)) or "<none>"
            raise ValueError(f"unknown dataset profile {name!r}; available: {available}") from error

    def detect(self, probe: DatasetProbe) -> tuple[ProfileDefinition, tuple[ProfileProbeResult, ...]]:
        candidates: list[ProfileDefinition] = []
        evidence: list[ProfileProbeResult] = []
        for definition in self._definitions.values():
            result = definition.probe(probe)
            evidence.append(result)
            if result.conclusion is ProfileProbeConclusion.MATCH:
                candidates.append(definition)
        if len(candidates) != 1:
            names = ", ".join(item.name for item in candidates) or "none"
            raise ValueError(
                f"dataset profile auto-detection requires one conclusive match; matched: {names}"
            )
        return candidates[0], tuple(evidence)


def _openai_messages_probe(probe: DatasetProbe) -> ProfileProbeResult:
    if not probe.records:
        return ProfileProbeResult(ProfileProbeConclusion.INCONCLUSIVE, ("probe contained no records",))
    required = {"id", "messages", "usage", "token_name", "created"}
    missing: set[str] = set()
    for record in probe.records:
        if not isinstance(record.value, Mapping):
            return ProfileProbeResult(ProfileProbeConclusion.NO_MATCH, ("record is not an object",))
        missing.update(required.difference(record.value))
    if missing:
        return ProfileProbeResult(
            ProfileProbeConclusion.NO_MATCH,
            (f"missing fields: {', '.join(sorted(missing))}",),
        )
    return ProfileProbeResult(
        ProfileProbeConclusion.MATCH,
        ("exact OpenAI Messages fields are present",),
    )


def _create_openai_messages(settings: Mapping[str, Any]) -> OpenAIMessagesRecordNormalizer:
    if settings:
        fields = ", ".join(sorted(str(key) for key in settings))
        raise ValueError(f"openai-messages profile does not accept settings: {fields}")
    return OpenAIMessagesRecordNormalizer()


def built_in_profile_definitions() -> tuple[ProfileDefinition, ...]:
    from perf_benchmark.datasets.adapters.openai_audio import OpenAIAudioNormalizer
    from perf_benchmark.datasets.adapters.openai_completions import OpenAICompletionsNormalizer
    from perf_benchmark.datasets.adapters.openai_vectors import (
        OpenAIEmbeddingsNormalizer,
        OpenAIRerankNormalizer,
    )
    from perf_benchmark.datasets.recipes import DATASET_RECIPES, MappedDatasetNormalizer

    definitions = [
        ProfileDefinition(
            name="openai-messages",
            version="1",
            capabilities=ProfileCapabilities(
                input_kinds=(CanonicalInputKind.CHAT,),
                unit_kinds=("independent", "session"),
                media_kinds=("image", "audio", "video"),
            ),
            probe=_openai_messages_probe,
            create=_create_openai_messages,
        ),
        _legacy_definition(
            "openai-completions", CanonicalInputKind.COMPLETION,
            lambda: OpenAICompletionsNormalizer(), required_fields=("prompt",),
        ),
        _legacy_definition(
            "openai-embeddings", CanonicalInputKind.EMBEDDING,
            lambda: OpenAIEmbeddingsNormalizer(), required_fields=("input",),
        ),
        _legacy_definition(
            "openai-rerank", CanonicalInputKind.RERANK,
            lambda: OpenAIRerankNormalizer(), required_fields=("query", "documents"),
        ),
        _legacy_definition(
            "openai-audio", CanonicalInputKind.AUDIO,
            lambda: OpenAIAudioNormalizer(), required_fields=("audio_path",),
            media_kinds=("audio",),
        ),
        ProfileDefinition(
            name="production-trace",
            version="2",
            capabilities=ProfileCapabilities(
                (CanonicalInputKind.CHAT,), ("independent",),
            ),
            probe=_field_probe(("request_body",)),
            create=_create_production_trace,
        ),
    ]
    definitions.extend(
        _legacy_definition(
            name,
            CanonicalInputKind.CHAT,
            lambda spec=spec: MappedDatasetNormalizer(spec),
            required_fields=_recipe_probe_fields(name),
            tokenizer_required=True,
        )
        for name, spec in DATASET_RECIPES.items()
    )
    definitions.extend(
        ProfileDefinition(
            name=name,
            version="1",
            capabilities=ProfileCapabilities(
                (CanonicalInputKind.CHAT,), ("session",), tokenizer_required=True,
            ),
            probe=(
                _openai_conversation_probe
                if name == "openai-conversation"
                else _field_probe(_conversation_probe_fields(name))
            ),
            create=lambda settings, name=name: _create_conversation(name, settings),
        )
        for name in ("sharegpt-multi", "mt-bench", "loogle", "openai-conversation")
    )
    return tuple(definitions)


def _legacy_definition(
    name: str,
    input_kind: CanonicalInputKind,
    factory: Callable[[], object],
    *,
    required_fields: tuple[str, ...],
    media_kinds: tuple[str, ...] = (),
    tokenizer_required: bool = False,
) -> ProfileDefinition:
    def create(settings: Mapping[str, Any]) -> _LegacyCanonicalNormalizer:
        _reject_settings(name, settings)
        return _LegacyCanonicalNormalizer(factory())

    return ProfileDefinition(
        name=name,
        version="1",
        capabilities=ProfileCapabilities(
            (input_kind,), ("independent",), media_kinds=media_kinds,
            tokenizer_required=tokenizer_required,
        ),
        probe=_field_probe(required_fields),
        create=create,
    )


def _create_production_trace(settings: Mapping[str, Any]) -> _LegacyCanonicalNormalizer:
    from perf_benchmark.datasets.adapters.production_trace import ProductionTraceNormalizer

    allowed = {"body_allowlist", "header_allowlist", "max_record_bytes", "hmac_key"}
    unknown = set(settings).difference(allowed)
    if unknown:
        raise ValueError(f"production-trace profile has unknown settings: {sorted(unknown)}")
    required = {"max_record_bytes", "hmac_key"}
    missing = required.difference(settings)
    if missing:
        raise ValueError(f"production-trace profile is missing settings: {sorted(missing)}")
    return _LegacyCanonicalNormalizer(
        ProductionTraceNormalizer(
            body_allowlist=tuple(settings.get("body_allowlist", ())),
            header_allowlist=tuple(settings.get("header_allowlist", ())),
            max_record_bytes=int(settings["max_record_bytes"]),
            hmac_key=str(settings["hmac_key"]),
        )
    )


def _create_conversation(
    profile: str, settings: Mapping[str, Any]
) -> _ConversationProfileNormalizer:
    _reject_settings(profile, settings)
    return _ConversationProfileNormalizer(profile)


def _reject_settings(profile: str, settings: Mapping[str, Any]) -> None:
    if settings:
        raise ValueError(f"{profile} profile does not accept settings: {sorted(settings)}")


def _field_probe(required_fields: tuple[str, ...]) -> Callable[[DatasetProbe], ProfileProbeResult]:
    def probe(value: DatasetProbe) -> ProfileProbeResult:
        if not value.records:
            return ProfileProbeResult(ProfileProbeConclusion.INCONCLUSIVE, ("probe is empty",))
        for record in value.records:
            if not isinstance(record.value, Mapping):
                return ProfileProbeResult(ProfileProbeConclusion.NO_MATCH, ("record is not an object",))
            missing = tuple(field for field in required_fields if field not in record.value)
            if missing:
                return ProfileProbeResult(
                    ProfileProbeConclusion.NO_MATCH,
                    (f"missing fields: {', '.join(missing)}",),
                )
        return ProfileProbeResult(ProfileProbeConclusion.MATCH, ("required fields are present",))

    return probe


def _recipe_probe_fields(name: str) -> tuple[str, ...]:
    return {
        "alpaca": ("instruction",),
        "gsm8k": ("question",),
        "humaneval": ("prompt",),
        "longalpaca": ("instruction",),
        "longbench_v1": ("question",),
        "mbpp": ("prompt",),
        "math500": ("problem",),
        "openqa": ("question",),
        "sharegpt-single": ("conversations",),
    }[name]


def _conversation_probe_fields(name: str) -> tuple[str, ...]:
    return {
        "sharegpt-multi": ("conversations",),
        "mt-bench": ("turns",),
        "loogle": ("input",),
        "openai-conversation": ("messages",),
    }[name]


def _openai_conversation_probe(value: DatasetProbe) -> ProfileProbeResult:
    base = _field_probe(("messages",))(value)
    if base.conclusion is not ProfileProbeConclusion.MATCH:
        return base
    if any(
        isinstance(record.value, Mapping)
        and {"usage", "token_name", "created"}.issubset(record.value)
        for record in value.records
    ):
        return ProfileProbeResult(
            ProfileProbeConclusion.NO_MATCH,
            ("records satisfy the exact OpenAI Messages profile",),
        )
    return base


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
        parts.append(MediaLocator(media_kind, uri, mime_type=mime_type))
    return tuple(parts)


def _media(value: Mapping[str, Any]) -> tuple[str | None, object, str | None]:
    kind = value.get("type")
    if kind in {"image_url", "input_image"}:
        nested = value.get("image_url")
        return "image", nested.get("url") if isinstance(nested, Mapping) else nested, None
    if kind in {"audio_url", "input_audio"}:
        nested = value.get("audio_url") or value.get("input_audio")
        uri = nested.get("url") or nested.get("data") if isinstance(nested, Mapping) else nested
        media_format = nested.get("format") if isinstance(nested, Mapping) else None
        return "audio", uri, None if not media_format else f"audio/{media_format}"
    if kind in {"video_url", "input_video"}:
        nested = value.get("video_url")
        return "video", nested.get("url") if isinstance(nested, Mapping) else nested, None
    return None, None, None


def _copy_json(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(key): _copy_json(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return tuple(_copy_json(item) for item in value)
    return value


def _canonical_from_normalized(
    value: NormalizedRequest, *, source_order: int
) -> CanonicalWorkloadRecord:
    model_input = _canonical_model_input(value.input)
    input_kind = _input_kind(model_input)
    return CanonicalWorkloadRecord(
        source_request_id=value.source_request_id,
        model_input=model_input,
        input_kind=input_kind,
        source_order=source_order,
        user_key=value.user_key,
        conversation_key=value.conversation_key,
        turn_ordinal=value.stable_sequence,
        source_created_at=value.created_at,
        source_completed_at=value.completed_at,
        historical_usage=HistoricalTokenUsage(
            value.expected_input_tokens,
            value.expected_output_tokens,
        ),
        metadata={
            key: item
            for key, item in value.metadata.items()
            if key != "source_ref"
        },
    )


def _canonical_model_input(value):
    if not isinstance(value, ChatInput):
        return value
    messages = []
    for message in value.messages:
        content = message.content
        if isinstance(content, tuple):
            content = tuple(
                MediaLocator(
                    part.kind,
                    part.source_uri or part.uri,
                    mime_type=part.mime_type,
                    identity=part.sha256,
                    size_bytes=part.size_bytes,
                )
                if isinstance(part, MediaReference)
                else part
                for part in content
            )
        messages.append(Message(message.role, content, message.extra))
    return ChatInput(tuple(messages), value.tools, value.tool_choice)


def _input_kind(value: object) -> CanonicalInputKind:
    if isinstance(value, ChatInput):
        return CanonicalInputKind.CHAT
    if isinstance(value, CompletionInput):
        return CanonicalInputKind.COMPLETION
    if isinstance(value, EmbeddingInput):
        return CanonicalInputKind.EMBEDDING
    if isinstance(value, RerankInput):
        return CanonicalInputKind.RERANK
    if isinstance(value, AudioInput):
        return CanonicalInputKind.AUDIO
    raise TypeError(f"unsupported normalized model input: {type(value)!r}")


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
    "PROFILE_ENTRY_POINT_GROUP", "DatasetProbe", "NormalizationBatch", "ProfileCapabilities",
    "ProfileCatalog", "ProfileDefinition", "ProfileProbeConclusion", "ProfileProbeResult",
    "built_in_profile_definitions",
]
