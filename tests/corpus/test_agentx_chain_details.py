"""Retained fork facts consumed by deterministic AgentX chain naming."""

from perf_benchmark.corpus.agentx_chains import context_chains


def request(at, hashes, *, duration=1, model="opus"):
    return {"type": "n", "t": at, "api_time": duration, "model": model,
            "in": 64 * len(hashes), "out": 8, "hash_ids": hashes}


def test_chain_details_retain_preamble_and_worker_fork():
    source = [request(0, [90]), request(2, [1, 2, 3]),
              request(4, [1, 2, 4], model="haiku")]
    main, worker = context_chains(list(enumerate(source)))
    assert [index for index, _ in main.requests] == [0, 1]
    assert [index for index, _ in worker.requests] == [2]
    assert (main.fork_outer, main.fork_depth) == (None, 0)
    assert (worker.fork_outer, worker.fork_depth) == (1, 2)
    assert main.requests[0][1] is source[0]
    assert worker.requests[0][1] is source[2]


def test_chain_details_keep_official_rekeyed_fork_after_seam_merge():
    # Original AgentX 1.0.7 detect_agent_chains returns main [0,1,3], worker [2],
    # with the surviving worker rekeyed to source request 3 at prefix depth 1.
    source = [request(0, [1, 2, 3, 4]), request(2, [1, 2, 5]),
              request(2, [1, 6], duration=10), request(5, [1, 2, 5, 7])]
    main, worker = context_chains(list(enumerate(source)))
    assert [index for index, _ in main.requests] == [0, 1, 3]
    assert [index for index, _ in worker.requests] == [2]
    assert (worker.fork_outer, worker.fork_depth) == (3, 1)
    owners = {index: chain for chain in (main, worker) for index, _ in chain.requests}
    assert owners[worker.fork_outer] is main


def test_chain_details_keep_evidence_less_requests_in_main_order():
    source = [request(2, []), request(0, []), request(1, [])]
    (main,) = context_chains(list(enumerate(source)))
    assert [index for index, _ in main.requests] == [1, 2, 0]
    assert (main.fork_outer, main.fork_depth) == (None, 0)
    assert context_chains([]) == []
