#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Tests for Deep Research Service
===============================
"""

import ast
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.core.researcher import ResearchService, DeepResearchResult
from src.core.sub_query import SubQueryManager, SubQueryStatus
from src.reports.templates import get_template, TEMPLATES


class MockLLMClient:
    def __init__(self, mock_response="Das Dokument analysiert relevante Sicherheits- und Architekturkonzepte."):
        self.mock_response = mock_response
        self.calls = []

    def chat(self, prompt: str, system_prompt: str = "") -> str:
        self.calls.append((prompt, system_prompt))
        return self.mock_response


class TestDeepResearchService(unittest.TestCase):

    def test_deep_research_template_registration(self):
        """Prüft, ob das deep_research Template registriert ist."""
        self.assertIn("deep_research", TEMPLATES)
        template = get_template("deep_research")
        self.assertIsNotNone(template)
        self.assertEqual(template.id, "deep_research")
        self.assertEqual(len(template.sections), 5)
        section_ids = [s.id for s in template.sections]
        self.assertEqual(section_ids, ["plan", "definitions", "implications", "gaps", "summary"])

    def test_generate_plan_fallback(self):
        """Prüft die Generierung des Standard-Forschungsplans ohne LLM."""
        service = ResearchService()
        plan = service.generate_plan("Künstliche Intelligenz in der Medizin")
        self.assertEqual(len(plan), 5)
        self.assertEqual(plan[0]["aspect"], "Begriffe & Grundlagen")
        self.assertIn("Künstliche Intelligenz in der Medizin", plan[0]["question"])

    def test_generate_plan_with_mock_llm(self):
        """Prüft die Generierung des Forschungsplans mit LLM-Antwort."""
        custom_llm_response = (
            "1. Definitionen: Welche Begriffe werden definiert?\n"
            "2. Datenquellen: Welche Datensätze werden genannt?\n"
            "3. Methodik: Welche KI-Modelle kommen zum Einsatz?\n"
            "4. Ergebnisse: Welche Genauigkeit wird erzielt?\n"
            "5. Fazit: Welche Hauptaussage wird getroffen?"
        )
        llm = MockLLMClient(custom_llm_response)
        service = ResearchService(llm_client=llm)
        plan = service.generate_plan("KI-Modelle")
        self.assertEqual(len(plan), 5)
        self.assertEqual(plan[0]["aspect"], "Definitionen")
        self.assertEqual(plan[2]["aspect"], "Methodik")

    def test_deep_dive_execution(self):
        """Prüft die vollständige Durchführung der Deep-Dive-Recherche."""
        llm = MockLLMClient("Befund: Das Dokument liefert konkrete Evidenz.")
        subquery_mgr = SubQueryManager()
        service = ResearchService(llm_client=llm)

        progress_steps = []
        def progress_cb(stage, step, total):
            progress_steps.append((stage, step, total))

        result = service.deep_dive(
            doc_id="doc_123",
            doc_title="Sicherheitskonzept 2026.pdf",
            doc_text="Inhalt des Sicherheitskonzepts...",
            topic="Verschlüsselung und Zugriffssteuerung",
            subquery_manager=subquery_mgr,
            progress_callback=progress_cb
        )

        self.assertIsInstance(result, DeepResearchResult)
        self.assertEqual(result.topic, "Verschlüsselung und Zugriffssteuerung")
        self.assertEqual(result.document_id, "doc_123")
        self.assertEqual(result.document_title, "Sicherheitskonzept 2026.pdf")
        self.assertEqual(len(result.findings), 5)
        self.assertIn("Deep Research Bericht", result.markdown)
        self.assertIn("Sicherheitskonzept 2026.pdf", result.markdown)
        self.assertIn("3. Gesamtfazit & Synthese", result.markdown)

        # Prüfe eingetragene SubQueries
        queries = subquery_mgr.get_queries_for_document("doc_123")
        self.assertEqual(len(queries), 5)
        for q in queries:
            self.assertEqual(q.status, SubQueryStatus.COMPLETED)
            self.assertIn("Verschlüsselung und Zugriffssteuerung", q.query_text)

        # Prüfe Progress Callback
        self.assertEqual(len(progress_steps), 7)
        self.assertEqual(progress_steps[0][0], "Forschungsplan erstellen")
        self.assertEqual(progress_steps[-1][0], "Gesamtfazit synthetisieren")

    def test_plan_accepts_common_list_styles(self):
        llm = MockLLMClient(
            "Gerne, hier der Plan:\n"
            "1) **Begriffe**: Was bedeutet A?\n"
            "2. [Methodik]: [Wie wurde gemessen?]\n"
            "3. Ergebnis: Was kam heraus: B oder C?\n"
            "4. Grenzen: Was fehlt?\n5. Fazit: Was folgt?\n6. Extra: Zu viel?"
        )
        plan = ResearchService(llm_client=llm).generate_plan("Thema")
        self.assertEqual(
            [p["aspect"] for p in plan], ["Begriffe", "Methodik", "Ergebnis", "Grenzen", "Fazit"]
        )
        self.assertEqual(plan[1]["question"], "Wie wurde gemessen?")
        self.assertEqual(plan[2]["question"], "Was kam heraus: B oder C?")

    def test_rag_engine_is_asked_for_this_document_only(self):
        """Feste Signatur der RAGEngine, damit ein falscher Aufruf hier scheitert."""
        calls = []

        class FakeRag:
            def query(self, question, k=5, document_ids=None):
                calls.append(document_ids)
                return SimpleNamespace(answer="Aus dem Index.", source_documents=[{"content": "x"}])

        result = ResearchService(rag_engine=FakeRag()).deep_dive("doc_1", "T", "", "Thema")
        self.assertEqual(calls, [["doc_1"]] * 5)
        self.assertEqual({f["answer"] for f in result.findings}, {"Aus dem Index."})

    def test_rag_call_matches_the_real_engine(self):
        source = (ROOT / "src" / "rag" / "engine.py").read_text(encoding="utf-8")
        node = next(
            n for n in ast.walk(ast.parse(source))
            if isinstance(n, ast.FunctionDef) and n.name == "query"
        )
        self.assertEqual([a.arg for a in node.args.args], ["self", "question", "k", "document_ids"])

    def test_rag_without_hits_falls_back_to_the_document_text(self):
        class EmptyRag:
            def query(self, question, k=5, document_ids=None):
                return SimpleNamespace(answer="Keine relevanten Informationen", source_documents=[])

        llm = MockLLMClient("Aus dem Text.")
        result = ResearchService(llm, EmptyRag()).deep_dive("d", "T", "Volltext", "Thema")
        self.assertEqual({f["answer"] for f in result.findings}, {"Aus dem Text."})

    def test_without_llm_the_report_claims_no_findings(self):
        manager = SubQueryManager()
        result = ResearchService().deep_dive("d", "T", "Text", "Thema", subquery_manager=manager)
        self.assertIn("Kein Teilaspekt konnte untersucht werden", result.summary)
        self.assertNotIn("erfolgreich", result.markdown)
        self.assertTrue(all(f["error"] for f in result.findings))
        self.assertEqual(
            {q.status for q in manager.get_queries_for_document("d")}, {SubQueryStatus.ERROR}
        )

    def test_provider_errors_do_not_leak_into_report_or_log(self):
        class BrokenLLM:
            def chat(self, prompt, context=""):
                raise RuntimeError("http://nutzer:geheim@host/api")

        class BrokenRag:
            def query(self, question, k=5, document_ids=None):
                raise RuntimeError("http://nutzer:geheim@host/rag")

        with self.assertLogs("src.core.researcher", level="DEBUG") as logs:
            result = ResearchService(BrokenLLM(), BrokenRag()).deep_dive("d", "T", "Text", "Thema")
        self.assertNotIn("geheim", result.markdown + "".join(logs.output))
        self.assertIn("RuntimeError", result.markdown)

    def test_partial_results_name_the_coverage(self):
        class HalfLLM:
            calls = 0

            def chat(self, prompt, context=""):
                if not context:
                    return "Fazit."
                HalfLLM.calls += 1
                if HalfLLM.calls in (1, 2):  # Plan und erste Frage scheitern
                    raise TimeoutError
                return "Befund."

        result = ResearchService(HalfLLM()).deep_dive("d", "T", "Text", "Thema")
        self.assertTrue(result.summary.startswith("Untersucht: 4 von 5 Teilaspekten."))

    def test_long_documents_are_marked_as_partly_read(self):
        llm = MockLLMClient("Befund.")
        result = ResearchService(llm).deep_dive("d", "T", "x" * 20000, "Thema")
        self.assertIn("die ersten 16000 von 20000 Zeichen", result.findings[0]["answer"])

    def test_result_to_dict(self):
        """Prüft die Serialisierung von DeepResearchResult."""
        result = DeepResearchResult(
            topic="Test-Thema",
            document_id="doc_1",
            document_title="Test.txt",
            plan=[{"aspect": "A1", "question": "Q1"}],
            findings=[{"aspect": "A1", "question": "Q1", "answer": "Ans1"}],
            summary="Fazit",
            markdown="# Test"
        )
        d = result.to_dict()
        self.assertEqual(d["topic"], "Test-Thema")
        self.assertEqual(d["summary"], "Fazit")
        self.assertEqual(len(d["plan"]), 1)


if __name__ == "__main__":
    unittest.main()
