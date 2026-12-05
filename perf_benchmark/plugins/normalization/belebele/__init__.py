from collections.abc import Mapping
from datetime import datetime, timezone
from typing import Any

from perf_benchmark.pipeline.contracts.normalization import (
    RecordNormalizationPlugin,
    TurnDraft,
    parse_record_settings,
    required_text,
    token_texts,
)
from perf_benchmark.plugins import register_plugin

# Hub configs on facebook/belebele as of 2026-10-26. Loader config name is this code.
LANGUAGES = frozenset({
    "acm_Arab", "afr_Latn", "als_Latn", "amh_Ethi", "apc_Arab", "arb_Arab", "arb_Latn",
    "ars_Arab", "ary_Arab", "arz_Arab", "asm_Beng", "azj_Latn", "bam_Latn", "ben_Beng",
    "ben_Latn", "bod_Tibt", "bul_Cyrl", "cat_Latn", "ceb_Latn", "ces_Latn", "ckb_Arab",
    "dan_Latn", "deu_Latn", "ell_Grek", "eng_Latn", "est_Latn", "eus_Latn", "fin_Latn",
    "fra_Latn", "fuv_Latn", "gaz_Latn", "grn_Latn", "guj_Gujr", "hat_Latn", "hau_Latn",
    "heb_Hebr", "hin_Deva", "hin_Latn", "hrv_Latn", "hun_Latn", "hye_Armn", "ibo_Latn",
    "ilo_Latn", "ind_Latn", "isl_Latn", "ita_Latn", "jav_Latn", "jpn_Jpan", "kac_Latn",
    "kan_Knda", "kat_Geor", "kaz_Cyrl", "kea_Latn", "khk_Cyrl", "khm_Khmr", "kin_Latn",
    "kir_Cyrl", "kor_Hang", "lao_Laoo", "lin_Latn", "lit_Latn", "lug_Latn", "luo_Latn",
    "lvs_Latn", "mal_Mlym", "mar_Deva", "mkd_Cyrl", "mlt_Latn", "mri_Latn", "mya_Mymr",
    "nld_Latn", "nob_Latn", "npi_Deva", "npi_Latn", "nso_Latn", "nya_Latn", "ory_Orya",
    "pan_Guru", "pbt_Arab", "pes_Arab", "plt_Latn", "pol_Latn", "por_Latn", "ron_Latn",
    "rus_Cyrl", "shn_Mymr", "sin_Latn", "sin_Sinh", "slk_Latn", "slv_Latn", "sna_Latn",
    "snd_Arab", "som_Latn", "sot_Latn", "spa_Latn", "srp_Cyrl", "ssw_Latn", "sun_Latn",
    "swe_Latn", "swh_Latn", "tam_Taml", "tel_Telu", "tgk_Cyrl", "tgl_Latn", "tha_Thai",
    "tir_Ethi", "tsn_Latn", "tso_Latn", "tur_Latn", "ukr_Cyrl", "urd_Arab", "urd_Latn",
    "uzn_Latn", "vie_Latn", "war_Latn", "wol_Latn", "xho_Latn", "yor_Latn", "zho_Hans",
    "zho_Hant", "zsm_Latn", "zul_Latn",
})
_NUMBERS = ("1", "2", "3", "4")
_LETTERS = ("A", "B", "C", "D")
_OPTIONS = ("mc_answer1", "mc_answer2", "mc_answer3", "mc_answer4")


def parse_settings(settings: dict[str, Any]) -> dict[str, Any]:
    parsed = parse_record_settings(
        settings, plugin="belebele", extra=("language", "split"),
    )
    language = parsed.get("language", "zho_Hans")
    split = parsed.get("split", "test")
    if not isinstance(language, str) or language not in LANGUAGES:
        raise ValueError("belebele language must be a Belebele dialect config")
    if not isinstance(split, str) or split != "test":
        raise ValueError("belebele split must be test")
    parsed["language"] = language
    parsed["split"] = split
    return parsed


@register_plugin(
    stage="normalization",
    name="belebele",
    description="Normalize Belebele passages and four options to one user message",
    settings_parser=parse_settings,
)
class BelebeleNormalization(RecordNormalizationPlugin):
    def normalize_record(self, record: Mapping[str, Any], source_order: int):
        del source_order
        passage = required_text(record, "flores_passage")
        question = required_text(record, "question")
        options = [required_text(record, name) for name in _OPTIONS]
        answer = _answer(record.get("correct_answer_num"))
        dialect = required_text(record, "dialect")
        if dialect != self.settings["language"]:
            raise ValueError("dialect must match language")
        number = record.get("question_number")
        if isinstance(number, bool) or not isinstance(number, int):
            raise ValueError("question_number must be an integer")
        link = required_text(record, "link")
        # question_number repeats across passages, so the link is part of the id.
        identifier = f"belebele/{dialect}/{number}/{link}"
        lines = "\n".join(
            f"{letter}. {option}" for letter, option in zip(_LETTERS, options, strict=True)
        )
        prompt = f"{passage}\n\n{question}\n{lines}\nAnswer with the letter only."
        metadata: dict[str, Any] = {
            "dataset": "belebele",
            "language": self.settings["language"],
            "split": "test",
            "license": "cc-by-sa-4.0",
            "dialect": dialect,
            "question_number": number,
            "link": link,
        }
        created = _ds(record.get("ds"))
        if created is not None:
            metadata["ds"] = created
        yield TurnDraft(
            identifier,
            f"{identifier}:turn-1",
            0,
            {"messages": [{"role": "user", "content": prompt}]},
            token_texts(prompt),
            token_texts(answer),
            recorded_response={"role": "assistant", "content": answer},
            metadata=metadata,
        )


def _answer(value: object) -> str:
    if not isinstance(value, str):
        raise TypeError("correct_answer_num must be text")
    if value not in _NUMBERS:
        raise ValueError("correct_answer_num must be 1, 2, 3, or 4")
    return _LETTERS[_NUMBERS.index(value)]


def _ds(value: object) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        stamp = value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)
        return stamp.astimezone(timezone.utc).isoformat()
    if isinstance(value, str) and value:
        return value
    raise TypeError("ds must be text or a timestamp")


__all__ = ["LANGUAGES", "BelebeleNormalization"]
