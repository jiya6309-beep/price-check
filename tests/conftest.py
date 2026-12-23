import os
import sys
import tempfile
from pathlib import Path

# every test run uses its own empty data folder, never the real one
os.environ["PEARLY_DATA"] = tempfile.mkdtemp(prefix="pearly-test-")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
