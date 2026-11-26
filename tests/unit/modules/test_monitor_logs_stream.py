from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from ansible.module_utils.basic import AnsibleModule
from ansible_collections.linode.cloud.plugins.modules.monitor_logs_stream import (
    SPECDOC_META,
    LinodeMonitorLogsStream,
)
from linode_api4 import AuditLogsStreamDetails, LogsStreamDetails


def _make_module(params=None, check_mode=False):
    module = LinodeMonitorLogsStream.__new__(LinodeMonitorLogsStream)
    module_params = {
        "label": "audit-stream",
        "type": "audit_logs",
        "destinations": [1],
        "status": None,
        "details": None,
    }
    module_params.update(params or {})
    module.module = SimpleNamespace(params=module_params, check_mode=check_mode)
    module._client = MagicMock()
    module.results = {"changed": False, "actions": []}
    module.register_action = MagicMock()
    module.fail = MagicMock(side_effect=ValueError)
    module._wait_for_status = MagicMock(side_effect=lambda stream, **_: stream)
    return module


def _make_stream(sub_types=None):
    stream = MagicMock()
    stream.id = 5
    stream.type = "audit_logs"
    stream.label = "audit-stream"
    stream.details = (
        AuditLogsStreamDetails(sub_types=sub_types)
        if sub_types is not None
        else None
    )
    stream.destinations = [SimpleNamespace(id=1)]
    return stream


def test_sub_types_spec():
    options = SPECDOC_META.ansible_spec["details"]["options"]
    assert options["sub_types"]["type"] == "list"
    assert options["sub_types"]["elements"] == "str"
    assert options["sub_types"]["choices"] == [
        "management_events",
        "login_events",
        "data_events",
    ]
    assert options["is_auto_add_all_clusters_enabled"].get("default") is None


def test_ansible_parses_sub_types_without_injecting_lke_defaults():
    with patch(
        "ansible.module_utils.basic._load_params",
        return_value={
            "state": "present",
            "type": "audit_logs",
            "details": {"sub_types": ["data_events"]},
        },
    ):
        parsed = AnsibleModule(argument_spec=SPECDOC_META.ansible_spec)

    module = _make_module(parsed.params)
    module._create_stream()
    details = module._client.monitor.stream_create.call_args.kwargs["details"]
    assert details.dict == {"sub_types": ["data_events"]}


def test_ansible_rejects_unknown_subtype():
    with (
        patch(
            "ansible.module_utils.basic._load_params",
            return_value={
                "state": "present",
                "details": {"sub_types": ["unknown"]},
            },
        ),
        patch.object(
            AnsibleModule, "fail_json", side_effect=ValueError
        ) as fail,
        pytest.raises(ValueError),
    ):
        AnsibleModule(argument_spec=SPECDOC_META.ansible_spec)

    assert "sub_types" in fail.call_args.kwargs["msg"]


@pytest.mark.parametrize(
    "sub_types",
    [
        ["management_events"],
        ["login_events"],
        ["data_events"],
        ["management_events", "login_events", "data_events"],
        [],
        None,
    ],
)
def test_create_audit_stream_sub_types(sub_types):
    module = _make_module(
        {
            "details": {
                "sub_types": sub_types,
                "cluster_ids": None,
                "is_auto_add_all_clusters_enabled": None,
            }
        }
    )

    assert module._create_stream() is (
        module._client.monitor.stream_create.return_value
    )
    module._client.monitor.stream_create.assert_called_once_with(
        destinations=[1],
        label="audit-stream",
        type="audit_logs",
        status=None,
        details=AuditLogsStreamDetails(sub_types=sub_types),
    )
    sent = module._client.monitor.stream_create.call_args.kwargs["details"].dict
    assert sent == ({} if sub_types is None else {"sub_types": sub_types})


def test_create_audit_stream_without_details_leaves_defaults_to_api():
    module = _make_module()
    module._create_stream()
    assert (
        module._client.monitor.stream_create.call_args.kwargs["details"] is None
    )


def test_create_lke_stream_preserves_false_default():
    module = _make_module(
        {
            "type": "lke_audit_logs",
            "details": {
                "sub_types": None,
                "cluster_ids": [123],
                "is_auto_add_all_clusters_enabled": None,
            },
        }
    )
    module._create_stream()
    details = module._client.monitor.stream_create.call_args.kwargs["details"]
    assert isinstance(details, LogsStreamDetails)
    assert details.dict == {
        "cluster_ids": [123],
        "is_auto_add_all_clusters_enabled": False,
    }


@pytest.mark.parametrize(
    "stream_type,details",
    [
        ("audit_logs", {"sub_types": ["data_events"], "cluster_ids": [123]}),
        (
            "audit_logs",
            {
                "sub_types": ["data_events"],
                "is_auto_add_all_clusters_enabled": False,
            },
        ),
        ("lke_audit_logs", {"sub_types": ["data_events"]}),
    ],
)
@pytest.mark.parametrize("check_mode", [False, True])
def test_create_rejects_mixed_details(stream_type, details, check_mode):
    module = _make_module(
        {"type": stream_type, "details": details}, check_mode=check_mode
    )
    with pytest.raises(ValueError):
        module._create_stream()
    module._client.monitor.stream_create.assert_not_called()


@pytest.mark.parametrize(
    "details",
    [
        {"sub_types": ["login_events", "management_events"]},
        {
            "sub_types": [
                "management_events",
                "login_events",
                "management_events",
            ]
        },
        {"sub_types": []},
        {"sub_types": None},
        {},
    ],
)
def test_update_audit_sub_types_is_idempotent(details):
    module = _make_module({"details": details})
    stream = _make_stream(["management_events", "login_events"])
    assert module._update_stream(stream) is stream
    assert module.results["changed"] is False
    stream.save.assert_not_called()


def test_update_legacy_audit_stream_default_sub_types_is_idempotent():
    module = _make_module(
        {"details": {"sub_types": ["login_events", "management_events"]}}
    )
    stream = _make_stream()
    module._update_stream(stream)
    assert module.results["changed"] is False
    stream.save.assert_not_called()


@pytest.mark.parametrize("check_mode", [False, True])
def test_update_audit_sub_types_replaces_selection(check_mode):
    module = _make_module(
        {"details": {"sub_types": ["data_events"]}}, check_mode=check_mode
    )
    stream = _make_stream(["management_events", "login_events"])
    module._update_stream(stream)
    assert module.results["changed"] is True
    assert stream.details.dict == {"sub_types": ["data_events"]}
    if check_mode:
        stream.save.assert_not_called()
        module._client.load.assert_not_called()
    else:
        stream.save.assert_called_once_with()


def test_create_audit_stream_check_mode_does_not_send_request():
    module = _make_module(
        {"details": {"sub_types": ["data_events"]}}, check_mode=True
    )
    assert module._create_stream() is None
    assert module.results["changed"] is True
    module._client.monitor.stream_create.assert_not_called()


def test_update_sub_types_checks_existing_stream_type():
    module = _make_module({"details": {"sub_types": ["data_events"]}})
    stream = _make_stream()
    stream.type = "lke_audit_logs"
    stream.details = LogsStreamDetails(cluster_ids=[123])
    with pytest.raises(ValueError):
        module._update_stream(stream)
    stream.save.assert_not_called()


def test_update_lke_details_preserves_existing_settings():
    module = _make_module(
        {
            "details": {
                "sub_types": None,
                "cluster_ids": [456],
                "is_auto_add_all_clusters_enabled": None,
            }
        }
    )
    stream = _make_stream()
    stream.type = "lke_audit_logs"
    stream.details = LogsStreamDetails(cluster_ids=[123])
    module._update_stream(stream)
    assert module.results["changed"] is True
    assert stream.details.dict == {
        "cluster_ids": [456],
        "is_auto_add_all_clusters_enabled": False,
    }
    stream.save.assert_called_once_with()
