from fl2serve_client.audit import read_score


def test_clipped_mean_rounds_up():
    for gap, length, expected in [(2444, 483, 0.005), (0, 10, 0), (512, 1, 0.5), (2816, 1, None)]:
        assert read_score([gap, 0, 1], length)["mean_gap_nats_at_most"] == expected
