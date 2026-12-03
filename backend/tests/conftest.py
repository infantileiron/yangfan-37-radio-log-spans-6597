import os
import sys
import tempfile
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

# 文件型 SQLite，保证 FastAPI 线程池与测试线程共用同一份库；
# 服务层测试会用 monkeypatch 换成各自的临时引擎，不依赖此默认值。
_DB_DIR = Path(tempfile.mkdtemp(prefix="yangfan-tests-"))
_DB_PATH = _DB_DIR / "api-tests.db"
os.environ.setdefault("DATABASE_URL", f"sqlite:///{_DB_PATH}")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/15")
os.environ.setdefault("JWT_SECRET", "test-secret-at-least-32-characters-long-xx")
os.environ.setdefault("JWT_ISSUER", "yangfan-test")
os.environ.setdefault("SEED_DEMO", "false")
