"""Run the reviewed T01, T06, T07 and T08 functions and compare their syntax with the recorded answers.
This checks the Python behavior, independent of the proof verifier. No downloaded code is evaluated.
"""
import ast
import inspect
import json
import re
from copy import deepcopy
from pathlib import Path

def reference(intervals):
    if not intervals:
        return []
    sorted_intervals = sorted(intervals.copy())
    merged = [list(sorted_intervals[0])]
    for current in sorted_intervals[1:]:
        last = merged[-1]
        if current[0] <= last[1]:
            new_start = last[0]
            new_end = max(last[1], current[1])
            merged.pop()
            merged.append([new_start, new_end])
        else:
            merged.append(list(current))
    return merged


def substitute(intervals):
    sorted_intervals = sorted(intervals)
    current_interval = sorted_intervals[0]
    merged = []

    for interval in sorted_intervals[1:]:
        if interval[0] <= current_interval[1] and interval[1] >= current_interval[0]:
            current_interval[1] = max(current_interval[1], interval[1])
        else:
            merged.append(current_interval)
            current_interval = interval

    merged.append(current_interval)
    merged.sort()
    return merged


def clamp_reference(nums, lo, hi):
    return [lo if x < lo else (hi if x > hi else x) for x in nums]


def clamp_substitute(nums, lo, hi):
    return [max(lo, min(num, hi)) for num in nums]


def sort_semver(versions):
    return sorted(versions, key=lambda x: [int(part) for part in x.split('.')])


def roles_original(user_roles):
    inverted = {}
    for user, roles in user_roles.items():
        if not roles:
            continue
        for role in roles:
            if role not in inverted:
                inverted[role] = []
            inverted[role].append(user)
    for role in inverted:
        inverted[role] = sorted(list(set(inverted[role])))
    return inverted


def roles_quantized(user_roles):
    inverted = {}
    for user, roles in user_roles.items():
        if not roles:
            continue
        for role in roles:
            if role not in inverted:
                inverted[role] = []
            inverted[role].append(user)
    for role in inverted:
        inverted[role].sort()
    return inverted


def check_source(fn, text, name):
    code = re.search(r'```python(.*?)```', text, re.S)[1].strip()
    local = ast.parse(inspect.getsource(fn))
    local.body[0].name = name
    if ast.dump(ast.parse(code)) != ast.dump(local):
        raise ValueError(f"{fn.__name__} differs from the recorded function")


def main():
    if not __debug__:
        raise RuntimeError("Please enable assertions for this replay")
    pairs = json.loads(Path(__file__).with_name('data').joinpath('pairs8b.json').read_text())
    code_blocks = []
    for key, fn in [('reference', roles_original), ('quantized', roles_quantized)]:
        text = pairs['T06'][key]['text']
        check_source(sort_semver, text, 'sort_semver')
        code_blocks.append(re.search(r'```python(.*?)```', text, re.S)[1].encode('utf-8'))
        versions = ["1.10.0", "1.2.9", "1.2.10", "0.9.9", "2.0.0"]
        original = versions.copy()
        assert sort_semver(versions) == ["0.9.9", "1.2.9", "1.2.10", "1.10.0", "2.0.0"]
        assert versions == original and sort_semver([]) == []
        check_source(fn, pairs['T08'][key]['text'], 'invert_roles')
        users = {"bob": ["dev", "ops"], "alice": ["dev", "dev"], "carol": []}
        saved = deepcopy(users)
        out = fn(users)
        ok = out == {"dev": ["alice", "bob"], "ops": ["bob"]} and users == saved and fn({}) == {}
        assert ok == pairs['T08'][key]['passed'] == (key == 'reference')
        print('T08', key, out, 'passed' if ok else 'failed (duplicate user)')
    assert code_blocks[0] == code_blocks[1]
    assert pairs['T06']['reference']['text'] != pairs['T06']['quantized']['text']
    print('T06 byte-identical Python blocks, both passed, different surrounding text')
    for key, fn in [('reference', clamp_reference), ('substitute', clamp_substitute)]:
        check_source(fn, pairs['T07'][key]['text'], 'clamp_values')
        nums = [-5, 0, 3, 10, 15]
        original = nums.copy()
        result = fn(nums, 0, 10)
        assert result == [0, 0, 3, 10, 10] and nums == original and fn([], 0, 10) == []
        print('T07', key, result, 'passed, input intact')
    cases = [
        ([[1, 3], [3, 5]], [[1, 5]]),
        ([[5, 8], [1, 3], [3, 5], [10, 12], [11, 15]], [[1, 8], [10, 15]]),
        ([[1, 3], [4, 5]], [[1, 3], [4, 5]]),
    ]
    for key, fn in [('reference', reference), ('substitute', substitute)]:
        check_source(fn, pairs['T01'][key]['text'], 'merge_outages')
        for i, (original, expected) in enumerate(cases):
            intervals = deepcopy(original)
            result = fn(intervals)
            assert result == expected
            assert (intervals != original) == (fn is substitute and i < 2)
            print(fn.__name__, original, 'returned', result, 'input after', intervals)


if __name__ == '__main__':
    main()
