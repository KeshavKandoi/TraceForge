"""Generate an external Collector configuration from the checked-in receiver pipeline."""

import argparse
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]


def tail_config(config, *, wait_seconds, capacity, latency_ms, normal_percent, keep_errors):
    if not 1 <= wait_seconds <= 300 or not 1 <= capacity <= 100000:
        raise ValueError("Decision wait or capacity is out of range")
    if not 1 <= latency_ms <= 300000 or not 0 <= normal_percent <= 100:
        raise ValueError("Latency or coverage is out of range")
    policies = []
    if keep_errors:
        policies.append({"name": "errors", "type": "status_code", "status_code": {"status_codes": ["ERROR"]}})
    policies.extend([
        {"name": "slow", "type": "latency", "latency": {"threshold_ms": latency_ms}},
        {"name": "baseline", "type": "probabilistic", "probabilistic": {"sampling_percentage": normal_percent}},
    ])
    config["processors"]["tail_sampling"] = {
        "decision_wait": f"{wait_seconds}s",
        "num_traces": capacity,
        "decision_cache": {"sampled_cache_size": capacity, "non_sampled_cache_size": capacity},
        "policies": policies,
    }
    processors = config["service"]["pipelines"]["traces"]["processors"]
    if "tail_sampling" not in processors:
        processors.insert(processors.index("batch"), "tail_sampling")
    return config


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wait", type=int, default=10)
    parser.add_argument("--capacity", type=int, default=5000)
    parser.add_argument("--latency-ms", type=int, default=1000)
    parser.add_argument("--normal-percent", type=float, default=10)
    parser.add_argument("--keep-errors", action=argparse.BooleanOptionalAction, default=True)
    args = parser.parse_args()
    source = ROOT / "infrastructure/collector/collector.yaml"
    try:
        config = tail_config(yaml.safe_load(source.read_text()), wait_seconds=args.wait,
                             capacity=args.capacity, latency_ms=args.latency_ms,
                             normal_percent=args.normal_percent, keep_errors=args.keep_errors)
    except ValueError as error:
        parser.error(str(error))
    print(yaml.safe_dump(config, sort_keys=False), end="")


if __name__ == "__main__":
    main()
