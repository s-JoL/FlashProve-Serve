"""Invoices against receipts, and the choice of audits."""

import json
import math
import random

import pytest

from fl2serve_client.billing import read_invoice, reconcile
from fl2serve_client.challenge import choose
from fl2serve_client.receipt import USAGE

A = dict(prompt_public=8, hidden_system=4, hidden_reasoning=48, visible=0, cached=2, total=60)
B = dict(prompt_public=10, hidden_system=4, hidden_reasoning=6, visible=30, cached=0, total=50)
RECEIPTS = {"a" * 32: A, "b" * 32: B}


def invoice(*rows):
    lines = [",".join(("req_id", *USAGE))] + [",".join([name, *(str(counts[key]) for key in USAGE)]) for name, counts in rows]
    return read_invoice("\n".join(lines).encode())


def verdicts(result):
    return [(x["req_id"][0], x["verdict"], x.get("reason")) for x in result["findings"]]


def test_bill_that_agrees():
    result = reconcile(invoice(("a" * 32, A), ("chatcmpl-" + "b" * 32, B)), RECEIPTS, proved=["a" * 32])
    assert result["verdict"] == "VERIFIED" and result["billed"] == result["signed"] and result["claimed_only"] == ["cached"]
    assert [x["evidence"] for x in result["findings"]] == ["proof", "receipt"]
    assert result["match_status"] == "MIXED"
    assert [x["match_status"] for x in result["findings"]] == ["PROOF_VERIFIED", "RECEIPT_MATCHED"]


def test_match_status_requires_proof_for_every_row():
    rows = invoice(*RECEIPTS.items())
    assert reconcile(rows, RECEIPTS)["match_status"] == "RECEIPT_MATCHED"
    result = reconcile(rows, RECEIPTS, proved=list(RECEIPTS))
    assert result["match_status"] == "PROOF_VERIFIED" and result["claimed_only"] == ["cached"]
    assert reconcile([], {})["match_status"] == "FAULT_OR_UNSETTLED"
    assert reconcile(rows[:1], RECEIPTS, proved=list(RECEIPTS))["match_status"] == "FAULT_OR_UNSETTLED"


@pytest.mark.parametrize("change, reason", [
    ({"hidden_reasoning": 47, "visible": 1}, "tokens_moved_between_fields"),
    ({"hidden_reasoning": 49, "total": 61}, "counts_differ"),
    ({"hidden_system": 5, "prompt_public": 7}, "tokens_moved_between_fields"),
    ({"cached": 0}, "cached_claim_differs"),
])
def test_one_field_that_differs(change, reason):
    result = reconcile(invoice(("a" * 32, A | change), ("b" * 32, B)), RECEIPTS)
    assert result["verdict"] == "REJECTED"
    assert result["match_status"] == result["findings"][0]["match_status"] == "REJECTED"
    assert verdicts(result) == [("a", "REJECTED", reason), ("b", "VERIFIED", None)]
    assert result["findings"][0]["differences"] == {name: {"billed": value, "signed": A[name]} for name, value in change.items()}


def test_tokens_moved_between_requests_with_equal_sums():
    a, b = A | {"hidden_reasoning": 50, "total": 62}, B | {"hidden_reasoning": 4, "total": 48}
    result = reconcile(invoice(("a" * 32, a), ("b" * 32, b)), RECEIPTS)
    assert result["billed"] == result["signed"] and result["verdict"] == "REJECTED"


def test_missing_repeated_and_unknown_rows():
    assert verdicts(reconcile(invoice(("a" * 32, A)), RECEIPTS)) == [("a", "VERIFIED", None), ("b", "FAULT_OR_UNSETTLED", "row_missing")]
    twice = reconcile(invoice(("a" * 32, A), ("a" * 32, A), ("b" * 32, B)), RECEIPTS)
    assert twice["verdict"] == "FAULT_OR_UNSETTLED" and ("a", "FAULT_OR_UNSETTLED", "row_repeated") in verdicts(twice)
    unknown = reconcile(invoice(("a" * 32, A), ("b" * 32, B), ("c" * 32, B)), RECEIPTS)
    assert unknown["verdict"] == "FAULT_OR_UNSETTLED" and verdicts(unknown)[-1] == ("c", "FAULT_OR_UNSETTLED", "row_without_record")
    assert reconcile([], {})["verdict"] == "FAULT_OR_UNSETTLED"


def test_json_rows_and_other_column_names():
    rows = [{"id": "a" * 32} | {f"n_{key}": value for key, value in A.items()}]
    columns = {"req_id": "id"} | {key: f"n_{key}" for key in USAGE}
    assert read_invoice(json.dumps(rows).encode(), columns)[0].counts == A
    assert read_invoice("\n".join(map(json.dumps, rows * 2)).encode(), columns)[1].line == 2


@pytest.mark.parametrize("raw", [b"req_id,total\na,1\n", b'[{"req_id": "a"}]', b"[1]", b'[{"req_id": "a", "req_id": "b"}]'])
def test_unreadable_invoices(raw):
    with pytest.raises(ValueError):
        read_invoice(raw)


@pytest.mark.parametrize("value", ["1.0", "-1", "1e3", "", "٣", "0x1", True])
def test_counts_are_whole_numbers(value):
    with pytest.raises(ValueError):
        read_invoice(json.dumps([{"req_id": "a"} | A | {"total": value}]).encode())


def test_choice_spends_its_rate_and_keeps_its_promise():
    source = random.Random(7)
    sizes = {str(i): int(source.paretovariate(1.2) * 300) for i in range(400)}
    plan, everything = choose(sizes, 0.05, source), sum(sizes.values())
    assert plan.expected_tokens == pytest.approx(0.05 * everything)
    bad = [x for x in sizes if source.random() < 0.3]
    share = sum(sizes[x] for x in bad) / everything
    exact = 1 - math.prod(1 - plan.probability(x) for x in bad)
    assert 0 < plan.detection(share) <= exact
    caught = sum(bool({*choose(sizes, 0.05, source).chosen} & {*bad}) for _ in range(2000)) / 2000
    assert caught == pytest.approx(exact, abs=0.04)


def test_choice_of_equal_requests():
    plan = choose({str(i): 100 for i in range(1000)}, 0.01)
    assert plan.probability("0") == pytest.approx(0.01) and plan.detection(0.1) == pytest.approx(1 - math.exp(-1))


def test_choice_is_not_repeatable():
    sizes = {str(i): 100 for i in range(2000)}
    assert choose(sizes, 0.05).chosen != choose(sizes, 0.05).chosen


@pytest.mark.parametrize("rate", [0, 0.009, 0.051, 1])
def test_rates_outside_the_range(rate):
    with pytest.raises(ValueError):
        choose({"a": 1}, rate)
