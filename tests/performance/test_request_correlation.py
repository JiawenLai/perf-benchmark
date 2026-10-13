"""Diagnostic joins preserve the formal start cohort and actual read boundary."""
from benchmarks.request_correlation import join


def values():
    client = {"id": "turn:1", "status": "succeeded", "client_start_ns": 100,
              "client_first_content_read_ns": 180}
    server = {"rows": [{"id": "turn:1", "handler_entered_ns": 110,
                       "header_flush_end_ns": 115, "role_write_begin_ns": 117,
                       "first_write_begin_ns": 170, "first_write_end_ns": 185}],
              "dropped": 0, "first_delay_ns": 50}
    return client, server


def test_same_request_decomposition_and_read_before_flush_return():
    client, server = values()
    result = join([client], server, 100, 200)
    assert result["errors"] == []
    row = result["rows"][0]
    assert row["ttft_ns"] == 80 == sum(row["segments_ns"].values())
    assert row["segments_ns"] == {"start_to_handler": 10, "handler_to_first_write": 60,
                                  "first_write_to_client_read": 10}
    assert (row["first_due_lower_ns"], row["first_due_upper_ns"]) == (165, 167)
    assert (row["server_wakeup_lag_lower_ns"], row["server_wakeup_lag_upper_ns"]) == (3, 5)


def test_identity_loss_duplicates_and_capacity_are_explicit():
    client, server = values()
    server["rows"] *= 2
    server["rows"].append({"id": "unmatched"})
    server["dropped"] = 1
    result = join([client, client, {**client, "id": "missing"}], server, 100, 200, dropped=1)
    assert set(result["errors"]) == {"duplicate_server_identity", "duplicate_client_identity",
                                    "missing_server_identity", "missing_client_identity",
                                    "diagnostic_capacity_exceeded"}


def test_only_successful_start_cohort_is_decomposed_and_bad_clocks_fail():
    client, server = values()
    assert not join([client], server, 101, 200)["rows"][0]["cohort"]
    assert not join([{**client, "status": "failed"}], server, 100, 200)["rows"][0]["cohort"]
    result = join([{**client, "client_first_content_read_ns": 169}], server, 100, 200)
    assert result["errors"] == ["reversed_timing"]
