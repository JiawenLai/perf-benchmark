# Build empirical models from explicit Session membership

For a Session workload, empirical-random builds the Empirical Workload Model only from Profile-declared Session
Membership and Turn order in the canonical source. It never applies a generic Conversation Partition Policy or
infers membership from User Key, timestamps, adjacency, or idle gaps. This gives the model explicit Session and
timing facts without constructing source Execution Sequences. The Random Generator then emits final canonical
records with explicit generated Membership. Independent empirical workloads consume declared Request
Projections, and Route-local query state is cleaned with the preparation transaction rather than published as
another cache or artifact.
