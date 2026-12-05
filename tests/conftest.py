import pytest

from alfred.config import Config


@pytest.fixture
def cfg(tmp_path):
    return Config(raw={
        "general": {"data_dir": str(tmp_path / "data"), "user_name": "Tester"},
        "brain": {"default": "echo", "fallback": [], "kannada_policy": "english",
                  "history_turns": 4},
        "memory": {"embeddings": False, "top_k": 8},
    }, root=tmp_path)


@pytest.fixture
def store(tmp_path):
    from alfred.memory import MemoryStore
    s = MemoryStore(tmp_path / "data" / "memory.db", tmp_path / "data")
    yield s
    s.close()
