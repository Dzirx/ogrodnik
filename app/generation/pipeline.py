"""Etap C orkiestracja (architektura §8 Etap 8, §15 Etap C):
retrieval -> LLM per sekcja -> audyt deterministyczny -> render+PDF albo
blokada. `PipelineRun(run_type="generation")` daje diagnostyke w RQ - bez
tego nie da sie odroznic "nigdy sie nie zaczelo" od "padlo w polowie"
(wzorzec z app/extraction/pipeline.py, Etap B)."""

from datetime import datetime

from app.db.base import SessionLocal
from app.db.models import DocumentVersion, PipelineRun, Subject
from app.generation import llm
from app.generation.audit import audit_document
from app.generation.ir import DocumentIRSection
from app.generation.pdf import render_pdf_bytes, store_document_pdf
from app.generation.render import render_document
from app.generation.retrieval import retrieve_section
from app.generation.template import get_template

CODE_VERSION = "c8"


def generate_document_version(template_code: str = "wysiew_rozsada_pomidora") -> int:
    db = SessionLocal()
    run = None
    try:
        template = get_template(template_code)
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

        for section in template["sections"]:
            retrieval = retrieve_section(db, section, subject)
            source_set[section["code"]] = retrieval.source_set

            if retrieval.status == "has_data":
                result = llm.generate_section(section["code"], retrieval.llm_context)
                blocks = result.get("blocks", [])
            else:
                blocks = []

            # Walidacja formatu odpowiedzi LLM (§9.3) natychmiast po jej
            # otrzymaniu - pydantic.ValidationError tutaj daje czytelny
            # blad + PipelineRun.status="error" (ponizej), zamiast cichego
            # KeyError gdzies w audit.py/render.py na malformowanym dict.
            # OpenAI strict json_schema (app/generation/llm.py) juz wymusza
            # ten sam kształt na poziomie API - to jest dodatkowa warstwa,
            # nie jedyna linia obrony.
            validated_section = DocumentIRSection(code=section["code"], status=retrieval.status, blocks=blocks)
            document_sections.append(validated_section.model_dump())

        document_ir = {"sections": document_sections}
        violations = audit_document(db, document_ir, source_set)

        labels = {s["code"]: s.get("label", s["code"]) for s in template["sections"]}

        if not violations:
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
        else:
            document_version = DocumentVersion(
                source_set_json=source_set,
                document_ir_json={"violations": violations},
                source_manifest_json=None,
                prompt_version=llm.PROMPT_VERSION,
                model_name=llm.MODEL_NAME,
                status="blocked",
            )
            db.add(document_version)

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
