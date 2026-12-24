"""Stub db modules so test imports succeed without a real database."""

import sys
from types import ModuleType
from unittest.mock import MagicMock


def install_db_stubs() -> None:
    """Put mock ``db.engine`` / ``db.repository`` modules in ``sys.modules`` unless the real ones are loaded."""
    for module_name, attribute in (("db.engine", "get_db"), ("db.repository", "GameRepository")):
        stub = ModuleType(module_name)
        vars(stub)[attribute] = MagicMock()
        sys.modules.setdefault(module_name, stub)
