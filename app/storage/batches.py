"""Durable Batch jobs and all-or-nothing cost reservations."""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime

from app.providers import batch_endpoint
from app.storage.budget import check_budget
from app.storage.repository import Repository, dump, now, uid
from app.storage.security import sanitize

REMOTE_TERMINAL = {"completed", "failed", "expired", "cancelled"}


class BatchStore:
    def __init__(self, repo: Repository):
        self.repo = repo

    def create(self, plan, pricing, budget):
        exp = uid()
        groups = defaultdict(list)
        for run, estimate in zip(plan.runs, plan.estimates, strict=True):
            groups[(run.spec.provider, run.spec.model, run.spec.operation)].append((run, estimate))
        with self.repo.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            local = datetime.now(self.repo.tz)
            stamp = now()
            check_budget(
                db,
                local.strftime("%Y-%m"),
                budget,
                ((run.spec.provider, est.usd) for run, est in zip(plan.runs, plan.estimates, strict=True)),
            )
            db.execute(
                "INSERT INTO experiments VALUES (?,?,?,?,?)",
                (exp, sanitize(plan.name), stamp, "batch_pending", dump([r.to_dict() for r in plan.runs])),
            )
            for (provider, model, operation), values in groups.items():
                job_id = uid()
                endpoint = batch_endpoint(provider, model, operation)
                db.execute(
                    """INSERT INTO batch_jobs
                    (id,experiment_id,model,endpoint,status,created_at,updated_at,provider_id)
                    VALUES (?,?,?,?,?,?,?,?)""",
                    (job_id, exp, model, endpoint, "prepared", stamp, stamp, provider),
                )
                for run, estimate in values:
                    db.execute(
                        """INSERT INTO requests
                        (id,experiment_id,config_index,sample_index,created_at,local_day,local_month,status,
                         spec_json,estimate_json,pricing_json,estimated_cost,processing_mode,batch_job_id,provider)
                        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                        (
                            uid(),
                            exp,
                            run.config_index,
                            run.sample_index,
                            stamp,
                            local.strftime("%Y-%m-%d"),
                            local.strftime("%Y-%m"),
                            "batch_pending",
                            dump(run.spec.to_dict()),
                            dump(estimate.to_dict()),
                            dump(pricing),
                            estimate.usd,
                            "batch",
                            job_id,
                            provider,
                        ),
                    )
        return exp

    def job(self, identity):
        with self.repo.connect() as db:
            row = db.execute("SELECT * FROM batch_jobs WHERE id=?", (identity,)).fetchone()
        if not row:
            raise ValueError("Select a saved Batch job.")
        return self.repo._unpack(dict(row))

    def check_budget(self, identity, budget):
        """Recheck a saved reservation if the guard changed before submission."""
        with self.repo.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            month = datetime.now(self.repo.tz).strftime("%Y-%m")
            rows = db.execute(
                "SELECT provider, local_month FROM requests WHERE batch_job_id=?", (identity,)
            ).fetchall()
            if not rows:
                raise ValueError("This Batch job has no saved requests.")
            # The initial complete reservation is already counted in the ledger.
            check_budget(
                db,
                month,
                budget,
                [(row["provider"], 0.0) for row in rows],
                prior_month=any(row["local_month"] != month for row in rows),
            )

    def requests(self, identity):
        with self.repo.connect() as db:
            rows = db.execute(
                "SELECT * FROM requests WHERE batch_job_id=? ORDER BY config_index,sample_index,id",
                (identity,),
            ).fetchall()
        return [self.repo._unpack(dict(row)) for row in rows]

    def update(self, identity, **values):
        if not values.keys() <= {
            "status",
            "remote_id",
            "input_file_id",
            "reference_files_json",
            "provider_json",
            "last_error_json",
            "import_state",
        }:
            raise ValueError("Invalid Batch update.")
        values["updated_at"] = now()
        with self.repo.connect() as db:
            db.execute(
                f"UPDATE batch_jobs SET {','.join(k + '=?' for k in values)} WHERE id=?",
                (*(dump(v) if k.endswith("_json") else sanitize(v) for k, v in values.items()), identity),
            )

    def request_states(self, identity, status, *, attempts=None, cost=None):
        with self.repo.connect() as db:
            db.execute(
                """UPDATE requests SET status=?, attempts=COALESCE(?, attempts),
                   calculated_cost=COALESCE(?, calculated_cost)
                   WHERE batch_job_id=? AND batch_result_sha256 IS NULL""",
                (status, attempts, cost, identity),
            )

    def reconcile_experiment(self, identity):
        job = self.job(identity)
        jobs = self.repo.batch_jobs(job["experiment_id"])
        if all(j["import_state"] == "complete" for j in jobs):
            rows = self.repo.requests(job["experiment_id"])
            if all(r["status"] == "cancelled" for r in rows):
                state = "cancelled"
            else:
                state = (
                    "completed" if all(r["status"] == "succeeded" for r in rows) else "completed_with_errors"
                )
        elif any(j["status"] in {"submission_unknown", "upload_failed", "create_failed"} for j in jobs):
            state = "batch_attention"
        elif all(j["status"] in REMOTE_TERMINAL for j in jobs):
            state = "batch_ready"
        else:
            state = "batch_pending"
        self.repo.set_experiment_status(job["experiment_id"], state)
