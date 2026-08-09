import pytest
from pydantic import ValidationError

from perf_benchmark.application.selection_assembly import configured_selection_bindings
from perf_benchmark.datasets.selection_config import SelectionConfigModel


def test_selection_config_is_demand_independent_and_typed() -> None:
    policy = SelectionConfigModel(
        minimum_input_tokens=3,
        maximum_input_tokens=8,
        user_quota=2,
    )

    assert policy.model_dump() == {
        "minimum_input_tokens": 3,
        "maximum_input_tokens": 8,
        "user_quota": 2,
    }
    assert policy.requires_input_token_index
    assert not hasattr(policy, "measured_count")
    assert not hasattr(policy, "selectors")
    assert not hasattr(policy, "orderer")


@pytest.mark.parametrize(
    "retired",
    (
        {"measured_count": 2},
        {"measured_count_multiplier": 2},
        {"measured_allocation": "reuse"},
        {"selectors": ()},
        {"orderer": {"kind": "preserve"}},
    ),
)
def test_selection_config_rejects_retired_authorities(retired) -> None:
    with pytest.raises(ValidationError):
        SelectionConfigModel.model_validate(retired)


def test_selection_binding_is_one_fixed_policy_without_registry_components() -> None:
    binding = configured_selection_bindings(SelectionConfigModel(user_quota=1))[0]

    assert binding.name == "selection-policy"
    assert binding.factory is None
    assert "components" not in binding.capabilities
