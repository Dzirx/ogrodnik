"""Etap 5 (architektura, sekcja 8): klient LLM do ekstrakcji statements.

Model dostaje context_bundle + liste number_candidates (z indeksem) i wybiera
ktory kandydat odpowiada jakiemu pojeciu - nigdy nie zwraca wlasnych liczb.
"""

import json

from openai import OpenAI

from app.config import settings
from app.extraction.numbers import NumberCandidate

PROMPT_VERSION = "b3-v1"
MODEL_NAME = "gpt-4o-mini"

STATEMENT_KINDS = [
    "descriptive_fact",
    "recommendation",
    "practice_observation",
    "opinion",
    "regulatory_instruction",
    "procedure",
    "irrelevant_or_administrative",
]

ASSERTION_MODES = [
    "is",
    "should",
    "must",
    "may",
    "author_recommends",
    "speaker_observes",
    "speaker_opines",
    "conditional",
    "uncertain",
]

RESPONSE_SCHEMA = {
    "type": "object",
    "properties": {
        "statements": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "statement_kind": {"type": "string", "enum": STATEMENT_KINDS},
                    "subject_text": {"type": "string"},
                    "concept_code": {"type": ["string", "null"]},
                    "number_candidate_index": {"type": ["integer", "null"]},
                    "value_text": {"type": ["string", "null"]},
                    "conditions_raw": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "dimension_hint": {"type": "string"},
                                "value_text": {"type": "string"},
                            },
                            "required": ["dimension_hint", "value_text"],
                            "additionalProperties": False,
                        },
                    },
                    "assertion_mode": {"type": "string", "enum": ASSERTION_MODES},
                    "evidence_quote": {"type": "string"},
                },
                "required": [
                    "statement_kind",
                    "subject_text",
                    "concept_code",
                    "number_candidate_index",
                    "value_text",
                    "conditions_raw",
                    "assertion_mode",
                    "evidence_quote",
                ],
                "additionalProperties": False,
            },
        }
    },
    "required": ["statements"],
    "additionalProperties": False,
}

SYSTEM_PROMPT = """Jestes systemem ekstrakcji faktow o uprawie pomidora z tekstu zrodlowego.

Zasady:
- NIE wymyslaj liczb. Jesli current_text zawiera liczbe uzyta w twierdzeniu, podaj jej index z number_candidates - nigdy nie przepisuj wartosci osobno.
- evidence_quote musi byc dokladnym, krotkim cytatem z current_text (nie z previous_text/next_text).
- Jesli zdanie jest opinia, obserwacja praktyka albo zalezy od lokalnych warunkow ("moim zdaniem", "u nas", "zaobserwowalem"), ustaw assertion_mode na speaker_opines/speaker_observes/conditional - nigdy 'is'.
- Jesli current_text nie zawiera zadnego istotnego twierdzenia (dane administracyjne, spis treasci, goly naglowek), zwroc puste statements albo jeden wpis statement_kind=irrelevant_or_administrative.
- concept_code ustawiaj TYLKO gdy twierdzenie opisuje mierzalna, porownywalna wielkosc (roslina + pojecie + wartosc + warunek) - czyli cos co mogloby wystapic w wielu zrodlach z rozna wartoscia i miec sens porownania (np. temperatura, pH, odstep, termin, czas trwania). Jesli to instrukcja krok-po-kroku, nazwa metody/preparatu, obserwacja bez wartosci albo szczegol proceduralny bez sensownego porownania - zwroc concept_code=null (statement i tak zostanie zapisany, po prostu bez fact).
- uzyj istniejacego kodu z known_concepts TYLKO jesli znaczenie jest precyzyjnie takie samo (np. "temperatura_kielkowania" to temperatura kielkowania NASION, nie temperatura wzrostu rozsady czy powietrza w innej fazie) - w razie niepewności zaproponuj nowy kod jako "new:krotka_etykieta" zamiast naciagac na podobny istniejacy. Nowy kod zawsze pisz po polsku, bez diakrytykow, snake_case.
- conditions_raw: surowe frazy warunkow dokladnie tak jak w tekscie (np. "pod oslonami") - nie mapuj ich samodzielnie na kody, to robi kolejny etap.
- Jeden blok tekstu moze zawierac kilka odrebnych twierdzen - zwroc wszystkie jako osobne elementy statements.
"""


def _client() -> OpenAI:
    return OpenAI(api_key=settings.openai_api_key)


def extract_statements(
    context_bundle: dict,
    number_candidates: list[NumberCandidate],
    known_concepts: list[dict],
    known_dimensions: list[dict],
) -> dict:
    """known_concepts/known_dimensions: [{"code":..., "label":...}, ...] - model
    dostaje etykiety, nie tylko kody, inaczej dopasowuje po zbieznosci nazwy
    zamiast znaczenia (np. "temperatura_kielkowania" do kazdej "temperatury")."""
    user_payload = {
        "heading_path": context_bundle["heading_path"],
        "current_text": context_bundle["current_text"],
        "previous_text": context_bundle["previous_text"],
        "next_text": context_bundle["next_text"],
        "related_visual_caption": context_bundle["related_visual_caption"],
        "number_candidates": [
            {"index": c.index, "raw": c.raw, "parsed": c.parsed} for c in number_candidates
        ],
        "known_concepts": known_concepts,
        "known_condition_dimensions": known_dimensions,
    }

    response = _client().chat.completions.create(
        model=MODEL_NAME,
        messages=[
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": json.dumps(user_payload, ensure_ascii=False)},
        ],
        response_format={
            "type": "json_schema",
            "json_schema": {"name": "statement_extraction", "schema": RESPONSE_SCHEMA, "strict": True},
        },
    )
    return json.loads(response.choices[0].message.content)
