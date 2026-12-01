from __future__ import annotations

import argparse
import copy
import hashlib
import json
import math
import platform
import statistics
import subprocess
import sys
import tempfile
import time
import tracemalloc
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any, Mapping

from creature_studio.blockbench import import_bbmodel
from creature_studio.compiler import CompilationResult, compile_project
from creature_studio.schema import validate_project


REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_PROJECT = REPO_ROOT / "v0.1/examples/void_scout/creature.json"
REQUIRED_OUTPUTS = {
    "build.gradle",
    "src/main/resources/fabric.mod.json",
    "creature-analysis.json",
    "creature-project.json",
    "studio-build-manifest.json",
}


class VerificationError(RuntimeError):
    """Raised when the demo cannot establish a trustworthy result."""


class ResultValidationError(VerificationError):
    """Raised when generated output is incomplete, inconsistent or corrupted."""


def _as_bytes(value: str | bytes) -> bytes:
    return value.encode("utf-8") if isinstance(value, str) else value


def _as_text(value: str | bytes) -> str:
    return value.decode("utf-8") if isinstance(value, bytes) else value


def _sha256(value: str | bytes) -> str:
    return hashlib.sha256(_as_bytes(value)).hexdigest()


def _files_fingerprint(files: Mapping[str, str | bytes]) -> str:
    digest = hashlib.sha256()
    for path, value in sorted(files.items()):
        digest.update(path.encode("utf-8"))
        digest.update(b"\0")
        digest.update(_as_bytes(value))
        digest.update(b"\0")
    return digest.hexdigest()


def validate_compilation(
    files: Mapping[str, str | bytes],
    expected_project: dict[str, Any] | None = None,
    expected_model: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Validate the compiler output map without writing to the user's project."""
    missing = sorted(REQUIRED_OUTPUTS - set(files))
    if missing:
        raise ResultValidationError("Required generated files are missing: " + ", ".join(missing))

    for relative in files:
        path = PurePosixPath(relative)
        if path.is_absolute() or ".." in path.parts or "\\" in relative:
            raise ResultValidationError(f"Unsafe generated path: {relative}")

    try:
        manifest = json.loads(_as_text(files["studio-build-manifest.json"]))
        fabric = json.loads(_as_text(files["src/main/resources/fabric.mod.json"]))
        analysis = json.loads(_as_text(files["creature-analysis.json"]))
        project = json.loads(_as_text(files["creature-project.json"]))
    except (UnicodeDecodeError, json.JSONDecodeError, TypeError) as exc:
        raise ResultValidationError(f"Generated JSON is invalid: {exc}") from exc

    manifest_files = manifest.get("files")
    if not isinstance(manifest_files, dict):
        raise ResultValidationError("Build manifest has no valid files map")

    actual_paths = set(files) - {"studio-build-manifest.json"}
    if set(manifest_files) != actual_paths:
        missing_from_manifest = sorted(actual_paths - set(manifest_files))
        stale_in_manifest = sorted(set(manifest_files) - actual_paths)
        raise ResultValidationError(
            f"Manifest/file-set mismatch; unlisted={missing_from_manifest}, stale={stale_in_manifest}"
        )

    for relative, metadata in manifest_files.items():
        if not isinstance(metadata, dict) or not isinstance(metadata.get("sha256"), str):
            raise ResultValidationError(f"Invalid manifest entry: {relative}")
        if _sha256(files[relative]) != metadata["sha256"]:
            raise ResultValidationError(f"SHA-256 mismatch for generated file: {relative}")

    if not isinstance(fabric.get("id"), str) or not fabric["id"]:
        raise ResultValidationError("fabric.mod.json has no valid mod id")
    if not isinstance(fabric.get("entrypoints"), dict) or not fabric["entrypoints"].get("main"):
        raise ResultValidationError("fabric.mod.json has no main entrypoint")
    if analysis.get("analysisType") != "static_complexity":
        raise ResultValidationError("creature-analysis.json has an unexpected analysis type")
    if not isinstance(project.get("schemaVersion"), str):
        raise ResultValidationError("Generated creature project has no schema version")
    if manifest.get("modId") != fabric["id"]:
        raise ResultValidationError("Build manifest mod id does not match Fabric metadata")

    if expected_project is not None:
        if project != expected_project:
            raise ResultValidationError("Generated creature project differs from the requested input project")
        expected_mod_id = expected_project["project"]["modId"]
        expected_mc_version = expected_project["target"]["minecraftVersion"]
        if fabric["id"] != expected_mod_id:
            raise ResultValidationError("Fabric metadata mod id does not match the requested project")
        if fabric.get("depends", {}).get("minecraft") != expected_mc_version:
            raise ResultValidationError("Fabric Minecraft dependency does not match the requested target")

    metrics = analysis.get("metrics")
    if not isinstance(metrics, dict):
        raise ResultValidationError("creature-analysis.json has no valid metrics object")
    if expected_model is not None:
        expected_bones = len(expected_model["bones"])
        expected_cubes = sum(len(bone["cubes"]) for bone in expected_model["bones"])
        expected_texture_pixels = (
            expected_model["textureSize"][0] * expected_model["textureSize"][1]
        )
        if metrics.get("bones") != expected_bones:
            raise ResultValidationError("Static analysis bone count does not match imported model")
        if metrics.get("cubes") != expected_cubes:
            raise ResultValidationError("Static analysis cube count does not match imported model")
        if metrics.get("texturePixels") != expected_texture_pixels:
            raise ResultValidationError("Static analysis texture size does not match imported model")

    return {
        "status": "VALID",
        "file_count": len(files),
        "payload_file_count": len(manifest_files),
        "output_bytes": sum(len(_as_bytes(value)) for value in files.values()),
        "manifest_hashes": len(manifest_files),
        "mod_id": fabric["id"],
    }


def _compile_once(project: dict[str, Any], model_path: Path) -> tuple[CompilationResult, dict[str, Any]]:
    model_source = model_path.read_bytes()
    model = import_bbmodel(model_path)
    compilation = compile_project(project, model, model_source)
    return compilation, model


def _measure_batch(
    project: dict[str, Any],
    model_path: Path,
    batch_size: int,
) -> dict[str, Any]:
    compilations: list[tuple[CompilationResult, dict[str, Any]]] = []
    start_wall = time.perf_counter_ns()
    start_cpu = time.process_time_ns()
    for _ in range(batch_size):
        compilation, model = _compile_once(project, model_path)
        compilations.append((compilation, model))
    elapsed_wall = (time.perf_counter_ns() - start_wall) / 1_000_000 / batch_size
    elapsed_cpu = (time.process_time_ns() - start_cpu) / 1_000_000 / batch_size

    fingerprints = []
    validation_results = []
    for compilation, model in compilations:
        validation_results.append(validate_compilation(compilation.files, project, model))
        fingerprints.append(_files_fingerprint(compilation.files))

    if len(set(fingerprints)) != 1:
        raise ResultValidationError("Repeated compilation in one batch produced different outputs")

    return {
        "wall_ms": elapsed_wall,
        "cpu_ms": elapsed_cpu,
        "fingerprint": fingerprints[0],
        "file_count": validation_results[-1]["file_count"],
        "output_bytes": validation_results[-1]["output_bytes"],
        "validation": "PASS",
    }


def _measure_python_heap_peak(project: dict[str, Any], model_path: Path) -> int:
    already_tracing = tracemalloc.is_tracing()
    if not already_tracing:
        tracemalloc.start()
    else:
        tracemalloc.reset_peak()
    try:
        compilation, model = _compile_once(project, model_path)
        validate_compilation(compilation.files, project, model)
        _, peak = tracemalloc.get_traced_memory()
        return peak
    finally:
        if not already_tracing and tracemalloc.is_tracing():
            tracemalloc.stop()


def _find_outliner_node(nodes: list[Any], target_uuid: str) -> dict[str, Any] | None:
    for node in nodes:
        if not isinstance(node, dict):
            continue
        if node.get("uuid") == target_uuid:
            return node
        children = node.get("children")
        if isinstance(children, list):
            found = _find_outliner_node(children, target_uuid)
            if found is not None:
                return found
    return None


def create_scaled_model(source_model: Path, destination: Path, extra_bones: int) -> Path:
    """Create a deterministic, valid Blockbench fixture with extra leaf bones/cubes."""
    if extra_bones < 0 or extra_bones > 128:
        raise ValueError("extra_bones must be between 0 and 128")
    document = json.loads(source_model.read_text(encoding="utf-8"))
    groups = document.get("groups") or []
    elements = document.get("elements") or []
    if not groups or not elements:
        raise VerificationError("Sample Blockbench model needs at least one group and one cube")

    parent_group = next((item for item in groups if item.get("name") == "body"), groups[0])
    parent_node = _find_outliner_node(document.get("outliner") or [], parent_group["uuid"])
    if parent_node is None:
        raise VerificationError("Could not locate the parent bone in the Blockbench outliner")
    parent_node.setdefault("children", [])
    if not isinstance(parent_node["children"], list):
        raise VerificationError("Parent bone has an invalid outliner children list")

    group_template = copy.deepcopy(parent_group)
    cube_template = copy.deepcopy(elements[0])
    base_origin = [float(value) for value in parent_group.get("origin", [0, 0, 0])]

    for index in range(1, extra_bones + 1):
        group_uuid = f"8a000000-0000-4000-8000-{index:012d}"
        cube_uuid = f"9a000000-0000-4000-8000-{index:012d}"
        origin = [base_origin[0], base_origin[1] + index * 0.25, base_origin[2]]

        group = copy.deepcopy(group_template)
        group.update({
            "uuid": group_uuid,
            "name": f"evd_bone_{index:03d}",
            "origin": origin,
            "rotation": [0, 0, 0],
        })

        cube = copy.deepcopy(cube_template)
        cube.update({
            "uuid": cube_uuid,
            "name": f"evd_cube_{index:03d}",
            "from": [origin[0] - 1, origin[1], origin[2] - 1],
            "to": [origin[0] + 1, origin[1] + 2, origin[2] + 1],
            "origin": origin,
            "rotation": [0, 0, 0],
            "uv_offset": [32, 32],
        })

        groups.append(group)
        elements.append(cube)
        parent_node["children"].append({
            "uuid": group_uuid,
            "isOpen": True,
            "children": [cube_uuid],
        })

    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(
        json.dumps(document, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return destination


def workload_metrics(model: dict[str, Any], source_bytes: int) -> dict[str, float | int]:
    bones = len(model["bones"])
    cubes = sum(len(bone["cubes"]) for bone in model["bones"])
    # This is a transparent demo feature, not a universal complexity law.
    complexity = bones + 1.5 * cubes + source_bytes / 4096.0
    return {
        "bones": bones,
        "cubes": cubes,
        "input_bytes": source_bytes,
        "complexity_units": complexity,
    }


def fit_linear_model(points: list[tuple[float, float]]) -> dict[str, float]:
    """Fit wall_ms = intercept_ms + slope_ms_per_unit * complexity_units."""
    if len(points) < 3:
        raise VerificationError("At least three training observations are required")
    xs = [point[0] for point in points]
    ys = [point[1] for point in points]
    mean_x = statistics.fmean(xs)
    mean_y = statistics.fmean(ys)
    denominator = sum((value - mean_x) ** 2 for value in xs)
    if denominator <= 1e-12:
        raise VerificationError("Workload observations do not contain enough scale variation")
    slope = sum((x - mean_x) * (y - mean_y) for x, y in points) / denominator
    intercept = mean_y - slope * mean_x
    if not math.isfinite(slope) or slope <= 0 or not math.isfinite(intercept):
        raise VerificationError("Measured runtime does not support a positive linear cost model")
    return {"intercept_ms": intercept, "slope_ms_per_unit": slope}


def predict_time_ms(model: Mapping[str, float], complexity_units: float) -> float:
    prediction = model["intercept_ms"] + model["slope_ms_per_unit"] * complexity_units
    if not math.isfinite(prediction):
        raise VerificationError("Execution-time prediction is not finite")
    return max(0.1, prediction)


def _absolute_percentage_errors(
    observations: list[tuple[float, float, float]],
    model: Mapping[str, float],
) -> list[float]:
    return [
        abs(actual_ms - predict_time_ms(model, complexity))
        / max(predict_time_ms(model, complexity), 0.1)
        for complexity, actual_ms, _ in observations
    ]


def _robust_high_latency_threshold(
    predicted_ms: float,
    residuals_ms: list[float],
) -> tuple[float, dict[str, float]]:
    center = statistics.median(residuals_ms) if residuals_ms else 0.0
    deviations = [abs(value - center) for value in residuals_ms]
    mad = statistics.median(deviations) if deviations else 0.0
    robust_noise = abs(center) + 6.0 * 1.4826 * mad
    # Keep a 1 ms timer-noise floor; the robust residual term dominates when observed noise is larger.
    threshold = max(1.0, predicted_ms * 0.35, robust_noise)
    return threshold, {"residual_median_ms": center, "residual_mad_ms": mad}


def _run_e1(
    project: dict[str, Any],
    model_path: Path,
    repeats: int,
    batch_size: int,
) -> dict[str, Any]:
    _measure_batch(project, model_path, batch_size)  # warm-up; excluded from samples
    samples = [_measure_batch(project, model_path, batch_size) for _ in range(repeats)]
    fingerprints = {sample["fingerprint"] for sample in samples}
    heap_peak = _measure_python_heap_peak(project, model_path)
    median_wall = statistics.median(sample["wall_ms"] for sample in samples)
    median_cpu = statistics.median(sample["cpu_ms"] for sample in samples)
    deterministic = len(fingerprints) == 1
    return {
        "status": "PASS" if deterministic else "FAIL",
        "workload": workload_metrics(import_bbmodel(model_path), model_path.stat().st_size),
        "median_wall_ms": median_wall,
        "median_cpu_ms": median_cpu,
        "python_tracemalloc_peak_bytes": heap_peak,
        "deterministic": deterministic,
        "all_outputs_valid": all(sample["validation"] == "PASS" for sample in samples),
        "sample_count": len(samples),
        "batch_size": batch_size,
        "samples_wall_ms": [sample["wall_ms"] for sample in samples],
        "output_fingerprint": samples[0]["fingerprint"],
        "file_count": samples[0]["file_count"],
        "output_bytes": samples[0]["output_bytes"],
    }


def _run_e2(
    project: dict[str, Any],
    source_model: Path,
    temp_root: Path,
    repeats: int,
    batch_size: int,
    extra_bones: tuple[int, ...],
    max_holdout_error: float,
) -> tuple[dict[str, Any], dict[str, float] | None, list[float]]:
    scale_results: list[dict[str, Any]] = []
    training_points: list[tuple[float, float]] = []
    holdout_points: list[tuple[float, float, float]] = []
    errors: list[str] = []
    train_count = max(3, repeats - 2)

    for extra in extra_bones:
        workload = None
        try:
            model_path = source_model if extra == 0 else create_scaled_model(
                source_model, temp_root / f"scaled-plus-{extra:03d}.bbmodel", extra
            )
            model = import_bbmodel(model_path)
            source_size = model_path.stat().st_size
            workload = workload_metrics(model, source_size)
            _measure_batch(project, model_path, batch_size)  # per-scale warm-up
            samples = [_measure_batch(project, model_path, batch_size) for _ in range(repeats)]
        except Exception as exc:
            errors.append(f"scale +{extra} bones: {type(exc).__name__}: {exc}")
            scale_results.append({
                "status": "FAIL",
                "extra_bones": extra,
                "workload": workload,
                "error": str(exc),
            })
            continue

        complexity = float(workload["complexity_units"])
        for index, sample in enumerate(samples):
            if index < train_count:
                training_points.append((complexity, float(sample["wall_ms"])))
            else:
                holdout_points.append((
                    complexity,
                    float(sample["wall_ms"]),
                    float(sample["cpu_ms"]),
                ))

        scale_results.append({
            "status": "PASS",
            "extra_bones": extra,
            "workload": workload,
            "median_wall_ms": statistics.median(sample["wall_ms"] for sample in samples),
            "median_cpu_ms": statistics.median(sample["cpu_ms"] for sample in samples),
            "sample_count": len(samples),
            "training_samples": train_count,
            "holdout_samples": len(samples) - train_count,
            "samples_wall_ms": [sample["wall_ms"] for sample in samples],
            "samples_cpu_ms": [sample["cpu_ms"] for sample in samples],
        })

    calibration: dict[str, float] | None = None
    residuals: list[float] = []
    holdout_error: float | None = None
    holdout_max_error: float | None = None
    status = "INCONCLUSIVE"
    max_accepted_outlier_error = 0.75
    try:
        calibration = fit_linear_model(training_points)
        for complexity, actual_ms, _ in holdout_points:
            residuals.append(actual_ms - predict_time_ms(calibration, complexity))
        holdout_errors = _absolute_percentage_errors(holdout_points, calibration)
        holdout_error = statistics.median(holdout_errors) if holdout_errors else math.inf
        holdout_max_error = max(holdout_errors) if holdout_errors else math.inf
        if (
            not errors
            and holdout_points
            and holdout_error <= max_holdout_error
            and holdout_max_error <= max_accepted_outlier_error
        ):
            status = "PASS"
    except (VerificationError, statistics.StatisticsError) as exc:
        errors.append(f"calibration: {exc}")

    result = {
        "status": status,
        "scale_results": scale_results,
        "calibration": calibration,
        "training_sample_count": len(training_points),
        "holdout_sample_count": len(holdout_points),
        "holdout_median_absolute_percentage_error": holdout_error,
        "holdout_max_absolute_percentage_error": holdout_max_error,
        "max_accepted_holdout_error": max_holdout_error,
        "max_accepted_holdout_outlier_error": max_accepted_outlier_error,
        "holdout_residuals_ms": residuals,
        "errors": errors,
        "interpretation": (
            "PASS means the simple model predicted held-out observations within the configured "
            "error budget on this machine and workload only."
        ),
    }
    return result, calibration, residuals


def _run_e3(
    project: dict[str, Any],
    model_path: Path,
    calibration: dict[str, float] | None,
    residuals: list[float],
    e1: dict[str, Any],
    injected_delay_ms: float,
) -> dict[str, Any]:
    model = import_bbmodel(model_path)
    complexity = float(workload_metrics(model, model_path.stat().st_size)["complexity_units"])

    if calibration is not None:
        predicted = predict_time_ms(calibration, complexity)
        calibration_source = "E2 linear regression"
        threshold, noise = _robust_high_latency_threshold(predicted, residuals)
    elif e1.get("samples_wall_ms"):
        baseline_samples = [float(value) for value in e1["samples_wall_ms"]]
        predicted = statistics.median(baseline_samples)
        calibration_source = "E1 baseline median (fallback; no valid E2 model)"
        threshold, noise = _robust_high_latency_threshold(
            predicted,
            [value - predicted for value in baseline_samples],
        )
    else:
        clean = _measure_batch(project, model_path, 1)
        predicted = float(clean["wall_ms"])
        calibration_source = "fresh clean baseline (fallback)"
        threshold, noise = _robust_high_latency_threshold(predicted, [0.0])

    start_wall = time.perf_counter_ns()
    start_cpu = time.process_time_ns()
    compilation, compiled_model = _compile_once(project, model_path)
    time.sleep(max(0.0, injected_delay_ms) / 1000.0)
    actual_wall = (time.perf_counter_ns() - start_wall) / 1_000_000
    actual_cpu = (time.process_time_ns() - start_cpu) / 1_000_000
    validation = validate_compilation(compilation.files, project, compiled_model)
    detected = actual_wall > predicted + threshold

    return {
        "status": "PASS" if detected and validation["status"] == "VALID" else "FAIL",
        "injected_delay_ms": injected_delay_ms,
        "predicted_wall_ms": predicted,
        "actual_wall_ms": actual_wall,
        "actual_cpu_ms": actual_cpu,
        "allowed_deviation_ms": threshold,
        "upper_normal_bound_ms": predicted + threshold,
        "anomaly_detected": detected,
        "output_still_valid": validation["status"] == "VALID",
        "calibration_source": calibration_source,
        "noise_estimate": noise,
    }


def _run_e4(project: dict[str, Any], model_path: Path) -> dict[str, Any]:
    compilation, compiled_model = _compile_once(project, model_path)
    clean_validation = validate_compilation(compilation.files, project, compiled_model)
    corrupted = dict(compilation.files)
    target = "src/main/resources/fabric.mod.json"
    corrupted[target] = "{}\n"

    detected = False
    rejection_reason = None
    try:
        validate_compilation(corrupted, project, compiled_model)
    except ResultValidationError as exc:
        detected = True
        rejection_reason = str(exc)

    original_still_valid = validate_compilation(
        compilation.files, project, compiled_model
    )["status"] == "VALID"
    return {
        "status": "PASS" if detected and original_still_valid else "FAIL",
        "corrupted_file": target,
        "corruption_detected": detected,
        "rejection_reason": rejection_reason,
        "original_output_still_valid": original_still_valid,
        "clean_validation": clean_validation,
    }


def _git_commit() -> str | None:
    result = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    return result.stdout.strip() if result.returncode == 0 else None


def _markdown_report(report: dict[str, Any]) -> str:
    lines = [
        "# EVD-01 — Execution Verification Demo",
        "",
        f"- Overall: **{report['overall_status']}**",
        f"- Created: {report['created_at']}",
        f"- Commit: {report.get('commit_sha') or 'unknown'}",
        f"- Project: {report['project']}",
        f"- Python: {report['environment']['python']}",
        "",
        "## Experiment summary",
        "",
        "| Experiment | Status | Main result |",
        "|---|---|---|",
        f"| E1 Normal execution | {report['experiments']['E1']['status']} | actual {report['experiments']['E1'].get('median_wall_ms', 'N/A')} ms; predicted {report['experiments']['E1'].get('predicted_wall_ms', 'N/A')} ms; deterministic {report['experiments']['E1'].get('deterministic', 'N/A')} |",
        f"| E2 Workload scaling | {report['experiments']['E2']['status']} | holdout median APE {report['experiments']['E2'].get('holdout_median_absolute_percentage_error', 'N/A')}; max APE {report['experiments']['E2'].get('holdout_max_absolute_percentage_error', 'N/A')} |",
        f"| E3 Injected latency | {report['experiments']['E3']['status']} | detected {report['experiments']['E3'].get('anomaly_detected', 'N/A')} |",
        f"| E4 Corrupted output | {report['experiments']['E4']['status']} | corruption detected {report['experiments']['E4'].get('corruption_detected', 'N/A')} |",
        "",
        "## Scope and limitations",
        "",
        "- Timed path: Blockbench file read/import plus in-memory V0.1 compilation.",
        "- Result checks: required files, safe relative paths, manifest SHA-256, Fabric metadata and static analysis report.",
        "- Memory metric is Python tracemalloc peak for one additional run, not total process RSS.",
        "- This demo does not run Gradle, launch Minecraft, or measure in-game TPS/MSPT/FPS.",
        "- Timing results are machine- and environment-specific; they are not universal performance guarantees.",
        "- E2 uses a simple one-feature linear model and a held-out split. It is a prototype, not a production performance predictor.",
        "",
        "## Full report",
        "",
        "See report.json for per-sample timings, model coefficients, residuals, environment and detailed outcomes.",
        "",
    ]
    return "\n".join(lines)


def run_all(
    project_path: Path = DEFAULT_PROJECT,
    out_dir: Path | None = None,
    repeats: int = 5,
    batch_size: int = 3,
    extra_bones: tuple[int, ...] = (0, 4, 12),
    injected_delay_ms: float = 300.0,
    max_holdout_error: float = 0.35,
) -> dict[str, Any]:
    if repeats < 5:
        raise ValueError("repeats must be at least 5 so the model has training and holdout samples")
    if batch_size < 1 or batch_size > 20:
        raise ValueError("batch_size must be between 1 and 20")
    if not extra_bones or 0 not in extra_bones:
        raise ValueError("extra_bones must include 0 as the baseline workload")
    if len(set(extra_bones)) != len(extra_bones):
        raise ValueError("extra_bones values must be unique")
    if injected_delay_ms < 50:
        raise ValueError("injected_delay_ms must be at least 50 ms for a meaningful fault injection")
    if max_holdout_error <= 0:
        raise ValueError("max_holdout_error must be positive")

    project_path = project_path.resolve()
    project = json.loads(project_path.read_text(encoding="utf-8"))
    validate_project(project, project_path)
    model_path = (project_path.parent / project["creature"]["model"]["file"]).resolve()

    created_at = datetime.now(timezone.utc).isoformat()
    if out_dir is None:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        out_dir = Path(tempfile.gettempdir()) / f"mms-evd01-{stamp}"
    out_dir = out_dir.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    if any(out_dir.iterdir()):
        raise ValueError(f"Output directory is not empty: {out_dir}")

    experiments: dict[str, dict[str, Any]] = {}
    calibration: dict[str, float] | None = None
    residuals: list[float] = []

    try:
        experiments["E1"] = _run_e1(project, model_path, repeats, batch_size)
    except Exception as exc:
        experiments["E1"] = {"status": "FAIL", "error": f"{type(exc).__name__}: {exc}"}

    with tempfile.TemporaryDirectory(prefix="mms-evd01-scale-") as temporary:
        try:
            e2, calibration, residuals = _run_e2(
                project,
                model_path,
                Path(temporary),
                repeats,
                batch_size,
                extra_bones,
                max_holdout_error,
            )
            experiments["E2"] = e2
            # Only use a predictor for anomaly detection after its holdout check passes.
            if e2["status"] != "PASS":
                calibration = None
                residuals = []
        except Exception as exc:
            experiments["E2"] = {"status": "FAIL", "error": f"{type(exc).__name__}: {exc}"}

    if calibration is not None and experiments["E1"].get("workload"):
        baseline_complexity = float(experiments["E1"]["workload"]["complexity_units"])
        predicted_baseline = predict_time_ms(calibration, baseline_complexity)
        actual_baseline = float(experiments["E1"]["median_wall_ms"])
        experiments["E1"]["predicted_wall_ms"] = predicted_baseline
        experiments["E1"]["prediction_median_absolute_percentage_error"] = (
            abs(actual_baseline - predicted_baseline) / max(predicted_baseline, 0.1)
        )

    try:
        experiments["E3"] = _run_e3(
            project,
            model_path,
            calibration,
            residuals,
            experiments["E1"],
            injected_delay_ms,
        )
    except Exception as exc:
        experiments["E3"] = {"status": "FAIL", "error": f"{type(exc).__name__}: {exc}"}

    try:
        experiments["E4"] = _run_e4(project, model_path)
    except Exception as exc:
        experiments["E4"] = {"status": "FAIL", "error": f"{type(exc).__name__}: {exc}"}

    statuses = [experiments[name]["status"] for name in ("E1", "E2", "E3", "E4")]
    if "FAIL" in statuses:
        overall = "FAIL"
    elif "INCONCLUSIVE" in statuses:
        overall = "INCONCLUSIVE"
    else:
        overall = "PASS"

    report = {
        "schema_version": "1.0.0",
        "demo": "EVD-01",
        "created_at": created_at,
        "overall_status": overall,
        "commit_sha": _git_commit(),
        "project": str(project_path),
        "environment": {
            "python": sys.version.split()[0],
            "platform": platform.platform(),
            "machine": platform.machine(),
            "processor": platform.processor() or None,
            "cpu_count": __import__("os").cpu_count(),
        },
        "parameters": {
            "repeats": repeats,
            "batch_size": batch_size,
            "extra_bones": list(extra_bones),
            "injected_delay_ms": injected_delay_ms,
            "max_holdout_error": max_holdout_error,
        },
        "experiments": experiments,
    }

    (out_dir / "report.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    (out_dir / "report.md").write_text(_markdown_report(report), encoding="utf-8")
    report["report_directory"] = str(out_dir)
    return report


def _parse_extra_bones(value: str) -> tuple[int, ...]:
    try:
        result = tuple(int(part.strip()) for part in value.split(",") if part.strip())
    except ValueError as exc:
        raise argparse.ArgumentTypeError("extra-bones must be comma-separated integers") from exc
    if not result or any(number < 0 or number > 128 for number in result):
        raise argparse.ArgumentTypeError("extra-bones values must be between 0 and 128")
    if 0 not in result or len(set(result)) != len(result):
        raise argparse.ArgumentTypeError("extra-bones must contain unique values including 0")
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m execution_verification",
        description="Run all EVD-01 execution verification experiments in one command.",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run-all", help="Run E1–E4 and write JSON/Markdown reports")
    run.add_argument("--project", type=Path, default=DEFAULT_PROJECT)
    run.add_argument("--out", type=Path, default=None)
    run.add_argument("--repeats", type=int, default=5)
    run.add_argument("--batch-size", type=int, default=3)
    run.add_argument("--extra-bones", type=_parse_extra_bones, default=(0, 4, 12))
    run.add_argument("--injected-delay-ms", type=float, default=300.0)
    run.add_argument("--max-holdout-error", type=float, default=0.35)
    args = parser.parse_args(argv)

    try:
        report = run_all(
            project_path=args.project,
            out_dir=args.out,
            repeats=args.repeats,
            batch_size=args.batch_size,
            extra_bones=args.extra_bones,
            injected_delay_ms=args.injected_delay_ms,
            max_holdout_error=args.max_holdout_error,
        )
    except Exception as exc:
        print(f"ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2

    print(f"EVD-01 overall: {report['overall_status']}")
    for name in ("E1", "E2", "E3", "E4"):
        print(f"  {name}: {report['experiments'][name]['status']}")
    print(f"Report: {report['report_directory']}/report.md")
    return 0 if report["overall_status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
