import os
import sys

# Make src/ importable (common.discount_rules, common.risk) without installing a package.
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
