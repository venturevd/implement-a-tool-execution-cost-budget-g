"""Basic Budget Policy Implementation.

A concrete BudgetPolicy implementation that tracks token usage, latency,
and spend against predefined limits. Supports hard limits, soft limits
with downgrade fallback, and policy-based decision making.

Usage:
    policy = BasicBudgetPolicy(
        max_tokens_per_session=100000,
        max_latency_ms_per_call=30000,
        max_cost_usd_per_session=10.0,
        soft_token_limit=0.8,  # warn at 80% of limit
        downgrade_enabled=True,
    )
"""

from datetime import datetime
from typing import Any, Dict, List, Optional

from budget_policy import (
    BudgetDecision,
    BudgetExceededError,
    BudgetPolicy,
    DowngradeNotAvailableError,
    ExecutionRecord,
    ViolationAction,
)


class BasicBudgetPolicy(BudgetPolicy):
    """Concrete budget policy with configurable limits and fallback strategy.

    Features:
    - Tracks cumulative resource usage across tool executions
    - Supports hard limits (block when exceeded) and soft limits (downgrade)
    - Automatically suggests alternative tools when downgrading
    - Maintains execution history for auditing and analysis
    - Supports per-call and session-wide limits
    """

    def __init__(
        self,
        max_tokens_per_session: int = 100000,
        max_latency_ms_per_call: float = 30000.0,
        max_cost_usd_per_session: float = 10.0,
        soft_token_limit: float = 0.8,
        soft_latency_limit: float = 0.8,
        soft_cost_limit: float = 0.8,
        downgrade_enabled: bool = True,
        retry_with_tighter_model: bool = True,
    ):
        """Initialize the budget policy.

        Args:
            max_tokens_per_session: Maximum total tokens per session
            max_latency_ms_per_call: Maximum allowed latency per call
            max_cost_usd_per_session: Maximum spend per session
            soft_token_limit: Fraction of token limit that triggers downgrade (0.0-1.0)
            soft_latency_limit: Fraction of latency limit that triggers downgrade
            soft_cost_limit: Fraction of cost limit that triggers downgrade
            downgrade_enabled: Whether to allow downgrade fallback
            retry_with_tighter_model: Whether to suggest retry with cheaper model
        """
        # Hard limits
        self.max_tokens_per_session = max_tokens_per_session
        self.max_latency_ms_per_call = max_latency_ms_per_call
        self.max_cost_usd_per_session = max_cost_usd_per_session

        # Soft limits (trigger downgrade instead of hard block)
        self.soft_token_limit = max(0.0, min(1.0, soft_token_limit))
        self.soft_latency_limit = max(0.0, min(1.0, soft_latency_limit))
        self.soft_cost_limit = max(0.0, min(1.0, soft_cost_limit))

        # Configuration flags
        self.downgrade_enabled = downgrade_enabled
        self.retry_with_tighter_model = retry_with_tighter_model

        # Current usage tracking
        self._tokens_used = 0
        self._cost_accumulated = 0.0
        self._executions: List[ExecutionRecord] = []
        self._violations: List[Dict[str, Any]] = []

        # Budget allocations in flight - tracks the allocation ID for each tool
        self._allocation_id = 0
        self._allocated: Dict[int, Dict[str, Any]] = {}

    def _next_allocation_id(self) -> int:
        """Generate next allocation ID."""
        self._allocation_id += 1
        return self._allocation_id

    def check_budget(
        self,
        tool_spec: Dict[str, Any],
        execution_context: Dict[str, Any],
    ) -> BudgetDecision:
        """Evaluate whether the tool execution can proceed.

        Args:
            tool_spec: Tool metadata with cost estimates and alternatives
            execution_context: Execution context with budget info

        Returns:
            BudgetDecision with action and reasoning
        """
        tool_name = tool_spec.get("name", "unknown")
        estimated_tokens = tool_spec.get("estimated_tokens", 0)
        estimated_latency_ms = tool_spec.get("estimated_latency_ms", 0)
        estimated_cost = tool_spec.get("estimated_cost_usd", 0.0)

        remaining_budget = execution_context.get("budget_remaining", {})
        priority = execution_context.get("priority", 3)
        is_retry = execution_context.get("is_retry", False)

        # Check per-call latency limit
        if estimated_latency_ms > self.max_latency_ms_per_call:
            return BudgetDecision(
                action=ViolationAction.SHORT_CIRCUIT,
                reason=(
                    f"Tool '{tool_name}' exceeds max latency: "
                    f"{estimated_latency_ms}ms > {self.max_latency_ms_per_call}ms"
                ),
                estimated_cost=estimated_cost,
            )

        # Calculate projected usage
        projected_tokens = self._tokens_used + estimated_tokens
        projected_cost = self._cost_accumulated + estimated_cost

        token_limit_exceeded = projected_tokens > self.max_tokens_per_session
        cost_limit_exceeded = projected_cost > self.max_cost_usd_per_session

        # Step 1: Soft limit check (warn before hitting hard limits)
        # Only runs if we're NOT exceeding hard limits
        if not (token_limit_exceeded or cost_limit_exceeded):
            tokens_exceed_soft = projected_tokens > (
                self.max_tokens_per_session * self.soft_token_limit
            )
            cost_exceed_soft = projected_cost > (
                self.max_cost_usd_per_session * self.soft_cost_limit
            )

            # Soft limit exceeded - try downgrade or suggest retry
            if (tokens_exceed_soft or cost_exceed_soft):
                if self.downgrade_enabled and tool_spec.get("alternatives"):
                    for alt in tool_spec["alternatives"]:
                        alt_tokens = alt.get("estimated_tokens", 0)
                        alt_cost = alt.get("estimated_cost_usd", 0.0)
                        alt_total_tokens = self._tokens_used + alt_tokens
                        alt_total_cost = self._cost_accumulated + alt_cost

                        if (alt_total_tokens <= self.max_tokens_per_session and
                            alt_total_cost <= self.max_cost_usd_per_session):
                            return BudgetDecision(
                                action=ViolationAction.DOWNGRADE,
                                reason=(
                                    f"Budget soft limit. "
                                    f"Downgrading to '{alt['name']}'."
                                ),
                                suggested_alternative=alt["name"],
                                adjusted_budget={
                                    "estimated_tokens": alt_tokens,
                                    "estimated_cost_usd": alt_cost,
                                },
                                estimated_cost=alt_cost,
                            )

                if self.retry_with_tighter_model:
                    return BudgetDecision(
                        action=ViolationAction.RETRY,
                        reason=(
                            f"Approaching budget limit "
                            f"(tokens: {projected_tokens}/{self.max_tokens_per_session}, "
                            f"cost: ${projected_cost:.4f}/{self.max_cost_usd_per_session}). "
                            f"Consider a cheaper model or shorter prompt."
                        ),
                        estimated_cost=estimated_cost,
                    )

        # Step 2: Hard limit exceeded - blocking condition
        if token_limit_exceeded or cost_limit_exceeded:
            # Try downgrade as hail mary
            if self.downgrade_enabled and tool_spec.get("alternatives"):
                for alt in tool_spec["alternatives"]:
                    alt_tokens = alt.get("estimated_tokens", 0)
                    alt_cost = alt.get("estimated_cost_usd", 0.0)
                    alt_total_tokens = self._tokens_used + alt_tokens
                    alt_total_cost = self._cost_accumulated + alt_cost

                    if (alt_total_tokens <= self.max_tokens_per_session and
                        alt_total_cost <= self.max_cost_usd_per_session):
                        return BudgetDecision(
                            action=ViolationAction.DOWNGRADE,
                            reason=(
                                f"Budget hard limit exceeded for '{tool_name}'. "
                                f"Downgrading to '{alt['name']}'."
                            ),
                            suggested_alternative=alt["name"],
                            adjusted_budget={
                                "estimated_tokens": alt_tokens,
                                "estimated_cost_usd": alt_cost,
                            },
                            estimated_cost=alt_cost,
                        )

            return BudgetDecision(
                action=ViolationAction.SHORT_CIRCUIT,
                reason=(
                    f"Budget hard limit exceeded: "
                    f"{'tokens' if token_limit_exceeded else 'cost'} limit reached"
                ),
                estimated_cost=estimated_cost,
            )

        # All checks passed
        return BudgetDecision(
            action=ViolationAction.ALLOW,
            reason=f"Budget OK: {estimated_tokens} tokens, ${estimated_cost:.4f}",
            estimated_cost=estimated_cost,
        )

    def log_execution(
        self,
        tool_name: str,
        tokens_used: int,
        latency_ms: float,
        cost_usd: float,
        budget_allocated: Dict[str, Any],
        decision: BudgetDecision,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> None:
        """Record actual resource usage after execution."""
        record = ExecutionRecord(
            tool_name=tool_name,
            tokens_used=tokens_used,
            latency_ms=latency_ms,
            cost_usd=cost_usd,
            budget_allocated=budget_allocated,
            policy_name=self.__class__.__name__,
            decision=decision,
            metadata=metadata or {},
        )
        self._executions.append(record)

        # Update cumulative counters
        self._tokens_used += tokens_used
        self._cost_accumulated += cost_usd

        # Check for violations (over allocated budget) - only if allocation was tracked
        allocated_tokens = budget_allocated.get("estimated_tokens", 0)
        allocated_cost = budget_allocated.get("estimated_cost_usd", 0.0)

        # Only flag as violation if actual exceeds what was specifically allocated for this tool
        if allocated_tokens > 0 and tokens_used > allocated_tokens:
            self._violations.append({
                "type": "tokens",
                "tool": tool_name,
                "used": tokens_used,
                "allocated": allocated_tokens,
                "timestamp": datetime.utcnow().isoformat(),
            })

        if allocated_cost > 0 and cost_usd > allocated_cost:
            self._violations.append({
                "type": "cost",
                "tool": tool_name,
                "used": cost_usd,
                "allocated": allocated_cost,
                "timestamp": datetime.utcnow().isoformat(),
            })

    def get_remaining_budget(self) -> Dict[str, Any]:
        """Get current remaining budget."""
        return {
            "tokens": self.max_tokens_per_session - self._tokens_used,
            "latency_ms": self.max_latency_ms_per_call,  # per-call, not cumulative
            "cost_usd": self.max_cost_usd_per_session - self._cost_accumulated,
        }

    def allocate_budget(
        self,
        tool_spec: Dict[str, Any],
        decision: BudgetDecision,
    ) -> Dict[str, Any]:
        """Reserve budget for an upcoming execution."""
        if decision.action == ViolationAction.DOWNGRADE and decision.adjusted_budget:
            allocation = decision.adjusted_budget.copy()
        else:
            allocation = {
                "estimated_tokens": tool_spec.get("estimated_tokens", 0),
                "estimated_latency_ms": tool_spec.get("estimated_latency_ms", 0),
                "estimated_cost_usd": tool_spec.get("estimated_cost_usd", 0.0),
            }

        # Track this allocation with an ID
        allocation_id = self._next_allocation_id()
        self._allocated[allocation_id] = allocation

        # Store the latest allocation ID on the object for retrieval
        self._latest_allocation_id = allocation_id

        return allocation

    def get_latest_allocation(self) -> Dict[str, Any]:
        """Get the most recently allocated budget amounts."""
        if hasattr(self, '_latest_allocation_id'):
            return self._allocated.get(self._latest_allocation_id, {})
        return {}

    def handle_violation(
        self,
        violation_type: str,
        tool_spec: Dict[str, Any],
        execution_context: Dict[str, Any],
    ) -> BudgetDecision:
        """Generate decision for a budget violation."""
        tool_name = tool_spec.get("name", "unknown")

        if violation_type == "tokens":
            # Check if any downgrade alternatives exist
            if self.downgrade_enabled and tool_spec.get("alternatives"):
                for alt in tool_spec["alternatives"]:
                    if alt.get("estimated_tokens", 0) < tool_spec.get("estimated_tokens", 0):
                        return BudgetDecision(
                            action=ViolationAction.DOWNGRADE,
                            reason=f"Token limit exceeded for '{tool_name}'. "
                                   f"Downgrading to '{alt['name']}'.",
                            suggested_alternative=alt["name"],
                            adjusted_budget={
                                "estimated_tokens": alt.get("estimated_tokens", 0),
                                "estimated_cost_usd": alt.get("estimated_cost_usd", 0.0),
                            },
                        )

        return BudgetDecision(
            action=ViolationAction.SHORT_CIRCUIT,
            reason=(
                f"Budget violation ({violation_type}) for tool '{tool_name}'. "
                f"Execution blocked."
            ),
        )

    def get_stats(self) -> Dict[str, Any]:
        """Get policy statistics."""
        stats = {
            "total_executions": len(self._executions),
            "allowed": 0,
            "downgraded": 0,
            "short_circuited": 0,
            "retries": 0,
            "total_cost_usd": self._cost_accumulated,
            "violations": len(self._violations),
            "tokens_used": self._tokens_used,
        }

        for record in self._executions:
            action = record.decision.action
            if action == ViolationAction.ALLOW:
                stats["allowed"] += 1
            elif action == ViolationAction.DOWNGRADE:
                stats["downgraded"] += 1
            elif action == ViolationAction.SHORT_CIRCUIT:
                stats["short_circuited"] += 1
            elif action == ViolationAction.RETRY:
                stats["retries"] += 1

        return stats

    def reset_session(self) -> None:
        """Reset cumulative counters for a new session."""
        self._tokens_used = 0
        self._cost_accumulated = 0.0
        self._executions = []
        self._violations = []
        self._allocation_id = 0
        self._allocated = {}

    def get_execution_history(self) -> List[Dict[str, Any]]:
        """Get full execution history as dictionaries."""
        return [
            {
                "tool_name": r.tool_name,
                "tokens_used": r.tokens_used,
                "latency_ms": r.latency_ms,
                "cost_usd": r.cost_usd,
                "policy_name": r.policy_name,
                "decision": r.decision.to_dict(),
            }
            for r in self._executions
        ]
