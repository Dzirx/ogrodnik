"""Etap C generowanie (architektura §8 Etap 8, §9.3): LLM dostaje TYLKO
context_bundles i eligible facts/statements znalezione przez retrieval dla
danej sekcji - nigdy calej bazy wiedzy. Model: gpt-4o (nie gpt-4o-mini jak
w ekstrakcji Etapu B - decyzja potwierdzona z uzytkownikiem, synteza prozy z
wielu faktow wymaga wyzszej jakosci niz klasyfikacja jednego zdania).

Enum na fact_refs/evidence_refs/statement_refs jest budowany DYNAMICZNIE per
wywolanie z id-ow faktycznie przekazanych w kontekscie tej sekcji - model nie
moze zwrocic id, ktorego nie widzial, wymuszone na poziomie API (strict
json_schema, wzorzec juz uzywany w app/extraction/llm.py). To jest "defense
in depth": nie zwalnia audit.py z ponownej, pelnej kontroli (stan bazy moze
sie zmienic miedzy retrievalem a audytem).
"""

import json

from openai import OpenAI

from app.config import settings

PROMPT_VERSION = "c4-v2"
MODEL_NAME = "gpt-4o"

SYSTEM_PROMPT = """Jestes systemem generujacym material edukacyjny o uprawie pomidora na podstawie WYLACZNIE przekazanego kontekstu.

Zasady:
- NIE wpisuj zadnej liczby wprost w text_template. Kazda liczba, ktora ma sie znalezc w tekscie, musi byc slotem w formacie {{FACT:f_ID}}, gdzie f_ID jest jednym z podanych identyfikatorow faktow. Nigdy nie pisz liczby jako gołego tekstu.
- fact_refs musi zawierac DOKLADNIE te same identyfikatory f_ID, ktore uzyles jako sloty {{FACT:...}} w text_template tego bloku - ani jednego wiecej, ani mniej.
- Kazdy blok z jakakolwiek trescia faktograficzna MUSI miec niepuste evidence_refs, wskazujace dowod(y) uzasadniajace ten blok.
- Uzywaj WYLACZNIE identyfikatorow (fact/evidence/statement) podanych w danych wejsciowych tej sekcji - nigdy nie wymyslaj innych, nawet jesli wydaja sie prawdopodobne.
- Jesli sekcja dotyczy kilku tematow (topics), kazdy temat powinien byc omowiony, ale mozesz polaczyc je w jeden lub kilka akapitow.
- Nie pisz nic, czego nie potwierdza przekazany kontekst - zero wlasnej wiedzy o uprawie pomidora poza tym, co dostales.
- Zwroc kilka krotkich akapitow (blocks), nie jeden dlugi tekst bez struktury.
- Kazdy fakt/statement w danych wejsciowych ma pole "condition_label". Jesli condition_label jest NIEPUSTY, fakt dotyczy KONKRETNEGO warunku (np. "Pod oslonami") - to NIE jest uniwersalna prawda. W tekscie musisz wprost nazwac ten warunek (np. "Pod oslonami: ..."), nigdy nie pisz go tak, jakby dotyczyl kazdej uprawy.
- Jesli dla jednego tematu dostajesz kilka faktow z ROZNYMI condition_label, NIE laczysz ich w jedno stwierdzenie. Napisz OSOBNY blok dla kazdego wariantu warunku, i w kazdym takim bloku fact_refs/evidence_refs moga wskazywac WYLACZNIE fakty/dowody z tego jednego wariantu (nigdy nie miksuj faktow o roznych warunkach w jednym bloku).
- Jesli condition_label jest pusty (brak warunku w zrodle), mozesz pisac stwierdzenie ogolne bez zawezania.
"""


def _client() -> OpenAI:
    return OpenAI(api_key=settings.openai_api_key)


def _collect_offered_ids(context: dict) -> tuple[list[str], list[str], list[str]]:
    fact_ids: list[str] = []
    evidence_ids: list[str] = []
    statement_ids: list[str] = []

    for topic in (context.get("topics") or {}).values():
        for fact in topic.get("facts", []):
            fact_ids.append(fact["id"])
            evidence_ids.append(fact["evidence_id"])

    statements_block = context.get("statements")
    if statements_block:
        for statement in statements_block.get("statements", []):
            statement_ids.append(statement["id"])
            evidence_ids.append(statement["evidence_id"])

    return fact_ids, sorted(set(evidence_ids)), statement_ids


def _ref_array_schema(ids: list[str]) -> dict:
    if ids:
        return {"type": "array", "items": {"type": "string", "enum": ids}}
    return {"type": "array", "items": {"type": "string"}, "maxItems": 0}


def _build_response_schema(fact_ids: list[str], evidence_ids: list[str], statement_ids: list[str]) -> dict:
    return {
        "type": "object",
        "properties": {
            "blocks": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "type": {"type": "string", "enum": ["paragraph"]},
                        "text_template": {"type": "string"},
                        "fact_refs": _ref_array_schema(fact_ids),
                        "evidence_refs": _ref_array_schema(evidence_ids),
                        "statement_refs": _ref_array_schema(statement_ids),
                    },
                    "required": ["type", "text_template", "fact_refs", "evidence_refs", "statement_refs"],
                    "additionalProperties": False,
                },
            }
        },
        "required": ["blocks"],
        "additionalProperties": False,
    }


def generate_section(section_code: str, context: dict) -> dict:
    fact_ids, evidence_ids, statement_ids = _collect_offered_ids(context)
    schema = _build_response_schema(fact_ids, evidence_ids, statement_ids)

    user_payload = {"section_code": section_code, "context": context}

    response = _client().chat.completions.create(
        model=MODEL_NAME,
        messages=[
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": json.dumps(user_payload, ensure_ascii=False)},
        ],
        response_format={
            "type": "json_schema",
            "json_schema": {"name": "document_section", "schema": schema, "strict": True},
        },
    )
    return json.loads(response.choices[0].message.content)
