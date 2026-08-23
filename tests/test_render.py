import pytest

from app.config import settings
from app.db.base import SessionLocal
from app.db.models import (
    Evidence,
    Fact,
    Source,
    SourceBlock,
    SourcePage,
    SourceStatement,
    SourceTranscriptSegment,
    SourceVersion,
    Workspace,
)
from app.generation.render import format_value, get_evidence_locator, render_document

NOT_STATED = {"context_state": "not_stated", "items": []}


@pytest.mark.parametrize(
    "value_json,value_text,expected",
    [
        ({"type": "scalar", "value": 22.0, "unit": "degC"}, None, "22°C"),
        ({"type": "scalar", "value": 6.5, "unit": "pH"}, None, "pH 6,5"),
        ({"type": "range", "min": 22.0, "max": 28.0, "unit": "degC"}, None, "22–28°C"),
        ({"type": "range", "min": 6.0, "max": 6.5, "unit": "pH"}, None, "pH 6,0–6,5"),
        ({"type": "ratio", "left": 80.0, "right": 40.0, "unit": "cm"}, None, "80x40 cm"),
        ({"type": "scalar", "value": 5.0, "unit": "dni"}, None, "5 dni"),
        ({"type": "scalar", "value": 50.0, "unit": "%"}, None, "50%"),
        ({"type": "text", "value": "gleba"}, "gleba", "gleba"),
    ],
)
def test_format_value(value_json, value_text, expected):
    assert format_value(value_json, value_text) == expected


def test_format_value_unknown_type_raises():
    with pytest.raises(ValueError):
        format_value({"type": "list", "items": []}, None)


@pytest.fixture
def scenario():
    db = SessionLocal()
    ws = Workspace(name="pytest-tmp-render")
    db.add(ws)
    db.commit()
    source = Source(workspace_id=ws.id, kind="pdf_book", title="Ksiazka testowa", author="Jan Testowy", source_role="poradnik", rights_status="confirmed")
    db.add(source)
    db.commit()
    version = SourceVersion(source_id=source.id, sha256="x", object_key="u")
    db.add(version)
    db.commit()
    page = SourcePage(source_version_id=version.id, page_index=7, extracted_text="")
    db.add(page)
    db.commit()
    block = SourceBlock(page_id=page.id, section_id=None, sequence_no=0, block_type="paragraph", text="tekst", heading_path_json=[])
    db.add(block)
    db.commit()
    evidence_a = Evidence(source_block_id=block.id, quote_text="cytat A", start_offset=0, end_offset=5, locator_json={}, evidence_status="approved")
    evidence_b = Evidence(source_block_id=block.id, quote_text="cytat B", start_offset=0, end_offset=5, locator_json={}, evidence_status="approved")
    db.add_all([evidence_a, evidence_b])
    db.commit()
    statement = SourceStatement(source_version_id=version.id, statement_kind="descriptive_fact", assertion_mode="is", text="t", evidence_id=evidence_a.id, conditions_json=NOT_STATED, status="approved")
    db.add(statement)
    db.commit()
    fact = Fact(source_statement_id=statement.id, original_value_json={"type": "scalar", "value": 22.0, "unit": "degC"}, conditions_json=NOT_STATED, status="approved")
    db.add(fact)
    db.commit()

    yield db, fact.id, evidence_a.id, evidence_b.id, version.id

    db.query(Fact).filter_by(id=fact.id).delete()
    db.query(SourceStatement).filter_by(id=statement.id).delete()
    db.query(Evidence).filter(Evidence.id.in_([evidence_a.id, evidence_b.id])).delete(synchronize_session=False)
    db.query(SourceBlock).filter_by(id=block.id).delete()
    db.query(SourcePage).filter_by(id=page.id).delete()
    db.query(SourceVersion).filter_by(id=version.id).delete()
    db.query(Source).filter_by(id=source.id).delete()
    db.query(Workspace).filter_by(id=ws.id).delete()
    db.commit()
    db.close()


def test_render_document_substitutes_value_and_appends_marker(scenario):
    db, fact_id, evidence_a_id, evidence_b_id, version_id = scenario
    document_ir = {
        "sections": [
            {
                "code": "temperature",
                "status": "has_data",
                "blocks": [
                    {
                        "type": "paragraph",
                        "text_template": f"Zakres to {{{{FACT:f_{fact_id}}}}}.",
                        "fact_refs": [f"f_{fact_id}"],
                        "evidence_refs": [f"e_{evidence_a_id}"],
                        "statement_refs": [],
                    }
                ],
            }
        ]
    }

    html, manifest = render_document(db, document_ir, {"temperature": "Temperatura"}, "Tytul")

    assert "Zakres to 22°C. [Ź1]" in html
    assert manifest["markers"] == [
        {
            "marker": 1,
            "quote": "cytat A",
            "source_title": "Ksiazka testowa",
            "source_author": "Jan Testowy",
            "source_publisher": None,
            "source_version_id": version_id,
            "locator": "strona 7",
            "source_url": f"{settings.public_base_url}/versions/{version_id}/pages/7",
        }
    ]


def test_render_document_shows_real_value_with_disclaimer_for_unverified_fact_ref(scenario):
    """fact_ref oznaczony jako unverified (patrz docs/plans,
    app/generation/audit.py::flag_unverified_blocks) - fakt istnieje, wiec
    pokazujemy jego PRAWDZIWA wartosc, ale z jawna adnotacja, nie ogolnikowym
    placeholderem ukrywajacym liczbe."""
    db, fact_id, evidence_a_id, evidence_b_id, version_id = scenario
    document_ir = {
        "sections": [
            {
                "code": "temperature",
                "status": "has_data",
                "blocks": [
                    {
                        "type": "paragraph",
                        "text_template": f"Zakres to {{{{FACT:f_{fact_id}}}}}.",
                        "fact_refs": [f"f_{fact_id}"],
                        "evidence_refs": [f"e_{evidence_a_id}"],
                        "statement_refs": [],
                        "needs_review": True,
                        "unverified_fact_refs": [f"f_{fact_id}"],
                    }
                ],
            }
        ]
    }

    html, manifest = render_document(db, document_ir, {"temperature": "Temperatura"}, "Tytul")

    assert "Zakres to 22°C (wartość niepotwierdzona). [Ź1]" in html


def test_render_document_shows_missing_value_note_for_nonexistent_fact(scenario):
    """fact_ref wskazujacy fakt, ktory w ogole nie istnieje (model wymyslil
    ID) - nie ma zadnej prawdziwej wartosci do pokazania, tylko jawna
    informacja o tym (nie surowy "{{FACT:...}}", nie crash)."""
    db, fact_id, evidence_a_id, evidence_b_id, version_id = scenario
    nonexistent_id = fact_id + 999999
    document_ir = {
        "sections": [
            {
                "code": "temperature",
                "status": "has_data",
                "blocks": [
                    {
                        "type": "paragraph",
                        "text_template": f"Zakres to {{{{FACT:f_{nonexistent_id}}}}}.",
                        "fact_refs": [f"f_{nonexistent_id}"],
                        "evidence_refs": [f"e_{evidence_a_id}"],
                        "statement_refs": [],
                        "needs_review": True,
                        "unverified_fact_refs": [f"f_{nonexistent_id}"],
                    }
                ],
            }
        ]
    }

    html, manifest = render_document(db, document_ir, {"temperature": "Temperatura"}, "Tytul")

    assert "Zakres to (brak takiej wartości w źródłach). [Ź1]" in html
    assert "{{FACT:" not in html


def test_render_document_builds_marker_from_statement_ref_evidence(scenario):
    """statement_refs sa dowodem rownie legalny jak evidence_refs (patrz
    app/generation/audit.py::_audit_block, decyzja 2026-08-14) - blok, ktory
    deklaruje TYLKO statement_refs (bez evidence_refs), powinien mimo to
    dostac marker/wpis w "Zrodla i dowody", wziety z evidence_id statementu."""
    db, fact_id, evidence_a_id, evidence_b_id, version_id = scenario
    fact = db.get(Fact, fact_id)
    statement_id = fact.source_statement_id
    document_ir = {
        "sections": [
            {
                "code": "sec",
                "status": "has_data",
                "blocks": [
                    {
                        "type": "paragraph",
                        "text_template": "Tresc oparta na statemencie.",
                        "fact_refs": [],
                        "evidence_refs": [],
                        "statement_refs": [f"s_{statement_id}"],
                    }
                ],
            }
        ]
    }

    html, manifest = render_document(db, document_ir, {"sec": "Sekcja"}, "Tytul")

    assert "Tresc oparta na statemencie. [Ź1]" in html
    assert manifest["markers"][0]["marker"] == 1
    assert manifest["markers"][0]["quote"] == "cytat A"  # evidence_a - powiazany ze statementem w fixture


def test_render_document_shares_marker_for_repeated_evidence_and_increments_for_new(scenario):
    db, fact_id, evidence_a_id, evidence_b_id, version_id = scenario
    document_ir = {
        "sections": [
            {
                "code": "temperature",
                "status": "has_data",
                "blocks": [
                    {
                        "type": "paragraph",
                        "text_template": "Pierwszy akapit.",
                        "fact_refs": [],
                        "evidence_refs": [f"e_{evidence_a_id}"],
                        "statement_refs": [],
                    },
                    {
                        "type": "paragraph",
                        "text_template": "Drugi akapit, ten sam dowod.",
                        "fact_refs": [],
                        "evidence_refs": [f"e_{evidence_a_id}"],
                        "statement_refs": [],
                    },
                    {
                        "type": "paragraph",
                        "text_template": "Trzeci akapit, nowy dowod.",
                        "fact_refs": [],
                        "evidence_refs": [f"e_{evidence_b_id}"],
                        "statement_refs": [],
                    },
                ],
            }
        ]
    }

    html, manifest = render_document(db, document_ir, {"temperature": "Temperatura"}, "Tytul")

    assert "Pierwszy akapit. [Ź1]" in html
    assert "Drugi akapit, ten sam dowod. [Ź1]" in html
    assert "Trzeci akapit, nowy dowod. [Ź2]" in html
    assert [m["marker"] for m in manifest["markers"]] == [1, 2]


def test_render_document_manifest_has_no_source_url_for_transcript_evidence():
    """Transkrypcja nie ma dzis trasy per-segment (patrz render.py::_evidence_source_info)
    - source_url musi zostac None, zamiast linkowac do nieistniejacej strony."""
    db = SessionLocal()
    ws = Workspace(name="pytest-tmp-render-transcript")
    db.add(ws)
    db.commit()
    source = Source(workspace_id=ws.id, kind="transcript", title="Nagranie testowe", source_role="poradnik", rights_status="confirmed")
    db.add(source)
    db.commit()
    version = SourceVersion(source_id=source.id, sha256="x", object_key="u")
    db.add(version)
    db.commit()
    segment = SourceTranscriptSegment(source_version_id=version.id, sequence_no=0, timestamp_start="00:01", timestamp_end="00:05", text="tekst")
    db.add(segment)
    db.commit()
    block = SourceBlock(transcript_segment_id=segment.id, section_id=None, sequence_no=0, block_type="paragraph", text="tekst", heading_path_json=[])
    db.add(block)
    db.commit()
    evidence = Evidence(source_block_id=block.id, quote_text="cytat", start_offset=0, end_offset=5, locator_json={}, evidence_status="approved")
    db.add(evidence)
    db.commit()

    document_ir = {
        "sections": [
            {
                "code": "sec",
                "status": "has_data",
                "blocks": [
                    {
                        "type": "paragraph",
                        "text_template": "Tresc.",
                        "fact_refs": [],
                        "evidence_refs": [f"e_{evidence.id}"],
                        "statement_refs": [],
                    }
                ],
            }
        ]
    }

    try:
        html, manifest = render_document(db, document_ir, {"sec": "Sekcja"}, "Tytul")
        assert manifest["markers"][0]["source_url"] is None
    finally:
        db.query(Evidence).filter_by(id=evidence.id).delete()
        db.query(SourceBlock).filter_by(id=block.id).delete()
        db.query(SourceTranscriptSegment).filter_by(id=segment.id).delete()
        db.query(SourceVersion).filter_by(id=version.id).delete()
        db.query(Source).filter_by(id=source.id).delete()
        db.query(Workspace).filter_by(id=ws.id).delete()
        db.commit()
        db.close()


def test_get_evidence_locator_uses_slajd_label_for_presentation_source():
    db = SessionLocal()
    ws = Workspace(name="pytest-tmp-render-presentation")
    db.add(ws)
    db.commit()
    source = Source(workspace_id=ws.id, kind="pdf_presentation", title="Prezentacja testowa", source_role="poradnik", rights_status="confirmed")
    db.add(source)
    db.commit()
    version = SourceVersion(source_id=source.id, sha256="x", object_key="u")
    db.add(version)
    db.commit()
    page = SourcePage(source_version_id=version.id, page_index=3, extracted_text="")
    db.add(page)
    db.commit()
    block = SourceBlock(page_id=page.id, section_id=None, sequence_no=0, block_type="paragraph", text="tekst", heading_path_json=[])
    db.add(block)
    db.commit()
    evidence = Evidence(source_block_id=block.id, quote_text="cytat", start_offset=0, end_offset=5, locator_json={}, evidence_status="approved")
    db.add(evidence)
    db.commit()

    try:
        assert get_evidence_locator(db, evidence) == "slajd 3"
    finally:
        db.query(Evidence).filter_by(id=evidence.id).delete()
        db.query(SourceBlock).filter_by(id=block.id).delete()
        db.query(SourcePage).filter_by(id=page.id).delete()
        db.query(SourceVersion).filter_by(id=version.id).delete()
        db.query(Source).filter_by(id=source.id).delete()
        db.query(Workspace).filter_by(id=ws.id).delete()
        db.commit()
        db.close()
