# Murmur

A personal macOS meeting recorder. Click Record in the menu bar; when the call ends you get an on-device transcript (Me / Them) and an AI-written summary note in Obsidian.

**Status:** M1 (backend: any audio file → vault note) in progress. See [the scope](docs/scope/scope.md) for tickets.

- [PRD](docs/prd.md): what and why
- [SRS](docs/srs.md): requirements
- [SDD](docs/sdd.md): how it works
- [ADR](docs/adr.md): why each big decision went the way it did
- [Coding standards](docs/coding-standards.md)

Backend: `cd backend && uv sync && uv run pytest`
