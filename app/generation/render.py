"""Etap C render (architektura §9.4): dopiero po pozytywnym audycie liczby
wchodza do tekstu. Zbiera unikalne dowody per akapit -> marker [Ź1][Ź2] na
koncu akapitu (markery numerowane globalnie, w kolejnosci pierwszego
wystapienia w calym dokumencie, nie per sekcja) i buduje `source_manifest_json`
wylacznie z zatwierdzonych `evidence` - model nigdy nie pisze tytulu/strony
samodzielnie.

`document.html` jest samodzielnym dokumentem (nie {% extends "base.html" %})
- to plik do wydruku przez weasyprint (app/generation/pdf.py), nie strona
nawigacyjna aplikacji; widok webowy materialu (Etap C9) ma osobne szablony.
"""

from jinja2 import Environment, FileSystemLoader

from app.config import settings
from app.db.models import (
    DocumentSection,
    Evidence,
    Fact,
    SourceBlock,
    SourcePage,
    SourceStatement,
    SourceTranscriptSegment,
    SourceVersion,
)

_env = Environment(loader=FileSystemLoader("app/templates"), autoescape=True)

# Jednostki bez spacji przed sufiksem (zapis "22°C", "80%"); "pH" jest
# prefiksem ("pH 6,0"), reszta znanych jednostek z app/extraction/numbers.py
# (cm/mm/m/dni/dzień/tydzień/tygodni/godzina/godzin) dostaje spacje przed sufiksem.
_NO_SPACE_UNITS = {"degC": "°C", "°C": "°C", "%": "%"}


def _fmt_number(value: float) -> str:
    """Polski zapis (przecinek dziesietny). Wartosci calkowite (np. 22.0)
    renderowane bez czesci dziesietnej - oryginalny zapis zrodla ("22" vs
    "22,0") nie jest zachowany po sparsowaniu do float w Etapie B, wiec to
    jest formatowanie, nie odtworzenie cytatu (cytat sam w sobie jest w
    evidence_quote, niezmieniony)."""
    if value == int(value):
        return str(int(value))
    return f"{value}".replace(".", ",")


def _fmt_pair(a: float, b: float) -> tuple[str, str]:
    """Formatuje dwie liczby zakresu/proporcji razem - jesli JEDNA z nich ma
    czesc dziesietna (np. "6,0-6,5" z golden setu, §14), druga (6.0) dostaje
    dopisane ",0" zamiast zgubic precyzje przez zaokraglenie do "6"."""
    a_has_fraction = a != int(a)
    b_has_fraction = b != int(b)
    if not (a_has_fraction or b_has_fraction):
        return str(int(a)), str(int(b))
    a_str = _fmt_number(a) if a_has_fraction else f"{a:.1f}".replace(".", ",")
    b_str = _fmt_number(b) if b_has_fraction else f"{b:.1f}".replace(".", ",")
    return a_str, b_str


def _apply_unit(core: str, unit: str | None) -> str:
    if unit is None:
        return core
    if unit == "pH":
        return f"pH {core}"
    if unit in _NO_SPACE_UNITS:
        return f"{core}{_NO_SPACE_UNITS[unit]}"
    return f"{core} {unit}"


def format_value(value_json: dict, value_text: str | None) -> str:
    value_type = value_json.get("type")
    unit = value_json.get("unit")

    if value_type == "scalar":
        return _apply_unit(_fmt_number(value_json["value"]), unit)
    if value_type == "range":
        lo, hi = _fmt_pair(value_json["min"], value_json["max"])
        return _apply_unit(f"{lo}–{hi}", unit)
    if value_type == "ratio":
        left, right = _fmt_pair(value_json["left"], value_json["right"])
        return _apply_unit(f"{left}x{right}", unit)
    if value_type == "text":
        return value_text if value_text is not None else str(value_json.get("value", ""))
    raise ValueError(f"nieobslugiwany typ wartosci original_value_json: {value_type!r}")


def _resolve_source_version_id(db, block: SourceBlock) -> int | None:
    """`SourceBlock` nie ma source_version_id wprost - wyznacz go po
    section (zwykla sciezka dla zaindeksowanych blokow, wymagana przez
    app/indexing/sync.py) albo po page/transcript_segment (fallback, gdyby
    section_id byl null)."""
    if block.section_id:
        section = db.get(DocumentSection, block.section_id)
        if section is not None:
            return section.source_version_id
    if block.page_id:
        page = db.get(SourcePage, block.page_id)
        if page is not None:
            return page.source_version_id
    if block.transcript_segment_id:
        segment = db.get(SourceTranscriptSegment, block.transcript_segment_id)
        if segment is not None:
            return segment.source_version_id
    return None


def _resolve_block_source(db, block: SourceBlock | None):
    version_id = _resolve_source_version_id(db, block) if block else None
    version = db.get(SourceVersion, version_id) if version_id else None
    source = version.source if version else None
    return version, source


def get_evidence_locator(db, evidence: Evidence) -> str | None:
    """Wspolny resolver lokalizatora - uzywany przez render.py (wyswietlenie)
    i audit.py (§9.5: "nieistniejacy... lokalizator" ma blokowac dokument,
    nie tylko cicho pominac sie w wydruku). Dla PDF-u/ksiazki zwraca
    "strona N", dla prezentacji "slajd N" (§9.4 - to samo pole page_index,
    inna etykieta w zaleznosci od Source.kind), dla transkrypcji zakres
    czasu. None gdy nie da sie rozwiazac ani jednego z tych trzech."""
    block = db.get(SourceBlock, evidence.source_block_id)
    if block is None:
        return None

    if block.transcript_segment_id:
        segment = db.get(SourceTranscriptSegment, block.transcript_segment_id)
        if segment and segment.timestamp_start:
            return f"{segment.timestamp_start}–{segment.timestamp_end}"

    if block.page_id:
        page = db.get(SourcePage, block.page_id)
        if page is not None:
            _, source = _resolve_block_source(db, block)
            label = "slajd" if source is not None and source.kind == "pdf_presentation" else "strona"
            return f"{label} {page.page_index}"

    return None


def _evidence_source_info(db, evidence: Evidence) -> dict:
    block = db.get(SourceBlock, evidence.source_block_id)
    version, source = _resolve_block_source(db, block)

    # PDF jest plikiem otwieranym poza sesja przegladarki - link do strony
    # zrodlowej musi byc bezwzgledny (settings.public_base_url), nie sama
    # sciezka jak w widoku webowym (por. viewer.py::_evidence_context). Dla
    # transkrypcji (brak page_id) zostaje None - brak dzis trasy per-segment
    # do podlinkowania.
    source_url = None
    if block is not None and block.page_id:
        page = db.get(SourcePage, block.page_id)
        if page is not None:
            source_url = f"{settings.public_base_url}/versions/{page.source_version_id}/pages/{page.page_index}"

    return {
        "source_title": source.title if source else None,
        "source_author": source.author if source else None,
        "source_publisher": source.publisher if source else None,
        "source_version_id": version.id if version else None,
        "locator": get_evidence_locator(db, evidence),
        "source_url": source_url,
    }


def render_document(db, document_ir: dict, section_labels: dict[str, str], title: str) -> tuple[str, dict]:
    marker_by_evidence_ref: dict[str, int] = {}
    sections_rendered = []

    for section in document_ir["sections"]:
        paragraphs = []
        for block in section.get("blocks", []):
            text = block["text_template"]
            unverified_fact_refs = set(block.get("unverified_fact_refs", []))
            for fact_ref in block.get("fact_refs", []):
                # blok oznaczony needs_review (patrz docs/plans,
                # app/generation/audit.py::flag_unverified_blocks) moze
                # wskazywac fakt, ktory audyt uznal za niewazny (nieoferowany/
                # nieaktualny/nieaprobowany - model potrafi napisac slot
                # {{FACT:f_ID}} wskazujacy fakt spoza tego, co realnie
                # dostal, bo text_template to wolny tekst, nie ograniczony
                # schematem enum jak sam fact_refs). Pokazujemy PRAWDZIWA
                # wartosc faktu (jesli fakt istnieje), z jawna adnotacja "to
                # niepotwierdzone" - zamiast ukrywac liczbe za ogolnikowym
                # placeholderem. Jesli fakt w ogole nie istnieje (model
                # wymyslil ID od zera) - nie ma zadnej prawdziwej wartosci do
                # pokazania, tylko jawna informacja o tym.
                fact = db.get(Fact, int(fact_ref[len("f_") :]))
                if fact is None:
                    replacement = "(brak takiej wartości w źródłach)"
                else:
                    value_text = format_value(fact.original_value_json, fact.original_value_text)
                    replacement = (
                        f"{value_text} (wartość niepotwierdzona)" if fact_ref in unverified_fact_refs else value_text
                    )
                text = text.replace("{{FACT:" + fact_ref + "}}", replacement)

            # statement_refs sa dowodem rownie legalnym jak evidence_refs
            # (patrz app/generation/audit.py::_audit_block, prompt w llm.py)
            # - kazdy SourceStatement ma wlasny evidence_id, wiec cytowanie
            # go w tekscie powinno tez tworzyc marker/wpis w "Zrodla i
            # dowody", nawet gdy blok nie deklarowal evidence_refs osobno.
            # Lista (nie set) - zachowuje kolejnosc evidence_refs jak dotad
            # (testy asertuja konkretne numery markerow), statement-owe
            # dowody dokladane na koncu, bez duplikatow.
            evidence_refs_for_markers = list(block.get("evidence_refs", []))
            seen_evidence_refs = set(evidence_refs_for_markers)
            for statement_ref in block.get("statement_refs", []):
                statement = db.get(SourceStatement, int(statement_ref[len("s_") :]))
                if statement is not None and statement.evidence_id is not None:
                    resolved_ref = f"e_{statement.evidence_id}"
                    if resolved_ref not in seen_evidence_refs:
                        seen_evidence_refs.add(resolved_ref)
                        evidence_refs_for_markers.append(resolved_ref)

            markers = []
            for evidence_ref in evidence_refs_for_markers:
                if evidence_ref not in marker_by_evidence_ref:
                    marker_by_evidence_ref[evidence_ref] = len(marker_by_evidence_ref) + 1
                markers.append(marker_by_evidence_ref[evidence_ref])
            if markers:
                text = text + " " + " ".join(f"[Ź{m}]" for m in sorted(set(markers)))

            paragraphs.append({"text": text, "needs_review": bool(block.get("needs_review"))})

        sections_rendered.append(
            {"code": section["code"], "label": section_labels.get(section["code"], section["code"]), "paragraphs": paragraphs}
        )

    manifest = []
    for evidence_ref, marker in sorted(marker_by_evidence_ref.items(), key=lambda kv: kv[1]):
        evidence = db.get(Evidence, int(evidence_ref[len("e_") :]))
        if evidence is None:
            # jak wyzej - needs_review blok moze wskazywac nieistniejacy dowod
            continue
        info = _evidence_source_info(db, evidence)
        manifest.append({"marker": marker, "quote": evidence.quote_text, **info})

    html = _env.get_template("document.html").render(title=title, sections=sections_rendered, manifest=manifest)
    return html, {"markers": manifest}
