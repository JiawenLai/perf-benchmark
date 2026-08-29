from perf_benchmark import corpus
from perf_benchmark.datasets import preparation


def test_corpus_owns_canonical_objects_without_preparation_re_exports() -> None:
    assert corpus.Sample.__module__ == "perf_benchmark.corpus.records"
    assert corpus.Corpus.__module__ == "perf_benchmark.corpus.records"
    assert not hasattr(preparation, "Sample")
    assert not hasattr(preparation, "Corpus")
