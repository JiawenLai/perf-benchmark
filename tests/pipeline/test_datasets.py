import pyarrow as pa

from perf_benchmark.pipeline.datasets import BatchPolicy, split_record_batch


def test_record_batch_is_split_by_byte_budget() -> None:
    batch = pa.RecordBatch.from_pylist([
        {"text": "x" * 1024, "order": index} for index in range(10)
    ])
    policy = BatchPolicy(128, 2500, 4000, 1)
    parts = list(split_record_batch(batch, policy))
    assert sum(part.num_rows for part in parts) == 10
    assert all(part.nbytes <= 4000 or part.num_rows == 1 for part in parts)
