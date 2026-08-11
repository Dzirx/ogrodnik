# Kolejka weryfikacji: kontekst + link do strony, usunięcie „struktury dokumentu"

## Kontekst

Po wdrożeniu „Fundamentu GUI redaktora" (F1–F8, zacommitowane) i po pierwszym,
przepisaniu opisów zadań na polski (commit `ff6aec4`), redaktor przeszedł
realną sesję testową klikając po stronie `/review-tasks` i konsekwentnie
trafiał na ślepe zaułki. Rozmowa doprowadziła do jasnej, wielokrotnie
potwierdzonej diagnozy — dwóch osobnych, konkretnych problemów, nie
kosmetycznego niedopracowania:

1. **„Struktura dokumentu" (`structure_review`) nigdy nie ma żadnej decyzji do
   podjęcia.** Sprawdzone wielokrotnie na realnych przykładach z bazy: nawet
   po kliknięciu w konkretną, błędnie rozpoznaną pozycję (np. link URL albo
   podpis pod zdjęciem błędnie uznany za nagłówek), nie ma żadnego przycisku,
   a poprawa nagłówka i tak nie wpływa na żaden fakt ani na wygenerowany
   materiał (fakty mają własny, niezależny dowód). Redaktor: *„kolejka
   weryfikacji powinna mieć rzeczy TYLKO do sprawdzenia i rzeczy JUŻ
   sprawdzone, żadne inne śmieci"* — to jest jasna, słuszna zasada produktowa.
   Ten typ **wychodzi z kolejki weryfikacji w GUI na dobre** (CLI
   `list-review-tasks --type structure_review` zostaje nietknięte, dla osoby
   technicznej, która i tak może to obsłużyć ręcznie).

2. **Pozostałe trzy typy (fakt, warunek, konflikt) pokazują wyrwane,
   bezkontekstowe fragmenty.** Redaktor nie ma jak ocenić izolowanego cytatu
   (`extraction_review`) ani samej frazy (`condition_review`) bez zdania/
   akapitu wokół niej i bez możliwości kliknięcia i zobaczenia oryginalnej
   strony. To nie jest brak zrozumienia ze strony redaktora — to jest
   faktyczny brak danych na ekranie potrzebnych do podjęcia decyzji.
   Sprawdzone w kodzie: dla `condition_review` sytuacja jest gorsza, niż
   wyglądała — `app/extraction/conditions.py::_resolve_or_create_candidate`
   **nigdy nie zapisuje**, z którego zdania/dowodu dana fraza pochodzi
   (`ReviewTask.question_json` zawiera tylko `{"dimension", "raw_text"}`) —
   to jest odstępstwo od własnej, nienegocjowalnej zasady architektury (§3:
   „każda informacja ma dowód: źródło, wersję, lokalizator i fragment").

Ten plan naprawia oba punkty **wyłącznie na poziomie odczytu/prezentacji** w
`/review-tasks` — nie zmienia niczego w tym, jak fakty/warunki/konflikty są
zapisywane, zatwierdzane czy odrzucane (logika `decide()`/`compare_facts`
zostaje nietknięta).

## Kluczowe decyzje

### 1. `structure_review` wypada z `/review-tasks` bezwarunkowo

`review_tasks_list` (`app/api/routers/viewer.py`) filtruje zapytanie tak, by
`task_type == "structure_review"` nigdy nie trafiało do wyniku — **nawet przy
jawnym** `?task_type=structure_review` w URL (nie ma sensu zostawiać
„ślepego" filtra, który i tak zwróci puste karty bez akcji). `TASK_TYPE_LABELS`
traci wpis `structure_review` (usuwa link filtra z paska), a `_describe_task`
traci swoją gałąź `structure_review` (martwy kod po zmianie w zapytaniu —
usuwany, nie zostawiany).

Nie dotykamy `app/ingest/structure.py` (wciąż tworzy te `ReviewTask` przy
niskiej pewności struktury) — wiersze po prostu nie są renderowane w tym
widoku; CLI (`list-review-tasks --type structure_review`) nadal je pokazuje
dla osoby technicznej.

**Zapisana decyzja (potwierdzona weryfikacją agenta Plan):** te zadania są
DZIŚ i tak nieakcjonowalne przez GUI — `decide()` (`app/extraction/
decisions.py`) nigdy nie obsługiwał `structure_review` (rzuca `ValueError`),
a szablon już wcześniej pokazywał dla nich tylko informację „nie ma jeszcze
przycisku decyzji". Po tej zmianie stają się dodatkowo **niewidoczne** w GUI
(wcześniej widoczne, ale bez akcji). To jest zamierzone i świadomie
zaakceptowane — otwarte `structure_review` będą się kumulować w bazie bez
widocznego sygnału dla kogoś korzystającego tylko z przeglądarki; jedyny
wgląd to CLI. Jeśli to się kiedyś okaże problemem (realnie duża liczba
źle rozpoznanych nagłówków wymagających uwagi), to jest osobna, przyszła
decyzja projektowa (zaprojektowanie właściwej interakcji), nie regresja tego
planu.

### 2. Wspólny helper `_evidence_context` — pełny akapit + klikalny link

```python
def _evidence_context(db: Session, evidence: Evidence) -> dict:
    block = db.get(SourceBlock, evidence.source_block_id)
    info = _evidence_source_info(db, evidence)  # juz importowane z render.py
    page_url = None
    if block is not None and block.page_id:
        page = db.get(SourcePage, block.page_id)
        if page is not None:
            page_url = f"/versions/{page.source_version_id}/pages/{page.page_index}"
    return {
        "source_title": info.get("source_title"),
        "locator": info.get("locator"),
        "page_url": page_url,
        "paragraph": block.text if block is not None else None,
        "quote": evidence.quote_text,
    }
```

`page_url` używa **istniejącej** trasy `@router.get("/versions/{version_id}/pages/{page_index}")`
— żadnej nowej trasy. `paragraph` to **całe** `block.text`, realnie różne od
`evidence.quote_text`/`statement.text` (które są dziś identyczne —
`pipeline.py` zapisuje w obu to samo `raw["evidence_quote"]`) — to jest
właściwe „kontekst obok", nie duplikat samego cytatu.

Ograniczenie: dla źródeł typu transkrypcja (`block.page_id` puste,
`transcript_segment_id` ustawione) `page_url` zostaje `None` — nie ma dziś
żadnej trasy per-segment do podlinkowania. Lokalizator tekstowy (zakres
czasu) nadal się wyświetla, tylko bez klikalnego linku. **Nie budujemy** takiej
trasy w tym planie — jawnie poza zakresem.

### 3. `extraction_review` — dodanie `paragraph` + `page_url`

W `_describe_task`, obok istniejącego `detail` (wyciągnięty cytat) i `reason`,
dodano `paragraph`/`page_url` z `_evidence_context(db, evidence)` po
`statement.evidence_id`. Redaktor widzi: wyróżniony cytat + cały akapit
wokół niego + klikalny link „strona X" — może porównać cytat z akapitem na
oko, bez otwierania książki na piechotę, i dodatkowo zweryfikować na
oryginalnym skanie strony przez link.

### 4. `condition_review` — odzyskanie kontekstu przez wyszukanie przykładu, JEDNYM zapytaniem dla całej strony

Ponieważ `ReviewTask.question_json` nie ma referencji do źródła, a
wprowadzanie tego do pipeline'u ekstrakcji byłoby większą, osobną zmianą (i
nie naprawiłoby retroaktywnie ~169 już istniejących zadań), kontekst jest
odzyskiwany **przy odczycie**, korzystając z tego, że `resolve_conditions()`
(`app/extraction/conditions.py`) deterministycznie zapisuje **ten sam kod**
(`ConditionValue.code`) w polu `value` każdego wystąpienia tej samej
znormalizowanej frazy, w `conditions_json.items[]` każdego dotyczącego jej
`SourceStatement` — również tego, które pierwsze utworzyło kandydata.

**Weryfikacja planu (agent Plan) wykryła krytyczny problem wydajności w
pierwszej wersji**: liczenie przykładu i licznika wystąpień **per zadanie**
oznaczałoby do ~400 pełnych skanów tabeli `source_statements` na jedno
wejście na stronę (do 200 zadań × 2 zapytania), bo nie ma indeksu na
`conditions_json`. Poprawka: **jedno zapytanie grupujące, wykonane raz przed
pętlą opisującą zadania**, w `review_tasks_list`:

```sql
SELECT elem->>'value' AS code, min(s.id) AS example_id, count(*) AS cnt
FROM source_statements s,
     jsonb_array_elements(coalesce(s.conditions_json->'items', '[]'::jsonb)) elem
WHERE elem->>'value' = ANY(:codes)
GROUP BY elem->>'value'
```

`_describe_task` dostaje wynik jako słownik `condition_context_by_code` i dla
`condition_review` robi tylko lookup po `value.code` — zero dodatkowych
zapytań SQL per zadanie.

**Zaakceptowane ryzyko**: `ConditionValue.code` jest unikalny tylko per
`(dimension_id, code)`, a hash w `_candidate_code` zależy tylko od
znormalizowanego tekstu frazy, nie od `dimension_id`. Ta sama fraza użyta w
dwóch różnych kategoriach warunku (rzadkie, ale możliwe) teoretycznie
dopasuje się do przykładu z innej kategorii. Skoro to wyłącznie przykład
ilustracyjny do wyświetlenia redaktorowi (nie wpływa na zapis żadnych
danych/decyzji), ryzyko jest akceptowalne.

Szablon jasno oznacza to jako „przykład" z licznikiem wystąpień (np.
„przykład — występuje w 6 miejscach"), nie jako jedyne miejsce wystąpienia.

### 5. `conflict_review` — link do strony w tabeli porównawczej

`_fact_display` dostało pole `page_url`, budowane tym samym
`_evidence_context` na `primary`-evidence faktu. Szablon renderuje
`source_label` jako `<a href>`, gdy `page_url` jest ustawiony.

## Zmiany w plikach

- `app/api/routers/viewer.py`: import `sqlalchemy.text`; `TASK_TYPE_LABELS`
  bez `structure_review`; `review_tasks_list` wyklucza `structure_review`
  bezwarunkowo i buduje `condition_context_by_code` jednym zapytaniem; nowa
  `_evidence_context`; `_fact_display` z `page_url` (i usunięta nieużywana
  zmienna `concept`); `_describe_task` bez gałęzi `structure_review`,
  `extraction_review`/`condition_review` z `paragraph`/`page_url`/
  `occurrence_count`.
- `app/templates/review_tasks.html`: usunięty filtr i martwa gałąź akcji dla
  `structure_review`; wspólny blok renderujący `paragraph` jako `<blockquote>`
  + link do strony dla `extraction_review`/`condition_review`; link w
  kolumnie „Źródło" tabeli `conflict_review`.
- `tests/test_viewer_review_and_concepts.py`: nowy test
  `test_review_tasks_page_excludes_structure_review`.

Żadnych zmian w `app/extraction/decisions.py`, `app/extraction/compare.py`,
`app/extraction/conditions.py`, modelach, migracjach — zmiana wyłącznie
czytająca/prezentacyjna.

## Poza zakresem tego planu

- Zbyt liberalne tworzenie kandydatów warunków przez AI (np. ~90 fraz pod
  `growing_system`, większość niezwiązana z uprawą) — wymaga zmiany promptu
  ekstrakcji albo dodatkowego etapu czyszczenia słownika; zidentyfikowane w
  rozmowie jako realny, osobny problem, niezaadresowany tutaj.
- Zapisywanie referencji do statement/evidence w momencie tworzenia
  `condition_review` (zmiana w `app/extraction/conditions.py`).
- Trasa per-segment dla źródeł typu transkrypcja.
- Filtrowanie/oznaczanie `extraction_review` po `statement_kind`.
- Wersjonowanie materiału (Etap D), Etap E.

## Stan po wykonaniu (2026-08-11)

Zaimplementowane w całości, zweryfikowane automatycznie (130/130 testów,
`docker compose exec api pytest tests/`, w tym nowy test regresyjny dla
wykluczenia `structure_review`) i ręcznie na żywych kontenerach dla każdego z
trzech pozostałych typów zadań, na realnych przykładach z rozmowy:

- `extraction_review` (#210, „Program ochrony pomidora gruntowego") — pełny
  akapit widoczny w `<blockquote>`, klikalny link `/versions/1/pages/5`
  działa.
- `condition_review` — „w ciemnym i suchym miejscu" (#755, kategoria
  `general`) pokazuje przykładowe zdanie o przechowywaniu nasion + link do
  strony 11; „w gruncie" (#756) poprawnie liczy 6 wystąpień.
- `conflict_review` — zbudowany ręcznie scenariusz z prawdziwym dowodem
  potwierdził, że kolumna „Źródło" w tabeli renderuje się jako klikalny link
  (`/versions/{id}/pages/{n}`), a bez dowodu poprawnie spada na plain-text
  fallback („nieznane źródło") bez błędu.

Jedna poprawka odkryta podczas weryfikacji, nieprzewidziana w planie:
niezgodność nazwy klucza w słowniku wynikowym zapytania grupującego
(`"count"` zapisywane przy budowie, `"cnt"` odczytywane w `_describe_task`) —
`KeyError` wykryty przez istniejący test `test_review_tasks_page_filters_by_type`,
naprawione przez ujednolicenie na `"count"`.
