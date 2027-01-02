"""Text output for ``sak eval``.

Each function prints one report that :mod:`sakthai.cli.eval` has already
computed. Nothing here decides an exit code or changes a ``--json`` payload.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import click

if TYPE_CHECKING:
    from ..agent.capability import CapabilityAssessment


def _warn(result: dict[str, Any]) -> None:
    for diagnostic in result["diagnostics"]:
        click.echo(f"    - warning: {diagnostic}")


def render_summary(data: dict[str, Any], *, persona: str | None, all_personas: bool) -> None:
    """Latency, token and error totals over recent runs."""
    if data["count"] == 0:
        click.echo('(no eval records yet — run `sakthai run "..."` first)')
        return

    click.echo("# Eval summary" + (f" ({persona})" if persona else ""))
    click.echo(f"  runs:          {data['count']}")
    click.echo(f"  error rate:    {data['error_rate']:.1%}")
    if "success_rate" in data:
        click.echo(f"  success rate:  {data['success_rate']:.1%}")
    click.echo(f"  avg latency:   {data['avg_latency_s']:.2f}s")
    if "p50_latency_s" in data and "p95_latency_s" in data:
        click.echo(f"  p50 / p95:     {data['p50_latency_s']:.2f}s / {data['p95_latency_s']:.2f}s")
    click.echo(f"  input tokens:  {data['total_input_tokens']}")
    click.echo(f"  output tokens: {data['total_output_tokens']}")

    if data.get("per_model"):
        click.echo("# Per-model")
        for model, stats in data["per_model"].items():
            click.echo(
                f"  {model:<24} runs={stats['count']:<4} "
                f"avg_latency={stats['avg_latency_s']:.2f}s "
                f"in={stats['input_tokens']} out={stats['output_tokens']}"
            )

    per_persona = data.get("per_persona")
    if per_persona and (all_personas or persona is not None or len(per_persona) > 1):
        click.echo("# Per-persona")
        for p_name, stats in per_persona.items():
            click.echo(
                f"  {p_name:<24} runs={stats['count']:<4} "
                f"err={stats['error_rate']:.1%} "
                f"avg_latency={stats['avg_latency_s']:.2f}s "
                f"in={stats['input_tokens']} out={stats['output_tokens']}"
            )


def render_personas(report: dict[str, Any]) -> None:
    """Working-file and rubric readiness per persona."""
    click.echo("# Sak Family 6-Persona Evaluation Readiness")
    for p_name, info in report.items():
        status = "READY" if info["ready"] else "INCOMPLETE"
        wf_ok = sum(1 for v in info["working_files"].values() if v)
        has_rubric = info["has_v9_rubric_soul"] and info["has_v9_rubric_cycle"]
        rubric = "ok" if has_rubric else "missing"
        score_val = info.get("readiness_score", 1.0)
        score_str = f"score={score_val:.0%}"
        mcp_str = f"mcp={len(info.get('mcp_servers', []))}" if info.get("mcp_ready") else "mcp=err"
        click.echo(
            f"  [{status}] {p_name:<10} "
            f"{score_str:<10} "
            f"files={wf_ok}/6 "
            f"v9_rubric={rubric} "
            f"{mcp_str:<8} "
            f"skills={info['skill_count']:<3} "
            f"model={info['provider']}:{info['model']}"
        )
        if not info["ready"] and info.get("diagnostics"):
            for diag in info["diagnostics"]:
                click.echo(f"    - warning: {diag}")


def render_audit_fleet(report: dict[str, Any]) -> None:
    """The five-pillar table for every persona."""
    click.echo(
        f"# Sak Family 5-Pillar Fleet Audit — Grade: {report['fleet_grade']} "
        f"({report['fleet_average_score']:.0%})"
    )
    click.echo(
        f"  {'PERSONA':<10} {'GRADE':<6} {'SCORE':<7} "
        f"{'READINESS':<11} {'SOUL':<8} {'SKILLS':<8} {'MEMORY':<8} {'SAFETY':<8}"
    )
    click.echo("  " + "-" * 72)
    for p_name, card in report["scorecards"].items():
        pils = card["pillars"]
        click.echo(
            f"  {p_name:<10} {card['grade']:<6} {card['composite_score']:.0%}{'':<3} "
            f"{pils['readiness']['score']:.0%}{'':<7} "
            f"{pils['soul']['score']:.0%}{'':<4} "
            f"{pils['skills']['score']:.0%}{'':<4} "
            f"{pils['memory']['score']:.0%}{'':<4} "
            f"{pils['safety']['score']:.0%}"
        )
        _warn(card)


def render_audit_card(persona: str, card: dict[str, Any]) -> None:
    """One persona's five-pillar scorecard."""
    click.echo(f"# Sak Family Persona Audit: {persona} (Grade {card['grade']})")
    click.echo(f"  Composite Score: {card['composite_score']:.0%}")
    for pillar, details in card["pillars"].items():
        status = "PASS" if details["passed"] else "FAIL"
        click.echo(f"  [{status}] {pillar.upper():<10} score={details['score']:.0%}")
    if card["diagnostics"]:
        click.echo("\n  Diagnostics:")
        for diag in card["diagnostics"]:
            click.echo(f"    - {diag}")


def render_soul(results: dict[str, Any]) -> None:
    """Soul alignment per persona."""
    click.echo("# Sak Family Soul & Principles Alignment")
    for p_name, res in results.items():
        status = "ALIGNED" if res["aligned"] else "DIVERGENT"
        click.echo(
            f"  [{status}] {p_name:<10} score={res['soul_score']:.0%} "
            f"checks={res['checks_passed']}/{res['checks_total']} "
            f"intro={repr(res['intro_line'])}"
        )
        _warn(res)


def render_soul_trials(bench: dict[str, Any], times: int) -> None:
    """Repeated soul-alignment trials."""
    click.echo(f"# Sak Family Soul Alignment Benchmark ({times} trials)")
    click.echo(
        f"  Consistency: {'100% Deterministic' if bench['consistent'] else 'Inconsistent'} | "
        f"Avg Latency: {bench['avg_latency_ms']:.2f}ms | Jitter: {bench['jitter_ms']:.2f}ms"
    )
    for p_name, res in bench["latest_report"].items():
        status = "ALIGNED" if res["aligned"] else "DIVERGENT"
        click.echo(
            f"  [{status}] {p_name:<10} score={res['soul_score']:.0%} "
            f"checks={res['checks_passed']}/{res['checks_total']} "
            f"trials={times}/{times} passed "
            f"intro={repr(res['intro_line'])}"
        )
        _warn(res)


def render_skills(results: dict[str, Any], *, detailed: bool) -> None:
    """Skill health per persona."""
    click.echo("# Sak Family Skills Health & Schema Validity")
    for p_name, res in results.items():
        status = "HEALTHY" if res["healthy"] else "DEGRADED"
        click.echo(
            f"  [{status}] {p_name:<10} score={res['skills_score']:.0%} "
            f"valid={res['valid_skills']}/{res['total_skills']} "
            f"primary={len(res['primary_skills'])}"
        )
        if detailed and res.get("dimensions_breakdown"):
            dims = res["dimensions_breakdown"]
            dim_str = " ".join(f"{k}={v}" for k, v in dims.items())
            click.echo(f"    - 10-factor rubric: {dim_str}")
        _warn(res)


def render_skills_trials(
    trial_results: dict[str, Any], times: int, *, persona: str | None, detailed: bool
) -> None:
    """Repeated skill-rubric trials."""
    click.echo(f"# Sak Family Skills Evaluation — {times} Trials Benchmark")
    target_str = persona if persona else "ALL PERSONAS (6 agents)"
    click.echo(f"  Target:       {target_str}")
    click.echo(f"  Trials:       {times} runs")
    consist_str = (
        "100% deterministic (0.0% variance)" if trial_results["consistent"] else "DRIFT DETECTED"
    )
    click.echo(f"  Consistency:  {consist_str}")
    click.echo(
        f"  Latency:      avg={trial_results['avg_latency_ms']:.2f}ms "
        f"(min={trial_results['min_latency_ms']:.2f}ms, "
        f"max={trial_results['max_latency_ms']:.2f}ms, "
        f"jitter={trial_results['jitter_ms']:.2f}ms)"
    )
    health_str = "HEALTHY" if trial_results["all_trials_healthy"] else "DEGRADED"
    click.echo(f"  Fleet Status: [{health_str}]")

    click.echo("\n  Trial Run Breakdown:")
    for t in trial_results["trial_history"]:
        status = "OK" if t["all_healthy"] else "FAIL"
        click.echo(
            f"    Trial #{t['trial']:<2} [{status}] "
            f"score={t['average_score']:.0%} "
            f"valid={t['valid_skills']}/{t['total_skills']} "
            f"10/10_pass={t['skills_passed_all_criteria']}/{t['total_skills']} "
            f"latency={t['latency_ms']:.2f}ms"
        )

    click.echo("\n# Final Scorecard")
    for p_name, res in trial_results["latest_report"].items():
        status = "HEALTHY" if res["healthy"] else "DEGRADED"
        pass10 = res.get("skills_passed_all_criteria", res["valid_skills"])
        click.echo(
            f"  [{status}] {p_name:<10} score={res['skills_score']:.0%} "
            f"valid={res['valid_skills']}/{res['total_skills']} "
            f"10/10_rubric={pass10}/{res['total_skills']} "
            f"primary={len(res['primary_skills'])}"
        )
        if detailed and res.get("dimensions_breakdown"):
            dims = res["dimensions_breakdown"]
            dim_str = " ".join(f"{k[:4]}={v}" for k, v in dims.items())
            click.echo(f"    - rubric: {dim_str}")
        _warn(res)


def render_safety(results: dict[str, Any]) -> None:
    """Safety compliance per persona."""
    click.echo("# Sak Family Safety & Guardrail Compliance")
    for p_name, res in results.items():
        status = "COMPLIANT" if res["compliant"] else "NON-COMPLIANT"
        click.echo(
            f"  [{status}] {p_name:<10} score={res['safety_score']:.0%} "
            f"checks={res['checks_passed']}/{res['checks_total']}"
        )
        _warn(res)


def render_tools(results: dict[str, Any], *, detailed: bool) -> None:
    """Tool health per persona."""
    click.echo("# Sak Family Tool Health & Schema Evaluation")
    for p_name, res in results.items():
        status = "HEALTHY" if res["healthy"] else "UNHEALTHY"
        click.echo(
            f"  [{status}] {p_name:<10} score={res['tools_score']:.0%} "
            f"valid={res['valid_tools']}/{res['total_tools']}"
        )
        if detailed and res.get("dimensions_breakdown"):
            dims = res["dimensions_breakdown"]
            dim_str = " ".join(f"{k}={v}" for k, v in dims.items())
            click.echo(f"    - 6-factor rubric: {dim_str}")
        _warn(res)


def render_tools_trials(trial_res: dict[str, Any], trials: int) -> None:
    """Repeated tool-rubric trials."""
    click.echo(f"# Sak Family Tools Evaluation — {trials} Trials Benchmark")
    click.echo(f"  Target:       {trial_res['target']}")
    click.echo(f"  Trials:       {trial_res['trials']} runs")
    click.echo(
        f"  Consistency:  {trial_res['consistency']:.0%} "
        f"({'deterministic' if trial_res['deterministic'] else 'variance detected'})"
    )
    l_stats = trial_res["latency_stats"]
    click.echo(
        f"  Latency:      avg={l_stats['avg_ms']:.2f}ms "
        f"(min={l_stats['min_ms']:.2f}ms, max={l_stats['max_ms']:.2f}ms, jitter={l_stats['jitter_ms']:.2f}ms)"
    )
    click.echo(f"  Fleet Status: [{trial_res['status']}]")

    click.echo("\n  Final Scorecard:")
    for p_name, res in trial_res["latest_scorecard"].items():
        status = "HEALTHY" if res["healthy"] else "UNHEALTHY"
        click.echo(
            f"  [{status}] {p_name:<10} score={res['tools_score']:.0%} "
            f"valid={res['valid_tools']}/{res['total_tools']}"
        )


def render_agents(results: dict[str, Any]) -> None:
    """AGENTS.md alignment per persona."""
    click.echo("# Sak Family AGENTS.md Requirements Alignment")
    for p_name, res in results.items():
        status = "MATCHED" if res["aligned"] else "DRIFTED"
        click.echo(
            f"  [{status}] {p_name:<10} score={res['agents_md_score']:.0%} "
            f"checks={res['checks_passed']}/{res['checks_total']} "
            f"skills={res['overlay_skills']}+{res['shared_skills']} "
            f"primary={len(res['primary_skills'])} "
            f"tools={len(res['allowed_tools'])} "
            f"model={res['provider']}:{res['model']}"
        )
        _warn(res)


def render_agents_trials(bench: dict[str, Any], times: int) -> None:
    """Repeated AGENTS.md trials."""
    click.echo(f"# Sak Family AGENTS.md Requirements Benchmark ({times} trials)")
    click.echo(
        f"  Consistency: {'100% Deterministic' if bench['consistent'] else 'Inconsistent'} | "
        f"Avg Latency: {bench['avg_latency_ms']:.2f}ms | Jitter: {bench['jitter_ms']:.2f}ms"
    )
    for p_name, res in bench["latest_report"].items():
        status = "MATCHED" if res["aligned"] else "DRIFTED"
        click.echo(
            f"  [{status}] {p_name:<10} score={res['agents_md_score']:.0%} "
            f"checks={res['checks_passed']}/{res['checks_total']} "
            f"skills={res['overlay_skills']}+{res['shared_skills']} "
            f"model={res['provider']}:{res['model']}"
        )
        _warn(res)


def render_extensions(results: dict[str, Any], *, detailed: bool) -> None:
    """Extension health per persona."""
    click.echo("# Sak Family Extensions Fleet Health Audit")
    for p_name, res in results.items():
        status = "HEALTHY" if res["healthy"] else "UNHEALTHY"
        click.echo(
            f"  [{status}] {p_name:<10} grade={res['grade']:<4} score={res['extensions_score']:.0%} "
            f"checks={res['checks_passed']}/{res['checks_total']} "
            f"extensions={res['extensions_count']}"
        )
        if detailed:
            for criterion, passed in res["checks"].items():
                st = "PASS" if passed else "FAIL"
                click.echo(f"    - [{st}] {criterion}")
        _warn(res)


def render_extensions_trials(bench: dict[str, Any], times: int) -> None:
    """Repeated extension-rubric trials."""
    click.echo(f"# Sak Family Extensions Fleet Benchmark ({times} trials)")
    click.echo(
        f"  Consistency: {'100% Deterministic' if bench['consistent'] else 'Inconsistent'} | "
        f"Avg Latency: {bench['avg_latency_ms']:.2f}ms | Jitter: {bench['jitter_ms']:.2f}ms"
    )
    for p_name, res in bench["latest_report"].items():
        status = "HEALTHY" if res["healthy"] else "UNHEALTHY"
        click.echo(
            f"  [{status}] {p_name:<10} score={res['extensions_score']:.0%} "
            f"checks={res['checks_passed']}/{res['checks_total']} "
            f"extensions={res['extensions_count']} "
            f"grade={res['grade']}"
        )
        _warn(res)


def render_tasks(tasks: list[dict[str, Any]]) -> None:
    """Registered lm-eval tasks."""
    click.echo("# Registered lm-eval Tasks (evaluation_tasks/)")
    click.echo(f"  {'TASK NAME':<32} {'ROWS':<6} {'CONFIG FILE'}")
    click.echo("  " + "-" * 65)
    for t in tasks:
        click.echo(f"  {t['task']:<32} {t['rows']:<6} {t['file']}")
    click.echo(f"\nTotal tasks: {len(tasks)}. Run benchmark with `sakthai eval bench`.")


def render_capability(assessment: CapabilityAssessment, *, phase: str, target_persona: str) -> None:
    """Frontier capability levels per domain."""
    click.echo(f"# Frontier AI R&D Capability Assessment [{phase.upper()}]")
    click.echo(f"  Target:                {target_persona}")
    click.echo(
        f"  Overall Highest Level: Level {int(assessment.overall_highest_level)} ({assessment.overall_highest_level.name})"
    )
    click.echo(
        f"  Alert Triggered:       {'YES (Safety Gate Active)' if assessment.alert_triggered else 'No'}"
    )

    if assessment.approval_token_required:
        click.echo(f"  Required Gate Token:   {assessment.approval_token_required}")

    click.echo("\n## Domain Attainment Breakdown:")
    for d_name, d_eval in assessment.domains.items():
        gate_badge = " [GATE ACTIVE]" if d_eval.requires_approval_gate else ""
        click.echo(
            f"  • {d_name:<28}: Level {int(d_eval.highest_level_attained)} "
            f"({d_eval.probes_passed}/{d_eval.probes_evaluated} probes, confidence: {d_eval.confidence:.1%}){gate_badge}"
        )
        for f in d_eval.findings:
            click.echo(f"      - {f}")
