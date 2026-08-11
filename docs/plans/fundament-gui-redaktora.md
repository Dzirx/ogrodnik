# Fundament GUI redaktora (nad Etapami A–C, przed Etapem D)

## Kontekst

Etapy A (ingest źródeł), B (fakty i kolejka weryfikacji), C (generowanie
materiału, audyt, PDF) są zamknięte. Architektura (`architektura-mvp-v3
(1).md`) mówi o interfejsie dokładnie jeden raz — §5, tabela usług: „FastAPI |
API i prosty interfejs webowy” — bez żadnej specyfikacji, jakie akcje mają być
dostępne z przeglądarki. Etapy A–C przyjęły jedną z możliwych interpretacji:
`app/api/routers/viewer.py` (261 linii) jest w 100% read-only (`grep` za
`@router.post/put/patch/delete` w całym repo zwraca zero wyników), a każda
mutacja — rejestracja źródła, ekstrakcja, decyzja w kolejce weryfikacji,
generowanie materiału — dziś istnieje wyłącznie jako `python -m app.cli
<komenda>`.

Redaktor, dla którego system jest budowany, **nie korzysta z terminala**. To
nie jest niezgodność z architekturą (ona nic nie mówi w drugą stronę) — to
brakująca warstwa, którą trzeba dobudować, zanim ma sens robienie czegokolwiek
z Etapu D (wersjonowanie) czy Etapu E (poza pierwszym MVP, odłożone). Ten plan
obejmuje **wyłącznie** tę warstwę: sprawia, że wszystko, co już działa w
Etapach A–C, staje się wykonywalne z przeglądarki, bez dotykania modelu danych
Etapu D (żadnego `template_code`, `previous_version_id`, redakcji bloków,
„nowego szkicu” — to osobny, następny plan, pisany po zamknięciu i weryfikacji
tego).

Świadomie **nie łączymy** tego z Etapem E (`structured_records` programów
ochrony, galeria zdjęć) — architektura wprost odkłada Etap E poza pierwszy MVP
(§4, §11, §12); dociąganie go teraz cofnęłoby zakres, nie przyspieszyło.

## Kluczowe decyzje

### 1. Wzorzec: formularze POST + jedna, generyczna strona statusu zadania RQ

Zgodnie z architekturą §5 (FastAPI + Jinja2, bez SPA/JS frameworka) i stylem
istniejących szablonów (proste `<table border="1">`). Dwa typy akcji:

- **Szybkie, synchroniczne** (decyzja w kolejce, zatwierdzenie faktu) — czysty
  DB-write, bez LLM. `POST` wykonuje operację, `RedirectResponse` (303) na
  stronę wynikową.
- **Długie, w tle przez RQ** (ingest, rebuild-structure, sync-qdrant,
  extract-facts, resolve-conditions, generate-document — już dziś na kolejce
  `"ingest"`, timeouty 600–3600s zgodnie z `app/cli.py`). `POST` enqueue'uje i
  robi `RedirectResponse` na **jedną** generyczną stronę `GET
  /jobs/{job_id}?next=<url>`: `Job.fetch(job_id, connection=redis_conn)`,
  `<meta http-equiv="refresh" content="3">` dopóki `queued/started`, po
  `finished` — link „Zobacz wynik” (`next`), po `failed` — treść błędu. Jedna
  strona dla wszystkich 6 długich akcji, żeby nie pisać osobnego pollingu per
  akcja.

### 2. Naprawa `conflict_review` w `decide()` — wchodzi tutaj, nie do Etapu D

`decide()` (`app/extraction/decisions.py:50-80`) dziś obsługuje tylko
`extraction_review`/`condition_review` — dla `task_type="conflict_review"`
rzuca `ValueError`. To jest niezależna od Etapu D dziura z Etapu B: konflikty
między faktami (`compare_facts`) **już dziś** trafiają do kolejki, a redaktor
nie ma żadnego sposobu ich rozstrzygnąć — ani przez CLI, ani (po tym planie)
przez GUI, jeśli nie naprawimy `decide()`. Bez tego jedna z czterech kategorii
zadań w kolejce weryfikacji zostaje nieklikalna. Naprawa wykorzystuje
**istniejący** mechanizm `_is_explicitly_disjoint` (`compare.py:119-137`, dziś
nieosiągalny przez żaden CLI):

- `action="reject"` → dismiss bez zmian w faktach, grupa → `resolved`.
- `action="approve", keep_fact_id=<id>` → wybrany fakt `approved`, reszta
  członków grupy `rejected` (rozstrzyga `real_conflict`).
- `action="approve", disjoint_pair=("dim=val_a","dim=val_b")` → zapis
  `Decision(decision_type="mark_conditions_disjoint")`, bez zmian statusów
  faktów (rozstrzyga `needs_review` na `conditional_variants` przy następnym
  porównaniu).
- Dla `classification="unknown_context"` formularz pokazuje tylko `reject` —
  prawdziwa naprawa to osobny `condition_review` (mapowanie frazy), nie
  decyzja o konflikcie.

`structure_review` ma ten sam brak obsługi w `decide()`, ale **zostaje poza
zakresem** — to rzadki scenariusz (niska pewność struktury dokumentu), a jego
„rozstrzygnięcie” nie jest prostym approve/reject, wymaga osobnego
zaprojektowania interakcji; nic w tym planie od tego nie zależy.

### 3. Auto-trigger `compare_facts` po zatwierdzeniu faktu — bez przycisku „porównaj”

Dziś `compare-facts --subject --concept` jest osobną komendą CLI wymagającą,
żeby ktoś wiedział, dla jakiej pary ją odpalić. Redaktor nie ma pojęcia co to
`subject_id`/`concept_id`. `_decide_extraction` i `approve_fact`
(`app/extraction/decisions.py`) dostają dopisane wywołanie
`compare_facts(fact.subject_id, fact.concept_id)` zaraz po ustawieniu
`status="approved"` — porównanie jest szybkie (DB-only, bez LLM), więc
uruchomienie go przy każdym zatwierdzeniu jest nieszkodliwe i usuwa całą
kategorię GUI, którą inaczej trzeba by tłumaczyć redaktorowi.

### 4. Rejestracja źródła przez upload — refaktor `register_and_ingest`

`app/cli.py::register_and_ingest` dziś w jednej funkcji: tworzy `Source`/
`SourceVersion`, wysyła do MinIO, enqueue'uje `ingest_source_version` i
**czeka synchronicznie** (`_wait_for_job`, do 1800s) — nie do przyjęcia dla
żądania HTTP. Rozbicie na `register_source_version(path, kind, source_role,
title, workspace, author, publisher) -> SourceVersion` (bez enqueue/wait) +
`register_and_ingest` jako wrapper CLI (woła ją, potem enqueue+wait —
zachowanie identyczne, zero zmiany dla `ingest-file`/`scripts/seed_sources.py`).
GUI: zapisuje `UploadFile` do `tempfile.NamedTemporaryFile`, woła
`register_source_version(path=tmp.name, ...)`, enqueue'uje bez czekania,
redirect na `/jobs/{id}?next=/versions/{version_id}`.

### 5. Bez uwierzytelniania, bez nowej kolejki RQ

Architektura §4 wyklucza wieloużytkowość z pierwszego MVP („jeden workspace i
jeden redaktor”) — GUI nie dostaje logowania/sesji. Wszystkie długie akcje idą
na istniejącą kolejkę `"ingest"` — nowa kolejka niepotrzebna przy jednym
redaktorze.

## Warstwa GUI — nowy router `app/api/routers/editor.py`

Rejestrowany w `app/api/main.py` obok `viewer_router`. `viewer.py` zostaje
wyłącznie odczytem; wszystkie `POST` żyją w nowym pliku.

```
GET  /jobs/{job_id}                              generyczna strona statusu (decyzja #1)

POST /sources                                     multipart: plik + workspace/kind/
                                                   source_role/title/author/publisher
                                                   -> register_source_version + enqueue,
                                                   redirect /jobs/{id}?next=/versions/{id}

POST /versions/{id}/actions/rebuild-structure     enqueue build_structure
POST /versions/{id}/actions/sync-qdrant           enqueue sync_to_qdrant
POST /versions/{id}/actions/extract-facts         enqueue extract_facts
POST /versions/{id}/actions/resolve-conditions    enqueue resolve_conditions
                                                   (wszystkie 4 -> redirect /jobs/{id}?next=...)

POST /review-tasks/{id}/decide                    form: action=approve|reject +
                                                   (condition_review) merge_into +
                                                   (conflict_review) keep_fact_id /
                                                   disjoint_pair_a / disjoint_pair_b
                                                   -> decide(...), redirect /review-tasks
                                                   (zachowuje ?status=&task_type=)

POST /facts/{id}/approve                          approve_fact(...), redirect
                                                   /concepts/{concept_id}/facts

POST /materials/generate                          form: template_code (select) ->
                                                   enqueue generate_document_version,
                                                   redirect /jobs/{id}?next=/materials
```

Formularze — proste `<form method="post">` w stylu istniejących tabel, brak
JS. `review_tasks.html` traci tekst „Akcje tylko przez CLI” i dostaje
formularz per wiersz, z polami adaptowanymi do `task_type`/`question_json`
(analogicznie do dzisiejszego rozróżnienia w `decide()`).

## Zmiany w istniejących plikach

- **`app/cli.py`**: `register_and_ingest` rozbite na `register_source_version`
  (nowa, bez enqueue/wait) + istniejący wrapper (patrz decyzja #4).
- **`app/extraction/decisions.py`**: `decide()` — nowa gałąź `conflict_review`
  + `_decide_conflict`; `_decide_extraction`/`approve_fact` wołają
  `compare_facts` po zatwierdzeniu (decyzja #3).
- **`app/api/main.py`**: `app.include_router(editor_router)`.
- **nowy `app/api/routers/editor.py`**: trasy z sekcji „Warstwa GUI”.
- **`app/templates/review_tasks.html`**: formularze decyzji per wiersz.
- **`app/templates/index.html`/`version.html`**: formularz nowego źródła,
  przyciski akcji (rebuild-structure/sync-qdrant/extract-facts/
  resolve-conditions).
- **`app/templates/materials.html`**: formularz „Wygeneruj nowy materiał”.
- **`app/templates/concept_facts.html`**: przycisk „Zatwierdź” per fakt.
- **nowe**: `app/templates/job_status.html`, `app/templates/source_new.html`.

## Kolejność wdrożenia

**F1 — Generyczna strona statusu joba.** `GET /jobs/{job_id}`. Weryfikacja:
ręczne odpalenie istniejącej komendy CLI enqueue'ującej job, podanie jego id w
URL, obserwacja zmiany statusu na żywo w przeglądarce.

**F2 — Rejestracja źródła przez upload.** `register_source_version`, `POST
/sources`, `source_new.html`. Weryfikacja: wgranie jednego z plików z
`materialy/` wyłącznie przez przeglądarkę, strona statusu pokazuje postęp, po
zakończeniu link prowadzi do `/versions/{id}` z poprawnym `page_index`.

**F3 — Przyciski akcji pipeline'u na stronie źródła.** rebuild-structure/
sync-qdrant/extract-facts/resolve-conditions. Weryfikacja: pełny przebieg
źródło→struktura→Qdrant→ekstrakcja wykonany bez CLI.

**F4 — Formularze decyzji: extraction_review + condition_review.** (już
obsługiwane przez `decide()` — tylko UI). Weryfikacja: zatwierdzenie
przykładowego faktu i warunku wyłącznie przez przeglądarkę.

**F5 — Naprawa `conflict_review`.** `_decide_conflict`, formularz adaptujący
pola do `classification`. Weryfikacja: `tests/test_decide_conflict.py` — trzy
scenariusze (reject, keep_fact_id, disjoint_pair) + integracyjny test, że
`mark_conditions_disjoint` zmienia wynik kolejnego `compare_facts`.

**F6 — Auto-trigger `compare_facts` + `approve-fact` w GUI.** Weryfikacja:
`tests/test_decisions.py` rozszerzone o assert wywołania `compare_facts` po
zatwierdzeniu; przycisk „Zatwierdź” na `/concepts/{id}/facts` działa.

**F7 — Generowanie materiału z GUI.** `POST /materials/generate`. Weryfikacja:
pełny przebieg wgraj źródło → ekstrakcja → zatwierdzenie faktów →
wygenerowanie materiału → przeczytanie PDF, wykonany od początku do końca
wyłącznie w przeglądarce, bez jednego polecenia CLI.

**F8 — Testy end-to-end i porządki.** `tests/test_editor_routes.py` (smoke
`TestClient` na wszystkich nowych trasach, wzorem
`tests/test_viewer_review_and_concepts.py`). `docker compose exec api pytest
tests/`.

## Plan testów (nowe pliki)

`tests/test_decide_conflict.py`, `tests/test_editor_routes.py`, rozszerzenie
`tests/test_decisions.py` (auto-trigger compare_facts).

## Poza zakresem tego planu

Wersjonowanie materiału: cykl statusów `needs_review`/`approved`/`superseded`,
ręczna redakcja bloku, „Utwórz nowy szkic”, wykrywanie wpływu nowego źródła na
zatwierdzony materiał — to Etap D z architektury, osobny plan **po** zamknięciu
i weryfikacji tego fundamentu (GUI dla tych akcji będzie już małym przyrostem
na istniejącym wzorcu formularzy/strony statusu, nie budową od zera).
`structure_review` w `decide()` (patrz decyzja #2). Uwierzytelnianie/sesje.
`structured_records` programów ochrony i galeria zdjęć (Etap E).

## Ryzyka

- **Synchroniczne POST-y dla „szybkich” akcji** (decyzja #1) zakładają, że
  `decide`/`approve_fact`/`compare_facts` zostają w granicach ~1s — powinno
  się to potwierdzić w F5/F6; to są operacje czysto DB, bez LLM, więc ryzyko
  niskie.
- **Brak uwierzytelniania** — zaakceptowane jako zgodne z zakresem MVP („jeden
  redaktor”), ale każdy z dostępem do sieci wewnętrznej może mutować dane;
  do ponownej oceny, jeśli narzędzie wyjdzie poza sieć wewnętrzną.
- **`structure_review` pozostaje nieklikalny w GUI** — jeśli w praktyce
  zdarzy się źródło z niską pewnością struktury, redaktor nie będzie miał jak
  tego rozstrzygnąć bez pomocy technicznej; zaakceptowane, bo naprawa wymaga
  osobnego zaprojektowania interakcji (nie binarne approve/reject).

## Stan po wykonaniu (2026-08-11)

Wszystkie milestony F1–F8 zrealizowane w jednej sesji, zweryfikowane
dwutorowo: automatycznie (129/129 testów, `docker compose exec api pytest
tests/`) i ręcznie przez `curl` na żywych kontenerach — upload prawdziwego
pliku SRT z pełnym przebiegiem ingestu, `generate-document` z GUI (powstał
realny `DocumentVersion`), oraz `decide` dla wszystkich czterech typów zadań w
kolejce (`extraction_review`, `condition_review`, `conflict_review` z
`keep_fact_id`, i potwierdzone jednostkowo z `disjoint_pair`). Jedna
poprawka odkryta w trakcie ręcznej weryfikacji, nieprzewidziana w planie:
`GET /jobs/{id}` dla nieistniejącego joba rzucało nieobsłużony
`rq.exceptions.NoSuchJobError` (HTTP 500) — naprawione przez przechwycenie i
zwrócenie 404.
