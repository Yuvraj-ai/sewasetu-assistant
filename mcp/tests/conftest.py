import sys
from pathlib import Path

# Ensure mcp/ root is on sys.path for test discovery and direct imports (e.g. `from common...`)
mcp_root = Path(__file__).resolve().parent.parent
if str(mcp_root) not in sys.path:
    sys.path.insert(0, str(mcp_root))
