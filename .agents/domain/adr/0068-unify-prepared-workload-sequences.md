---
status: accepted
---

# Unify Prepared Workload sequences

Prepared Dataset, Selection, Prepared Workload, Feed, and runtime state use one `Execution Sequence` shape.
An independent Request is a Sequence with one ordered Turn; a multi-turn Session is a Sequence with multiple
ordered Turns and explicit Session Membership. Preparation no longer maintains separate request and Session
resource paths, and Load Engine scheduling uses the same sequence/next-Turn lifecycle for both. External
facts and projections retain Independent Request, Session, Turn, Logical Request, and Attempt distinctions so
single-Turn sequences are not reported as multi-turn Sessions.
