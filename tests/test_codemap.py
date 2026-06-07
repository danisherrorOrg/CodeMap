import os
import unittest
import tempfile
import shutil
import ast
import re
from pathlib import Path

# CodeMap modules
from analysis.ast_parser import parse_file, find_symbol, ParsedFile
from analysis.call_graph import trace_callers, trace_callees, CallEdge
from analysis.import_graph import ImportGraph
from analysis.url_scanner import scan_routes, RouteEntry
from config import load_config

# v2 modules
from analysis.ownership import get_git_ownership, format_ownership_summary
from analysis.signal_scanner import scan_signals
from analysis.blast_radius import compute_blast_radius, format_blast_radius_summary
from analysis.git_context import get_git_history, format_git_history_summary
from analysis.remote_repo import clone_remote_repo
from analysis.glossary import build_glossary
from analysis.checklist import generate_onboarding_checklist
from tools.explain_error import explain_error


class TestASTParser(unittest.TestCase):
    def setUp(self):
        self.test_dir = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.test_dir)

    def test_compound_nested_conditions(self):
        # Create a temp Python file with nested conditions
        file_path = Path(self.test_dir) / "nested_conds.py"
        code = """
def process_payment(amount):
    if pending:
        if amount > 10000:
            call_gateway()
        else:
            save_local()
"""
        file_path.write_text(code, encoding="utf-8")
        parsed = parse_file(file_path)

        self.assertFalse(parsed.parse_error)
        self.assertEqual(len(parsed.call_edges), 2)

        # Check call_gateway() condition
        gateway_call = next(e for e in parsed.call_edges if e.callee == "call_gateway")
        self.assertEqual(gateway_call.condition, "if pending AND amount > 10000")

        # Check save_local() condition
        local_call = next(e for e in parsed.call_edges if e.callee == "save_local")
        self.assertEqual(local_call.condition, "if pending AND else (not amount > 10000)")

    def test_try_except_handling(self):
        file_path = Path(self.test_dir) / "try_except.py"
        code = """
def run():
    try:
        perform_action()
    except ValueError as e:
        handle_value_error()
    except Exception:
        handle_generic_error()
"""
        file_path.write_text(code, encoding="utf-8")
        parsed = parse_file(file_path)

        self.assertFalse(parsed.parse_error)

        action_call = next(e for e in parsed.call_edges if e.callee == "perform_action")
        self.assertEqual(action_call.condition, "try")

        val_err_call = next(e for e in parsed.call_edges if e.callee == "handle_value_error")
        self.assertEqual(val_err_call.condition, "on ValueError")

        generic_err_call = next(e for e in parsed.call_edges if e.callee == "handle_generic_error")
        self.assertEqual(generic_err_call.condition, "on Exception")


class TestCallGraph(unittest.TestCase):
    def setUp(self):
        # Build dummy edges list
        self.edges = [
            CallEdge(caller="A", callee="B", file_path="A.py", line=10),
            CallEdge(caller="B", callee="C", file_path="B.py", line=20),
            CallEdge(caller="C", callee="D", file_path="C.py", line=30),
            CallEdge(caller="E", callee="B", file_path="E.py", line=40, condition="if x"),
        ]

    def test_trace_callees(self):
        # Tracing forward from A
        res = trace_callees(self.edges, "A", max_depth=15)
        # Should find A -> B -> C -> D
        node_names = [n.qualified_name for n in res.nodes]
        self.assertIn("A", node_names)
        self.assertIn("B", node_names)
        self.assertIn("C", node_names)
        self.assertIn("D", node_names)
        self.assertNotIn("E", node_names)

    def test_trace_callers(self):
        # Tracing backward from B
        res = trace_callers(self.edges, "B", max_depth=15)
        # B is called by A and E
        node_names = [n.qualified_name for n in res.nodes]
        self.assertIn("B", node_names)
        self.assertIn("A", node_names)
        self.assertIn("E", node_names)
        self.assertNotIn("D", node_names)


class TestImportGraph(unittest.TestCase):
    def setUp(self):
        self.test_dir = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.test_dir)

    def test_import_graph_and_cycles(self):
        # Create circular imports
        file_a = Path(self.test_dir) / "module_a.py"
        file_b = Path(self.test_dir) / "module_b.py"
        file_c = Path(self.test_dir) / "module_c.py"

        file_a.write_text("import module_b\n", encoding="utf-8")
        file_b.write_text("import module_c\n", encoding="utf-8")
        file_c.write_text("import module_a\n", encoding="utf-8")

        parsed_files = {
            str(file_a): parse_file(file_a),
            str(file_b): parse_file(file_b),
            str(file_c): parse_file(file_c),
        }

        graph = ImportGraph(self.test_dir, parsed_files)
        cycles = graph.find_cycles()

        # Should find cycle module_a -> module_b -> module_c -> module_a
        self.assertEqual(len(cycles), 1)
        self.assertIn("module_a.py", cycles[0])
        self.assertIn("module_b.py", cycles[0])
        self.assertIn("module_c.py", cycles[0])

        top_imported = graph.get_top_imported()
        self.assertEqual(len(top_imported), 3)


class TestURLScanner(unittest.TestCase):
    def setUp(self):
        self.test_dir = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.test_dir)

    def test_django_and_fastapi_scanning(self):
        django_file = Path(self.test_dir) / "urls.py"
        django_code = """
from django.urls import path
from views import create_payment
urlpatterns = [
    path('payments/create/', create_payment, name='pay-create'),
]
"""
        django_file.write_text(django_code, encoding="utf-8")

        fastapi_file = Path(self.test_dir) / "main.py"
        fastapi_code = """
from fastapi import FastAPI
app = FastAPI()
@app.post("/payments/webhook")
async def handle_webhook():
    pass
"""
        fastapi_file.write_text(fastapi_code, encoding="utf-8")

        routes = scan_routes(self.test_dir)
        self.assertEqual(len(routes), 2)

        django_route = next(r for r in routes if r.framework == "django")
        self.assertEqual(django_route.url_pattern, "payments/create/")
        self.assertEqual(django_route.view_name, "create_payment")

        fastapi_route = next(r for r in routes if r.framework == "fastapi")
        self.assertEqual(fastapi_route.url_pattern, "/payments/webhook")
        self.assertEqual(fastapi_route.view_name, "handle_webhook")


class TestConfig(unittest.TestCase):
    def setUp(self):
        self.test_dir = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.test_dir)

    def test_default_config_fallback(self):
        config = load_config(self.test_dir)
        self.assertEqual(config["max_depth"], 15)
        self.assertEqual(config["max_file_size_kb"], 200)
        self.assertIn("tests", config["ignore"])


class TestDjangoSignalsScanner(unittest.TestCase):
    def setUp(self):
        self.test_dir = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.test_dir)

    def test_signal_scanning(self):
        receiver_file = Path(self.test_dir) / "receiver.py"
        receiver_code = """
from django.dispatch import receiver
from signals import payment_completed

@receiver(payment_completed, sender=Payment)
def handle_payment_completed(sender, **kwargs):
    pass
"""
        receiver_file.write_text(receiver_code, encoding="utf-8")

        sender_file = Path(self.test_dir) / "sender.py"
        sender_code = """
from signals import payment_completed

def run():
    payment_completed.send(sender=Payment)
"""
        sender_file.write_text(sender_code, encoding="utf-8")

        parsed_files = {
            str(receiver_file): parse_file(receiver_file),
            str(sender_file): parse_file(sender_file),
        }

        signal_edges = scan_signals(parsed_files)
        self.assertEqual(len(signal_edges), 1)
        self.assertEqual(signal_edges[0].caller, "run")
        self.assertEqual(signal_edges[0].callee, "handle_payment_completed")
        self.assertIn("via Django signal: payment_completed", signal_edges[0].condition)


class TestCeleryAsyncAST(unittest.TestCase):
    def setUp(self):
        self.test_dir = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.test_dir)

    def test_celery_task_call(self):
        file_path = Path(self.test_dir) / "tasks.py"
        code = """
def trigger():
    process_payment.delay(100)
    process_refund.apply_async(args=[200])
"""
        file_path.write_text(code, encoding="utf-8")
        parsed = parse_file(file_path)

        self.assertFalse(parsed.parse_error)
        self.assertEqual(len(parsed.call_edges), 2)

        delay_call = next(e for e in parsed.call_edges if e.callee == "process_payment")
        self.assertEqual(delay_call.condition, "[ASYNC task]")

        async_call = next(e for e in parsed.call_edges if e.callee == "process_refund")
        self.assertEqual(async_call.condition, "[ASYNC task]")


class TestBlastRadius(unittest.TestCase):
    def test_blast_radius_detection(self):
        edges = [
            CallEdge(caller="A", callee="stripe.charge", file_path="A.py", line=10),
            CallEdge(caller="A", callee="Payment.save", file_path="A.py", line=20),
            CallEdge(caller="B", callee="A", file_path="B.py", line=30),
        ]
        blast_info = compute_blast_radius(edges, ["A"])
        self.assertIn("stripe.charge", blast_info["outbound_calls"])
        self.assertIn("B", blast_info["inbound_callers"])
        self.assertTrue(any("stripe" in api for api in blast_info["external_apis"]))
        self.assertTrue(any("DB call" in db for db in blast_info["db_interactions"]))


class TestGitHelpers(unittest.TestCase):
    def test_ownership_fallbacks(self):
        stats = get_git_ownership("non_existent_file.py")
        self.assertEqual(stats["primary_author"], "Unknown")
        self.assertFalse(stats["success"])

    def test_context_fallbacks(self):
        history = get_git_history("non_existent_file.py")
        self.assertEqual(history, "")


class TestRemoteRepo(unittest.TestCase):
    def test_clone_repo_directory_handling(self):
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaises(Exception):
                with clone_remote_repo("invalid_url", td) as path:
                    pass
            self.assertFalse((Path(td) / ".codemap_temp").exists())


class TestOnboardingGenerators(unittest.TestCase):
    def test_glossary_builder(self):
        from analysis.ast_parser import Symbol
        pf = ParsedFile(path="module.py")
        pf.symbols.append(Symbol(name="GatewayClient", kind="class", file_path="module.py", line=10, docstring="Wraps Stripe"))
        parsed = {"module.py": pf}
        glossary = build_glossary(parsed)
        self.assertIn("GatewayClient", glossary)
        self.assertIn("Wraps Stripe", glossary)

    def test_checklist_generator(self):
        files = [{"path": "payments/views.py", "name": "views.py", "is_test": False, "size_kb": 12.0}]
        checklist = generate_onboarding_checklist("payments", files, "Priya")
        self.assertIn("views.py", checklist)
        self.assertIn("Priya", checklist)


class TestExplainError(unittest.TestCase):
    def setUp(self):
        self.test_dir = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.test_dir)

    def test_explain_error_traceback_parsing(self):
        mock_file = Path(self.test_dir) / "services.py"
        mock_file.write_text("\n\n\ndef process_payment():\n    raise ValueError()\n", encoding="utf-8")

        stacktrace = f"""
Traceback (most recent call last):
  File "{mock_file}", line 5, in process_payment
    raise ValueError()
ValueError
"""
        res = explain_error(self.test_dir, stacktrace, use_llm=False)
        self.assertTrue(res["success"])
        self.assertIn("services.py", res["explanation"])
        self.assertIn("def process_payment():", res["explanation"])


if __name__ == "__main__":
    unittest.main()
