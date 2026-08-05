# 06 - Migrate Local Sweep Evidence Consumers

**What to build:** Make comparison, console, HTML, CSV, and XLSX report paths consume canonical
typed `Sweep Point Evidence` instead of raw SQL rows, tuple indexes, or local qualification logic.

**Blocked by:** 05 - Build Canonical Sweep Point Evidence Reader.

Status: resolved

- [x] Comparison alignment and point evidence use the canonical reader.
- [x] Console and all local exporters render identical qualification, availability, and sample-count semantics.
- [x] Existing report columns and formula-version behavior remain unchanged.
- [x] Presentation adapters retain only format mechanics and do not parse persisted statistic names.
- [x] Report tests cover qualified points, unavailable metrics, and retained Trial facts.

## Answer

Comparison, console, HTML, CSV, and XLSX paths now consume canonical evidence facts while retaining
existing columns, availability semantics, formula versions, and underlying Trial evidence.
