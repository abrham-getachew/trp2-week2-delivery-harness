"""Start the front door:  python run.py"""
import sys
from pathlib import Path

# Use the Windows/Mac certificate store (works behind company SSL inspection, e.g. Cisco Umbrella)
try:
    import truststore
    truststore.inject_into_ssl()
except ImportError:
    pass

sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))

from harness.server import main  # noqa: E402

main()
