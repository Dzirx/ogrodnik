"""process_block/extract_facts_for_version z zamockowanym LLM (jak
test_qdrant_sync_idempotent.py w Etapie A) - bez sieci/kosztow w testach."""

from unittest.mock import MagicMock

import pytest

from app.db.base import SessionLocal
from app.db.models import (
    Concept,
    ConceptAlias,
    ConditionAlias,
    ConditionDimension,
    ConditionValue,
    DocumentSection,
    Evidence,
    Fact,
    FactEvidence,
    PipelineRun,
    ReviewTask,
    Source,
    SourceBlock,
    SourceStatement,
    SourceVersion,
    Subject,
    Workspace,
)
from app.extraction import pipeline as pipeline_module


@pytest.fixture
def scenario():
    db = SessionLocal()
    ws = Workspace(name="pytest-tmp-pipeline")
    db.add(ws)
    db.commit()
    subject = Subject(workspace_id=ws.id, name="pomidor", status="approved")
    db.add(subject)
    db.commit()
    concept = Concept(workspace_id=ws.id, code="ph", label="Odczyn pH", data_type="numeric", canonical_unit=None, status="approved")
    db.add(concept)
    db.commit()
    source = Source(workspace_id=ws.id, kind="pdf_book", title="T", source_role="poradnik", rights_status="confirmed")
    db.add(source)
    db.commit()
    version = SourceVersion(source_id=source.id, sha256="x", object_key="u")
    db.add(version)
    db.commit()
    section = DocumentSection(
        source_version_id=version.id, parent_section_id=None, title="Test", level=1,
        path_json=["Test"], sequence_no=0, structure_confidence=1.0, review_status="ok",
    )
    db.add(section)
    db.commit()
    block = SourceBlock(
        section_id=section.id, sequence_no=0, block_type="paragraph",
        text="Optymalne podłoże ma pH 6,0-6,5.", heading_path_json=["Test"],
    )
    db.add(block)
    db.commit()
    run = PipelineRun(run_type="extraction", input_version_id=version.id, model_name="test", prompt_version="test", status="running")
    db.add(run)
    db.commit()

    yield db, ws.id, subject, block, run

    fact_ids = [f.id for f in db.query(Fact).join(SourceStatement).filter(SourceStatement.source_version_id == version.id).all()]
    statement_ids = [st.id for st in db.query(SourceStatement).filter_by(source_version_id=version.id).all()]
    evidence_ids = [st.evidence_id for st in db.query(SourceStatement).filter(SourceStatement.id.in_(statement_ids)).all() if st.evidence_id]
    db.query(ReviewTask).filter(ReviewTask.target_type == "source_statement", ReviewTask.target_id.in_(statement_ids)).delete(synchronize_session=False)
    db.query(FactEvidence).filter(FactEvidence.fact_id.in_(fact_ids)).delete(synchronize_session=False)
    db.query(Fact).filter(Fact.id.in_(fact_ids)).delete(synchronize_session=False)
    db.query(SourceStatement).filter(SourceStatement.id.in_(statement_ids)).delete(synchronize_session=False)
    db.query(Evidence).filter(Evidence.id.in_(evidence_ids)).delete(synchronize_session=False)
    db.query(PipelineRun).filter_by(id=run.id).delete()
    db.query(SourceBlock).filter_by(id=block.id).delete()
    db.query(DocumentSection).filter_by(id=section.id).delete()
    db.query(SourceVersion).filter_by(id=version.id).delete()
    db.query(Source).filter_by(id=source.id).delete()

    # "new:" propozycje z testu moga dostac ConceptAlias + ReviewTask(concept)
    # - musza zniknac PRZED Concept (FK ConceptAlias.concept_id).
    concept_ids = [c.id for c in db.query(Concept).filter_by(workspace_id=ws.id).all()]
    db.query(ReviewTask).filter(ReviewTask.target_type == "concept", ReviewTask.target_id.in_(concept_ids)).delete(synchronize_session=False)
    db.query(ConceptAlias).filter(ConceptAlias.concept_id.in_(concept_ids)).delete(synchronize_session=False)
    db.query(Concept).filter_by(workspace_id=ws.id).delete()

    # resolve_conditions (wolane wewnatrz _persist_statement) moze przy
    # nieznanej fraz warunku dopisac ConditionDimension/ConditionValue +
    # ReviewTask(condition_review) powiazane z workspace - bez tego czyszczenia
    # kolejny test tworzacy ten sam workspace name dostalby UniqueViolation.
    dim_ids = [d.id for d in db.query(ConditionDimension).filter_by(workspace_id=ws.id).all()]
    value_ids = [v.id for v in db.query(ConditionValue).filter(ConditionValue.dimension_id.in_(dim_ids)).all()]
    db.query(ReviewTask).filter(ReviewTask.target_type == "condition_value", ReviewTask.target_id.in_(value_ids)).delete(synchronize_session=False)
    db.query(ConditionAlias).filter(ConditionAlias.dimension_id.in_(dim_ids)).delete(synchronize_session=False)
    db.query(ConditionValue).filter(ConditionValue.id.in_(value_ids)).delete(synchronize_session=False)
    db.query(ConditionDimension).filter(ConditionDimension.id.in_(dim_ids)).delete(synchronize_session=False)

    db.query(Subject).filter_by(id=subject.id).delete()
    db.query(Workspace).filter_by(id=ws.id).delete()
    db.commit()
    db.close()


def test_process_block_persists_statement_and_fact_from_valid_llm_response(scenario, monkeypatch):
    db, workspace_id, subject, block, run = scenario
    fake_response = {
        "statements": [
            {
                "statement_kind": "descriptive_fact",
                "subject_text": "pomidor",
                "concept_code": "ph",
                "number_candidate_index": 0,
                "value_text": None,
                "conditions_raw": [],
                "assertion_mode": "is",
                "evidence_quote": "Optymalne podłoże ma pH 6,0-6,5.",
            }
        ]
    }
    monkeypatch.setattr(pipeline_module, "extract_statements", MagicMock(return_value=fake_response))

    pipeline_module.process_block(db, block, run, known_concepts=[], known_dimensions=[], default_subject=subject, workspace_id=workspace_id)

    statement = db.query(SourceStatement).filter_by(evidence_id=db.query(Evidence).filter_by(source_block_id=block.id).first().id).one()
    assert statement.status == "candidate"
    assert statement.statement_kind == "descriptive_fact"

    fact = db.query(Fact).filter_by(source_statement_id=statement.id).one()
    assert fact.status == "candidate"
    assert fact.original_value_json == {"type": "range", "min": 6.0, "max": 6.5, "unit": "pH"}


def test_process_block_with_bad_quote_and_no_number_creates_pending_review_and_task(scenario, monkeypatch):
    """Fakt BEZ liczby (value_text) nie ma deterministycznego zastepnika dla
    kontroli cytatu - dla niego cytat zostaje jedyna linia obrony, bez zmian
    (patrz docs/plans). Kontrastuje z testem nizej, gdzie fakt Z LICZBA
    przechodzi mimo niezgodnego cytatu."""
    db, workspace_id, subject, block, run = scenario
    fake_response = {
        "statements": [
            {
                "statement_kind": "descriptive_fact",
                "subject_text": "pomidor",
                "concept_code": "ph",
                "number_candidate_index": None,
                "value_text": "wartosc opisowa",
                "conditions_raw": [],
                "assertion_mode": "is",
                "evidence_quote": "cos czego w tym bloku nie ma",
            }
        ]
    }
    monkeypatch.setattr(pipeline_module, "extract_statements", MagicMock(return_value=fake_response))

    pipeline_module.process_block(db, block, run, known_concepts=[], known_dimensions=[], default_subject=subject, workspace_id=workspace_id)

    statement = db.query(SourceStatement).filter_by(source_version_id=block.section.source_version_id).one()
    assert statement.status == "pending_review"
    assert statement.review_reason is not None

    task = db.query(ReviewTask).filter_by(task_type="extraction_review", target_id=statement.id).one()
    assert task.status == "open"


def test_process_block_with_bad_quote_but_valid_number_is_approved(scenario, monkeypatch):
    """Fakt Z LICZBA nie jest juz blokowany przez niezgodny cytat (artefakt
    PDF/parafraza AI) - number_candidate_index=0 realnie istnieje w bloku
    (pH 6,0-6,5) i concept "ph" nie ma canonical_unit, wiec nic nie blokuje.
    Patrz docs/plans - to jest kluczowa zmiana zachowania tej sesji."""
    db, workspace_id, subject, block, run = scenario
    fake_response = {
        "statements": [
            {
                "statement_kind": "descriptive_fact",
                "subject_text": "pomidor",
                "concept_code": "ph",
                "number_candidate_index": 0,
                "value_text": None,
                "conditions_raw": [],
                "assertion_mode": "is",
                "evidence_quote": "cos czego w tym bloku nie ma",
            }
        ]
    }
    monkeypatch.setattr(pipeline_module, "extract_statements", MagicMock(return_value=fake_response))

    pipeline_module.process_block(db, block, run, known_concepts=[], known_dimensions=[], default_subject=subject, workspace_id=workspace_id)

    statement = db.query(SourceStatement).filter_by(source_version_id=block.section.source_version_id).one()
    assert statement.status == "candidate"
    assert statement.review_reason is None
    assert db.query(ReviewTask).filter_by(target_type="source_statement", target_id=statement.id).count() == 0

    fact = db.query(Fact).filter_by(source_statement_id=statement.id).one()
    assert fact.status == "candidate"


def test_process_block_proposes_new_concept_as_candidate(scenario, monkeypatch):
    db, workspace_id, subject, block, run = scenario
    fake_response = {
        "statements": [
            {
                "statement_kind": "descriptive_fact",
                "subject_text": "pomidor",
                "concept_code": "new:cos_nowego",
                "number_candidate_index": None,
                "value_text": "opisowa wartosc",
                "conditions_raw": [],
                "assertion_mode": "is",
                "evidence_quote": "Optymalne podłoże ma pH 6,0-6,5.",
            }
        ]
    }
    monkeypatch.setattr(pipeline_module, "extract_statements", MagicMock(return_value=fake_response))

    pipeline_module.process_block(db, block, run, known_concepts=[], known_dimensions=[], default_subject=subject, workspace_id=workspace_id)

    new_concept = db.query(Concept).filter_by(workspace_id=workspace_id, code="cos_nowego").one()
    assert new_concept.status == "candidate"  # nie automatycznie globalny wpis slownikowy (§6.2)

    task = db.query(ReviewTask).filter_by(task_type="concept_review", target_type="concept", target_id=new_concept.id).one()
    assert task.status == "open"


def test_process_block_second_occurrence_of_new_concept_does_not_duplicate_task(scenario, monkeypatch):
    """Ta sama etykieta "new:" w dwoch wywolaniach ekstrakcji na tym samym
    bloku musi trafic w ten sam Concept (istniejacy juz kod) i NIE stworzyc
    drugiego ReviewTask - mirror test_unknown_phrase_creates_one_candidate_and_one_review_task
    dla warunkow."""
    db, workspace_id, subject, block, run = scenario
    fake_response = {
        "statements": [
            {
                "statement_kind": "descriptive_fact",
                "subject_text": "pomidor",
                "concept_code": "new:cos_nowego",
                "number_candidate_index": None,
                "value_text": "opisowa wartosc",
                "conditions_raw": [],
                "assertion_mode": "is",
                "evidence_quote": "Optymalne podłoże ma pH 6,0-6,5.",
            }
        ]
    }
    monkeypatch.setattr(pipeline_module, "extract_statements", MagicMock(return_value=fake_response))

    pipeline_module.process_block(db, block, run, known_concepts=[], known_dimensions=[], default_subject=subject, workspace_id=workspace_id)
    pipeline_module.process_block(db, block, run, known_concepts=[], known_dimensions=[], default_subject=subject, workspace_id=workspace_id)

    concepts = db.query(Concept).filter_by(workspace_id=workspace_id, code="cos_nowego").all()
    assert len(concepts) == 1
    tasks = db.query(ReviewTask).filter_by(task_type="concept_review", target_type="concept", target_id=concepts[0].id).all()
    assert len(tasks) == 1


def test_process_block_maps_to_concept_via_confirmed_alias(scenario, monkeypatch):
    """Alias juz potwierdzony przez redaktora (ConceptAlias) mapuje nowa
    etykiete na istniejacy koncept bez tworzenia nowego wiersza/ReviewTask -
    mirror test_known_alias_maps_immediately dla warunkow."""
    db, workspace_id, subject, block, run = scenario
    existing = Concept(workspace_id=workspace_id, code="masa_owocow", label="Masa owocow", data_type="numeric", status="approved")
    db.add(existing)
    db.commit()
    db.add(ConceptAlias(concept_id=existing.id, alias_text="waga owocow", scope="workspace", confirmed_by="redaktor", status="approved"))
    db.commit()

    fake_response = {
        "statements": [
            {
                "statement_kind": "descriptive_fact",
                "subject_text": "pomidor",
                "concept_code": "new:waga owocow",
                "number_candidate_index": None,
                "value_text": "150g",
                "conditions_raw": [],
                "assertion_mode": "is",
                "evidence_quote": "Optymalne podłoże ma pH 6,0-6,5.",
            }
        ]
    }
    monkeypatch.setattr(pipeline_module, "extract_statements", MagicMock(return_value=fake_response))

    before_count = db.query(Concept).filter_by(workspace_id=workspace_id).count()  # "ph" (seed) + "masa_owocow"
    pipeline_module.process_block(db, block, run, known_concepts=[], known_dimensions=[], default_subject=subject, workspace_id=workspace_id)

    assert db.query(Concept).filter_by(workspace_id=workspace_id).count() == before_count  # zero nowych wierszy - trafilo w alias
    fact = db.query(Fact).filter_by(concept_id=existing.id).one()
    assert fact.original_value_text == "150g"
    # zero nowego ReviewTask - nie ma nowego Concept, do ktorego mogl by sie odnosic
    assert db.query(ReviewTask).filter_by(task_type="concept_review", target_type="concept", target_id=existing.id).count() == 0


def test_irrelevant_statement_creates_no_fact(scenario, monkeypatch):
    db, workspace_id, subject, block, run = scenario
    fake_response = {
        "statements": [
            {
                "statement_kind": "irrelevant_or_administrative",
                "subject_text": "pomidor",
                "concept_code": "ph",
                "number_candidate_index": 0,
                "value_text": None,
                "conditions_raw": [],
                "assertion_mode": "is",
                "evidence_quote": "Optymalne podłoże ma pH 6,0-6,5.",
            }
        ]
    }
    monkeypatch.setattr(pipeline_module, "extract_statements", MagicMock(return_value=fake_response))

    pipeline_module.process_block(db, block, run, known_concepts=[], known_dimensions=[], default_subject=subject, workspace_id=workspace_id)

    statement = db.query(SourceStatement).filter_by(source_version_id=block.section.source_version_id).one()
    assert db.query(Fact).filter_by(source_statement_id=statement.id).count() == 0


def test_qualitative_statement_with_bad_quote_is_approved_without_review(scenario, monkeypatch):
    """Zdanie bez liczby, ktorego cytat NIE zgadza sie z blokiem (symulacja
    parafrazy/artefaktu AI), przechodzi od razu do approved - decyzja
    produktowa: bledna liczba to inny rodzaj ryzyka niz nieco inaczej
    sformulowane zdanie opisowe. Patrz docs/plans."""
    db, workspace_id, subject, block, run = scenario
    fake_response = {
        "statements": [
            {
                "statement_kind": "descriptive_fact",
                "subject_text": "pomidor",
                "concept_code": None,
                "number_candidate_index": None,
                "value_text": None,
                "conditions_raw": [],
                "assertion_mode": "is",
                "evidence_quote": "cos czego w tym bloku nie ma",
            }
        ]
    }
    monkeypatch.setattr(pipeline_module, "extract_statements", MagicMock(return_value=fake_response))

    pipeline_module.process_block(db, block, run, known_concepts=[], known_dimensions=[], default_subject=subject, workspace_id=workspace_id)

    statement = db.query(SourceStatement).filter_by(source_version_id=block.section.source_version_id).one()
    assert statement.status == "approved"
    evidence = db.get(Evidence, statement.evidence_id)
    assert evidence.evidence_status == "approved"
    assert db.query(ReviewTask).filter_by(target_type="source_statement", target_id=statement.id).count() == 0


def test_qualitative_statement_with_unresolved_condition_stays_candidate(scenario, monkeypatch):
    """Zdanie bez liczby, ale z warunkiem, ktory nie da sie zmapowac na
    slownik (context_state="unknown" po resolve_conditions), NIE jest
    auto-zatwierdzane - czeka na condition_review, tak jak Facts. Test na
    poprawke znalezioną podczas niezaleznej weryfikacji planu."""
    db, workspace_id, subject, block, run = scenario
    fake_response = {
        "statements": [
            {
                "statement_kind": "descriptive_fact",
                "subject_text": "pomidor",
                "concept_code": None,
                "number_candidate_index": None,
                "value_text": None,
                "conditions_raw": [
                    {"dimension_hint": "growing_system", "value_text": "pod zupelnie nowa nieznana fraza warunku"}
                ],
                "assertion_mode": "is",
                "evidence_quote": "Optymalne podłoże ma pH 6,0-6,5.",
            }
        ]
    }
    monkeypatch.setattr(pipeline_module, "extract_statements", MagicMock(return_value=fake_response))

    pipeline_module.process_block(db, block, run, known_concepts=[], known_dimensions=[], default_subject=subject, workspace_id=workspace_id)

    statement = db.query(SourceStatement).filter_by(source_version_id=block.section.source_version_id).one()
    assert statement.conditions_json["context_state"] == "unknown"
    assert statement.status == "candidate"


@pytest.mark.parametrize(
    "text",
    [
        "6.7.  Ogławianie . .  .  .  .  .  .  .  .  .  .  .  .  .  .  .  .  64",
        "8.2.  Soda  .  .  .  .  .  .  .  .  .  .  .  .  .  .  .  .  .  .  .  . 84",
        "Spis treści . . . . . . . 3",
    ],
)
def test_looks_like_table_of_contents_entry_true(text):
    assert pipeline_module._looks_like_table_of_contents_entry(text) is True


@pytest.mark.parametrize(
    "text",
    [
        "Pomidory najlepiej rosną w glebie o odczynie lekko kwaśnym (pH 5,5-6,5).",
        "Rozstawa 40-60 cm dla odmian wczesnych.",
        "W temperaturze 30ºC cykl życiowy skośnika trwa około 29 dni",
    ],
)
def test_looks_like_table_of_contents_entry_false(text):
    assert pipeline_module._looks_like_table_of_contents_entry(text) is False


def test_process_block_skips_table_of_contents_entry_without_calling_llm(scenario, monkeypatch):
    db, workspace_id, subject, block, run = scenario
    block.text = "6.7.  Ogławianie . .  .  .  .  .  .  .  .  .  .  .  .  .  .  .  .  64"
    db.commit()
    mock_extract = MagicMock()
    monkeypatch.setattr(pipeline_module, "extract_statements", mock_extract)

    pipeline_module.process_block(db, block, run, known_concepts=[], known_dimensions=[], default_subject=subject, workspace_id=workspace_id)

    mock_extract.assert_not_called()
    assert db.query(SourceStatement).filter_by(source_version_id=block.section.source_version_id).count() == 0
