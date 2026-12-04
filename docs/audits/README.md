# Dated Audits

Point-in-time analyses of the House of Sak repository. Each document records
what was true on its measurement date; none of them is a live status report.
The live status lives in [`../PLAN.md`](../PLAN.md), the root
[`README.md`](../../README.md), and the `docs/metrics-snapshot.json` snapshot.

## Coverage series

Six runs of the same analysis, each re-verifying the previous findings and
asking one new question.

| Date | Branch coverage | Uncovered statements | Partial branches |
| :--- | ---: | ---: | ---: |
| [2026-08-26](test-coverage-audit-2026-08-26.md) | 96.018% | 168 | 149 |
| [2026-08-27](test-coverage-audit-2026-08-27.md) | 95.849% | 213 | 170 |
| [2026-08-28](test-coverage-audit-2026-08-28.md) | 95.862% | 213 | 170 |
| [2026-08-31](test-coverage-audit-2026-08-31.md) | 96.211% | 191 | 156 |
| [2026-09-01](test-coverage-audit-2026-09-01.md) | 96.211% | 191 | 156 |
| [2026-12-04](test-coverage-audit-2026-12-04.md) | 96.156% | 485 | 429 |

The most recent measurement is **96.16%** branch coverage at `10c8313`, and
**97.29%** after merging #17 and that round's tests. The September hermeticity
and home-isolation findings are fixed, and so are the two security opt-in flags
that treated `0`/`false` as on. The standing findings worth carrying forward:
mutation testing still finds surviving mutants in security seams and is not run
by CI, and the 96% discipline still applies only to the core package, not
`apps/`.

## Security series

| Date | Document | Scope |
| :--- | :--- | :--- |
| 2026-07-11 | [security_audit_2026-07-11.md](security_audit_2026-07-11.md) | First hardening round |
| 2026-07-12 | [security_audit_2026-07-12.md](security_audit_2026-07-12.md) | Follow-up round |

## Other

| Date | Document | Scope |
| :--- | :--- | :--- |
| 2026-08-08 | [repo-audit-2026-08-08.md](repo-audit-2026-08-08.md) | Whole-repository audit |
| 2026-11-19 | [../workflow-dependency-security-audit-2026-11-19.md](../workflow-dependency-security-audit-2026-11-19.md) | Workflow dependency supply chain |
