# Etap B: fakty i kolejka weryfikacji

## Kontekst

Etap A (zakończony, 7 commitów, `docs/plans/etap-a-source-ingest.md`) dał nam
2669 zaindeksowanych `source_blocks` z 7 źródeł, ale system nie wie jeszcze,
co w tych blokach jest faktem, a co administracyjnym szumem. Etap B pierwszy
raz wywołuje LLM: zamienia surowy tekst źródeł w `source_statements`/`facts`
z dowodem, warunkiem i statusem, oraz buduje kolejkę do ręcznej weryfikacji
niejednoznaczności. To fundament pod Etap C (generowanie materiału) — bez
zatwierdzonych faktów nie ma z czego generować sekcji z liczbami.

Zakres wynika z architektury (`architektura-mvp-v3 (1).md`, sekcje 6.2-6.4, 7,
8 Etapy 4-7, §15 "Etap B"). Kluczowe ustalenia z analizy dokumentu:

- **`structured_records` to Etap E, nie B** (kryterium akceptacji #10) — bloki
  `table_candidate` (programy ochrony) są w Etapie B po prostu pomijane przez
  ekstraktor, niezależnie od źródła.
- **Ekstrakcja jest operacją per `source_version`** (jak `ingest_source_version`
  w Etapie A), nie per temat materiału — silnik jest ogólny, uruchamiamy go
  najpierw na 1-2 źródłach do weryfikacji, potem skalujemy (ta sama dyscyplina
  co w Etapie A).
- **`context_bundles` jako trwała tabela to Etap C** (§15 wymienia "budowanie
  i zapis audytowalnego context_bundle" wyłącznie pod Etapem C) — w Etapie B
  pakiet kontekstu dla LLM budujemy efemerycznie (funkcja, nie tabela);
  audytowalność zapewnia `evidence` + walidacja deterministyczna.
- **LLM do ekstrakcji: OpenAI (ten sam klucz co embeddingi)**, model
  `gpt-4o-mini` — decyzja potwierdzona z użytkownikiem.

## Model danych — nowe tabele

Zgodnie z §6.2/§6.3/§6.4, bez `structured_records`:

```
subjects               id, workspace_id, name, category, parent_id, status
concepts               id, workspace_id, code, label, data_type, canonical_unit, status
concept_aliases        id, concept_id, alias_text, scope, confirmed_by, status
condition_dimensions   id, workspace_id, code, label, status
condition_values       id, dimension_id, code, label, parent_value_id, status
condition_aliases      id, dimension_id, value_id, alias_text, scope, confirmed_by, status
pipeline_runs          id, run_type, input_version_id, model_name, prompt_version, code_version, started_at, finished_at, status
source_statements      id, source_version_id, subject_id, statement_kind, assertion_mode, text, evidence_id, conditions_json, extraction_run_id, status
facts                  id, source_statement_id, subject_id, concept_id, original_value_json, normalized_value_json, original_value_text, conditions_json, context_signature, status, review_reason
fact_evidence          fact_id, evidence_id, role
decisions              id, task_id, decision_type, payload_json, decided_by, decided_at, note
comparison_runs        id, subject_id, concept_id, created_at, algorithm_version
conflict_groups        id, comparison_run_id, subject_id, concept_id, classification, context_state, status
conflict_members       conflict_group_id, fact_id
```

`evidence` (istnieje od Etapu A, dotąd puste) zaczyna być wypełniane w tym
etapie. `review_tasks` (Etap A) dostaje nowe `task_type`: `extraction_review`,
`condition_review`, `conflict_review`.

Status statements/facts: `candidate -> approved | pending_review | rejected`,
`approved -> superseded`, zgodnie z tabelą w §6.3. Do porównywania (Etap 7)
dopuszczamy wyłącznie `facts.status = approved`.

**Relacje rozłączności warunków** (§7.1: "wymaga znanej relacji w słowniku
albo decyzji redaktora") nie dostają osobnej tabeli — modelujemy je jako
`decisions.decision_type = "mark_conditions_disjoint"` z `payload_json =
{value_id_a, value_id_b}`, zgodnie z generycznym modelem decyzji z §6.4.

**Wstępny słownik** (nie spekulacja — jedyny znany cel to szablon "Wysiew i
rozsada pomidora" z §9.1 i przykłady z golden setu §14):
- `subjects`: `pomidor` (status=approved)
- `concepts`: `termin_siewu`, `podloze`, `ph`, `temperatura_kielkowania`
  (data_type/canonical_unit wg wartości w źródłach), status=approved
- `condition_dimensions`+`condition_values`: `growing_system`
  (under_cover, open_field, tunnel jako dziecko under_cover — dokładnie
  przykład z §7.1), `substrate` (soil, soilless), `variety_earliness`
  (early, mid, late — nazwa wzięta bezpośrednio z golden setu §14)

## Pipeline (nowy pakiet `app/extraction/`)

Struktura równoległa do `app/ingest/`/`app/indexing/`:

```
app/extraction/
  numbers.py       Etap 4: deterministyczni kandydaci liczb (regex PL:
                    liczby z przecinkiem, zakresy "22-28", "22–28",
                    proporcje "80x40", jednostki degC/cm/dni/tygodni/%)
  context.py       efemeryczny context_bundle: heading_path, biezacy blok,
                    poprzedni/nastepny blok w tej samej sekcji (po
                    section_id+sequence_no - wzorzec z Etapu A), podpis
                    powiazanego source_visual_asset jesli block.visual_asset_id
  llm.py           klient OpenAI (gpt-4o-mini), structured output: lista
                    statements per blok, PROMPT_VERSION do pipeline_runs
  validate.py       Etap 5 walidacja: cytat w bloku, kandydat liczby istnieje
                    i ma jednostke, dowod nie wychodzi poza biezacy blok
  pipeline.py       extract_facts_for_version(source_version_id): iteruje
                    source_blocks (bez table_candidate), buduje kontekst+
                    kandydatow, woła LLM, waliduje, zapisuje
                    source_statements/facts/evidence/fact_evidence,
                    tworzy review_task gdy walidacja/warunek niejasny
  conditions.py     Etap 6: mapowanie warunkow na condition_values przez
                    condition_aliases (scope=workspace); nieznane ->
                    candidate + review_task(condition_review)
  compare.py        Etap 7: compare_facts(subject_id, concept_id) wg tabeli
                    z §7.1 (same_value/real_conflict/conditional_variants/
                    unknown_context/needs_review), zapis comparison_runs/
                    conflict_groups/conflict_members, review_task dla
                    unknown_context/real_conflict/needs_review
```

Wpięcie do istniejącej infrastruktury (RQ, wzorzec z `app/worker/tasks.py`):
nowe zadania `extract_facts`, `compare_facts` w tej samej kolejce `ingest`.

### Etap 4 — kandydaci liczb (szczegóły)

```python
@dataclass
class NumberCandidate:
    index: int
    raw: str
    start: int
    end: int
    parsed: dict  # {"type": "scalar|range|ratio", ...,"unit": str|None}

def find_number_candidates(text: str) -> list[NumberCandidate]: ...
```
Kolejność prób: ratio (`80x40`, `80×40`) → range (`22-28`, `22–28`, przecinek
dziesiętny `6,0-6,5`) → scalar (reszta liczb z opcjonalną jednostką z listy:
`°C`/`degC`, `cm`, `mm`, `m`, `dni`, `tygodni`, `%`, `pH`). Kod NIE wymyśla
znaczenia liczby — tylko pozycję i sparsowaną wartość.

### Etap 5 — ekstrakcja (schema LLM)

Model dostaje: `heading_path`, `current_text`, `previous_text`/`next_text`
(mogą być `null`), `related_visual_caption` (tylko gdy formalnie powiązany),
listę `number_candidates` (z `index`), listę znanych `concepts.code` i
`condition_dimensions.code` do wyboru (plus możliwość zaproponowania nowego).
Zwraca `{"statements": [...]}`, każdy z: `statement_kind`, `subject_text`,
`concept_code` (istniejący albo `new:<proponowana_etykieta>`),
`number_candidate_index` (nullable), `value_text` (dla type=list/text),
`conditions_raw` (`[{dimension_hint, value_text}]`), `assertion_mode`,
`evidence_quote`.

### Etap 5 — walidacja (deterministyczna, przed zapisem)

1. `evidence_quote` jest dosłownym podciągiem `current_text` (nie prev/next).
2. jeśli podano `number_candidate_index` — istnieje na liście kandydatów tego
   bloku; jeśli `concepts.canonical_unit` jest ustawiony a kandydat ma inną/
   brak jednostki → `pending_review`.
3. `concept_code` zaczynający się od `new:` → tworzy `concepts` ze
   `status=candidate` (nie automatycznie globalny fakt słownikowy, §6.2).
4. każdy nieprzechodzący testu wpis dostaje `status=pending_review` +
   `review_reason` + `review_task(extraction_review)`, zamiast trafić do
   generowania (§8 Etap 5, kryterium #12 pilnowane już w tym miejscu, nie
   dopiero w Etapie C).

### Etap 6 — warunki

`conditions_raw` mapowane przez `condition_aliases` (scope=workspace). Brak
mapowania → `condition_values(status=candidate)` + jeden
`review_task(condition_review)` per nierozpoznana fraza (nie per fakt — jedno
pytanie może dotyczyć wielu faktów, kryterium #8). Po decyzji (`decisions`)
kolejne fakty z tą samą frazą automatycznie mapują się przez nowy alias.

`context_state` faktu: `complete` tylko gdy wszystkie zgłoszone wymiary są
`mapped`; `unknown` gdy jest surowa fraza nierozpoznana; `not_stated` gdy
źródło nie wspomniało wymiaru wcale (bez zgadywania). `context_signature`
liczony wyłącznie dla `complete`.

### Etap 7 — porównanie

`compare_facts(subject_id, concept_id)` implementuje dokładnie tabelę z §7.1:
brak zatwierdzonego faktu → nie używaj; niepełny/nieznany kontekst →
`unknown_context` (jedno `review_task` niezależnie od liczby faktów);
pełny+ta sama sygnatura+ta sama wartość → `same_value`; pełny+ta sama
sygnatura+inna wartość → `real_conflict` (→ `review_task`); pełne+jawnie
rozłączne (wg `decisions.mark_conditions_disjoint`) → `conditional_variants`;
pełne+nakładające się/nieznana relacja → `needs_review` (→ `review_task`).
Żadna tolerancja liczbowa jako domyślne scalanie (§7.3).

## Kolejność wdrożenia

**B1 — Migracje i słownik startowy**
14 nowych tabel + seed (`subjects`/`concepts`/`condition_dimensions`/
`condition_values` wymienione wyżej). Weryfikacja: `alembic upgrade head`,
zapytanie potwierdzające obecność `pomidor`/`temperatura_kielkowania`/
`variety_earliness` ze statusem `approved`.

**B2 — Kandydaci liczb**
`app/extraction/numbers.py` + testy pytest na przykładach z golden setu
(„22–28°C”, „6,0-6,5”, „40-60 cm”, „80x40 cm”, liczby bez jednostki).

**B3 — Context bundle + klient LLM**
`app/extraction/context.py`, `app/extraction/llm.py` (schema, prompt,
`PROMPT_VERSION`). Weryfikacja: wywołanie na 2-3 realnych blokach z korpusu,
ręczny przegląd surowej odpowiedzi.

**B4 — Walidacja i zapis + CLI**
`app/extraction/validate.py`, `app/extraction/pipeline.py`, RQ task
`extract_facts`, CLI `extract-facts <source_version_id>`. Weryfikacja:
uruchomienie na źródle `pomidory-uprawa-amatorska-w-ogrodzie` (najbogatszym w
konkretne fakty), przegląd wynikowych `source_statements`/`facts` względem
tekstu źródłowego.

**B5 — Warunki**
`app/extraction/conditions.py` wpięte w pipeline. Weryfikacja: fraza „pod
osłonami” mapuje się na `growing_system=under_cover`; nieznana fraza tworzy
jeden `review_task`, a po decyzji kolejne wystąpienia mapują się automatycznie
(kryterium #9).

**B6 — Kolejka decyzji**
CLI `list-review-tasks [--type]`, `decide <task_id> <decision_type> [--payload]`
zapisujące `decisions` i cykl statusów. Weryfikacja: pełny cykl
`candidate -> pending_review -> approved` na kilku realnych faktach.

**B7 — Porównanie**
`app/extraction/compare.py`, CLI `compare-facts --concept <code>`.
Weryfikacja na golden set: pH 6,0–6,5 w dwóch źródłach → `same_value`
(dwa dowody); 22–28°C i 20–22°C bez pełnego kontekstu → `unknown_context`
(jedno zadanie w kolejce, nie automatyczny wariant).

**B8 — Widok w UI**
Rozszerzenie `app/api/routers/viewer.py`: lista `review_tasks` (otwarte),
lista faktów per `concept` z dowodami i statusem. Bez formularzy — tylko
odczyt, akcje przez CLI (zgodnie z "prosty interfejs webowy").

**B9 — Testy i weryfikacja end-to-end**
`tests/test_numbers.py`, `tests/test_validate.py`, `tests/test_compare.py`
(bez LLM - zamockowany, jak `test_qdrant_sync_idempotent.py` w Etapie A).
Uruchomienie `extract-facts` na 2-3 źródłach, ręczna weryfikacja względem
przypadków z §14, sprawdzenie kryteriów #6/#7/#8/#9/#11.

## Poza zakresem tego planu

`structured_records` programów ochrony (Etap E), generowanie materiału i
`DocumentIR` (Etap C), wersjonowanie dokumentu (Etap D), pełny system
konwersji jednostek poza prostym sprawdzeniem zgodności.

## Ryzyka / koszt

Ekstrakcja LLM na całym korpusie (2669 bloków, pomijając `table_candidate`)
kosztowałaby więcej niż embeddingi z Etapu A (structured completion, nie tylko
embedding) — zaczynamy od 1-2 źródeł (B4), skalujemy na resztę tylko po
weryfikacji jakości na golden set (B9), żeby nie wydać budżetu na ekstrakcję
z treści administracyjnej/nieistotnej.
