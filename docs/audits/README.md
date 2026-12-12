# Dated Audits

Point-in-time analyses of the House of Sak repository. Each document records
what was true on its measurement date; none of them is a live status report.
The live status lives in [`../../PLAN.md`](../../PLAN.md), the root
[`README.md`](../../README.md), and the `docs/metrics-snapshot.json` snapshot.

## Coverage series

Eight runs of the same analysis, each re-verifying the previous findings and
asking one new question.

| Date | Branch coverage | Uncovered statements | Partial branches |
| :--- | ---: | ---: | ---: |
| [2026-08-26](test-coverage-audit-2026-08-26.md) | 96.018% | 168 | 149 |
| [2026-08-27](test-coverage-audit-2026-08-27.md) | 95.849% | 213 | 170 |
| [2026-08-28](test-coverage-audit-2026-08-28.md) | 95.862% | 213 | 170 |
| [2026-08-31](test-coverage-audit-2026-08-31.md) | 96.211% | 191 | 156 |
| [2026-09-01](test-coverage-audit-2026-09-01.md) | 96.211% | 191 | 156 |
| [2026-12-04](test-coverage-audit-2026-12-04.md) | 96.156% | 485 | 429 |
| [2026-12-05](test-coverage-audit-2026-12-05.md) | 97.106% | 361 | 341 |
| [2026-12-07](test-coverage-audit-2026-12-07.md) | 99.265% | 73 | 128 |

The most recent measurement is **99.27%** branch coverage at `769554d`. The rise
from the 5 Dec round's 97.11% is the coverage work merged since (PRs #49–#52),
not a new test wave. What that round still asked for has since landed: the
dashboard compares its token in constant time, mutation testing runs weekly and
fails on survivors, and the smoke driver runs in CI. What remains open is in the
2026-12-07 round: `apps/` has no coverage floor, `generate_report.py` is
excluded from three gates, twelve modules have no direct test, and mutation
testing still sees 13 modules.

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
| 2026-12-12 | [repo-audit-2026-12-12.md](repo-audit-2026-12-12.md) | Repository health: release stream, attestation, CI |
| 2026-11-19 | [../workflow-dependency-security-audit-2026-11-19.md](../workflow-dependency-security-audit-2026-11-19.md) | Workflow dependency supply chain |
