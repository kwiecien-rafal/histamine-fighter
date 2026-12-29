# Histamine Fighter

Agentic meal assistant for histamine intolerance: **turn a dish you love into a version that is easier on histamine**.

Histamine Fighter is an AI-first web app for people struggling with histamine intolerance, and having to constantly come up with dishes that are light on histamine.

> Status: work in progress. The schema and UI still change rapidly. Currently only available if you fork the code and run the app yourself locally. I'm keeping this README minimal for now to reduce liability.

Current main functionalities:

- **Dish check:** Name a dish and a model works out what goes in it, or list the ingredients yourself. The model then rewrites the dish, and code checks the new list against a curated index before you see it. You can edit the list and check it again, or ask for a recipe. Some dishes have no good low-histamine version, and then the app says so.
- **Ingredient index:** 370 ingredients, each with its sources. Code decides the safety verdict from this index, not the model. An ingredient that is missing from the index counts as safe in the verdict and is marked "no known concern", so a good verdict doesn't mean that every ingredient was verified.
- **Safe meals:** Meals written by hand, checked against the index and approved by a person. There are none yet.
- **[WIP] Knowledge hub:** Four static articles about histamine that name their sources. Drafts, pending human accuracy review.
- **Admin panel:** Where an admin writes, edits and approves the safe meals. Only admins have accounts.
- **Bring your own model:** OpenAI, Anthropic, Gemini, OpenRouter, or local Ollama (available only for local builds), switchable per request from the in-app AI settings.

## Table of Contents

- [Background](#background)
- [Stack](#stack)
- [Install](#install)
- [Usage](#usage)
- [Maintainers](#maintainers)
- [Contributing](#contributing)
- [License](#license)

## Background

In my family we are struggling with histamine intolerance on a daily basis. Personally, I always wished for a tool that would suggest a light-on-histamine dish replacement that is close to my given dish by some degree. This app aims to fulfill that wish. Combined with a knowledge base, I wish for people with histamine intolerance to be, at least a little more, free of the headaches it causes when it comes to meal planning.

The issue at hand is that even if we know a dish ingredient is either heavy on histamine, or acts as a liberator or the DAO enzyme blocker, it may be challenging to think of a replacement that would fit into said dish. Not everything blends together nicely, and you cannot possibly remember the hundreds of ingredients that might be harmful to you. Because of these problems, leveraging LLMs might be a perfect solution, using science-based knowledge and curated ingredient list. Of course, given it's a medically grounded issue, critical decisions cannot be made by a model.

## Stack

- **Backend.** FastAPI (async), SQLAlchemy 2, Pydantic v2. Business logic lives in a service layer with no HTTP awareness.
- **AI layer.** LangChain chat models behind one swappable seam. Agents return typed Pydantic results. Prompts are stored as Markdown files.
- **Ingredient matching.** Postgres looks an ingredient up by exact name, then by alias, then by similar spelling (`pg_trgm`).
- **Frontend.** Server-rendered Jinja2 pages with htmx for the interactive steps, served by the FastAPI app.
- **Tracing.** Optional Langfuse tracing of the model calls, set up with the `LANGFUSE_*` values in `.env`.

Using: Python 3.12, FastAPI, SQLAlchemy (async), Alembic, LangChain, Jinja2, htmx, Docker Compose, Postgres 16.

## Install

Requires Docker and [uv](https://docs.astral.sh/uv/).

### Quick start

Install [`just`](https://github.com/casey/just), a small cross-platform command runner (`winget install Casey.Just`, `brew install just`, or `cargo install just`). Then, from a fresh clone:

```bash
just dev
```

That copies `.env`, starts Postgres and waits for it to be healthy, applies migrations, seeds the factual data, then builds and starts the app and follows its logs. Open http://localhost:8000.

Run `just` to list every recipe.

### Manual setup

If you prefer not to install just, or want to run each step yourself:

```bash
cp .env.example .env

# 1. Start Postgres and wait until it is healthy
docker compose up -d --wait db

# 2. Apply the schema and seed the factual data (run from the host)
uv run alembic upgrade head
uv run python -m app.scripts.seed_histamine_db

# 3. Create an admin account (you can skip this if all you want is the dish check)
uv run python -m app.scripts.create_admin --email you@example.com

# 4. Start the app
docker compose up -d --build backend
```

## Usage

Open http://localhost:8000. Pick a provider and paste an API key in the AI settings at the bottom of the page, or run a local Ollama model. The admin panel is at http://localhost:8000/admin.

Run the app natively instead of in Docker (stop the app container first, both use port 8000):

```bash
uv run uvicorn app.main:app --reload
```

After changing a model, author a migration, review it, then apply it:

```bash
uv run alembic revision --autogenerate -m "describe change"
uv run alembic upgrade head
```

## Maintainers

[Rafał Kwiecień](https://github.com/kwiecien-rafal)

## Contributing

Issues and pull requests are welcome. Open an issue to ask a question or propose a change
before sending a large PR.

- Tests are required for any new feature.
- Run `just fmt`, `just lint` and `just test` before committing. The tests need Postgres running (`just db`).
- Use Conventional Commits, for example `feat(agents): add streaming recipe support`.

## License

Code: [MIT](LICENSE) (c) 2026 Rafał Kwiecień

Images: [CC BY 4.0](app/web/static/images/LICENSE.md) (c) 2026 Rafał Kwiecień
