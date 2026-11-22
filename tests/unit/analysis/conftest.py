import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "libs" / "agentmesh_common"))
sys.path.insert(0, str(ROOT / "services" / "analysis"))
