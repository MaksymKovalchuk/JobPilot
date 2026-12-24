import socket
import subprocess

import pytest

from jobpilot import deep, editor
from jobpilot.__main__ import main


def test_demo_is_disposable(tmp_path, monkeypatch, capsys):
    def blocked(*args, **kwargs):
        pytest.fail("Unexpected network access or child process")

    monkeypatch.setattr(socket.socket, "connect", blocked)
    monkeypatch.setattr(socket, "getaddrinfo", blocked)
    monkeypatch.setattr(subprocess, "Popen", blocked)
    home = tmp_path / "private"
    for _ in range(2):
        assert main(["demo"], home) == 0
        output = capsys.readouterr().out
        assert "Example Studio" in output and "2 imports → 1 listing" in output
        assert "Saved locally" in output
        assert not home.exists()


@pytest.mark.parametrize(
    "key,value",
    [
        ("title", [{"Flutter": "private"}]),
        ("technical", {"Flutter": "private"}),
        ("optional", [["private"]]),
        ("themes", {"Senior": "private"}),
    ],
)
def test_coaching_labels_are_flat_strings(key, value):
    data = deep.signals("Flutter Developer", "Senior mobile")
    assert "moving toward" not in deep.prompt(data)
    with pytest.raises(ValueError):
        deep.prompt({**data, key: value})


def test_editor_rejects_mapping_values():
    with pytest.raises(ValueError):
        editor.prompt({"mobile development": "private"})
