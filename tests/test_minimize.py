"""Restrained minimization of an inpainted structure (CPU only, a few seconds).

The fixture is residues 70-96 of the 1TON example: ``template.cif`` lacks
residues 80-86, ``prediction_model_0.cif`` is an unminimized PATCHR prediction
of the same stretch, with a stretched bond at one junction.
"""

import json
import shutil
from pathlib import Path

import gemmi
import pytest

from boltz.minimize import assess, classify_atoms, minimize_outputs, minimize_prediction

DATA = Path(__file__).parent / "data" / "minimize"
TEMPLATE = DATA / "template.cif"
PREDICTION = DATA / "prediction_model_0.cif"


def _atom_rows(path: Path) -> dict:
    """{atom id: every column of its _atom_site row} as written in the file."""
    block = gemmi.cif.read(str(path))[0]
    tags = list(block.get_mmcif_category("_atom_site.").keys())
    return {row[tags.index("id")]: list(row) for row in block.find("_atom_site.", tags)}, tags


def _structure(path: Path) -> gemmi.Structure:
    return gemmi.read_structure(str(path))


@pytest.fixture()
def prediction(tmp_path):
    target = tmp_path / PREDICTION.name
    shutil.copyfile(PREDICTION, target)
    return target


def test_template_atoms_still_in_place_are_fixed():
    fixed, n_template, n_matched, median = classify_atoms(_structure(PREDICTION), _structure(TEMPLATE))

    assert n_matched == n_template == 163
    assert median < 0.05
    # Boundary refinement moved a few atoms next to the rebuilt stretch; the
    # rest of the template is still where it was deposited.
    assert 100 < len(fixed) < n_template
    # Nothing of the rebuilt residues can be fixed: the template does not have them.
    assert not any(80 <= number <= 86 for _, number, _ in fixed)


def test_minimization_moves_only_free_atoms(prediction):
    before, tags = _atom_rows(prediction)
    fixed, *_ = classify_atoms(_structure(prediction), _structure(TEMPLATE))
    key_of = {
        str(atom.serial): (chain.name, res.seqid.num, atom.name)
        for chain in _structure(prediction)[0] for res in chain for atom in res
    }

    report = minimize_prediction(prediction, TEMPLATE)

    assert report.status == "minimized", report.reason
    after, tags_after = _atom_rows(prediction)
    assert tags_after == tags and after.keys() == before.keys()
    xyz = [tags.index(t) for t in ("Cartn_x", "Cartn_y", "Cartn_z")]
    changed = {i for i in before if before[i] != after[i]}
    # Only coordinates change, and never those of a fixed atom.
    for i in changed:
        assert [v for n, v in enumerate(before[i]) if n not in xyz] == [
            v for n, v in enumerate(after[i]) if n not in xyz
        ]
        assert key_of[i] not in fixed
    assert len(changed) == report.free_atoms > 0
    assert report.fixed_atoms == len(fixed)

    # Geometry did not get worse, and the stretched junction bond is repaired.
    assert report.before.junction_bonds_off > 0
    assert report.after.junction_bonds_off < report.before.junction_bonds_off
    assert report.after.junction_bonds_broken == 0
    assert report.after.clashes <= report.before.clashes
    assert report.after.d_residues == report.before.d_residues == []
    assert report.after.cis_peptides == report.before.cis_peptides == []
    assert report.max_displacement < 6.0

    # The unminimized model is kept, and the report is written next to it.
    raw = prediction.with_name("prediction_raw_0.cif")
    assert raw.read_bytes() == PREDICTION.read_bytes()
    saved = json.loads(prediction.with_name("minimization_prediction_model_0.json").read_text())
    assert saved["status"] == "minimized" and saved["free_atoms"] == report.free_atoms


def test_a_template_that_does_not_match_leaves_the_file_alone(prediction, tmp_path):
    # The template of a different structure: residue numbers do not line up.
    other = tmp_path / "other.cif"
    st = _structure(TEMPLATE)
    for res in st[0][0]:
        res.seqid.num += 500
    st.make_mmcif_document().write_file(str(other))

    report = minimize_prediction(prediction, other)

    assert report.status == "skipped"
    assert "does not match" in report.reason
    assert prediction.read_bytes() == PREDICTION.read_bytes()
    assert not prediction.with_name("prediction_raw_0.cif").exists()


def test_nothing_to_relax_leaves_the_file_alone(tmp_path):
    # A "prediction" that is just the template: every atom is fixed.
    target = tmp_path / "same_model_0.cif"
    shutil.copyfile(TEMPLATE, target)

    report = minimize_prediction(target, TEMPLATE)

    assert report.status == "unchanged"
    assert target.read_bytes() == TEMPLATE.read_bytes()


def test_a_failure_is_reported_not_raised(prediction, tmp_path):
    missing = tmp_path / "no_such_template.cif"

    report = minimize_prediction(prediction, missing)

    assert report.status == "failed"
    assert prediction.read_bytes() == PREDICTION.read_bytes()


def test_minimize_outputs_finds_models_through_the_yaml(tmp_path):
    inputs = tmp_path / "inputs"
    inputs.mkdir()
    shutil.copyfile(TEMPLATE, inputs / "T.cif")
    (inputs / "job.yaml").write_text("version: 1\nsequences: []\ntemplates:\n  - cif: T.cif\n")
    out = tmp_path / "out" / "patchr_results_job" / "predictions" / "job"
    out.mkdir(parents=True)
    shutil.copyfile(PREDICTION, out / "job_model_0.cif")
    lines = []

    reports = minimize_outputs([inputs / "job.yaml"], tmp_path / "out", echo=lines.append)

    assert [r.status for r in reports] == ["minimized"]
    assert len(lines) == 1 and "job_model_0.cif: minimized" in lines[0]
    assert (out / "job_raw_0.cif").exists()


def test_report_warns_about_what_is_still_wrong():
    from boltz.minimize import MinimizeReport, Quality

    clean = MinimizeReport(model="m.cif", status="minimized", before=Quality(), after=Quality())
    assert "WARNING" not in clean.line()

    # A minimized model that still has a broken bond says so.
    left = MinimizeReport(
        model="m.cif", status="minimized",
        before=Quality(junction_bonds_broken=3), after=Quality(junction_bonds_broken=1),
    )
    assert "WARNING: 1 junction bond(s) still broken" in left.line()

    # A rejected model is the prediction as it was: warn about its own state.
    kept = MinimizeReport(
        model="m.cif", status="rejected", reason="an atom moved 26.1 A",
        before=Quality(junction_bonds_broken=6, severe_clashes=40), after=Quality(),
    )
    assert "6 junction bond(s) still broken; 40 atom pair(s) closer than 1.5 A" in kept.line()


def test_assess_counts_what_it_says():
    quality = assess(_structure(PREDICTION))

    assert quality.junction_bonds_off >= quality.junction_bonds_broken
    assert quality.d_residues == [] and quality.cis_peptides == []
