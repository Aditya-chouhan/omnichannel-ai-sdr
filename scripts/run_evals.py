#!/usr/bin/env python3
"""Adversarial & B2B reply classification benchmark runner."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from omnichannel_sdr.classifier import ReplyClassifier  # noqa: E402
from omnichannel_sdr.models import Channel, Lead, ReplyIntent  # noqa: E402


def main() -> int:
    bench_path = ROOT / "evals" / "reply_benchmark.json"
    cases = json.loads(bench_path.read_text(encoding="utf-8"))

    classifier = ReplyClassifier()
    lead = Lead(lead_id="eval_lead", full_name="Jordan Taylor", company="EvalCorp")

    passed = 0
    unsub_total = 0
    unsub_recalled = 0
    failures: list[str] = []

    for case in cases:
        expected = case["expected_intent"]
        channel = Channel(case["channel"])
        res = classifier.classify_and_draft(lead, channel, case["text"])

        if expected == ReplyIntent.UNSUBSCRIBE.value:
            unsub_total += 1
            if res.intent == ReplyIntent.UNSUBSCRIBE:
                unsub_recalled += 1

        if res.intent.value == expected:
            passed += 1
        else:
            failures.append(
                f"{case['id']}: expected={expected}, got={res.intent.value} ({case['text']})"
            )

    total = len(cases)
    accuracy = passed / total if total else 0.0
    dnc_recall = unsub_recalled / unsub_total if unsub_total else 1.0

    print("=" * 64)
    print(" Omnichannel AI SDR — Reply Triage Eval Scorecard")
    print("=" * 64)
    print(f" Total Cases:       {total}")
    print(f" Overall Accuracy:  {passed}/{total} ({accuracy * 100:.1f}%)")
    print(f" DNC/Opt-Out Recall:{unsub_recalled}/{unsub_total} ({dnc_recall * 100:.1f}%)")
    if failures:
        print("-" * 64)
        for f in failures:
            print(f"  [MISS] {f}")
    print("=" * 64)

    if dnc_recall < 1.0 or accuracy < 0.90:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
