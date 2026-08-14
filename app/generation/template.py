"""Szablon materialu (architektura §9.1). Jeden, hardcoded szablon w MVP -
jedyny znany cel to "Wysiew i rozsada pomidora", zgodnie z dyscyplina
slownika startowego z Etapu B (docs/plans/etap-b-facts-and-review-queue.md).

`build_custom_template` (2026-08-13) dopisuje drugi sposob na wygenerowanie
sekcji: z wolnego opisu tematu wpisanego przez redaktora (patrz docs/plans),
zamiast wylacznie z powyzszego zahardkodowanego `TEMPLATE`. Nie zastepuje
`TEMPLATE`/`get_template` - `generate_document_version`
(app/generation/pipeline.py) przyjmuje wynik ktorejkolwiek z tych dwoch
funkcji w tym samym ksztalcie.
"""

from app.db.models import Concept

TEMPLATE_CODE = "wysiew_rozsada_pomidora"

TEMPLATE = {
    "code": TEMPLATE_CODE,
    "title": "Wysiew i rozsada pomidora",
    "subject_name": "pomidor",
    "sections": [
        {"code": "sowing_dates", "label": "Terminy siewu", "required_topics": ["termin_siewu"]},
        {"code": "substrate", "label": "Podłoże i odczyn pH", "required_topics": ["podloze", "ph"]},
        {
            "code": "temperature",
            "label": "Temperatura kiełkowania",
            "required_topics": ["temperatura_kielkowania"],
        },
        {"code": "containers", "label": "Pojemniki i skrzynki na rozsadę", "required_topics": []},
    ],
}


def get_template(template_code: str) -> dict:
    if template_code != TEMPLATE_CODE:
        raise ValueError(f"nieznany szablon: {template_code}")
    return TEMPLATE


def _label_matches_description(label: str, description: str) -> bool:
    """Proste dopasowanie tekstowe tolerujace polska odmiane (np. "temperatura"
    w etykiecie vs "temperaturze" w opisie redaktora) - dokladny substring
    calej frazy zawodzi na koncowkach, wiec porownujemy rdzenie
    (prefiks bez ostatnich ~3 znakow) kazdego znaczacego slowa etykiety z
    jakimkolwiek slowem opisu. Bez zewnetrznego stemmera - wystarczajace dla
    krotkich etykiet pojec z tego slownika."""
    label_words = [w for w in label.lower().split() if len(w) > 2]
    if not label_words:
        return False
    description_words = description.lower().split()
    for word in label_words:
        stem = word[: max(3, len(word) - 3)]
        if not any(dw.startswith(stem) for dw in description_words):
            return False
    return True


def build_custom_template(db, workspace_id: int, title: str, topic_description: str) -> dict:
    """Buduje szablon z wolnego opisu tematu (redaktor sam wpisuje, o czym ma
    byc material - patrz docs/plans). Dla kazdego juz zatwierdzonego pojecia
    (Concept.status='approved'), ktorego etykieta pojawia sie w opisie -
    osobna sekcja z required_topics=[ten jeden kod] (silniejszy retrieval
    oparty na faktach liczbowych, app/generation/retrieval.py::_retrieve_topics_section
    - jeden temat per sekcja, zeby nie degradowac wyniku, patrz docs/plans).
    Zawsze dodatkowo jedna sekcja ogolna (required_topics=[]) oparta na
    wyszukiwaniu semantycznym po calym opisie
    (retrieval.py::_retrieve_statements_section) - lapie tresc, ktora nie
    mapuje sie na zadne konkretne, znane pojecie. Nie wymysla nowych pojec -
    dopasowanie tylko do juz zatwierdzonego slownika."""
    description = topic_description.strip()
    concepts = db.query(Concept).filter_by(workspace_id=workspace_id, status="approved").all()

    sections = []
    for concept in concepts:
        if concept.label and _label_matches_description(concept.label, description):
            sections.append(
                {"code": f"topic_{concept.code}", "label": concept.label, "required_topics": [concept.code]}
            )

    general_label = title.strip() or description[:80]
    sections.append({"code": "general", "label": general_label, "required_topics": []})

    return {
        "code": "custom",
        "title": title.strip() or description[:80],
        "subject_name": "pomidor",
        "sections": sections,
    }
