# Step 2: Implement Basic Budget Policy

**File to create:** `basic_budget_policy.py`
**Estimated size:** ~80 lines

**Depends on:** STEP-1.md (those files should already exist)

## Instructions

Implement a concrete class that inherits from BudgetPolicy. This should track token usage, latency, and spend. It should be able to decide whether to allow, downgrade, short-circuit, or retry tool execution based on predefined budgets.

## Verification

Run: `python3 -c 'from basic_budget_policy import BasicBudgetPolicy; print("BasicBudgetPolicy implemented successfully")'`
