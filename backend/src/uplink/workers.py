"""Run the selected background tasks under per-database ownership locks."""

import threading
import time
from contextlib import closing

# Keep these stable across upgrades and keep them distinct from schema/GC locks.
LOCKS = {"replication": 71101, "maintenance": 71102, "backup": 71103}


def tasks(role, backups):
    if role == "worker":
        return ["replication", "maintenance"] + (["backup"] if backups else [])
    if role not in LOCKS or (role == "backup" and not backups):
        raise ValueError("Invalid background role or disabled backup")
    return [role]


def supervise(connect, jobs):
    # A replacement must wait before resetting interrupted jobs. Session locks
    # span transactions, so this connection must never use transaction pooling.
    with closing(connect()) as owner:
        owner.autocommit = True
        for task in sorted(jobs):
            while not owner.execute(
                "select pg_try_advisory_lock(?)", (LOCKS[task],)
            ).fetchone()[0]:
                print("Waiting for worker ownership", task, flush=True)
                time.sleep(2)
        threads = []
        for task, runners in jobs.items():
            print("Starting worker", task, flush=True)
            for run in runners:
                thread = threading.Thread(target=run, name=task, daemon=True)
                thread.start()
                threads.append(thread)
        while True:
            time.sleep(3)
            # Exit on connection loss or a dead task so Kubernetes restarts us.
            owner.execute("select 1")
            for thread in threads:
                if not thread.is_alive():
                    raise RuntimeError(f"{thread.name} task stopped")
