# Use one bounded distribution contract

All stochastic scalar configuration in the Benchmark Chassis uses one distribution contract shared by dataset
generation, think time, and response cancellation thresholds. Public parameters use one naming scheme and explicit
units for durations; non-constant distributions are bounded and sample their conditional distribution directly,
rather than silently clamping invalid samples. `lognormal` exposes mean and standard deviation in the final value
space, and the same contract is interpreted as positive integers for chunk counts and explicit-duration values for
time thresholds. Duplicate legacy schemas and aliases are removed without migration or fallback.
