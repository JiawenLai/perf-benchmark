---
status: accepted
---

# Project multi-turn conversations as one Request

Dataset Profiles for conversation-shaped sources may expose the same canonical records through two fixed
Workload Views. Session View groups every explicit member into an ordered multi-Turn Session. Request View
collapses one source conversation to exactly one Conversation Request Projection: the final user Turn with its
complete preceding context prefix. The Profile must explicitly produce a Request Projection Relation naming
that representative canonical record; the View must not infer it from Session Membership, timestamps, adjacency,
or source order. Intermediate Turns are not emitted as independent Requests, and recorded assistant answers are
not sent back as new user input. This permits ShareGPT and LooGLE to be replayed either as stateful conversations
or as one final-response request without changing Profile normalization or Session membership facts.
