import pytest

from app.db.base import SessionLocal
from app.db.models import (
    ComparisonRun,
    Concept,
    ConflictGroup,
    ConflictMember,
    Evidence,
    Fact,
    Source,
    SourceBlock,
    SourcePage,
    SourceStatement,
    SourceVersion,
    Subject,
    Workspace,
)
from app.generation.audit import audit_document, flag_unverified_blocks

NOT_STATED = {"context_state": "not_stated", "items": []}


@pytest.fixture
def scenario():
    db = SessionLocal()
    ws = Workspace(name="pytest-tmp-audit")
    db.add(ws)
    db.commit()
    subject = Subject(workspace_id=ws.id, name="pomidor", status="approved")
    db.add(subject)
    db.commit()
    concept = Concept(workspace_id=ws.id, code="test_concept", label="Test", data_type="numeric", status="approved")
    db.add(concept)
    db.commit()
    source = Source(workspace_id=ws.id, kind="pdf_book", title="T", source_role="poradnik", rights_status="confirmed")
    db.add(source)
    db.commit()
    version = SourceVersion(source_id=source.id, sha256="x", object_key="u")
    db.add(version)
    db.commit()
    page = SourcePage(source_version_id=version.id, page_index=1, extracted_text="")
    db.add(page)
    db.commit()
    block = SourceBlock(page_id=page.id, section_id=None, sequence_no=0, block_type="paragraph", text="tekst", heading_path_json=[])
    db.add(block)
    db.commit()
    evidence = Evidence(
        source_block_id=block.id, quote_text="cytat", start_offset=0, end_offset=5,
        locator_json={}, evidence_status="approved",
    )
    db.add(evidence)
    db.commit()
    statement = SourceStatement(
        source_version_id=version.id, statement_kind="descriptive_fact", assertion_mode="is",
        text="tekst", evidence_id=evidence.id, conditions_json=NOT_STATED, status="approved",
    )
    db.add(statement)
    db.commit()
    fact = Fact(
        source_statement_id=statement.id, subject_id=subject.id, concept_id=concept.id,
        original_value_json={"type": "scalar", "value": 5, "unit": None}, conditions_json=NOT_STATED, status="approved",
    )
    db.add(fact)
    db.commit()

    yield db, subject.id, concept.id, evidence.id, statement.id, fact.id

    db.query(ConflictMember).filter_by(fact_id=fact.id).delete(synchronize_session=False)
    db.query(ConflictGroup).filter_by(concept_id=concept.id).delete(synchronize_session=False)
    db.query(ComparisonRun).filter_by(concept_id=concept.id).delete(synchronize_session=False)
    db.query(Fact).filter_by(id=fact.id).delete()
    db.query(SourceStatement).filter_by(id=statement.id).delete()
    db.query(Evidence).filter_by(id=evidence.id).delete()
    db.query(SourceBlock).filter_by(id=block.id).delete()
    db.query(SourcePage).filter_by(id=page.id).delete()
    db.query(SourceVersion).filter_by(id=version.id).delete()
    db.query(Source).filter_by(id=source.id).delete()
    db.query(Concept).filter_by(id=concept.id).delete()
    db.query(Subject).filter_by(id=subject.id).delete()
    db.query(Workspace).filter_by(id=ws.id).delete()
    db.commit()
    db.close()


def _base_source_set(fact_id, evidence_id, statement_id=None):
    topics = {"test_concept": {"fact_ids_offered": [f"f_{fact_id}"], "evidence_ids_offered": [f"e_{evidence_id}"]}}
    source_set = {"topics": topics}
    if statement_id is not None:
        source_set = {
            "statements": {
                "statement_ids_offered": [f"s_{statement_id}"],
                "evidence_ids_offered": [f"e_{evidence_id}"],
            }
        }
    return source_set


def _document_with_block(block: dict, status="has_data") -> dict:
    return {"sections": [{"code": "sec", "status": status, "blocks": [block] if block else []}]}


def test_clean_block_has_no_violations(scenario):
    db, subject_id, concept_id, evidence_id, statement_id, fact_id = scenario
    block = {
        "type": "paragraph",
        "text_template": f"Zakres wynosi {{{{FACT:f_{fact_id}}}}}.",
        "fact_refs": [f"f_{fact_id}"],
        "evidence_refs": [f"e_{evidence_id}"],
        "statement_refs": [],
    }
    document_ir = _document_with_block(block)
    source_set = {"sec": _base_source_set(fact_id, evidence_id)}

    assert audit_document(db, document_ir, source_set) == []


def test_slot_without_declared_fact_ref_is_violation(scenario):
    db, subject_id, concept_id, evidence_id, statement_id, fact_id = scenario
    block = {
        "type": "paragraph",
        "text_template": f"Zakres wynosi {{{{FACT:f_{fact_id}}}}}.",
        "fact_refs": [],
        "evidence_refs": [f"e_{evidence_id}"],
        "statement_refs": [],
    }
    violations = audit_document(db, _document_with_block(block), {"sec": _base_source_set(fact_id, evidence_id)})
    assert any(v["rule"] == "slot_fact_refs_mismatch" for v in violations)


def test_declared_fact_ref_without_slot_is_violation(scenario):
    db, subject_id, concept_id, evidence_id, statement_id, fact_id = scenario
    block = {
        "type": "paragraph",
        "text_template": "Brak slotu w tekscie.",
        "fact_refs": [f"f_{fact_id}"],
        "evidence_refs": [f"e_{evidence_id}"],
        "statement_refs": [],
    }
    violations = audit_document(db, _document_with_block(block), {"sec": _base_source_set(fact_id, evidence_id)})
    assert any(v["rule"] == "slot_fact_refs_mismatch" for v in violations)


def test_bare_number_outside_slot_is_violation(scenario):
    db, subject_id, concept_id, evidence_id, statement_id, fact_id = scenario
    block = {
        "type": "paragraph",
        "text_template": f"Zakres to 22-28 stopni, patrz {{{{FACT:f_{fact_id}}}}}.",
        "fact_refs": [f"f_{fact_id}"],
        "evidence_refs": [f"e_{evidence_id}"],
        "statement_refs": [],
    }
    violations = audit_document(db, _document_with_block(block), {"sec": _base_source_set(fact_id, evidence_id)})
    assert any(v["rule"] == "bare_number_outside_slot" for v in violations)


def test_bare_number_outside_slot_is_allowed_when_section_has_no_offered_facts(scenario):
    """Decyzja produktowa 2026-08-14 (patrz docs/plans): sekcja czysto
    statement-based (bez zadnych oferowanych Faktow) nie ma jak spelnic
    wymogu "liczba = slot" - liczba wprost w tekscie jest tam dozwolona,
    dopoki caly blok ma wlasny dowod (evidence_refs/statement_refs)."""
    db, subject_id, concept_id, evidence_id, statement_id, fact_id = scenario
    block = {
        "type": "paragraph",
        "text_template": "Zakres to 22-28 stopni, wedlug zrodla.",
        "fact_refs": [],
        "evidence_refs": [f"e_{evidence_id}"],
        "statement_refs": [f"s_{statement_id}"],
    }
    source_set = {"sec": _base_source_set(fact_id, evidence_id, statement_id=statement_id)}
    violations = audit_document(db, _document_with_block(block), source_set)
    assert not any(v["rule"] == "bare_number_outside_slot" for v in violations)


def test_fact_ref_not_offered_is_violation(scenario):
    db, subject_id, concept_id, evidence_id, statement_id, fact_id = scenario
    other_fact_ref = f"f_{fact_id + 999999}"
    block = {
        "type": "paragraph",
        "text_template": f"Zakres wynosi {{{{FACT:{other_fact_ref}}}}}.",
        "fact_refs": [other_fact_ref],
        "evidence_refs": [f"e_{evidence_id}"],
        "statement_refs": [],
    }
    violations = audit_document(db, _document_with_block(block), {"sec": _base_source_set(fact_id, evidence_id)})
    assert any(v["rule"] == "fact_ref_not_offered" for v in violations)


def test_fact_not_approved_is_violation(scenario):
    db, subject_id, concept_id, evidence_id, statement_id, fact_id = scenario
    fact = db.get(Fact, fact_id)
    fact.status = "pending_review"
    db.commit()

    block = {
        "type": "paragraph",
        "text_template": f"Zakres wynosi {{{{FACT:f_{fact_id}}}}}.",
        "fact_refs": [f"f_{fact_id}"],
        "evidence_refs": [f"e_{evidence_id}"],
        "statement_refs": [],
    }
    violations = audit_document(db, _document_with_block(block), {"sec": _base_source_set(fact_id, evidence_id)})
    assert any(v["rule"] == "fact_not_approved" for v in violations)


def test_fact_in_open_conflict_is_violation(scenario):
    db, subject_id, concept_id, evidence_id, statement_id, fact_id = scenario
    run = ComparisonRun(subject_id=subject_id, concept_id=concept_id, algorithm_version="test")
    db.add(run)
    db.flush()
    group = ConflictGroup(
        comparison_run_id=run.id, subject_id=subject_id, concept_id=concept_id,
        classification="real_conflict", context_state="complete", status="open",
    )
    db.add(group)
    db.flush()
    db.add(ConflictMember(conflict_group_id=group.id, fact_id=fact_id))
    db.commit()

    block = {
        "type": "paragraph",
        "text_template": f"Zakres wynosi {{{{FACT:f_{fact_id}}}}}.",
        "fact_refs": [f"f_{fact_id}"],
        "evidence_refs": [f"e_{evidence_id}"],
        "statement_refs": [],
    }
    violations = audit_document(db, _document_with_block(block), {"sec": _base_source_set(fact_id, evidence_id)})
    assert any(v["rule"] == "fact_in_open_conflict" for v in violations)


def test_evidence_not_approved_is_violation(scenario):
    db, subject_id, concept_id, evidence_id, statement_id, fact_id = scenario
    evidence = db.get(Evidence, evidence_id)
    evidence.evidence_status = "draft"
    db.commit()

    block = {
        "type": "paragraph",
        "text_template": f"Zakres wynosi {{{{FACT:f_{fact_id}}}}}.",
        "fact_refs": [f"f_{fact_id}"],
        "evidence_refs": [f"e_{evidence_id}"],
        "statement_refs": [],
    }
    violations = audit_document(db, _document_with_block(block), {"sec": _base_source_set(fact_id, evidence_id)})
    assert any(v["rule"] == "evidence_not_approved" for v in violations)


def test_evidence_missing_locator_is_violation(scenario):
    db, subject_id, concept_id, evidence_id, statement_id, fact_id = scenario
    evidence = db.get(Evidence, evidence_id)
    block = db.get(SourceBlock, evidence.source_block_id)
    block.page_id = None  # brak strony/slajdu/zakresu czasu -> lokalizator nierozwiazywalny (§9.5)
    db.commit()

    block_ir = {
        "type": "paragraph",
        "text_template": f"Zakres wynosi {{{{FACT:f_{fact_id}}}}}.",
        "fact_refs": [f"f_{fact_id}"],
        "evidence_refs": [f"e_{evidence_id}"],
        "statement_refs": [],
    }
    violations = audit_document(db, _document_with_block(block_ir), {"sec": _base_source_set(fact_id, evidence_id)})
    assert any(v["rule"] == "evidence_missing_locator" for v in violations)


def test_mixed_conditions_in_block_is_violation(scenario):
    db, subject_id, concept_id, evidence_id, statement_id, fact_id = scenario
    other_conditions = {
        "context_state": "complete",
        "context_signature": "growing_system=under_cover",
        "items": [{"dimension": "growing_system", "value": "under_cover", "raw_text": "pod oslonami", "mapping_status": "mapped"}],
    }
    original_statement = db.get(SourceStatement, statement_id)
    other_statement = SourceStatement(
        source_version_id=original_statement.source_version_id, statement_kind="descriptive_fact", assertion_mode="is",
        text="tekst2", evidence_id=evidence_id, conditions_json=other_conditions, status="approved",
    )
    db.add(other_statement)
    db.commit()
    other_fact = Fact(
        source_statement_id=other_statement.id, subject_id=subject_id, concept_id=concept_id,
        original_value_json={"type": "scalar", "value": 9, "unit": None}, conditions_json=other_conditions, status="approved",
    )
    db.add(other_fact)
    db.commit()

    try:
        block = {
            "type": "paragraph",
            "text_template": f"Wartosci to {{{{FACT:f_{fact_id}}}}} i {{{{FACT:f_{other_fact.id}}}}}.",
            "fact_refs": [f"f_{fact_id}", f"f_{other_fact.id}"],
            "evidence_refs": [f"e_{evidence_id}"],
            "statement_refs": [],
        }
        source_set = {"sec": _base_source_set(fact_id, evidence_id)}
        source_set["sec"]["topics"]["test_concept"]["fact_ids_offered"].append(f"f_{other_fact.id}")

        violations = audit_document(db, _document_with_block(block), source_set)
        assert any(v["rule"] == "mixed_conditions_in_block" for v in violations)
    finally:
        db.query(Fact).filter_by(id=other_fact.id).delete()
        db.query(SourceStatement).filter_by(id=other_statement.id).delete()
        db.commit()


def test_statement_not_approved_is_violation(scenario):
    db, subject_id, concept_id, evidence_id, statement_id, fact_id = scenario
    statement = db.get(SourceStatement, statement_id)
    statement.status = "pending_review"
    db.commit()

    block = {
        "type": "paragraph",
        "text_template": "Opis jakosciowy bez liczby.",
        "fact_refs": [],
        "evidence_refs": [f"e_{evidence_id}"],
        "statement_refs": [f"s_{statement_id}"],
    }
    source_set = {"sec": _base_source_set(fact_id, evidence_id, statement_id=statement_id)}
    violations = audit_document(db, _document_with_block(block), source_set)
    assert any(v["rule"] == "statement_not_approved" for v in violations)


def test_factual_block_without_evidence_is_violation(scenario):
    db, subject_id, concept_id, evidence_id, statement_id, fact_id = scenario
    block = {
        "type": "paragraph",
        "text_template": "Tresc bez zadnego dowodu.",
        "fact_refs": [],
        "evidence_refs": [],
        "statement_refs": [],
    }
    violations = audit_document(db, _document_with_block(block), {"sec": _base_source_set(fact_id, evidence_id)})
    assert any(v["rule"] == "factual_block_without_evidence" for v in violations)


def test_factual_block_with_only_statement_refs_is_not_a_violation(scenario):
    """Prompt (app/generation/llm.py) explicite mowi, ze evidence_refs LUB
    statement_refs wystarcza - regula tu do 2026-08-14 sprawdzala WYLACZNIE
    evidence_refs, falszywie oznaczajac prawie kazdy akapit sekcji
    statement-based jako "bez dowodu"."""
    db, subject_id, concept_id, evidence_id, statement_id, fact_id = scenario
    block = {
        "type": "paragraph",
        "text_template": "Tresc oparta na statemencie, nie fakcie.",
        "fact_refs": [],
        "evidence_refs": [],
        "statement_refs": [f"s_{statement_id}"],
    }
    source_set = {"sec": _base_source_set(fact_id, evidence_id, statement_id=statement_id)}
    violations = audit_document(db, _document_with_block(block), source_set)
    assert not any(v["rule"] == "factual_block_without_evidence" for v in violations)


def test_no_data_section_with_blocks_is_violation(scenario):
    db, subject_id, concept_id, evidence_id, statement_id, fact_id = scenario
    block = {
        "type": "paragraph",
        "text_template": "Nie powinno tu byc treasci.",
        "fact_refs": [],
        "evidence_refs": [f"e_{evidence_id}"],
        "statement_refs": [],
    }
    document_ir = _document_with_block(block, status="no_data")
    violations = audit_document(db, document_ir, {"sec": {}})
    assert any(v["rule"] == "no_data_section_has_blocks" for v in violations)


def test_no_data_section_without_blocks_has_no_violations(scenario):
    db, subject_id, concept_id, evidence_id, statement_id, fact_id = scenario
    document_ir = _document_with_block(None, status="no_data")
    assert audit_document(db, document_ir, {"sec": {}}) == []


def test_flag_unverified_blocks_fixes_fact_refs_without_flagging(scenario):
    """slot_fact_refs_mismatch (tresc juz w tekscie, fact_refs zapomniane) -
    naprawiane deterministycznie, blok NIE dostaje needs_review (patrz
    docs/plans - to nie jest niepewna tresc, tylko rozjazd ksiegowania)."""
    db, subject_id, concept_id, evidence_id, statement_id, fact_id = scenario
    block = {
        "type": "paragraph",
        "text_template": f"Zakres wynosi {{{{FACT:f_{fact_id}}}}}.",
        "fact_refs": [],
        "evidence_refs": [f"e_{evidence_id}"],
        "statement_refs": [],
    }
    document_ir = _document_with_block(block)
    source_set = {"sec": _base_source_set(fact_id, evidence_id)}

    document_ir, flagged = flag_unverified_blocks(db, document_ir, source_set)

    fixed_block = document_ir["sections"][0]["blocks"][0]
    assert fixed_block["fact_refs"] == [f"f_{fact_id}"]
    assert "needs_review" not in fixed_block
    assert flagged == []


def test_flag_unverified_blocks_flags_block_without_evidence_but_keeps_it(scenario):
    """factual_block_without_evidence nie da sie bezpiecznie naprawic - blok
    zostaje W dokumencie, oznaczony needs_review, zamiast byc usuniety albo
    blokowac caly dokument (decyzja produktowa 2026-08-14, patrz docs/plans)."""
    db, subject_id, concept_id, evidence_id, statement_id, fact_id = scenario
    block = {
        "type": "paragraph",
        "text_template": "Tresc bez zadnego dowodu.",
        "fact_refs": [],
        "evidence_refs": [],
        "statement_refs": [],
    }
    document_ir = _document_with_block(block)
    source_set = {"sec": _base_source_set(fact_id, evidence_id)}

    document_ir, flagged = flag_unverified_blocks(db, document_ir, source_set)

    kept_block = document_ir["sections"][0]["blocks"][0]
    assert kept_block is block  # nie usuniety, ten sam obiekt
    assert kept_block["needs_review"] is True
    assert "factual_block_without_evidence" in kept_block["review_issues"]
    assert len(flagged) == 1
    assert flagged[0]["section"] == "sec"


def test_flag_unverified_blocks_keeps_both_good_and_bad_block(scenario):
    db, subject_id, concept_id, evidence_id, statement_id, fact_id = scenario
    good_block = {
        "type": "paragraph",
        "text_template": f"Zakres wynosi {{{{FACT:f_{fact_id}}}}}.",
        "fact_refs": [f"f_{fact_id}"],
        "evidence_refs": [f"e_{evidence_id}"],
        "statement_refs": [],
    }
    bad_block = {
        "type": "paragraph",
        "text_template": "Tresc bez zadnego dowodu.",
        "fact_refs": [],
        "evidence_refs": [],
        "statement_refs": [],
    }
    document_ir = {"sections": [{"code": "sec", "status": "has_data", "blocks": [good_block, bad_block]}]}
    source_set = {"sec": _base_source_set(fact_id, evidence_id)}

    document_ir, flagged = flag_unverified_blocks(db, document_ir, source_set)

    blocks = document_ir["sections"][0]["blocks"]
    assert len(blocks) == 2  # oba zostaja - nic nie jest usuwane
    assert "needs_review" not in blocks[0]
    assert blocks[1]["needs_review"] is True
    assert len(flagged) == 1


def test_flag_unverified_blocks_records_which_fact_refs_are_unverified(scenario):
    """unverified_fact_refs identyfikuje KONKRETNE fact_refs, nie caly blok -
    render.py (patrz docs/plans) uzywa tego, zeby dodac adnotacje "wartosc
    niepotwierdzona" tylko przy tych referencjach, nie przy kazdej liczbie
    w bloku."""
    db, subject_id, concept_id, evidence_id, statement_id, fact_id = scenario
    other_fact_ref = f"f_{fact_id + 999999}"
    block = {
        "type": "paragraph",
        "text_template": f"Zakres wynosi {{{{FACT:{other_fact_ref}}}}}.",
        "fact_refs": [other_fact_ref],
        "evidence_refs": [f"e_{evidence_id}"],
        "statement_refs": [],
    }
    document_ir = _document_with_block(block)
    source_set = {"sec": _base_source_set(fact_id, evidence_id)}

    document_ir, flagged = flag_unverified_blocks(db, document_ir, source_set)

    kept_block = document_ir["sections"][0]["blocks"][0]
    assert kept_block["needs_review"] is True
    assert kept_block["unverified_fact_refs"] == [other_fact_ref]


def test_flag_unverified_blocks_leaves_no_data_section_untouched(scenario):
    db, subject_id, concept_id, evidence_id, statement_id, fact_id = scenario
    document_ir = _document_with_block(None, status="no_data")

    document_ir, flagged = flag_unverified_blocks(db, document_ir, {"sec": {}})

    assert document_ir["sections"][0]["status"] == "no_data"
    assert document_ir["sections"][0]["blocks"] == []
    assert flagged == []
