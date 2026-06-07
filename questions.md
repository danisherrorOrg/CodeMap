Here is a comprehensive guide to the queries and questions (prompts) you can type into your LLM client (like Claude Desktop) to invoke the CodeMap MCP server. 

Because CodeMap automatically translates natural language questions into the correct tool parameters, here are the best prompt templates organized by use case:

---

### 1. Feature Roadmaps & Architecture Explanations
These prompts trigger the `generate_roadmap` tool to analyze a directory, build the call graph, list routes, check coverage, and outline file responsibilities.

* **General Directory Analysis**:
  * *"Give me a roadmap of the `payments` folder"*
  * *"Explain the package structure under `accounts/`"*
  * *"Describe the architecture of the `analytics` package"*
* **Targeted Questions**:
  * *"How does the `auth` module work? Does it use JWT?"*
  * *"Can you explain the billing pipeline? Focus on stripe error handling."*
  * *"Show me the feature roadmap of the `notifications` directory."*

---

### 2. Call-Chain & Dependency Tracing (Trigger Queries)
CodeMap scans your questions for "trigger words" (e.g., *caller, called by, who calls, trigger, entry point, where is*). When it detects these, it automatically performs **backward call tracing** (bottom-up) to show you how a function is called, rather than what it calls (top-down).

* **Bottom-Up Call Tracing (Who calls this?)**:
  * *"Who calls `charge_card`?"*
  * *"Where is `process_payment` triggered?"*
  * *"What is the entry point for the `send_email` function?"*
  * *"How is `delete_user` called by the system?"*
  * *"Show me the callers of `refresh_session`"*

---

### 3. Git PR & Diff Impact Analysis
These prompts trigger the `explain_pr` tool to calculate the impact of modified code, determine blast radius (downstream callers), and list affected HTTP routes.

* **Branch Diff Analysis**:
  * *"Explain the impact of the changes between branch `main` and `feature/billing`"*
  * *"What does the PR from `dev` into `main` change?"*
  * *"What are the affected routes and blast radius for branch `release/v2`?"*
* **Paste-In Diffs / File Lists**:
  * *"Analyze this git diff for me: [paste unified diff output]"*
  * *"Tell me the blast radius for these changed files: `payments/views.py`, `payments/models.py`"*

---

### 4. Code debugging & Error Tracebacks
These prompts trigger the `explain_error` tool. CodeMap will parse the stacktrace, locate the relevant files and line numbers in your codebase, retrieve the source code context, and explain the root cause.

* **Traceback Explanations**:
  * *"Explain this traceback: [paste Python stacktrace]"*
  * *"Why did this crash? [paste traceback]"*
  * *"Help me debug this error context: [paste console traceback output]"*

---

### 5. Symbol and Class Searching
These prompts trigger the `search_symbol` tool to scan the Abstract Syntax Trees (AST) of your Python files.

* **Symbol Searches**:
  * *"Find all classes named `PaymentView`"*
  * *"Find where we define `UserSerializer`"*
  * *"Search for the function `create_charge` across the workspace"*
  * *"Search for any imports referencing `stripe`"*

---

### 6. Repository Discovery & File Reading
These prompts trigger the `discover_structure` or `read_file` tools.

* **Repository Discovery**:
  * *"Show me the file tree of the project"*
  * *"List all packages in this repository"*
* **File Reading**:
  * *"Show me the contents of `payments/services.py`"*
  * *"Read `config.py`"*