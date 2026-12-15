"""Optional, separately authorized Google smoke test. The default suite never calls Google."""

import os
import time
from dataclasses import replace
from pathlib import Path

import pytest

from app.config import Config
from app.experiments import Run
from app.main import InstanceLock
from app.models.spec import DEFAULT_GOOGLE_MODEL, GenerationSpec
from app.processing.images import inspect_bytes
from app.service import Workbench
from app.storage.repository import Repository


@pytest.mark.live
def test_google_live_single_image(request):
    if not request.config.getoption("--run-live") or any(
        os.getenv(name) != "I_ACCEPT_API_CHARGES"
        for name in ("WORKBENCH_RUN_LIVE", "WORKBENCH_RUN_GOOGLE_LIVE")
    ):
        pytest.skip("Google requires separate explicit authorization for a single paid request.")
    config = Config(data_dir=Path(os.getenv("WORKBENCH_LIVE_DATA_DIR", ".validation/live-google")))
    if not config.key_for("google"):
        pytest.fail("Google live test authorized but no Gemini Developer API key is configured.")
    config.settings = replace(config.settings, max_retries=0)
    spec = GenerationSpec.for_google(
        "A blue ceramic teacup on a white table in a studio photograph.",
        model=os.getenv("WORKBENCH_GOOGLE_LIVE_MODEL", DEFAULT_GOOGLE_MODEL),
    )
    with InstanceLock(config.data_dir / ".instance.lock"):
        workbench = Workbench(config)
        try:
            plan = workbench.prepare("Single Google live smoke test", [Run(spec, 1, 1)])
            assert plan.total is not None
            print(f"One {spec.model} {spec.size} request, estimated ${plan.total:.6f}. Retries disabled.")
            experiment = workbench.submit(plan.id, confirmed=True)
            while workbench.snapshot()["status"] in ("queued", "running"):
                time.sleep(0.25)
            assert workbench.snapshot()["status"] == "completed"
        finally:
            workbench.close()
        repo = Repository(config.data_dir, config.timezone)
        (record,) = repo.requests(experiment)
        assert record["status"] == "succeeded" and record["attempts"] == 1
        assert record["spec"]["provider"] == "google" and record["spec"]["model"] == spec.model
        assert record["response"].get("usage"), "Google did not report token usage."
        outputs = repo.images(experiment=experiment)
        assert len(outputs) == record["output_count"] > 0
        for row in outputs:
            saved = repo.image(row["id"])
            info = inspect_bytes(repo.image_path(row["id"]).read_bytes())
            assert (info.width, info.height, info.format, info.sha256) == (
                saved["width"],
                saved["height"],
                saved["format"],
                saved["sha256"],
            )
