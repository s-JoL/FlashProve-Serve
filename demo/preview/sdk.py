# /// script
# requires-python = ">=3.12"
# dependencies = ["openai==3.76.1"]
# ///
"""Loopback provider simulation with real OpenAI SDK streams and CPU verification."""
import argparse
import json
import secrets
import subprocess
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from openai import DefaultHttpxClient, OpenAI

HERE = Path(__file__).resolve().parent
RECORDS = json.loads((HERE.parent / "live/records/records.json").read_bytes())
EVAL = ["efcfe863", "c76f2ce5", "ca845857"]
ORDERS = ["877ae415", "625a06b0", "95d66fa7", "a0a34ea2"]


def serve(records, token):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            if (self.path != "/v1/chat/completions" or
                    self.headers.get("Authorization") != "Bearer " + token):
                return self.send_error(403)
            try:
                length = int(self.headers["Content-Length"])
                if not 0 < length <= 8192:
                    raise ValueError
                request = json.loads(self.rfile.read(length))
                record = records[self.headers["X-Replay-Id"]]
                # The replay gateway restores the archived handshake. The
                # client sends only the ordinary OpenAI chat request fields.
                body = json.loads(record["body"])
                hand = body.pop("fp")
                if request != body:
                    raise ValueError
            except (TypeError, KeyError, ValueError):
                return self.send_error(400, "Only the supplied public fixtures are available")
            stream = record["stream"].encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Content-Length", str(len(stream)))
            self.send_header("X-Replay-Hand", json.dumps(hand))
            self.end_headers()
            self.wfile.write(stream)

    return ThreadingHTTPServer(("127.0.0.1", 0), Handler)


def collect(client, group, captured):
    for prefix in group:
        (rid,) = [key for key in RECORDS if key.startswith(prefix)]
        request = json.loads(RECORDS[rid]["body"])
        request.pop("fp")
        with client.chat.completions.with_streaming_response.create(
            **request, extra_headers={"X-Replay-Id": rid}
        ) as response:
            stream = b"".join(response.iter_bytes()).decode()
            hand = json.loads(response.headers["x-replay-hand"])
        captured[rid] = {"request": {**request, "fp": hand}, "stream": stream}
        events = [json.loads(line[6:]) for line in stream.splitlines() if line.startswith("data: {")]
        text = "".join(e["choices"][0]["delta"].get("content", "") for e in events if e["choices"])
        if events[-1]["fp_receipt"]["req_id"] != rid:
            raise ValueError("Wrong receipt ID")
        print(f'  {prefix}  {request["messages"][0]["content"]} → {text.strip()}', flush=True)


def verify(captured, *args):
    with tempfile.TemporaryDirectory() as folder:
        data = Path(folder) / "requests.json"
        data.write_text(json.dumps(captured), encoding="utf-8")
        run = subprocess.run(["node", str(HERE / "cli.mjs"), args[0], str(data), *args[1:]],
                             capture_output=True, text=True, encoding="utf-8", timeout=240)
        if run.returncode:
            raise RuntimeError(run.stderr)
        return json.loads(run.stdout)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pick", choices=[*ORDERS, "all", "ask"], default="all")
    parser.add_argument("--expect", metavar="SHA256", help="Require an externally pinned evaluator digest")
    parser.add_argument("--out", type=Path, help="Create a new JSON report")
    args = parser.parse_args()
    token = secrets.token_hex(24)
    captured = {}
    print("Local simulation · archived public streams · no fresh model calls")
    with serve(RECORDS, token) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            with OpenAI(base_url=f"http://127.0.0.1:{server.server_port}/v1", api_key=token,
                        max_retries=0, timeout=15, http_client=DefaultHttpxClient(trust_env=False)) as client:
                print("1 / Evaluator • checking batch 1", flush=True)
                collect(client, EVAL, captured)
                pin = verify(captured, "pin")
                print("    Evaluator SHA-256", pin["digest"])
                if args.expect and args.expect != pin["digest"]:
                    parser.error("Evaluator digest differs. No customer calls sent.")
                print("    Weight commitment", pin["anchor"]["identity"]["weights"])
                print("2 / Customer • receiving four signed streams")
                collect(client, ORDERS, captured)
        finally:
            server.shutdown()
    choice = args.pick
    if choice == "ask":
        choice = input("Choose an ID prefix above, or press Enter for all four > ").strip() or "all"
    if choice not in [*ORDERS, "all"]:
        parser.error("Choose one of the four displayed IDs")
    rid = "all" if choice == "all" else next(k for k in captured if k.startswith(choice))
    print("3 / Provider stopped • verifying locally against the evaluator report", flush=True)
    report = verify(captured, "capture", rid, pin["digest"])
    for row in report["results"]:
        print(f'  {row["id"][:8]}  {row["verdict"]:<12}  task {"pass" if row["task_pass"] else "fail"}',
              f'  received {row["delivered"]!r}, reference {row["reference"]!r}' if "reference" in row else "")
    if args.out:
        with args.out.open("x", encoding="utf-8") as f:
            json.dump(report, f, ensure_ascii=False, indent=2)
            f.write("\n")


if __name__ == "__main__":
    main()
