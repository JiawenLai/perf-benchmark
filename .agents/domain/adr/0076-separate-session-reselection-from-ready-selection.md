---
status: accepted
---

> Terminology: `retry-turn` renamed to Logical Request retry per ADR-0085.

# Separate Session reselection from ready selection

Session continuation preference and ready-identity selection are separate scheduling controls. The
`session_reselection_probability` in `[0, 1]` is evaluated after a successful non-final Turn: `0.0` preserves
the current Session's continuity preference, `1.0` always returns selection to the configured `ready_selection`
policy, and intermediate values mix the two through the Global Seed. `ready_selection` chooses among eligible
Waiting Sessions using `round-robin` or `random`; it never changes Turn order or Session membership. This
probability is not Session admission rate, request-rate, or dataset sampling, and the obsolete ambiguous
`session_sample_rate` name is not retained. The probability draw happens when a non-final Session's think time
has elapsed and its next Turn re-enters the ready set, never while it is thinking. At `0.0`, the current Session
gets one continuity preference at each such re-entry; it does not permanently monopolize dispatch. Ready state
has two dispatch classes: Preferred Ready Sessions are considered before Normal Ready Sessions, and multiple
eligible Sessions within either class are resolved by the configured `round-robin` or `random` policy. One
dispatch consumes the preference. Neither class can bypass an arrival Permit, request-rate, or the in-flight Turn
limit. A newly admitted Session's first Turn enters Normal Ready; it has no preceding successful Turn from which
to inherit continuity preference. Logical Request retry is not a next-Turn transition: it preserves the Logical Request,
creates a new Attempt, performs no reselection draw, and returns to Preferred Ready after its existing retry delay.
It still requires a fresh Permit and in-flight slot. Exhausted retry follows the Session error policy and may
release the Active Session place. `skip-turn` advances to a remaining Turn through the existing think-time path,
without a reselection draw and into Normal Ready; its failed Logical Request contributes no assistant message to
live Context. Skipping a final Turn terminates the Session and releases its Active Session place.

Round-robin uses one global Session cursor shared by Preferred and Normal Ready classes. It searches the selected
class for the first stable Session order after the last successful dispatch and wraps to that class's first order;
only a successful dispatch advances the cursor. Class transitions never reset ordering, replacement Sessions join
the stable order tail, and completed Sessions are removed without renumbering historical order. Random selection
does not read the cursor and uses its isolated Global Seed domain.
