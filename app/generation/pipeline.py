"""Etap C orkiestracja (architektura §8 Etap 8, §15 Etap C):
retrieval -> LLM per sekcja -> audyt deterministyczny -> render+PDF albo
blokada. `PipelineRun(run_type="generation")` daje diagnostyke w RQ - bez
tego nie da sie odroznic "nigdy sie nie zaczelo" od "padlo w polowie"
(wzorzec z app/extraction/pipeline.py, Etap B)."""

from datetime import datetime

from app.db.base import SessionLocal
from app.db.models import DocumentVersion, PipelineRun, Subject
from app.generation import llm
from app.generation.audit import flag_unverified_blocks
from app.generation.ir import DocumentIRSection
from app.generation.llm import LLMResponseTruncatedError
from app.generation.pdf import render_pdf_bytes, store_document_pdf
from app.generation.render import render_document
from app.generation.retrieval import retrieve_section
from app.generation.template import get_template

CODE_VERSION = "c8"


def generate_document_version(
    template_code: str = "wysiew_rozsada_pomidora", custom_template: dict | None = None
) -> int:
    """`custom_template` (patrz docs/plans, app/generation/template.py::build_custom_template)
    ma pierwszenstwo nad `template_code` - redaktor sam wpisuje temat materialu,
    zamiast wybierac jedyny zahardkodowany szablon."""
    db = SessionLocal()
    run = None
    try:
        template = custom_template if custom_template is not None else get_template(template_code)
        subject = db.query(Subject).filter_by(name=template["subject_name"]).one_or_none()
        if subject is None:
            raise ValueError(f"subject '{template['subject_name']}' nie istnieje")

        run = PipelineRun(
            run_type="generation",
            model_name=llm.MODEL_NAME,
            prompt_version=llm.PROMPT_VERSION,
            code_version=CODE_VERSION,
            status="running",
        )
        db.add(run)
        db.commit()

        document_sections = []
        source_set: dict[str, dict] = {}
        # Kazda sekcja jest dzis generowana OSOBNYM wywolaniem LLM, bez
        # wspoldzielonej pamieci (patrz docs/plans - stad brak plynnych
        # przejsc miedzy sekcjami, zgloszone przez uzytkownika 2026-08-14).
        # previous_section_text niesie SUROWY tekst poprzedniej sekcji
        # (ze slotami {{FACT:...}}, przed podstawieniem wartosci w render.py)
        # WYLACZNIE jako kontekst stylistyczny dla nastepnego wywolania -
        # model ma z niego pisac naturalna kontynuacje, nie cytowac go ani
        # traktowac jako zrodlo faktow (patrz SYSTEM_PROMPT).
        previous_section_text: str | None = None

        for section in template["sections"]:
            retrieval = retrieve_section(db, section, subject)
            source_set[section["code"]] = retrieval.source_set

            status = retrieval.status
            if retrieval.status == "has_data":
                try:
                    result = llm.generate_section(
                        section["code"],
                        retrieval.llm_context,
                        previous_section_text,
                        section.get("label", section["code"]),
                    )
                    blocks = result.get("blocks", [])
                except LLMResponseTruncatedError:
                    # Odpowiedz LLM urwana (patrz docs/plans, app/generation/llm.py)
                    # - traktujemy TYLKO te sekcje jako no_data, zamiast wywalac
                    # caly dokument (reszta sekcji nadal moze sie udac).
                    blocks = []
                    status = "no_data"
            else:
                blocks = []

            if not blocks:
                # Model moze swiadomie zwrocic pusta liste (patrz SYSTEM_PROMPT,
                # docs/plans 2026-08-14) - gdy wyszukiwanie semantyczne znalazlo
                # tylko niepasujace wyniki (np. redaktor prosi o rosline, o
                # ktorej zrodla nic nie mowia) - traktujemy to tak samo jak
                # retrieval, ktory od razu nie znalazl niczego.
                status = "no_data"

            if blocks:
                previous_section_text = " ".join(b.get("text_template", "") for b in blocks)

            # Walidacja formatu odpowiedzi LLM (§9.3) natychmiast po jej
            # otrzymaniu - pydantic.ValidationError tutaj daje czytelny
            # blad + PipelineRun.status="error" (ponizej), zamiast cichego
            # KeyError gdzies w audit.py/render.py na malformowanym dict.
            # OpenAI strict json_schema (app/generation/llm.py) juz wymusza
            # ten sam kształt na poziomie API - to jest dodatkowa warstwa,
            # nie jedyna linia obrony.
            validated_section = DocumentIRSection(code=section["code"], status=status, blocks=blocks)
            document_sections.append(validated_section.model_dump())

        document_ir = {"sections": document_sections}
        # Decyzja produktowa 2026-08-14 (patrz docs/plans): akapit z
        # naruszeniem, ktorego nie da sie bezpiecznie naprawic, zostaje W
        # dokumencie oznaczony "needs_review" (jak reszta kolejek w tym
        # systemie), zamiast blokowac caly dokument (audit_document nadal
        # istnieje, uzywane przez wlasne testy i przyszly Etap D, ale juz nie
        # tutaj) - generowanie konczy sie wiec zawsze statusem "draft".
        document_ir, flagged_blocks = flag_unverified_blocks(db, document_ir, source_set)
        if flagged_blocks:
            document_ir["flagged_blocks"] = flagged_blocks

        labels = {s["code"]: s.get("label", s["code"]) for s in template["sections"]}

        html, manifest = render_document(db, document_ir, labels, template["title"])
        document_version = DocumentVersion(
            source_set_json=source_set,
            document_ir_json=document_ir,
            source_manifest_json=manifest,
            prompt_version=llm.PROMPT_VERSION,
            model_name=llm.MODEL_NAME,
            status="draft",
        )
        db.add(document_version)
        db.flush()

        pdf_bytes = render_pdf_bytes(html)
        document_version.generated_pdf_object_key = store_document_pdf(document_version.id, pdf_bytes)

        run.status = "done"
        run.finished_at = datetime.utcnow()
        db.commit()
        return document_version.id
    except Exception:
        db.rollback()
        if run is not None:
            db.refresh(run)
            run.status = "error"
            run.finished_at = datetime.utcnow()
            db.commit()
        raise
    finally:
        db.close()
