# ReviewBot CLI

An AI-powered command-line code review and developer assistant for Python projects.

ReviewBot combines:
- **Static Analysis:** Ruff, Pylint, and Bandit
- **AI Review & Fix Generation:** Google Gemini or OpenAI
- **Isolated Validation:** Safe temporary workspace checks (syntax + tests) before any file is modified
- **Interactive AI Terminal UI:** Rich-powered interface where you can ask anything about a project or run automated reviews

---

## Beginner Setup Guide

### 1. Prerequisites
- **Python 3.10+** installed ([python.org](https://www.python.org/downloads/))
- **Git** installed ([git-scm.com](https://git-scm.com/))
- A **Google Gemini API key** ([Google AI Studio](https://aistudio.google.com/)) or **OpenAI API key**

### 2. Clone the Repository
```bash
git clone https://github.com/munigoti09-crypto/ReviewBot.git
cd reviewbot
```

### 3. Create and Activate a Virtual Environment
**Windows (PowerShell):**
```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
```

**macOS / Linux:**
```bash
python3 -m venv .venv
source .venv/bin/activate
```

### 4. Install Dependencies & the CLI
```bash
pip install -r requirements.txt
pip install -e .
```
`pip install -e .` installs the `reviewbot` command in editable mode so you can use it from any project folder while your virtual environment is active.

### 5. Add Your API Key
Copy `.env.example` to `.env`:

**Windows (PowerShell):**
```powershell
Copy-Item .env.example .env
```

**macOS / Linux:**
```bash
cp .env.example .env
```

Open `.env` and add your API key:
```env
LLM_PROVIDER=gemini
GEMINI_API_KEY=your_gemini_api_key_here
GEMINI_MODEL=gemini-2.5-flash
```
*(To use OpenAI instead, set `LLM_PROVIDER=openai` and `OPENAI_API_KEY=...`.)*

> **Tip:** Once `.env` is configured in the ReviewBot folder, ReviewBot automatically falls back to it even when you run the CLI inside other projects.

---

## Using ReviewBot in Your Terminal

### Mode 1: Interactive AI Assistant (Default)
Navigate to **any** Python project and run:
```bash
python -m reviewbot.cli
```
*(Or `reviewbot` if your Python `Scripts`/`bin` folder is on `PATH`.)*

Inside the interactive assistant, you can **ask any question about the codebase** (architecture, bugs, functions, security, tests) or run built-in slash commands:

| Slash Command | What it does |
| :--- | :--- |
| `/review` | Run static analysis, AI fixes, and validation on the whole project |
| `/review <file>` | Review a specific Python file |
| `/changes` | Review unstaged Git changes |
| `/staged` | Review staged Git changes |
| `/files` | List all indexed Python files |
| `/clear` | Clear conversation history |
| `/help` | Show available commands |
| `/exit` | Exit the assistant |

### Mode 2: Direct CLI Review Commands
Run automated reviews directly without entering chat:

```bash
# Review unstaged Git changes
python -m reviewbot.cli --unstaged

# Review staged Git changes before committing
python -m reviewbot.cli --staged

# Review a specific commit or branch range
python -m reviewbot.cli --commit HEAD
python -m reviewbot.cli --target main..feature

# Review all Python files in a project
python -m reviewbot.cli --all

# Review a single file (skipping project test suite)
python -m reviewbot.cli --all --file app.py --no-tests

# Target another repository from anywhere
python -m reviewbot.cli --all --repo /path/to/other-project

# Save report as text or JSON
python -m reviewbot.cli --all -o report.txt
python -m reviewbot.cli --all --format json -o report.json
```

### All CLI Flags
| Flag | Description |
| :--- | :--- |
| `--chat` | Launch the interactive AI assistant (default when no flags are given) |
| `--unstaged` | Review unstaged Git changes |
| `--staged` | Review staged Git changes (`git diff --staged`) |
| `--commit <REV>` | Review changes in a specific commit |
| `--target <RANGE>` | Review changes against a Git revision or range |
| `--all` | Analyze all Python files in the project |
| `--file <PATH>` | Restrict review to a single Python file |
| `--repo <PATH>` | Path to the project or Git repository (default: `.`) |
| `-o`, `--output <PATH>` | Save the generated report to a file |
| `--format text\|json` | Output format (`text` or `json`) |
| `--no-tests` | Skip running the project's test suite during validation |
| `-v`, `--verbose` | Enable verbose diagnostic output |
| `--version` | Show CLI version and exit |

---

## Troubleshooting

- **`reviewbot` is not recognized in PowerShell:**
  Use `python -m reviewbot.cli` instead, or add your Python `Scripts` directory (printed by `pip install -e .`) to your Windows User `PATH` and open a new terminal.
- **`401 UNAUTHENTICATED` from Gemini:**
  Double-check `GEMINI_API_KEY` in `.env` (it should be a valid Google AI Studio key starting with `AIza...` with no extra quotes or spaces).

---

## Running Tests

```bash
python -m pytest
```
