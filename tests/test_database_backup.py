import copy
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

CHART = Path(__file__).resolve().parents[1]
BACKUP_SCRIPT = CHART / "files" / "database-backup.py"


def run_backup(source, destination):
    assert BACKUP_SCRIPT.is_file(), "The database backup script must exist"
    return subprocess.run(
        [sys.executable, str(BACKUP_SCRIPT), str(source), str(destination)],
        capture_output=True,
        text=True,
        timeout=20,
    )


def test_snapshots_restore_committed_wal_data_without_overwriting(tmp_path):
    source = tmp_path / "database & reports ? #.sqlite3"
    destination = tmp_path / "snapshots"
    destination.mkdir()
    with sqlite3.connect(source) as writer:
        assert writer.execute("PRAGMA journal_mode=WAL").fetchone() == ("wal",)
        writer.execute("PRAGMA wal_autocheckpoint=0")
        writer.execute("CREATE TABLE notes (id INTEGER PRIMARY KEY, content TEXT)")
        writer.execute("INSERT INTO notes VALUES (1, 'Hello, world!')")
        writer.commit()
        assert Path(f"{source}-wal").stat().st_size > 0

        result = run_backup(source, destination)
        assert result.returncode == 0, result.stderr
        snapshots = list(destination.glob("*.sqlite3"))
        assert len(snapshots) == 1
        snapshot = snapshots[0]
        assert snapshot.stat().st_mode & 0o777 == 0o600

        writer.execute("INSERT INTO notes VALUES (2, 'After the snapshot')")
        writer.commit()
        with sqlite3.connect(snapshot) as restored:
            assert restored.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
            assert restored.execute("SELECT id, content FROM notes").fetchall() == [
                (1, "Hello, world!")
            ]
        assert writer.execute("SELECT count(*) FROM notes").fetchone() == (2,)

        result = run_backup(source, destination)
        assert result.returncode == 0, result.stderr
        snapshots = list(destination.glob("*.sqlite3"))
        assert len(snapshots) == 2
        new_snapshot = next(path for path in snapshots if path != snapshot)
        with sqlite3.connect(new_snapshot) as restored:
            assert restored.execute("SELECT id, content FROM notes").fetchall() == [
                (1, "Hello, world!"),
                (2, "After the snapshot"),
            ]
        with sqlite3.connect(snapshot) as restored:
            assert restored.execute("SELECT count(*) FROM notes").fetchone() == (1,)


def test_missing_database_fails_without_creating_an_empty_backup(tmp_path):
    source = tmp_path / "missing.sqlite3"
    destination = tmp_path / "snapshots"
    destination.mkdir()

    result = run_backup(source, destination)

    assert result.returncode != 0
    assert str(source) in result.stderr
    assert not source.exists()
    assert list(destination.iterdir()) == []


def test_corrupt_database_does_not_leave_a_partial_snapshot(tmp_path):
    source = tmp_path / "corrupt.sqlite3"
    original = b"This is not a SQLite database."
    source.write_bytes(original)
    destination = tmp_path / "snapshots"
    destination.mkdir()

    result = run_backup(source, destination)

    assert result.returncode != 0
    assert any(
        diagnostic in result.stderr.lower()
        for diagnostic in ["not a database", "malformed"]
    )
    assert list(destination.iterdir()) == []
    assert source.read_bytes() == original


def test_snapshot_destination_must_be_a_directory(tmp_path):
    source = tmp_path / "source.sqlite3"
    with sqlite3.connect(source) as database:
        database.execute("CREATE TABLE notes (content TEXT)")
    destination = tmp_path / "not-a-directory"
    destination.write_text("Keep this file.")

    result = run_backup(source, destination)

    assert result.returncode != 0
    assert "directory" in result.stderr.lower() or str(destination) in result.stderr
    assert destination.read_text() == "Keep this file."


@pytest.fixture
def backup_values():
    return {
        "onepagePub": {"database": "/data/nested/app.sqlite3"},
        "databaseBackup": {
            "enabled": True,
            "schedule": "30 2 * * *",
            "timeZone": "America/Toronto",
            "s3": {
                "endpoint": "https://object-storage.example",
                "region": "us-east-1",
                "bucket": "database-backups-example",
                "prefix": "opp/database",
                "existingSecret": "database-backup-credentials",
            },
        },
    }


def render_chart(tmp_path, values=None):
    command = ["helm", "template", "opp", str(CHART), "--kube-version", "1.29.0"]
    if values is not None:
        values_file = tmp_path / "values.yaml"
        values_file.write_text(yaml.safe_dump(values))
        command.extend(["--values", str(values_file)])
    result = subprocess.run(command, capture_output=True, text=True, timeout=20)
    return result


def resources_from(result):
    assert result.returncode == 0, result.stderr
    return [document for document in yaml.safe_load_all(result.stdout) if document]


def resource(resources, kind):
    matches = [item for item in resources if item["kind"] == kind]
    assert len(matches) == 1, f"Expected one {kind}; found {len(matches)}"
    return matches[0]


def backup_pod(cronjob):
    return cronjob["spec"]["jobTemplate"]["spec"]["template"]


def test_database_backups_are_disabled_by_default(tmp_path):
    resources = resources_from(render_chart(tmp_path))
    assert not any(item["kind"] == "CronJob" for item in resources)
    assert not any(item["kind"] == "ConfigMap" for item in resources)


def test_backup_job_snapshots_the_persistent_database_then_uploads(
    tmp_path, backup_values
):
    resources = resources_from(render_chart(tmp_path, backup_values))
    cronjob = resource(resources, "CronJob")
    assert cronjob["apiVersion"] == "batch/v1"
    assert cronjob["spec"]["schedule"] == "30 2 * * *"
    assert cronjob["spec"]["timeZone"] == "America/Toronto"
    assert cronjob["spec"]["concurrencyPolicy"] == "Forbid"
    pod = backup_pod(cronjob)["spec"]
    assert pod["restartPolicy"] == "Never"
    assert pod["automountServiceAccountToken"] is False
    assert len(pod["initContainers"]) == 1
    assert len(pod["containers"]) == 1
    snapshot = pod["initContainers"][0]
    upload = pod["containers"][0]
    assert "/data/nested/app.sqlite3" in snapshot.get("args", [])
    assert "/backup" in snapshot.get("args", [])

    source_mount = next(
        mount
        for mount in snapshot["volumeMounts"]
        if mount["mountPath"].rstrip("/") == "/data"
    )
    volume = next(
        item for item in pod["volumes"] if item["name"] == source_mount["name"]
    )
    assert volume["persistentVolumeClaim"]["claimName"] == "opp-pvc"
    assert source_mount["name"] not in {
        mount["name"] for mount in upload["volumeMounts"]
    }
    scratch = next(
        mount for mount in snapshot["volumeMounts"] if mount["mountPath"] == "/backup"
    )
    assert "emptyDir" in next(
        item for item in pod["volumes"] if item["name"] == scratch["name"]
    )
    assert any(
        mount["name"] == scratch["name"] and mount["mountPath"] == "/backup"
        for mount in upload["volumeMounts"]
    )

    arguments = upload["args"]
    assert arguments[arguments.index("--endpoint-url") + 1] == (
        "https://object-storage.example"
    )
    assert arguments[arguments.index("--region") + 1] == "us-east-1"
    assert "s3" in arguments
    assert "cp" in arguments
    assert "/backup/" in arguments
    assert "s3://database-backups-example/opp/database/" in arguments
    assert "--recursive" in arguments
    assert arguments[arguments.index("--exclude") + 1] == "*"
    assert arguments[arguments.index("--include") + 1] == "*.sqlite3"

    configmap = resource(resources, "ConfigMap")
    assert configmap["data"]["database-backup.py"].rstrip() == (
        BACKUP_SCRIPT.read_text().rstrip()
    )


def test_backup_job_uses_bucket_credentials_only_for_upload(tmp_path, backup_values):
    resources = resources_from(render_chart(tmp_path, backup_values))
    pod = backup_pod(resource(resources, "CronJob"))["spec"]
    snapshot = pod["initContainers"][0]
    assert not any(
        "secretKeyRef" in value.get("valueFrom", {})
        for value in snapshot.get("env", [])
    )
    assert not snapshot.get("envFrom")
    credentials = {
        value["name"]: value["valueFrom"]["secretKeyRef"]
        for value in pod["containers"][0]["env"]
        if "secretKeyRef" in value.get("valueFrom", {})
    }
    for name in ["AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY"]:
        assert credentials[name] == {
            "name": "database-backup-credentials",
            "key": name,
        }
    assert not any(item["kind"] == "Secret" for item in resources)


@pytest.mark.parametrize(
    ("prefix", "destination"),
    [
        ("", "s3://database-backups-example/"),
        ("/", "s3://database-backups-example/"),
        ("/opp/database/", "s3://database-backups-example/opp/database/"),
    ],
)
def test_upload_destination_handles_optional_and_slash_delimited_prefixes(
    tmp_path, backup_values, prefix, destination
):
    backup_values["databaseBackup"]["s3"]["prefix"] = prefix
    resources = resources_from(render_chart(tmp_path, backup_values))
    upload = backup_pod(resource(resources, "CronJob"))["spec"]["containers"][0]

    assert destination in upload["args"]


def test_backup_shares_the_app_node_without_receiving_service_traffic(
    tmp_path, backup_values
):
    resources = resources_from(render_chart(tmp_path, backup_values))
    app = resource(resources, "Deployment")
    service = resource(resources, "Service")
    pod = backup_pod(resource(resources, "CronJob"))
    pod_labels = pod["metadata"]["labels"]
    assert not all(
        pod_labels.get(key) == value
        for key, value in service["spec"]["selector"].items()
    )
    terms = pod["spec"]["affinity"]["podAffinity"][
        "requiredDuringSchedulingIgnoredDuringExecution"
    ]
    app_labels = app["spec"]["template"]["metadata"]["labels"]
    assert any(
        term["topologyKey"] == "kubernetes.io/hostname"
        and all(
            app_labels.get(key) == value
            for key, value in term["labelSelector"]["matchLabels"].items()
        )
        for term in terms
    )


def test_backup_affinity_does_not_select_helm_test_pods(tmp_path, backup_values):
    resources = resources_from(render_chart(tmp_path, backup_values))
    app_labels = resource(resources, "Deployment")["spec"]["template"]["metadata"][
        "labels"
    ]
    test_labels = resource(resources, "Pod")["metadata"]["labels"]
    pod = backup_pod(resource(resources, "CronJob"))
    terms = pod["spec"]["affinity"]["podAffinity"][
        "requiredDuringSchedulingIgnoredDuringExecution"
    ]

    assert any(
        all(
            app_labels.get(key) == value
            for key, value in term["labelSelector"]["matchLabels"].items()
        )
        and not all(
            test_labels.get(key) == value
            for key, value in term["labelSelector"]["matchLabels"].items()
        )
        for term in terms
    ), "Backup placement must select the app rather than Helm's connection-test pod"


@pytest.mark.parametrize(
    ("path", "value"),
    [
        (("databaseBackup", "s3", "endpoint"), ""),
        (("databaseBackup", "s3", "region"), ""),
        (("databaseBackup", "s3", "bucket"), ""),
        (("databaseBackup", "s3", "existingSecret"), ""),
        (("persistence", "enabled"), False),
        (("onepagePub", "database"), ":memory:"),
        (("onepagePub", "database"), "/outside/app.sqlite3"),
        (("onepagePub", "database"), "/data/../outside/app.sqlite3"),
        (("onepagePub", "database"), "/data"),
        (("onepagePub", "database"), "data/app.sqlite3"),
    ],
)
def test_invalid_backup_configuration_is_rejected(tmp_path, backup_values, path, value):
    values = copy.deepcopy(backup_values)
    parent = values
    for key in path[:-1]:
        parent = parent.setdefault(key, {})
    parent[path[-1]] = value

    result = render_chart(tmp_path, values)

    assert result.returncode != 0
    assert result.stderr


def test_backup_names_fit_the_cronjob_name_limit(tmp_path, backup_values):
    backup_values["fullnameOverride"] = "a" * 63
    resources = resources_from(render_chart(tmp_path, backup_values))
    assert len(resource(resources, "CronJob")["metadata"]["name"]) <= 52
