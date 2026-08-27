---
status: accepted
---

> Terminology: `retry-turn` renamed to Logical Request retry per ADR-0085.

# Define Trial Session Supply exhaustion

The Profile produces a Source Session Population, then complete Sequence and Protocol/media validation produces
an Executable Session Population. Selection and Trial Allocation freeze a distinct Trial Session Supply, and
Load Execution may admit Sessions only from that Supply. Active Session Capacity is only a maximum: preparation
records distinct warnings when it exceeds the Source Session Population, the Executable Session Population, or
the Trial Session Supply, and the Trial still starts. During execution, every completed Session is replaced by the
next not-yet-admitted Session from the Supply while one remains. Once the Supply is exhausted, `stop` prevents
new Turn scheduling and drains in-flight requests, while `continue` lets all already active Sessions finish
their remaining Turns; neither policy cancels in-flight requests. Runtime replenishment never crosses the
frozen Trial Allocation, silently cycles, or duplicates Sessions. A Session that succeeds, reaches its last
skipped Turn, ends under `end-session`, or exhausts Logical Request retry leaves the Active Session Window and is
replaced while an unadmitted Supply Session remains. Logical Request retry and a skipped non-final Turn keep the same
Session active. `end-session` removes every ready, think-timer, and retry-timer reference for that Session before
releasing its place. `abort-trial` closes Trial scheduling, clears every undispatched Preferred/Normal Ready and
timer reference, prevents replacement admission, and only drains already sent requests. A terminal Session can
never remain selectable, and Trial drain can never activate another Session.
