"""Szablon materialu (architektura §9.1). Jeden, hardcoded szablon w MVP -
jedyny znany cel to "Wysiew i rozsada pomidora", zgodnie z dyscyplina
slownika startowego z Etapu B (docs/plans/etap-b-facts-and-review-queue.md).
"""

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
