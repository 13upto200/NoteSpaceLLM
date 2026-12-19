#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Deep Research Service - Multi-step structured research on documents
=====================================================================

Implements structured deep-dive research workflows for specific documents
and topics:
1. Generate research plan (structured sub-questions)
2. Run targeted sub-queries per aspect/question via RAG engine or LLM
3. Summarize findings into a structured report result and Markdown document.
"""

import logging
import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional, Tuple

from .sub_query import SubQueryManager, SubQuery, SubQueryType

logger = logging.getLogger(__name__)

MAX_PLAN_ITEMS = 5
# So viel Dokumenttext geht höchstens in eine direkte LLM-Anfrage (ohne RAG).
MAX_CONTEXT_CHARS = 16000

_PLAN_LINE = re.compile(r"^\s*\d+[.)]\s*(?P<aspect>[^:]+):(?P<question>.+)$")
_PLAN_DECORATION = " *_[]\t"


@dataclass
class DeepResearchResult:
    """Result of a deep research process."""
    topic: str
    document_id: str
    document_title: str
    plan: List[Dict[str, str]]
    findings: List[Dict[str, str]]
    summary: str
    markdown: str
    created_at: str = field(default_factory=lambda: datetime.now().isoformat())

    def to_dict(self) -> Dict[str, Any]:
        return {
            "topic": self.topic,
            "document_id": self.document_id,
            "document_title": self.document_title,
            "plan": self.plan,
            "findings": self.findings,
            "summary": self.summary,
            "markdown": self.markdown,
            "created_at": self.created_at
        }


class ResearchService:
    """
    Service for executing structured multi-step Deep Research on documents.

    Workflow:
    1. Plan: Breakdown topic into targeted research questions.
    2. Deep Dive: Execute sub-queries per question (via RAG or LLM).
    3. Synthesize: Aggregate findings into a structured report and Markdown summary.
    """

    def __init__(self, llm_client: Optional[Any] = None, rag_engine: Optional[Any] = None):
        """
        Initialize the research service.

        Args:
            llm_client: Optional LLMClient instance for text generation
            rag_engine: Optional RAGEngine instance for document queries
        """
        self.llm = llm_client
        self.rag_engine = rag_engine

    def generate_plan(self, topic: str, doc_text: str = "") -> List[Dict[str, str]]:
        """
        Generate a structured research plan with specific questions/aspects for the topic.

        Args:
            topic: The research topic or question
            doc_text: Optional text of the document to tailor questions

        Returns:
            List of dicts with keys 'aspect', 'question'
        """
        default_aspects = [
            {
                "aspect": "Begriffe & Grundlagen",
                "question": f"Welche zentralen Begriffe, Definitionen und Voraussetzungen werden bezüglich '{topic}' im Dokument genannt?"
            },
            {
                "aspect": "Kernbefunde & Argumentation",
                "question": f"Was sind die wichtigsten Hauptaussagen, Befunde und Argumente des Dokuments zu '{topic}'?"
            },
            {
                "aspect": "Implikationen & Konsequenzen",
                "question": f"Welche praktischen, theoretischen oder strukturellen Implikationen ergeben sich bezüglich '{topic}'?"
            },
            {
                "aspect": "Lücken & Unschärfen",
                "question": f"Welche offenen Fragen, Einschränkungen oder unvollständigen Informationen bezüglich '{topic}' hinterlässt das Dokument?"
            },
            {
                "aspect": "Synthese & Einordnung",
                "question": f"Wie lassen sich die Gesamterkenntnisse zu '{topic}' zusammenfassen und einordnen?"
            }
        ]

        if not self.llm or not topic:
            return default_aspects

        try:
            prompt = (
                f"Erstelle für eine vertiefte Analyse des Dokuments zum Thema '{topic}' genau 5 gezielte, "
                f"strukturierte Forschungsfragen. Gib das Ergebnis im Format:\n"
                f"1. [Aspekt]: [Frage]\n"
                f"2. [Aspekt]: [Frage]..."
            )
            response = self.llm.chat(prompt, doc_text[:4000] if doc_text else "")
            parsed = []
            for line in response.splitlines():
                match = _PLAN_LINE.match(line)
                if not match:
                    continue
                title = match["aspect"].strip(_PLAN_DECORATION)
                question = match["question"].strip(_PLAN_DECORATION)
                if title and question:
                    parsed.append({"aspect": title, "question": question})
            if len(parsed) >= 3:
                return parsed[:MAX_PLAN_ITEMS]
        except Exception as exc:  # noqa: BLE001 - keine Anbieter-Fehlertexte ins Log
            logger.warning(
                "Forschungsplan per LLM fehlgeschlagen (%s), verwende Standardplan.",
                type(exc).__name__,
            )

        return default_aspects

    def _ask_rag(self, doc_id: str, question: str) -> str:
        """Answer from the indexed chunks of this document; empty if nothing was found."""
        if not self.rag_engine:
            return ""
        try:
            result = self.rag_engine.query(question, document_ids=[doc_id])
        except Exception as exc:  # noqa: BLE001 - keine Anbieter-Fehlertexte ins Log
            logger.warning("RAG-Abfrage für Deep Research fehlgeschlagen (%s).", type(exc).__name__)
            return ""
        # Ohne Quellen liefert die Engine nur einen Hinweistext, keinen Befund.
        return result.answer if result.source_documents else ""

    def _answer_question(self, doc_id: str, doc_text: str, question: str) -> Tuple[str, str]:
        """Return (answer, error); exactly one of them is filled."""
        answer = self._ask_rag(doc_id, question)
        if answer:
            return answer, ""
        if not self.llm:
            return "", "Nicht untersucht: kein LLM-Client verbunden."
        if not doc_text:
            return "", "Nicht untersucht: kein Dokumenttext vorhanden."

        prompt = (
            f"Analysiere das folgende Dokument gezielt bezüglich dieser Frage:\n"
            f"Frage: {question}\n\n"
            f"Antworte präzise, strukturiert und stütze dich auf den Dokumententext."
        )
        try:
            answer = self.llm.chat(prompt, doc_text[:MAX_CONTEXT_CHARS])
        except Exception as exc:  # noqa: BLE001 - Anbieterfehler können Adressen oder Schlüssel enthalten
            logger.error("Deep-Research-Anfrage fehlgeschlagen (%s).", type(exc).__name__)
            return "", f"Nicht untersucht: LLM-Anfrage fehlgeschlagen ({type(exc).__name__})."
        if not answer or not answer.strip():
            return "", "Nicht untersucht: leere Antwort des LLM."
        if len(doc_text) > MAX_CONTEXT_CHARS:
            answer += (
                f"\n\n*Hinweis: Ausgewertet wurden die ersten {MAX_CONTEXT_CHARS} "
                f"von {len(doc_text)} Zeichen des Dokuments.*"
            )
        return answer, ""

    def _summarize(self, topic: str, doc_title: str, findings: List[Dict[str, str]]) -> str:
        """Summarize only the aspects that were really examined."""
        answered = [f for f in findings if not f["error"]]
        if not answered:
            return "Kein Teilaspekt konnte untersucht werden. Dieser Bericht enthält keine Befunde."

        coverage = f"Untersucht: {len(answered)} von {len(findings)} Teilaspekten."
        if not self.llm:
            return f"{coverage} Ein Gesamtfazit fehlt, weil kein LLM-Client verbunden ist."

        prompt = (
            f"Fasse die folgenden {len(answered)} Befunde einer Deep-Research-Analyse zum Thema '{topic}' "
            f"aus dem Dokument '{doc_title}' in einem prägnanten Gesamtfazit zusammen:\n\n"
        )
        for finding in answered:
            prompt += f"### {finding['aspect']}\n{finding['answer']}\n\n"
        try:
            summary = self.llm.chat(prompt, "")
        except Exception as exc:  # noqa: BLE001 - keine Anbieter-Fehlertexte in den Bericht
            logger.error("Deep-Research-Fazit fehlgeschlagen (%s).", type(exc).__name__)
            return f"{coverage} Das Gesamtfazit konnte nicht erstellt werden ({type(exc).__name__})."
        if not summary or not summary.strip():
            return f"{coverage} Das Gesamtfazit fehlt: leere Antwort des LLM."
        return summary if len(answered) == len(findings) else f"{coverage}\n\n{summary}"

    def deep_dive(
        self,
        doc_id: str,
        doc_title: str,
        doc_text: str,
        topic: str,
        subquery_manager: Optional[SubQueryManager] = None,
        progress_callback: Optional[Callable[[str, int, int], None]] = None
    ) -> DeepResearchResult:
        """
        Execute deep-dive research for a specific document and topic.

        Args:
            doc_id: Document ID
            doc_title: Display title of document
            doc_text: Extracted document text
            topic: Research focus/topic
            subquery_manager: Optional manager to record created subqueries
            progress_callback: Optional callback(stage_name, step, total_steps)

        Returns:
            DeepResearchResult object containing findings and markdown output
        """
        total_steps = MAX_PLAN_ITEMS + 2
        if progress_callback:
            progress_callback("Forschungsplan erstellen", 1, total_steps)

        plan = self.generate_plan(topic, doc_text)
        total_steps = len(plan) + 2
        findings: List[Dict[str, str]] = []

        for idx, item in enumerate(plan, 1):
            if progress_callback:
                progress_callback(f"Analysiere: {item['aspect']}", idx + 1, total_steps)

            aspect = item["aspect"]
            question = item["question"]
            answer, error = self._answer_question(doc_id, doc_text, question)

            findings.append({
                "aspect": aspect,
                "question": question,
                "answer": answer or error,
                "error": error,
            })

            if subquery_manager:
                try:
                    sq = SubQuery.create(doc_id, SubQueryType.ANALYZE, f"[{topic}] {question}")
                    subquery_manager.add_query(sq)
                    if error:
                        subquery_manager.set_error(sq.id, error)
                    else:
                        subquery_manager.set_result(sq.id, answer)
                except Exception as exc:  # noqa: BLE001 - der Bericht entsteht auch ohne Eintrag
                    logger.warning("Teilfrage nicht eingetragen (%s).", type(exc).__name__)

        if progress_callback:
            progress_callback("Gesamtfazit synthetisieren", total_steps, total_steps)

        summary = self._summarize(topic, doc_title, findings)
        markdown = self.format_as_markdown(topic, doc_title, plan, findings, summary)

        return DeepResearchResult(
            topic=topic,
            document_id=doc_id,
            document_title=doc_title,
            plan=plan,
            findings=findings,
            summary=summary,
            markdown=markdown
        )

    @staticmethod
    def format_as_markdown(
        topic: str,
        doc_title: str,
        plan: List[Dict[str, str]],
        findings: List[Dict[str, str]],
        summary: str
    ) -> str:
        """Format research results into a structured Markdown document."""
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
        lines = [
            f"# Deep Research Bericht: {topic}",
            f"**Dokument:** {doc_title} | **Datum:** {now_str}",
            "",
            "---",
            "",
            "## 1. Forschungsplan",
            ""
        ]

        for idx, p in enumerate(plan, 1):
            lines.append(f"{idx}. **{p['aspect']}**: {p['question']}")

        lines.extend([
            "",
            "## 2. Detailergebnisse",
            ""
        ])

        for f in findings:
            lines.extend([
                f"### {f['aspect']}",
                f"**Fragestellung:** {f['question']}",
                "",
                f"{f['answer']}",
                ""
            ])

        lines.extend([
            "## 3. Gesamtfazit & Synthese",
            "",
            f"{summary}",
            ""
        ])

        return "\n".join(lines)
