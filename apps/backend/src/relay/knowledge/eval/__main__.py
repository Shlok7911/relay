"""Evaluate Relay retrieval and answers on the synthetic dataset.

Examples:
  python -m relay.knowledge.eval --ingest --stage retrieval --embedder openrouter --output report.json
  python -m relay.knowledge.eval --workspace-id <uuid> --stage full --output report.json
"""

import argparse
import sys
import tempfile
from pathlib import Path
from uuid import UUID, uuid4

from sqlalchemy.orm import Session

from relay.core.config import Settings
from relay.core.db import get_engine
from relay.knowledge.eval.cases import CORPUS_DIR, DATASET_PATH
from relay.knowledge.eval.providers import resolve_eval_embedder, resolve_eval_generator
from relay.knowledge.eval.runner import MODES, STAGES, export_report, ingest_corpus, run_evaluation
from relay.knowledge.eval.summary import render_summary
from relay.models.tables import Workspace

BACKEND_ROOT = Path(__file__).resolve().parents[4]


def main() -> int:
    parser = argparse.ArgumentParser(description="Evaluate Relay retrieval and grounded answers.")
    parser.add_argument("--workspace-id", help="Existing workspace that already holds the corpus.")
    parser.add_argument("--ingest", action="store_true", help="Create a workspace and ingest the corpus.")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--dataset", type=Path, default=DATASET_PATH)
    parser.add_argument("--corpus", type=Path, default=CORPUS_DIR)
    parser.add_argument("--stage", choices=STAGES, default="full")
    parser.add_argument("--embedder", choices=("auto", "openrouter", "openai", "local", "hash"), default="auto")
    parser.add_argument("--llm", choices=("auto", "openrouter", "openai", "none"), default="auto")
    parser.add_argument("--modes", default=",".join(MODES))
    parser.add_argument("--candidate-pool", type=int, default=None)
    args = parser.parse_args()
    if args.ingest == bool(args.workspace_id):
        print("Pass exactly one of --ingest or --workspace-id.", file=sys.stderr)
        return 2

    settings = _settings()
    embedder, embedder_info = resolve_eval_embedder(settings, requested=args.embedder)
    if embedder is None:
        return _blocked(args, settings, embedder_info, "Live embeddings are blocked")
    embedder, embedder_info = _probe_embedder(embedder, embedder_info)
    if embedder is None:
        return _blocked(args, settings, embedder_info, "Live embeddings are blocked")
    generate_answers = args.stage in {"answer", "full"}
    llm_requested = "none" if not generate_answers else args.llm
    generator, generator_info = resolve_eval_generator(settings, requested=llm_requested)
    if generate_answers and generator is None:
        print(f"Answer generation is blocked: {generator_info.get('reason')}", file=sys.stderr)
        if args.stage == "answer":
            return 3
        print("Continuing with retrieval metrics only. This is not a live answer evaluation.", file=sys.stderr)

    modes = [item.strip() for item in args.modes.split(",") if item.strip()]
    session = Session(get_engine(), autoflush=False, expire_on_commit=False)
    try:
        workspace_id = _workspace(session, args.workspace_id)
        if args.ingest:
            with tempfile.TemporaryDirectory(prefix="relay-eval-") as temp:
                ingest_corpus(
                    session,
                    workspace_id,
                    embedder,
                    settings,
                    directory=args.corpus,
                    temp_root=Path(temp),
                )
                session.commit()
        report = run_evaluation(
            session,
            workspace_id,
            embedder,
            settings=settings,
            dataset=args.dataset,
            modes=modes,
            generator=generator,
            candidate_pool=args.candidate_pool,
            stage=args.stage if generator is not None or not generate_answers else "retrieval",
            embedder_info=embedder_info,
            generator_info=generator_info,
        )
        session.commit()
    except Exception as exc:
        session.rollback()
        print(str(exc), file=sys.stderr)
        return 1
    finally:
        session.close()
    export_report(report, args.output)
    print(render_summary(report))
    print(f"Wrote {args.output}")
    return 0


def _blocked(args, settings: Settings, embedder_info: dict[str, object], prefix: str) -> int:
    from datetime import datetime, timezone

    from relay.knowledge.eval.cases import DATASET_VERSION
    from relay.knowledge.eval.providers import resolve_eval_generator

    reason = str(embedder_info.get("reason") or "Live embeddings are unavailable.")
    print(f"{prefix}: {reason}", file=sys.stderr)
    _, generator_info = resolve_eval_generator(
        settings,
        requested="none" if args.stage == "retrieval" else args.llm,
    )
    if generator_info.get("status") == "live":
        generator_info = {
            **generator_info,
            "status": "configured",
            "reason": "Answer evaluation was not run because live embeddings are blocked.",
        }
    export_report(
        {
            "kind": "blocked",
            "stage": args.stage,
            "dataset": DATASET_VERSION,
            "case_count": 0,
            "embedder": embedder_info,
            "llm": generator_info,
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "reason": reason,
            "modes": {},
            "cases": [],
        },
        args.output,
    )
    print(f"Wrote blocked report {args.output}")
    return 3


def _probe_embedder(embedder, embedder_info: dict[str, object]):
    from relay.knowledge.errors import KnowledgeError

    if embedder_info.get("status") != "live":
        return embedder, embedder_info
    try:
        vector = embedder.embed_query("relay evaluation probe")
    except (KnowledgeError, Exception) as exc:
        reason = str(exc).split("\n")[0][:240]
        return None, {
            "status": "blocked",
            "provider": embedder_info.get("provider"),
            "model": embedder_info.get("model"),
            "route": embedder_info.get("route"),
            "reason": reason,
        }
    expected = embedder_info.get("dimensions")
    if not isinstance(expected, int) or len(vector) != expected:
        returned = len(vector)
        return None, {
            "status": "blocked",
            "provider": embedder_info.get("provider"),
            "model": embedder_info.get("model"),
            "dimensions": returned,
            "version": embedder_info.get("version"),
            "reason": f"The embedding provider returned {returned} dimensions, but {expected} were configured.",
        }
    return embedder, embedder_info


def _settings() -> Settings:
    env_file = BACKEND_ROOT / ".env"
    return Settings(_env_file=env_file if env_file.is_file() else None)


def _workspace(session: Session, workspace_id: str | None) -> UUID:
    if workspace_id:
        return UUID(workspace_id)
    workspace = Workspace(name="Relay R2 evaluation", slug=f"r2-eval-{uuid4().hex[:10]}")
    session.add(workspace)
    session.flush()
    return workspace.id


if __name__ == "__main__":
    raise SystemExit(main())
