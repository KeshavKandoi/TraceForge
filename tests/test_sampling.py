import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from sampling import tail_config


def config(**overrides):
    baseline = yaml.safe_load((ROOT / "infrastructure/collector/collector.yaml").read_text())
    settings = dict(wait_seconds=7, capacity=1000, latency_ms=1000, normal_percent=10, keep_errors=True)
    return tail_config(baseline, **(settings | overrides))


def test_tail_configuration_combines_independent_keep_rules():
    result = config()
    assert result["service"]["pipelines"]["traces"]["processors"][-2:] == ["tail_sampling", "batch"]
    sampling = result["processors"]["tail_sampling"]
    assert sampling["decision_wait"] == "7s"
    assert [policy["type"] for policy in sampling["policies"]] == ["status_code", "latency", "probabilistic"]


@pytest.mark.parametrize("override", [{"normal_percent": 101}, {"capacity": 0}, {"latency_ms": -1},
                                     {"wait_seconds": 301}, {"normal_percent": float("nan")}])
def test_tail_configuration_rejects_invalid_parameters(override):
    with pytest.raises(ValueError):
        config(**override)
