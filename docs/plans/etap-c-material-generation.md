# Etap C: generowanie materiału

> Ten dokument opisuje Etap C **tak, jak został faktycznie zaimplementowany**
> (zaktualizowany po wdrożeniu i po weryfikacji zgodności z architekturą) —
> nie jest to już tylko plan sprzed implementacji. Sekcja "Historia zmian
> względem pierwszej wersji planu" na końcu wyjaśnia, co i dlaczego się
> zmieniło w trakcie budowy.

## Kontekst

Etap A (zakończony, `docs/plans/etap-a-source-ingest.md`) dał strukturę
źródeł i indeks Qdrant. Etap B (zakończony, `docs/plans/etap-b-facts-and-review-queue.md`)
dał zatwierdzone `facts` z dowodem, warunkiem i wynikiem porównania
(`conflict_groups`). Etap C pierwszy raz zamienia tę wiedzę w gotowy materiał:
retrieval przez Qdrant, `DocumentIR` zwracany przez LLM, audyt deterministyczny
i finalny PDF z sekcją "Źródła i dowody". Bez tego etapu zatwierdzone fakty
zostają tylko w bazie.

Zakres wynika z architektury (`architektura-mvp-v3 (1).md`, §8 Etap 8, §9,
§15 "Etap C"). **Etap C wymagał też dwóch drobnych zmian w kodzie Etapu B**
(`app/extraction/decisions.py`, `app/extraction/compare.py`) — to nie było
planowane na starcie, ale okazało się konieczne (patrz "Historia zmian"
poniżej). To jedyne miejsca, w których Etap C wykracza poza pakiet
`app/generation/`.

## Kluczowe ustalenia (zweryfikowane w działającym kodzie)

- **Retrieval jest per sekcja szablonu i per wymagany temat (`concept.code`)**
  — zgodnie z §9.2. Zapytanie do Qdrant to `subject.name + concept.label +
  section.label`. `TOP_K = 20` (empirycznie zwiększone z 8 — na realnych
  danych blok z jedynym zatwierdzonym faktem dla `temperatura_kielkowania`
  wypadał na pozycji ~10 w wynikach; fałszywe trafienia poza tym są
  nieszkodliwe, bo odsiewa je grounding przez `eligible_facts`).
- **`context_bundles` jest teraz trwałą tabelą, budowaną LENIWIE** — tylko
  dla bloków, które faktycznie dały trafienie zatwierdzonego faktu/statementu
  (nie dla każdego wyniku Qdrant — Qdrant indeksuje też `table_candidate`,
  dla których Etap B nigdy nie tworzy `Evidence`/`Fact`). Idempotentne przez
  `UniqueConstraint(source_block_id, context_hash)` (migracja `a2a2f229b703`).
- **"Fakt użyteczny do generowania" (`eligibility.py::eligible_facts`) wymaga
  CZTERECH warunków**, nie trzech: `Fact.status == 'approved'`,
  `Concept.status == 'approved'`, fakt nie w otwartym `conflict_group`, oraz
  `effective_signature(fact) is not None` — czwarty warunek wyklucza fakty z
  `conditions_json.context_state == 'unknown'` (warunek zgłoszony w źródle,
  ale jeszcze niezmapowany na `condition_values`); taki fakt jest już
  `approved`, ale nie wiadomo, czy jest uniwersalny czy warunkowy, więc nie
  może być użyty. `effective_signature` to funkcja publiczna z
  `app/extraction/compare.py` (Etap B), reużyta tu bez duplikowania logiki.
- **Warunki (`conditions_json`) są przekazywane do LLM jako `condition_label`**
  (czytelna etykieta z `condition_values.label`, pusta dla `not_stated`) —
  dopisane do każdego faktu/statementu w kontekście. Prompt (`llm.py`,
  `PROMPT_VERSION = "c4-v2"`) nakazuje modelowi nazwać warunek w tekście, gdy
  niepusty, i nigdy nie łączyć w jeden blok faktów o różnych warunkach.
  `audit.py` to wymusza deterministycznie i strukturalnie (reguła
  `mixed_conditions_in_block`) — nie próbuje weryfikować regexem, czy model
  *napisał* warunek słowami (to nie jest sprawdzalne deterministycznie), tylko
  fizycznie blokuje możliwość zmiksowania referencji z dwóch różnych
  kontekstów w jednym akapicie.
- **LLM nie widzi całej bazy wiedzy** (§8 Etap 8) — dostaje wyłącznie
  `context_bundle` znalezionych bloków i listę eligible facts/statements z
  cytatem dowodowym, per sekcja szablonu.
- **Enum w schemacie OpenAI jest budowany dynamicznie per wywołanie**
  (`llm.py::_build_response_schema`) z identyfikatorów faktycznie
  zaoferowanych tej sekcji — `fact_refs`/`evidence_refs`/`statement_refs`
  mają `enum` ograniczony do tych ID (albo `maxItems: 0`, jeśli nic nie
  zaoferowano). To blokuje halucynację ID na poziomie API OpenAI
  (`strict: true`, wzorzec z `app/extraction/llm.py`) — "defense in depth"
  obok `audit.py`, nie zamiennik audytu.
- **`DocumentIR` nie zawiera liczb w tekście** (§9.3) — model zwraca
  `text_template` ze slotami `{{FACT:f_id}}`; liczba trafia do tekstu
  wyłącznie podczas renderowania. `app/generation/ir.py` (pydantic:
  `DocumentIRBlock`/`DocumentIRSection`/`DocumentIR`) waliduje kształt
  odpowiedzi LLM **natychmiast po jej otrzymaniu w `pipeline.py`** —
  `pydantic.ValidationError` daje czytelny błąd (→ `PipelineRun.status='error'`)
  zamiast potencjalnego `KeyError` później w `audit.py`/`render.py`.
- **Model generujący: OpenAI `gpt-4o`, nie `gpt-4o-mini` z Etapu B** —
  potwierdzone z użytkownikiem.
- **PDF: `weasyprint`** (HTML/CSS → PDF), potwierdzone z użytkownikiem.
  Wymaga bibliotek systemowych w Dockerze — na obrazie `python:3.12-slim`
  (Debian trixie) właściwa nazwa pakietu to `libgdk-pixbuf-2.0-0` (z myślnikiem
  przed `2.0`), **nie** `libgdk-pixbuf2.0-0` — starsza nazwa nie istnieje w
  trixie.
- **`render.py::format_value` formatuje wg jednostki zapisanej w
  `original_value_json`, NIE wg `concept.canonical_unit` i NIE wg
  `normalized_value_json`** — zgodnie z §6.3 ("W MVP nie wykonujemy
  konwersji wymagających wiedzy spoza źródła"). Locator ("strona N" /
  "slajd N" / zakres czasu) rozstrzyga `render.py::get_evidence_locator` po
  `Source.kind` — funkcja współdzielona z `audit.py` (reguła
  `evidence_missing_locator`), żeby nie duplikować logiki.
- **`document_versions.status` ograniczony do `draft` | `blocked`** — pełny
  cykl `needs_review`/`approved` z ręczną redakcją to Etap D.
- **Jeden szablon, hardcoded** — "Wysiew i rozsada pomidora" z §9.1, z
  dopisanymi etykietami sekcji (`label`) dla lepszych zapytań retrievalowych
  i przyszłego UI.

## Model danych — nowe tabele (2 migracje)

```
context_bundles
  id, source_version_id, source_block_id, section_id
  heading_path_json, previous_block_id, next_block_id
  related_visual_asset_ids_json, table_context_json
  locator_json, context_status, context_hash, created_at
  UniqueConstraint(source_block_id, context_hash)

document_versions
  id, source_set_json, document_ir_json, source_manifest_json
  generated_pdf_object_key, prompt_version, model_name
  status, created_at
```

Migracje: `a7f73011bc73` (tabele), `a2a2f229b703` (unique constraint na
`context_bundles`, dodana po fakcie — pierwsza migracja nie miała jej,
bo logika "sprawdź czy istnieje, jak nie – wstaw" w `retrieval.py` wymaga
gwarancji na poziomie bazy, nie tylko aplikacji).

`document_versions.status`: `draft` (audyt przeszedł, PDF wygenerowany) |
`blocked` (audyt nie przeszedł; `document_ir_json = {"violations": [...]}`,
`source_manifest_json`/`generated_pdf_object_key` puste).

## Pakiet `app/generation/` — plik po pliku (stan faktyczny)

```
template.py     TEMPLATE_CODE="wysiew_rozsada_pomidora", TEMPLATE (§9.1):
                4 sekcje z code/label/required_topics. get_template(code).

eligibility.py  eligible_facts(db, subject_id, concept_id) -> list[Fact]:
                4 kryteria (patrz "Kluczowe ustalenia" wyżej). Jedno miejsce
                prawdy uzywane przez retrieval.py i audit.py.

retrieval.py    retrieve_section(db, section, subject) -> SectionRetrieval
                (code, status "has_data"|"no_data", llm_context, source_set).
                Sekcje z required_topics: per topic Qdrant search (TOP_K=20,
                z filtrem _is_content_block wykluczajacym table_candidate) ->
                eligible_facts przefiltrowane do grounded (primary evidence w
                znalezionych blokach) -> jesli PUSTE dla KTOREGOKOLWIEK
                tematu, cala sekcja = no_data BEZ wywolania LLM. Sekcje bez
                required_topics: analogicznie, ale przez zatwierdzone
                SourceStatement bez faktu liczbowego. get_or_create_context_bundle
                buduje trwaly bundle leniwie i idempotentnie. _condition_label
                dopisuje czytelna etykiete warunku do kazdego faktu/statementu.

ir.py           Pydantic DocumentIRBlock/DocumentIRSection/DocumentIR.
                Uzywane w pipeline.py jako brama walidacyjna zaraz po
                odpowiedzi LLM (patrz "Kluczowe ustalenia").

llm.py          generate_section(section_code, context) -> dict. Model
                gpt-4o, PROMPT_VERSION="c4-v2". Dynamiczny enum na
                fact_refs/evidence_refs/statement_refs (tylko zaoferowane
                ID). SYSTEM_PROMPT: zero liczb poza {{FACT:...}}, kazdy
                factograficzny blok ma miec evidence_refs, uzywac tylko
                podanych ID, i NIE laczyc faktow o roznych condition_label
                w jednym bloku.

audit.py        audit_document(db, document_ir, source_set) -> list[dict].
                13 reguł (patrz nizej), wykonywanych PRZED renderem.

render.py       format_value (scalar/range/ratio/text, wg jednostki z
                original_value_json, _fmt_pair zachowuje wspolna precyzje
                dziesietna np. "6,0-6,5"), get_evidence_locator (strona/
                slajd/zakres czasu, wspoldzielone z audit.py),
                render_document -> (html, source_manifest). Markery [Ź1][Ź2]
                numerowane globalnie (kolejnosc pierwszego wystapienia w
                calym dokumencie). document.html jest SAMODZIELNYM
                dokumentem (nie {% extends "base.html" %} — to plik do
                wydruku przez weasyprint, nie strona nawigacyjna).

pdf.py          render_pdf_bytes (weasyprint), store_document_pdf ->
                MinIO (documents/{document_version_id}/generated.pdf).

pipeline.py     generate_document_version(template_code) -> int:
                PipelineRun(run_type="generation") -> per sekcja: retrieval
                -> (jesli has_data) llm.generate_section -> walidacja przez
                ir.py -> zlozenie DocumentIR -> audit_document -> audyt
                czysty: render+pdf, status=draft; audyt z naruszeniami:
                status=blocked, document_ir_json=lista naruszen. Zawsze
                ustawia PipelineRun.status="done"/"error".
```

## Audyt deterministyczny — 13 reguł zaimplementowanych w `audit.py`

1. `slot_fact_refs_mismatch` — sloty `{{FACT:...}}` w tekście muszą się
   zgadzać 1:1 z deklarowanym `fact_refs`.
2. `bare_number_outside_slot` — żadna goła liczba poza slotem.
3. `fact_ref_not_offered` / `evidence_ref_not_offered` / `statement_ref_not_offered`
   — referencja musi być podzbiorem tego, co faktycznie zaoferowano tej
   sekcji (nie tylko "istnieje gdziekolwiek w bazie").
4. `fact_not_approved` — fakt musi mieć `status == 'approved'`.
5. `fact_in_open_conflict` — fakt nie może być w otwartym `conflict_group`.
6. `evidence_not_approved` — `evidence_status == 'approved'`.
7. `evidence_missing_locator` — dowód musi mieć rozwiązywalną
   stronę/slajd/zakres czasu (§9.5 — "nieistniejący... lokalizator").
8. `statement_not_approved` — statement musi mieć `status == 'approved'`.
9. `factual_block_without_evidence` — blok z treścią musi mieć niepuste
   `evidence_refs`.
10. `mixed_conditions_in_block` — jeden blok nie może referencować faktów/
    statementów o różnych `effective_signature` (różnych warunkach).
11. `no_data_section_has_blocks` — sekcja `no_data` musi mieć `blocks == []`
    (retrieval.py już to zapewnia, audit.py tylko weryfikuje spójność).

Decyzja o `no_data` per sekcja jest podejmowana w `retrieval.py`, **przed**
wywołaniem LLM (§9.1: brak danych to `no_data`, nie zachęta do wymyślania) —
nie jest to reguła audytu, tylko wcześniejsza, twardsza blokada.

Bez automatycznej naprawy dopisującej treść (§9.5) — nieprzejście audytu daje
`status=blocked`. Kontrola semantyczna LLM-sędzia (§9.5, opcjonalna) jest
poza zakresem MVP.

## Zmiany w kodzie Etapu B wymagane przez Etap C

- `app/extraction/decisions.py`: `_decide_extraction`/`approve_fact` teraz
  propagują `evidence_status = 'approved'` na powiązany `Evidence`, gdy
  statement/fact zostaje zatwierdzony (wcześniej `evidence_status` nigdy nie
  wychodziło ze stanu `draft` — bez tej poprawki audyt Etapu C zawsze
  blokowałby dokument, niezależnie od jego jakości). Dodana funkcja
  `backfill_evidence_status()` do jednorazowej korekty danych już
  zatwierdzonych przed tą zmianą; CLI: `backfill-evidence-status`.
- `app/extraction/compare.py`: `_effective_signature` (prywatna) stała się
  `effective_signature` (publiczna) — reużyta przez `eligibility.py` i
  `audit.py`, bez duplikowania logiki "co liczy się jako ten sam warunek".

## CLI / RQ / UI

CLI (`app/cli.py`): `backfill-evidence-status`, `generate-document
[--template CODE]`, `list-document-versions [--limit N]`. RQ:
`app/worker/tasks.py` re-eksportuje `generate_document_version` jako
`generate_document`, ta sama kolejka `ingest`.

UI (`app/api/routers/viewer.py` + `app/templates/materials.html`,
`material_detail.html`): `GET /materials` (lista), `GET /materials/{id}`
(szczegóły — `DocumentIR` z klikanymi dowodami odsyłającymi do widoków
Etapu A, albo lista naruszeń gdy `blocked`), `GET /materials/{id}/pdf`
(pobranie). Link "Materiały" dopisany do nawigacji w `base.html`.

## Testy

`tests/test_eligibility.py` (7), `tests/test_audit.py` (14 — po co najmniej
jednym przypadku na każdą regułę + jeden czysto pozytywny),
`tests/test_render.py` (11, w tym `format_value` parametryzowane i etykieta
slajd/strona), `tests/test_generation_pipeline.py` (4 — `draft`, `blocked`,
błąd walidacji `ir.py`, wzorzec mockowania z `tests/test_extraction_pipeline.py`
z Etapu B), plus rozszerzenie `tests/test_decisions.py` o propagację
`evidence_status`. Całość: 115 testów w projekcie, `docker compose exec api
pytest tests/`.

## Poza zakresem tego planu

Pełny cykl redakcyjny `needs_review`/`approved` z ręczną edycją bloków i
ponownym generowaniem szkicu po nowym źródle (Etap D, §10),
`structured_records`/programy ochrony (Etap E), inne szablony materiału poza
"Wysiew i rozsada pomidora", kontrola semantyczna LLM-sędzia jako wymóg (tylko
opcjonalny filtr pomocniczy, §9.5). Zmiany w Etapie B są wyjątkiem od zasady
izolacji między etapami — patrz sekcja wyżej, były konieczne, nie
opcjonalne.

## Ryzyka / koszt — co się faktycznie potwierdziło

Koszt LLM generacji (`gpt-4o`) jest wyższy per wywołanie niż `gpt-4o-mini` z
Etapu B, ale skala jest inna — jedno wywołanie per sekcja szablonu z danymi,
nie per blok całego korpusu. Zależności systemowe `weasyprint` wymagały
korekty nazwy pakietu w Dockerfile (`libgdk-pixbuf-2.0-0`, Debian trixie).
Dane w bazie po Etapie B są bardzo skromne (4 `approved` evidence po
backfillu, 3 `approved` facts) — pełny wygenerowany dokument end-to-end ma
realnie tylko 1 sekcję z treścią (`temperature`), reszta `no_data` — to jest
**poprawne** zachowanie zgodne z §9.1, zmierzone i potwierdzone, nie błąd.
Model bywa niedeterministyczny między wywołaniami (zaobserwowane: ten sam
kontekst dał raz czysty wynik, raz `fact_refs` bez odpowiadającego slotu w
tekście) — audyt poprawnie blokował dokument w tym drugim przypadku, co jest
dowodem, że mechanizm działa na żywych, nie tylko spreparowanych danych.

## Historia zmian względem pierwszej wersji planu

Pierwsza wersja tego dokumentu (przed implementacją) nie przewidziała:

1. **Kroku C1.5** — naprawy `evidence_status` w Etapie B (opisane wyżej) —
   odkrytej podczas budowy `audit.py`, gdy okazało się, że żaden `evidence`
   w bazie nigdy nie miał statusu `approved`.
2. **Trzech odstępstw znalezionych podczas weryfikacji zgodności z
   architekturą** (na żądanie użytkownika, po pierwszym wdrożeniu C1-C9):
   lokalizator ignorujący `Source.kind` (naprawione: `get_evidence_locator`),
   audyt nieblokujący na nierozwiązywalnym lokalizatorze (naprawione: reguła
   `evidence_missing_locator`), warunki nieprzekazywane do LLM (naprawione:
   `condition_label` + `mixed_conditions_in_block`).
3. **Tego, że `ir.py` zostanie napisany, ale nie podłączony** — wykryte przy
   ponownej weryfikacji zgodności; naprawione przez wstawienie walidacji
   `DocumentIRSection` w `pipeline.py` zaraz po odpowiedzi LLM.

Wniosek na przyszłość (dla Etapu D i kolejnych): warto zaplanować krok
"weryfikacja zgodności z architekturą po pierwszym wdrożeniu" jako
świadomy, osobny punkt w kolejności prac, nie tylko na żądanie użytkownika
post factum.
