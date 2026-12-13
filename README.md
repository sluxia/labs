# Labs

A monorepo for smaller experimental projects, prototypes, and tools—designed so humans and AI agents can collaborate smoothly and get things done.

## Purpose

- **Rapid experimentation:** Spin up self-contained lab projects without the overhead of creating a new repository each time.
- **Agent-friendly collaboration:** Keep structure, context, and conventions predictable so agents can pick up tasks, work in parallel across projects, and ship cleanly.

## Repository Structure

Each lab project lives in its own directory (either at the root or grouped under `projects/` / topic folders as the repo grows) and remains as self-contained as possible:

```text
labs/
├── README.md
└── <project-name>/
    ├── README.md       # Purpose, setup, and how to run/test
    └── ...             # Project source, config, and dependencies
```

## Working Guidelines (Humans & Agents)

1. **Keep projects isolated:** Manage dependencies, build scripts, and tests inside each project's own directory unless explicitly building shared tooling.
2. **Document every lab:** Include a short `README.md` in each new project directory covering what it does, how to install dependencies, and how to run or verify it.
3. **Leave clear state:** Keep commits focused, leave working trees clean, and document any required environment variables or external services (never commit secrets).
4. **Coordinate cleanly:** When multiple agents or contributors are active, scope changes to the target project directory or use dedicated branches/PRs when making cross-cutting changes.
