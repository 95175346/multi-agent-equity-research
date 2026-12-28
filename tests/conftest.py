import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

# Deterministic local test credential for the default configured model. Tests
# that verify missing-key behavior patch this value explicitly.
os.environ.setdefault("DASHSCOPE_API_KEY", "test-dashscope-key")
