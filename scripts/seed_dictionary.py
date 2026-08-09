"""Slownik startowy Etapu B - jedyny znany cel to szablon "Wysiew i rozsada
pomidora" (architektura, sekcja 9.1) i przykłady z golden setu (sekcja 14).
Nie jest to spekulacja: kazdy wpis odpowiada konkretnej, juz nazwanej w
architekturze potrzebie.

Uruchamiac w kontenerze api: `python -m scripts.seed_dictionary`
"""

import sys

from app.db.base import SessionLocal
from app.db.models import ConditionDimension, ConditionValue, Concept, Subject, Workspace

WORKSPACE_NAME = "pomidor"

CONCEPTS = [
    dict(code="termin_siewu", label="Termin siewu", data_type="text", canonical_unit=None),
    dict(code="podloze", label="Podłoże", data_type="categorical", canonical_unit=None),
    dict(code="ph", label="Odczyn pH", data_type="numeric", canonical_unit=None),
    dict(
        code="temperatura_kielkowania",
        label="Temperatura kiełkowania",
        data_type="numeric",
        canonical_unit="degC",
    ),
]

# code, label, parent_code (None = brak rodzica)
CONDITION_DIMENSIONS = {
    "growing_system": [
        ("under_cover", "Pod osłonami", None),
        ("open_field", "W gruncie/na wolnym powietrzu", None),
        ("tunnel", "W tunelu", "under_cover"),
    ],
    "substrate": [
        ("soil", "Gleba", None),
        ("soilless", "Podłoże bezglebowe", None),
    ],
    "variety_earliness": [
        ("early", "Odmiana wczesna", None),
        ("mid", "Odmiana średnio późna", None),
        ("late", "Odmiana późna", None),
    ],
}


def _get_or_create_workspace(db) -> Workspace:
    ws = db.query(Workspace).filter_by(name=WORKSPACE_NAME).one_or_none()
    if ws is None:
        ws = Workspace(name=WORKSPACE_NAME)
        db.add(ws)
        db.commit()
    return ws


def seed_subjects(db, workspace_id: int) -> None:
    if db.query(Subject).filter_by(workspace_id=workspace_id, name="pomidor").one_or_none():
        print("subjects: 'pomidor' juz istnieje, pomijam")
        return
    db.add(Subject(workspace_id=workspace_id, name="pomidor", category="rosliny", status="approved"))
    db.commit()
    print("subjects: dodano 'pomidor'")


def seed_concepts(db, workspace_id: int) -> None:
    for entry in CONCEPTS:
        existing = db.query(Concept).filter_by(workspace_id=workspace_id, code=entry["code"]).one_or_none()
        if existing:
            print(f"concepts: '{entry['code']}' juz istnieje, pomijam")
            continue
        db.add(Concept(workspace_id=workspace_id, status="approved", **entry))
        db.commit()
        print(f"concepts: dodano '{entry['code']}'")


def seed_conditions(db, workspace_id: int) -> None:
    for dim_code, values in CONDITION_DIMENSIONS.items():
        dimension = (
            db.query(ConditionDimension).filter_by(workspace_id=workspace_id, code=dim_code).one_or_none()
        )
        if dimension is None:
            dimension = ConditionDimension(
                workspace_id=workspace_id, code=dim_code, label=dim_code, status="approved"
            )
            db.add(dimension)
            db.commit()
            print(f"condition_dimensions: dodano '{dim_code}'")
        else:
            print(f"condition_dimensions: '{dim_code}' juz istnieje, pomijam")

        code_to_id = {}
        for code, label, parent_code in values:
            existing_value = (
                db.query(ConditionValue).filter_by(dimension_id=dimension.id, code=code).one_or_none()
            )
            if existing_value:
                code_to_id[code] = existing_value.id
                print(f"condition_values: '{dim_code}.{code}' juz istnieje, pomijam")
                continue
            parent_id = code_to_id.get(parent_code) if parent_code else None
            value = ConditionValue(
                dimension_id=dimension.id,
                code=code,
                label=label,
                parent_value_id=parent_id,
                status="approved",
            )
            db.add(value)
            db.commit()
            code_to_id[code] = value.id
            print(f"condition_values: dodano '{dim_code}.{code}'" + (f" (rodzic: {parent_code})" if parent_code else ""))


def main() -> int:
    db = SessionLocal()
    try:
        workspace = _get_or_create_workspace(db)
        seed_subjects(db, workspace.id)
        seed_concepts(db, workspace.id)
        seed_conditions(db, workspace.id)
    finally:
        db.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
