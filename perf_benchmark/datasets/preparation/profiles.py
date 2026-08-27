from __future__ import annotations

import hashlib
import mimetypes
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from importlib.metadata import entry_points
from pathlib import Path
from types import MappingProxyType
from urllib.parse import urlsplit
from typing import Any, Callable

from pydantic import BaseModel, ConfigDict

from perf_benchmark.core.errors import ProfilePreparationError
from perf_benchmark.core.models import (
    Message,
    TextPart,
)
from perf_benchmark.datasets.preparation import (
    CanonicalInputKind,
    MediaLocator,
)
from perf_benchmark.datasets.preparation.profile_contract import (
    ProfileInputBatch,
    ProfileNormalizer,
    source_values,
)


PROFILE_ENTRY_POINT_GROUP = "perf_benchmark.dataset_profiles"
_PROFILE_IDENTITY_PART = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")


class EmptyProfileSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


@dataclass(frozen=True, slots=True)
class ProfileCapabilities:
    input_kinds: tuple[CanonicalInputKind, ...]
    unit_kinds: tuple[str, ...]
    media_kinds: tuple[str, ...] = ()
    allows_rejections: bool = False
    tokenizer_required: bool = False
    tokenizer_supported: bool = False
    live_text_continuation: bool = False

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
                self.live_text_continuation,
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

def built_in_profile_definitions() -> tuple[ProfileDefinition, ...]:
    from perf_benchmark.plugins.dataset.conversation import (
        PROFILE_DEFINITIONS as conversation_profiles,
    )
    from perf_benchmark.plugins.dataset.field_map import PROFILE_DEFINITION as field_map_profile
    from perf_benchmark.plugins.dataset.independent import (
        PROFILE_DEFINITIONS as independent_profiles,
    )
    from perf_benchmark.plugins.dataset.openai_messages import (
        PROFILE_DEFINITION as openai_messages_profile,
    )
    from perf_benchmark.plugins.dataset.production_trace import (
        PROFILE_DEFINITION as production_trace_profile,
    )
    from perf_benchmark.plugins.dataset.recipes import (
        PROFILE_DEFINITIONS as recipe_profiles,
    )
    from perf_benchmark.plugins.dataset.swe import (
        PROFILE_DEFINITION as swe_profile,
    )

    return (
        openai_messages_profile,
        *independent_profiles,
        production_trace_profile,
        field_map_profile,
        swe_profile,
        *conversation_profiles,
        *recipe_profiles,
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


def _stable_id(source_ref: str) -> str:
    return hashlib.sha256(source_ref.encode()).hexdigest()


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


# Stable Plugin ids for Profiles that keep a shorter Activation name.
_PROFILE_PLUGIN_IDS = MappingProxyType(
    {
        "sharegpt-multi": "sharegpt-dataset",
    }
)


def dataset_plugin_id_for_profile(profile: str) -> str:
    """Return the Dataset Plugin Activation id for a Profile name."""

    return _PROFILE_PLUGIN_IDS.get(profile, f"{profile}-dataset")


def __getattr__(name: str) -> object:
    if name == "ProductionTraceSettings":
        from perf_benchmark.plugins.dataset.production_trace import ProductionTraceSettings

        return ProductionTraceSettings
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = [
    "EmptyProfileSettings",
    "PROFILE_ENTRY_POINT_GROUP",
    "ProfileCapabilities",
    "ProfileCatalog",
    "ProfileDefinition",
    "ProductionTraceSettings",
    "built_in_profile_definitions",
    "dataset_plugin_id_for_profile",
]
