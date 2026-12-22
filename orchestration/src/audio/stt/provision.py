from __future__ import annotations

from src.audio.stt.artifacts import MoonshineVariant, resolve_model_path, verify_artifacts, verify_crc32c
from src.runtime_policy import reject_network_in_offline


def prepare_voice_models() -> list[str]:
    reject_network_in_offline()
    from moonshine_voice.download import get_model_for_language
    from moonshine_voice.moonshine_api import ModelArch

    for variant, arch in (
        (MoonshineVariant.TINY_STREAMING, ModelArch.TINY_STREAMING),
        (MoonshineVariant.SMALL_STREAMING, ModelArch.SMALL_STREAMING),
    ):
        get_model_for_language("en", arch, on_progress=lambda *_: None)
        path = resolve_model_path(variant)
        errors = verify_artifacts(variant, path) + verify_crc32c(variant, path)
        if errors:
            return [f"{variant.value}: {error}" for error in errors]
    return []
