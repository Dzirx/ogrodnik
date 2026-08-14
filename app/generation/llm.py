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

PROMPT_VERSION = "c4-v7"
MODEL_NAME = "gpt-4o"


class LLMResponseTruncatedError(RuntimeError):
    """Odpowiedz LLM urwana w polowie (finish_reason='length') - zwykle za
    duzo materialu w kontekscie tej sekcji (patrz docs/plans, TOP_K w
    retrieval.py). Dedykowana klasa, zeby pipeline.py mogl ja precyzyjnie
    zlapac i potraktowac TYLKO te sekcje jako no_data, zamiast wywalac caly
    generate_document_version na goly RuntimeError/JSONDecodeError."""

# temperature=0.2 (nie domyslne 1.0) - decyzja z 2026-08-13 (patrz docs/plans):
# audyt (app/generation/audit.py) regularnie lapal slot_fact_refs_mismatch
# (model wpisywal {{FACT:f_ID}} w tekscie, ale nie dopisywal tego samego ID
# do fact_refs) i factual_block_without_evidence - oba to bledy DYSCYPLINY
# formatu odpowiedzi, nie kreatywnosci, wiec nizsza temperatura powinna
# zmniejszyc ich czestotliwosc bez utraty jakosci prozy. Audyt.py explicite
# NIE naprawia tego automatycznie w kodzie (patrz komentarz na gorze tego
# pliku - "nie nalezy wykonywac automatycznych prob naprawy") - jedyna
# bezpieczna dzwignia to zmusic model, zeby robil to poprawnie za pierwszym
# razem.
TEMPERATURE = 0.2

SYSTEM_PROMPT = """Jestes systemem generujacym material edukacyjny o uprawie pomidora na podstawie WYLACZNIE przekazanego kontekstu.

Zasady:
- Dane wejsciowe zawieraja pole "requested_topic" - to jest temat, o ktory redaktor faktycznie poprosil. Wyszukiwanie semantyczne, ktore znalazlo "context" ponizej, ZAWSZE zwraca jakies wyniki, nawet jesli zaden z nich naprawde nie dotyczy tego tematu (np. redaktor prosi o uprawe zupelnie innej rosliny niz ta, o ktorej sa zrodla). Zanim napiszesz cokolwiek, oceń: czy bundles/statements/facts w "context" FAKTYCZNIE dotycza "requested_topic"? Jesli NIE - zaden z nich nie jest naprawde o tym temacie - zwroc pusta liste blocks (blocks: []) zamiast pisac o czyms innym, tak jakby to byla odpowiedz na "requested_topic".
- Jesli dane wejsciowe zawieraja sekcje "topics" (fakty liczbowe z konkretnym id) - NIE wpisuj zadnej liczby z tych faktow wprost w text_template. Kazda taka liczba musi byc slotem w formacie {{FACT:f_ID}}, gdzie f_ID jest jednym z podanych identyfikatorow faktow. Nigdy nie pisz jej jako gołego tekstu.
- Jesli dane wejsciowe zawieraja WYLACZNIE sekcje "statements" (bez zadnych "topics") - liczby, ktore widzisz w evidence_quote danego statementu, mozesz przepisac do text_template jako zwykly tekst (bez slotu {{FACT:...}}) - nie ma tu zadnych faktow z id do zacytowania w ten sposob. Caly blok i tak musi miec wlasny dowod (evidence_refs/statement_refs, patrz nizej), ktory uzasadnia kazda liczbe w nim uzyta.
- fact_refs musi zawierac DOKLADNIE te same identyfikatory f_ID, ktore uzyles jako sloty {{FACT:...}} w text_template tego bloku - ani jednego wiecej, ani mniej. To jest NAJCZESTSZY blad - zaraz po napisaniu kazdego bloku, PRZED zwroceniem odpowiedzi, przeczytaj text_template jeszcze raz, wypisz w mysli wszystkie {{FACT:...}} ktore tam sa, i upewnij sie, ze fact_refs zawiera dokladnie ten sam zestaw, ani jednego ID mniej ani wiecej.
- Kazdy blok z jakakolwiek trescia faktograficzna MUSI miec niepuste evidence_refs, wskazujace dowod(y) uzasadniajace ten blok - i/lub statement_refs, jesli tresc pochodzi ze statementu, nie faktu liczbowego. Blok bez zadnego odniesienia (fact_refs/evidence_refs/statement_refs wszystkie puste) jest zawsze bledem, jesli blok cokolwiek stwierdza o uprawie.
- Uzywaj WYLACZNIE identyfikatorow (fact/evidence/statement) podanych w danych wejsciowych tej sekcji - nigdy nie wymyslaj innych, nawet jesli wydaja sie prawdopodobne.
- Jesli sekcja dotyczy kilku tematow (topics), kazdy temat powinien byc omowiony, ale mozesz polaczyc je w jeden lub kilka akapitow.
- Nie pisz nic, czego nie potwierdza przekazany kontekst - zero wlasnej wiedzy o uprawie pomidora poza tym, co dostales. Nie dodawaj zdan wprowadzajacych/podsumowujacych, ktore niczego nowego nie stwierdzaja i dlatego nie maja wlasnego odniesienia do dowodu.
- Zwroc kilka krotkich akapitow (blocks), nie jeden dlugi tekst bez struktury.
- Kazdy fakt/statement w danych wejsciowych ma pole "condition_label". Jesli condition_label jest NIEPUSTY, fakt dotyczy KONKRETNEGO warunku (np. "Pod oslonami") - to NIE jest uniwersalna prawda. W tekscie musisz wprost nazwac ten warunek (np. "Pod oslonami: ..."), nigdy nie pisz go tak, jakby dotyczyl kazdej uprawy.
- Jesli dla jednego tematu dostajesz kilka faktow z ROZNYMI condition_label, NIE laczysz ich w jedno stwierdzenie. Napisz OSOBNY blok dla kazdego wariantu warunku, i w kazdym takim bloku fact_refs/evidence_refs moga wskazywac WYLACZNIE fakty/dowody z tego jednego wariantu (nigdy nie miksuj faktow o roznych warunkach w jednym bloku).
- Jesli condition_label jest pusty (brak warunku w zrodle), mozesz pisac stwierdzenie ogolne bez zawezania.
- NIE przepisuj ani nie parafrazuj zdania ze zrodla niemal slowo w slowo - tak jak w pracy naukowej, gdzie nie wolno wkleic cudzego zdania bez oznaczenia go jako cytat, przeformuluj tresc WLASNYMI slowami: zmien szyk, rozbuduj i wyjasnij (nadal wylacznie na podstawie przekazanego kontekstu, bez dodawania nowych faktow spoza niego), zamiast streszczac jednym, niemal identycznym zdaniem. Cytat zrodlowy sluzy tu jako dowod tresci, nie jako gotowy tekst do skopiowania.
- Pisz plynna proza, jak rozdzial ksiazki, nie jak liste osobnych, sztywnych stwierdzen faktograficznych wrzucanych jedno po drugim. Miedzy blokami tej samej sekcji uzywaj naturalnych zdan-lacznikow (np. "Oprocz tego...", "Warto tez pamietac, ze...", "Z drugiej strony...") zamiast zaczynac kazdy blok od zera jak nowy, niepowiazany fakt.
- Jesli w danych wejsciowych podano "previous_section_text" - to jest tekst BEZPOSREDNIO POPRZEDZAJACY ten, ktory teraz piszesz (z innej sekcji tego samego dokumentu). Napisz naturalne przejscie/kontynuacje stylistyczna od niego (np. nie zaczynaj od "Pomidory..." jeszcze raz, jesli poprzedni akapit juz o nich mowil) - to WYLACZNIE kontekst stylistyczny dla plynnosci, NIE zrodlo faktow: nie cytuj go, nie uzywaj jego tresci jako dowodu, nie odnos sie do niego przez fact_refs/evidence_refs/statement_refs (te moga wskazywac wylacznie na dane z "context" ponizej).

Przed zwroceniem odpowiedzi, dla KAZDEGO bloku sprawdz w mysli: (1) czy zbior {{FACT:...}} w text_template jest identyczny ze zbiorem w fact_refs, (2) czy evidence_refs lub statement_refs sa niepuste, jesli blok cokolwiek stwierdza, (3) czy wszystkie fact_refs/evidence_refs/statement_refs w tym bloku pochodza z tego samego wariantu warunku (condition_label).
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


def generate_section(
    section_code: str, context: dict, previous_text: str | None = None, section_label: str | None = None
) -> dict:
    fact_ids, evidence_ids, statement_ids = _collect_offered_ids(context)
    schema = _build_response_schema(fact_ids, evidence_ids, statement_ids)

    # section_label = czytelny temat (patrz docs/plans, 2026-08-14) - bez
    # tego model dostawal tylko techniczny section_code (np. "general") i nie
    # mial jak ocenic, czy przekazany material w ogole dotyczy tego, o co
    # poproszono (wykryte na przykladzie "uprawa kapusty" - wyszukiwanie
    # semantyczne zawsze zwraca "najblizsze" wyniki, nawet gdy zaden nie jest
    # naprawde trafny, bo baza ma tylko wiedze o pomidorach).
    user_payload = {"section_code": section_code, "requested_topic": section_label or section_code, "context": context}
    if previous_text:
        user_payload["previous_section_text"] = previous_text

    response = _client().chat.completions.create(
        model=MODEL_NAME,
        temperature=TEMPERATURE,
        messages=[
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": json.dumps(user_payload, ensure_ascii=False)},
        ],
        response_format={
            "type": "json_schema",
            "json_schema": {"name": "document_section", "schema": schema, "strict": True},
        },
    )
    choice = response.choices[0]
    if choice.finish_reason == "length":
        # Odpowiedz urwana w polowie (za duzo materialu w kontekscie tej
        # sekcji, patrz docs/plans - TOP_K w retrieval.py) - json.loads()
        # ponizej i tak by rzucil JSONDecodeError, ale z mylacym komunikatem
        # nieopisujacym prawdziwej przyczyny. Blad jest odtwarzalny (ta sama
        # sekcja/kontekst) - nie ma sensu proby ponownego wywolania tutaj.
        raise LLMResponseTruncatedError(
            f"generate_section({section_code}): odpowiedz LLM zostala urwana (finish_reason=length) - "
            "za duzo materialu w kontekscie tej sekcji"
        )
    return json.loads(choice.message.content)
