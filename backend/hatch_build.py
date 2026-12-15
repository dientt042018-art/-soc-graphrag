"""Bundle the SOC normalization resources in wheels and source distributions."""

from pathlib import Path

from hatchling.builders.hooks.plugin.interface import BuildHookInterface


class CustomBuildHook(BuildHookInterface):
    def initialize(self, version: str, build_data: dict) -> None:
        root = Path(self.root)
        package_resources = "soc_graphrag/cdm_core/_resources"
        if (root / "src" / package_resources).is_dir():
            return  # The source distribution already carries the resources.

        destination = (
            f"src/{package_resources}"
            if self.target_name == "sdist"
            else package_resources
        )
        for name in ("ocsf", "mapping_configs", "source_profiles", "parser_configs"):
            resource = root.parent / "resources" / name
            build_data["force_include"][str(resource)] = f"{destination}/{name}"
