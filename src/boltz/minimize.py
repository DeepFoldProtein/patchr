"""Restrained energy minimization of an inpainted structure.

Inpainting can leave a rebuilt side chain overlapping its neighbours, or a
bond at a junction stretched. This module relaxes those atoms with OpenMM
while everything that is still at its deposited position stays exactly there.

Which atoms move
    An atom is *fixed* when it is present in the template and the prediction
    still has it at the template position (after superposition, within
    ``FIXED_TOLERANCE``). Fixed atoms get mass zero and their coordinates are
    never written. Everything else in a standard polymer residue is *free*:
    the rebuilt atoms, and the junction residues that boundary refinement has
    already moved.

    Ligands, ions, modified residues (SEP, M3L, ...) and anything else the
    force field has no parameters for are kept where they are. They take part
    as frozen repulsive particles so that free atoms are not pushed into them.

Checks
    The result replaces the prediction only if all of these hold; otherwise the
    prediction is left untouched and the reason is reported:

    * the template matches the prediction (atom names and numbering agree);
    * no residue changed chirality and no peptide bond turned cis;
    * there are no more close contacts and no more broken junction bonds than
      before;
    * no atom moved further than ``MAX_DISPLACEMENT``;
    * only the coordinates of free atoms differ between input and output.
"""

from __future__ import annotations

import json
import logging
import shutil
import time
from dataclasses import asdict, dataclass, field
from io import StringIO
from pathlib import Path
from typing import Optional

import gemmi
import numpy as np

logger = logging.getLogger(__name__)

FIXED_TOLERANCE = 0.05  # Angstrom; a template atom further than this has been moved
MIN_TEMPLATE_MATCH = 0.9  # fraction of template atoms that must be found in the prediction
MAX_DISPLACEMENT = 12.0  # Angstrom
CLASH_DISTANCE = 2.0  # Angstrom, heavy atoms of non-adjacent residues
_METALS = {"MN", "ZN", "MG", "CA", "NA", "CL", "K", "FE", "CU", "NI", "CO", "CD"}
_WATERS = {"HOH", "WAT", "DOD"}
_LJ_SIGMA_NM = {"C": 0.34, "N": 0.325, "O": 0.30, "S": 0.355, "P": 0.374}
_PI = 3.141592653589793


@dataclass
class Quality:
    """Geometry indicators of one structure."""

    clashes: int = 0  # heavy-atom pairs closer than CLASH_DISTANCE
    severe_clashes: int = 0  # ... closer than 1.5 A
    junction_bonds_off: int = 0  # C-N outside 1.25-1.42 A, O3'-P outside 1.50-1.70 A
    junction_bonds_broken: int = 0  # C-N outside 1.15-1.55 A, O3'-P outside 1.40-1.85 A
    d_residues: list = field(default_factory=list)
    cis_peptides: list = field(default_factory=list)


@dataclass
class MinimizeReport:
    """What happened to one predicted model."""

    model: str
    status: str  # minimized | unchanged | skipped | rejected | failed
    reason: str = ""
    seconds: float = 0.0
    atoms: int = 0
    fixed_atoms: int = 0
    free_atoms: int = 0
    frozen_other_atoms: int = 0  # ligands, ions, modified residues
    mean_displacement: float = 0.0
    max_displacement: float = 0.0
    before: Optional[Quality] = None
    after: Optional[Quality] = None

    def line(self) -> str:
        """One-line summary for the console."""
        text = f"{self.model}: {self.status}"
        if self.reason:
            text += f" ({self.reason})"
        if self.before is not None and self.after is not None:
            text += (
                f" | close contacts {self.before.clashes} -> {self.after.clashes}"
                f" | junction bonds off {self.before.junction_bonds_off} -> "
                f"{self.after.junction_bonds_off}"
            )
        if self.status == "minimized":
            text += (
                f" | {self.free_atoms} atoms moved (mean {self.mean_displacement:.2f} A, "
                f"max {self.max_displacement:.2f} A), {self.fixed_atoms} fixed"
                f" | {self.seconds:.0f} s"
            )
        remaining = self.remaining_problems()
        if remaining:
            text += f" | WARNING: {remaining}"
        return text

    def remaining_problems(self) -> str:
        """What is still wrong with the model that was written, if anything."""
        final = self.after if self.status == "minimized" else self.before
        if final is None:
            return ""
        problems = []
        if final.junction_bonds_broken:
            problems.append(f"{final.junction_bonds_broken} junction bond(s) still broken")
        if final.severe_clashes:
            problems.append(f"{final.severe_clashes} atom pair(s) closer than 1.5 A")
        if final.d_residues:
            problems.append(f"D residue(s): {', '.join(final.d_residues[:4])}")
        if final.cis_peptides:
            problems.append(f"cis peptide(s): {', '.join(final.cis_peptides[:4])}")
        return "; ".join(problems)


# ── structure helpers ────────────────────────────────────────────────────────


def _read_block(path: Path) -> gemmi.cif.Block:
    return gemmi.cif.read(str(path))[0]


def _structure(block: gemmi.cif.Block) -> gemmi.Structure:
    st = gemmi.make_structure_from_block(block)
    st.setup_entities()
    return st


def _dihedral(p0, p1, p2, p3) -> float:
    b0, b1, b2 = p0 - p1, p2 - p1, p3 - p2
    b1 = b1 / np.linalg.norm(b1)
    v, w = b0 - np.dot(b0, b1) * b1, b2 - np.dot(b2, b1) * b1
    return float(np.arctan2(np.dot(np.cross(b1, v), w), np.dot(v, w)))


def _pos(residue: gemmi.Residue, name: str):
    atom = residue.find_atom(name, "*")
    return None if atom is None else np.array(atom.pos.tolist())


def assess(st: gemmi.Structure) -> Quality:
    """Count close contacts, junction-bond outliers and stereochemistry errors."""
    from scipy.spatial import cKDTree

    q = Quality()
    rows = [
        (chain.name, res.seqid.num, res.name, atom.name, np.array(atom.pos.tolist()))
        for chain in st[0] for res in chain for atom in res
        if atom.element.name not in ("H", "D")
    ]
    if len(rows) > 1:
        xyz = np.array([r[4] for r in rows])
        for i, j in cKDTree(xyz).query_pairs(CLASH_DISTANCE):
            a, b = rows[i], rows[j]
            if a[0] == b[0] and abs(a[1] - b[1]) <= 1:
                continue
            if a[2] in _METALS or b[2] in _METALS or {a[3], b[3]} == {"SG"}:
                continue
            q.clashes += 1
            q.severe_clashes += int(np.linalg.norm(xyz[i] - xyz[j]) < 1.5)

    for chain in st[0]:
        residues = list(chain)
        for i, res in enumerate(residues):
            n, ca, c, cb = (_pos(res, x) for x in ("N", "CA", "C", "CB"))
            if all(x is not None for x in (n, ca, c, cb)):
                if np.dot(np.cross(n - ca, c - ca), cb - ca) < 0:
                    q.d_residues.append(f"{chain.name}:{res.seqid.num}:{res.name}")
            if i + 1 == len(residues) or residues[i + 1].seqid.num != res.seqid.num + 1:
                continue
            nxt = residues[i + 1]
            n2, ca2 = _pos(nxt, "N"), _pos(nxt, "CA")
            if c is not None and n2 is not None and ca is not None:
                d = float(np.linalg.norm(c - n2))
                q.junction_bonds_off += int(not 1.25 < d < 1.42)
                q.junction_bonds_broken += int(not 1.15 < d < 1.55)
                if ca2 is not None and nxt.name != "PRO":
                    if abs(_dihedral(ca, c, n2, ca2)) < 0.52:  # 30 degrees
                        q.cis_peptides.append(f"{chain.name}:{res.seqid.num}")
            o3, p = _pos(res, "O3'"), _pos(nxt, "P")
            if o3 is not None and p is not None:
                d = float(np.linalg.norm(o3 - p))
                q.junction_bonds_off += int(not 1.50 < d < 1.70)
                q.junction_bonds_broken += int(not 1.40 < d < 1.85)
    return q


def shorten_chain_names(st: gemmi.Structure) -> dict:
    """Give multi-character chain names a single-character ID (PDB format), in place."""
    from boltz.sim_ready import shorten_chain_names as _shorten

    return _shorten(st)


def classify_atoms(pred: gemmi.Structure, template: gemmi.Structure):
    """Split the prediction's heavy atoms into fixed and not-fixed.

    Returns ``(fixed_keys, n_template_atoms, n_matched, median_deviation)``. A
    key is ``(chain, residue number, atom name)``. An atom is fixed when the
    template has it and, after superposing the template on the prediction, the
    two are within ``FIXED_TOLERANCE``.
    """
    def heavy(st):
        return {
            (chain.name, res.seqid.num, atom.name): np.array(atom.pos.tolist())
            for chain in st[0] for res in chain for atom in res
            if atom.element.name not in ("H", "D") and res.name not in _WATERS
        }

    t_atoms, p_atoms = heavy(template), heavy(pred)
    keys = [k for k in t_atoms if k in p_atoms]
    if len(keys) < 3:
        return set(), len(t_atoms), len(keys), float("inf")
    a = np.array([t_atoms[k] for k in keys])
    b = np.array([p_atoms[k] for k in keys])

    def fit(mask):
        ac, bc = a[mask].mean(0), b[mask].mean(0)
        u_, _, vt = np.linalg.svd((a[mask] - ac).T @ (b[mask] - bc))
        d = np.sign(np.linalg.det(u_ @ vt))
        rot = u_ @ np.diag([1.0, 1.0, d]) @ vt
        return np.linalg.norm((a - ac) @ rot + bc - b, axis=1)

    dev = fit(np.ones(len(keys), dtype=bool))
    for _ in range(5):  # refit on the atoms that did not move
        core = dev < max(0.5, float(np.median(dev)) * 3)
        if core.sum() < 3:
            break
        dev = fit(core)
    fixed = {k for k, d in zip(keys, dev) if d <= FIXED_TOLERANCE}
    return fixed, len(t_atoms), len(keys), float(np.median(dev))


# ── OpenMM ───────────────────────────────────────────────────────────────────


def _relax(pred: gemmi.Structure, fixed: set):
    """Minimize the free atoms. Returns ``({key: new xyz in Angstrom}, n_other_frozen)``."""
    import openmm as mm
    import openmm.app as app
    import openmm.unit as unit
    from pdbfixer import PDBFixer

    from boltz.sim_ready import _fix_nucleic_for_forcefield, _has_nucleic_acids

    work = pred.clone()
    for model in work:
        for chain in model:
            for i in reversed([i for i, r in enumerate(chain) if r.name in _WATERS]):
                del chain[i]
    to_old = {new: old for old, new in shorten_chain_names(work).items()}

    def old(chain_id: str) -> str:
        return to_old.get(chain_id, chain_id)

    original = {
        (old(chain.name), res.seqid.num, atom.name): (np.array(atom.pos.tolist()), atom.element.name)
        for chain in work[0] for res in chain for atom in res
        if atom.element.name not in ("H", "D")
    }

    fixer = PDBFixer(pdbfile=StringIO(work.make_pdb_string()))
    fixer.findMissingResidues()
    fixer.missingResidues = {}
    fixer.findNonstandardResidues()
    modified = {(old(res.chain.id), int(res.id)) for res, _ in fixer.nonstandardResidues}
    fixer.replaceNonstandardResidues()
    fixer.removeHeterogens(keepWater=False)
    if _has_nucleic_acids(fixer.topology):
        _fix_nucleic_for_forcefield(fixer)
    fixer.findMissingAtoms()
    fixer.addMissingAtoms()
    fixer.addMissingHydrogens(7.0)
    topology = fixer.topology
    positions = np.array(fixer.positions.value_in_unit(unit.nanometer))

    forcefield = app.ForceField("amber14-all.xml", "implicit/gbn2.xml")
    system = forcefield.createSystem(
        topology,
        nonbondedMethod=app.CutoffNonPeriodic,
        nonbondedCutoff=1.2 * unit.nanometer,
        constraints=None,
    )

    atoms = list(topology.atoms())
    index_of: dict = {}
    free_index: dict = {}
    by_residue: dict = {}
    for atom in atoms:
        res_key = (old(atom.residue.chain.id), int(atom.residue.id))
        by_residue.setdefault((atom.residue.chain.id, int(atom.residue.id)), {})[atom.name] = atom.index
        is_hydrogen = atom.element is not None and atom.element.symbol == "H"
        key = (res_key[0], res_key[1], atom.name)
        if is_hydrogen:
            if res_key in modified:
                system.setParticleMass(atom.index, 0.0)
            continue
        index_of[key] = atom.index
        # Movable: a heavy atom of the prediction that is not fixed and not part
        # of a modified residue. Atoms PDBFixer added (absent from the
        # prediction) may move too, but are never written back.
        if key in fixed or res_key in modified:
            system.setParticleMass(atom.index, 0.0)
        elif key in original:
            free_index[key] = atom.index

    if not free_index:
        return {}, 0

    # Atoms the force field does not describe: frozen, repulsive only.
    obstacles = [(k, v) for k, v in original.items() if k not in index_of]
    nonbonded = next(f for f in system.getForces() if isinstance(f, mm.NonbondedForce))
    if obstacles:
        carbon = next(a.index for a in atoms if a.element is not None and a.element.symbol == "C")
        for _, (_, element) in obstacles:
            system.addParticle(0.0)
            nonbonded.addParticle(0.0, _LJ_SIGMA_NM.get(element, 0.34), 0.4)
        for force in system.getForces():
            if isinstance(force, (mm.CustomGBForce, mm.CustomNonbondedForce)):
                params = list(force.getParticleParameters(carbon))
                if isinstance(force, mm.CustomGBForce):
                    params[0] = 0.0  # no charge
                for _ in obstacles:
                    force.addParticle(params)
        positions = np.vstack([positions, np.array([xyz for _, (xyz, _) in obstacles]) / 10.0])

    # Keep C-alpha chirality and peptide planarity of every residue that can move.
    def movable(chain_id: str, number: int) -> bool:
        names = by_residue.get((chain_id, number), {})
        return any((old(chain_id), number, n) in free_index for n in names)

    def xyz(i: int):
        return positions[i] * 10.0

    restraint = mm.CustomTorsionForce(
        f"0.5*k_stereo*dt^2; dt=min(d,2*{_PI}-d); d=abs(theta-theta0)"
    )
    restraint.addGlobalParameter("k_stereo", 2000.0)
    restraint.addPerTorsionParameter("theta0")
    reference = [
        _dihedral(xyz(d["CA"]), xyz(d["N"]), xyz(d["C"]), xyz(d["CB"]))
        for (chain_id, number), d in by_residue.items()
        if all(n in d for n in ("CA", "N", "C", "CB")) and not movable(chain_id, number)
    ]
    theta_l = float(np.median(reference)) if reference else 0.6
    for (chain_id, number), d in by_residue.items():
        if movable(chain_id, number) and all(n in d for n in ("CA", "N", "C", "CB")):
            restraint.addTorsion(d["CA"], d["N"], d["C"], d["CB"], [theta_l])
        nxt = by_residue.get((chain_id, number + 1))
        if nxt is None or not (movable(chain_id, number) or movable(chain_id, number + 1)):
            continue
        if all(n in d for n in ("CA", "C")) and all(n in nxt for n in ("N", "CA")):
            omega = _dihedral(xyz(d["CA"]), xyz(d["C"]), xyz(nxt["N"]), xyz(nxt["CA"]))
            cis_proline = atoms[nxt["CA"]].residue.name == "PRO" and abs(omega) < 0.52
            restraint.addTorsion(d["CA"], d["C"], nxt["N"], nxt["CA"], [0.0 if cis_proline else _PI])
    system.addForce(restraint)

    platform = mm.Platform.getPlatformByName("CPU")

    # Stage 1: bonded terms, the restraints and a soft overlap penalty only, so
    # overlapping atoms separate gently instead of being thrown through each
    # other (which is what flips chirality).
    soft_system = mm.XmlSerializer.deserialize(mm.XmlSerializer.serialize(system))
    for i in reversed(range(soft_system.getNumForces())):
        if isinstance(
            soft_system.getForce(i),
            (mm.NonbondedForce, mm.CustomGBForce, mm.CustomNonbondedForce, mm.GBSAOBCForce),
        ):
            soft_system.removeForce(i)
    soft = mm.CustomNonbondedForce("k_soft*step(s-r)*(s-r)^2; s=rad1+rad2")
    soft.addGlobalParameter("k_soft", 20000.0)
    soft.addPerParticleParameter("rad")
    soft.setNonbondedMethod(mm.CustomNonbondedForce.CutoffNonPeriodic)
    soft.setCutoffDistance(0.4)
    for i in range(system.getNumParticles()):
        hydrogen = i < len(atoms) and atoms[i].element is not None and atoms[i].element.symbol == "H"
        soft.addParticle([0.09 if hydrogen else 0.15])
    for i in range(nonbonded.getNumExceptions()):
        p1, p2, *_ = nonbonded.getExceptionParameters(i)
        soft.addExclusion(p1, p2)
    soft_system.addForce(soft)
    context = mm.Context(soft_system, mm.VerletIntegrator(0.001), platform)
    context.setPositions(positions * unit.nanometer)
    mm.LocalEnergyMinimizer.minimize(context, 10.0, 2000)
    positions = np.array(context.getState(getPositions=True).getPositions().value_in_unit(unit.nanometer))
    del context

    # Stage 2: the full force field.
    context = mm.Context(system, mm.VerletIntegrator(0.001), platform)
    context.setPositions(positions * unit.nanometer)
    mm.LocalEnergyMinimizer.minimize(context, 10.0, 3000)
    state = context.getState(getEnergy=True, getPositions=True)
    energy = state.getPotentialEnergy().value_in_unit(unit.kilojoule_per_mole)
    if not np.isfinite(energy):
        msg = "minimization ended with a non-finite energy"
        raise RuntimeError(msg)
    final = np.array(state.getPositions().value_in_unit(unit.angstrom))
    return {key: final[i] for key, i in free_index.items()}, len(obstacles)


# ── public entry points ──────────────────────────────────────────────────────


def minimize_prediction(
    pred_cif: Path,
    template_cif: Path,
    keep_raw: bool = True,
) -> MinimizeReport:
    """Minimize one predicted model in place. Never raises; see ``status``."""
    pred_cif, template_cif = Path(pred_cif), Path(template_cif)
    report = MinimizeReport(model=pred_cif.name, status="failed")
    start = time.time()
    try:
        report = _minimize(pred_cif, template_cif, keep_raw, report)
    except Exception as e:  # noqa: BLE001 - any failure leaves the prediction as it was
        report.status, report.reason = "failed", f"{type(e).__name__}: {str(e)[:200]}"
    report.seconds = round(time.time() - start, 1)
    summary = pred_cif.with_name(f"minimization_{pred_cif.stem}.json")
    summary.write_text(json.dumps(asdict(report), indent=2))
    return report


def _minimize(pred_cif: Path, template_cif: Path, keep_raw: bool, report: MinimizeReport) -> MinimizeReport:
    doc = gemmi.cif.read(str(pred_cif))
    block = doc[0]
    pred = _structure(block)
    template = _structure(_read_block(template_cif))
    report.before = assess(pred)

    fixed, n_template, n_matched, median_dev = classify_atoms(pred, template)
    if n_template == 0 or n_matched < MIN_TEMPLATE_MATCH * n_template:
        report.status = "skipped"
        report.reason = (
            f"template does not match the prediction ({n_matched} of {n_template} "
            "template atoms found)"
        )
        return report
    if median_dev > FIXED_TOLERANCE:
        report.status = "skipped"
        report.reason = (
            "template atoms are not at their template positions "
            f"(median deviation {median_dev:.2f} A)"
        )
        return report

    heavy = [
        (chain.name, res.seqid.num, atom.name)
        for chain in pred[0] for res in chain for atom in res
        if atom.element.name not in ("H", "D")
    ]
    report.atoms = len(heavy)
    report.fixed_atoms = sum(1 for k in heavy if k in fixed)

    new_xyz, n_obstacles = _relax(pred, fixed)
    report.frozen_other_atoms = len(heavy) - report.fixed_atoms - len(new_xyz)
    if not new_xyz:
        report.status, report.reason = "unchanged", "no atom to relax"
        report.after = report.before
        return report
    if any(k in fixed for k in new_xyz):  # cannot happen; checked because it must not
        report.status, report.reason = "rejected", "a fixed atom was about to be moved"
        return report

    # Write the new coordinates into the mmCIF table, touching nothing else.
    table = block.find("_atom_site.", ["id", "Cartn_x", "Cartn_y", "Cartn_z"])
    row_of = {row[0]: i for i, row in enumerate(table)}
    if len(row_of) != len(table):
        report.status, report.reason = "skipped", "atom ids in the prediction are not unique"
        return report
    untouched_before = {
        row[0]: (row[1], row[2], row[3]) for row in table
    }
    displacement = []
    moved_ids = set()
    for chain in pred[0]:
        for res in chain:
            for atom in res:
                key = (chain.name, res.seqid.num, atom.name)
                if key not in new_xyz:
                    continue
                i = row_of.get(str(atom.serial))
                if i is None:
                    report.status, report.reason = "skipped", "could not locate an atom in the mmCIF table"
                    return report
                xyz = new_xyz[key]
                displacement.append(float(np.linalg.norm(xyz - np.array(atom.pos.tolist()))))
                atom.pos = gemmi.Position(*xyz)
                row = table[i]
                row[1], row[2], row[3] = (f"{v:.3f}" for v in xyz)
                moved_ids.add(row[0])

    report.free_atoms = len(moved_ids)
    report.mean_displacement = round(float(np.mean(displacement)), 3)
    report.max_displacement = round(float(np.max(displacement)), 3)
    report.after = assess(pred)

    # ── checks ───────────────────────────────────────────────────────────────
    problems = []
    for row in table:  # only free atoms may differ
        if row[0] not in moved_ids and untouched_before[row[0]] != (row[1], row[2], row[3]):
            problems.append("a fixed atom changed")
            break
    new_d = sorted(set(report.after.d_residues) - set(report.before.d_residues))
    new_cis = sorted(set(report.after.cis_peptides) - set(report.before.cis_peptides))
    if new_d:
        problems.append(f"chirality changed at {', '.join(new_d[:4])}")
    if new_cis:
        problems.append(f"cis peptide appeared at {', '.join(new_cis[:4])}")
    if report.after.clashes > report.before.clashes:
        problems.append("more close contacts than before")
    if report.after.junction_bonds_broken > report.before.junction_bonds_broken:
        problems.append("more broken junction bonds than before")
    if report.max_displacement > MAX_DISPLACEMENT:
        problems.append(f"an atom moved {report.max_displacement:.1f} A")
    if problems:
        report.status, report.reason = "rejected", "; ".join(problems)
        return report

    if keep_raw:
        raw = pred_cif.with_name(pred_cif.name.replace("_model_", "_raw_"))
        shutil.copyfile(pred_cif, raw)
    doc.write_file(str(pred_cif))
    report.status = "minimized"
    return report


def minimize_outputs(inputs: list, out_dir: Path, echo=print) -> list:
    """Minimize every model predicted for the given YAML inputs.

    ``inputs`` are the YAML files that were given to the backend; each names its
    template, and its models are looked up under ``out_dir``.
    """
    import yaml

    from boltz.data.parse.schema import _resolve_template_path

    reports = []
    out_dir = Path(out_dir).expanduser()
    for yaml_path in inputs:
        yaml_path = Path(yaml_path)
        if yaml_path.suffix.lower() not in (".yaml", ".yml"):
            continue
        try:
            templates = (yaml.safe_load(yaml_path.read_text()) or {}).get("templates") or []
            template = templates[0].get("cif") if templates else None
        except Exception:  # noqa: BLE001
            template = None
        models = sorted(
            f for f in out_dir.glob(f"**/{yaml_path.stem}_model_*.cif")
        )
        for model in models:
            if template is None:
                report = MinimizeReport(model=model.name, status="skipped", reason="no CIF template")
            else:
                report = minimize_prediction(
                    model, Path(_resolve_template_path(template, str(yaml_path)))
                )
            reports.append(report)
            echo(f"[minimize] {report.line()}")
    return reports
