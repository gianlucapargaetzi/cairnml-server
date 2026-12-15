"""Records the runs the export test reads back (docs/e2e_testing/E2E.md, the export): a run with two scalar series, one
series longer than a page of events, three text lines, a plot, a debug image, two file artifacts, one artifact stored
outside CairnML and an output model; and a second run of the same name in a second project whose name collides with the
first after the export's safe name.

The last line is JSON with the ids and the digests the test compares.
"""

import argparse
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).parent))
from common import deterministic_bytes, file_digest, report  # noqa: E402

from cairnml import OutputModel, Task  # noqa: E402

LONG_SERIES = 1200


def main() -> None:
    parser = argparse.ArgumentParser(description="record the runs the export test reads back")
    parser.add_argument("--project", required=True)
    parser.add_argument("--other-project", required=True)
    parser.add_argument("--name", required=True)
    parser.add_argument("--work", required=True)
    args = parser.parse_args()

    work = Path(args.work)
    work.mkdir(parents=True, exist_ok=True)
    kept = work / "kept.bin"
    kept.write_bytes(deterministic_bytes(50_000, seed=11))
    doomed = work / "doomed.bin"
    doomed.write_bytes(deterministic_bytes(40_000, seed=12))
    weights = work / "weights.pt"
    weights.write_bytes(deterministic_bytes(30_000, seed=13))

    task = Task.init(project_name=args.project, task_name=args.name, reuse_last_task_id=False)
    logger = task.get_logger()
    for step in range(5):
        logger.report_scalar(title="loss", series="train", value=1.0 / (step + 1), iteration=step)
        logger.report_scalar(title="loss", series="val", value=2.0 / (step + 1), iteration=step)
    for step in range(LONG_SERIES):
        logger.report_scalar(title="long", series="s", value=float(step), iteration=step)
    for index in range(3):
        logger.report_text(f"export line {index}")
    logger.report_scatter2d(title="roc", series="a", scatter=[[0, 0], [1, 1]], iteration=0)
    logger.report_image(
        title="debug", series="gradient", iteration=0, image=np.tile(np.arange(16, dtype=np.uint8), (16, 1))
    )
    task.upload_artifact("kept", artifact_object=str(kept), wait_on_upload=True)
    task.upload_artifact("doomed", artifact_object=str(doomed), wait_on_upload=True)
    task.upload_artifact("outside", artifact_object="s3://elsewhere/outside.bin", wait_on_upload=True)
    model = OutputModel(task=task, framework="PyTorch", name=f"{args.name}-model")
    model.update_weights(weights_filename=str(weights), auto_delete_file=False, iteration=1)
    task.flush(wait_for_uploads=True)
    main_id = task.id
    task.close()

    second = Task.init(project_name=args.other_project, task_name=args.name, reuse_last_task_id=False)
    second.get_logger().report_scalar(title="loss", series="train", value=0.5, iteration=0)
    second.flush(wait_for_uploads=True)
    second_id = second.id
    second.close()

    report(
        {
            "task_id": main_id,
            "second_task_id": second_id,
            "model_id": model.id,
            "digests": {"kept": file_digest(kept), "doomed": file_digest(doomed), "weights": file_digest(weights)},
            "long_series": LONG_SERIES,
        }
    )


if __name__ == "__main__":
    main()
