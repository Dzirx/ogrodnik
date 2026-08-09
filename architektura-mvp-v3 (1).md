# Architektura MVP v3

## System do tworzenia materiałów szkoleniowych z ugruntowaniem w źródłach

## 1. Werdykt po analizie materiałów

Kierunek projektu jest właściwy: system ma przede wszystkim tworzyć lekcje i rozdziały, a nie być chatbotem odpowiadającym na pytania. Provenance, czyli możliwość dojścia od zdania do konkretnego miejsca w źródle, jest funkcją podstawową.

Wersja 2 ma jednak kilka założeń, które są zbyt ryzykowne dla MVP:

1. Traktuje różne podpisy warunków jako automatycznie różne warianty. To może ukryć częściowo nakładające się warunki.
2. Łączy brak warunku, nierozpoznany warunek i niepełny kontekst w jednym `NULL`.
3. Pozwala, aby LLM faktycznie ustalał liczby i pola tabel, a dopiero później sprawdza, czy cytat je zawiera. To nie chroni przed przypisaniem poprawnej liczby do niewłaściwego pola.
4. Nie rozróżnia wystarczająco faktu z podręcznika, zalecenia autora, obserwacji praktycznej i opinii prowadzącego.
5. Nie ma bezpiecznego modelu wersjonowania ręcznie poprawionego materiału po pojawieniu się nowych źródeł.
6. Nie rozdziela poprawnie elementów obowiązkowych od opcjonalnych: Qdrant jest wymagany już w MVP, ponieważ szybkie wyszukiwanie semantyczne jest częścią podstawowego działania systemu. SeaweedFS i bardziej rozbudowana warstwa storage mogą zostać odłożone.

Materiały przekazane do obecnego pilota mają potwierdzone prawa do
wykorzystania. `rights_status` pozostaje w metadanych jako informacja
audytowa i zabezpieczenie dla przyszłych źródeł, ale nie blokuje obecnego
przepływu MVP.

## 2. Co wynika z dostarczonych materiałów

### 2.1. To nie jest jeden rodzaj wiedzy

W plikach występują co najmniej cztery klasy źródeł:

| Klasa | Przykład | Jak traktować |
|---|---|---|
| Opracowanie poradnikowe | `pomidory-uprawa-amatorska-w-ogrodzie` | opis i zalecenia autora, z kontekstem uprawy |
| Opracowanie doradcze | publikacja PODR | zalecenia uprawowe; zawsze zachować autora, wydawcę i datę |
| Program ochrony | program pomidora gruntowego i szklarniowego | osobny typ danych tabelarycznych; data dokumentu i kontekst regulacyjny są obowiązkowe |
| Praktyka prowadzącego | transkrypcja Anielskich Ogrodów | obserwacja lub opinia, nie automatycznie uniwersalna reguła |

Transkrypcja zawiera sformułowania typu „moim zdaniem”, obserwacje z konkretnego ogrodu, dygresje, błędy rozpoznania mowy i porady zależne od lokalnych warunków. System musi zachować tę wartość, ale nie może przepisać jej jako bezwarunkowego faktu.

### 2.2. PDF-y wymagają lokalizatora bardziej precyzyjnego niż numer strony

W dostarczonych plikach są różne sytuacje:

- PODR ma stronę pliku różną od numeru wydrukowanego.
- `Sułek pomidory` nie ma zwykłej numeracji stron.
- poradnik `pomidory-uprawa-amatorska-w-ogrodzie` ma strony rozdziałowe z dużą cyfrą rozdziału; ta cyfra nie jest numerem strony.
- programy ochrony mają wielokolumnowe tabele z nagłówkami grup, fazą BBCH i opisem obowiązującym dla kilku kolejnych wierszy.

Dlatego w bazie przechowujemy:

- `page_index` — fizyczny numer strony pliku PDF, liczony od 1 i zawsze obecny,
- typ lokalizatora: strona, blok, wiersz tabeli, komórka tabeli, slajd albo fragment transkrypcji,
- tekst dowodu oraz współrzędne na wyrenderowanej stronie, jeżeli są dostępne.

System nie odczytuje ani nie interpretuje numerów wydrukowanych na stronach.
Użytkownikowi pokazuje wyłącznie numer strony pliku PDF, na przykład:
`PODR, strona 17 pliku PDF, fragment w sekcji „Nawożenie”`.

### 2.3. Tabele ochrony są osobnym problemem

Tabela programu ochrony nie jest prostą tabelą siatkową. Kolorowe pasy oznaczają kontekst obowiązujący dla kolejnych wierszy, a informacje o preparacie są rozłożone między kolumnami. W jednym wierszu mogą znajdować się między innymi:

- organizm szkodliwy,
- próg szkodliwości,
- nazwa środka,
- substancja czynna,
- sposób działania,
- dawka,
- maksymalna liczba zabiegów i odstęp,
- karencja,
- dodatkowe ograniczenia.

Nie należy wrzucać takiego wiersza do zwykłego `fact`. To jest `structured_record` z obowiązkowymi polami i dowodem dla każdego pola.

## 3. Zasady nienegocjowalne

1. Finalny tekst nie może zawierać liczby, która nie pochodzi z zatwierdzonego faktu, zatwierdzonego rekordu albo jawnej decyzji redakcyjnej.
2. System nie wybiera po cichu pomiędzy sprzecznymi wartościami.
3. Każda informacja użyta w materiale ma dowód: źródło, wersję, lokalizator i fragment.
4. Brak kontekstu nie jest tym samym co brak warunku. Oba przypadki muszą być odrębne od warunku rozpoznanego.
5. Różne konteksty nie są automatycznie rozłączne. Rozdzielenie wartości na warianty wymaga znanej relacji w słowniku albo decyzji redaktora.
6. Cytat w dowodzie nie jest dowodem poprawnego zrozumienia. Sprawdzenie musi obejmować także przypisanie wartości do pola i warunku.
7. Dodanie nowego źródła aktualizuje bazę wiedzy i może utworzyć konflikt lub zadanie do sprawdzenia, ale nie zmienia zatwierdzonego tekstu ani PDF-u, nie regeneruje materiału i nie tworzy automatycznie nowego szkicu. Nowy szkic wybranej sekcji albo całego rozdziału powstaje wyłącznie na polecenie redaktora.
8. Zdanie będące praktyką lub opinią musi być oznaczone jako takie albo sformułowane z zachowaniem jego zakresu: „autor opisuje”, „w tych warunkach”, „prowadzący zaobserwował”.
9. Qdrant musi działać już w MVP. Każdy przeszukiwalny fragment źródła otrzymuje embedding i wpis w Qdrant, a ścieżka wyszukiwania kontekstu dla materiału korzysta z Qdrant. PostgreSQL pozostaje źródłem prawdy, a Qdrant jest obowiązkowym indeksem do szybkiego wyszukiwania.

## 4. Proponowany zakres właściwego MVP

### Wchodzi

- jeden workspace i jeden redaktor,
- jedna roślina: `pomidor`,
- trzy źródła uprawowe: PODR, poradnik amatorski i `Sułek pomidory`,
- transkrypcja jako źródło praktyki, bez automatycznego traktowania jej jak podręcznika,
- PDF-y z istniejącą warstwą tekstową; OCR skanowanych książek pozostaje poza MVP, a selektywny OCR dotyczy tylko wybranych obrazów lub slajdów prezentacji zawierających tekst,
- numerowanie stron pliku oraz podgląd wyrenderowanej strony,
- selektywne pobieranie z prezentacji wyłącznie obrazów lub slajdów zawierających napisy, podpisy, etykiety, tabele albo schematy,
- ekstrakcja dowodów, faktów liczbowych i twierdzeń jakościowych,
- kolejka ręcznej weryfikacji nieznanych warunków i konfliktów,
- jeden materiał: `Wysiew i rozsada pomidora`, podzielony na sekcje,
- generowanie w strukturze z dowodami,
- kontrola liczb, kontekstu i kompletności dowodów,
- eksport PDF z markerami źródeł zebranymi na końcu odpowiednich akapitów oraz końcową sekcją `Źródła i dowody`,
- Qdrant jako obowiązkowy indeks wektorowy od pierwszej wersji MVP,
- indeksowanie logicznych fragmentów źródeł i wyszukiwanie kontekstu przez Qdrant,
- wersjonowanie wygenerowanego i ręcznie poprawionego materiału,
- automatyczne budowanie mapy struktury dokumentu: sekcje, ścieżka nagłówków,
  kolejność fragmentów, kontekst sąsiedni i powiązane tabele/schematy.

### Nie wchodzi do pierwszego MVP

- chatbot Q&A,
- OCR skanowanych książek,
- import całych prezentacji PPTX/Keynote i automatyczne rozpoznawanie wszystkich obrazów; w MVP obowiązuje tylko selekcja obrazów zawierających tekst,
- parsowanie złożonych tabel do `structured_records`, w tym programów ochrony,
- budowa galerii zdjęć klienta, automatyczny dobór zwykłych fotografii i ich opis wizualny,
- pełne wykrywanie różnic między kolejnymi wersjami dokumentu,
- automatyczne śledzenie dezaktualizacji wszystkich lekcji,
- eksport Word,
- wieloużytkownikowość i wielokursowość,
- automatyczne rozstrzyganie aktualnej legalności środków ochrony,
- kopiowanie lub bezpośrednie wykorzystywanie fotografii, ilustracji, rysunków
  i schematów z książek albo prezentacji w finalnym materiale; mogą one służyć
  wyłącznie jako źródła informacji i dowody.

## 5. Architektura usług dla MVP

Pierwsza wersja powinna mieć możliwie mało ruchomych elementów:

| Element | Rola |
|---|---|
| PostgreSQL | źródło prawdy: metadane, strony, dowody, fakty, decyzje i dokumenty |
| Qdrant | obowiązkowy indeks wektorowy: szybkie wyszukiwanie semantyczne logicznych fragmentów źródeł |
| lokalny katalog danych albo MinIO | oryginalne PDF-y oraz obrazy wyrenderowanych stron; w Etapie E także galeria zdjęć klienta i własne grafiki |
| FastAPI | API i prosty interfejs webowy |
| worker | ekstrakcja PDF, renderowanie stron, ekstrakcja LLM i generowanie |
| Redis/RQ | kolejka zadań, jeżeli zadania mają działać asynchronicznie |

Qdrant jest elementem obowiązkowym od początku MVP, a nie dodatkiem na później. Powód jest produktowy: system ma szybko odnajdywać właściwe informacje i kontekst z wielu stron, rozdziałów, roślin oraz tabel. PostgreSQL przechowuje pełną treść i pozostaje źródłem prawdy, natomiast Qdrant przechowuje embeddingi logicznych fragmentów i ich identyfikatory.

SeaweedFS pozostaje poza pierwszym MVP. Pliki mogą być przechowywane w lokalnym katalogu danych albo w MinIO.

### 5.1. Obowiązkowy podział PostgreSQL–Qdrant

Qdrant nie przechowuje całego PDF-u i nie zastępuje PostgreSQL. Indeksujemy w nim logiczne fragmenty, na przykład akapit, sekcję, wiersz tabeli albo blok z kontekstem odziedziczonym z kolorowego pasa. Tekst użyty do utworzenia embeddingu powinien zawierać:

- `heading_path`,
- tekst fragmentu,
- nagłówki tabeli, jeżeli fragment należy do tabeli,
- kontekst odziedziczony z tabeli,
- tytuł lub podpis powiązanego schematu albo obrazu źródłowego, jeżeli istnieje,
- podstawowe metadane źródła.

Przykładowy wpis w Qdrant:

```json
{
  "point_id": "block_384",
  "vector": "embedding",
  "payload": {
    "source_block_id": 384,
    "source_version_id": 12,
    "page_index": 18,
    "block_type": "paragraph",
    "section_id": "section_42",
    "heading_path": ["Pomidor", "Wysiew nasion"],
    "table_id": null
  }
}
```

W PostgreSQL przechowujemy pełny tekst bloku, jego strukturę, fakty i dowody. Qdrant zwraca identyfikatory najlepiej pasujących fragmentów, a aplikacja pobiera po tych identyfikatorach dokładne dane z PostgreSQL i buduje `context_bundle` dla LLM.

Poprzedni i następny fragment nie muszą być kopiowane do payloadu Qdrant ani
do każdego embeddingu. Po otrzymaniu `source_block_id` aplikacja wyszukuje je
deterministycznie w PostgreSQL na podstawie `section_id` i `sequence_no`.
Dzięki temu Qdrant służy do wyszukania kandydatów, a PostgreSQL buduje pełną
mapę kontekstu.

Synchronizacja musi być idempotentna: ponowne przetworzenie tej samej wersji źródła aktualizuje ten sam punkt, a nie tworzy duplikatu. W PostgreSQL zapisujemy stan indeksowania:

```text
vector_index_entries
  id, source_block_id, source_version_id, qdrant_point_id
  embedding_model, content_hash, status, indexed_at
```

Jeżeli Qdrant jest niedostępny, zadanie indeksowania lub generowania ma status błędu/blokady. System nie może po cichu udawać, że Qdrant istnieje, korzystając w ścieżce produkcyjnej wyłącznie z wyszukiwania PostgreSQL.

## 6. Model danych

### 6.1. Źródło i dowód

```text
workspaces
  id, name

sources
  id, workspace_id, kind, title, author, publisher, language
  published_at, jurisdiction, source_role, rights_status

source_versions
  id, source_id, sha256, object_key, created_at
  effective_date, extraction_status

source_pages
  id, source_version_id, page_index
  rendered_object_key, extracted_text, extraction_method

source_transcript_segments
  id, source_version_id, sequence_no, speaker_label
  timestamp_start, timestamp_end, text, extraction_method

document_sections
  id, source_version_id, parent_section_id
  title, level, path_json, sequence_no
  structure_confidence, review_status

source_blocks
  id, page_id, section_id, parent_id, sequence_no, block_type
  text, bbox_json, heading_path_json, table_id, visual_asset_id
  row_no, cell_no, transcript_segment_id

source_visual_assets
  id, source_version_id, page_id, source_slide_no
  visual_type, title, caption_text, extracted_text
  bbox_json, locator_json, review_status

context_bundles
  id, source_version_id, source_block_id, section_id
  heading_path_json, previous_block_id, next_block_id
  related_visual_asset_ids_json, table_context_json
  locator_json, context_status, context_hash, created_at

evidence
  id, source_block_id, quote_text, start_offset, end_offset
  bbox_json, locator_json, evidence_status

pipeline_runs
  id, run_type, input_version_id, model_name, prompt_version
  code_version, started_at, finished_at, status

vector_index_entries
  id, source_block_id, source_version_id, qdrant_point_id
  embedding_model, content_hash, status, indexed_at

document_versions
  id, source_set_json, document_ir_json, source_manifest_json
  generated_pdf_object_key, prompt_version, model_name, status
```

`source_blocks` nie powinien być tylko listą tekstowych chunków. Dla zwykłego akapitu wystarczy blok tekstowy. Dla tabeli potrzebne są hierarchia tabeli, wiersz, komórka, nagłówek i kontekst odziedziczony z kolorowego pasa.

`evidence` jest wspólnym mechanizmem dla wszystkich typów wiedzy. Dzięki temu fakt, twierdzenie jakościowe i pole rekordu tabeli wskazują dokładnie to samo miejsce w dokumencie, a nie tylko ten sam `source_chunk_id`.

`document_sections` jest logiczną mapą dokumentu. Przechowuje hierarchię
części, rozdziałów i podrozdziałów, niezależnie od fizycznego podziału stron.
Przykładowa ścieżka wygląda tak:

```
Pomidor → Uprawa pod osłonami → Nawożenie → Niedobór azotu
```

`source_blocks.section_id` wskazuje sekcję, do której należy dany fragment.
`heading_path_json` jest zdenormalizowanym zapisem pełnej ścieżki, używanym
przez retrieval i przechowywanym także w Qdrant. `parent_id` opisuje fizyczne
zagnieżdżenie bloków, na przykład tabelę, wiersz i komórkę; nie zastępuje
`section_id`.
W `source_blocks` pole `sequence_no` oznacza kolejność logicznych bloków
treści w obrębie sekcji. W `document_sections` to samo pole oznacza kolejność
sekcji wśród elementów na tym samym poziomie. Dzięki temu poprzedni i następny
fragment są wyznaczane po `section_id` oraz kolejności bloków, bez zgadywania
na podstawie numeru strony.

`source_visual_assets` jest osobnym rejestrem wybranych obrazów prezentacji
zawierających napisy. W przyszłym Etapie E może również przechowywać tabele i
schematy z książek. Nie rejestrujemy w nim zwykłych fotografii. `title`,
`caption_text` i `extracted_text` pozwalają dołączyć do fragmentu tytuł,
podpis albo napisy ze slajdu. Rejestr służy do odczytu informacji i wskazania
dowodu; obraz źródłowy nie jest kopiowany z tego rejestru do finalnego
materiału.

`source_transcript_segments` jest lokalizatorem dla transkrypcji. Dla plików
VTT/SRT zachowujemy `timestamp_start` i `timestamp_end` dokładnie z pliku oraz
opcjonalnego mówcę. Segment może być jednocześnie `source_block` z
`block_type = transcript_segment`. Dla zwykłego TXT, który nie zawiera
znaczników czasu, timestampy pozostają puste — system nie może ich wymyślać;
dowodem pozostaje wtedy kolejność segmentu i wersja źródła.

`document_versions.source_manifest_json` jest deterministycznym manifestem
źródeł użytych w konkretnej wersji materiału. Jest budowany z zatwierdzonych
`evidence_refs`, a nie wpisywany przez model jako dowolny tekst.

`context_bundles` są audytowalnym pakietem przygotowanym dla LLM. Powstają po
retrievalu albo na żądanie dla konkretnego bloku. Poprzedni i następny fragment
nie są dublowane jako obowiązkowe kolumny w `source_blocks`; są wyliczane po
`section_id` i kolejności `sequence_no`, a ich identyfikatory trafiają do
pakietu kontekstowego.

### 6.2. Słowniki i kontekst

```text
subjects
  id, workspace_id, name, category, parent_id, status

concepts
  id, workspace_id, code, label, data_type, canonical_unit, status

concept_aliases
  id, concept_id, alias_text, scope, confirmed_by, status

condition_dimensions
  id, workspace_id, code, label, status

condition_values
  id, dimension_id, code, label, parent_value_id, status

condition_aliases
  id, dimension_id, value_id, alias_text, scope, confirmed_by, status
```

Nowy atrybut lub warunek może zostać zaproponowany przez LLM, ale najpierw ma status `candidate`. Nie staje się automatycznie globalnym faktem słownikowym.

Przy fakcie trzeba przechowywać:

```json
{
  "context_state": "complete | partial | unknown | not_stated",
  "items": [
    {
      "dimension": "growing_system",
      "value": "under_cover",
      "raw_text": "pod osłonami",
      "mapping_status": "mapped"
    },
    {
      "dimension": "substrate",
      "value": "soil",
      "raw_text": "w glebie",
      "mapping_status": "mapped"
    }
  ]
}
```

Nie wolno używać jednego `NULL` jako informacji o braku warunku, braku zdania o warunku i nierozpoznanym warunku. `context_signature` jest wartością pochodną generowaną wyłącznie dla `context_state = complete`.

### 6.3. Twierdzenia, fakty i rekordy

```text
source_statements
  id, source_version_id, subject_id, statement_kind
  assertion_mode, text, evidence_id, conditions_json
  extraction_run_id, status

facts
  id, source_statement_id, subject_id, concept_id
  original_value_json, normalized_value_json
  original_value_text, conditions_json, context_signature
  status, review_reason

fact_evidence
  fact_id, evidence_id, role

structured_records
  id, record_type, source_statement_id, context_json
  data_json, field_evidence_json, status, review_reason
```

`source_statements` zachowuje wszystkie istotne wypowiedzi. `facts` są tylko tymi wypowiedziami, które mają porównywalny kształt: roślina, pojęcie, wartość i kontekst. `structured_records` są przeznaczone między innymi dla programów ochrony.

Przykładowe `statement_kind`:

- `descriptive_fact`,
- `recommendation`,
- `practice_observation`,
- `opinion`,
- `regulatory_instruction`,
- `procedure`,
- `irrelevant_or_administrative`.

Przykładowe `assertion_mode`:

- `is`, `should`, `must`, `may`,
- `author_recommends`, `speaker_observes`, `speaker_opines`,
- `conditional`, `uncertain`.

To rozróżnienie jest konieczne, aby wypowiedź prowadzącego o jego ogrodzie nie została wygenerowana jako bezwarunkowa reguła dla każdego użytkownika.

#### Słownik statusów twierdzeń i faktów

Dla `source_statements`, `facts` oraz `structured_records` obowiązuje jeden
wspólny cykl życia:

| Status | Znaczenie | Czy można użyć w generowaniu? |
|---|---|---|
| `candidate` | Wpis utworzony przez ekstrakcję automatyczną. Nie został jeszcze sprawdzony. | Nie |
| `pending_review` | Wpis wymaga decyzji człowieka, na przykład z powodu niepewnego dowodu, warunku, mapowania albo konfliktu. | Nie |
| `approved` | Wpis przeszedł wymaganą walidację, a jego dowód, znaczenie i kontekst zostały zaakceptowane. | Tak, zgodnie z typem wpisu i `assertion_mode` |
| `rejected` | Wpis został uznany za błędny, niepoparty źródłem albo nieprzydatny. Pozostaje w bazie wyłącznie dla audytu. | Nie |
| `superseded` | Wcześniej zaakceptowany wpis został zastąpiony nowszą decyzją lub wersją wiedzy. Pozostaje w historii, ale nie jest używany w nowych materiałach. | Nie |

Status `source_statements` i status odpowiadającego mu `facts` są niezależne.
Twierdzenie może być `approved`, ponieważ rzeczywiście występuje w źródle,
podczas gdy utworzony na jego podstawie fakt nadal może mieć status
`candidate` albo `pending_review`. Samo zaakceptowanie twierdzenia nie oznacza
więc automatycznie, że powstał zatwierdzony fakt uniwersalny.

Do porównywania faktów i generowania wartości liczbowych dopuszczamy wyłącznie
`facts.status = approved`. Twierdzenia jakościowe, zalecenia, obserwacje i
opinie mogą być używane dopiero przy `source_statements.status = approved`, z
zachowaniem `statement_kind` oraz `assertion_mode`.

Dopuszczalne przejścia statusów:

```text
candidate       -> approved | pending_review | rejected
pending_review  -> approved | rejected
approved        -> superseded
rejected        -> brak przejścia; nowa ekstrakcja tworzy nowy wpis
superseded      -> brak przejścia
```

Wpisów nie usuwamy przy odrzuceniu ani zastąpieniu. Statusy `draft`,
`needs_review`, `no_data`, `unavailable` i podobne pozostają statusami
specyficznymi dla innych obiektów, takich jak wersja materiału, sekcja,
zadanie weryfikacyjne lub zasób plikowy; nie zastępują statusów tego słownika.

Wartość nie może być ograniczona do `value_min` i `value_max`. Minimalny `value_json` powinien obsługiwać:

```json
{"type":"scalar", "value":22, "unit":"degC"}
{"type":"range", "min":22, "max":28, "unit":"degC", "qualifier":"recommended"}
{"type":"ratio", "left":80, "right":40, "unit":"cm"}
{"type":"list", "items":["połowa marca", "początek kwietnia"]}
{"type":"text", "value":"w drugiej połowie kwietnia"}
```

Przechowujemy wartość oryginalną i ewentualną wartość znormalizowaną. Każda konwersja musi mieć zapisany przelicznik i źródło przelicznika. W MVP nie wykonujemy konwersji wymagających wiedzy spoza źródła.

### 6.4. Decyzje i kolejka weryfikacji

```text
review_tasks
  id, task_type, target_type, target_id, priority
  status, question_json, created_at, resolved_at

decisions
  id, task_id, decision_type, payload_json
  decided_by, decided_at, note

comparison_runs
  id, subject_id, concept_id, created_at, algorithm_version

conflict_groups
  id, comparison_run_id, subject_id, concept_id
  classification, context_state, status

conflict_members
  conflict_group_id, fact_id
```

Decyzja nie powinna być na stałe przywiązana tylko do pary konkretnych faktów. Powinna mieć zakres i typ, na przykład:

- potwierdź alias warunku,
- pozostaw wartości jako osobne warianty,
- traktuj wartości jako konflikt dla tego samego kontekstu,
- wybierz wartość do konkretnego materiału,
- odrzuć błędnie wyekstrahowany fakt,
- dodaj decyzję redakcyjną z własną wartością.

Decyzja redakcyjna nie jest faktem pochodzącym ze źródła. Musi mieć autora, datę, uzasadnienie i etykietę `editorial` w materiale.

### 6.5. Mapa struktury i pakiet kontekstowy dla LLM

Mapa dokumentu jest budowana automatycznie podczas ingestu. Parser:

1. rozpoznaje nagłówki i ich poziomy;
2. tworzy rekordy `document_sections`;
3. łączy każdą sekcję z sekcją nadrzędną przez `parent_section_id`;
4. buduje `path_json` oraz kolejność sekcji;
5. przypisuje każdy `source_block` do właściwego `section_id`;
6. zapisuje `heading_path_json` jako pełną ścieżkę kontekstu;
7. oblicza `structure_confidence`.

Dla znalezionego fragmentu system nie przekazuje LLM samego akapitu. PostgreSQL
buduje pakiet w następującej postaci:

```json
{
  "source_block_id": "block_384",
  "section_id": "section_42",
  "heading_path": [
    "Pomidor",
    "Uprawa pod osłonami",
    "Nawożenie",
    "Niedobór azotu"
  ],
  "current_fragment": {
    "text": "Bieżący fragment źródła...",
    "page_index": 18,
    "locator": "strona 18 pliku"
  },
  "previous_fragment": {
    "text": "Poprzedni fragment w tej samej sekcji..."
  },
  "next_fragment": {
    "text": "Następny fragment w tej samej sekcji..."
  },
  "related_visuals": [
    {
      "visual_asset_id": "visual_12",
      "title": "Objawy niedoboru azotu",
      "caption_text": null,
      "visual_type": "book_schema"
    }
  ],
  "table_context": null
}
```

`previous_fragment` i `next_fragment` mogą mieć wartość `null`, jeżeli
fragment jest pierwszy lub ostatni w sekcji. Nie pobieramy sąsiedniego tekstu
z innego rozdziału tylko dlatego, że znajduje się na tej samej stronie.

Obowiązują następujące reguły:

- ścieżka nagłówków mówi, gdzie znajduje się informacja, ale sama nie jest
  automatycznie faktem;
- bieżący fragment jest podstawowym kandydatem do ekstrakcji twierdzenia;
- poprzedni i następny fragment są kontekstem pomocniczym i mogą wyjaśniać
  zaimki, warunki albo kontynuację zdania;
- tytuł tabeli, podpis schematu i napisy obrazu są dołączane tylko wtedy, gdy
  istnieje formalne powiązanie z blokiem;
- każdy fakt nadal wymaga własnego dowodu z treści źródła;
- lokalizator strony, slajdu, wiersza lub komórki pozostaje częścią dowodu.

Jeżeli `structure_confidence` jest niska albo parser nie potrafi
jednoznacznie ustalić relacji nagłówka z fragmentem, system tworzy
`review_task` typu `structure_review`. Człowiek poprawia wtedy strukturę
jednorazowo, a system ponownie buduje `section_id`, ścieżki i pakiety
kontekstowe. Przy wysokiej pewności nie ma ręcznego etapu zatwierdzania
każdego nagłówka.

Nagłówek może być faktem tylko wtedy, gdy jego własna treść rzeczywiście
zawiera twierdzenie i ma odpowiedni dowód. Samo odziedziczenie tytułu
„Niedobór azotu” nie pozwala modelowi dopisać objawów, przyczyn ani liczb.

## 7. Bezpieczne porównywanie faktów

### 7.1. Reguła

Nie używamy reguły: „sygnatury różne, więc automatycznie `apparent`”. Bezpieczniejsza logika jest taka:

```text
brak zatwierdzonego faktu             -> nie używaj
niepełny albo nieznany kontekst       -> unknown_context
pełny kontekst, ta sama sygnatura,
ta sama wartość                       -> same_value
pełny kontekst, ta sama sygnatura,
inna wartość                          -> real_conflict
pełne konteksty, jawnie rozłączne     -> conditional_variants
pełne konteksty, różne lecz nakładające
się albo nieznana relacja              -> needs_review
```

Przykład: `w gruncie` i `w podłożu bezglebowym` można uznać za rozłączne tylko wtedy, gdy słownik zawiera taką relację. `pod osłonami` i `w tunelu` nie muszą być rozłączne — tunel jest jednym z rodzajów uprawy pod osłonami.

### 7.2. Wartości identyczne też wymagają kontekstu

Dwie identyczne wartości nie powinny być scalane, jeżeli dotyczą różnych podłoży lub faz. Kliknięcie wartości ma pokazywać wszystkie dowody, ale agregacja nie może usuwać informacji o warunku.

### 7.3. Nie używamy tolerancji jako domyślnego scalania

„Niewielka różnica” może mieć znaczenie dla użytkownika. W MVP nie stosujemy tolerancji jako automatycznego `same_value`. Dla pH 6,0–6,5 i pH 6–6,5 można przechować wspólną reprezentację zapisu, ale zakresy 6,2–6,8 i 6,3 pozostają do decyzji redaktora, zgodnie z wymaganiem klienta.

## 8. Pipeline ingestu

### Etap 1: rejestracja źródła

1. Użytkownik podaje tytuł, autora, typ źródła, datę i prawa wykorzystania.
2. System liczy SHA-256 i tworzy `source_version`.
3. Oryginał jest niezmienny.

### Etap 2: strony i struktura

1. Każda strona dostaje `page_index`.
2. System zapisuje tekst z warstwy PDF.
3. Strona jest renderowana do obrazu do późniejszej weryfikacji.
4. Tekst jest dzielony na nagłówki, akapity, ramki i kandydatów tabel.
5. Każdy blok otrzymuje kolejność, tekst i opcjonalne współrzędne.
6. System nie odczytuje numerów wydrukowanych i nie próbuje interpretować
   dużych cyfr jako numerów stron; lokalizatorem jest wyłącznie `page_index`.
7. Parser buduje `document_sections` z relacjami nadrzędna–podrzędna,
   poziomami, ścieżkami i kolejnością.
8. Każdy `source_block` otrzymuje `section_id` oraz pełne
   `heading_path_json`.
9. Dla każdej relacji strukturalnej system zapisuje `structure_confidence`.
10. W MVP wybrane obrazy lub slajdy prezentacji zawierające napisy otrzymują
    rekordy `source_visual_assets`; zwykłe fotografie oraz tabele i schematy
    wymagające pełnej struktury są odłożone do Etapu E.

Dla transkrypcji pipeline działa analogicznie, ale zamiast strony używa
segmentu czasowego:

1. VTT/SRT są dzielone na `source_transcript_segments`.
2. Każdy segment zachowuje `timestamp_start`, `timestamp_end`, tekst i — jeżeli
   występuje — oznaczenie mówcy.
3. Segment może zostać zapisany jako `source_block` typu
   `transcript_segment`, a dowód wskazuje jego identyfikator i zakres czasu.
4. Dla transkrypcji bez timestampów system zachowuje kolejność i tekst, ale
   nie tworzy pozornych znaczników czasu.

Jeżeli struktura jest jednoznaczna, te czynności wykonuje automat. Niska
pewność, przerwany nagłówek, niejasny poziom albo konflikt między układem
strony a rozpoznanym tekstem tworzy zadanie `structure_review` dla człowieka.
Po korekcie mapa jest budowana ponownie, a wszystkie zależne ścieżki
`heading_path_json` zostają zaktualizowane.

Jeżeli strona zawiera złożoną tabelę, w MVP zapisujemy ją jako stronę i
informację o elemencie wymagającym późniejszego przetworzenia. Nie uruchamiamy
jeszcze pełnego ekstraktora tabel. W Etapie E `pdfplumber` może pomóc w prostych
tabelach, ale jego wynik nie jest prawdą dla tabel z kolorowymi pasami i
kontekstem dziedziczonym.

### Etap 3: indeksowanie w Qdrant

Po utworzeniu `source_blocks` worker buduje `retrieval_text` dla każdego logicznego fragmentu, tworzy embedding i wykonuje idempotentny upsert do Qdrant. W payloadzie zapisuje identyfikator bloku, wersję źródła, stronę, ścieżkę nagłówków oraz kontekst tabeli.

Do Qdrant trafiają fragmenty, nie cały PDF jako jeden wektor. Dzięki temu pytanie o temperaturę kiełkowania pomidora może zwrócić właściwy blok ze strony 18, a nie przypadkowy wynik z całej książki.

Przed przejściem do ekstrakcji i generowania system sprawdza, czy wymagane fragmenty zostały poprawnie zindeksowane. Qdrant służy do wyszukania kontekstu; nie jest miejscem rozstrzygania konfliktów ani źródłem wartości.

### Etap 4: kandydaci liczb

Liczby i jednostki najpierw wyszukuje kod deterministyczny. LLM nie powinien wymyślać wartości, które potem tylko sprawdzamy.

Kod zapisuje kandydatów z pozycją w tekście, na przykład:

```json
{
  "raw": "22–28°C",
  "start": 118,
  "end": 125,
  "parsed": {"type":"range", "min":22, "max":28, "unit":"degC"}
}
```

LLM wybiera, że kandydat dotyczy temperatury kiełkowania i przypisuje mu warunek. Nie zwraca własnych liczb.

### Etap 5: ekstrakcja statements i facts

LLM dostaje `context_bundle` z mapą dokumentu, a nie wyrwany blok. Pakiet
zawiera pełną ścieżkę nagłówków, bieżący fragment, poprzedni i następny
fragment, powiązany tytuł tabeli lub ilustracji oraz lokalizator źródła.
Zwraca structured output zawierający:

- typ wypowiedzi,
- podmiot,
- pojęcie lub propozycję nowego pojęcia,
- identyfikator kandydata liczbowego, jeżeli występuje,
- warunki surowe,
- tryb wypowiedzi,
- krótki cytat dowodu.

Program sprawdza:

- czy cytat jest w bloku,
- czy wybrane liczby odpowiadają kandydatom,
- czy jednostka jest zgodna,
- czy dowód wskazuje na właściwy blok, stronę/slajd albo zakres czasu,
- czy podmiot i warunek nie zostały przypisane do innego zdania.

Jeżeli którykolwiek test nie przejdzie, wpis ma `pending_review` i nie może trafić do generowania.

### Etap 6: weryfikacja warunków

Nowe wyrażenie warunku może zostać zaproponowane, ale nie jest automatycznie globalnym aliasem. Jedno pytanie może dotyczyć wielu faktów, jednak odpowiedź musi być zapisana w zakresie workspace’u i domeny.

### Etap 7: porównanie

Porównujemy wyłącznie fakty zatwierdzone. Wynik trafia do `conflict_groups` i do kolejki tylko wtedy, gdy wymaga decyzji.

### Etap 8: generowanie

Do generowania trafiają wybrane i zatwierdzone dowody, fakty oraz rozstrzygnięcia. Najpierw Qdrant wyszukuje logiczne fragmenty pasujące do sekcji i tematów, następnie PostgreSQL pobiera pełny tekst, strukturę i dowody po identyfikatorach. Z tych danych powstaje `context_bundle` przekazywany do modelu. Nie wysyłamy do modelu całej bazy wiedzy.

## 9. Generowanie materiału

### 9.1. Szablon

Szablon opisuje sekcje, na przykład:

```json
{
  "title": "Wysiew i rozsada pomidora",
  "sections": [
    {"code":"sowing_dates", "required_topics":["termin_siewu"]},
    {"code":"substrate", "required_topics":["podloze", "ph"]},
    {"code":"temperature", "required_topics":["temperatura_kielkowania"]},
    {"code":"containers", "required_topics":[]}
  ]
}
```

Brak danych dla jednej sekcji daje `no_data` tej sekcji, a nie zachętę do uzupełnienia wiedzą modelu.

### 9.2. Wyszukiwanie kontekstu

Ścieżka dla sekcji materiału wygląda tak:

```text
temat sekcji + roślina + warunki
        ↓
embedding zapytania
        ↓
Qdrant: wyszukanie fragmentów i filtrów metadanych
        ↓
PostgreSQL: pełny tekst, fakty, dowody i statusy
        ↓
context_bundle
        ↓
LLM tworzy DocumentIR ze slotami
```

Przykład pakietu po znalezieniu fragmentu:

```json
{
  "heading_path": [
    "Pomidor",
    "Uprawa pod osłonami",
    "Nawożenie",
    "Niedobór azotu"
  ],
  "current_block_id": "block_384",
  "current_text": "Bieżący fragment źródła...",
  "previous_block_id": "block_383",
  "next_block_id": "block_385",
  "related_visual_asset_ids": ["visual_12"],
  "source_locator": {
    "page_index": 18,
    "label": "strona 18 pliku"
  }
}
```

Qdrant znajduje `block_384`. Następnie PostgreSQL pobiera jego `section_id`,
pełną ścieżkę, sąsiednie bloki oraz formalnie powiązany tytuł tabeli, schematu
lub obrazu. LLM otrzymuje ten złożony pakiet i dopiero na jego podstawie
ekstrahuje twierdzenie albo tworzy treść sekcji.

Ścieżka nagłówków jest mapą położenia, a nie dowodem. Poprzedni i następny
fragment są kontekstem pomocniczym. Jeżeli dowód nie znajduje się w bieżącym
fragmencie albo w formalnie powiązanym rekordzie tabeli/schematu, twierdzenie
pozostaje niezatwierdzone i nie może zostać użyte tylko dlatego, że pasuje do
tematu nagłówka.

Wyszukiwanie pełnotekstowe w PostgreSQL może służyć do diagnostyki albo pomocniczego filtrowania, ale nie zastępuje Qdrant w podstawowej ścieżce retrievalowej MVP.

### 9.3. Wyjście modelu

Model nie zwraca od razu finalnego HTML-a. Zwraca `DocumentIR`:

```json
{
  "sections": [
    {
      "code": "temperature",
      "blocks": [
        {
          "type": "paragraph",
          "text_template": "Dla kiełkowania stosuje się zakres {{FACT:f_123}}.",
          "fact_refs": ["f_123"],
          "evidence_refs": ["e_456"],
          "statement_refs": []
        }
      ]
    }
  ]
}
```

Liczba trafia do tekstu dopiero podczas renderowania. Każda liczba znajdująca się w tekście modelu poza slotem jest błędem.

Zdania jakościowe mogą być syntezą, ale muszą mieć dowody. Sam typ `synthesis` nie jest dowodem ugruntowania. W MVP nie stosujemy sztywnego limitu 25% syntezy jako głównego zabezpieczenia; ważniejsze jest, aby każdy blok faktograficzny miał evidence.

### 9.4. Źródła w wygenerowanym PDF-ie

Model może wybrać, które znane `evidence_refs` uzasadniają dany blok, ale nie
może samodzielnie napisać tytułu źródła, numeru strony ani timestampu. Otrzymuje
wyłącznie identyfikatory dowodów obecnych w `context_bundle`.

Finalizacja PDF-u przebiega tak:

1. Model zwraca `DocumentIR` z `evidence_refs` przy blokach tekstu.
2. Deterministyczny renderer sprawdza, czy każdy identyfikator istnieje, ma
   zatwierdzony status i wskazuje właściwy dowód.
3. Renderer tworzy treść PDF-u, zbiera wszystkie unikalne źródła wykorzystane
   w danym akapicie i umieszcza ich osobne markery razem na końcu akapitu, na
   przykład: `Pomidor potrzebuje dużo światła. Niedobór azotu powoduje
   jasnozielone liście. [Ź1] [Ź2]`. Markery odnoszą się do całego akapitu;
   dokładne powiązania claims/facts z dowodami pozostają zapisane w danych
   systemu i audycie.
4. Po wyrenderowaniu treści system buduje `source_manifest_json` bez kolejnego
   wymyślania źródeł przez LLM.
5. Do końcowego PDF-u dołączana jest sekcja `Źródła i dowody`, w której każdy
   marker wskazuje tytuł, autora/wydawcę, wersję źródła, lokalizator oraz krótki
   cytat. Dla transkrypcji lokalizatorem jest `timestamp_start`–
   `timestamp_end`, a dla PDF-u/slajdu odpowiednio strona pliku lub numer
   slajdu.

Jeżeli blok nie ma dowodu albo marker nie daje się rozwiązać do zatwierdzonego
`evidence`, PDF pozostaje zablokowany do poprawy. Dzięki temu źródła są
generowane po treści, ale pochodzą z bazy i dokładnych dowodów, a nie z pamięci
modelu.

### 9.5. Kontrola po generowaniu

Najpierw uruchamiane są testy deterministyczne:

- liczba poza slotem,
- brak dowodu,
- nieistniejący identyfikator faktu, dowodu lub lokalizatora,
- użycie faktu `pending_review`,
- użycie wartości z nierozstrzygniętego konfliktu,
- niezgodność podmiotu lub warunku,
- sekcja bez wymaganych tematów.

Kontrola kompletności `structured_records` i rekordów tabelarycznych należy do
Etapu E; nie jest wymaganiem pierwszego MVP.

Dopiero po przejściu tych testów można opcjonalnie uruchomić kontrolę semantyczną LLM dla zdań opisowych. Sędzia LLM jest filtrem pomocniczym, a nie gwarancją groundingu.

Nie należy wykonywać automatycznych prób naprawy, które mogą w razie braku danych dopisać treść. Naprawa może ponownie poprosić model o zgodny format; jeżeli źródła nie wystarczają, wynik pozostaje zablokowany.

## 10. Ręczna edycja i nowe źródła

To jest kluczowa decyzja dla projektu.

`document_version` powinien przechowywać:

- źródłowy zestaw wiedzy użyty do generowania,
- wersję promptu i modelu,
- wygenerowany tekst,
- tekst po ręcznej redakcji,
- dowody przypisane do bloków,
- `source_manifest_json` użyty do sekcji `Źródła i dowody` w PDF-ie,
- identyfikator wygenerowanego pliku PDF,
- status: `draft`, `needs_review`, `approved`.

Po dodaniu nowej książki system:

1. ingestuje ją jako nowe źródło albo nową wersję istniejącego źródła,
2. wyciąga nowe statements i fakty,
3. porównuje je z istniejącą wiedzą,
4. pokazuje nowe konflikty lub zadania do sprawdzenia,
5. pozostawia zatwierdzony tekst i PDF bez zmian,
6. nie tworzy automatycznie nowego szkicu,
7. udostępnia redaktorowi opcjonalną akcję `Utwórz nowy szkic` dla wybranej
   sekcji albo całego rozdziału.

Dopiero po wyraźnym poleceniu redaktora powstaje nowa wersja kandydująca do
porównania z poprzednią. Redaktor może przepisać tylko zmienioną sekcję i
ręcznie zachować własne skrócone zdania. Automatyczny inteligentny merge całej
książki należy odłożyć.

Jeżeli redaktor ręcznie zmieni blok zawierający fakt, blok dostaje `evidence_status = needs_review`. Nie próbujemy udawać, że pierwotne przypisanie nadal na pewno obejmuje zmienione zdanie.

## 11. Zdjęcia i wybrane obrazy źródłowe — Etap E

Poniższy szczegółowy model zdjęć i galerii klienta jest rozszerzeniem poza
pierwsze MVP. W MVP pozostaje tylko wcześniejsza, ograniczona reguła dla
prezentacji: system analizuje wybrane obrazy lub slajdy zawierające tekst,
napisy, etykiety, tabele albo schematy. Zwykłe fotografie nie są opisywane ani
automatycznie dobierane.

Zdjęcia klienta są przesyłane do galerii systemu na VPS-ie i przechowywane w
wydzielonym katalogu danych albo w MinIO. System ma własną kopię potrzebną do
pracy; oryginały mogą nadal pozostać u klienta jako jego kopia. Nie
przewidujemy wariantu, w którym jedyna kopia robocza pozostaje na komputerze
klienta i wymaga działającego agenta lub konektora.

PostgreSQL przechowuje tylko metadane, opisy i powiązania, a nie dane binarne
zdjęć. Aplikacja udostępnia pliki przez uwierzytelniony endpoint, np.
`/api/photo-assets/{id}/content`, albo przez krótkotrwały podpisany URL.
Użytkownik nie dostaje bezpośredniej ścieżki systemowej VPS-a.

Dla zdjęcia klienta trzeba przechowywać:

```text
photo_assets
  id, workspace_id, sha256, perceptual_hash, original_name
  object_key, mime_type, width, height, uploaded_at, availability_status
  asset_role, rights_status, credit

photo_labels
  id, photo_id, label_text, label_type, label_source
  confidence, confirmed_by, status

photo_links
  photo_id, subject_id, topic_code, note, link_source

photo_placements
  id, document_version_id, photo_id, section_code, block_id
  position, caption, placement_source, status
```

Opis zdjęcia i etykiety są opcjonalne. `original_name` zapisujemy dokładnie tak,
jak podał go klient. Nazwa pliku może być źródłem pomocniczej etykiety, ale nie
jest automatycznie zatwierdzonym faktem. Przykład:

```text
Orange_Wellington_owoc_01.jpg
  label_text: Orange Wellington
  label_source: filename
  status: client_declared
```

Jeżeli zdjęcie ma opis klienta albo zatwierdzone etykiety, system może dopasować
je do treści i automatycznie umieścić w roboczej wersji materiału jako
propozycję. Taki wpis ma `photo_placements.status = proposed`. Przed finalnym
PDF-em redaktor zatwierdza zdjęcie, usuwa je albo wybiera inne.

Zdjęcie bez opisu i zatwierdzonych etykiet nie jest dobierane automatycznie.
Redaktor może jednak otworzyć galerię z miniaturami, ręcznie wybrać zdjęcie dla
konkretnej sekcji i opcjonalnie dodać podpis. Sam wybór tworzy powiązanie w
`photo_placements`; nie trzeba wcześniej opisywać całego folderu.

Przepływ Etapu E wygląda następująco:

```text
przesłanie zdjęć do galerii na VPS-ie
→ wygenerowanie i redakcja tekstu
→ automatyczne propozycje opisanych zdjęć oraz ręczny wybór nieopisanych
→ zatwierdzenie umiejscowienia i praw przez redaktora
→ finalny PDF
```

Jeżeli plik jest chwilowo niedostępny, rekord pozostaje w bazie ze statusem
`unavailable`, a system nie usuwa jego opisu ani powiązań.

Powyższy model dotyczy przede wszystkim zdjęć z galerii klienta i jest
wdrażany w Etapie E. Wybrane obrazy prezentacji zawierające napisy pozostają
prostszym przypadkiem MVP: są powiązane ze slajdem i dowodem, a do systemu
trafia przede wszystkim odczytany tekst. Pełna struktura tabelaryczna oraz
rozbudowane schematy pozostają w Etapie E.

Niezależnie od typu źródła do finalnego materiału nie kopiujemy ilustracji,
rysunków ani schematów z książek i prezentacji oraz nie budujemy dla nich
osobnej ścieżki wykorzystania na prawie cytatu. Mogą służyć wyłącznie jako
źródła informacji i dowody. Do PDF-u trafiają tylko własne grafiki stworzone
od podstaw na podstawie zatwierdzonych danych oraz zdjęcia klienta z
potwierdzonym prawem wykorzystania. Własna tabela albo schemat ma własny układ
graficzny i wskazuje źródła danych; nie kopiuje wyglądu elementu z publikacji.

W przypadku zwykłych fotografii z książek i prezentacji system nie tworzy osobnych assetów zdjęciowych, nie uruchamia na nich OCR ani analizy wizyjnej i nie porównuje ich z folderem klienta. Wyrenderowana strona lub slajd może nadal istnieć jako techniczny podgląd dowodu, ale nie oznacza to pobrania znajdującej się na nim fotografii do materiału.

### 11.1 Jak przetwarzamy obrazy z książek i prezentacji

Docelowy zakres jest celowo ograniczony. W pierwszym MVP z prezentacji
pobieramy wyłącznie obrazy lub slajdy, na których widoczne są napisy,
podpisy, etykiety, tabele albo schematy. Tabele i schematy z książek oraz
zdjęcia przesłane przez klienta do galerii są obsługiwane dopiero w Etapie E.

| Obraz | Rola w systemie | Czy może trafić do artykułu? |
|---|---|---|
| Wyrenderowana strona książki | techniczny podgląd strony i dowód lokalizacji | nie jako ilustracja i nie jako pobrane zdjęcie |
| Zwykła fotografia lub ilustracja z książki | pomijana; nie jest częścią ingestu obrazów | nie |
| Tabela, wykres albo schemat z książki | dowód oraz struktura do odczytu danych | nie w formie źródłowej; tylko jako własna tabela lub grafika zbudowana od podstaw z zatwierdzonych danych i ze wskazaniem ich źródeł |
| Wyrenderowany slajd bez napisów | pomijany jako obraz treści; może pozostać technicznym podglądem PDF-u | nie |
| Obraz lub slajd prezentacji z napisami, podpisem, etykietą, tabelą albo schematem | wybrany obraz źródłowy, powiązany ze slajdem i dowodem | nie jako obraz źródłowy; odczytane informacje mogą posłużyć do stworzenia własnej grafiki |
| Zwykła fotografia z prezentacji bez napisów | pomijana | nie |
| Zdjęcie przesłane przez klienta do galerii | kandydat na ilustrację materiału; opisane zdjęcie może być dopasowane automatycznie, a nieopisane wybrane ręcznie | tak, po zatwierdzeniu umiejscowienia i praw przez redaktora |
| Tło slajdu, ikona, ozdobnik lub duplikat | element techniczny/dekoracyjny | nie |

Zdjęcia klienta są katalogowane na podstawie nazw plików oraz opcjonalnych
opisów i etykiet. Nazwa pliku pozostaje źródłową etykietą zdjęcia, ale nie
staje się automatycznie faktem o odmianie lub właściwościach rośliny. Hash
pliku służy do wykrywania duplikatów w galerii; nie ma potrzeby kopiowania ani
łączenia zwykłych fotografii z książek lub prezentacji, ponieważ te obrazy są
z zakresu wyłączone.

OCR nie jest uruchamiany na zwykłych zdjęciach. W MVP może być użyty
selektywnie dla wybranych obrazów prezentacji zawierających napisy, jeżeli
tekst nie jest dostępny w warstwie dokumentu. OCR tabel i schematów należy do
Etapu E. Wynik OCR jest kandydatem do weryfikacji, a nie samodzielnie
zatwierdzonym faktem.

W MVP Qdrant indeksuje tekst źródeł oraz napisy z wybranych obrazów
prezentacji. W Etapie E może dodatkowo indeksować tekst tabel, schematów oraz
opisy i zatwierdzone etykiety zdjęć klienta, aby dopasowywać je do treści. Nie
służy do rozpoznawania zwykłych fotografii ani do ustalania odmiany na
podstawie wyglądu.

## 12. Programy ochrony — Etap E poza pierwszym MVP

Programy ochrony i złożone rekordy tabelaryczne nie są przetwarzane w pierwszym
MVP. Poniższy kontrakt opisuje późniejsze rozszerzenie, aby implementator nie
musiał oddawać struktury tabeli do swobodnej decyzji modelu.

Programy ochrony traktujemy jako osobny pipeline:

1. rozpoznanie strony tabelarycznej,
2. wyrenderowanie strony,
3. ekstrakcja wiersza z kontekstem nagłówków,
4. zapis każdego pola wraz z dowodem komórki lub fragmentu,
5. obowiązkowa weryfikacja człowieka dla wiersza,
6. generowanie dopiero po kompletnym pakiecie pól.

Schemat pól ustala system, a model jedynie proponuje wartości i dowody. Dla
rekordu programu ochrony minimalny schemat obejmuje: fazę BBCH, organizm,
środek, substancję czynną, dawkę, maksymalną liczbę zabiegów, odstęp,
karencję i dodatkowe ograniczenia. Każde pole ma własny dowód. Jeżeli model
nie potrafi wypełnić któregoś pola albo przypisać mu dowodu, rekord pozostaje
niekompletny i nie może być użyty w materiale.

Dla programu ochrony przechowujemy datę dokumentu i jurysdykcję. Materiał nie może przedstawiać zawartości dokumentu z 2025 roku jako aktualnego stanu prawnego bez osobnej weryfikacji.

W pierwszym materiale o wysiewie programy ochrony nie powinny być źródłem retrievalowym. Ich obecność w bazie nie oznacza, że mają być użyte w każdym rozdziale.

## 13. Kryteria akceptacji MVP

1. System uruchamia PostgreSQL i Qdrant już w pierwszym środowisku MVP.
2. Każdy przeszukiwalny `source_block` ma odpowiadający mu wpis w Qdrant z identyfikatorem bloku, wersją źródła, stroną i ścieżką nagłówków.
3. Wyszukiwanie kontekstu dla sekcji materiału korzysta z Qdrant, a następnie pobiera pełne dane z PostgreSQL.
4. System wczytuje pięć dostarczonych PDF-ów i pokazuje stronę pliku z podglądem.
5. Dla każdego PDF-u używa wyłącznie `page_index`, liczonego od 1, i nie
   odczytuje ani nie pokazuje numeru wydrukowanego.
6. Dla przykładowych faktów zapisuje dokładną wartość, jednostkę, warunek, cytat i lokalizator.
7. Nie scala pH gleby z pH pożywki tylko dlatego, że liczby są podobne lub identyczne.
8. Dla nieznanego kontekstu tworzy jedno zadanie w kolejce, zamiast automatycznie uznać wartości za różne.
9. Po rozwiązaniu aliasu warunku kolejne fakty korzystają z tej decyzji, ale alias nie jest globalny poza workspace’em.
10. Programy ochrony i `structured_records` nie są używane w pierwszym MVP;
    pozostają zakresem Etapu E.
11. Transkrypcja jest oznaczona jako praktyka/opinia tam, gdzie wynika to z języka wypowiedzi; nie trafia automatycznie do uniwersalnych faktów.
12. Wygenerowany materiał nie ma liczby poza zatwierdzonym slotem.
13. Kliknięcie dowodu otwiera właściwą stronę, slajd albo zakres czasu oraz kontekst nagłówków.
14. Końcowy PDF zawiera markery zebrane na końcu odpowiednich akapitów i sekcję `Źródła i dowody`, a każdy marker rozwiązuje się do zatwierdzonego `evidence`.
15. Dodanie nowego źródła aktualizuje bazę wiedzy i może pokazać różnice lub
    konflikty, ale nie zmienia zatwierdzonego materiału i nie tworzy
    automatycznie nowego szkicu; szkic powstaje dopiero na polecenie redaktora.
16. Każda wersja źródła ma automatycznie zbudowane `document_sections` z
    hierarchią, ścieżkami, kolejnością i `structure_confidence`.
17. Każdy przeszukiwalny `source_block` ma `section_id` i pełne
    `heading_path_json`.
18. Dla znalezionego bloku system potrafi deterministycznie wskazać poprzedni
    i następny fragment w tej samej sekcji oraz zbudować `context_bundle`.
19. Tytuł tabeli, podpis schematu lub napisy obrazu są przekazane do LLM tylko
    wtedy, gdy istnieje formalne powiązanie w `source_visual_assets`.
20. Niska pewność struktury tworzy `structure_review`, a poprawa przez
    człowieka powoduje ponowne zbudowanie ścieżek i pakietów kontekstowych.
21. Sam nagłówek nie jest liczony jako dowód ani fakt, jeżeli jego treść nie
    zawiera samodzielnego twierdzenia.
22. Golden set może działać bez modelu generującego, ale testuje rzeczywistą
    ścieżkę wyszukiwania przez Qdrant albo używa wcześniej przygotowanych
    embeddingów testowych; nie może omijać Qdrant.

## 14. Golden set na tych plikach

Golden set powinien przechowywać identyfikator pliku, `source_version_id` i `page_index`, a nie sam opis typu „PODR s.16”. Przykładowe przypadki do ręcznej weryfikacji:

| Przypadek | Oczekiwany wynik |
|---|---|
| pH 6,0–6,5 w torfie w dwóch źródłach | ta sama wartość, dwa dowody |
| pH gleby kontra pH pożywki/mat | osobne warianty albo decyzja, nigdy ciche scalenie |
| rozstawa odmian wcześniejszych i późniejszych | wariant zależny od `variety_earliness` |
| 40–60 cm i 40–50 cm dla tego samego kontekstu | realny konflikt do decyzji |
| 22–28°C i 20–22°C bez pełnego kontekstu | `unknown_context` |
| „moim zdaniem”, „u nas”, „zaobserwowałem” w transkrypcji | praktyka/opinia, nie fakt uniwersalny |
| segment VTT/SRT z zakresem czasu | dowód wskazuje `timestamp_start`–`timestamp_end` |

Minimalne metryki:

- 100% liczb w finalnym materiale pochodzi z zatwierdzonych slotów,
- 0 fałszywych scaleń w golden secie,
- 100% kliknięć dowodu prowadzi do właściwego pliku i strony, slajdu albo zakresu czasu,
- 100% nierozstrzygniętych konfliktów blokuje użycie wartości,
- mierzony czas zatwierdzenia sekcji,
- osobno mierzona poprawność ekstrakcji warunku.

## 15. Kolejność implementacji

### Etap A — źródła i podgląd

- Docker Compose: PostgreSQL, Qdrant, API, worker i opcjonalnie Redis.
- migracje źródeł, wersji, stron, segmentów transkrypcji, sekcji, bloków, wybranych obrazów i dowodów,
- import PDF-u, hash, tekst strony, render strony,
- import VTT/SRT z zachowaniem `timestamp_start` i `timestamp_end`,
- automatyczne budowanie mapy `document_sections` i przypisywanie `section_id`,
- utworzenie kolekcji Qdrant i idempotentna synchronizacja `source_blocks` z indeksem,
- widok źródła: strona pliku, tekst, obraz.

### Etap B — fakty i kolejka

- deterministyczne kandydaty liczb,
- structured extraction statements/facts,
- walidacja cytatu i wartości,
- słowniki warunków z `candidate` i `mapped`,
- kolejka zadań i decyzji,
- porównanie faktów w PostgreSQL oraz kontrola kompletności indeksu Qdrant.

### Etap C — materiał

- szablon `Wysiew i rozsada pomidora`,
- retrieval przez Qdrant po subject/concept/context z pobraniem pełnych danych z PostgreSQL,
- budowanie i zapis audytowalnego `context_bundle` dla każdego użytego bloku,
- `DocumentIR`, sloty i renderer,
- audyt deterministyczny,
- widok materiału z klikanymi dowodami,
- finalny PDF z markerami zebranymi na końcu odpowiednich akapitów i sekcją `Źródła i dowody` zbudowaną z `evidence`.

### Etap D — wersjonowanie

- wersje dokumentu,
- ręczna redakcja bloków,
- ingest nowego źródła bez automatycznego tworzenia kandydata materiału,
- informacja o różnicach i konfliktach,
- akcja `Utwórz nowy szkic` uruchamiana wyłącznie przez redaktora,
- brak nadpisywania lub automatycznej regeneracji zatwierdzonego materiału.

### Etap E — rozszerzone tabele i zdjęcia po MVP

- rekordy programów ochrony z ręcznym potwierdzeniem,
- stały schemat pól `structured_records` oraz walidacja kompletności każdego pola,
- galeria zdjęć klienta przechowywana na VPS-ie w katalogu danych albo MinIO;
  PostgreSQL przechowuje tylko metadane i powiązania,
- manifest zdjęć klienta: nazwa, `object_key`, hash, status dostępności, prawa
  i link aplikacji,
- selektywne odczytywanie danych z tabel i schematów z książek wyłącznie jako
  źródeł informacji i dowodów,
- tworzenie od podstaw własnych tabel i schematów z zatwierdzonych danych, bez
  kopiowania wyglądu grafik źródłowych,
- opcjonalne opisy i etykiety zdjęć oraz ich indeksowanie,
- automatyczne umieszczanie opisanych zdjęć w szkicu jako propozycji
  `photo_placements.status = proposed`,
- ręczny wybór nieopisanych zdjęć z galerii oraz zatwierdzenie każdego
  umiejscowienia i praw przed finalnym PDF-em,
- pełny import PPTX/Keynote i automatyczne rozpoznawanie wszystkich obrazów pozostają poza MVP.

## 16. Najważniejsze zmiany względem wersji 2

Zostają: provenance, wersje źródeł, nagłówki nad fragmentem, rozdzielenie
faktów od szerszych twierdzeń, human-in-the-loop, sloty liczbowe, golden set
oraz brak automatycznego nadpisywania i regenerowania zatwierdzonego materiału.

Zmieniają się: warunki dostają jawny stan kompletności, różne sygnatury nie są
automatycznie rozłączne, liczby są wykrywane przed LLM, dowód ma dokładny
fragment i współrzędne, praktyka/opinia jest rozróżniana od faktu,
transkrypcje dostają lokalizator czasowy, lokalizatorem PDF-u jest wyłącznie
strona pliku, PDF dostaje deterministyczny manifest źródeł, złożone tabele i
zdjęcia są przesunięte do Etapu E, do finalnego materiału trafiają wyłącznie
własne grafiki oraz zatwierdzone zdjęcia klienta, Qdrant staje się
obowiązkowym elementem od początku MVP, powstaje formalna mapa struktury
dokumentu dla LLM, a SeaweedFS zostaje odłożony.

To jest wersja, na podstawie której można bezpiecznie pisać pierwsze migracje i pipeline end-to-end.
