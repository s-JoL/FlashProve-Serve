"""Clean 30-task auto-gradable software engineering & reasoning benchmark for FlashProve-Serve 8K."""

import json
import re
import sqlite3
from pathlib import Path

SYSTEM_PROMPT = (
    "You are a helpful assistant. Give accurate, practical answers. "
    "Follow the user’s instructions and answer in the language of the request.\n"
)

TASKS = [
    # --- 15 Practical Python Coding Tasks ---
    {
        "id": "T01", "name": "merge_outages", "category": "code",
        "prompt": (
            "Write a Python function `merge_outages(intervals)` that merges overlapping or touching "
            "downtime windows. Each item is `[start, end]` of integer minutes (`start < end`). "
            "Input may be unsorted; do not mutate it. Return a sorted list of merged `[start, end]` lists. "
            "Put the complete function in a single ```python code block and keep the explanation brief."
        ),
        "func": "merge_outages",
    },
    {
        "id": "T02", "name": "restock", "category": "code",
        "prompt": (
            "Write a Python function `restock(stock, minimum)` where both inputs are dicts mapping SKU strings "
            "to nonnegative int counts. For every SKU in `minimum`, compute how many units to buy to reach `minimum[sku]` "
            "(missing in `stock` counts as 0). Omit SKUs needing 0, ignore SKUs not in `minimum`, and do not mutate inputs. "
            "Put the complete function in a single ```python code block and keep the explanation brief."
        ),
        "func": "restock",
    },
    {
        "id": "T03", "name": "group_by_status", "category": "code",
        "prompt": (
            "Write a Python function `group_by_status(rows)` where each row is `[job_id, status]` (both strings). "
            "Return a dict mapping each status to a list of its `job_id`s in order of appearance. Do not mutate input. "
            "Put the complete function in a single ```python code block and keep the explanation brief."
        ),
        "func": "group_by_status",
    },
    {
        "id": "T04", "name": "missing_parts", "category": "code",
        "prompt": (
            "Write a Python function `missing_parts(total, received)`. Valid chunk numbers are integers `1..total` inclusive. "
            "`received` is an unsorted list of ints that may contain duplicates or out-of-range values. "
            "Return a sorted list of missing valid chunk numbers without mutating `received`. "
            "Put the complete function in a single ```python code block and keep the explanation brief."
        ),
        "func": "missing_parts",
    },
    {
        "id": "T05", "name": "first_duplicate", "category": "code",
        "prompt": (
            "Write a Python function `first_duplicate(emails)` scanning a list of strings in order. "
            "Normalize each string by stripping whitespace and lowercasing; skip blank strings. "
            "Return the normalized email whose second appearance occurs first, or `None` if no duplicate exists. "
            "Do not mutate the input list. Put the complete function in a single ```python code block and keep the explanation brief."
        ),
        "func": "first_duplicate",
    },
    {
        "id": "T06", "name": "sort_semver", "category": "code",
        "prompt": (
            "Write a Python function `sort_semver(versions)` that sorts a list of semantic version strings "
            "like `'1.10.2'` in ascending numeric order of `(major, minor, patch)`. "
            "All inputs have three nonnegative integers separated by dots. Return a new sorted list without mutating input. "
            "Put the complete function in a single ```python code block and keep the explanation brief."
        ),
        "func": "sort_semver",
    },
    {
        "id": "T07", "name": "clamp_values", "category": "code",
        "prompt": (
            "Write a Python function `clamp_values(nums, lo, hi)` that returns a new list where each number `x` "
            "is clamped to the inclusive range `[lo, hi]` (`lo <= hi`). Do not mutate `nums`. "
            "Put the complete function in a single ```python code block and keep the explanation brief."
        ),
        "func": "clamp_values",
    },
    {
        "id": "T08", "name": "invert_roles", "category": "code",
        "prompt": (
            "Write a Python function `invert_roles(user_roles)` mapping `{user: [role, ...]}` to `{role: sorted_unique_users}`. "
            "Ignore users with empty role lists and do not mutate input. "
            "Put the complete function in a single ```python code block and keep the explanation brief."
        ),
        "func": "invert_roles",
    },
    {
        "id": "T09", "name": "retry_delays", "category": "code",
        "prompt": (
            "Write a Python function `retry_delays(attempts, base, cap)` that returns a list of `attempts` backoff delays "
            "(ints or floats): delay `i` (0-indexed) is `min(cap, base * (2 ** i))`. If `attempts <= 0`, return `[]`. "
            "Put the complete function in a single ```python code block and keep the explanation brief."
        ),
        "func": "retry_delays",
    },
    {
        "id": "T10", "name": "top_k_errors", "category": "code",
        "prompt": (
            "Write a Python function `top_k_errors(codes, k)` where `codes` is a list of error code strings and `k >= 0`. "
            "Count occurrences of each code and return up to `k` tuples `(code, count)` sorted by `count` descending, "
            "breaking ties by `code` ascending. Do not mutate `codes`. "
            "Put the complete function in a single ```python code block and keep the explanation brief."
        ),
        "func": "top_k_errors",
    },
    {
        "id": "T11", "name": "diff_env", "category": "code",
        "prompt": (
            "Write a Python function `diff_env(old, new)` comparing two string-to-string dicts. "
            "Return `{'added': {...}, 'removed': [...], 'changed': {...}}` where `added` maps keys only in `new` to their values, "
            "`removed` is a sorted list of keys only in `old`, and `changed` maps keys present in both with different values "
            "to `[old[k], new[k]]`. Do not mutate inputs. "
            "Put the complete function in a single ```python code block and keep the explanation brief."
        ),
        "func": "diff_env",
    },
    {
        "id": "T12", "name": "running_total", "category": "code",
        "prompt": (
            "Write a Python function `running_total(nums)` that returns a new list of cumulative sums "
            "(e.g. `[2, -1, 5]` -> `[2, 1, 6]`, `[]` -> `[]`). Do not mutate `nums`. "
            "Put the complete function in a single ```python code block and keep the explanation brief."
        ),
        "func": "running_total",
    },
    {
        "id": "T13", "name": "mask_secrets", "category": "code",
        "prompt": (
            "Write a Python function `mask_secrets(config, secret_keys)` where `config` is a flat dict and `secret_keys` "
            "is a collection of key names. Return a new dict where any key in `secret_keys` has its value replaced with `'***'` "
            "and all other entries are copied unchanged. Do not mutate `config`. "
            "Put the complete function in a single ```python code block and keep the explanation brief."
        ),
        "func": "mask_secrets",
    },
    {
        "id": "T14", "name": "parse_kv_lines", "category": "code",
        "prompt": (
            "Write a Python function `parse_kv_lines(text)` parsing newline-separated `KEY=VALUE` lines into a dict. "
            "Ignore blank lines and lines whose stripped text starts with `#`. Split only on the first `=`, "
            "strip whitespace around key and value, and if a value is wrapped in matching double quotes `\"...\"`, strip those outer quotes. "
            "Put the complete function in a single ```python code block and keep the explanation brief."
        ),
        "func": "parse_kv_lines",
    },
    {
        "id": "T15", "name": "window_averages", "category": "code",
        "prompt": (
            "Write a Python function `window_averages(nums, k)` returning a list of moving averages for every contiguous "
            "window of length `k` (`k >= 1`), each rounded to 2 decimal places (`round(avg, 2)`). "
            "If `len(nums) < k`, return `[]`. Do not mutate `nums`. "
            "Put the complete function in a single ```python code block and keep the explanation brief."
        ),
        "func": "window_averages",
    },

    # --- 3 SQLite Query Tasks (auto-executed against real SQLite!) ---
    {
        "id": "T16", "name": "sql_top_customers", "category": "sql",
        "prompt": (
            "Given SQLite table `invoices(id INTEGER, customer TEXT, status TEXT, amount_cents INTEGER)`, "
            "write a single SQL query returning `customer` and `total_cents` for the top 2 customers by total `amount_cents` "
            "among rows with `status = 'paid'`, ordered by `total_cents DESC, customer ASC`. "
            "Put only the query in a single ```sql code block and keep the explanation brief."
        ),
    },
    {
        "id": "T17", "name": "sql_active_by_plan", "category": "sql",
        "prompt": (
            "Given SQLite table `accounts(id INTEGER, plan TEXT, status TEXT)`, "
            "write a single SQL query returning `plan` and `active_count` (count of rows with `status = 'active'`) "
            "grouped by `plan`, ordered by `plan ASC`. Put only the query in a single ```sql code block and keep the explanation brief."
        ),
    },
    {
        "id": "T18", "name": "sql_daily_net", "category": "sql",
        "prompt": (
            "Given SQLite table `payments(id INTEGER, day TEXT, kind TEXT, cents INTEGER)` where `kind` is `'charge'` or `'refund'`, "
            "write a single SQL query returning `day` and `net_cents` (sum of `cents` for charges minus sum of `cents` for refunds) "
            "grouped by `day`, ordered by `day ASC`. Put only the query in a single ```sql code block and keep the explanation brief."
        ),
    },

    # --- 3 Bug-Fix Tasks (auto-tested Python!) ---
    {
        "id": "T19", "name": "fix_sum_even", "category": "code",
        "prompt": (
            "Fix the bug in this Python function `sum_even(nums)` so it returns the sum of all even integers in `nums`:\n"
            "```python\n"
            "def sum_even(nums):\n"
            "    total = 0\n"
            "    for x in nums:\n"
            "        if x % 2 == 1:\n"
            "            total += x\n"
            "    return total\n"
            "```\n"
            "Put the fixed complete function in a single ```python code block and keep the explanation brief."
        ),
        "func": "sum_even",
    },
    {
        "id": "T20", "name": "fix_word_counts", "category": "code",
        "prompt": (
            "Fix this Python function `word_counts(text)` so it counts lowercase alphanumeric words (using `re.findall(r'[a-z0-9]+', text.lower())`) "
            "and returns a `{word: count}` dict:\n"
            "```python\n"
            "def word_counts(text):\n"
            "    counts = {}\n"
            "    for w in text.split():\n"
            "        counts[w] = 1\n"
            "    return counts\n"
            "```\n"
            "Put the fixed complete function in a single ```python code block and keep the explanation brief."
        ),
        "func": "word_counts",
    },
    {
        "id": "T21", "name": "fix_unique_preserve", "category": "code",
        "prompt": (
            "Fix this Python function `unique_preserve(items)` so it returns a new list with duplicates removed "
            "while preserving first-appearance order (items are hashable) without mutating `items`:\n"
            "```python\n"
            "def unique_preserve(items):\n"
            "    return list(set(items))\n"
            "```\n"
            "Put the fixed complete function in a single ```python code block and keep the explanation brief."
        ),
        "func": "unique_preserve",
    },

    # --- 2 Regex / Parsing Tasks (auto-tested Python!) ---
    {
        "id": "T22", "name": "extract_hosts", "category": "code",
        "prompt": (
            "Write a Python function `extract_hosts(text)` using `re` that finds all `https://` URLs in `text` "
            "and returns a list of their lowercase hostnames (without port or path), in order of appearance with duplicates removed. "
            "Put the complete function in a single ```python code block and keep the explanation brief."
        ),
        "func": "extract_hosts",
    },
    {
        "id": "T23", "name": "parse_ports", "category": "code",
        "prompt": (
            "Write a Python function `parse_ports(spec)` that parses a comma-separated string of port numbers and inclusive ranges "
            "like `'80, 443, 8000-8002'` into a sorted list of unique integers `[80, 443, 8000, 8001, 8002]`. "
            "Empty or whitespace-only string returns `[]`. "
            "Put the complete function in a single ```python code block and keep the explanation brief."
        ),
        "func": "parse_ports",
    },

    # --- 7 Structured Engineering Calculation & Logic Tasks (exact JSON auto-graded!) ---
    {
        "id": "T24", "name": "calc_sla_downtime", "category": "json",
        "prompt": (
            "A service guarantees 99.95% uptime over a 30-day month (each day has 1,440 minutes). "
            "Calculate the exact maximum allowed downtime in minutes. "
            "Reply with a brief explanation and end with a ```json block: `{\"allowed_minutes\": <number>}`."
        ),
        "expected": {"allowed_minutes": 21.6},
    },
    {
        "id": "T25", "name": "calc_api_bill", "category": "json",
        "prompt": (
            "An LLM API charges $2.50 per 1,000,000 input tokens and $10.00 per 1,000,000 output tokens. "
            "A customer sent 1,600,000 input tokens and received 450,000 output tokens. "
            "Compute the exact total cost in USD. "
            "Reply with a brief explanation and end with a ```json block: `{\"total_usd\": <number>}`."
        ),
        "expected": {"total_usd": 8.5},
    },
    {
        "id": "T26", "name": "calc_storage_tb", "category": "json",
        "prompt": (
            "A cluster stores 120 TB of raw customer data with a replication factor of 3. "
            "Operations requires keeping disk utilization at or below 75% (so total capacity >= replicated / 0.75). "
            "What is the minimum total cluster capacity in TB (exact integer)? "
            "Reply with a brief explanation and end with a ```json block: `{\"min_capacity_tb\": <integer>}`."
        ),
        "expected": {"min_capacity_tb": 480},
    },
    {
        "id": "T27", "name": "logic_deploy_order", "category": "json",
        "prompt": (
            "Five services must be deployed sequentially respecting dependencies: "
            "`api` depends on `db` and `cache`; `worker` depends on `db` and `queue`; "
            "`web` depends on `api`; `queue` depends on `cache`; `cache` depends on `db`. "
            "Find the valid deployment order where `api` is deployed before `worker` whenever both are ready. "
            "Reply briefly and end with a ```json block: `{\"order\": [\"...\", \"...\", \"...\", \"...\", \"...\"]}`."
        ),
        "expected": {"order": ["db", "cache", "api", "queue", "web", "worker"]},
    },
    {
        "id": "T28", "name": "calc_audit_catch", "category": "json",
        "prompt": (
            "Out of 100 API requests, 10 were silently downgraded. A customer picks 2 requests uniformly at random WITHOUT replacement. "
            "What is the exact probability (as a reduced fraction `num/den`) that AT LEAST ONE of the 2 picked requests was downgraded? "
            "Reply briefly and end with a ```json block: `{\"num\": <int>, \"den\": <int>}`."
        ),
        "expected": {"num": 19, "den": 99},
    },
    {
        "id": "T29", "name": "calc_gpu_batches", "category": "json",
        "prompt": (
            "An H800 proves 2 requests per FL2 batch in 34 seconds per batch, and then runs one 270-second HiddenZK proof "
            "covering all 10 requests in the round (5 FL2 batches + 1 HiddenZK proof sequentially). "
            "What is the total wall time in seconds for one 10-request round, and the average seconds per request? "
            "Reply briefly and end with a ```json block: `{\"round_seconds\": <int>, \"per_request_seconds\": <number>}`."
        ),
        "expected": {"round_seconds": 440, "per_request_seconds": 44},
    },
    {
        "id": "T30", "name": "extract_incident_json", "category": "json",
        "prompt": (
            "Extract structured facts from this note into JSON:\n"
            "'Incident INC-402 started at 14:10 UTC when cache node us-east-3 ran out of memory. "
            "Failover completed at 14:22 UTC, resulting in 12 minutes of elevated 503 errors affecting 380 users.'\n"
            "End with a ```json block having exact keys: "
            "`{\"incident_id\": \"...\", \"duration_minutes\": <int>, \"affected_users\": <int>, \"node\": \"...\"}`."
        ),
        "expected": {
            "incident_id": "INC-402",
            "duration_minutes": 12,
            "affected_users": 380,
            "node": "us-east-3",
        },
    },
]

# Fix T27 prompt count (6 services: db, cache, api, queue, web, worker)
TASKS[26]["prompt"] = (
    "Six services (`db`, `cache`, `api`, `queue`, `web`, `worker`) must be deployed sequentially respecting dependencies: "
    "`cache` depends on `db`; `api` depends on `db` and `cache`; `queue` depends on `cache`; "
    "`web` depends on `api`; `worker` depends on `db` and `queue`. "
    "When multiple services are ready at the same step, always pick the lexicographically smallest name first. "
    "Reply briefly and end with a ```json block: `{\"order\": [\"...\", ...]}`."
)
# Lexicographical Kahn's order:
# ready: [db] -> db
# ready: [cache] -> cache
# ready: [api, queue] -> api
# ready: [queue, web] -> queue
# ready: [web, worker] -> web
# ready: [worker] -> worker
TASKS[26]["expected"] = {"order": ["db", "cache", "api", "queue", "web", "worker"]}

# Also verify T28 math:
# P(at least 1 of 2 in 10/100) = 1 - (90/100)*(89/99) = 1 - 8010/9900 = 1890/9900 = 21/110!
# GOOD CATCH!! (10*90*2 + 10*9)/9900 = 1890/9900 = 21/110!
TASKS[27]["expected"] = {"num": 21, "den": 110}


def extract_code(text: str, lang: str = "python") -> str | None:
    blocks = re.findall(rf"```{lang}\s*\n(.*?)```", text, re.S | re.I)
    if blocks:
        return blocks[-1].strip()
    blocks = re.findall(r"```\s*\n(.*?)```", text, re.S)
    return blocks[-1].strip() if blocks else None


def run_code_tests(name: str, code: str) -> tuple[bool, str]:
    ns: dict = {}
    try:
        exec(compile(code, f"<{name}>", "exec"), ns)
    except Exception as e:
        return False, f"compile/exec error: {e}"
    fn = ns.get(name)
    if not callable(fn):
        return False, f"function {name} not defined"

    try:
        if name == "merge_outages":
            inp = [[5, 8], [1, 3], [3, 5], [10, 12], [11, 15]]
            orig = [x[:] for x in inp]
            assert fn(inp) == [[1, 8], [10, 15]]
            assert inp == orig
            assert fn([]) == []
            assert fn([[2, 4]]) == [[2, 4]]
        elif name == "restock":
            s, m = {"A": 3, "B": 5, "C": 1}, {"A": 5, "B": 5, "D": 2}
            s0, m0 = dict(s), dict(m)
            assert fn(s, m) == {"A": 2, "D": 2}
            assert s == s0 and m == m0
            assert fn({}, {"X": 0}) == {}
        elif name == "group_by_status":
            rows = [["j1", "ok"], ["j2", "fail"], ["j3", "ok"], ["j4", "pending"]]
            orig = [x[:] for x in rows]
            assert fn(rows) == {"ok": ["j1", "j3"], "fail": ["j2"], "pending": ["j4"]}
            assert rows == orig
            assert fn([]) == {}
        elif name == "missing_parts":
            r = [4, 2, 2, 0, 9, -1]
            orig = list(r)
            assert fn(5, r) == [1, 3, 5]
            assert r == orig
            assert fn(3, [1, 2, 3]) == []
            assert fn(0, []) == []
        elif name == "first_duplicate":
            inp = ["  ", "Alice@X.com", "bob@x.com", " alice@x.com ", "BOB@X.COM"]
            orig = list(inp)
            assert fn(inp) == "alice@x.com"
            assert inp == orig
            assert fn(["a@b.com", "  "]) is None
            assert fn(["a", "b", "b", "a"]) == "b"
        elif name == "sort_semver":
            inp = ["1.10.0", "1.2.9", "1.2.10", "0.9.9", "2.0.0"]
            orig = list(inp)
            assert fn(inp) == ["0.9.9", "1.2.9", "1.2.10", "1.10.0", "2.0.0"]
            assert inp == orig
            assert fn([]) == []
        elif name == "clamp_values":
            inp = [-5, 0, 3, 10, 15]
            orig = list(inp)
            assert fn(inp, 0, 10) == [0, 0, 3, 10, 10]
            assert inp == orig
            assert fn([], 0, 10) == []
        elif name == "invert_roles":
            inp = {"bob": ["dev", "ops"], "alice": ["dev", "dev"], "carol": []}
            orig = json.loads(json.dumps(inp))
            assert fn(inp) == {"dev": ["alice", "bob"], "ops": ["bob"]}
            assert inp == orig
            assert fn({}) == {}
        elif name == "retry_delays":
            assert fn(5, 1, 10) == [1, 2, 4, 8, 10]
            assert fn(0, 1, 10) == []
            assert fn(3, 5, 5) == [5, 5, 5]
        elif name == "top_k_errors":
            c = ["E500", "E404", "E500", "E400", "E404", "E403"]
            orig = list(c)
            assert fn(c, 2) == [("E404", 2), ("E500", 2)]
            assert fn(c, 3) == [("E404", 2), ("E500", 2), ("E400", 1)]
            assert fn(c, 0) == []
            assert c == orig
        elif name == "diff_env":
            o, n = {"A": "1", "B": "2", "C": "3"}, {"B": "20", "C": "3", "D": "4"}
            o0, n0 = dict(o), dict(n)
            assert fn(o, n) == {"added": {"D": "4"}, "removed": ["A"], "changed": {"B": ["2", "20"]}}
            assert o == o0 and n == n0
        elif name == "running_total":
            inp = [2, -1, 5, 0, 4]
            orig = list(inp)
            assert fn(inp) == [2, 1, 6, 6, 10]
            assert inp == orig
            assert fn([]) == []
        elif name == "mask_secrets":
            cfg = {"host": "db", "api_key": "xyz", "port": 5432, "token": "abc"}
            orig = dict(cfg)
            assert fn(cfg, {"api_key", "token"}) == {"host": "db", "api_key": "***", "port": 5432, "token": "***"}
            assert cfg == orig
        elif name == "parse_kv_lines":
            txt = '# comment\n  \nHOST = 127.0.0.1\nTITLE = "hello=world"\nPORT=8080\n'
            assert fn(txt) == {"HOST": "127.0.0.1", "TITLE": "hello=world", "PORT": "8080"}
            assert fn("") == {}
        elif name == "window_averages":
            nums = [1, 2, 3, 4, 6]
            orig = list(nums)
            assert fn(nums, 3) == [2.0, 3.0, 4.33]
            assert fn([1, 2], 3) == []
            assert nums == orig
        elif name == "sum_even":
            assert fn([1, 2, 3, 4, -6, 0]) == 0
            assert fn([2, 4, 6]) == 12
            assert fn([1, 3, 5]) == 0
            assert fn([]) == 0
        elif name == "word_counts":
            assert fn("Hello, hello! API v2, api.") == {"hello": 2, "api": 2, "v2": 1}
            assert fn("") == {}
        elif name == "unique_preserve":
            inp = [3, 1, 2, 1, 3, 4, 2]
            orig = list(inp)
            assert fn(inp) == [3, 1, 2, 4]
            assert inp == orig
            assert fn([]) == []
        elif name == "extract_hosts":
            txt = "See https://API.Example.com:8443/v1, http://ignored.org, https://docs.site.io/a and https://api.example.com/v2."
            assert fn(txt) == ["api.example.com", "docs.site.io"]
            assert fn("no links here") == []
        elif name == "parse_ports":
            assert fn("80, 443, 8000-8002, 443") == [80, 443, 8000, 8001, 8002]
            assert fn("  ") == []
            assert fn("22") == [22]
        else:
            return False, f"unknown test {name}"
    except Exception as e:
        return False, f"assertion/runtime error: {e}"
    return True, "ok"


def run_sql_tests(name: str, sql: str) -> tuple[bool, str]:
    conn = sqlite3.connect(":memory:")
    cur = conn.cursor()
    try:
        if name == "sql_top_customers":
            cur.execute("CREATE TABLE invoices(id INTEGER, customer TEXT, status TEXT, amount_cents INTEGER)")
            cur.executemany("INSERT INTO invoices VALUES (?,?,?,?)", [
                (1, "Acme", "paid", 500), (2, "Acme", "paid", 700), (3, "Acme", "void", 9999),
                (4, "Beta", "paid", 1200), (5, "Core", "paid", 900), (6, "Delta", "paid", 1200),
            ])
            rows = cur.execute(sql).fetchall()
            assert rows == [("Acme", 1200), ("Beta", 1200)], f"got {rows}"
        elif name == "sql_active_by_plan":
            cur.execute("CREATE TABLE accounts(id INTEGER, plan TEXT, status TEXT)")
            cur.executemany("INSERT INTO accounts VALUES (?,?,?)", [
                (1, "pro", "active"), (2, "free", "active"), (3, "pro", "canceled"),
                (4, "pro", "active"), (5, "team", "active"), (6, "free", "inactive"),
            ])
            rows = cur.execute(sql).fetchall()
            assert rows == [("free", 1), ("pro", 2), ("team", 1)], f"got {rows}"
        elif name == "sql_daily_net":
            cur.execute("CREATE TABLE payments(id INTEGER, day TEXT, kind TEXT, cents INTEGER)")
            cur.executemany("INSERT INTO payments VALUES (?,?,?,?)", [
                (1, "2026-01-01", "charge", 1000), (2, "2026-01-01", "refund", 250),
                (3, "2026-01-02", "charge", 500), (4, "2026-01-03", "refund", 300),
            ])
            rows = cur.execute(sql).fetchall()
            assert rows == [("2026-01-01", 750), ("2026-01-02", 500), ("2026-01-03", -300)], f"got {rows}"
        else:
            return False, f"unknown sql test {name}"
    except Exception as e:
        return False, f"sql error: {e}"
    finally:
        conn.close()
    return True, "ok"


def grade_task(task: dict, visible_text: str) -> tuple[bool, str]:
    if not visible_text or not visible_text.strip():
        return False, "empty_visible"
    cat = task["category"]
    if cat == "code":
        code = extract_code(visible_text, "python")
        if not code:
            return False, "no_python_block"
        return run_code_tests(task["func"], code)
    if cat == "sql":
        sql = extract_code(visible_text, "sql")
        if not sql:
            return False, "no_sql_block"
        return run_sql_tests(task["name"], sql)
    if cat == "json":
        raw = extract_code(visible_text, "json")
        if not raw:
            m = re.findall(r"\{[^{}]+\}", visible_text)
            raw = m[-1] if m else None
        if not raw:
            return False, "no_json_block"
        try:
            got = json.loads(raw)
        except Exception as e:
            return False, f"json parse error: {e}"
        exp = task["expected"]
        for k, v in exp.items():
            if k not in got:
                return False, f"missing key {k}"
            gv = got[k]
            if isinstance(v, (int, float)) and isinstance(gv, (int, float)):
                if abs(gv - v) > 1e-6:
                    return False, f"{k}: got {gv}, expected {v}"
            elif gv != v:
                return False, f"{k}: got {gv!r}, expected {v!r}"
        return True, "ok"
    return False, f"unknown category {cat}"


if __name__ == "__main__":
    print(f"Loaded {len(TASKS)} tasks: "
          f"{sum(t['category']=='code' for t in TASKS)} code, "
          f"{sum(t['category']=='sql' for t in TASKS)} sql, "
          f"{sum(t['category']=='json' for t in TASKS)} json")
