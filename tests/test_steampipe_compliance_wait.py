"""Compliance benchmarks must not start before the connection's schema exists.

Test env (2026-12-18): `powerpipe benchmark run` ran right after
`steampipe service start`, before the gcp schema was loaded, so 373 of 375 GCP
benchmark runs in 5 days failed every control with
'relation "gcp_..." does not exist (SQLSTATE 42P01)' and still reported success.
"""
import json
import subprocess
import types
from unittest import mock

from autobotAI_integrations import base
from autobotAI_integrations.base import BaseService

GCP_CONFIG = 'connection "gcp" {\n  plugin    = "gcp"\n  ignore_error_codes = ["401", "403"]\n}\n'


def _benchmark_output(alarm=0, ok=0, info=0, skip=0, error=0, run_error=None):
    status = {"alarm": alarm, "ok": ok, "info": info, "skip": skip, "error": error}
    tags = {"category": "Compliance", "plugin": "gcp", "service": "GCP/IAM", "type": "Benchmark"}
    control = {"control_id": "control.x", "title": "1.1 Ensure ...", "description": "", "severity": "",
               "tags": tags, "summary": status, "results": None, "run_error": run_error}
    return {
        "group_id": "root_result_group",
        "title": "GCP CIS v1.2.0",
        "description": "",
        "tags": {},
        "summary": {"status": status},
        "groups": [{"group_id": "gcp_compliance.benchmark.cis_v120", "title": "GCP CIS v1.2.0",
                    "description": "", "tags": tags, "summary": {"status": status},
                    "groups": [], "controls": [control]}],
        "controls": None,
    }


MISSING_TABLES = _benchmark_output(error=83, run_error='relation "gcp_iam_policy" does not exist (SQLSTATE 42P01)')
HAS_RESULTS = _benchmark_output(alarm=63, ok=12, info=6, error=2, run_error="googleapi: Error 403")


def _service():
    service = BaseService.__new__(BaseService)
    service.STEAMPIPE_CONNECTION_POLL_SECONDS = 0
    service.STEAMPIPE_MISSING_TABLE_RETRY_DELAY_SECONDS = 0
    return service


def _task(config=GCP_CONFIG, connection_name="gcp"):
    creds = types.SimpleNamespace(plugin_name="gcp", connection_name=connection_name, config=config, envs={})
    context = types.SimpleNamespace(execution_details=None, integration=types.SimpleNamespace(accountId="p-1"))
    return types.SimpleNamespace(creds=creds, context=context, executable="gcp_compliance.benchmark.cis_v120")


def test_connection_names_come_from_the_spc_config():
    config = GCP_CONFIG + 'connection "azuread" {\n  plugin = "azuread"\n}\n'
    assert BaseService._steampipe_connection_names(_task(config=config)) == ["gcp", "azuread"]


def test_connection_name_is_the_fallback_and_unsafe_names_are_dropped():
    assert BaseService._steampipe_connection_names(_task(config="")) == ["gcp"]
    bad = 'connection "x\'; drop table y; --" {\n}\n'
    assert BaseService._steampipe_connection_names(_task(config=bad, connection_name=None)) == []


def test_waits_until_the_connection_is_ready():
    service = _service()
    states = [[], [{"name": "gcp", "state": "updating"}], [{"name": "gcp", "state": "ready"}]]
    with mock.patch.object(BaseService, "_steampipe_query_rows", side_effect=states) as query, \
            mock.patch.object(base.time, "sleep"):
        assert service._wait_for_steampipe_connections(["gcp"], {}) is True
    assert query.call_count == 3


def test_falls_back_to_the_schema_tables_without_the_state_table():
    service = _service()
    with mock.patch.object(BaseService, "_steampipe_query_rows",
                           side_effect=[None, [{"name": "gcp", "state": "ready"}]]) as query:
        assert service._wait_for_steampipe_connections(["gcp"], {}) is True
    assert "information_schema.tables" in query.call_args_list[1].args[0]


def test_gives_up_after_the_timeout():
    service = _service()
    service.STEAMPIPE_CONNECTION_WAIT_SECONDS = 0
    with mock.patch.object(BaseService, "_steampipe_query_rows", return_value=[{"name": "gcp", "state": "updating"}]):
        assert service._wait_for_steampipe_connections(["gcp"], {}) is False


def test_detects_a_benchmark_where_every_control_failed():
    assert BaseService._benchmark_failed_every_control(MISSING_TABLES) is True
    assert BaseService._benchmark_failed_every_control(HAS_RESULTS) is False
    assert BaseService._benchmark_failed_every_control([]) is False
    assert BaseService._first_benchmark_run_error(MISSING_TABLES).startswith('relation "gcp_iam_policy"')


def _fake_run(benchmark_outputs, commands):
    outputs = iter(benchmark_outputs)

    def run(cmd, **kwargs):
        commands.append(cmd[:3])
        stdout = b""
        if cmd[0] == "powerpipe":
            stdout = json.dumps(next(outputs)).encode()
        elif cmd[:2] == ["steampipe", "query"]:
            stdout = json.dumps({"rows": [{"name": "gcp", "state": "ready"}]}).encode()
        return subprocess.CompletedProcess(cmd, 0, stdout=stdout, stderr=b"")

    return run


def _run_compliance(benchmark_outputs):
    commands = []
    with mock.patch.object(base.subprocess, "run", side_effect=_fake_run(benchmark_outputs, commands)), \
            mock.patch.object(base.os.path, "exists", return_value=True), \
            mock.patch.object(base.time, "sleep"):
        process = _service()._execute_steampipe_compliance(_task())
    return json.loads(process.stdout), commands


def test_benchmark_runs_only_after_the_connection_is_ready():
    output, commands = _run_compliance([HAS_RESULTS])
    assert output == HAS_RESULTS
    order = [c[0] if c[0] == "powerpipe" else " ".join(c[:2]) for c in commands]
    assert order.index("steampipe query") < order.index("powerpipe")
    assert order[-1] == "steampipe service"  # stopped at the end


def test_benchmark_is_rerun_once_when_every_control_hit_a_missing_table():
    output, commands = _run_compliance([MISSING_TABLES, HAS_RESULTS])
    assert output == HAS_RESULTS
    assert sum(1 for c in commands if c[0] == "powerpipe") == 2


def test_an_all_failed_benchmark_is_reported_as_a_task_error():
    service = _service()
    process = subprocess.CompletedProcess([], 0, stdout=json.dumps(MISSING_TABLES).encode(), stderr=b"")
    with mock.patch.object(base.subprocess, "run"), \
            mock.patch.object(BaseService, "set_steampipe_spc_config"), \
            mock.patch.object(BaseService, "clear_steampipe_spc_config"), \
            mock.patch.object(BaseService, "_execute_steampipe_compliance", return_value=process):
        _, errors = service.execute_steampipe_task(_task())
    assert len(errors) == 1
    assert "all 83 controls failed" in errors[0]["message"]
    assert 'relation "gcp_iam_policy" does not exist' in errors[0]["message"]
