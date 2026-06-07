# CodeMap MCP
## Read-Only Repository Intelligence for Engineering Teams

CodeMap is a Model Context Protocol (MCP) server that connects to any Python Git repository,
reads the code structure, and generates clear feature roadmaps and call graphs on demand —
**without making a single change to the codebase**.

---

## Quick Start

### 1. Install dependencies

```bash
pip install mcp networkx anthropic pyyaml
```

### 2. Set your API key (for LLM-powered prose output)

```bash
export ANTHROPIC_API_KEY=sk-ant-...
```

### 3. Configure your MCP client (Claude Desktop example)

Add to `claude_desktop_config.json`:

```json
{
  "mcpServers": {
    "codemap": {
      "command": "python",
      "args": ["/absolute/path/to/codemap_mcp/server.py"]
    }
  }
}
```

### 4. Ask questions

- *"Give me a roadmap of the payments folder"* → `generate_roadmap`
- *"How is process_payment triggered?"* → `generate_roadmap` with question
- *"Find all classes named View"* → `search_symbol`
- *"Show me the file tree"* → `discover_structure`
- *"Show me the content of payments/services.py"* → `read_file`

---

## MCP Tools

| Tool | Description |
| :--- | :--- |
| `discover_structure` | Walk repo, return structured file tree |
| `read_file` | Return raw content of a single file (path-validated) |
| `search_symbol` | Search for classes/functions/imports via AST |
| `generate_roadmap` | Full roadmap: prose + key files + Mermaid diagram |
| `explain_error` | Parse traceback/stacktrace and explain the error with code context |

All tools are **read-only**. No file in the target repository is ever created, modified, or deleted.

---

## Optional Configuration

Place a `.codemap.yaml` in your repository root:

```yaml
ignore:
  - tests/
  - migrations/
  - __pycache__/
  - .venv/

entry_hints:
  - manage.py
  - app/main.py

feature_map:
  payments: payments/
  auth: accounts/
  notifications: notifications/

max_file_size_kb: 200
max_depth: 15
```

CodeMap works correctly without this file — it auto-ignores `__pycache__`, `.git`, and `.venv`.

---

## Architecture

```
server.py               ← MCP server entry point, registers 4 tools
config.py               ← .codemap.yaml loader

tools/
  discover.py           ← discover_structure tool
  read_file.py          ← read_file tool
  search_symbol.py      ← search_symbol tool
  generate_roadmap.py   ← generate_roadmap tool

analysis/
  file_walker.py        ← os.walk + pathlib (read-only)
  ast_parser.py         ← Python ast module (no execution)
  call_graph.py         ← depth-limited call graph with conditions
  import_graph.py       ← networkx import dependency graph with cycle detection
  url_scanner.py        ← Django/Flask/FastAPI route scanner

llm/
  summarizer.py         ← Anthropic API calls
  prompts.py            ← All prompt templates

output/
  markdown.py           ← Markdown formatting helpers
  mermaid.py            ← Mermaid diagram generator

tests/
  test_codemap.py       ← Unit test suite verifying parsing, graphs, routes, and config
```

---

## Running Tests

Execute the unittest suite using:

```bash
PYTHONPATH=. python3.11 tests/test_codemap.py
```

---

## v1 Scope

- Python repositories only
- Local filesystem (repo must be cloned)
- Conditional call tracing: `if/else`, `try/except`, `while`, `assert`
- Dynamic call detection with explicit `[DYNAMIC CALL]` flagging
- Django / Flask / FastAPI HTTP route scanning
- Depth-limited BFS traversal (max 20 hops)
- Structural output (Mermaid + tables) works without LLM API key
- LLM prose output requires `ANTHROPIC_API_KEY`

## Limitations

Since CodeMap operates strictly via read-only static AST analysis (no runtime execution, typing flow, or memory inspection), it has the following constraints:

- **Instance Method Calls**: Calls made on instances of a class (e.g. `service.create()`) are resolved literally as `"service.create"`. They cannot be linked to the class definition (e.g., `PaymentService.create`) without dynamic runtime typing.
- **Dynamic Variable Dispatch**: Dynamic method lookup dictionaries or variables mapped to functions (e.g., `func = select_func(); func()`) cannot be statically resolved to their target definitions.
- **Third-Party Libraries**: References to methods imported from external packages (e.g., `requests.get`) are listed as callees but cannot be traced inside their external source code.

## v2 Roadmap

- Django signal scanner
- Celery task graph
- Ownership map (git blame)
- Multi-language support (TypeScript, Go, Java)
- Remote repo support

---

*CodeMap MCP v1.0 — Read-only repository intelligence.*
