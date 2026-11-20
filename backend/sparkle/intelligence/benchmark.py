"""CLI: python -m sparkle.intelligence.benchmark [--models a,b] [--repeats 3] [--out file.json]

Runs against whatever the configured provider serves (local Ollama by default).
"""

from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path

from sparkle.intelligence.contracts import ModelCategory
from sparkle.intelligence.evaluation import (
    INJECTION_SUITE,
    benchmark_embeddings,
    evaluate_model,
)
from sparkle.intelligence.gateway import IntelligenceGateway


async def main_async(args: argparse.Namespace) -> int:
    gw = IntelligenceGateway()
    await gw.refresh_models()
    wanted = set(args.models.split(",")) if args.models else None
    out: dict = {
        "environment": {"ollama": gw.settings.ollama_base_url},
        "chat": [],
        "embeddings": [],
    }
    for info in gw.list_models():
        if wanted and info.id not in wanted:
            continue
        if not info.available:
            print(f"skip {info.id}: not available locally")
            continue
        if info.categories == [ModelCategory.EMBEDDINGS]:
            out["embeddings"].append(await benchmark_embeddings(gw, info.id, repeats=args.repeats))
            continue
        print(f"evaluating {info.id} ...", flush=True)
        report = await evaluate_model(
            gw, info.id, INJECTION_SUITE if args.suite == "injection" else None, args.repeats
        )
        out["chat"].append(report.to_dict())
        print(json.dumps(report.summary()), flush=True)
    await gw.aclose()
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(json.dumps(out, indent=2), encoding="utf-8")
        print(f"wrote {args.out}")
    return 0


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--models", default="")
    ap.add_argument("--repeats", type=int, default=3)
    ap.add_argument("--out", default="")
    ap.add_argument("--suite", choices=["default", "injection"], default="default")
    raise SystemExit(asyncio.run(main_async(ap.parse_args())))


if __name__ == "__main__":
    main()
