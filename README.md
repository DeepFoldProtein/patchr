<div align="center">
  <div>&nbsp;</div>

<img src="docs/logo.png" width="120"/>

# PATCHR

**Structure inpainting and simulation-ready setup for proteins, DNA, RNA, and complexes**

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Python 3.11 | 3.12](https://img.shields.io/badge/python-3.11%20%7C%203.12-blue.svg)](https://www.python.org/)

[Website](https://patchr.deepfold.org/) | [Atlas](https://patchr.deepfold.org/atlas) | [Paper](#cite) | [PATCHR-Studio](#patchr-studio)

**Download PATCHR-Studio:**&nbsp;&nbsp;
[Windows](https://github.com/DeepFoldProtein/patchr/releases/latest/download/patchr-studio-setup.exe) ·
[macOS (Apple Silicon)](https://github.com/DeepFoldProtein/patchr/releases/latest/download/patchr-studio.dmg) ·
[Linux](https://github.com/DeepFoldProtein/patchr/releases/latest/download/patchr-studio.AppImage)

</div>

---

<div align="center">
<table>
  <tr><td align="center"><img src="docs/e2e_demo.gif" width="480"/></td></tr>
  <tr align="center"><td><b>PATCHR-Studio</b> : the end-to-end desktop workflow (load a structure, mark gaps, inpaint, export)</td></tr>
</table>
</div>

<div align="center">
<table>
  <tr>
    <td align="center"><img src="docs/inpainting_1kx3_drift.gif" width="300"/></td>
    <td align="center"><img src="docs/inpainting_6gis_drift.gif" width="300"/></td>
    <td align="center"><img src="docs/inpainting_8gzr_drift.gif" width="300"/></td>
  </tr>
  <tr align="center">
    <td><b>1KX3</b> : nucleosome histone-tail inpainting</td>
    <td><b>6GIS</b> : PCNA + 50 bp DNA extension</td>
    <td><b>8GZR</b> : NS3 polymerase + RNA reconstruction</td>
  </tr>
</table>

<sub>Template-constrained diffusion in progress: the template is rigidly realigned to the evolving coordinate frame at every denoising step, so it tracks the generation instead of drifting away from it.</sub>

</div>

Only 18% of PDB40 entries are fully resolved. The rest have **missing regions**: flexible loops, disordered termini, unresolved side chains. PATCHR rebuilds them with **template-constrained diffusion**, and the coordinates that were resolved experimentally stay **fixed at their deposited positions**; only the few residues flanking each rebuilt segment are refined, so that the junction closes with proper geometry.

- **Backend-agnostic**: works with [Boltz-2](https://github.com/jwohlwend/boltz) (recommended, and the default) and [Protenix](https://github.com/bytedance/protenix)
- Handles **proteins, DNA, RNA**, and multi-chain complexes
- 99.4% of reconstructions have no connectivity issues ([below](#performance)); rebuilt segments run from short loops to 600+ residue extensions

<div align="center">

## [PATCHR-Atlas](https://patchr.deepfold.org/atlas): large-scale inpainting of the PDB

PATCHR has completed **65,537 multimeric assemblies**, covering every PDB complex that has an internal missing region and fits within a 4,000-token budget. An internal gap is one flanked on both sides by resolved residues, rather than trailing off a disordered terminus, so inpainting is genuinely required. The assemblies span protein-protein, protein-nucleic acid, and ligand-bound complexes.

<a href="https://patchr.deepfold.org/atlas"><img src="docs/patchr-atlas-1a04.png" width="800" alt="PATCHR-Atlas: search a PDB ID, inspect the reconstruction, and download the completed model"/></a>

<sub>Look up any PDB ID, inspect the reconstruction coloured by region type, and download the completed model. The full dataset is also available as a single archive.</sub>

### [Explore the Atlas &rarr;](https://patchr.deepfold.org/atlas)

</div>

---

**Benchmark.** 940 PDB40 structures with artificially introduced gaps mirroring real PDB missing-region statistics. RMSD over missing residues is reported as mean ± standard error of the mean (SE) across evaluated chains for C&#945; and all atoms.

| Method / Configuration | C&#945; RMSD (&#8491;) | All-atom RMSD (&#8491;) |
|---|:---:|:---:|
| *All-atom models* | | |
| **PATCHR** | **1.781 ± 0.091** | **2.542 ± 0.094** |
| Boltz-2 baseline (no modification) | 11.187 ± 0.320 | 11.932 ± 0.314 |
| &nbsp;&nbsp;+ template conditioning | 4.647 ± 0.245 | 5.510 ± 0.246 |
| &nbsp;&nbsp;+ template conditioning + steering (threshold = 5.0 &#8491;) | 3.675 ± 0.207 | 4.342 ± 0.210 |
| &nbsp;&nbsp;+ template conditioning + steering (threshold = 2.0 &#8491;) | 3.397 ± 0.201 | 4.081 ± 0.206 |
| &nbsp;&nbsp;+ template conditioning + steering (threshold = 0.5 &#8491;) | 3.219 ± 0.189 | 3.889 ± 0.194 |
| RFdiffusion2 <sup>&sect;</sup> | 9.188 ± 0.215 | 10.199 ± 0.206 |
| *Backbone-only models* | | |
| RFdiffusion | 2.043 ± 0.088 | &mdash; |

<sup>&sect;</sup> Flow-matching model; produces severely distorted structures, value reported for reference.

Each Boltz-2 ablation row adds one modification to the row above it. PATCHR keeps template conditioning but replaces steering with TCD and LRD.

## System Requirements

The PATCHR CLI requires Python 3.11 or 3.12. The default Boltz-2 workflow runs prediction on an NVIDIA GPU and final OpenMM minimization on the CPU. A single 24 GB RTX 4090 ran the 1TON demo. GPU memory use grows with input size. [Python dependencies](pyproject.toml)

On first use, Boltz-2 downloads two checkpoints and the Chemical Component Dictionary (CCD) archive, totaling **6.20 GB**. The cache occupies **8.03 GB** with the CCD files unpacked. The default location is `~/.boltz/`. Set `BOLTZ_CACHE` to use another directory. The demo uses `boltz2_conf.ckpt` for structure prediction. [Tested Boltz-2 weights and CCD archive](https://huggingface.co/boltz-community/boltz-2/tree/6fdef46d763fee7fbb83ca5501ccceff43b85607)

### Tested Environment

| Component | 1TON CLI demo |
|---|---|
| PATCHR | 1.0.0, commit [`ef838cfe1798`](https://github.com/DeepFoldProtein/patchr/commit/ef838cfe17988416ae57ccdc031b2ccd400e1fbc) |
| Operating system | Rocky Linux 9.6 (x86_64) |
| GPU | NVIDIA GeForce RTX 4090, 24 GB, driver 595.45.04 |
| Python | 3.11.15 |
| PyTorch | 2.10.0+cu128 |
| CUDA runtime | 12.8 |
| cuDNN | 9.10.2 |
| OpenMM | 8.6.1 |
| Gemmi | 0.7.5 |

PATCHR-Studio is available for Windows, macOS (Apple Silicon), and Linux and can connect to a remote inference server. The installation options below include macOS CLI instructions and Docker and Apptainer launchers for the server.

## Installation

```bash
git clone https://github.com/DeepFoldProtein/patchr.git
cd patchr && pip install -e .
```

<details>
<summary><b>Tested Linux install (CUDA 12.8)</b></summary>

From the cloned repository, with Python 3.11 and `uv` installed:

```bash
uv venv --python 3.11 --seed .venv
source .venv/bin/activate
python -m pip install torch==2.10.0 --index-url https://download.pytorch.org/whl/cu128
python -m pip install 'torch==2.10.0+cu128' -e .
python -m pip check
```

A clean install took **3 min 40 s** on the Ada cluster (AMD EPYC 7543, 1 Gbit/s network interface). Creating the environment took 1 s, installing CUDA-enabled PyTorch took 157 s, and installing PATCHR and its remaining dependencies took 62 s. The measurement started with the source and Python already installed and used no uv or pip download cache.

</details>

<details>
<summary><b>Mac</b></summary>

```bash
conda create --name patchr python=3.12 llvmlite==0.44.0 numba==0.61.0 numpy==1.26.3
conda activate patchr
git clone https://github.com/DeepFoldProtein/patchr.git
cd patchr && pip install -e .
export KMP_DUPLICATE_LIB_OK=TRUE
```

</details>

<details>
<summary><b>Docker</b></summary>

```bash
./scripts/docker-run.sh                # Run with all GPUs
PATCHR_GPU=0 ./scripts/docker-run.sh   # Select GPU
```

Model weights are cached at `~/.boltz` on the host (override with `BOLTZ_CACHE`).

For Slurm clusters with Apptainer:

```bash
sbatch scripts/slurm-run.sh
```

</details>

## Quick Start

Run the bundled 1TON demo from the repository root. The input YAML reads `1TON.cif` and `1ton_inpainting_metadata.json` from the same directory. [Example input](examples/inpainting/1ton.yaml)

```bash
patchr predict examples/inpainting/1ton.yaml --out_dir results
```

### Demo Run Time

| 1TON on one RTX 4090 | Elapsed time |
|---|---:|
| First run, empty model cache | **3 min 47 s** |
| Repeat run, cached model files | **50 s** |

Both times cover the full command through OpenMM minimization and file output. On the first run, downloads took 125 s (37 s for the CCD archive, 46 s for the structure checkpoint, 42 s for the affinity checkpoint). Unpacking the CCD took another 22 s. Each condition was measured once on the same Ada compute node with a 10 Gbit/s network interface.

### Expected Output

Open `results/patchr_results_1ton/predictions/1ton/1ton_model_0.cif` to inspect the reconstructed structure. The same directory contains:

| File | Contents |
|---|---|
| `1ton_model_0.pdb` | The refined structure in PDB format |
| `1ton_raw_0.cif` | Structure before OpenMM minimization |
| `confidence_1ton_model_0.json` | Model confidence, including pTM, ipTM, and complex pLDDT |
| `minimization_1ton_model_0.json` | Refinement status, clashes, and junction bond checks before and after minimization |

In the tested run, the final CIF contained coordinates for the missing residues 80–86 of chain A (mmCIF `label_seq_id`). The minimization report recorded `status` as `minimized`, with zero `junction_bonds_off` and zero `junction_bonds_broken` after refinement.

To generate a template from a PDB entry yourself:

```bash
patchr template 1TON all
```

<details>
<summary><b>Template options</b></summary>

```bash
patchr template 1CK4 all                    # All polymer chains
patchr template 4ZLO A,B --uniprot          # With UniProt sequence
patchr template --input structure.cif A,B    # From local CIF
patchr template 7EOQ all-copies             # Including duplicate copies
patchr template 1BNA all -o my_templates/   # Custom output directory
patchr template 7EOQ A --include-solvent     # Include solvent atoms
patchr template 1CK4 all --assembly best     # Biological assembly
patchr template 1CK4 all --relative-paths    # Use relative paths in YAML (default: absolute)
```

</details>

<details>
<summary><b>Prediction options</b></summary>

```bash
# Single file
patchr predict examples/inpainting/4zlo.yaml --out_dir results --seed 42
patchr predict examples/inpainting/1ck4.yaml --out_dir results --diffusion_samples 5
patchr predict examples/inpainting/1bna.yaml --out_dir results --backend protenix
patchr predict my_input.yaml --out_dir results --use_msa_server   # fetch MSAs for protein chains not marked "msa: empty"

# The shipped examples set "msa: empty" (single-sequence mode), so --use_msa_server
# has no effect on them; remove that line from a chain to have its MSA fetched.

# Bulk prediction: pass a directory of YAML files
patchr predict my_templates/ --out_dir results
patchr predict my_templates/ --out_dir results --backend protenix --seeds 42,101
```

GPU memory grows with the size of the complex. On a 48 GB GPU the examples up to `8gzr.yaml` (about 1,600 residues and nucleotides) run with Boltz-2; `7eoq.yaml` (about 3,400) and `8wlo.yaml` (about 4,300) run out of memory there and need a larger card.

</details>

## Simulation-Ready Output

Go directly from structure completion to MD simulation input:

```bash
patchr predict input.yaml --out_dir results --sim-ready gromacs
patchr predict input.yaml --out_dir results --sim-ready amber --ff amber14sb
```

<details>
<summary><b>Standalone command</b></summary>

```bash
patchr sim-ready prediction.cif --engine gromacs --ff charmm36m
patchr sim-ready prediction.cif --engine openmm --padding 1.2 --ion-conc 0.15
```

</details>

## How It Works

PATCHR operates entirely at inference time on a pretrained diffusion model and requires no retraining. Two components are added around the backbone's denoising module:

| | Component | What it does |
|---|---|---|
| 1 | **Template-Constrained Diffusion (TCD)** | Injects the fixed template atoms through a binary mask at every denoising step, while the missing segments are denoised. Weighted Kabsch realigns the template to the evolving coordinate frame, so it tracks the generation |
| 2 | **Local Refinement Diffusion (LRD)** | Re-denoises a narrow boundary window at each template-generated junction, restoring covalent connectivity and stereochemistry without disturbing the global fold |

After the diffusion steps, `patchr predict` relaxes the rebuilt atoms with a short restrained energy minimization (OpenMM), which removes overlapping side chains and closes stretched junction bonds. An atom that is still at its deposited position is never moved by it; `--no-minimize` skips the step. The benchmark figures on this page were obtained without it.

TCD is not the template *conditioning* that AlphaFold3-architecture models already offer. There the template enters the network as an embedding, and nothing guarantees the deposited coordinates survive into the output. PATCHR applies the template directly at the denoising step instead, which holds the experimental coordinates fixed throughout generation.

## PATCHR-Studio

A desktop application that runs the whole workflow through a graphical interface, with no command line. Download it from the links above or the [releases page](https://github.com/DeepFoldProtein/patchr/releases).

The sequence editor also makes residue-level edits, which are rebuilt in the same inpainting run:

- **Erase and regenerate**: remove resolved residues and re-inpaint them
- **Mutation**: substitute a residue identity; the side chain is rebuilt by inpainting
- **Post-translational modifications**: install modified residues (SEP, TPO, PTR, MLY, M3L)

Edits are staged, so each one is listed and can be reverted before a run starts. Outputs are versioned, which lets runs be compared rather than overwritten. Studio also reports GPU queue position and exports simulation-ready inputs.

See [**docs/STUDIO.md**](docs/STUDIO.md) for the complete feature and parameter reference (Studio, CLI, and REST API).

## Server

```bash
patchr serve --model boltz2 --device-id 0
patchr serve --model protenix --port 8080
patchr serve --model all
```

## Performance

PATCHR also produces geometry that passes the connectivity checks MD setup depends on:

| Metric | Value |
|---|---|
| Backbone RMSD (missing residues) | 1.78 &#8491; |
| lDDT (missing atoms) | 98.6 |
| Connectivity pass rate | 99.4% |

<details>
<summary><b>Impact of Local Refinement Diffusion (LRD)</b></summary>

| Metric | With LRD | Without LRD |
|---|:---:|:---:|
| Structures with no issues | **99.4%** | 87.4% |
| Broken chains (>10.0 &#8491;) | 0.32% | 0.74% |
| C&#945;--C&#945; gaps (4.5--10.0 &#8491;) | 0.21% | 4.57% |
| Peptide bond (C--N) issues | 0.85% | 15.43% |
| Backbone atom distance issues | 0.32% | 0.00% |

</details>

<details>
<summary><b>Accuracy by structural context</b></summary>

| Secondary structure | RMSD (&#8491;) | | Solvent accessibility | RMSD (&#8491;) |
|---|:---:|---|---|:---:|
| Loop | 0.852 | | Surface-exposed | 1.006 |
| Helix | 0.296 | | Interface | 0.646 |
| Strand | 0.257 | | Buried | 0.389 |

</details>

## Future Work

The PATCHR protocol applies to any model built on the AlphaFold3 architecture, where atomic coordinates are generated by an EDM-based diffusion module in a global reference frame. Currently implemented for **Boltz-2** and **Protenix** only; extending to additional AF3-family backends is planned.

## Acknowledgments

PATCHR builds upon [Boltz-2](https://github.com/jwohlwend/boltz) by Passaro, Corso, Wohlwend et al. and [Protenix](https://github.com/bytedance/protenix) by ByteDance.

## License

MIT. Free for academic and commercial use.

## Cite

```bibtex
@article{bae2025patchr,
  author = {Bae, Hanjin and Kim, Kunwoo and Yoo, Jejoong and Joo, Keehyoung},
  title = {PATCHR: Molecular Structure Inpainting for Protein, RNA, and DNA
           Complexes Using Template-Constrained Diffusion},
  year = {2026}
}
```
