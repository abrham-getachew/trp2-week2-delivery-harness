import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

# Tests never talk to GitHub: a GITHUB_TOKEN in .env (used by tools/publish_products.py) must not make the
# offline build test create real repositories.
for k in ("GITHUB_TOKEN", "GITHUB_OWNER", "PRODUCT_REMOTE_TEMPLATE", "SIMHOURS_GIT_REMOTE"):
    os.environ[k] = ""          # empty, not removed: server._load_env() only fills keys that are missing
