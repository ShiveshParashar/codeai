<div align="center">

# 🧠 CodeMind AI

### AI-Powered Codebase Knowledge & Engineering Intelligence Platform

*Understand your codebase. Discover its intelligence.*

<br>

![Python](https://img.shields.io/badge/Python-3.11+-3776AB?style=for-the-badge&logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?style=for-the-badge&logo=fastapi&logoColor=white)
![Neo4j](https://img.shields.io/badge/Neo4j-AuraDB-4581C3?style=for-the-badge&logo=neo4j&logoColor=white)
![ChromaDB](https://img.shields.io/badge/ChromaDB-Vector_DB-FF6F00?style=for-the-badge)
![OpenAI](https://img.shields.io/badge/LLM-OpenAI_API-412991?style=for-the-badge&logo=openai&logoColor=white)
![Pytest](https://img.shields.io/badge/Tested_with-Pytest-0A9EDC?style=for-the-badge&logo=pytest&logoColor=white)

<br>

[Features](#-key-features) •
[Architecture](#%EF%B8%8F-system-architecture) •
[Quick Start](#-quick-start) •
[API Reference](#-api-reference) •
[Roadmap](#%EF%B8%8F-roadmap) •
[Author](#-author)

</div>

---

## 📖 Overview

**CodeMind AI** helps developers understand, explore, and analyze large software repositories. It combines **Large Language Models (LLMs)**, **Retrieval-Augmented Generation (RAG)**, **vector search**, **static code analysis**, and **graph-based dependency intelligence** to turn complex codebases into searchable engineering knowledge.

Instead of manually digging through hundreds of files, you can:

> 🔗 Connect a GitHub repository → 📥 Index its code → 💬 Ask questions in plain English → 🕸️ Explore dependencies → 🐞 Investigate bugs → ⚡ Understand the impact of changes

---

## 🚀 Key Features

<table>
<tr>
<td width="50%" valign="top">

### 📦 Repository Intelligence
- Connect public GitHub repositories
- Automatically clone and extract source files
- Analyze repository structure and supported languages
- Index source code for intelligent retrieval

</td>
<td width="50%" valign="top">

### 🔍 AI-Powered Code Search
- Semantic search using vector embeddings
- Retrieve relevant snippets from natural-language queries
- Find functions, classes, and related implementation details

</td>
</tr>
<tr>
<td width="50%" valign="top">

### 🤖 AI Codebase Assistant
- Ask questions about an entire repository
- Understand application workflows
- Explore authentication, API routes, and business logic
- Get answers grounded in retrieved source code

</td>
<td width="50%" valign="top">

### 🕸️ Dependency Intelligence
- Extract functions, classes, imports, and calls via Python AST
- Build a graph representation of code dependencies
- Store relationships in Neo4j
- Retrieve the graph through APIs

</td>
</tr>
<tr>
<td width="50%" valign="top">

### ⚡ Change Impact Analysis
- Identify functions and components connected to a target symbol
- Explore potential downstream dependencies
- Understand what a change may affect

</td>
<td width="50%" valign="top">

### 📜 Git History Intelligence
- Retrieve repository commit history
- Inspect messages, authors, timestamps, and changed files
- Explore how a project has evolved

</td>
</tr>
<tr>
<td colspan="2" valign="top">

### 🐞 Bug Investigation
- Accept Python stack traces
- Extract relevant file paths, line numbers, and function names
- Search indexed code for potentially related implementation details

</td>
</tr>
</table>

---

## 🛠️ Technology Stack

| Layer | Technologies |
|:---|:---|
| **Backend** | Python, FastAPI |
| **AI / LLM** | OpenAI API or any configured LLM provider |
| **RAG** | Retrieval-Augmented Generation |
| **Embeddings** | Sentence Transformers |
| **Vector Database** | ChromaDB |
| **Graph Database** | Neo4j AuraDB |
| **Code Analysis** | Python AST |
| **Git Integration** | GitPython |
| **API Docs** | Swagger / OpenAPI |
| **Testing** | Pytest |
| **Frontend** | HTML, CSS, JavaScript |
| **Visualization** | Chart.js, vis-network |

---

## 🏗️ System Architecture

CodeMind AI runs two complementary pipelines: a **retrieval pipeline** (semantic search and Q&A) and a **dependency pipeline** (graph-based impact analysis).

```mermaid
flowchart TD
    DEV([👨‍💻 Developer]) --> GH[GitHub Repository]
    GH --> CONN[Repository Connector]
    CONN --> EXTRACT[Code Extraction]

    EXTRACT --> PARSER[Code Parser]
    EXTRACT --> GIT[Git Intelligence]
    EXTRACT --> AST[Python AST]

    subgraph RAG [" 🔍 Retrieval Pipeline "]
        PARSER --> CHUNK[Code Chunking]
        CHUNK --> EMBED[Embedding Generation]
        EMBED --> CHROMA[(ChromaDB)]
        CHROMA --> RETR[Semantic Retrieval]
        RETR --> LLM[LLM Assistant]
    end

    subgraph GRAPH [" 🕸️ Dependency Pipeline "]
        AST --> DEPS[Dependency Extraction]
        DEPS --> NEO[(Neo4j)]
        NEO --> DINT[Dependency Intelligence]
        DINT --> IMPACT[Impact Analysis]
    end

    LLM --> ANS([💡 Engineering Answers])
    IMPACT --> ANS
    GIT --> ANS
```

<details>
<summary><b>📂 Project Structure</b> (click to expand)</summary>

<br>

```text
codemind-ai/
│
├── app/
│   ├── main.py
│   │
│   ├── api/                      # FastAPI route modules
│   │   ├── repository.py
│   │   ├── indexing.py
│   │   ├── search.py
│   │   ├── ask.py
│   │   ├── dependencies.py
│   │   ├── graph.py
│   │   ├── impact.py
│   │   ├── history.py
│   │   └── bugs.py
│   │
│   ├── services/                 # Core business logic
│   │   ├── repository_service.py
│   │   ├── code_parser.py
│   │   ├── chunking_service.py
│   │   ├── embedding_service.py
│   │   ├── vector_service.py
│   │   ├── indexing_service.py
│   │   └── llm_service.py
│   │
│   ├── intelligence/             # Engineering intelligence engines
│   │   ├── dependency_engine.py
│   │   ├── impact_analyzer.py
│   │   └── git_intelligence.py
│   │
│   ├── graph/
│   │   └── neo4j_service.py
│   │
│   └── analysis/
│       └── bug_investigator.py
│
├── repositories/                 # Cloned repositories
├── chroma_db/                    # Local vector store
├── tests/
├── .env
├── .gitignore
├── requirements.txt
└── README.md
```

> The structure above describes the main modules; your local project may contain additional files.

</details>

---

## ⚡ Quick Start

### Prerequisites

- 🐍 **Python 3.11+**
- 🔧 **Git**
- ☁️ **Neo4j AuraDB** account
- 🔑 **API key** for your configured LLM provider

### Installation

**1️⃣ Clone the repository**

```bash
git clone https://github.com/YOUR_USERNAME/codemind-ai.git
cd codemind-ai
```

**2️⃣ Create a virtual environment**

```bash
python3.11 -m venv venv
source venv/bin/activate        # On Windows: venv\Scripts\activate
```

**3️⃣ Install dependencies**

```bash
pip install -r requirements.txt
```

**4️⃣ Configure environment variables**

Create a `.env` file in the project root:

```env
OPENAI_API_KEY=your_api_key

NEO4J_URI=neo4j+s://your-database-uri
NEO4J_USERNAME=neo4j
NEO4J_PASSWORD=your_database_password
```

> [!WARNING]
> Use the variables required by your actual LLM configuration, and **never commit API keys or passwords to GitHub**. Make sure `.env` is listed in `.gitignore`.

**5️⃣ Run the application**

```bash
uvicorn app.main:app --reload
```

| Resource | URL |
|:---|:---|
| 🌐 Application | http://127.0.0.1:8000 |
| 📘 Swagger UI | http://127.0.0.1:8000/docs |

---

## 📡 API Reference

Interactive documentation, including request and response schemas, is available at **`/docs`** (Swagger UI).

<details open>
<summary><b>📦 Repository</b></summary>

<br>

| Method | Endpoint | Description |
|:---:|:---|:---|
| `POST` | `/repositories/connect` | Connect a GitHub repository |
| `POST` | `/repositories/{repository_id}/index` | Index repository code |

</details>

<details open>
<summary><b>🤖 AI Search & Assistant</b></summary>

<br>

| Method | Endpoint | Description |
|:---:|:---|:---|
| `POST` | `/repositories/{repository_id}/search` | Semantic code search |
| `POST` | `/repositories/{repository_id}/ask` | Ask questions about code |

</details>

<details open>
<summary><b>🕸️ Dependency Intelligence</b></summary>

<br>

| Method | Endpoint | Description |
|:---:|:---|:---|
| `POST` | `/repositories/{repository_id}/dependencies/index` | Build the dependency graph |
| `GET` | `/repositories/{repository_id}/dependencies` | Retrieve the dependency graph |
| `POST` | `/repositories/{repository_id}/impact-analysis` | Analyze change impact |

</details>

<details open>
<summary><b>📜 Git & Debugging</b></summary>

<br>

| Method | Endpoint | Description |
|:---:|:---|:---|
| `GET` | `/repositories/{repository_id}/history` | Retrieve Git history |
| `POST` | `/repositories/{repository_id}/debug` | Investigate stack traces |

</details>

<details open>
<summary><b>⚙️ System</b></summary>

<br>

| Method | Endpoint | Description |
|:---:|:---|:---|
| `GET` | `/` | Application information |
| `GET` | `/health` | Health check |

</details>

---

## 🧪 Example Use Case

A developer connects a GitHub repository containing an authentication system, then asks:

> 💬 *How does user authentication work?*
> 💬 *Where is password verification implemented?*
> 💬 *Which functions call `verify_password()`?*
> 💬 *What components could be affected if authentication logic changes?*
> 💬 *What happened in the latest commits?*
> 💬 *Which files are relevant to this Python traceback?*

CodeMind AI retrieves the relevant source code and returns grounded engineering insights.

---

## 🗺️ Roadmap

| Status | Release | Scope |
|:---:|:---|:---|
| ✅ | **Release 1** | Repository ingestion, code parsing, embeddings, semantic search, and AI codebase Q&A |
| ✅ | **Release 2** | Dependency intelligence, graph storage, impact analysis, Git history, and bug investigation APIs |
| 🔄 | **Release 2.1** | Improved dependency resolution, architecture discovery API, engineering risk analysis API, and automated tests |
| ⏳ | **Release 3** | Advanced engineering intelligence dashboard and interactive architecture visualization |
| ⏳ | **Release 4** | Multi-agent engineering assistant and advanced code analysis |
| ⏳ | **Release 5** | Production deployment, security hardening, scalability, and collaboration features |

> [!NOTE]
> Roadmap items are planned development goals, not claims that every feature is already implemented.

---

## 🎯 Project Vision

The long-term vision of CodeMind AI is an intelligent engineering assistant that understands software repositories at a deeper level than traditional code search tools.

By combining **LLMs, RAG, vector databases, graph databases, and static code analysis**, CodeMind AI aims to make software maintenance, debugging, onboarding, and architectural understanding faster and more efficient.

---

## 👨‍💻 Author

<div align="center">

**Shivesh Parashar**

Computer Science & Engineering

*Interested in Artificial Intelligence, Machine Learning, Deep Learning, Backend Development, and Software Engineering.*

[![GitHub](https://img.shields.io/badge/GitHub-YOUR__USERNAME-181717?style=for-the-badge&logo=github)](https://github.com/YOUR_USERNAME)

<br>

⭐ *If you find this project useful, consider giving it a star!* ⭐

<br>

**CodeMind AI** — *Understand your codebase. Discover its intelligence.*

</div>
