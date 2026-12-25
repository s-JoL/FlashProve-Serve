"""Study only. Construct whole, ordinary body and paired token statements."""

from decision import statement


def construct(tape, receipt, choice):
    if choice == "whole":
        return tape.turn(
            *(bytes.fromhex(receipt[k]) for k in ("sys_commit", "stream_commit"))
        )
    return statement(tape, receipt, choice)


def requests_for(choice, paired):
    if not paired:
        # This cohort already has its selected body or pair on file.
        return ["whole", None] if choice is not None else ["whole"]
    return ["whole", None] + ([] if choice is None else [choice, [choice[0], None]])
