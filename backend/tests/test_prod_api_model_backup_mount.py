"""TM-029: the prod api must see the model-backup record the worker writes, read-only.

The support bundle's "backup" section runs in the api container and reads MODEL_BACKUP_DIR/last-run.json.
Without the mount it always answered "unavailable" although the worker's backup job ran fine."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PATH = "/app/data/model_backups"


def _service_block(name: str) -> str:
    compose = (ROOT / "docker-compose.prod.yml").read_text(encoding="utf-8")
    return (
        compose.split(f"\n  {name}:", 1)[1].split("\n\n", 1)[0]
        if name == "api"
        else compose.split(f"\n  {name}:", 1)[1].split("\n  frontend:", 1)[0]
    )


def test_api_mounts_the_model_backup_volume_read_only_at_the_worker_path():
    api = _service_block("api")
    assert f"MODEL_BACKUP_DIR: {PATH}" in api
    assert f"- model_backups:{PATH}:ro" in api


def test_only_the_worker_can_write_the_model_backup_volume():
    worker = _service_block("worker")
    assert f"- model_backups:{PATH}\n" in worker + "\n"
    assert f"model_backups:{PATH}:ro" not in worker
