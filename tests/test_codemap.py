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

# new feature modules
from analysis.dead_code import find_dead_code, format_dead_code_summary
from analysis.test_coverage import build_test_coverage_map, format_test_coverage_summary
from analysis.data_flow import trace_data_flow, format_data_flow_summary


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

    def test_blast_radius_no_false_positives(self):
        """Bare 'post' / 'get' substrings should NOT trigger external API detection."""
        edges = [
            # These should NOT be flagged as external APIs
            CallEdge(caller="A", callee="self.post_message", file_path="A.py", line=10),
            CallEdge(caller="A", callee="get_user_by_id", file_path="A.py", line=11),
            CallEdge(caller="A", callee="post_process", file_path="A.py", line=12),
            # This SHOULD be flagged
            CallEdge(caller="A", callee="requests.post", file_path="A.py", line=13),
        ]
        blast_info = compute_blast_radius(edges, ["A"])
        api_text = " ".join(blast_info["external_apis"])
        self.assertNotIn("self.post_message", api_text)
        self.assertNotIn("get_user_by_id", api_text)
        self.assertNotIn("post_process", api_text)
        self.assertTrue(any("requests.post" in api for api in blast_info["external_apis"]))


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
    def setUp(self):
        self.test_dir = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.test_dir)

    def test_glossary_builder_relative_paths(self):
        """Glossary should show repo-relative paths, not just bare filenames."""
        from analysis.ast_parser import Symbol
        sub = Path(self.test_dir) / "payments"
        sub.mkdir()
        fake_path = str(sub / "services.py")

        pf = ParsedFile(path=fake_path)
        pf.symbols.append(Symbol(
            name="GatewayClient", kind="class",
            file_path=fake_path, line=10, docstring="Wraps Stripe",
        ))
        parsed = {fake_path: pf}

        # With repo_root — should show payments/services.py
        glossary = build_glossary(parsed, repo_root=self.test_dir)
        self.assertIn("GatewayClient", glossary)
        self.assertIn("Wraps Stripe", glossary)
        self.assertIn("payments/services.py", glossary)

        # Without repo_root — should fall back to bare filename
        glossary_bare = build_glossary(parsed)
        self.assertIn("services.py", glossary_bare)

    def test_checklist_generator_django(self):
        """Checklist should detect manage.py and suggest runserver."""
        (Path(self.test_dir) / "manage.py").write_text("# django", encoding="utf-8")
        files = [{"path": "payments/views.py", "name": "views.py", "is_test": False, "size_kb": 12.0}]
        checklist = generate_onboarding_checklist(
            "payments", files, "Priya", repo_path=self.test_dir
        )
        self.assertIn("views.py", checklist)
        self.assertIn("Priya", checklist)
        self.assertIn("manage.py runserver", checklist)

    def test_checklist_generator_fastapi(self):
        """Checklist should detect uvicorn in main.py."""
        (Path(self.test_dir) / "main.py").write_text(
            "import uvicorn\napp = FastAPI()", encoding="utf-8"
        )
        files = [{"path": "api/routes.py", "name": "routes.py", "is_test": False, "size_kb": 5.0}]
        checklist = generate_onboarding_checklist(
            "api", files, repo_path=self.test_dir
        )
        self.assertIn("uvicorn main:app --reload", checklist)

    def test_checklist_generator_server_py(self):
        """Checklist should fall through to server.py when nothing else matches."""
        (Path(self.test_dir) / "server.py").write_text("# mcp", encoding="utf-8")
        files = [{"path": "tools/discover.py", "name": "discover.py", "is_test": False, "size_kb": 3.0}]
        checklist = generate_onboarding_checklist(
            "tools", files, repo_path=self.test_dir
        )
        self.assertIn("python3.11 server.py", checklist)

    def test_checklist_generator_fallback(self):
        """Checklist should show generic hint when no entry-point file exists."""
        files = [{"path": "lib/utils.py", "name": "utils.py", "is_test": False, "size_kb": 2.0}]
        checklist = generate_onboarding_checklist(
            "lib", files, repo_path=self.test_dir
        )
        self.assertIn("<your_module>", checklist)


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


class TestDeadCode(unittest.TestCase):
    def setUp(self):
        self.test_dir = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.test_dir)

    def test_dead_code_detection(self):
        file_path = Path(self.test_dir) / "source.py"
        code = """
def used_fn():
    pass

def unused_fn():
    pass

class UnusedClass:
    def method_in_unused_class(self):
        pass

class UsedClass:
    def method_in_used_class(self):
        pass

def test_something():
    pass

def __init__():
    pass

def setUp():
    pass
"""
        file_path.write_text(code, encoding="utf-8")

        caller_path = Path(self.test_dir) / "caller.py"
        caller_code = """
from source import used_fn, UsedClass

def main():
    used_fn()
    obj = UsedClass()
    obj.method_in_used_class()
"""
        caller_path.write_text(caller_code, encoding="utf-8")

        parsed_files = {
            str(file_path): parse_file(file_path),
            str(caller_path): parse_file(caller_path),
        }

        all_edges = []
        for pf in parsed_files.values():
            all_edges.extend(pf.call_edges)

        res = find_dead_code(
            parsed_files=parsed_files,
            all_edges=all_edges,
            repo_root=self.test_dir,
            entry_hints=["caller.py"],
            url_view_names={"exempt_view"},
        )

        dead_names = [d["name"] for d in res["dead_symbols"]]
        self.assertIn("unused_fn", dead_names)
        self.assertIn("UnusedClass", dead_names)
        self.assertNotIn("used_fn", dead_names)
        self.assertNotIn("UsedClass", dead_names)
        self.assertNotIn("test_something", dead_names)
        self.assertNotIn("__init__", dead_names)
        self.assertNotIn("setUp", dead_names)
        self.assertNotIn("main", dead_names)

        summary = format_dead_code_summary(res)
        self.assertIn("Dead Code Detector", summary)
        self.assertIn("unused_fn", summary)

    def test_dead_code_syntax_error_handling(self):
        # Create a file with syntax error
        bad_file = Path(self.test_dir) / "bad_syntax.py"
        bad_file.write_text("def unmatched_parens(", encoding="utf-8")

        parsed_files = {
            str(bad_file): parse_file(bad_file),
        }

        # Should handle parsing errors gracefully and not crash
        res = find_dead_code(
            parsed_files=parsed_files,
            all_edges=[],
            repo_root=self.test_dir,
        )
        self.assertEqual(res["total_dead"], 0)


class TestTestCoverageMap(unittest.TestCase):
    def setUp(self):
        self.test_dir = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.test_dir)

    def test_coverage_mapping(self):
        src_dir = Path(self.test_dir) / "app"
        src_dir.mkdir()
        src_file = src_dir / "services.py"
        src_code = """
def process_payment():
    pass

def validate_input():
    pass
"""
        src_file.write_text(src_code, encoding="utf-8")

        test_dir = Path(self.test_dir) / "tests"
        test_dir.mkdir()
        test_file = test_dir / "test_services.py"
        test_code = """
from app.services import process_payment

def test_process_payment():
    process_payment()
"""
        test_file.write_text(test_code, encoding="utf-8")

        parsed_files = {
            str(src_file): parse_file(src_file),
            str(test_file): parse_file(test_file),
        }

        res = build_test_coverage_map(
            parsed_files=parsed_files,
            repo_root=self.test_dir,
        )

        covered_names = [c["name"] for c in res["covered"]]
        uncovered_names = [u["name"] for u in res["uncovered"]]

        self.assertIn("process_payment", covered_names)
        self.assertIn("validate_input", uncovered_names)
        self.assertEqual(res["total"], 2)
        self.assertEqual(res["pct_covered"], 50.0)

        summary = format_test_coverage_summary(res)
        self.assertIn("Test Coverage Map", summary)
        self.assertIn("process_payment", summary)
        self.assertIn("validate_input", summary)


class TestDataFlow(unittest.TestCase):
    def setUp(self):
        self.test_dir = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.test_dir)

    def test_data_flow_tracing(self):
        file_path = Path(self.test_dir) / "payment.py"
        code = """
def handle_payment(user_id):
    user_id = 42
    Payment.objects.create(user=user_id)
    retrieved = Payment.objects.filter(user=user_id)
    requests.post("https://api.stripe.com/charge", json={"uid": user_id})
    print(user_id)
"""
        file_path.write_text(code, encoding="utf-8")

        parsed_files = {
            str(file_path): parse_file(file_path),
        }

        res = trace_data_flow(
            parsed_files=parsed_files,
            field_name="user_id",
            repo_root=self.test_dir,
        )

        self.assertEqual(res.field_name, "user_id")
        self.assertTrue(len(res.produce_sites) >= 2)
        self.assertTrue(len(res.db_write_sites) >= 1)
        self.assertTrue(len(res.db_read_sites) >= 1)
        self.assertTrue(len(res.external_send_sites) >= 1)
        self.assertTrue(len(res.pass_through_sites) >= 1)

        prod_contexts = [p.context for p in res.produce_sites]
        self.assertTrue(any("parameter" in c.lower() for c in prod_contexts))
        self.assertTrue(any("assigned" in c.lower() for c in prod_contexts))

        summary = format_data_flow_summary(res)
        self.assertIn("Data Flow — `user_id`", summary)
        self.assertIn("Written to database", summary)
        self.assertIn("Read from database", summary)

    def test_data_flow_case_insensitive_and_missing(self):
        file_path = Path(self.test_dir) / "payment.py"
        code = """
def handle_payment(USER_ID):
    USER_ID = 100
"""
        file_path.write_text(code, encoding="utf-8")

        parsed_files = {
            str(file_path): parse_file(file_path),
        }

        # Case-insensitivity check (searching user_id should match USER_ID)
        res = trace_data_flow(
            parsed_files=parsed_files,
            field_name="user_id",
            repo_root=self.test_dir,
        )
        self.assertEqual(len(res.produce_sites), 2)

        # Missing field check
        res_missing = trace_data_flow(
            parsed_files=parsed_files,
            field_name="non_existent",
            repo_root=self.test_dir,
        )
        self.assertEqual(len(res_missing.produce_sites), 0)
        summary = format_data_flow_summary(res_missing)
        self.assertIn("No occurrences of `non_existent` found", summary)


class TestGenerateRoadmapIntegration(unittest.TestCase):
    def setUp(self):
        self.test_dir = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.test_dir)

    def test_generate_roadmap_integration(self):
        # Create a basic repository structure
        app_dir = Path(self.test_dir) / "app"
        app_dir.mkdir()
        (app_dir / "__init__.py").write_text("", encoding="utf-8")
        
        services_py = app_dir / "services.py"
        services_py.write_text("""
def calculate_price(amount):
    tax = 0.15 * amount
    return amount + tax
""", encoding="utf-8")

        # Create config file
        config_file = Path(self.test_dir) / ".codemap.yaml"
        config_file.write_text("""
ignore:
  - tests/
max_depth: 10
""", encoding="utf-8")

        from tools.generate_roadmap import generate_roadmap
        # Run without LLM (use_llm=False) to get structural output
        res = generate_roadmap(
            repo_path=self.test_dir,
            scope="app",
            question="where does amount flow?",
            max_depth=5,
            use_llm=False,
        )

        self.assertTrue(res["success"])
        self.assertIn("calculate_price", res["roadmap"])
        self.assertIn("amount", res["roadmap"])  # should trigger data flow tracing
        self.assertIn("app/services.py", res["roadmap"])
        self.assertIn("Call Graph Diagram", res["roadmap"])


if __name__ == "__main__":
    unittest.main()
