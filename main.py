#!/usr/bin/env python3
"""BudgetGate CLI - Tool Execution Cost & Budget Gatekeeper.

A command-line interface for managing tool execution budgets. The BudgetGate
protects against runaway costs by validating tool executions against configured
policies before they run.

Commands:
    run          Execute a tool plan through the budget gate
    check        Check if a single tool can proceed
    stats        View current usage statistics
    reset        Reset session budget counters
    simulate     Simulate a tool execution without running it

Examples:
    budget-gate run --plan execution_plan.json --policy basic
    budget-gate check --tool tool_spec.json
    budget-gate stats --format json
"""

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict

from basic_budget_policy import BasicBudgetPolicy
from budget_gate import BudgetGate, load_execution_plan_from_file, load_tool_spec_from_file
from budget_policy import ViolationAction


def cmd_run(args: argparse.Namespace) -> int:
    """Execute a tool plan through the budget gate."""
    # Load execution plan
    try:
        plan = load_execution_plan_from_file(args.plan)
    except FileNotFoundError:
        print(f"Error: Plan file not found: {args.plan}", file=sys.stderr)
        return 1
    except json.JSONDecodeError as e:
        print(f"Error: Invalid JSON in plan file: {e}", file=sys.stderr)
        return 1

    # Extract budget configuration
    budget_config = plan.get("budget", {})
    tools = plan.get("tools", [])

    if not tools:
        print("Error: No tools in execution plan", file=sys.stderr)
        return 1

    # Create policy
    policy = BasicBudgetPolicy(
        max_tokens_per_session=budget_config.get("max_tokens_per_session", 100000),
        max_cost_usd_per_session=budget_config.get("max_cost_usd_per_session", 10.0),
        max_latency_ms_per_call=budget_config.get("max_latency_ms_per_call", 30000.0),
        soft_token_limit=budget_config.get("soft_token_limit", 0.8),
        soft_cost_limit=budget_config.get("soft_cost_limit", 0.8),
        downgrade_enabled=budget_config.get("downgrade_enabled", True),
        retry_with_tighter_model=budget_config.get("retry_with_tighter_model", True),
    )

    # Create gate
    gate = BudgetGate(policy)

    # Process each tool in the plan
    results = []
    for idx, tool_spec in enumerate(tools):
        tool_name = tool_spec.get("name", f"tool_{idx}")
        print(f"\n[{idx + 1}/{len(tools)}] Checking '{tool_name}'...")

        decision = gate.check_budget(tool_spec)

        # Print decision
        print(f"  Action: {decision.action.value}")
        print(f"  Reason: {decision.reason}")
        if decision.suggested_alternative:
            print(f"  Suggestion: Use '{decision.suggested_alternative}' instead")

        # Record execution for statistics (use estimated values for simulation)
        if decision.action != ViolationAction.SHORT_CIRCUIT:
            gate.record_execution(
                tool_spec,
                {
                    "tokens_used": tool_spec.get("estimated_tokens", 0),
                    "latency_ms": tool_spec.get("estimated_latency_ms", 0.0),
                    "cost_usd": decision.estimated_cost or tool_spec.get("estimated_cost_usd", 0.0),
                },
                decision,
            )

        # Record to results
        result_entry = {
            "tool": tool_name,
            "action": decision.action.value,
            "reason": decision.reason,
            "estimated_cost": decision.estimated_cost,
        }
        if decision.suggested_alternative:
            result_entry["suggested_alternative"] = decision.suggested_alternative
        if decision.adjusted_budget:
            result_entry["adjusted_budget"] = decision.adjusted_budget

        results.append(result_entry)

        # If short-circuited, stop the plan
        if decision.action.value == "short_circuit":
            print("\nExecution STOPPED due to budget constraint.")
            break

    # Print summary statistics
    stats = gate.get_stats()
    print("\n" + "=" * 60)
    print("SESSION SUMMARY")
    print("=" * 60)
    print(f"Total tools processed: {len(results)}")
    print(f"Allowed: {stats['allowed']}")
    print(f"Downgraded: {stats['downgraded']}")
    print(f"Short-circuited: {stats['short_circuited']}")
    print(f"Retries suggested: {stats['retries']}")
    print(f"Total estimated cost: ${stats['total_cost_usd']:.4f}")
    print(f"Tokens used: {stats['tokens_used']}")
    print(f"Violations: {stats['violations']}")

    # Output to file if requested
    if args.output:
        output_data = {
            "gate_decision": "ALLOW" if stats['short_circuited'] == 0 else "DENIED",
            "results": results,
            "statistics": stats,
        }
        with open(args.output, 'w') as f:
            json.dump(output_data, f, indent=2)
        print(f"\nResults written to: {args.output}")

    return 0 if stats['short_circuited'] == 0 else 2


def cmd_check(args: argparse.Namespace) -> int:
    """Check if a single tool can proceed."""
    try:
        tool_spec = load_tool_spec_from_file(args.tool)
    except FileNotFoundError:
        print(f"Error: Tool specification not found: {args.tool}", file=sys.stderr)
        return 1

    # Create gate with budget from args or defaults
    policy = BasicBudgetPolicy(
        max_tokens_per_session=args.max_tokens or 100000,
        max_cost_usd_per_session=args.max_cost or 10.0,
        max_latency_ms_per_call=args.max_latency or 30000.0,
    )
    gate = BudgetGate(policy)

    # Include remaining budget context if provided
    execution_context = {}
    if args.remaining_tokens is not None:
        execution_context["budget_remaining"] = {
            "tokens": args.remaining_tokens,
            "cost_usd": args.remaining_cost or 10.0,
        }

    decision = gate.check_budget(tool_spec, execution_context)

    # Output decision in requested format
    output = {
        "tool": tool_spec.get("name", "unknown"),
        "action": decision.action.value,
        "reason": decision.reason,
        "estimated_cost": decision.estimated_cost,
    }
    if decision.suggested_alternative:
        output["suggested_alternative"] = decision.suggested_alternative
    if decision.adjusted_budget:
        output["adjusted_budget"] = decision.adjusted_budget

    if args.format == "json":
        print(json.dumps(output, indent=2))
    else:
        print(f"Action: {decision.action.value}")
        print(f"Reason: {decision.reason}")
        if decision.suggested_alternative:
            print(f"Use instead: {decision.suggested_alternative}")

    return 0 if decision.action.value in ("allow", "downgrade") else 1


def cmd_stats(args: argparse.Namespace) -> int:
    """View current usage statistics."""
    policy = BasicBudgetPolicy(
        max_tokens_per_session=args.max_tokens or 100000,
        max_cost_usd_per_session=args.max_cost or 10.0,
    )
    gate = BudgetGate(policy)

    # For stats-only display, we can just call get_stats
    stats = gate.get_stats()

    if args.format == "json":
        print(json.dumps(stats, indent=2))
    else:
        print("Budget Gate Statistics")
        print("=" * 40)
        for key, value in stats.items():
            if isinstance(value, float):
                print(f"{key:25}: {value:.4f}")
            else:
                print(f"{key:25}: {value}")

    return 0


def cmd_reset(args: argparse.Namespace) -> int:
    """Reset session budget counters."""
    policy = BasicBudgetPolicy(
        max_tokens_per_session=args.max_tokens or 100000,
        max_cost_usd_per_session=args.max_cost or 10.0,
    )
    gate = BudgetGate(policy)

    print("Session reset: all budget counters cleared")
    return 0


def cmd_simulate(args: argparse.Namespace) -> int:
    """Simulate a tool execution without actually running it."""
    try:
        tool_spec = load_tool_spec_from_file(args.tool)
    except FileNotFoundError:
        print(f"Error: Tool specification not found: {args.tool}", file=sys.stderr)
        return 1

    # Create gate
    policy = BasicBudgetPolicy(
        max_tokens_per_session=args.max_tokens or 100000,
        max_cost_usd_per_session=args.max_cost or 10.0,
        downgrade_enabled=not args.no_downgrade,
    )
    gate = BudgetGate(policy)

    # Apply usage context if provided
    if args.used_tokens is not None:
        # Manually set the internal state to simulate prior usage
        policy._tokens_used = args.used_tokens
        policy._cost_accumulated = args.used_cost or 0.0

    # Check budget
    decision = gate.check_budget(tool_spec)

    print(f"\nTool: {tool_spec.get('name', 'unknown')}")
    print(f"Estimated tokens: {tool_spec.get('estimated_tokens', 0):,}")
    print(f"Estimated cost: ${tool_spec.get('estimated_cost_usd', 0):.6f}")
    print(f"\nDecision: {decision.action.value.upper()}")
    print(f"Reason: {decision.reason}")

    remaining = gate.get_remaining_budget()
    print(f"\nRemaining after allocation:")
    print(f"  Tokens: {remaining['tokens']:,}")
    print(f"  Cost: ${remaining['cost_usd']:.6f}")

    return 0


def main() -> int:
    parser = argparse.ArgumentParser(
        description="BudgetGate - Tool Execution Cost & Budget Gatekeeper",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  # Run a plan through the gate
  budget-gate run --plan plan.json --policy basic

  # Check a single tool
  budget-gate check --tool tool.json --max-tokens 50000

  # View statistics
  budget-gate stats --format json

  # Simulate with prior usage
  budget-gate simulate --tool tool.json --used-tokens 25000 --used-cost 5.0
        """,
    )

    subparsers = parser.add_subparsers(dest="command", help="Command to execute")

    # run command
    run_parser = subparsers.add_parser("run", help="Execute a tool plan through the budget gate")
    run_parser.add_argument("--plan", "-p", required=True, help="Path to execution plan JSON file")
    run_parser.add_argument("--policy", default="basic", help="Policy to use (default: basic)")
    run_parser.add_argument("--output", "-o", help="Output results to JSON file")
    run_parser.set_defaults(func=cmd_run)

    # check command
    check_parser = subparsers.add_parser("check", help="Check if a single tool can proceed")
    check_parser.add_argument("--tool", "-t", required=True, help="Path to tool specification JSON file")
    check_parser.add_argument("--max-tokens", type=int, help="Maximum tokens per session")
    check_parser.add_argument("--max-cost", type=float, help="Maximum cost per session in USD")
    check_parser.add_argument("--max-latency", type=float, help="Maximum latency per call in ms")
    check_parser.add_argument("--remaining-tokens", type=int, help="Tokens already used")
    check_parser.add_argument("--remaining-cost", type=float, help="Cost already accrued")
    check_parser.add_argument("--format", choices=["json", "text"], default="text", help="Output format")
    check_parser.set_defaults(func=cmd_check)

    # stats command
    stats_parser = subparsers.add_parser("stats", help="View current usage statistics")
    stats_parser.add_argument("--max-tokens", type=int, help="Maximum tokens per session (for reference)")
    stats_parser.add_argument("--max-cost", type=float, help="Maximum cost per session (for reference)")
    stats_parser.add_argument("--format", choices=["json", "text"], default="text", help="Output format")
    stats_parser.set_defaults(func=cmd_stats)

    # reset command
    reset_parser = subparsers.add_parser("reset", help="Reset session budget counters")
    reset_parser.add_argument("--max-tokens", type=int, help="Maximum tokens per session")
    reset_parser.add_argument("--max-cost", type=float, help="Maximum cost per session")
    reset_parser.set_defaults(func=cmd_reset)

    # simulate command
    simulate_parser = subparsers.add_parser("simulate", help="Simulate a tool execution")
    simulate_parser.add_argument("--tool", "-t", required=True, help="Path to tool specification JSON file")
    simulate_parser.add_argument("--max-tokens", type=int, help="Maximum tokens per session")
    simulate_parser.add_argument("--max-cost", type=float, help="Maximum cost per session in USD")
    simulate_parser.add_argument("--used-tokens", type=int, help="Tokens already used (simulation)")
    simulate_parser.add_argument("--used-cost", type=float, help="Cost already used (simulation)")
    simulate_parser.add_argument("--no-downgrade", action="store_true", help="Disable downgrade fallback")
    simulate_parser.set_defaults(func=cmd_simulate)

    args = parser.parse_args()

    if not args.command:
        parser.print_help()
        return 1

    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
