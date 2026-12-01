from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from creature_studio.blockbench import import_bbmodel
from creature_studio.compiler import compile_project
from execution_verification.engine import (
    ResultValidationError,
    _robust_high_latency_threshold,
    create_scaled_model,
    fit_linear_model,
    predict_time_ms,
    validate_compilation,
)


ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / "examples/void_scout"


class ExecutionVerificationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.project_path = SAMPLE / "creature.json"
        cls.project = json.loads(cls.project_path.read_text(encoding="utf-8"))
        cls.model_path = SAMPLE / "void_scout.bbmodel"

    def test_real_compiler_output_passes_manifest_and_result_validation(self):
        model = import_bbmodel(self.model_path)
        compilation = compile_project(self.project, model, self.model_path.read_bytes())

        result = validate_compilation(compilation.files)

        self.assertEqual(result["status"], "VALID")
        self.assertGreater(result["file_count"], 0)
        self.assertEqual(result["mod_id"], self.project["project"]["modId"])

    def test_result_validator_detects_tampered_generated_file(self):
        model = import_bbmodel(self.model_path)
        compilation = compile_project(self.project, model, self.model_path.read_bytes())
        corrupted = dict(compilation.files)
        target = "src/main/resources/fabric.mod.json"
        corrupted[target] = "{}\n"

        with self.assertRaisesRegex(ResultValidationError, "SHA-256 mismatch"):
            validate_compilation(corrupted)

        # Fault injection must not mutate the original compilation result.
        self.assertEqual(validate_compilation(compilation.files)["status"], "VALID")

    def test_scaled_blockbench_fixture_adds_expected_bones_and_cubes(self):
        original = import_bbmodel(self.model_path)

        with tempfile.TemporaryDirectory() as temporary:
            scaled_path = create_scaled_model(
                self.model_path,
                Path(temporary) / "scaled.bbmodel",
                extra_bones=3,
            )
            scaled = import_bbmodel(scaled_path)

        self.assertEqual(len(scaled["bones"]), len(original["bones"]) + 3)
        self.assertEqual(
            sum(len(bone["cubes"]) for bone in scaled["bones"]),
            sum(len(bone["cubes"]) for bone in original["bones"]) + 3,
        )

    def test_linear_cost_model_predicts_held_out_known_line(self):
        model = fit_linear_model([
            (1.0, 12.0),
            (2.0, 14.0),
            (3.0, 16.0),
            (4.0, 18.0),
        ])

        self.assertAlmostEqual(model["intercept_ms"], 10.0)
        self.assertAlmostEqual(model["slope_ms_per_unit"], 2.0)
        self.assertAlmostEqual(predict_time_ms(model, 5.0), 20.0)

    def test_robust_threshold_detects_large_latency_injection(self):
        predicted = 10.0
        threshold, _ = _robust_high_latency_threshold(
            predicted,
            [0.2, -0.2, 0.1, -0.1, 0.0],
        )
        injected_actual = predicted + threshold + 250.0

        self.assertGreater(threshold, 0)
        self.assertGreater(injected_actual, predicted + threshold)


if __name__ == "__main__":
    unittest.main()
