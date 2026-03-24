"""Budget Policy Interface for Tool Execution Cost Gatekeeping.

This module defines the abstract BudgetPolicy interface that provides
a framework-agnostic contract for enforcing budget constraints on
tool executions.

Usage:
    from budget_policy import BudgetPolicy, BudgetDecision, ViolationAction

    class MyPolicy(BudgetPolicy):
        def check_budget(self, tool_spec, execution_context):
            # implement budget check logic
            pass
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass
from enum import Enum
from typing import Any, Dict, Optional


class ViolationAction(Enum):
    """Actions that can be taken when a budget violation is detected."""
    ALLOW = "allow"           # Execute as planned
    DOWNGRADE = "downgrade"   # Use cheaper alternative
    SHORT_CIRCUIT = "short_circuit"  # Fail fast with structured error
    RETRY = "retry"           # Retry with tighter settings


@dataclass
class BudgetDecision:
    """Decision result from a budget policy check."""
    action: ViolationAction
    reason: str
    suggested_alternative: Optional[str] = None
    adjusted_budget: Optional[Dict[str, Any]] = None
    estimated_cost: Optional[float] = None

    def to_dict(self) -> Dict[str, Any]:
        """Convert decision to dictionary for serialization."""
        return {
            "action": self.action.value,
            "reason": self.reason,
            "suggested_alternative": self.suggested_alternative,
            "adjusted_budget": self.adjusted_budget,
            "estimated_cost": self.estimated_cost,
        }


@dataclass
class ExecutionRecord:
    """Record of a tool execution for audit and learning."""
    tool_name: str
    tokens_used: int
    latency_ms: float
    cost_usd: float
    budget_allocated: Dict[str, Any]
    policy_name: str
    decision: BudgetDecision
    metadata: Dict[str, Any]


class BudgetPolicy(ABC):
    """Abstract base class for budget policies.

    A BudgetPolicy decides whether a tool execution should proceed based
    on available budget, cost estimates, and configured constraints.

    Implement this interface to create custom budget strategies:
    - Hard limits with failures
    - Soft limits with downgrade fallback
    - Adaptive budgets based on usage history
    - Multi-resource quotas (tokens + latency + spend)
    """

    @abstractmethod
    def check_budget(
        self,
        tool_spec: Dict[str, Any],
        execution_context: Dict[str, Any],
    ) -> BudgetDecision:
        """Evaluate whether the tool execution can proceed.

        Args:
            tool_spec: Metadata about the tool including cost estimates,
                      required resources, and available alternatives.
                      Expected keys:
                      - name: tool identifier
                      - estimated_tokens: token cost estimate
                      - estimated_latency_ms: expected latency
                      - estimated_cost_usd: monetary cost
                      - alternatives: list of cheaper alternatives
                      - model: optional model specification
            execution_context: Context about the current execution including:
                              - budget_remaining: remaining budget in each dimension
                              - priority: execution priority (1-5)
                              - is_retry: whether this is a retry attempt
                              - session_id: tracking identifier

        Returns:
            BudgetDecision: The policy decision with action and reasoning.
        """
        pass

    @abstractmethod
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
        """Record the actual resource usage of a tool execution.

        This method is called after tool execution completes, regardless
        of success or failure. Implementations should update internal
        state and emit audit events.

        Args:
            tool_name: Name of the executed tool
            tokens_used: Actual tokens consumed
            latency_ms: Actual execution latency in milliseconds
            cost_usd: Actual monetary cost incurred
            budget_allocated: Budget that was allocated for this execution
            decision: The BudgetDecision that was made before execution
            metadata: Optional additional context (e.g., error info)
        """
        pass

    @abstractmethod
    def get_remaining_budget(self) -> Dict[str, Any]:
        """Get current remaining budget by resource type.

        Returns:
            Dictionary mapping resource types to remaining amounts.
            Common keys: 'tokens', 'latency_ms', 'cost_usd'.
        """
        pass

    @abstractmethod
    def allocate_budget(
        self,
        tool_spec: Dict[str, Any],
        decision: BudgetDecision,
    ) -> Dict[str, Any]:
        """Reserve budget for an upcoming execution.

        Args:
            tool_spec: Tool specification with resource requirements
            decision: The decision that approved this allocation

        Returns:
            Dictionary of allocated amounts by resource type.
        """
        pass

    @abstractmethod
    def handle_violation(
        self,
        violation_type: str,
        tool_spec: Dict[str, Any],
        execution_context: Dict[str, Any],
    ) -> BudgetDecision:
        """Generate decision for a budget violation.

        Called when an execution exceeded its allocated budget. Should
        decide whether to forgive the violation, penalize, or block future
        similar executions.

        Args:
            violation_type: Type of violation ('tokens', 'latency', 'cost')
            tool_spec: Tool specification that caused the violation
            execution_context: Context of the violating execution

        Returns:
            BudgetDecision: Action to take in response to violation.
        """
        pass

    def on_policy_change(self) -> None:
        """Hook called when policy configuration changes.

        Override to reset state or reload configuration.
        """
        pass

    def get_stats(self) -> Dict[str, Any]:
        """Get policy statistics for monitoring.

        Returns:
            Dictionary with policy metrics including:
            - total_executions: count of all executions
            - allowed: count of ALLOW decisions
            - downgraded: count of DOWNGRADE decisions
            - short_circuited: count of SHORT_CIRCUIT decisions
            - retries: count of RETRY decisions
            - total_cost_usd: cumulative cost tracked
            - violations: count of budget violations
        """
        return {
            "total_executions": 0,
            "allowed": 0,
            "downgraded": 0,
            "short_circuited": 0,
            "retries": 0,
            "total_cost_usd": 0.0,
            "violations": 0,
        }


class BudgetPolicyError(Exception):
    """Base exception for budget policy errors."""
    pass


class BudgetExceededError(BudgetPolicyError):
    """Raised when budget allocation fails due to insufficient funds."""

    def __init__(
        self,
        resource_type: str,
        requested: float,
        available: float,
    ):
        self.resource_type = resource_type
        self.requested = requested
        self.available = available
        super().__init__(
            f"Insufficient {resource_type}: requested {requested}, "
            f"available {available}"
        )


class DowngradeNotAvailableError(BudgetPolicyError):
    """Raised when no downgrade alternative exists."""

    def __init__(self, tool_name: str):
        self.tool_name = tool_name
        super().__init__(
            f"No downgrade alternative available for tool '{tool_name}'"
        )
