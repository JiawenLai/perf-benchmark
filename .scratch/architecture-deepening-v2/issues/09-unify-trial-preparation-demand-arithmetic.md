# 09 - Unify Trial Preparation Demand Arithmetic

**What to build:** One exact arithmetic implementation for `Trial Preparation` demand, including
warmup ratios, measured multipliers, reuse/disjoint budgets, adaptive reserve, and eligible shortfall.

**Blocked by:** None - can start immediately.

Status: resolved

- [x] Fixed, adaptive, length-pair, and single demand calculations share exact rounding rules.
- [x] Configuration validation, shortage diagnostics, adaptive reservation, and final allocation agree.
- [x] Demand calculation does not rely on a synthetic full-range sentinel.
- [x] Shortfall facts identify Trial, warmup/measured requirement, available units, and missing units.
- [x] Arithmetic tests cover fractional ratios, zero/disabled warmup, reuse, disjoint, and seeded adaptive budgets.

## Answer

All paths use exact decimal-to-Fraction warmup arithmetic and canonical Selection demand/shortfall
primitives. Adaptive keeps only its necessary compact path-reservation calculation and lazy cursor.
