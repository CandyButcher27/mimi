# mimi-memory

Installs [mimi](https://github.com/CandyButcher27/mimi): project memory for coding agents that keeps only what your code can't tell them.

```bash
npx mimi-memory
```

It asks which agents to install into (Claude Code, Codex, OpenCode, Gemini CLI, Cursor and others). To skip the questions, name them:

```bash
npx mimi-memory -a claude-code -a codex -y
```

If symlinks fail, which is common on Windows, add `--copy`.

Then open your project in the agent and run `/mimi-start` once (`$mimi-start` in Codex).

Needs Node.js 22.20+ and Python 3.11+. This package is only the installer: it runs the [`skills`](https://github.com/vercel-labs/skills) CLI, which fetches the
current mimi skills from GitHub. `npm install mimi-memory` alone does not add the skills to your agents.
