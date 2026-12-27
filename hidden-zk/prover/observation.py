"""Host checks + minimal lifecycle log for the one-card H800 run."""
import json
import os
from pathlib import Path
import re
import resource
import signal
import subprocess
import time

from capacity import GIB, estimate, measured

CGROUP = Path("/sys/fs/cgroup")
MIN_DATA = 512 * 2**20
MIN_ROOT = 512 * 2**20


def read_events(root=CGROUP):
    return {k: int(v) for k,v in (s.split() for s in (root/"memory.events").read_text().splitlines())}


def new_oom(before, now):
    return any(now[k] > before[k] for k in ("oom", "oom_kill", "max"))


def free_bytes(path):
    stat = os.statvfs(path)
    return stat.f_bavail * stat.f_frsize


def assess(*, anon, shmem, high, maximum, trace, guard, gpu_used, data, overlay, shm, card, count, halted, events):
    if type(guard) not in (float, int) or not 0 < guard <= 112:
        raise ValueError("memory guard outside the deployment envelope")
    budget = estimate(anon, shmem, high, maximum, int(guard*GIB), measured(trace), 4*GIB)
    reasons = [k for k,v in {
        "host_reservation": budget["admission"] != "FITS_ESTIMATE",
        "gpu_occupied": gpu_used >= GIB, "wrong_device": card != "NVIDIA H800 PCIe" or count != 1,
        "site_halted":halted, "data_volume":data < MIN_DATA, "root_volume":overlay < MIN_ROOT,
        "tmpfs":shm < 2*GIB, "cgroup_event":any(events[k] for k in ("max","oom","oom_kill"))
    }.items() if v]
    return dict(utc=time.time(),admission="HOLD" if reasons else "FITS_ESTIMATE",reasons=reasons,
                reservation=budget, gpu_used=gpu_used, name=card,count=count, free_data=data,
                free_root=overlay,free_shm=shm,events=events)


def inspect(nv, card, guard):
    mem = dict((k,int(v)) for k,v in (s.split() for s in (CGROUP/"memory.stat").read_text().splitlines()))
    return assess(anon=mem["anon"], shmem=mem["shmem"], high=int((CGROUP/"memory.high").read_text()),
                  maximum=int((CGROUP/"memory.max").read_text()), trace=Path(__file__).with_name("memory-traces.json"),
                  guard=guard, gpu_used=nv.nvmlDeviceGetMemoryInfo(card).used, data=free_bytes(Path(__file__).parent),
                  overlay=free_bytes("/root"),shm=free_bytes("/dev/shm"),card=nv.nvmlDeviceGetName(card),
                  count=nv.nvmlDeviceGetCount(),halted=(Path(os.environ["SITE"])/"private/HALTED").exists(),
                  events=read_events())


def child_cpu():
    x = resource.getrusage(resource.RUSAGE_CHILDREN)
    return round(x.ru_utime+x.ru_stime, 6)


def proc_summary(pid):
    # No command lines, environment, work paths, inputs, keys or private spans.
    try:
        raw=Path(f"/proc/{pid}/status").read_text()
    except (FileNotFoundError, ProcessLookupError):
        return {}
    return {k:int(v) for k,v in re.findall(r"^(VmRSS|VmHWM|Threads|RssAnon|VmSwap):\s+(\d+)",raw,re.M)}


class Trace:
    def __init__(self, path, root=CGROUP):
        self.path=path
        self.root=root
        self.initial=read_events(root)
        self.start=time.monotonic()
        self.cpu=child_cpu()
        self.sent=[]
        self.maximum={}
        self.samples=0
        self.record("begin",round_id=os.environ.get("SERVE_AUDIT_ROUND"))

    def record(self, event, **fields):
        item=dict(utc=time.time(), elapsed_s=time.monotonic()-self.start,event=event,**fields)
        with open(os.open(self.path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600),"ab",buffering=0) as log:
            log.write((json.dumps(item, separators=(",",":"))+"\n").encode())
            os.fsync(log.fileno())

    def observe(self, child):
        values=proc_summary(child.pid)
        for k,v in values.items():
            self.maximum[k]=max(self.maximum.get(k,0),v)
        self.samples+=1
        return new_oom(self.initial, read_events(self.root))

    def terminate(self, child, reason):
        if child.poll() is not None:
            # A dead leader can leave a live descendant in its private group.
            try:
                os.killpg(child.pid, 0)
            except ProcessLookupError:
                return
        try:
            self.record("kill_intent",reason=reason,signal=int(signal.SIGKILL))
        finally:
            try:
                os.killpg(child.pid, signal.SIGKILL)
                sent=True
            except ProcessLookupError:
                sent=False
            if sent:
                self.sent.append(reason)
        self.record("kill_result",reason=reason,sent=sent)

    def finish(self, child, stage, signal_in, ok, eof):
        # Preserve a natural status before deciding whether to kill a live server.
        before=child.poll() if child is not None else None
        if child is not None and before is None and eof:
            try:
                before=child.wait(timeout=1)
            except subprocess.TimeoutExpired:
                pass
        self.record("before_cleanup",status=before,stage=stage,inbound_signal=signal_in,
                    proof_ready=ok,stream_eof=eof,pre_cleanup_kills=list(self.sent))
        if child is not None:
            self.terminate(child,"cleanup" if before is None else "remaining_group")
            status=child.wait()
        else:
            status=None
        ending=read_events(self.root)
        delta={k:v-self.initial[k] for k,v in ending.items()}
        self.record("reaped",returncode=status,signal=-status if status is not None and status < 0 else None,
                    kill_reasons=self.sent,observations=self.samples,observed_max_kib_or_threads=self.maximum,
                    reaped_child_cpu_s=round(child_cpu()-self.cpu,6),memory_events_delta=delta)
        return new_oom(self.initial,ending)


if __name__ == "__main__":
    # Operator calls this only within both reservations. No device work is dispatched.
    import pynvml as nv
    nv.nvmlInit()
    try:
        result=inspect(nv,nv.nvmlDeviceGetHandleByIndex(0),112)
        print(json.dumps(result,sort_keys=True))
        raise SystemExit(75 if result["reasons"] else 0)
    finally:
        nv.nvmlShutdown()
