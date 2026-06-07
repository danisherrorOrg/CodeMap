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



# =============================================================================
# V3 Tests: Feature Dependency Graph
# =============================================================================

class TestFeatureDependencyGraph(unittest.TestCase):
    """Tests for analysis/feature_dependency.py — feature-level graph analysis."""

    def setUp(self):
        self.test_dir = tempfile.mkdtemp()
        self.repo_root = Path(self.test_dir)

    def tearDown(self):
        shutil.rmtree(self.test_dir)

    def _make_package(self, pkg_name, code=""):
        pkg = self.repo_root / pkg_name
        pkg.mkdir(exist_ok=True)
        (pkg / "__init__.py").write_text(code, encoding="utf-8")
        return pkg

    def test_build_feature_graph_no_deps(self):
        """Single package with no cross-package imports produces an empty graph."""
        self._make_package("payments", "def pay(): pass\n")
        from analysis.ast_parser import parse_file
        parsed = {
            str(self.repo_root / "payments" / "__init__.py"):
            parse_file(self.repo_root / "payments" / "__init__.py"),
        }
        from analysis.feature_dependency import build_feature_graph, find_feature_cycles
        graph = build_feature_graph(parsed, [], repo_root=str(self.repo_root))
        cycles = find_feature_cycles(graph)
        self.assertEqual(len(list(graph.edges())), 0)
        self.assertEqual(cycles, [])

    def test_build_feature_graph_cross_package_import(self):
        """Two packages where billing imports from payments -> one edge in graph."""
        self._make_package("payments", "def charge(): pass\n")
        billing = self._make_package("billing")
        (billing / "views.py").write_text(
            "from payments import charge\n\ndef invoice(): charge()\n",
            encoding="utf-8",
        )
        from analysis.ast_parser import parse_file
        parsed = {}
        for p in [
            self.repo_root / "payments" / "__init__.py",
            self.repo_root / "billing" / "views.py",
        ]:
            parsed[str(p)] = parse_file(p)
        from analysis.feature_dependency import build_feature_graph, find_feature_cycles
        graph = build_feature_graph(parsed, [], repo_root=str(self.repo_root))
        edges = list(graph.edges())
        self.assertTrue(
            any(u == "billing" and v == "payments" for u, v in edges),
            f"Expected billing->payments edge, got: {edges}",
        )

    def test_cycle_detection(self):
        """Packages that mutually import each other are reported as a cycle."""
        import networkx as nx
        from analysis.feature_dependency import find_feature_cycles
        g = nx.DiGraph()
        g.add_edge("auth", "users", type="import")
        g.add_edge("users", "auth", type="import")
        cycles = find_feature_cycles(g)
        self.assertTrue(len(cycles) > 0)
        flat = [node for cycle in cycles for node in cycle]
        self.assertIn("auth", flat)
        self.assertIn("users", flat)

    def test_format_dependency_summary_no_nodes(self):
        """Empty graph produces a friendly no-dependencies message."""
        import networkx as nx
        from analysis.feature_dependency import format_feature_dependency_summary
        g = nx.DiGraph()
        summary = format_feature_dependency_summary(g, [])
        self.assertIn("No high-level package/feature dependencies detected", summary)

    def test_format_dependency_summary_with_cycle(self):
        """Cycle info appears prominently in the formatted summary."""
        import networkx as nx
        from analysis.feature_dependency import format_feature_dependency_summary
        g = nx.DiGraph()
        g.add_edge("orders", "inventory", type="call")
        g.add_edge("inventory", "orders", type="call")
        cycles = [["orders", "inventory"]]
        summary = format_feature_dependency_summary(g, cycles)
        self.assertIn("Circular", summary)
        self.assertIn("orders", summary)
        self.assertIn("inventory", summary)

    def test_format_dependency_summary_table(self):
        """Dependency table rows are rendered for every edge."""
        import networkx as nx
        from analysis.feature_dependency import format_feature_dependency_summary
        g = nx.DiGraph()
        g.add_edge("api", "core", type="import")
        g.add_edge("api", "utils", type="call")
        summary = format_feature_dependency_summary(g, [])
        self.assertIn("api", summary)
        self.assertIn("core", summary)
        self.assertIn("utils", summary)
        self.assertIn("import", summary)
        self.assertIn("call", summary)


# =============================================================================
# V3 Tests: Interactive HTML Map
# =============================================================================

class TestHtmlMapGeneration(unittest.TestCase):
    """Tests for output/html_map.py — interactive Cytoscape.js visualizer."""

    def _make_call_result(self, root="my_func", nodes=None, edges=None):
        from analysis.call_graph import CallGraphResult
        return CallGraphResult(
            root=root,
            nodes=nodes or [],
            edges=edges or [],
            dynamic_calls=[],
            truncated_branches=[],
            max_depth=5,
        )

    def test_html_output_is_string(self):
        from output.html_map import generate_interactive_html
        html = generate_interactive_html(self._make_call_result(), title="Test Graph")
        self.assertIsInstance(html, str)
        self.assertGreater(len(html), 100)

    def test_html_contains_title(self):
        from output.html_map import generate_interactive_html
        html = generate_interactive_html(self._make_call_result(root="process_order"), title="Order Flow Graph")
        self.assertIn("Order Flow Graph", html)

    def test_html_contains_cytoscape(self):
        from output.html_map import generate_interactive_html
        html = generate_interactive_html(self._make_call_result(), title="Graph")
        self.assertIn("cytoscape", html.lower())

    def test_html_root_node_in_json(self):
        from output.html_map import generate_interactive_html
        html = generate_interactive_html(self._make_call_result(root="checkout_view"))
        self.assertIn("checkout_view", html)

    def test_safe_id_strips_special_chars(self):
        from output.html_map import _safe_id
        self.assertEqual(_safe_id("payments.charge"), "payments_charge")
        self.assertEqual(_safe_id("my-func/v2"), "my_func_v2")
        self.assertEqual(_safe_id("a.b.c"), "a_b_c")

    def test_html_with_nodes_and_edges(self):
        from output.html_map import generate_interactive_html
        from analysis.call_graph import CallGraphResult, CallNode
        from analysis.ast_parser import CallEdge
        nodes = [CallNode(qualified_name="helper_func", file_path="utils.py", depth=0, truncated=False)]
        edges = [CallEdge(caller="root_func", callee="helper_func", file_path="main.py", line=5, condition="", is_dynamic=False)]
        result = CallGraphResult(root="root_func", nodes=nodes, edges=edges, dynamic_calls=[], truncated_branches=[], max_depth=3)
        html = generate_interactive_html(result, title="Test")
        self.assertIn("root_func", html)
        self.assertIn("helper_func", html)

    def test_html_empty_graph_still_valid(self):
        from output.html_map import generate_interactive_html
        html = generate_interactive_html(self._make_call_result(root="orphan"))
        self.assertIn("<!DOCTYPE html>", html)
        self.assertIn("orphan", html)


# =============================================================================
# V3 Tests: explain_pr — PR Diff Impact Analysis
# =============================================================================

class TestExplainPR(unittest.TestCase):
    """Tests for tools/explain_pr.py — PR diff impact analysis."""

    def setUp(self):
        self.test_dir = tempfile.mkdtemp()
        self.repo_root = Path(self.test_dir)

    def tearDown(self):
        shutil.rmtree(self.test_dir)

    def _write_py(self, rel_path, code):
        p = self.repo_root / rel_path
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(code, encoding="utf-8")
        return p

    def test_nonexistent_repo_returns_error(self):
        from tools.explain_pr import explain_pr
        result = explain_pr(repo_path="/tmp/this_does_not_exist_codemap_test_xyz")
        self.assertFalse(result["success"])
        self.assertIn("does not exist", result["error"])

    def test_diff_text_parsing_name_only_format(self):
        from tools.explain_pr import _parse_changed_files
        diff_output = "app/views.py\napp/models.py\nREADME.md\n"
        changed = _parse_changed_files(diff_output, self.repo_root)
        paths = [str(p) for p in changed]
        self.assertTrue(any("views.py" in p for p in paths))
        self.assertTrue(any("models.py" in p for p in paths))
        self.assertFalse(any("README" in p for p in paths))

    def test_diff_text_parsing_unified_diff_format(self):
        from tools.explain_pr import _parse_changed_files
        diff_output = (
            "diff --git a/payments/charge.py b/payments/charge.py\n"
            "--- a/payments/charge.py\n"
            "+++ b/payments/charge.py\n"
            "@@ -1,3 +1,4 @@\n"
        )
        changed = _parse_changed_files(diff_output, self.repo_root)
        self.assertTrue(any("charge.py" in str(p) for p in changed))

    def test_extract_changed_symbols(self):
        code = "def send_invoice(user_id): pass\ndef cancel_subscription(): pass\n"
        fp = self._write_py("billing/ops.py", code)
        from analysis.ast_parser import parse_file
        parsed = {str(fp.resolve()): parse_file(fp)}
        from tools.explain_pr import _extract_changed_symbols
        symbols = _extract_changed_symbols([fp], parsed)
        self.assertIn("send_invoice", symbols)
        self.assertIn("cancel_subscription", symbols)

    def test_explain_pr_with_diff_text(self):
        code = "def process_refund(order_id): pass\ndef notify_customer(email): pass\n"
        self._write_py("refunds/handler.py", code)
        (self.repo_root / "refunds" / "__init__.py").write_text("", encoding="utf-8")
        from tools.explain_pr import explain_pr
        result = explain_pr(repo_path=self.test_dir, diff_text="refunds/handler.py\n")
        self.assertTrue(result["success"], msg=result.get("error"))
        self.assertTrue(any("handler.py" in f for f in result["changed_files"]))
        self.assertIn("process_refund", result["changed_symbols"])
        self.assertIn("notify_customer", result["changed_symbols"])
        self.assertIsInstance(result["blast_radius_md"], str)
        self.assertIn("PR Impact Analysis", result["summary_md"])

    def test_explain_pr_empty_diff_no_crash(self):
        self._write_py("app/__init__.py", "")
        from tools.explain_pr import explain_pr
        result = explain_pr(repo_path=self.test_dir, diff_text="")
        self.assertTrue(result["success"], msg=result.get("error"))
        self.assertEqual(result["changed_files"], [])
        self.assertEqual(result["changed_symbols"], [])

    def test_explain_pr_summary_contains_changed_files_section(self):
        self._write_py("core/utils.py", "def helper(): pass\n")
        (self.repo_root / "core" / "__init__.py").write_text("", encoding="utf-8")
        from tools.explain_pr import explain_pr
        result = explain_pr(repo_path=self.test_dir, diff_text="core/utils.py\n")
        self.assertTrue(result["success"])
        self.assertIn("Changed Files", result["summary_md"])
        self.assertIn("utils.py", result["summary_md"])

    def test_explain_pr_parse_error_file_skipped_gracefully(self):
        bad_path = self.repo_root / "broken.py"
        bad_path.write_text("def bad_syntax(\n", encoding="utf-8")
        from tools.explain_pr import explain_pr
        result = explain_pr(repo_path=self.test_dir, diff_text="broken.py\n")
        self.assertTrue(result["success"])
        self.assertEqual(result["changed_symbols"], [])


# =============================================================================
# V3 Tests: Server Tool Registration
# =============================================================================

class TestServerToolRegistration(unittest.TestCase):
    """Verify all 6 tools are correctly registered in server.py."""

    def _get_server_src(self):
        return (Path(__file__).parent.parent / "server.py").read_text(encoding="utf-8")

    def _get_registered_tool_names(self):
        import ast as ast_mod
        tree = ast_mod.parse(self._get_server_src())
        names = []
        for node in ast_mod.walk(tree):
            if (
                isinstance(node, ast_mod.Call)
                and isinstance(node.func, ast_mod.Attribute)
                and node.func.attr == "Tool"
            ):
                for kw in node.keywords:
                    if kw.arg == "name" and isinstance(kw.value, ast_mod.Constant):
                        names.append(kw.value.value)
        return names

    def test_all_six_tools_registered(self):
        expected = {"discover_structure", "read_file", "search_symbol", "generate_roadmap", "explain_error", "explain_pr"}
        registered = set(self._get_registered_tool_names())
        missing = expected - registered
        self.assertEqual(missing, set(), f"Missing tool registrations: {missing}")

    def test_explain_pr_schema_has_required_params(self):
        src = self._get_server_src()
        self.assertIn("explain_pr", src)
        self.assertIn("diff_text", src)
        self.assertIn("base_ref", src)
        self.assertIn("head_ref", src)

    def test_explain_pr_dispatch_branch_present(self):
        self.assertIn('name == "explain_pr"', self._get_server_src())

    def test_unknown_tool_message_lists_explain_pr(self):
        src = self._get_server_src()
        unknown_section = src[src.rfind("Unknown tool"):]
        self.assertIn("explain_pr", unknown_section)


if __name__ == "__main__":
    unittest.main()


# =============================================================================
# Audit Fix Tests
# =============================================================================

class TestAnalysisUtils(unittest.TestCase):
    """Tests for analysis/utils.py — shared query helpers."""

    def test_is_trigger_query_positive(self):
        from analysis.utils import is_trigger_query
        self.assertTrue(is_trigger_query("who calls process_payment?"))
        self.assertTrue(is_trigger_query("how is charge triggered?"))
        self.assertTrue(is_trigger_query("what are the callers of send_email"))
        self.assertTrue(is_trigger_query("entry point for billing"))

    def test_is_trigger_query_negative(self):
        from analysis.utils import is_trigger_query
        self.assertFalse(is_trigger_query(""))
        self.assertFalse(is_trigger_query("what does process_payment do?"))
        self.assertFalse(is_trigger_query("show me the call graph"))

    def test_find_target_functions_global_match(self):
        import tempfile, shutil
        d = tempfile.mkdtemp()
        try:
            code = "def process_payment(amount): pass\ndef send_email(to): pass\n"
            p = Path(d) / "svc.py"
            p.write_text(code, encoding="utf-8")
            from analysis.ast_parser import parse_file
            from analysis.utils import find_target_functions_global
            parsed = {str(p): parse_file(p)}
            targets = find_target_functions_global("how is process_payment triggered?", parsed)
            self.assertIn("process_payment", targets)
            self.assertNotIn("send_email", targets)
        finally:
            shutil.rmtree(d)

    def test_find_target_functions_global_empty_question(self):
        from analysis.utils import find_target_functions_global
        self.assertEqual(find_target_functions_global("", {}), [])


class TestPropertyDeadCodeExemption(unittest.TestCase):
    """Tests that @property methods are not flagged as dead code."""

    def setUp(self):
        self.test_dir = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.test_dir)

    def test_property_not_flagged_as_dead(self):
        code = """
class Order:
    @property
    def total_amount(self):
        return self._amount

    def regular_method(self):
        pass
"""
        fp = Path(self.test_dir) / "order.py"
        fp.write_text(code, encoding="utf-8")
        from analysis.ast_parser import parse_file
        from analysis.dead_code import find_dead_code
        parsed = {str(fp): parse_file(fp)}
        result = find_dead_code(parsed, [], repo_root=self.test_dir)
        dead_names = [d["name"] for d in result["dead_symbols"]]
        # @property should NOT be in dead code
        self.assertNotIn("Order.total_amount", dead_names)
        # regular_method (uncalled) SHOULD be flagged
        self.assertIn("Order.regular_method", dead_names)

    def test_symbol_is_property_field_detected(self):
        """Symbol.is_property should be True for @property-decorated methods."""
        code = """
class Foo:
    @property
    def bar(self):
        return 42

    def baz(self):
        pass
"""
        fp = Path(self.test_dir) / "foo.py"
        fp.write_text(code, encoding="utf-8")
        from analysis.ast_parser import parse_file
        pf = parse_file(fp)
        prop_syms = [s for s in pf.symbols if s.name == "bar"]
        non_prop_syms = [s for s in pf.symbols if s.name == "baz"]
        self.assertTrue(len(prop_syms) == 1 and prop_syms[0].is_property)
        self.assertTrue(len(non_prop_syms) == 1 and not non_prop_syms[0].is_property)


class TestGenerateRoadmapReturnDict(unittest.TestCase):
    """Tests that generate_roadmap returns feature_dependency_summary in result dict."""

    def setUp(self):
        self.test_dir = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.test_dir)

    def test_feature_dependency_summary_in_return_dict(self):
        app = Path(self.test_dir) / "app"
        app.mkdir()
        (app / "__init__.py").write_text("def run(): pass\n", encoding="utf-8")
        from tools.generate_roadmap import generate_roadmap
        result = generate_roadmap(
            repo_path=self.test_dir,
            scope="app",
            use_llm=False,
        )
        self.assertTrue(result["success"])
        self.assertIn("feature_dependency_summary", result)
        self.assertIsInstance(result["feature_dependency_summary"], str)


class TestConfigLlmModel(unittest.TestCase):
    """Tests that llm_model key is present in config defaults and describe_config."""

    def test_default_llm_model_key_present(self):
        from config import load_config
        import tempfile, shutil
        d = tempfile.mkdtemp()
        try:
            cfg = load_config(d)
            self.assertIn("llm_model", cfg)
            self.assertEqual(cfg["llm_model"], "claude-sonnet-4-20250514")
        finally:
            shutil.rmtree(d)

    def test_llm_model_overridable_via_yaml(self):
        import tempfile, shutil
        d = tempfile.mkdtemp()
        try:
            (Path(d) / ".codemap.yaml").write_text(
                "llm_model: claude-haiku-4-20250514\n", encoding="utf-8"
            )
            from config import load_config
            cfg = load_config(d)
            self.assertEqual(cfg["llm_model"], "claude-haiku-4-20250514")
        finally:
            shutil.rmtree(d)


class TestExplainPRUseLLMFalse(unittest.TestCase):
    """Tests that explain_pr use_llm=False skips LLM and still returns valid result."""

    def setUp(self):
        self.test_dir = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.test_dir)

    def test_use_llm_false_returns_valid_result(self):
        code = "def charge_card(card_id): pass\n"
        p = Path(self.test_dir) / "billing.py"
        p.write_text(code, encoding="utf-8")
        from tools.explain_pr import explain_pr
        result = explain_pr(
            repo_path=self.test_dir,
            diff_text="billing.py\n",
            use_llm=False,
        )
        self.assertTrue(result["success"])
        self.assertIn("llm_summary", result)
        self.assertEqual(result["llm_summary"], "")  # no LLM called
        self.assertIn("charge_card", result["changed_symbols"])
        self.assertIn("PR Impact Analysis", result["summary_md"])
        # LLM section should NOT be present when use_llm=False
        self.assertNotIn("AI Impact Summary", result["summary_md"])


