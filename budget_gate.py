"""BudgetGate - The Decision Engine for Tool Execution Budget Control.

BudgetGate integrates a BudgetPolicy with tool execution to make real-time
budget-aware decisions. It pre-validates against budgets, allocates resources,
and tracks actual usage.

Usage:
    from budget_gate import BudgetGate
    from basic_budget_policy import BasicBudgetPolicy

    gate = BudgetGate(policy=BasicBudgetPolicy(max_tokens_per_session=100000))

    # Check if tool can execute
    decision = gate.check_budget(tool_spec, execution_context)

    if decision.action == "allow":
        # Execute the tool
        result = execute_tool(tool_spec)
        # Record actual usage
        gate.record_execution(tool_spec, result, decision)
"""

import json
from typing import Any, Dict, Optional

from budget_policy import BudgetDecision, BudgetPolicy, ExecutionRecord, ViolationAction


class BudgetGate:
    """The decision engine that sits between agents and tool execution.

    BudgetGate responsibilities:
    - Pre-execution: Check budget constraints using policy
    - Allocation: Reserve budget before execution begins
    - Post-execution: Log actual usage and update tracking
    - Query: Provide remaining budget and statistics

    Attributes:
        policy: The BudgetPolicy instance that makes decisions
        _allocation_map: Tracks allocations by tool/execution
    """

    def __init__(self, policy: BudgetPolicy):
        """Initialize the gate with a budget policy.

        Args:
            policy: A BudgetPolicy implementation that defines budget rules
        """
        self.policy = policy
        self._allocation_map: Dict[str, ExecutionRecord] = {}
        self._session_id_counter = 0

    def check_budget(
        self,
        tool_spec: Dict[str, Any],
        execution_context: Optional[Dict[str, Any]] = None,
    ) -> BudgetDecision:
        """Evaluate whether a tool execution can proceed.

        This is the main entry point for pre-execution budget checking.
        It delegates to the policy and returns a structured decision.

        Args:
            tool_spec: Tool metadata with cost estimates
                      Required keys: name, estimated_tokens, estimated_cost_usd
                      Optional: estimated_latency_ms, alternatives
            execution_context: Optional context (budget_remaining, priority, is_retry)

        Returns:
            BudgetDecision: The decision with action and reasoning
        """
        if execution_context is None:
            execution_context = {}

        # Inject remaining budget from policy state
        remaining = self.policy.get_remaining_budget()
        execution_context.setdefault("budget_remaining", remaining)

        # Delegate to policy
        decision = self.policy.check_budget(tool_spec, execution_context)

        # If allowing, allocate the budget now
        if decision.action == ViolationAction.ALLOW:
            self.policy.allocate_budget(tool_spec, decision)

        return decision

    def record_execution(
        self,
        tool_spec: Dict[str, Any],
        execution_result: Dict[str, Any],
        decision: BudgetDecision,
    ) -> None:
        """Log actual resource usage after tool execution.

        Args:
            tool_spec: The tool specification that was executed
            execution_result: Result containing actual usage metrics
                              Expected keys: tokens_used, latency_ms, cost_usd
            decision: The BudgetDecision that was made before execution
        """
        tool_name = tool_spec.get("name", "unknown")
        tokens_used = execution_result.get("tokens_used", 0)
        latency_ms = execution_result.get("latency_ms", 0.0)
        cost_usd = execution_result.get("cost_usd", 0.0)

        # Get the allocation that was made during check_budget
        # Try to get the tracked allocation from the policy
        allocated = {}
        if hasattr(self.policy, 'get_latest_allocation'):
            allocated = self.policy.get_latest_allocation()
        else:
            # Fallback: reconstruct from decision or tool_spec
            if decision.action == ViolationAction.DOWNGRADE and decision.adjusted_budget:
                allocated = decision.adjusted_budget.copy()
            else:
                allocated = {
                    "estimated_tokens": tool_spec.get("estimated_tokens", 0),
                    "estimated_cost_usd": tool_spec.get("estimated_cost_usd", 0.0),
                }

        self.policy.log_execution(
            tool_name=tool_name,
            tokens_used=tokens_used,
            latency_ms=latency_ms,
            cost_usd=cost_usd,
            budget_allocated=allocated,
            decision=decision,
            metadata=execution_result.get("metadata", {}),
        )

    def get_remaining_budget(self) -> Dict[str, Any]:
        """Get current remaining budget across all resource types."""
        return self.policy.get_remaining_budget()

    def get_stats(self) -> Dict[str, Any]:
        """Get execution statistics from the policy."""
        return self.policy.get_stats()

    def can_proceed(self, tool_spec: Dict[str, Any]) -> bool:
        """Quick check if tool can proceed without full decision."""
        decision = self.check_budget(tool_spec)
        return decision.action == ViolationAction.ALLOW

    def get_downgrade_suggestion(
        self,
        tool_spec: Dict[str, Any],
    ) -> Optional[Dict[str, Any]]:
        """Get the best downgrade alternative if budget is tight."""
        decision = self.check_budget(tool_spec)
        if decision.action == ViolationAction.DOWNGRADE:
            return {
                "name": decision.suggested_alternative,
                "adjusted_budget": decision.adjusted_budget,
            }
        return None

    def reset_session(self) -> None:
        """Reset the gate and policy for a fresh session."""
        self.policy.reset_session()
        self._allocation_map.clear()
        self._session_id_counter += 1


class BudgetGateError(Exception):
    """Base exception for budget gate errors."""
    pass


class BudgetGateConfigError(BudgetGateError):
    """Raised when gate configuration is invalid."""
    pass


def load_tool_spec_from_file(path: str) -> Dict[str, Any]:
    """Load a tool specification from a JSON file.

    Args:
        path: Path to JSON file containing tool spec

    Returns:
        Dictionary with tool specification
    """
    with open(path, 'r') as f:
        return json.load(f)


def load_execution_plan_from_file(path: str) -> Dict[str, Any]:
    """Load an execution plan from a JSON file.

    Expected format:
    {
        "budget": {
            "max_tokens_per_session": 100000,
            "max_cost_usd_per_session": 10.0
        },
        "tools": [
            {"name": "tool1", "estimated_tokens": 1000, "estimated_cost_usd": 0.01},
            {"name": "tool2", "estimated_tokens": 5000, "estimated_cost_usd": 0.05}
        ]
    }

    Args:
        path: Path to JSON file containing execution plan

    Returns:
        Dictionary with budget config and tool list
    """
    with open(path, 'r') as f:
        return json.load(f)
