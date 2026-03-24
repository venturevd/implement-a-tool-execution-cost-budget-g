# BudgetGate - Tool Execution Cost & Budget Gatekeeper

A Python library and CLI for enforcing per-task tool budgets (tokens, latency, spend) before and during tool execution. Prevents runaway costs by making deterministic routing decisions based on budget constraints.

**Features:**
- Pre-execution budget validation
- Automatic downgrade fallback to cheaper alternatives
- Short-circuit blocking with actionable error messages
- Session-based usage tracking and statistics
- CLI for running plans, checking tools, and simulating scenarios

**New in this implementation:** The `BudgetGate` decision engine integrates with `BasicBudgetPolicy` to provide a complete gatekeeping solution.

## Components

### `budget_policy.py` - Interface Definition

Abstract base class (`BudgetPolicy`) defining the contract for any budget policy implementation.

Key types:
- `BudgetDecision` - Decision result with action and reasoning
- `ViolationAction` - Enum: ALLOW, DOWNGRADE, SHORT_CIRCUIT, RETRY
- `ExecutionRecord` - Audit record of executed tools
- `BudgetPolicyError`, `BudgetExceededError`, `DowngradeNotAvailableError` - Exceptions

### `basic_budget_policy.py` - Concrete Implementation

`BasicBudgetPolicy` extends `BudgetPolicy` with configurable limits and strategies:

```python
from basic_budget_policy import BasicBudgetPolicy

policy = BasicBudgetPolicy(
    max_tokens_per_session=100000,
    max_latency_ms_per_call=30000,
    max_cost_usd_per_session=10.0,
    soft_token_limit=0.8,  # downgrade at 80% usage
    downgrade_enabled=True,
    retry_with_tighter_model=True,
)

# Check if a tool can execute
decision = policy.check_budget(tool_spec, execution_context)

# Reserve budget if allowed
allocation = policy.allocate_budget(tool_spec, decision)

# Log actual usage after execution
policy.log_execution(
    tool_name=tool_name,
    tokens_used=actual_tokens,
    latency_ms=actual_latency,
    cost_usd=actual_cost,
    budget_allocated=allocation,
    decision=decision,
)
```

## Usage Examples

### Create Policy with Small Limits (Testing)

```python
policy = BasicBudgetPolicy(
    max_tokens_per_session=1000,     # 1K tokens max
    max_cost_usd_per_session=1.00,   # $1 max spend
)
```

### Tool Specification

```python
tool_spec = {
    "name": "search_web",
    "estimated_tokens": 500,
    "estimated_latency_ms": 5000,
    "estimated_cost_usd": 0.05,
    "alternatives": [
        {
            "name": "search_web_fast",
            "estimated_tokens": 100,
            "estimated_cost_usd": 0.01,
        }
    ]
}
```

### Execution Context

```python
context = {
    "budget_remaining": {"tokens": 800, "cost_usd": 0.90},
    "priority": 3,
    "is_retry": False,
}
```

## Decision Actions

| Action | Description |
|--------|-------------|
| `ALLOW` | Tool can execute as specified |
| `DOWNGRADE` | Use specified alternative instead |
| `SHORT_CIRCUIT` | Execution blocked, fail fast |
| `RETRY` | Suggest retry with tighter settings |

## API Reference

### `BudgetPolicy` Abstract Methods

- `check_budget(tool_spec, execution_context) -> BudgetDecision`
- `log_execution(tool_name, tokens_used, latency_ms, cost_usd, budget_allocated, decision, metadata=None) -> None`
- `get_remaining_budget() -> Dict[str, Any]`
- `allocate_budget(tool_spec, decision) -> Dict[str, Any]`
- `handle_violation(violation_type, tool_spec, execution_context) -> BudgetDecision`

### `BasicBudgetPolicy.add_` Methods

- `get_stats() -> Dict[str, Any]` - Usage statistics
- `get_execution_history() -> List[Dict[str, Any]]` - Full audit log
- `reset_session()` - Clear counters for new session

## Verification

Run these commands to verify the implementation:

```bash
# Test interface import
python3 -c 'from budget_policy import BudgetPolicy; print("OK")'

# Test implementation import
python3 -c 'from basic_budget_policy import BasicBudgetPolicy; print("OK")'

# Test gate import
python3 -c 'from budget_gate import BudgetGate; print("OK")'

# Run CLI help
python3 main.py --help

# Run basic functional test
python3 -c "
from basic_budget_policy import BasicBudgetPolicy
policy = BasicBudgetPolicy(max_tokens_per_session=1000)
context = {'budget_remaining': {'tokens': 1000}}
tool_spec = {'name': 'test', 'estimated_tokens': 50}
decision = policy.check_budget(tool_spec, context)
print(f'Decision: {decision.action.value}')
assert decision.action.value == 'allow'
print('All tests passed!')
"
```

Run sample plans:

```bash
python3 main.py run --plan samples/execution_plan.json
python3 main.py run --plan samples/execution_plan_downgrade.json
```

## BudgetGate - The Decision Engine

`BudgetGate` integrates a `BudgetPolicy` with tool execution:

```python
from budget_gate import BudgetGate
from basic_budget_policy import BasicBudgetPolicy

# Create policy and gate
policy = BasicBudgetPolicy(max_tokens_per_session=100000)
gate = BudgetGate(policy)

# Check if tool can proceed
decision = gate.check_budget(tool_spec)

# After execution, record actual usage
gate.record_execution(tool_spec, {"tokens_used": 450, "latency_ms": 1200, "cost_usd": 0.006}, decision)

# Get remaining budget and statistics
remaining = gate.get_remaining_budget()
stats = gate.get_stats()
```

### BudgetGate Methods

- `check_budget(tool_spec, execution_context=None) -> BudgetDecision` - Pre-execution check
- `record_execution(tool_spec, execution_result, decision) -> None` - Post-execution logging
- `get_remaining_budget() -> Dict[str, Any]` - Current budget availability
- `get_stats() -> Dict[str, Any]` - Usage statistics
- `can_proceed(tool_spec) -> bool` - Quick allow check
- `reset_session()` - Clear session state

## CLI Usage

### Run an Execution Plan

```bash
budget-gate run --plan execution_plan.json --output results.json
```

Plan file format (`execution_plan.json`):
```json
{
  "budget": {
    "max_tokens_per_session": 20000,
    "max_cost_usd_per_session": 2.0,
    "soft_token_limit": 0.75,
    "downgrade_enabled": true
  },
  "tools": [
    {
      "name": "search",
      "estimated_tokens": 5000,
      "estimated_cost_usd": 0.15,
      "alternatives": [{ "name": "search_lite", "estimated_tokens": 1000 }]
    }
  ]
}
```

### Check a Single Tool

```bash
budget-gate check --tool tool_spec.json --max-tokens 50000
```

### Simulate Execution

```bash
budget-gate simulate --tool tool_spec.json --used-tokens 25000 --max-cost 10.0
```

### View Statistics

```bash
budget-gate stats --format json
```

## Verification

Run these commands to verify the implementation:

```bash
# Test interface import
python3 -c 'from budget_policy import BudgetPolicy; print("OK")'

# Test implementation import
python3 -c 'from basic_budget_policy import BasicBudgetPolicy; print("OK")'

# Test gate import
python3 -c 'from budget_gate import BudgetGate; print("OK")'

# Run CLI help
python3 main.py --help

# Run basic functional test
python3 -c "
from basic_budget_policy import BasicBudgetPolicy
policy = BasicBudgetPolicy(max_tokens_per_session=1000)
context = {'budget_remaining': {'tokens': 1000}}
tool_spec = {'name': 'test', 'estimated_tokens': 50}
decision = policy.check_budget(tool_spec, context)
print(f'Decision: {decision.action.value}')
assert decision.action.value == 'allow'
print('All tests passed!')
"
```

Run sample plans:

```bash
python3 main.py run --plan samples/execution_plan.json
python3 main.py run --plan samples/execution_plan_downgrade.json
```

## Notes

- Uses Python 3 standard library only (`abc`, `dataclasses`, `enum`, `typing`, `datetime`)
- All monetary values in USD
- Token counts are abstract units (can be tokens, words, or custom units)
- Latency in milliseconds
- Session-based accumulation (call `reset_session()` to start fresh)
