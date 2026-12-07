import os

import pytest

pytest.importorskip("fastapi")

from app import config, main  # noqa: E402


def test_data_dir_writable(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "data")
    main.check_data_dir()
    assert (tmp_path / "data").is_dir() and not list((tmp_path / "data").iterdir())


def test_data_dir_not_writable_gives_clear_message(tmp_path, monkeypatch):
    blocker = tmp_path / "data"
    blocker.write_text("x")  # un fichier à la place du dossier : mkdir échoue, même en root
    monkeypatch.setattr(config, "DATA_DIR", blocker / "sub")
    with pytest.raises(RuntimeError) as err:
        main.check_data_dir()
    msg = str(err.value)
    assert "Impossible d'écrire" in msg and f"chown -R {os.getuid()}:{os.getgid()} data import" in msg
