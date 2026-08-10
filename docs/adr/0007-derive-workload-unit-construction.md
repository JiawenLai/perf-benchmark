# Derive workload unit construction

Workload unit construction remains a fixed preparation stage selected uniquely from the workload's required unit kind, not a user-configured Plugin Slot. The implementation name and version remain part of Prepared Dataset provenance, while `dataset.builder` is removed; a new Slot is justified only when multiple independently meaningful policies can construct the same unit kind.
