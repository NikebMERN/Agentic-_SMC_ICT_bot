# Secret scan

Tool: gitleaks 8.21.2 against full git history.

Result: **CLEAN** (0 findings). Bot token and engine credentials are env-only
(`.env` gitignored; Render `sync: false`). No rotation required.

```bash
gitleaks detect --source . --config .gitleaks.toml
```
