from unittest.mock import patch

from ansible_state.cli import main


def test_apply_passes_arguments_unchanged(tmp_path):
    with (
        patch("sys.argv", ["ansible-state", "apply", "-i", "inventory", "site.yml", "--check"]),
        patch.dict("os.environ", {"ANSIBLE_STATE_FILE": str(tmp_path / "state.json")}, clear=True),
        patch("subprocess.call", return_value=7) as run,
    ):
        assert main() == 7
    assert not (tmp_path / "state.json").exists()
    assert run.call_args.args[0] == [
        "ansible-playbook", "-i", "inventory", "site.yml", "--check"
    ]
    assert run.call_args.kwargs["env"]["ANSIBLE_CALLBACKS_ENABLED"] == "state_events"


def test_apply_preserves_existing_callbacks():
    with (
        patch("sys.argv", ["ansible-state", "apply", "site.yml"]),
        patch.dict("os.environ", {"ANSIBLE_CALLBACKS_ENABLED": "custom"}, clear=True),
        patch("subprocess.call", return_value=0) as run,
    ):
        assert main() == 0
    run.assert_called_once_with(["ansible-playbook", "site.yml"])


def test_storage_failure_is_reported_after_successful_apply(tmp_path, monkeypatch, capsys):
    path = tmp_path / "state.json"
    path.write_text("{", encoding="utf-8")
    monkeypatch.setenv("ANSIBLE_STATE_FILE", str(path))
    monkeypatch.delenv("ANSIBLE_CALLBACK_PLUGINS", raising=False)
    monkeypatch.delenv("ANSIBLE_CALLBACKS_ENABLED", raising=False)
    with patch("sys.argv", ["ansible-state", "apply", "site.yml"]), patch("subprocess.call", return_value=0):
        assert main() == 2
    assert "Playbook succeeded, but state could not be saved" in capsys.readouterr().err
    assert path.read_text() == "{"
