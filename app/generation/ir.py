"""DocumentIR (architektura §9.3): model nie zwraca finalnego HTML-a, tylko
strukture ze slotami. Liczba trafia do tekstu wylacznie podczas renderowania
(app/generation/render.py) - kazda goła liczba w text_template poza slotem
jest bledem wykrywanym przez audit.py, nie przez ten model pydantic (walidacja
skladniowa tutaj, walidacja semantyczna/groundingu w audit.py).

Referencje (`fact_refs`/`evidence_refs`/`statement_refs`) sa stringami z
prefiksem ("f_123"/"e_456"/"s_789"), zgodnie z przykladem w architekturze -
prefiks pozwala jednoznacznie zmapowac referencje z powrotem na tabele bez
dodatkowego pola "kind".

Uzywane w app/generation/pipeline.py natychmiast po otrzymaniu odpowiedzi z
llm.py - `pydantic.ValidationError` tutaj daje czytelny blad (przechwytywany
przez pipeline.py jako PipelineRun.status="error") zamiast KeyError gdzies
pozniej w audit.py/render.py na malformowanym dict. `llm.py` juz wymusza ten
sam kształt przez strict json_schema OpenAI - to jest dodatkowa warstwa
(np. na wypadek rozjazdu miedzy dynamicznie budowanym schematem OpenAI a
tym modelem), nie jedyna linia obrony.
"""

from typing import Literal

from pydantic import BaseModel, Field


class DocumentIRBlock(BaseModel):
    type: Literal["paragraph"] = "paragraph"
    text_template: str
    fact_refs: list[str] = Field(default_factory=list)
    evidence_refs: list[str] = Field(default_factory=list)
    statement_refs: list[str] = Field(default_factory=list)


class DocumentIRSection(BaseModel):
    code: str
    status: Literal["has_data", "no_data"]
    blocks: list[DocumentIRBlock] = Field(default_factory=list)


class DocumentIR(BaseModel):
    sections: list[DocumentIRSection]
