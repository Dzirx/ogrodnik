# Etap A: źródła i podgląd — fundament MVP "Ogrodnik"

## Kontekst

Projekt buduje system tworzenia materiałów szkoleniowych o uprawie pomidora
z pełnym ugruntowaniem w źródłach (provenance) — opisany w
`architektura-mvp-v3 (1).md`. Architektura dzieli implementację na Etapy A–E.
Ten plan obejmuje **wyłącznie Etap A** — rejestrację źródeł, budowę strony/
struktury dokumentu i obowiązkowe indeksowanie w Qdrant, bez żadnego wywołania
LLM (LLM wchodzi od Etapu B). Etapy B (fakty/kolejka), C (generowanie), D
(wersjonowanie), E (tabele ochrony, zdjęcia) będą osobnymi planami po
zamknięciu Etapu A.

Materiały w `materialy/` zweryfikowane technicznie:

| Plik | Typ | Uwagi |
|---|---|---|
| `PODR Innowacyjna amatorska uprawa pomidorów pod osłonami.pdf` | 51 str. | ma warstwę tekstową (str. 1 to okładka ze zdjęciami — 0 znaków, dalej tekst jest) |
| `pomidory-uprawa-amatorska-w-ogrodzie.pdf` | 107 str. | pełna warstwa tekstowa |
| `Program_ochrony_pomidora_gruntowego.pdf` | 25 str. | pełna warstwa tekstowa, tabele wielokolumnowe (poza parsowaniem w Etapie A) |
| `Program_ochrony_pomidor_szklarniowy.pdf` | 36 str. | jak wyżej |
| `Sułek pomidory.pdf` | 51 str. | Canva, tekst rozproszony, część stron z bardzo małą ilością tekstu — ale warstwa tekstowa istnieje, OCR niepotrzebny |
| `Prezentacja/2025 09 08 Pomidor.pdf` | 108 str. (slajdy 1920×1080) | większość slajdów bez tekstu (zdjęcia); niektóre mają natywny tekst (np. slajd 60: "Bawole serce") — nadaje się do selektywnej reguły z sekcji 11 architektury bez OCR |
| `Nagranie wykładu/.../*.srt` | SRT | standardowy format z `HH:MM:SS,mmm --> HH:MM:SS,mmm` |
| `Prezentacja Pomidory ... .pptx` | pptx | **nie importujemy** — poza zakresem MVP (architektura §4); używamy tylko wyeksportowanego PDF-u slajdów |
| `Link do nagrania ....docx` | docx | tylko link do YouTube, nie jest źródłem do ingestu |

## Decyzje techniczne (potwierdzone z użytkownikiem)

- **Kolejka/worker**: Redis + RQ od początku (zgodnie z architekturą §5).
- **Embeddingi**: OpenAI `text-embedding-3-large` (klucz API w `.env`).
- **Storage plików**: MinIO od początku (S3-compatible), dostęp przez `boto3`.
- **Baza wersjonowania**: Git — `git init` w katalogu projektu, `.gitignore`,
  commit po każdym zamkniętym kroku (M1..M7 poniżej).
- **Dokumentacja/plany**: katalog `docs/` w repo (`docs/plans/`,
  `docs/decisions/`) — wszystkie pliki `.md` związane z projektem trzymamy
  tam, nie poza repo.

## Decyzje techniczne (moje, w ramach swobody zostawionej przez architekturę)

- **PDF**: PyMuPDF (`fitz`) — jedna biblioteka do ekstrakcji tekstu z
  pozycjami/fontami (do heurystyki nagłówków) i do renderu stron na obraz.
  Unika dublowania zależności (pdfplumber + poppler).
- **SRT**: własny, mały parser (regex na `HH:MM:SS,mmm --> ...`) — format jest
  trywialny, unikamy zależności dla jednorazowej logiki.
- **DB**: SQLAlchemy 2.0 + Alembic — standard, dobrze wspierane migracje.
- **API**: FastAPI + Jinja2 (serwerowe szablony) dla "prostego interfejsu
  webowego" z architektury §5 — bez SPA/frontend buildu.
- **Zakres tabel Etapu A** (zgodnie z §15 i §13 kryteriami akceptacji):
  `workspaces`, `sources`, `source_versions`, `source_pages`,
  `source_transcript_segments`, `document_sections`, `source_blocks`,
  `source_visual_assets`, `evidence` (schemat gotowy, bez danych — dane
  zaczynają się w Etapie B), `vector_index_entries`, `review_tasks` (tylko
  typ `structure_review`, potrzebny do kryterium akceptacji #20).
  Pomijamy w Etapie A: `concepts`, `facts`, `structured_records`,
  `document_versions`, `decisions`, `conflict_groups`, `pipeline_runs` —
  nie są używane, dopóki nie ma ekstrakcji LLM.

## Struktura repo

```
ogrodnikv3/
  architektura-mvp-v3 (1).md
  materialy/
  docs/
    plans/etap-a-source-ingest.md   (kopia zatwierdzonego planu)
  app/
    config.py                       env: DATABASE_URL, REDIS_URL, QDRANT_URL,
                                     MINIO_*, OPENAI_API_KEY, EMBEDDING_MODEL
    db/
      base.py                       engine/session
      models.py                     ORM: tabele Etapu A
    ingest/
      pdf.py                        ekstrakcja tekstu+bbox+font, render stron
      srt.py                        parser SRT -> segmenty z timestampami
      structure.py                  heurystyka nagłówków -> document_sections
      presentation.py               selektywna reguła slajdów -> source_visual_assets
      storage.py                   upload/download do MinIO (boto3)
    indexing/
      embeddings.py                 klient OpenAI embeddings
      qdrant_client.py               kolekcja, upsert, search
      sync.py                        idempotentny sync source_blocks -> Qdrant,
                                     zapis vector_index_entries
    worker/
      queue.py                      konfiguracja RQ
      tasks.py                      ingest_source_version, sync_to_qdrant
    api/
      main.py                       FastAPI app
      routers/sources.py            rejestracja źródła, upload wersji
      routers/viewer.py             strona/tekst/obraz/struktura (Jinja2)
    cli.py                          `python -m app.cli ingest-file <path> ...`
    templates/                      widok źródła (strona, tekst, render, sekcje)
  scripts/
    seed_sources.py                 rejestruje i ingestuje 7 plików z materialy/
  migrations/                       Alembic
  tests/
    test_srt_parser.py
    test_structure_heuristic.py
    test_pdf_ingest.py
    test_qdrant_sync_idempotent.py
  docker-compose.yml                postgres, qdrant, redis, minio, api, worker
  Dockerfile
  requirements.txt
  .env.example
  .gitignore
  README.md
```

## Model danych Etapu A — kluczowe pola

Zgodnie z architektura §6.1, bez zmian koncepcyjnych, tylko realny zakres kolumn:

- `sources.source_role` — jedna z 4 klas z §2.1: `poradnik`, `doradcze`,
  `program_ochrony`, `praktyka_prowadzacego`; plus `kind` na poziomie pliku:
  `pdf_book`, `pdf_presentation`, `transcript`.
- `source_pages.page_index` liczone od 1, `extraction_method` = `pdf_text_layer`.
- `source_transcript_segments` — `timestamp_start`/`timestamp_end` z pliku SRT,
  `speaker_label` pusty (SRT nie ma mówców).
- `source_blocks.block_type` ∈ `heading`, `paragraph`, `table_candidate`,
  `transcript_segment`. Tabele programów ochrony trafiają jako
  `table_candidate` bez parsowania komórek (Etap E).
- `source_visual_assets` — tylko dla `kind=pdf_presentation`, tylko slajdy z
  niepustym natywnym tekstem (bez OCR w Etapie A — brak w materiałach
  przypadku wymagającego OCR: wszystkie znalezione podpisy mają warstwę
  tekstową).

## Heurystyka struktury dokumentu (`structure.py`)

1. Dla każdej strony PyMuPDF `page.get_text("dict")` → bloki/linie/spany z
   `bbox`, `size`, `flags` (bold).
2. Rozmiar czcionki tekstu głównego = moda rozmiarów w całym `source_version`.
3. Linia jest kandydatem na nagłówek, jeśli: rozmiar > 1.15× tekstu głównego
   LUB (bold i ≤ 12 słów i nie kończy się na `.`/`,`).
4. Poziomy nagłówków = malejące klastry rozmiarów czcionek nagłówkowych w
   dokumencie (największy → level 1, itd.).
5. Budowa `document_sections` przez przechodzenie bloków w kolejności
   odczytu ze stosem aktualnych nagłówków per poziom; `parent_section_id`,
   `path_json`, `sequence_no` wyliczane ze stosu.
6. Linie nie-nagłówkowe scalane w kolejne `source_block` typu `paragraph`
   (łączenie sąsiednich linii tego samego bloku PyMuPDF).
7. Strona z wieloma liniami o zbliżonym `y` w różnych klastrach `x` (≥3
   kolumny) → jeden `table_candidate` block dla całej strony, bez dalszego
   podziału na wiersze/komórki.
8. `structure_confidence` per relacja nadrzędna–podrzędna: wysoka, gdy różnica
   rozmiaru czcionki nagłówka jest wyraźna i numeracja (np. `3.2.`) jest
   monotoniczna; niska (< 0.6) → tworzony `review_task(type=structure_review)`
   zamiast automatycznego zatwierdzenia.
9. Zdjęcia/ilustracje w książkach **nie** tworzą `source_visual_assets” — tylko
   render strony jako podgląd dowodu (zgodnie z §11).

Dla prezentacji (`presentation.py`): każdy slajd to zwykła `source_page`
(jak książka), ale dodatkowo — jeśli `extracted_text.strip()` niepusty —
tworzony jest `source_visual_assets` z `review_status=candidate` i
`caption_text` = wyekstrahowany tekst. Slajdy bez tekstu są pomijane (brak
zwykłych fotografii w rejestrze, zgodnie z §11).

## Synchronizacja z Qdrant (`indexing/`)

1. `retrieval_text` per `source_block` = `heading_path` + tekst bloku +
   (jeśli block_type=table_candidate) nagłówek strony + podstawowe metadane
   źródła (title, source_role) — zgodnie z §5.1.
2. `content_hash` = sha256(`retrieval_text`). Upsert do Qdrant tylko gdy
   `vector_index_entries.content_hash` się zmienił lub wpisu nie ma —
   idempotentność wymagana przez architekturę i kryteria akceptacji.
3. `point_id` = deterministyczny (np. `source_block_id`), payload zawiera
   `source_block_id`, `source_version_id`, `page_index`, `section_id`,
   `heading_path`, `table_id` — jak w przykładzie §5.1.
4. Jeśli Qdrant nie odpowiada, `vector_index_entries.status='error'` i zadanie
   RQ kończy się błędem — bez cichego fallbacku na PostgreSQL (§5.1, §13.22).

## Kolejność wdrożenia (milestone'y, każdy z commitem i weryfikacją)

**M1 — szkielet + infra**
Docker Compose (postgres, qdrant, redis, minio, api, worker), `requirements.txt`,
`Dockerfile`, `.env.example`, `.gitignore`, `git init` + pierwszy commit.
Weryfikacja: `docker compose up` startuje wszystkie kontenery, `/health`
w FastAPI zwraca 200.

**M2 — migracje i model danych**
Alembic + tabele Etapu A (lista wyżej). Weryfikacja: `alembic upgrade head`
bez błędów, `\dt` w psql pokazuje wszystkie tabele.

**M3 — ingest PDF i SRT**
`ingest/pdf.py`, `ingest/srt.py`, `ingest/storage.py`, CLI `ingest-file`.
Weryfikacja: uruchomienie CLI na każdym z 5 PDF-ów książkowych + prezentacji +
SRT tworzy `source_version`, `source_pages`/`source_transcript_segments`,
render stron w MinIO, `page_index` liczone od 1 (kryterium akceptacji #4, #5).

**M4 — struktura dokumentu**
`structure.py` + `presentation.py`. Weryfikacja: dla każdego źródła
`document_sections` ma sensowną hierarchię (ręczny przegląd na 2–3 źródłach),
każdy `source_block` ma `section_id` i `heading_path_json` (#16, #17), niska
pewność tworzy `review_task` (#20).

**M5 — Qdrant**
`indexing/embeddings.py`, `qdrant_client.py`, `sync.py`, RQ task
`sync_to_qdrant`. Weryfikacja: każdy przeszukiwalny `source_block` ma wpis w
Qdrant (#2), ponowne uruchomienie syncu na tej samej wersji nie tworzy
duplikatów (idempotentność #22), zapytanie testowe (np. "temperatura
kiełkowania pomidora") zwraca sensowny blok.

**M6 — widok źródła**
`api/routers/viewer.py` + szablony: strona pliku + tekst + render + ścieżka
nagłówków + link do sekcji. Weryfikacja: kliknięcie strony w UI pokazuje
właściwy obraz i tekst dla wszystkich 7 zaingestowanych plików (#13 częściowo
— pełne dowody klikane dopiero w Etapie B/C, tu tylko podgląd źródła).

**M7 — seed + testy**
`scripts/seed_sources.py` ingestuje wszystkie 7 materiałów jednym poleceniem.
`tests/` z pytest: parser SRT (przypadki z timestampami), heurystyka struktury
(sztuczny mini-PDF), idempotentność sync do Qdrant (mock lub testowy Qdrant).
Weryfikacja: `pytest` zielony, `python scripts/seed_sources.py` przechodzi bez
błędów na czystej bazie.

## Weryfikacja end-to-end Etapu A

Po M7: świeże `docker compose up`, `alembic upgrade head`,
`python scripts/seed_sources.py`, potem w UI przejrzeć każde z 7 źródeł
(strona/slajd/segment + tekst + render), sprawdzić w Qdrant dashboard/API że
liczba punktów odpowiada liczbie `source_blocks`, i że `Sułek pomidory.pdf`
(najbardziej nietypowy PDF) ma poprawny `page_index` mimo braku zwykłej
numeracji stron w treści.

## Poza zakresem tego planu (celowo)

Ekstrakcja LLM, kandydaci liczb, fakty, kolejka decyzji, generowanie
materiału, wersjonowanie dokumentu, programy ochrony jako `structured_records`,
galeria zdjęć klienta — wszystko to zgodnie z architekturą wchodzi od Etapu B
i będzie osobnym planem po zamknięciu i akceptacji Etapu A.
