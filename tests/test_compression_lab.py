"""Contracts that protect shared evidence, not implementation-mirroring tests."""
import contextlib
import csv
import io
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from compression_lab.common import ROOT, digest, read_json, read_trials, write_json
from compression_lab.registry import dependencies, load_datasets, load_registry, resolve_plan
from compression_lab.report import compare, report, verify
from compression_lab.runner import exclusive_timing, run
from compression_lab.scaffold import scaffold


class FrameworkTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="matrix_contract_")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        shutil.copytree(ROOT / "compression_lab", self.root / "compression_lab", ignore=shutil.ignore_patterns("__pycache__"))
        for name in ("codecs", "plans", "datasets", "fixtures"):
            (self.root / "benchmarks" / name).mkdir(parents=True)
        self.dataset = self.root / "benchmarks/datasets/smoke.csv"
        self.write_datasets([("a", b"x" * 128, "dev", "source-a"), ("empty", b"", "dev", "source-empty")])
        self.spec = {"id": "test.rle", "encode": "compression_lab.example_codec:encode",
                     "decode": "compression_lab.example_codec:decode", "parameters": {},
                     "native_policy": "explicit", "mechanisms": ["run_length", "selection"],
                     "description": "Contract fixture", "complexity": "low", "max_input_bytes": 1048576}
        self.registry = self.root / "benchmarks/codecs/test.json"
        self.save_spec()
        self.plan_path = self.root / "benchmarks/plans/test.json"
        self.plan = {"schema_version": 1, "id": "test", "purpose": "Test contracts",
                     "interpretation": "Synthetic correctness only", "datasets": ["benchmarks/datasets/smoke.csv"],
                     "codecs": ["test.rle"], "repeats": 1,
                     "limits": {"budget_seconds": 10, "cell_timeout_seconds": 2,
                                "timing_gate_ms": 5000, "timing_gate_input_bytes": 70000,
                                "timing_gate_mode": "combined"}}
        self.save_plan()

    def save_spec(self):
        write_json(self.registry, {"schema_version": 1, "codecs": [self.spec]})

    def save_plan(self):
        write_json(self.plan_path, self.plan)

    def write_datasets(self, cases):
        rows = []
        for name, blob, split, source in cases:
            p = self.root / "benchmarks/fixtures" / name
            p.write_bytes(blob)
            rows.append(dict(id=name, path=str(p.relative_to(self.root)), bytes=len(blob),
                             sha256=digest(blob), family="synthetic", split=split, source_id=source))
        with self.dataset.open("w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0])); w.writeheader(); w.writerows(rows)

    def execute(self, name="test-run", **kwargs):
        with contextlib.redirect_stdout(io.StringIO()):
            return run(self.root, self.plan_path, name, **kwargs)

    def custom(self, source, native_policy="no_fallback"):
        (self.root / "custom.py").write_text(source)
        self.spec.update(encode="custom:encode", decode="custom:decode", native_policy=native_policy)
        self.save_spec()

    def test_native_fallback_and_fresh_decoders(self):
        out = self.execute()
        rows = read_trials(out / "trials.jsonl")
        self.assertEqual([r["status"] for r in rows], ["ok", "ok"])
        self.assertTrue(all(r["fresh_native_roundtrip"] and r["fresh_returned_roundtrip"] for r in rows))
        self.assertGreater(rows[1]["native_bytes"], rows[1]["encoded_bytes"])
        self.assertEqual(verify(out)["status"], "passed")
        summary = report(out)
        self.assertTrue(summary["cohorts"][0]["complete"])

    def test_collaborator_bytes_interface_and_parameters(self):
        self.custom("def encode(data, shift=7):\n return bytes([shift])+bytes(x^shift for x in data)\ndef decode(blob):\n return bytes(x^blob[0] for x in blob[1:])\n")
        self.spec["parameters"] = {"shift": 23}; self.save_spec()
        out = self.execute()
        self.assertTrue(all(r["status"] == "ok" for r in read_trials(out / "trials.jsonl")))

    def test_stateful_decoder_is_rejected(self):
        self.custom("last=b''\ndef encode(data):\n global last\n last=data\n return b'x'\ndef decode(blob):\n return last\n")
        out = self.execute()
        self.assertEqual(read_trials(out / "trials.jsonl")[0]["status"], "error")
        self.assertEqual(read_json(out / "metadata.json")["status"], "completed_with_failures")
        self.assertFalse(report(out)["cohorts"][0]["complete"])

    def test_fallback_cannot_hide_broken_native(self):
        self.custom("from compression_lab.api import Encoded\ndef encode(data):\n return Encoded(b'R'+data,b'broken')\ndef decode(blob):\n return blob[1:]\n", "explicit")
        out = self.execute()
        self.assertTrue(all(r["status"] == "error" for r in read_trials(out / "trials.jsonl")))

    def test_no_decoder_parameters_are_passed(self):
        self.custom("def encode(data, shift=0):\n return bytes(x^shift for x in data)\ndef decode(blob, shift=0):\n return bytes(x^shift for x in blob)\n")
        self.spec["parameters"] = {"shift": 9}; self.save_spec()
        out = self.execute()
        self.assertEqual(read_trials(out / "trials.jsonl")[0]["status"], "error")

    def test_duplicate_codec_registration_rejected(self):
        shutil.copyfile(self.registry, self.registry.with_name("duplicate.json"))
        with self.assertRaisesRegex(ValueError, "Duplicate codec"):
            load_registry(self.root)

    def test_registry_accepts_symlinked_root(self):
        # macOS temp dirs live under /var -> /private/var; any symlinked root must work.
        link = Path(self.tmp.name + "_link")
        link.symlink_to(self.root, target_is_directory=True)
        self.addCleanup(link.unlink)
        self.assertEqual(load_registry(link)["test.rle"]["manifest"], "benchmarks/codecs/test.json")
        self.assertEqual(resolve_plan(link, link / "benchmarks/plans/test.json")["plan"]["id"], "test")

    def test_split_leakage_by_source_or_bytes_rejected(self):
        for cases in ([('a', b'a', 'dev', 'same'), ('b', b'b', 'validation', 'same')],
                      [('a', b'a', 'dev', 'one'), ('b', b'a', 'validation', 'two')]):
            self.write_datasets(cases)
            with self.assertRaisesRegex(ValueError, "cross dataset splits"):
                load_datasets(self.root, ["benchmarks/datasets/smoke.csv"])

    def test_changed_input_hash_rejected_before_execution(self):
        (self.root / "benchmarks/fixtures/a").write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "hash/size"):
            resolve_plan(self.root, self.plan_path)

    def test_compression_library_and_dynamic_import_rejected(self):
        for code in ("import zlib\n", "import subprocess\n", "__import__('zlib')\n"):
            self.custom(code+"def encode(x): return x\ndef decode(x): return x\n")
            with self.assertRaises(ValueError):
                resolve_plan(self.root, self.plan_path)

    def test_import_closure_and_package_script_branch(self):
        (self.root / "pkg").mkdir()
        (self.root / "pkg/__init__.py").write_text("VALUE=1\n")
        (self.root / "pkg/helper.py").write_text("VALUE=2\n")
        (self.root / "pkg/codec.py").write_text("if __package__:\n from .helper import VALUE\nelse:\n from unavailable import VALUE\ndef encode(data): return data\n")
        sources = dependencies(self.root, ["pkg.codec:encode"])
        self.assertEqual(set(sources), {"pkg/codec.py", "pkg/helper.py", "pkg/__init__.py"})

    def test_existing_run_needs_explicit_resume_and_does_not_duplicate(self):
        out = self.execute()
        journal = (out / "trials.jsonl").read_bytes()
        with self.assertRaisesRegex(ValueError, "Run exists"):
            self.execute()
        self.execute(resume=True)
        self.assertEqual((out / "trials.jsonl").read_bytes(), journal)

    def test_resume_rejects_code_and_plan_mutation(self):
        self.execute()
        self.plan["purpose"] = "Changed hypothesis"; self.save_plan()
        with self.assertRaisesRegex(ValueError, "changed"):
            self.execute(resume=True)
        self.plan["purpose"] = "Test contracts"; self.save_plan()
        with (self.root / "compression_lab/example_codec.py").open("a") as f:
            f.write("\n# changed implementation\n")
        with self.assertRaisesRegex(ValueError, "changed"):
            self.execute(resume=True)

    def test_budget_interruption_can_resume_without_false_failure(self):
        out = self.execute(budget_seconds=0.001)
        self.assertEqual(read_json(out / "metadata.json")["status"], "budget_exhausted")
        self.assertEqual(read_trials(out / "trials.jsonl"), [])
        self.execute(resume=True, budget_seconds=10)
        self.assertEqual(read_json(out / "metadata.json")["status"], "completed")
        self.assertEqual(len(read_trials(out / "trials.jsonl")), 2)

    def test_timeout_is_not_a_zero_byte_success(self):
        self.custom("import time\ndef encode(data):\n time.sleep(1)\n return data\ndef decode(blob): return blob\n")
        self.plan["limits"]["cell_timeout_seconds"] = 0.1; self.save_plan()
        out = self.execute()
        for row in read_trials(out / "trials.jsonl"):
            self.assertEqual(row["status"], "timeout")
            self.assertNotIn("encoded_bytes", row)
        self.assertIsNone(report(out)["cohorts"][0]["encoded_bytes"])

    def test_concurrent_timing_lock_released_after_exception(self):
        with self.assertRaisesRegex(RuntimeError, "Another"):
            with exclusive_timing(self.root):
                with exclusive_timing(self.root):
                    pass
        with exclusive_timing(self.root):
            pass

    def test_partial_journal_and_duplicate_cells_rejected(self):
        out = self.execute()
        path = out / "trials.jsonl"; raw = path.read_bytes()
        path.write_bytes(raw[:-1])
        with self.assertRaisesRegex(ValueError, "Incomplete journal"):
            read_trials(path)
        path.write_bytes(raw+raw.splitlines()[0]+b"\n")
        with self.assertRaisesRegex(ValueError, "Duplicate cell"):
            read_trials(path)

    def test_tampered_snapshot_or_result_fails_audit(self):
        out = self.execute()
        path = out / "code/compression_lab/example_codec.py"
        path.write_text("# tampered\n")
        self.assertEqual(verify(out)["status"], "failed")

    def test_missing_completed_cell_and_manifest_change_fail_audit(self):
        out = self.execute()
        path = out / "trials.jsonl"
        raw = path.read_bytes()
        path.write_bytes(raw.splitlines()[0] + b"\n")
        self.assertEqual(verify(out)["status"], "failed")
        path.write_bytes(raw)
        manifest = read_json(out / "manifest.json")
        manifest["plan"]["purpose"] = "edited after execution"
        write_json(out / "manifest.json", manifest)
        self.assertEqual(verify(out)["status"], "failed")

    def test_compare_keeps_versions_separate_and_deduplicates(self):
        first = self.execute("first")
        self.spec["parameters"] = {"use_runs": False}; self.save_spec()
        second = self.execute("second")
        result = compare([first, second, first], self.root / "comparison")
        self.assertEqual(len(result["rows"]), 2)
        self.assertTrue(all(r["common_files"] == 2 for r in result["rows"]))
        self.assertNotEqual(result["rows"][0]["codec_fingerprint"], result["rows"][1]["codec_fingerprint"])

    def test_scaffold_runs_without_central_edits(self):
        path = scaffold(self.root, "teammate")
        with contextlib.redirect_stdout(io.StringIO()):
            out = run(self.root, path, "teammate-test")
        self.assertEqual(verify(out)["ok"], 4)
        self.assertEqual(len(report(out)["cohorts"]), 2)
        with self.assertRaisesRegex(ValueError, "already exists"):
            scaffold(self.root, "teammate")

    def test_paths_cannot_escape_repository(self):
        self.plan["datasets"] = ["../outside.csv"]; self.save_plan()
        with self.assertRaisesRegex(ValueError, "escapes"):
            resolve_plan(self.root, self.plan_path)


if __name__ == "__main__":
    unittest.main()
