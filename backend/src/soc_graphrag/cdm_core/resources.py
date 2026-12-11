"""Paths and artifact pins for SOC's internal normalization runtime."""

from pathlib import Path

_PACKAGE_ROOT = Path(__file__).resolve().parent
WORKSPACE_ROOT = _PACKAGE_ROOT.parents[3]
_WHEEL_RESOURCES = _PACKAGE_ROOT / "_resources"
RESOURCE_ROOT = (
    _WHEEL_RESOURCES if _WHEEL_RESOURCES.is_dir() else WORKSPACE_ROOT / "resources"
)
SCHEMA_VERSION = "1.7.0"
SCHEMA_COMPILE_VERSION = 1
SCHEMA_SHA256 = "ab3f913a0c94f802b50cfea83514deed7e5da3c83de877647eb06dd28ead99dd"
SCHEMA_PATH = RESOURCE_ROOT / "ocsf" / f"ocsf-{SCHEMA_VERSION}.compiled.json"
MAPPING_DIRECTORY = RESOURCE_ROOT / "mapping_configs"

TOOLKIT_VERSION = "v0.9.0"
TOOLKIT_SHA256 = "0b3e76b00797728baed9a6a351f271b942e1701f59d6442611a8caec4142cd22"
TOOLKIT_EXECUTABLE = (
    WORKSPACE_ROOT / "tools" / "ocsf-toolkit" / "bin" / "ocsf-toolkit.exe"
)
