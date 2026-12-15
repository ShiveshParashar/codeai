# 🧠 CodeAI

**Paste a GitHub URL. Understand the codebase in minutes.**

CodeMind AI clones a repository, profiles it, indexes it for semantic search, draws an interactive dependency graph (with classes, imports and circular dependencies), and lets you ask an AI agent anything about the code. The agent investigates the repository with real tools (it reads files, searches and follows calls) and answers with citations you can check.

![Python](https://img.shields.io/badge/Python-3.11-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)
![React](https://img.shields.io/badge/React-19-61DAFB?logo=react&logoColor=black)
![TypeScript](https://img.shields.io/badge/TypeScript-3178C6?logo=typescript&logoColor=white)
![ChromaDB](https://img.shields.io/badge/ChromaDB-vector%20store-orange)
![Groq](https://img.shields.io/badge/Groq-LLM-black)

---

## Screenshots

### Repository Connector
Connect any GitHub repository and explore it as a lazy-loading dependency graph. Folders and files expand on click.

![Repository Connector](docs/screenshots/repo-connector.png)

### Dependency Search
Filter the graph by file or function name, find import and call cycles, inspect node details, and print or download the result.

![Dependency Search](docs/screenshots/dependency-search.png)

### Guided Tour
Press **Start tour** for a walk through the codebase, or ask a question such as *Where is data stored?* for a custom tour with `path:line` citations.

![Guided Tour](docs/screenshots/guided-tour.png)

### Impact Analyzer
Paste a PR URL or compare two refs. Changed files are red, dependents are orange, and affected entry points and tests are listed on the side.

![Impact Analyzer](docs/screenshots/impact-analyzer.png)

### AI Engineering Agent
Ask questions about the repository. The agent reads files, searches and follows calls, then answers with citations.

![AI Engineering Agent](docs/screenshots/ai-agent.png)

---

## What it does

| Step | What happens |
|:---|:---|
| **1. Connect** | Enter a GitHub URL (optionally a branch and an access token for private repos). The repo is cloned and a profile is built: languages, file counts, entry points, key files. |
| **2. Index** | Code is split into function- and class-sized chunks, embedded locally and stored in ChromaDB for semantic search. This runs in the background. |
| **3. Explore** | An interactive dependency graph shows folders, files, classes and functions. Folders and files expand **on click**, so very large repositories stay fast. |
| **4. Analyse** | Find **circular dependencies** (import cycles and call cycles), search the graph by file or function name, and **print or download** the filtered graph. |
| **5. Tour** | Press **Start tour** and the graph flies to the entry point while a side panel explains it in plain language. **Next** moves the camera to the next stop (setup, routing, core logic, the data layer...). A tour has 6 to 10 stops, each with `path:line` citations. Or type **"Take me to…"** (for example *show me how payments work*) and get a short custom tour of just the code behind that question. |
| **6. Impact** | Paste a **pull request URL** or compare two branches or commits. Changed files and functions are shown in **red**, everything that depends on them in **orange**, with a short summary such as "This change touches `auth.py:login()`. 14 files depend on it, including 3 entry points. No tests reference it." |
| **7. Ask** | Ask the AI agent anything, in any language: how a feature works, what a function does, where something lives, what depends on a file. Answers cite `path:line` and show the steps the agent took. |
| **8. Clean up** | When you refresh or leave the page, the clone and its index are deleted. Nothing is left behind. |

### Key features

- **Works without a README.** The agent builds its own understanding from the code and the repo profile.
- **Scales to large repositories.** The graph loads one level at a time. Only the folder or file you click is expanded. Long-running requests (cloning, graph build, expanding, filtering) allow up to 10 minutes instead of failing with "The request timed out", and the UI shows a progress message such as "Building dependency graph… large repositories can take a few minutes" while it works.
- **Agentic answers, not guesses.** The agent can list folders, read files (with line ranges), grep, find definitions, trace callers and callees, summarize any folder or file, find files by name, list API routes and commands, follow file imports, and run semantic search. Every `path:line` citation in an answer is checked against the real files, and unverifiable ones are flagged. Each answer also offers clickable follow-up questions. It is instructed to cite only what it actually read.
- **Guided tour.** Stops are chosen from facts, not by the LLM: declared entry points, the import graph and the folder layout (entry point, app setup, routing, core logic, data layer, config). The LLM only phrases the explanations, and any text citing a file that does not exist is replaced by a rule-based explanation, so the tour never points at code that is not there.
- **Ask-the-tour.** A free-text question becomes a custom tour of 2 to 7 stops. Relevant code is found by semantic search, name matches on paths and symbols, and a content scan as a fallback; the import graph then orders the stops as a flow (where a request enters first, where data ends up last). Each explanation may only cite its own file and its direct neighbours, so text attached to the wrong stop is rejected.
- **Change impact analysis.** The Impact Analyzer tab reads a PR or a two-ref comparison from the GitHub API, maps the changed lines to functions, and walks the import and call graph to find what is affected, which entry points are hit, and which tests reference the change. The summary is written by the LLM from those computed facts only, with an instant rule-based fallback.
- **Multi-language.** Python, JavaScript/TypeScript, Java, Go, C/C++ and more are chunked and analysed. Questions can be asked in any human language.
- **Class, import and cycle detection.** Classes appear as their own nodes. Python and JS/TS imports are resolved to files, and import cycles are found with Tarjan's strongly-connected-components algorithm. Call cycles are shown separately because they are name-based and approximate.
- **Rate-limit aware.** The agent budgets its tokens, compacts its context, and retries politely when the LLM provider throttles.

---

## Tech stack

| Layer | Technology |
|:---|:---|
| **Backend** | Python 3.11, FastAPI, Uvicorn |
| **LLM** | Groq API, default model `openai/gpt-oss-120b`, with native function calling |
| **Embeddings** | `sentence-transformers` `all-MiniLM-L6-v2`, run locally on CPU |
| **Vector store** | ChromaDB (one collection per repository) |
| **Graph database** | Neo4j (optional, only for the older `/repositories/*` dependency endpoints) |
| **Code analysis** | Python `ast`, tree-sitter, regex-based extractors for other languages |
| **Git** | GitPython |
| **Frontend** | React 19, TypeScript, Vite, Cytoscape.js with dagre layout, Tailwind CSS, react-markdown |
| **Testing** | pytest (100+ tests) |

---

## How it works

```
GitHub URL
    │
    ▼
 Clone ──► Repo profile (languages, files, entry points)
    │
    ├──► Chunk + embed ──► ChromaDB          (background)
    │
    ▼
 Lazy dependency graph (React + Cytoscape)
    │   expand on click · cycles · search · print · download
    ▼
 AI agent ──► tools: list_dir · read_file · grep · find_symbol
                     call_graph · file_dependencies · semantic_search
          ──► Groq LLM ──► cited answer + investigation steps
```

**Agent flow.** A question is classified (file, functions, relations, stats, setup, overview, code). A compact first context is built from the profile and an index search. If that is enough, one LLM call answers it (fast path). Otherwise the agent loops: it calls tools, reads the results, and stops when it can answer. The final answer is written from the evidence it gathered.

---

## Project layout

```
app/
  main.py                    FastAPI app and the /api/* endpoints
  services/                  agent, tools, LLM client, indexing, chunking, vector store, repo profile
  dashboard/                 dependency graph building, lazy expansion, cycles
  graph/                     optional Neo4j client (older endpoints)
  intelligence/              static analysis, dependency engine
  analysis/ agent/ api/      extra analysis and the older /repositories/* APIs
frontend/                    React + TypeScript UI (built to frontend/dist)
tests/                       pytest suite
```

---

## Getting started

### Prerequisites

- Python 3.11
- Node.js 18+ (to build the frontend)
- A [Groq API key](https://console.groq.com)

### 1. Install

```bash
git clone <your-repo-url>
cd codemind-ai

python3.11 -m venv venv
source venv/bin/activate            # Windows: venv\Scripts\activate
pip install -r requirements.txt

cd frontend
npm install
npm run build                       # creates frontend/dist, served by the backend
cd ..
```

### 2. Configure

Create a `.env` file in the project root (never commit it):

```env
GROQ_API_KEY=your_groq_key
```

Optional tuning:

| Variable | Purpose | Default |
|:---|:---|:---|
| `GROQ_MODEL` | LLM model | `openai/gpt-oss-120b` |
| `GROQ_REASONING_EFFORT` | Reasoning depth (`low`, `medium`, `high`) | `low` |
| `GROQ_TPM_LIMIT` | Your plan's tokens-per-minute limit | `8000` |
| `AGENT_MAX_STEPS` | Max tool-use rounds per question | `8` |
| `AGENT_TIME_BUDGET` | Seconds of investigation before the agent answers from what it has read | `40` |
| `AGENT_MAX_TOKENS` | Max tokens per agent reply | set in code |
| `AGENT_TOOLS` | `0` turns the tool-using agent off | on |
| `AGENT_FAST_PATH` | `0` turns the single-call fast path off | on |

### 3. Run

```bash
uvicorn app.main:app
```

Open http://127.0.0.1:8000. API docs are at http://127.0.0.1:8000/docs.

> Avoid `--reload` while using the app: a restart interrupts the background indexing and sync.

### Frontend development

```bash
cd frontend
npm run dev        # Vite dev server
```

---

## Deploy

The repo includes a [Dockerfile](Dockerfile) (builds the React UI, then the Python image) and a [render.yaml](render.yaml) blueprint.

**Render**
1. Push this repo to GitHub.
2. In Render: **New → Blueprint**, pick the repo.
3. Paste your `GROQ_API_KEY` when asked.
4. Open the URL Render gives you.

**Anywhere with Docker**
```bash
docker build -t codemind-ai .
docker run -p 8000:8000 -e GROQ_API_KEY=your_key codemind-ai
```

Notes:
- The app needs about **2 GB of RAM** (PyTorch plus the embedding model). Render's 512 MB tiers will run out of memory.
- Cloned repositories and the search index live inside the container and disappear on restart. That matches the app's "no leftovers" design.
- The app clones any GitHub URL it is given and spends your LLM key. Keep the deployed link private or add authentication before sharing it widely.

---

## Using it

1. Open **Repository Connector**, paste a GitHub URL, click connect. The first graph level appears when cloning finishes.
2. Click folders and files to expand them. Switch to **Dependency Search** to filter by name, find cycles, print or download the graph, and inspect a node's details.
3. Select a function or class and click **Explain** for a plain-language explanation.
4. Open **AI Engineering Agent** and ask. Examples:
   - "Explain the project structure"
   - "Where is the main entry point?"
   - "What does `build_context` do?"
   - "What does the `services/` folder do?"
   - "Which files would break if I change `config.py`?"
   - "How does login work, step by step?"
   - "What fields does the login form have?"

---

## API

Main endpoints used by the UI:

| Method | Path | Purpose |
|:---|:---|:---|
| `POST` | `/api/repo/connect` | Clone, profile, and start indexing |
| `POST` | `/api/repo/cleanup` | Delete a repository's clone and index |
| `GET` | `/api/repo/graph` | First level of the graph |
| `GET` | `/api/repo/graph/children` | Children of a folder or file (lazy expansion) |
| `GET` | `/api/graph/filter` | Search the graph by file or function name |
| `GET` | `/api/graph/cycles` | Import and call cycles |
| `POST` | `/api/tour/ask` | Custom tour for a question (`question`) |
| `POST` | `/api/tour/generate` | Ordered guided tour (6 to 10 stops) with a graph of the stops |
| `POST` | `/api/impact/analyze` | Blast radius of a pull request or of two refs (`pr_url`, or `base` + `head`) |
| `POST` | `/api/agent/chat` | Ask the agent (with chat history) |
| `GET` | `/health` | Health check |

The backend also exposes older `/repositories/{id}/...` endpoints for indexing, semantic search, dependency analysis, change-impact analysis, git history and bug investigation. See `/docs` for the full list.

---

## Testing

```bash
source venv/bin/activate
python -m pytest -q
```

The suite covers the agent, its tools and loop, chunking, and import and cycle detection.

---

## Known limitations

- **LLM rate limits.** On Groq's on-demand tier (about 8,000 tokens per minute) a long investigation can slow down or be throttled. A higher tier or a smaller model avoids this.
- **Call cycles are approximate.** They are built from function names, not full type resolution.
- **Import resolution** covers Python and JavaScript/TypeScript relative imports. Other languages show structure and symbols but no import edges.
- **No streaming yet.** Answers appear when complete.
- **Sessions are temporary by design.** Refreshing the page deletes the connected repository.
- **Public deployment.** The app clones any URL it is given and uses your LLM key. Add authentication and rate limits before exposing it publicly.

---

## Roadmap

- Streaming answers
- Impact analysis from local diffs and uncommitted changes
- Index module-level Python code
- Import resolution for Java, Go and more
- Persistent workspaces (opt out of automatic cleanup)
- Deployment config for Render

---

## Project story

### Inspiration

Joining a new codebase is slow. You clone it, open forty tabs, grep for `main`, and guess. The README is often missing or out of date, and the question that matters ("what breaks if I change this file?") has no quick answer. Many AI chat tools make it worse because they answer confidently from memory without reading the code. CodeMind AI is built so that you paste a GitHub URL, get oriented in minutes, and can trace every claim to a real `path:line`.

### How we built it

- **Backend:** Python, FastAPI and GitPython. Code is chunked into function- and class-sized pieces, embedded locally and stored in ChromaDB. The LLM is Groq's `openai/gpt-oss-120b` with native function calling.
- **Frontend:** React, TypeScript, Vite, Cytoscape.js with dagre layout, and Tailwind.
- **Agent:** tools for `list_dir`, `read_file`, `grep`, `find_symbol`, `call_graph`, `file_dependencies` and `semantic_search`, with a one-call fast path for simple questions.
- **Facts first, LLM second:** tour stops, cycles and impact results are computed from the import graph. The LLM only phrases them, and citations to files that do not exist are replaced by rule-based text.
- **Cycle detection** uses Tarjan's strongly connected components, $O(V + E)$.
- **Impact analysis** is a reverse breadth-first search from the changed files $C$ over the import graph $G$. A file $f$ is affected at distance $d(f) = \min_{c \in C} \operatorname{dist}_{G^{\top}}(c, f)$.
- **Token budgeting:** the agent stays under the provider's limit (about $8000$ tokens per minute on the free tier) by compacting context and retrying when throttled.

### Challenges we faced

- **Large repositories.** A full graph froze the browser, so the graph loads one level at a time. The first graph build could also exceed the frontend's 15-second timeout, which showed "The request timed out" right after "Repository connected successfully". Long-running calls now allow 10 minutes and show a progress message.
- **Hallucinated citations.** Every citation is validated against the real file list, with a rule-based fallback.
- **Rate limits.** Context compaction and the fast path keep long investigations usable on a free tier.
- **Imprecise call graphs.** Call edges are name-based, so call cycles are approximate. They are shown separately from import cycles.
- **No leftovers.** Clones and indexes are deleted when you leave, so cleanup has to be reliable.

### Accomplishments

- Answers you can check: every claim cites `path:line`.
- A real tool-using agent that shows the steps it took.
- Large repositories work through lazy loading and long timeouts with progress feedback.
- Graph, cycles, guided tour, PR impact analysis and AI agent share one repo index.
- Usable on a free LLM tier, with 100+ pytest tests, a Dockerfile and a Render blueprint.

### What we learned

- Letting the LLM explain facts we computed is more reliable than letting it discover them.
- Tools beat context stuffing: an agent that reads the exact file is more accurate than one given a large, noisy prompt.
- Large inputs are a design problem (lazy loading, timeouts, progress), not a late fix.
- Validate model output, and state the limits honestly.
- Rate limits shape the architecture, not just the configuration.

### What's next

Streaming answers, local-diff impact analysis, import resolution for Java and Go, persistent workspaces, background graph builds with progress polling, authentication and rate limits, and better call graphs through real symbol resolution.

---

## Author

**Shivesh Parashar**
