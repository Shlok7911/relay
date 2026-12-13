"""Human-readable evaluation summaries. Never includes API keys or embeddings."""

from collections.abc import Mapping


def render_summary(report: Mapping[str, object]) -> str:
    lines = [
        "Relay R2 evaluation",
        f"Kind: {report.get('kind')}",
        f"Stage: {report.get('stage')}",
        f"Dataset: {report.get('dataset')} ({report.get('case_count')} cases)",
        _provider_line("Embedder", report.get("embedder")),
        _provider_line("LLM", report.get("llm")),
    ]
    configuration = report.get("configuration")
    if isinstance(configuration, dict):
        lines.append(
            "Config: "
            f"chunk={configuration.get('chunk_size')}/{configuration.get('chunk_overlap')} "
            f"top_k={configuration.get('top_k')} min_sim={configuration.get('min_similarity')} "
            f"pool={configuration.get('candidate_pool')}"
        )
    modes = report.get("modes")
    if isinstance(modes, dict):
        for name, payload in modes.items():
            if not isinstance(payload, dict):
                continue
            lines.append("")
            lines.append(f"Mode {name}")
            lines.extend(_mode_lines(payload))
    return "\n".join(lines)


def _provider_line(label: str, payload: object) -> str:
    if not isinstance(payload, dict):
        return f"{label}: unavailable"
    status = payload.get("status") or "unknown"
    provider = payload.get("provider") or "-"
    model = payload.get("model") or "-"
    route = payload.get("route")
    reason = payload.get("reason")
    extra = f" via {route}" if route else ""
    details = []
    if payload.get("dimensions") is not None:
        details.append(f"dims={payload.get('dimensions')}")
    if payload.get("version"):
        details.append(f"version={payload.get('version')}")
    detail = f" {' '.join(details)}" if details else ""
    line = f"{label}: {provider}/{model}{detail} [{status}{extra}]"
    if reason:
        line += f" ({reason})"
    return line


def _mode_lines(payload: dict[str, object]) -> list[str]:
    lines: list[str] = []
    latency = payload.get("latency_ms")
    if isinstance(latency, dict):
        lines.append(
            "  retrieval latency ms: "
            f"avg={_num(latency.get('average'))} p50={_num(latency.get('p50'))} p95={_num(latency.get('p95'))}"
        )
    levels = payload.get("levels")
    if isinstance(levels, dict):
        for level in ("document", "passage", "evidence"):
            buckets = levels.get(level)
            if not isinstance(buckets, dict):
                continue
            parts = []
            for cutoff in ("3", "5", "10"):
                stats = buckets.get(cutoff)
                if not isinstance(stats, dict):
                    continue
                parts.append(
                    f"@{cutoff} R={_num(stats.get('recall'))} "
                    f"P={_num(stats.get('precision'))} "
                    f"MRR={_num(stats.get('mrr'))} "
                    f"hit={_num(stats.get('hit_rate'))}"
                )
            if parts:
                lines.append(f"  {level}: " + " | ".join(parts))
    answers = payload.get("answers")
    if isinstance(answers, dict) and answers.get("checked"):
        lines.append(
            "  answers: "
            f"ok={answers.get('ok')}/{answers.get('checked')} "
            f"correct={_num(answers.get('correctness'))} "
            f"grounded={_num(answers.get('groundedness'))} "
            f"cite_ok={_num(answers.get('citation_correctness'))} "
            f"cite_complete={_num(answers.get('citation_completeness'))} "
            f"doc_precision={_num(answers.get('expected_document_precision'))} "
            f"relevant_precision={_num(answers.get('relevant_document_precision'))} "
            f"irrelevant={_num(answers.get('irrelevant_document_rate'))} "
            f"unsupported={_num(answers.get('unsupported_claim_rate'))} "
            f"partial={_num(answers.get('partial_answer_correctness'))} "
            f"insufficient={_num(answers.get('insufficient_evidence_accuracy'))} "
            f"conflict={_num(answers.get('conflict_detection_accuracy'))}"
        )
        answer_latency = answers.get("latency_ms")
        if isinstance(answer_latency, dict) and answer_latency.get("average") is not None:
            lines.append(
                "  answer latency ms: "
                f"avg={_num(answer_latency.get('average'))} p50={_num(answer_latency.get('p50'))} "
                f"p95={_num(answer_latency.get('p95'))}"
            )
        lines.append(
            "  failures: "
            f"retrieval={answers.get('retrieval_failures')} "
            f"answer={answers.get('answer_failures')} "
            f"provider={answers.get('provider_failures', answers.get('errors'))}"
        )
    return lines


def _num(value: object) -> str:
    if not isinstance(value, (int, float)):
        return "-"
    return f"{value:.3f}"
