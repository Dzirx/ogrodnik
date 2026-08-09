"""Rejestruje i ingestuje wszystkie 7 materialow z materialy/ (Etap A).

Uruchamiac w kontenerze api: `python -m scripts.seed_sources`
"""

import sys
from pathlib import Path

from app.cli import register_and_ingest

MATERIALY = Path(__file__).resolve().parent.parent / "materialy"

SOURCES = [
    dict(
        path=MATERIALY / "Wiedza" / "Program_ochrony_pomidora_gruntowego.pdf",
        kind="pdf_book",
        source_role="program_ochrony",
        title="Program ochrony pomidora gruntowego",
        publisher="PODR",
    ),
    dict(
        path=MATERIALY / "Wiedza" / "Program_ochrony_pomidor_szklarniowy.pdf",
        kind="pdf_book",
        source_role="program_ochrony",
        title="Program ochrony pomidora szklarniowego",
        publisher="PODR",
    ),
    dict(
        path=MATERIALY / "Wiedza" / "pomidory-uprawa-amatorska-w-ogrodzie.pdf",
        kind="pdf_book",
        source_role="poradnik",
        title="Pomidory - uprawa amatorska w ogrodzie",
    ),
    dict(
        path=next((MATERIALY / "Wiedza").glob("Sułek*.pdf")),
        kind="pdf_book",
        source_role="poradnik",
        title="Sułek - Pomidory",
    ),
    dict(
        path=next((MATERIALY / "Wiedza").glob("PODR*.pdf")),
        kind="pdf_book",
        source_role="doradcze",
        title="Innowacyjna amatorska uprawa pomidorow pod oslonami",
        publisher="PODR",
    ),
    dict(
        path=MATERIALY / "Prezentacja" / "2025 09 08 Pomidor.pdf",
        kind="pdf_presentation",
        source_role="poradnik",
        title="Prezentacja - Pomidor",
    ),
    dict(
        path=next((MATERIALY / "Nagranie wykładu").glob("**/*.srt")),
        kind="transcript",
        source_role="praktyka_prowadzacego",
        title="Anielskie Ogrody - Pomidor (wykład)",
    ),
]


def main() -> int:
    failures = []
    for entry in SOURCES:
        entry = dict(entry)
        path = entry.pop("path")
        print(f"\n=== Ingest: {path.name} ===")
        if not path.exists():
            print(f"BLAD: plik nie istnieje: {path}", file=sys.stderr)
            failures.append(path.name)
            continue
        ok = register_and_ingest(str(path), **entry)
        if not ok:
            failures.append(path.name)

    print("\n--- Podsumowanie ---")
    print(f"OK: {len(SOURCES) - len(failures)}/{len(SOURCES)}")
    if failures:
        print(f"Niepowodzenia: {failures}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
