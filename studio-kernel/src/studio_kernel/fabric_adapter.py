"""Registered, approval-gated V0.1 Fabric source export adapter."""

from __future__ import annotations

import json
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from types import MappingProxyType
from typing import Any, Optional

from .models import CapabilityCost, ContextClass, ProjectType
from .module_models import ModuleManifest
from .project_patch import (
    InMemoryProject,
    PatchApproval,
    PatchApplyResult,
    PatchPreview,
    PatchStatus,
    ProjectPatch,
    ProjectPatchEngine,
)
from .registry import ModuleRegistry
from .v01_integration import V01ProjectReader


class FabricAdapterError(RuntimeError):
    """Base error for the restricted V0.1 Fabric adapter."""


class AdapterCapabilityDenied(FabricAdapterError, PermissionError):
    """The requested capability is not registered for this adapter."""


class AdapterPatchRejected(FabricAdapterError):
    """The ProjectPatch did not pass the kernel's approval/apply gate."""

    def __init__(self, result: PatchApplyResult) -> None:
        self.result = result
        issue = result.issues[0] if result.issues else None
        detail = issue.message if issue else result.status.value
        super().__init__("ProjectPatch was not applied: {}".format(detail))


class AdapterExportError(FabricAdapterError):
    """The patched V0.1 project could not be exported or read back."""


class AdapterUnavailableError(FabricAdapterError):
    """The V0.1 compiler package is not importable in the host process."""


@dataclass(frozen=True)
class FabricExportReadback:
    """Parsed structural read-back from the adapter's in-memory file map."""

    file_paths: tuple[str, ...]
    build_gradle: str
    fabric_manifest: Mapping[str, Any]
    project_document: Mapping[str, Any]
    build_manifest: Mapping[str, Any]
    java_sources: Mapping[str, str]


@dataclass(frozen=True)
class FabricExportResult:
    """Files and evidence returned by one approved export operation."""

    files: Mapping[str, str | bytes]
    report: Mapping[str, Any]
    patch_result: PatchApplyResult
    readback: FabricExportReadback
    fabric_build_status: str = "NOT_RUN"
    minecraft_runtime_status: str = "NOT_RUN"


def register_v01_fabric_adapter(registry: ModuleRegistry) -> ModuleManifest:
    """Register the single capability exposed by this adapter."""
    if not isinstance(registry, ModuleRegistry):
        raise TypeError("registry must be a ModuleRegistry")
    return registry.register(
        ModuleManifest(
            module_id="adapter.v01-fabric-export",
            version="0.1.0",
            domain="fabric",
            project_types=(ProjectType.MOD_PROJECT,),
            object_kinds=("entity",),
            capabilities=("fabric.source.export",),
            input_schema={"type": "object"},
            output_schema={
                "type": "object",
                "required": [
                    "files",
                    "report",
                    "readback",
                    "fabricBuild",
                    "minecraftRuntime",
                ],
            },
            risk="reversible_project_mutation",
            approval="explicit_before_apply",
            validators=("v01.creature-project", "fabric.file-map"),
            cost=CapabilityCost(ContextClass.MEDIUM, 2),
            description=(
                "Apply an explicitly approved ProjectPatch in memory, then export "
                "the patched V0.1 creature project through its registered compiler."
            ),
            triggers=("Fabric source export", "Fabric 工程导出"),
            dependencies=(),
            conflicts=(),
        )
    )


class V01FabricExternalAdapter:
    """Expose only the registered V0.1 Fabric source-export capability.

    The adapter deliberately calls V0.1's existing Blockbench importer and
    in-memory compiler. It never invokes the filesystem-writing generator,
    Gradle, Minecraft, a shell, or a general-purpose command interface.
    """

    MODULE_ID = "adapter.v01-fabric-export"
    MODULE_VERSION = "0.1.0"
    EXPORT_CAPABILITY = "fabric.source.export"
    EXPOSED_CAPABILITIES = frozenset({EXPORT_CAPABILITY})

    def __init__(
        self,
        registry: ModuleRegistry,
        patch_engine: ProjectPatchEngine,
    ) -> None:
        if not isinstance(registry, ModuleRegistry):
            raise TypeError("registry must be a ModuleRegistry")
        if not isinstance(patch_engine, ProjectPatchEngine):
            raise TypeError("patch_engine must be a ProjectPatchEngine")
        self.registry = registry
        self.patch_engine = patch_engine
        try:
            from creature_studio.blockbench import import_bbmodel
            from creature_studio.compiler import compile_project
        except ImportError as exc:
            raise AdapterUnavailableError(
                "V0.1 compiler is unavailable; add the repository's v0.1 directory "
                "to the host Python import path."
            ) from exc
        self._import_bbmodel = import_bbmodel
        self._compile_project = compile_project

    def invoke(
        self,
        capability_id: str,
        *,
        project: InMemoryProject,
        patch: ProjectPatch,
        preview: PatchPreview,
        approval: Optional[PatchApproval],
        model_source: bytes,
    ) -> FabricExportResult:
        """Apply one approved patch and return a deterministic source file map."""
        self._require_registered_capability(capability_id)

        if not isinstance(project, InMemoryProject):
            raise TypeError("project must be an InMemoryProject")
        if not isinstance(patch, ProjectPatch):
            raise TypeError("patch must be a ProjectPatch")
        if not isinstance(preview, PatchPreview):
            raise TypeError("preview must be a PatchPreview")
        if preview.patch != patch:
            raise AdapterExportError(
                "The supplied preview is not bound to the supplied ProjectPatch."
            )
        if not isinstance(model_source, bytes) or not model_source:
            raise AdapterExportError("model_source must contain non-empty Blockbench bytes")

        patch_result = self.patch_engine.apply(project, preview, approval)
        if patch_result.status is not PatchStatus.APPLIED:
            raise AdapterPatchRejected(patch_result)

        patched_document = dict(project.read_object(patch.target.object_id))
        self._verify_patch_readback(patch, patch_result)

        snapshot = V01ProjectReader().read_text(
            patched_document,
            source_reference="v0.1/creature.json",
        )
        if snapshot.object_registry.project_id != patch.project_id:
            raise AdapterExportError(
                "ProjectPatch projectId does not match the V0.1 project identity."
            )
        if not any(
            item.object_id == patch.target.object_id
            for item in snapshot.object_registry.objects
        ):
            raise AdapterExportError(
                "ProjectPatch target objectId does not match the V0.1 creature identity."
            )

        try:
            with tempfile.TemporaryDirectory(prefix="studio-kernel-fabric-") as directory:
                model_path = Path(directory) / "model.bbmodel"
                model_path.write_bytes(model_source)
                model = self._import_bbmodel(model_path)
            compilation = self._compile_project(
                patched_document,
                model,
                model_source,
            )
        except Exception as exc:
            raise AdapterExportError(
                "The existing V0.1 importer/compiler rejected the patched project: {}".format(exc)
            ) from exc

        files = self._normalize_file_map(getattr(compilation, "files", None))
        readback = self._read_export(files)
        if dict(readback.project_document) != patched_document:
            raise AdapterExportError(
                "Exported creature-project.json does not match the applied ProjectPatch read-back."
            )

        report = dict(getattr(compilation, "report", {}))
        report.update(
            {
                "adapterId": self.MODULE_ID,
                "adapterVersion": self.MODULE_VERSION,
                "capabilityId": self.EXPORT_CAPABILITY,
                "patchId": patch.patch_id,
                "fabricBuild": "NOT_RUN",
                "minecraftRuntime": "NOT_RUN",
            }
        )
        return FabricExportResult(
            files=files,
            report=MappingProxyType(report),
            patch_result=patch_result,
            readback=readback,
            fabric_build_status="NOT_RUN",
            minecraft_runtime_status="NOT_RUN",
        )

    def _require_registered_capability(self, capability_id: str) -> None:
        if (
            not isinstance(capability_id, str)
            or capability_id not in self.EXPOSED_CAPABILITIES
        ):
            raise AdapterCapabilityDenied(
                "Capability {!r} is not exposed by this adapter.".format(capability_id)
            )

        manifest = self.registry.get(self.MODULE_ID, self.MODULE_VERSION)
        if manifest is None or capability_id not in manifest.capabilities:
            raise AdapterCapabilityDenied(
                "Capability {!r} is not registered for {}@{}.".format(
                    capability_id, self.MODULE_ID, self.MODULE_VERSION
                )
            )

        providers = self.registry.find_providers(capability_id)
        if not any(
            item.module_id == self.MODULE_ID
            and item.version == self.MODULE_VERSION
            for item in providers
        ):
            raise AdapterCapabilityDenied(
                "The registered provider for {!r} is unavailable.".format(capability_id)
            )

    @staticmethod
    def _verify_patch_readback(
        patch: ProjectPatch,
        result: PatchApplyResult,
    ) -> None:
        if len(result.readback) != len(patch.operations):
            raise AdapterExportError(
                "ProjectPatch read-back count does not match the approved operations."
            )
        for operation, actual in zip(patch.operations, result.readback):
            if operation.op.value == "remove":
                if actual.exists:
                    raise AdapterExportError(
                        "ProjectPatch remove operation was not reflected in read-back: {}".format(
                            actual.path
                        )
                    )
            elif not actual.exists or actual.actual_value != operation.value:
                raise AdapterExportError(
                    "ProjectPatch value does not match read-back: {}".format(actual.path)
                )

    @classmethod
    def _normalize_file_map(
        cls,
        value: Any,
    ) -> Mapping[str, str | bytes]:
        if not isinstance(value, Mapping) or not value:
            raise AdapterExportError("V0.1 compiler did not return a non-empty file map")

        normalized: dict[str, str | bytes] = {}
        for path, content in value.items():
            if not isinstance(path, str) or not path:
                raise AdapterExportError("Compiler output contains an invalid file path")
            if "\\" in path:
                raise AdapterExportError("Compiler output paths must use POSIX separators")
            relative = PurePosixPath(path)
            if (
                relative.is_absolute()
                or relative.as_posix() != path
                or any(part in {"", ".", ".."} for part in relative.parts)
                or ":" in relative.parts[0]
            ):
                raise AdapterExportError(
                    "Compiler output path escapes or ambiguously names the project root: {}".format(
                        path
                    )
                )
            if not isinstance(content, (str, bytes)):
                raise AdapterExportError(
                    "Compiler output for {} must be text or bytes".format(path)
                )
            normalized[path] = content

        return MappingProxyType(dict(sorted(normalized.items())))

    @classmethod
    def _read_export(
        cls,
        files: Mapping[str, str | bytes],
    ) -> FabricExportReadback:
        required = (
            "build.gradle",
            "src/main/resources/fabric.mod.json",
            "creature-project.json",
            "studio-build-manifest.json",
        )
        missing = tuple(path for path in required if path not in files)
        if missing:
            raise AdapterExportError(
                "V0.1 export is missing required files: {}".format(", ".join(missing))
            )

        def read_text(path: str) -> str:
            content = files[path]
            if isinstance(content, bytes):
                try:
                    return content.decode("utf-8")
                except UnicodeDecodeError as exc:
                    raise AdapterExportError(
                        "Expected UTF-8 text at {}".format(path)
                    ) from exc
            return content

        try:
            fabric_manifest = json.loads(read_text("src/main/resources/fabric.mod.json"))
            project_document = json.loads(read_text("creature-project.json"))
            build_manifest = json.loads(read_text("studio-build-manifest.json"))
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise AdapterExportError("V0.1 export contains invalid JSON") from exc

        if not isinstance(fabric_manifest, Mapping):
            raise AdapterExportError("fabric.mod.json must contain a JSON object")
        if not isinstance(project_document, Mapping):
            raise AdapterExportError("creature-project.json must contain a JSON object")
        if not isinstance(build_manifest, Mapping):
            raise AdapterExportError("studio-build-manifest.json must contain a JSON object")

        mod_id = project_document.get("project", {}).get("modId")
        if not isinstance(mod_id, str) or fabric_manifest.get("id") != mod_id:
            raise AdapterExportError(
                "fabric.mod.json id does not match the exported V0.1 project."
            )
        if not isinstance(fabric_manifest.get("entrypoints"), Mapping):
            raise AdapterExportError("fabric.mod.json is missing entrypoints")
        if "main" not in fabric_manifest["entrypoints"]:
            raise AdapterExportError("fabric.mod.json is missing the main entrypoint")

        build_gradle = read_text("build.gradle")
        if "net.fabricmc.fabric-loom" not in build_gradle:
            raise AdapterExportError("build.gradle is missing the Fabric Loom plugin")
        if "archivesName = '{}'".format(mod_id) not in build_gradle:
            raise AdapterExportError("build.gradle project identity does not match modId")

        java_sources = {
            path: read_text(path)
            for path in files
            if path.endswith(".java")
        }
        if not java_sources:
            raise AdapterExportError("V0.1 export contains no Java source files")
        if not any(path.endswith("/ModMain.java") for path in java_sources):
            raise AdapterExportError("V0.1 export is missing ModMain.java")
        if not any(path.endswith("/ModEntities.java") for path in java_sources):
            raise AdapterExportError("V0.1 export is missing ModEntities.java")

        manifest_files = build_manifest.get("files")
        if not isinstance(manifest_files, Mapping):
            raise AdapterExportError("studio-build-manifest.json is missing its file index")
        if not set(manifest_files).issubset(files):
            raise AdapterExportError(
                "studio-build-manifest.json references files absent from the export."
            )

        return FabricExportReadback(
            file_paths=tuple(sorted(files)),
            build_gradle=build_gradle,
            fabric_manifest=MappingProxyType(dict(fabric_manifest)),
            project_document=MappingProxyType(dict(project_document)),
            build_manifest=MappingProxyType(dict(build_manifest)),
            java_sources=MappingProxyType(dict(sorted(java_sources.items()))),
        )
