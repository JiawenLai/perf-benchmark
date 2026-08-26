# TUI Run Host v1

Status: ready-for-agent
Triage: ready-for-agent

## Problem Statement

Operators want a Codex/pi-agent-style terminal control plane that can pick a Benchmark Definition, start/cancel a Run, and watch the P0 Online Observation envelope—without a second Trial scheduler or definition compiler.

## Solution

Add `perf-benchmark tui` as a third Run Host adapter over the existing `WebRunManager` / `RunControlService` path. v1 loads a YAML Definition file, calls create/cancel/snapshot, and displays `diagnostics.online_observation`. Textual is an optional extra. Generated forms from Plugin `config_schema` remain future work.

## User Stories

1. As an operator, I want `perf-benchmark tui --config PATH` so that the TUI opens with a Definition preselected.
2. As an operator, I want to start a Run from the selected Definition so that the same worker path as Web executes the Run.
3. As an operator, I want to cancel a running Run so that TUI and Web share one cancellation contract.
4. As an operator, I want to see Run state and the latest Online Observation fields so that tool self-health is visible without Rich-only `run`.
5. As an operator without Textual installed, I want a clear install hint (`uv sync --extra tui`) rather than an opaque ImportError.
6. As a Host maintainer, I want no second scheduler, no second compile path, and no Catalog telemetry Plugin.

## Out of Scope

- Generated config forms / Definition IDE
- Directory-scanned plugins
- Nsight / target Prometheus as tool metrics

