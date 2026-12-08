"""report.py: the final report, one self-contained page with each target's map in NiiVue."""

import importlib.util
import json
import sys
from pathlib import Path

import pytest

nib = pytest.importorskip("nibabel")
np = pytest.importorskip("numpy")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).parent))
from test_review_page import review  # noqa: E402,F401  (the fixture: a review with two targets)


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


report = load("report", ROOT / "skills/cbma-nimare/scripts/report.py")


def _nifti(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    nib.save(nib.Nifti1Image(np.asarray(data, dtype=np.float32), np.diag([2, 2, 2, 1])), str(path))


def _maps(folder):
    """A 4x4x4 map: z everywhere, significant (corrected p < .05) at two voxels only."""
    z = np.full((4, 4, 4), 0.5)
    z[1, 1, 1], z[2, 2, 2] = 3.2, 2.8
    p = np.full((4, 4, 4), 0.6)
    p[1, 1, 1], p[2, 2, 2] = 0.001, 0.03
    _nifti(folder / report.CORRECTED, z)
    _nifti(folder / report.P_CORRECTED, p)
    _nifti(folder / report.UNCORRECTED, z)
    (folder / report.CLUSTERS).write_text(
        "Cluster ID\tX\tY\tZ\tPeak Stat\tCluster Size (mm3)\n"
        "PositiveTail 1\t-4.0\t50.0\t12.0\t3.2\t64\n"
        "PositiveTail 1a\t0.0\t40.0\t6.0\t1.9\t\n"
        "PositiveTail 2\t10.0\t46.0\t-24.0\t2.8\t8\n"
        "PositiveTail 3\t-18.0\t-62.0\t-8.0\t1.93\t112\n")
    (folder / "summary.json").write_text(json.dumps({"target": folder.name, "analyses": 2, "studies": 1,
                                                    "estimator": "mkdadensity", "corrector": "fdr"}))
    (folder / "boilerplate.txt").write_text("A multilevel kernel density (MKDA) meta-analysis \\citep{wager2007meta} was performed.")


def _export(rv, title):
    nimads = rv / "results" / "nimads"
    nimads.mkdir(parents=True, exist_ok=True)
    (nimads / "studyset.json").write_text(json.dumps({"studies": [
        {"id": "10000000", "pmid": "10000000", "name": title, "year": 2010, "authors": "Doe J, Roe R",
         "publication": "J", "metadata": {"fulltext_source": "neurostore"},
         "analyses": [{"id": "10000000-0", "name": "food > neutral"}, {"id": "10000000-1", "name": "drug > neutral"}]}]}))
    (nimads / "annotation.json").write_text(json.dumps({"notes": [
        {"analysis_id": "10000000-0", "note": {"food": True, "drug": False}},
        {"analysis_id": "10000000-1", "note": {"food": False, "drug": True}}]}))


def test_significance_comes_from_the_corrected_p_map(tmp_path):
    _maps(tmp_path / "food")
    stats = report.map_stats(tmp_path / "food")
    # 64 voxels have a corrected z; 2 are significant, the lowest at z = 2.8.
    assert stats["voxels"] == 2 and stats["min_z"] == 2.8 and stats["max_z"] == 3.2


def test_the_page_holds_each_maps_studies_and_only_significant_clusters(review):
    for target in ("food", "drug"):
        _maps(review / "results" / "meta" / target)
    _export(review, "Food cues </script><b>and craving</b>")
    data = report.build(review, template="AAAA")
    food = next(t for t in data["targets"] if t["name"] == "food")
    assert [c["id"] for c in food["clusters"]] == ["1", "2"]            # peaks of 1.9 and 1.93 are not significant
    assert [s["analyses"] for s in food["included"]] == [["food > neutral"]]
    assert food["included"][0]["source"] == "neurostore"
    assert food["corrected"] and food["uncorrected"] and food["map"]["voxels"] == 2
    assert data["judges"]["abstract"] == ["m"]                          # the model, from claude-code/m/effort-low/x
    assert data["exclusions"]["abstract"] == [{"id": "I2", "text": "Task fMRI", "n": 14}]
    assert {r["id"]: r["n"] for r in data["exclusions"]["fulltext"]} == {"I2": 1, "E1": 1}

    page = report.render(data)
    assert page.startswith("<!doctype html>") and "<title>review results</title>" in page
    # Review text cannot close the data block: every "</" inside it is escaped.
    blob = page.split('<script id="report-data" type="application/json">')[1].split("</script>")[0]
    assert "<\\/script>" in blob and json.loads(blob)["targets"][0]["included"][0]["title"].startswith("Food cues </script>")
    # NiiVue, pinned, is the only external script.
    assert page.count("<script src=") == 1 and "@niivue/niivue@0.46.0/dist/niivue.umd.js" in page

    fragment = report.render(data, artifact=True)
    assert fragment.startswith("<title>") and "<!doctype" not in fragment


def test_a_target_without_a_map_is_reported_not_dropped(review):
    _export(review, "A study")
    data = report.build(review, template="AAAA")
    assert [t["name"] for t in data["targets"]] == ["food", "drug"]
    assert all(t["corrected"] is None and t["clusters"] == [] for t in data["targets"])


def test_a_viewer_that_cannot_start_keeps_its_reason_on_screen():
    """A cloud test found the viewer box dark with no explanation: startViewer() showed why
    (NiiVue blocked, or no WebGL 2) and returned null, and its caller then cleared the status
    unconditionally. The reason must stay, and each cause must name its own fix."""
    page = (ROOT / "skills" / "cbma-nimare" / "assets" / "report.html").read_text()
    assert "if (nv) setStatus('')" in page
    assert "ui.nv = nv; setStatus('')" not in page
    assert "could not be loaded from cdn.jsdelivr.net" in page
    assert "needs WebGL 2" in page and "default browser" in page
