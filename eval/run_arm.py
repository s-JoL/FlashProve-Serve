"""Execute one experimental arm (native direct vLLM or FlashProve-Serve SDK via gateway) on the 30 clean tasks."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import sys
import time
from pathlib import Path

import httpx
from tasks import SYSTEM_PROMPT, TASKS, grade_task


def run_native(args):
    """Run direct native vLLM /v1/chat/completions (baseline throughput + quality)."""
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    token = Path(args.token_file).read_text().strip()
    tasks = TASKS[: args.limit] if args.limit else TASKS
    results = []
    t_all0 = time.perf_counter()

    with httpx.Client(base_url=args.url, trust_env=False, headers={"Authorization": f"Bearer {token}"}, timeout=600) as h:
        def one_native(task):
            messages = [
                {"role": "system", "content": SYSTEM_PROMPT.rstrip("\n")},
                {"role": "user", "content": task["prompt"]},
            ]
            body = {
                "model": args.model,
                "messages": messages,
                "temperature": 0,
                "top_p": 1,
                "max_tokens": 7500,
                "stream": True,
                "stream_options": {"include_usage": True},
            }
            t0 = time.perf_counter()
            ttft = None
            chunks = []
            finish = None
            usage = {}
            with h.stream("POST", "/v1/chat/completions", json=body) as r:
                r.raise_for_status()
                for line in r.iter_lines():
                    if not line.startswith("data: "):
                        continue
                    data = line[6:]
                    if data == "[DONE]":
                        break
                    ev = json.loads(data)
                    if ev.get("usage"):
                        usage = ev["usage"]
                    for ch in ev.get("choices") or []:
                        delta = ch.get("delta") or {}
                        c = delta.get("content") or ""
                        if c:
                            if ttft is None:
                                ttft = time.perf_counter() - t0
                            chunks.append(c)
                        if ch.get("finish_reason"):
                            finish = ch["finish_reason"]
            elapsed = time.perf_counter() - t0
            raw = "".join(chunks)
            if "</think>" in raw:
                visible = raw.split("</think>", 1)[1].strip()
            else:
                visible = raw.strip()
            passed, reason = grade_task(task, visible)
            row = {
                "task_id": task["id"],
                "name": task["name"],
                "category": task["category"],
                "finish": finish,
                "passed": passed,
                "grade_reason": reason,
                "elapsed_s": round(elapsed, 3),
                "ttft_s": round(ttft, 3) if ttft is not None else None,
                "prompt_tokens": usage.get("prompt_tokens"),
                "completion_tokens": usage.get("completion_tokens"),
                "visible_chars": len(visible),
                "visible": visible,
            }
            print(
                f"[native] {task['id']} {task['name']:20s} finish={finish:6s} "
                f"tok={str(row['completion_tokens']):>4s} t={elapsed:5.1f}s pass={passed} ({reason})",
                flush=True,
            )
            return row

        if args.concurrency <= 1:
            results = [one_native(t) for t in tasks]
        else:
            with ThreadPoolExecutor(max_workers=args.concurrency) as ex:
                results = list(ex.map(one_native, tasks))

    wall = time.perf_counter() - t_all0
    summary = {
        "arm": "native_8b",
        "tasks": len(results),
        "wall_s": round(wall, 3),
        "stopped_nonempty": sum(r["finish"] == "stop" and r["visible_chars"] > 0 for r in results),
        "passed": sum(r["passed"] for r in results),
        "total_completion_tokens": sum(r["completion_tokens"] or 0 for r in results),
        "avg_completion_tokens": round(sum(r["completion_tokens"] or 0 for r in results) / max(1, len(results)), 1),
        "avg_ttft_s": round(sum(r["ttft_s"] or 0 for r in results) / max(1, len(results)), 4),
        "tok_per_s": round(sum(r["completion_tokens"] or 0 for r in results) / max(1e-6, wall), 2),
        "rows": results,
    }
    (out_dir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n")
    print(
        f"=== NATIVE SUMMARY: {summary['stopped_nonempty']}/{summary['tasks']} stop+nonempty, "
        f"{summary['passed']}/{summary['tasks']} pass, avg_tok={summary['avg_completion_tokens']}, "
        f"wall={summary['wall_s']}s, tok/s={summary['tok_per_s']} ===",
        flush=True,
    )


def run_gateway(args):
    """Run an arm through the real FlashProve-Serve OpenAI-compatible SDK Client."""
    from fl2serve_client import Client, Profile, Verdict

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    profile = Profile.load(Path(args.profile_dir))
    profile_sha = hashlib.sha256((Path(args.profile_dir) / "profile.json").read_bytes()).hexdigest()
    token = Path(args.token_file).read_text().strip()
    sys_len = profile["system_lengths"][profile["system_active"]]

    task_ids = set(args.tasks.split(",")) if args.tasks else None
    tasks = [t for t in TASKS if (task_ids is None or t["id"] in task_ids)]
    if args.limit:
        tasks = tasks[: args.limit]

    results = []
    t_all0 = time.perf_counter()

    def one_gateway(task):
        t_dir = out_dir / "items" / task["id"]
        t_dir.mkdir(parents=True, exist_ok=True)
        prompt = [{"role": "user", "content": task["prompt"]}]
        pub_len = len(profile.renderer.public_tokens(prompt))
        max_tok = profile["max_context"] - pub_len - sys_len
        assert max_tok > 2000, f"unexpected small max_tok={max_tok}"

        with Client(args.url, profile, t_dir / "records", api_key=token, timeout=600) as client:
            t0 = time.perf_counter()
            res = client.chat.completions.create(
                messages=prompt,
                temperature=0,
                max_tokens=max_tok,
            )
            elapsed = time.perf_counter() - t0
        ch = res.choices[0]
        visible = (ch.message.content or "").strip()
        finish = ch.finish_reason
        _, st1 = res.record.check_stage1(profile)
        usage = st1.receipt["usage"]
        verdict = res.report.verdict.name if hasattr(res.report.verdict, "name") else str(res.report.verdict)
        passed, reason = grade_task(task, visible)

        row = {
            "arm": args.arm,
            "task_id": task["id"],
            "name": task["name"],
            "category": task["category"],
            "req_id": res.record.req_id,
            "finish": finish,
            "stage1_verdict": verdict,
            "passed": passed,
            "grade_reason": reason,
            "elapsed_s": round(elapsed, 3),
            "usage": usage,
            "visible_chars": len(visible),
            "visible": visible,
        }
        (t_dir / "delivery.json").write_text(json.dumps(row, ensure_ascii=False, indent=2) + "\n")
        print(
            f"[{args.arm}] {task['id']} {task['name']:20s} req={res.record.req_id[:8]} "
            f"finish={finish:6s} think={usage['hidden_reasoning']:4d} vis={usage['visible']:4d} "
            f"s1={verdict} pass={passed} ({reason})",
            flush=True,
        )
        assert res.report.verdict == Verdict.VERIFIED, f"Stage 1 failed unexpectedly: {res.report.as_dict()}"
        return row

    if args.concurrency <= 1:
        results = [one_gateway(t) for t in tasks]
    else:
        with ThreadPoolExecutor(max_workers=args.concurrency) as ex:
            results = list(ex.map(one_gateway, tasks))

    wall = time.perf_counter() - t_all0
    tot_reply = sum(r["usage"]["hidden_reasoning"] + r["usage"]["visible"] for r in results)
    summary = {
        "arm": args.arm,
        "profile_sha256": profile_sha,
        "tasks": len(results),
        "wall_s": round(wall, 3),
        "stopped_nonempty": sum(r["finish"] == "stop" and r["visible_chars"] > 0 for r in results),
        "stage1_verified": sum(r["stage1_verdict"] == "VERIFIED" for r in results),
        "passed": sum(r["passed"] for r in results),
        "total_reply_tokens": tot_reply,
        "avg_reply_tokens": round(tot_reply / max(1, len(results)), 1),
        "avg_think_tokens": round(sum(r["usage"]["hidden_reasoning"] for r in results) / max(1, len(results)), 1),
        "avg_visible_tokens": round(sum(r["usage"]["visible"] for r in results) / max(1, len(results)), 1),
        "tok_per_s": round(tot_reply / max(1e-6, wall), 2),
        "rows": results,
    }
    (out_dir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n")
    print(
        f"=== {args.arm.upper()} SUMMARY: {summary['stopped_nonempty']}/{summary['tasks']} stop+nonempty, "
        f"{summary['passed']}/{summary['tasks']} pass, avg_reply={summary['avg_reply_tokens']} "
        f"(think={summary['avg_think_tokens']}, vis={summary['avg_visible_tokens']}), "
        f"wall={summary['wall_s']}s, tok/s={summary['tok_per_s']} ===",
        flush=True,
    )


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=("native", "gateway"), required=True)
    ap.add_argument("--arm", required=True)
    ap.add_argument("--url", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--token-file", required=True)
    ap.add_argument("--profile-dir", default="")
    ap.add_argument("--model", default="ds-r1-8b")
    ap.add_argument("--tasks", default="")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--concurrency", type=int, default=8)
    args = ap.parse_args()
    if args.mode == "native":
        run_native(args)
    else:
        run_gateway(args)


if __name__ == "__main__":
    main()
