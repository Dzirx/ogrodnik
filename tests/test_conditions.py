import pytest

from app.db.base import SessionLocal
from app.db.models import (
    ConditionAlias,
    ConditionDimension,
    ConditionValue,
    Fact,
    ReviewTask,
    Source,
    SourceStatement,
    SourceVersion,
    Workspace,
)
from app.extraction.conditions import _candidate_code, resolve_conditions


def _delete_review_tasks_for_dimension(db, dimension_id: int) -> None:
    """Usuwa TYLKO review_task zwiazane z ConditionValue tego wymiaru - nie
    wolno robic globalnego delete po task_type, bo w tej samej bazie moga
    byc prawdziwe condition_review z rzeczywistych ekstrakcji."""
    value_ids = [v.id for v in db.query(ConditionValue).filter_by(dimension_id=dimension_id).all()]
    if value_ids:
        db.query(ReviewTask).filter(
            ReviewTask.target_type == "condition_value", ReviewTask.target_id.in_(value_ids)
        ).delete(synchronize_session=False)


@pytest.fixture
def workspace_with_dimension():
    db = SessionLocal()
    workspace = Workspace(name="pytest-tmp-conditions")
    db.add(workspace)
    db.commit()

    dimension = ConditionDimension(workspace_id=workspace.id, code="growing_system", label="System uprawy", status="approved")
    db.add(dimension)
    db.commit()
    under_cover = ConditionValue(dimension_id=dimension.id, code="under_cover", label="Pod oslonami", status="approved")
    db.add(under_cover)
    db.commit()

    yield db, workspace.id, dimension.id, under_cover.id

    # Flush pending zmiany (np. statement.conditions_json ustawione przez
    # resolve_conditions) PRZED bulk-delete - inaczej sesja probuje pozniej
    # wykonac UPDATE na wierszu juz usunietym przez query().delete().
    db.commit()

    _delete_review_tasks_for_dimension(db, dimension.id)

    sources = db.query(Source).filter_by(workspace_id=workspace.id).all()
    version_ids = [v.id for s in sources for v in db.query(SourceVersion).filter_by(source_id=s.id).all()]
    statement_ids = [
        st.id for vid in version_ids for st in db.query(SourceStatement).filter_by(source_version_id=vid).all()
    ]
    db.query(Fact).filter(Fact.source_statement_id.in_(statement_ids)).delete(synchronize_session=False)
    db.query(SourceStatement).filter(SourceStatement.id.in_(statement_ids)).delete(synchronize_session=False)
    db.query(SourceVersion).filter(SourceVersion.id.in_(version_ids)).delete(synchronize_session=False)
    db.query(Source).filter_by(workspace_id=workspace.id).delete()
    # BYLO: db.query(Decision).delete() - globalne, bez filtra, wymazywalo
    # CALA tabele decisions (w tym prawdziwe decyzje redaktora i wpisy z
    # migracji auto_approve_*) przy KAZDYM uruchomieniu tego testu, mimo ze
    # zaden test w tym pliku nigdy nie woła decide() i nigdy nie tworzy
    # wlasnego wiersza Decision - usuniete, nic tu do wyczyszczenia.
    db.query(ConditionAlias).filter_by(dimension_id=dimension.id).delete()
    db.query(ConditionValue).filter_by(dimension_id=dimension.id).delete()
    db.query(ConditionDimension).filter_by(id=dimension.id).delete()
    db.query(Workspace).filter_by(id=workspace.id).delete()
    db.commit()
    db.close()


def _make_statement(db, workspace_id, conditions_json):
    source = Source(workspace_id=workspace_id, kind="pdf_book", title="T", source_role="poradnik", rights_status="confirmed")
    db.add(source)
    db.commit()
    version = SourceVersion(source_id=source.id, sha256="x", object_key="unused")
    db.add(version)
    db.commit()
    statement = SourceStatement(
        source_version_id=version.id,
        statement_kind="descriptive_fact",
        assertion_mode="is",
        text="test",
        conditions_json=conditions_json,
        status="candidate",
    )
    db.add(statement)
    db.commit()
    return statement


def test_known_alias_maps_immediately(workspace_with_dimension):
    db, workspace_id, dimension_id, value_id = workspace_with_dimension
    db.add(ConditionAlias(dimension_id=dimension_id, value_id=value_id, alias_text="pod osłonami", scope="workspace", status="approved"))
    db.commit()

    statement = _make_statement(
        db, workspace_id,
        {"context_state": "unknown", "items": [{"dimension": "growing_system", "value": None, "raw_text": "pod osłonami", "mapping_status": "unmapped"}]},
    )
    resolve_conditions(db, workspace_id, statement)

    assert statement.conditions_json["context_state"] == "complete"
    assert statement.conditions_json["items"][0]["mapping_status"] == "mapped"
    assert statement.conditions_json["items"][0]["value"] == "under_cover"
    assert statement.conditions_json["context_signature"] == "growing_system=under_cover"


def test_unknown_phrase_under_approved_dimension_is_approved_and_mapped_without_review(workspace_with_dimension):
    """Decyzja produktowa (2026-08-13): kontrola redaktora zostaje wylacznie
    dla liczb - nowa wartosc warunku pod JUZ ZATWIERDZONYM wymiarem jest od
    razu approved i mapped, bez condition_review. Mirror analogicznej zmiany
    dla pojec (_resolve_concept). Kontrastuje z test_new_prefix_creates_candidate_dimension
    nizej, gdzie wymiar sam jest jeszcze candidate."""
    db, workspace_id, dimension_id, value_id = workspace_with_dimension
    statement_a = _make_statement(
        db, workspace_id,
        {"context_state": "unknown", "items": [{"dimension": "growing_system", "value": None, "raw_text": "w szklarni typu venlo", "mapping_status": "unmapped"}]},
    )
    statement_b = _make_statement(
        db, workspace_id,
        {"context_state": "unknown", "items": [{"dimension": "growing_system", "value": None, "raw_text": "w szklarni typu venlo", "mapping_status": "unmapped"}]},
    )

    resolve_conditions(db, workspace_id, statement_a)
    resolve_conditions(db, workspace_id, statement_b)

    assert statement_a.conditions_json["context_state"] == "complete"
    assert statement_a.conditions_json["items"][0]["mapping_status"] == "mapped"

    candidates = db.query(ConditionValue).filter_by(dimension_id=dimension_id, status="approved").all()
    new_candidates = [c for c in candidates if c.id != value_id]  # bez seedowego "under_cover" z fixture
    assert len(new_candidates) == 1  # ta sama fraza w dwoch statementach -> jeden wiersz, nie dwa

    tasks = (
        db.query(ReviewTask)
        .filter(ReviewTask.target_type == "condition_value", ReviewTask.target_id == new_candidates[0].id)
        .all()
    )
    assert len(tasks) == 0  # bez recznej weryfikacji - kategoryzacja oddana AI


def test_very_long_raw_text_does_not_break_code_length_limit(workspace_with_dimension):
    db, workspace_id, dimension_id, value_id = workspace_with_dimension
    long_phrase = "w podłożach organicznych typu: torf, słoma, węgiel brunatny, kora, włókno drzewne, trociny, łuska kokosowa i włókno kokosowe" * 2

    statement = _make_statement(
        db, workspace_id,
        {"context_state": "unknown", "items": [{"dimension": "growing_system", "value": None, "raw_text": long_phrase, "mapping_status": "unmapped"}]},
    )
    resolve_conditions(db, workspace_id, statement)  # nie powinno rzucic StringDataRightTruncation

    assert len(_candidate_code(long_phrase.lower())) <= 64


def test_unknown_dimension_without_new_prefix_is_ignored_not_created(workspace_with_dimension):
    """Fraza wskazujaca na nieznany wymiar, ale BEZ explicit prefiksu "new:",
    nie tworzy nowego ConditionDimension - to byla przyczyna dziesiatkow
    zduplikowanych/smieciowych wymiarow w slowniku (patrz docs/plans). Pozycja
    zostaje nierozwiazana, statement zostaje przy context_state=unknown."""
    db, workspace_id, dimension_id, value_id = workspace_with_dimension
    statement = _make_statement(
        db, workspace_id,
        {"context_state": "unknown", "items": [{"dimension": "unknown_dimension_xyz", "value": None, "raw_text": "cos nowego", "mapping_status": "unmapped"}]},
    )
    resolve_conditions(db, workspace_id, statement)

    assert db.query(ConditionDimension).filter_by(workspace_id=workspace_id, code="unknown_dimension_xyz").one_or_none() is None
    assert statement.conditions_json["context_state"] == "unknown"
    assert statement.conditions_json["items"][0]["mapping_status"] == "unmapped"


def test_new_prefix_creates_candidate_dimension(workspace_with_dimension):
    """Explicit "new:" (analogicznie do concept_code) to JEDYNA droga do
    utworzenia nowego ConditionDimension - dalej dziala normalna sciezka
    candidate value + review_task, tak jak dla znanego wymiaru."""
    db, workspace_id, dimension_id, value_id = workspace_with_dimension
    statement = _make_statement(
        db, workspace_id,
        {"context_state": "unknown", "items": [{"dimension": "new:choroba_grzybowa", "value": None, "raw_text": "podczas wilgotnej pogody", "mapping_status": "unmapped"}]},
    )
    resolve_conditions(db, workspace_id, statement)

    new_dim = db.query(ConditionDimension).filter_by(workspace_id=workspace_id, code="choroba_grzybowa").one()
    assert new_dim.status == "candidate"
    # item["dimension"] jest oczyszczony z prefiksu "new:" - inaczej ten
    # prefiks trwale zanieczyszczalby context_signature (patrz docs/plans).
    assert statement.conditions_json["items"][0]["dimension"] == "choroba_grzybowa"
    # Wymiar sam jest jeszcze candidate - mimo ze wartosc pod nim dostaje
    # status="approved" (patrz nizej), NIE jest uznawana za mapped, dopóki
    # ktos nie zatwierdzi samego wymiaru (patrz docs/plans - to swiadome
    # ograniczenie zakresu decyzji "kontrola tylko dla liczb", zeby nie
    # zacementowac po cichu potencjalnie zduplikowanego/smieciowego wymiaru).
    assert statement.conditions_json["context_state"] == "unknown"

    candidate = db.query(ConditionValue).filter_by(dimension_id=new_dim.id).one()
    assert candidate.status == "approved"
    assert db.query(ReviewTask).filter_by(target_type="condition_value", target_id=candidate.id).count() == 0

    _delete_review_tasks_for_dimension(db, new_dim.id)
    db.query(ConditionValue).filter_by(dimension_id=new_dim.id).delete()
    db.query(ConditionDimension).filter_by(id=new_dim.id).delete()
    db.commit()
