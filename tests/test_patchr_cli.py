"""CPU-only checks of the PATCHR command-line plumbing.

These cover input discovery, template path resolution and output
post-processing. None of them loads a model or needs a GPU.
"""

from pathlib import Path

import gemmi
import pytest
import yaml

from boltz.data.parse.schema import _resolve_template_path as resolve_boltz
from boltz.main import check_inputs
from boltz.patchr_cli import _require_predictions
from boltz.sim_ready import shorten_chain_names
from protenix.data.inference.yaml_parser import (
    _resolve_template_path as resolve_protenix,
)
from protenix_runner.cif_postprocess import _replace_entity_poly_with_template

REPO = Path(__file__).resolve().parents[1]
EXAMPLES = sorted((REPO / "examples" / "inpainting").rglob("*.yaml"))


@pytest.mark.parametrize("resolve", [resolve_boltz, resolve_protenix])
def test_template_path_is_looked_up_next_to_the_yaml(resolve, tmp_path, monkeypatch):
    (tmp_path / "inputs").mkdir()
    yaml_path = tmp_path / "inputs" / "job.yaml"
    template = tmp_path / "inputs" / "T.cif"
    template.touch()
    monkeypatch.chdir(tmp_path)

    assert resolve("T.cif", str(yaml_path)) == str(template.resolve())
    # A path written relative to the working directory still resolves.
    assert resolve("inputs/T.cif", str(yaml_path)) == str(template.resolve())
    # A missing file is reported at the location next to the YAML.
    assert resolve("missing.cif", str(yaml_path)) == str(
        (tmp_path / "inputs" / "missing.cif").resolve()
    )


@pytest.mark.parametrize("example", EXAMPLES, ids=lambda p: p.parent.name + "/" + p.name)
def test_example_templates_exist(example):
    """Every shipped example must point at template files that are in the repo."""
    templates = yaml.safe_load(example.read_text())["templates"]
    for template in templates:
        for key in ("cif", "inpainting_metadata"):
            if key in template:
                resolved = Path(resolve_boltz(template[key], str(example)))
                assert resolved.is_file(), f"{example.name}: {key} -> {resolved}"
                assert resolved == Path(resolve_protenix(template[key], str(example)))


def test_directory_input_keeps_only_yaml_and_fasta(tmp_path):
    for name in ("a.yaml", "b.fasta", "A.cif", "a_inpainting_metadata.json"):
        (tmp_path / name).touch()
    (tmp_path / "subdir").mkdir()

    assert [p.name for p in check_inputs(tmp_path)] == ["a.yaml", "b.fasta"]


def test_directory_without_inputs_is_an_error(tmp_path):
    (tmp_path / "A.cif").touch()
    with pytest.raises(RuntimeError, match="No .fasta or .yaml"):
        check_inputs(tmp_path)


def test_require_predictions(tmp_path):
    inputs = tmp_path / "inputs"
    inputs.mkdir()
    for name in ("one.yaml", "two.yaml", "one_inpainting_metadata.json", "ONE.cif"):
        (inputs / name).touch()
    out = tmp_path / "out" / "patchr_results_inputs" / "predictions"
    (out / "one").mkdir(parents=True)
    (out / "one" / "one_model_0.cif").touch()

    # "two" produced nothing.
    with pytest.raises(SystemExit) as failure:
        _require_predictions(data=str(inputs), out_dir=str(tmp_path / "out"))
    assert failure.value.code == 1

    (out / "two").mkdir()
    (out / "two" / "two_model_0.pdb").touch()  # --output_format pdb
    _require_predictions(data=str(inputs), out_dir=str(tmp_path / "out"))


def test_long_chain_names_are_shortened_for_pdb():
    st = gemmi.Structure()
    model = gemmi.Model("1")
    for name in ("A", "B", "B-2", "A-2"):
        chain = gemmi.Chain(name)
        residue = gemmi.Residue()
        residue.name = "GLY"
        residue.seqid = gemmi.SeqId("1")
        atom = gemmi.Atom()
        atom.name = "CA"
        residue.add_atom(atom)
        chain.add_residue(residue)
        model.add_chain(chain)
    st.add_model(model)

    renamed = shorten_chain_names(st)

    names = [chain.name for chain in st[0]]
    assert names[:2] == ["A", "B"]
    assert set(renamed) == {"B-2", "A-2"}
    assert all(len(name) == 1 for name in names)
    assert len(set(names)) == 4
    st.make_pdb_string()  # must not raise "chain name too long"


TEMPLATE_ENTITY_POLY = """data_T
#
loop_
_entity_poly.entity_id
_entity_poly.type
_entity_poly.pdbx_seq_one_letter_code
_entity_poly.pdbx_strand_id
1 'polypeptide(L)' GA A
#
"""


@pytest.mark.parametrize(
    "prediction",
    [
        # One polymer entity: written as key-value pairs.
        "data_P\n#\n_entry.id   x\n#\n"
        "_entity_poly.entity_id        1\n"
        "_entity_poly.pdbx_strand_id   A\n"
        "_entity_poly.type             polypeptide(L)\n#\n",
        # Several entities: written as a loop.
        "data_P\n#\n_entry.id   x\n#\nloop_\n"
        "_entity_poly.entity_id\n_entity_poly.pdbx_strand_id\n_entity_poly.type\n"
        "1 A polypeptide(L)\n2 B polypeptide(L)\n#\n",
    ],
    ids=["key-value", "loop"],
)
def test_entity_poly_is_replaced_not_duplicated(prediction):
    merged = _replace_entity_poly_with_template(prediction, TEMPLATE_ENTITY_POLY)

    assert merged.count("_entity_poly.entity_id") == 1
    block = gemmi.cif.read_string(merged)[0]  # rejects a duplicated category
    assert block.find_value("_entry.id") == "x"
    assert list(block.find_loop("_entity_poly.pdbx_seq_one_letter_code")) == ["GA"]
