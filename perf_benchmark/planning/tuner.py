from __future__ import annotations

from perf_benchmark.config.models import FixedConcurrencyConfig, SweepConfig
from perf_benchmark.planning.sweep import TrialPlan


class ConcurrencyAutoTuner:
    def __init__(self, seed_points: tuple[int, ...]) -> None:
        if not seed_points or any(item <= 0 for item in seed_points):
            raise ValueError("auto-tuner seed points must be positive")
        if any(left >= right for left, right in zip(seed_points, seed_points[1:])):
            raise ValueError("auto-tuner seed points must be strictly increasing")
        self.seed_points = seed_points
        self._tested: dict[int, bool] = {}
        self._pending: int | None = None

    @property
    def tested(self) -> dict[int, bool]:
        return dict(sorted(self._tested.items()))

    @property
    def best_concurrency(self) -> int | None:
        passing = [value for value, passed in self._tested.items() if passed]
        return max(passing, default=None)

    def next_concurrency(self) -> int | None:
        if self._pending is not None:
            return self._pending
        passing = [value for value, passed in self._tested.items() if passed]
        failing = [value for value, passed in self._tested.items() if not passed]
        if passing and failing:
            lower_candidates = [value for value in passing if value < min(failing)]
            if not lower_candidates:
                return None
            lower = max(lower_candidates)
            upper = min(value for value in failing if value > lower)
            if upper - lower <= 1:
                return None
            self._pending = (lower + upper) // 2
            return self._pending
        if failing:
            return None
        self._pending = next(
            (value for value in self.seed_points if value not in self._tested), None
        )
        return self._pending

    def record(self, concurrency: int, *, passed: bool) -> None:
        if concurrency != self._pending:
            raise ValueError("auto-tuner result does not match pending concurrency")
        self._tested[concurrency] = passed
        self._pending = None


class AdaptiveSweepPlanner:
    def __init__(
        self,
        *,
        run_id: str,
        workload: FixedConcurrencyConfig,
        sweep: SweepConfig,
        selected_count: int,
        stop_strategy: str = "sla",
    ) -> None:
        if not sweep.auto_tune:
            raise ValueError("adaptive sweep requires auto_tune=true")
        if sweep.units_per_trial > selected_count:
            raise ValueError(
                f"adaptive sweep requires {sweep.units_per_trial} units but selection "
                f"has only {selected_count} selected units"
            )
        self.run_id = run_id
        self.workload = workload
        self.units_per_trial = sweep.units_per_trial
        self.tuner = ConcurrencyAutoTuner(sweep.concurrencies)
        if stop_strategy not in {"sla", "acc"}:
            raise ValueError("stop_strategy must be sla or acc")
        self.stop_strategy = stop_strategy
        self._goodput: dict[int, float] = {}
        self.trial_index = 0

    @property
    def best_concurrency(self) -> int | None:
        return self.tuner.best_concurrency

    @property
    def tested(self) -> tuple[tuple[int, bool], ...]:
        return tuple(self.tuner.tested.items())

    def next_plan(self) -> TrialPlan | None:
        concurrency = self.tuner.next_concurrency()
        if concurrency is None:
            return None
        self.trial_index += 1
        return TrialPlan(
            trial_id=f"{self.run_id}-trial-{self.trial_index:04d}",
            workload=self.workload.model_copy(update={"concurrency": concurrency}),
            rank_start=0,
            rank_count=self.units_per_trial,
        )

    def record(self, plan: TrialPlan, *, passed: bool) -> None:
        self.tuner.record(plan.workload.concurrency, passed=passed)

    def record_result(self, plan: TrialPlan, *, passed: bool, goodput: float) -> None:
        if goodput < 0:
            raise ValueError("goodput must be non-negative")
        self._goodput[plan.workload.concurrency] = goodput
        self.record(plan, passed=passed)

    @property
    def estimated_boundary(self) -> float | None:
        from perf_benchmark.results.quality import AccPoint, interpolate_acc_crossing

        points = sorted(self._goodput.items())
        for (left, left_value), (right, right_value) in zip(points, points[1:]):
            if self.tuner.tested.get(left) and not self.tuner.tested.get(right):
                return interpolate_acc_crossing(
                    AccPoint(left, left_value, True),
                    AccPoint(right, right_value, False),
                )
        return None
