---
description: Pre-push security and quality audit of the current branch against main
disable-model-invocation: true
---

Perform a pre-push security and quality audit on the current branch diff against `main` (`git diff main...HEAD`; use `origin/main` if there is no local `main` or it is behind). Include uncommitted changes from `git diff HEAD` and untracked files from `git status`.

For every finding, provide:

1. **Severity:** CRITICAL / HIGH / MEDIUM / LOW
2. **Location:** `file:line`
3. **Issue:** Why it is vulnerable or fragile (reference OWASP/CWE where applicable)
4. **Fix:** Exact patch or refactored code snippet

Check specifically for:

- OWASP Top 10 flaws (injection, broken access control, SSRF, XSS, insecure deserialization, cryptographic failures)
- Leaked secrets or `.env` / credential exposure
- GitHub Actions workflow misconfigurations (missing SHA pins, excessive `GITHUB_TOKEN` scopes, untrusted `pull_request_target` usage)
- Missing error handling, race conditions, N+1 queries, and untested edge cases

Do not edit files yet. Present a prioritized report and ask which findings I want fixed first.
