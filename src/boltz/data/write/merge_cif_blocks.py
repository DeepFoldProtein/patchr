"""
Merge struct_conn, chem_comp, cell, symmetry, atom_sites from template CIF into prediction CIF.

Used for inpainting so that the output CIF retains connectivity and crystallographic metadata
from the template (see scripts/inpainting/cif_writer.py).
"""

from io import StringIO
from pathlib import Path
from typing import Optional, Set, Tuple

from Bio.PDB.MMCIF2Dict import MMCIF2Dict


def _get_output_cif_tags(cif_str: str) -> Tuple[Set[str], Set[str]]:
    """Parse prediction CIF string; return set of label_asym_id and set of label_comp_id."""
    chain_ids: Set[str] = set()
    comp_ids: Set[str] = set()
    try:
        d = MMCIF2Dict(StringIO(cif_str))
    except Exception:
        return chain_ids, comp_ids
    if "_atom_site.label_asym_id" in d:
        asym = d["_atom_site.label_asym_id"]
        chain_ids = set(asym) if isinstance(asym, list) else {asym}
    if "_atom_site.label_comp_id" in d:
        comp = d["_atom_site.label_comp_id"]
        comp_ids = set(comp) if isinstance(comp, list) else {comp}
    return chain_ids, comp_ids


def _build_coord_lookup(cif_str: str):
    """Build (label_asym_id, label_seq_id, label_atom_id) → (x, y, z) lookup
    from a prediction CIF string.  Falls back to auth_seq_id for non-polymer
    residues whose label_seq_id is '?' or '.'."""
    try:
        d = MMCIF2Dict(StringIO(cif_str))
    except Exception:
        return lambda *_a, **_kw: None
    if "_atom_site.Cartn_x" not in d:
        return lambda *_a, **_kw: None
    asym = d.get("_atom_site.label_asym_id", [])
    seq = d.get("_atom_site.label_seq_id", [])
    auth_seq = d.get("_atom_site.auth_seq_id", [])
    name = d.get("_atom_site.label_atom_id", [])
    xs = d.get("_atom_site.Cartn_x", [])
    ys = d.get("_atom_site.Cartn_y", [])
    zs = d.get("_atom_site.Cartn_z", [])
    for var in (asym, seq, auth_seq, name, xs, ys, zs):
        if not isinstance(var, list):
            # Single-row CIF — normalise to lists below.
            pass
    def _tolist(v, default):
        if isinstance(v, list):
            return v
        if v is None:
            return default
        return [v]
    asym, seq, auth_seq, name, xs, ys, zs = (
        _tolist(asym, []), _tolist(seq, []), _tolist(auth_seq, []),
        _tolist(name, []), _tolist(xs, []), _tolist(ys, []), _tolist(zs, []),
    )

    table = {}
    auth_table = {}
    for i in range(len(asym)):
        try:
            x = float(xs[i]); y = float(ys[i]); z = float(zs[i])
        except (TypeError, ValueError, IndexError):
            continue
        a = str(asym[i]) if i < len(asym) else ""
        s = str(seq[i]) if i < len(seq) else "?"
        ats = str(auth_seq[i]) if i < len(auth_seq) else "?"
        nm = str(name[i]) if i < len(name) else ""
        table[(a, s, nm)] = (x, y, z)
        auth_table[(a, ats, nm)] = (x, y, z)

    def lookup(asym_id, seq_id, atom_name):
        key = (str(asym_id), str(seq_id), str(atom_name))
        if key in table:
            return table[key]
        if key in auth_table:
            return auth_table[key]
        return None

    return lookup


def _parse_struct_conn(
    cif_content: str,
    chain_ids: Set[str],
    coord_lookup=None,
    max_bond_distance: float = 3.5,
) -> Tuple[list, set]:
    """Parse _struct_conn from CIF; return rows for selected chains and conn_type_ids.

    When ``coord_lookup`` is provided (built from the prediction CIF), each
    bond's distance is recomputed from the actual generated atom coordinates
    and ``_struct_conn.pdbx_dist_value`` is rewritten.  Bonds whose distance
    exceeds ``max_bond_distance`` are dropped, since they no longer represent
    an actual covalent link in the predicted structure.
    """
    if not cif_content or not chain_ids:
        return [], set()
    try:
        cif_dict = MMCIF2Dict(StringIO(cif_content))
    except Exception:
        return [], set()
    conn_keys = [
        k
        for k in cif_dict
        if k.startswith("_struct_conn.") and not k.startswith("_struct_conn_type")
    ]
    if not conn_keys:
        return [], set()
    n = None
    for k in conn_keys:
        v = cif_dict[k]
        if isinstance(v, list):
            n = min(len(v), n) if n is not None else len(v)
        else:
            if n is None:
                n = 1
            cif_dict[k] = [v]
    if n is None or n == 0:
        return [], set()
    rows = []
    dropped = 0
    for i in range(n):
        row = {k: (cif_dict[k][i] if i < len(cif_dict[k]) else "?") for k in conn_keys}
        p1 = row.get("_struct_conn.ptnr1_label_asym_id", "")
        p2 = row.get("_struct_conn.ptnr2_label_asym_id", "")
        if p1 not in chain_ids or p2 not in chain_ids:
            continue

        if coord_lookup is not None:
            c1 = coord_lookup(
                p1,
                row.get("_struct_conn.ptnr1_label_seq_id", "?"),
                row.get("_struct_conn.ptnr1_label_atom_id", ""),
            )
            c2 = coord_lookup(
                p2,
                row.get("_struct_conn.ptnr2_label_seq_id", "?"),
                row.get("_struct_conn.ptnr2_label_atom_id", ""),
            )
            if c1 is not None and c2 is not None:
                dist = ((c1[0] - c2[0]) ** 2 + (c1[1] - c2[1]) ** 2 + (c1[2] - c2[2]) ** 2) ** 0.5
                if dist > max_bond_distance:
                    dropped += 1
                    continue
                row["_struct_conn.pdbx_dist_value"] = f"{dist:.3f}"

        rows.append(row)
    conn_type_ids = {row.get("_struct_conn.conn_type_id", "covale") for row in rows}
    if dropped:
        print(f"[merge_cif_blocks] Dropped {dropped} _struct_conn record(s) "
              f"whose recomputed distance exceeded {max_bond_distance}Å "
              f"(a contact to a symmetry mate, or a bond the prediction did not keep).")
    return rows, conn_type_ids


def _parse_chem_comp(cif_content: str, comp_ids: Set[str]) -> list:
    """Parse _chem_comp from CIF for given comp_ids. Returns list of data lines."""
    if not cif_content or not comp_ids:
        return []
    try:
        cif_dict = MMCIF2Dict(StringIO(cif_content))
    except Exception:
        return []
    if "_chem_comp.id" not in cif_dict:
        return []
    ids_ = cif_dict["_chem_comp.id"]
    if isinstance(ids_, str):
        ids_ = [ids_]
    keys = [
        "_chem_comp.id",
        "_chem_comp.type",
        "_chem_comp.mon_nstd_flag",
        "_chem_comp.name",
        "_chem_comp.pdbx_synonyms",
        "_chem_comp.formula",
        "_chem_comp.formula_weight",
    ]
    for k in keys:
        if k not in cif_dict:
            return []
    n = len(ids_)
    for k in keys:
        v = cif_dict[k]
        if not isinstance(v, list):
            cif_dict[k] = [v] * n

    def _quote(s: str) -> str:
        s = str(s).strip() if s not in (None, "") else "?"
        if s == "?" or s == ".":
            return s
        if " " in s or s.startswith("'") or s.startswith('"'):
            return s if s.startswith("'") else f"'{s}'"
        return s

    comp_id_set = {c.upper() for c in comp_ids}
    found_ids = set()
    lines = []
    for i, cid in enumerate(ids_):
        if cid.upper() not in comp_id_set:
            continue
        found_ids.add(cid.upper())
        parts = [_quote(cif_dict[k][i] if i < len(cif_dict[k]) else "?") for k in keys]
        lines.append(" ".join(parts))
    for cid in comp_ids:
        if cid.upper() in found_ids:
            continue
        lines.append(f"{cid} ? ? ? ? ? ?")
    return lines


_MOD_RESIDUE_KEYS = [
    "_pdbx_struct_mod_residue.id",
    "_pdbx_struct_mod_residue.label_asym_id",
    "_pdbx_struct_mod_residue.label_seq_id",
    "_pdbx_struct_mod_residue.label_comp_id",
    "_pdbx_struct_mod_residue.auth_asym_id",
    "_pdbx_struct_mod_residue.auth_seq_id",
    "_pdbx_struct_mod_residue.auth_comp_id",
    "_pdbx_struct_mod_residue.PDB_ins_code",
    "_pdbx_struct_mod_residue.parent_comp_id",
    "_pdbx_struct_mod_residue.details",
]


def _parse_mod_residue(cif_content: str, chain_ids: Set[str]) -> list:
    """Parse _pdbx_struct_mod_residue from template CIF, filtered to chains
    that survived into the prediction output.

    Returns a list of pre-formatted data row strings (one per record), with
    record IDs renumbered from 1 so the merged loop is well-formed even when
    some input chains were dropped.
    """
    if not cif_content:
        return []
    try:
        cif_dict = MMCIF2Dict(StringIO(cif_content))
    except Exception:
        return []
    if _MOD_RESIDUE_KEYS[0] not in cif_dict:
        return []

    cols = []
    n = None
    for k in _MOD_RESIDUE_KEYS:
        v = cif_dict.get(k, [])
        if isinstance(v, str):
            v = [v]
        cols.append(v)
        if n is None and v:
            n = len(v)
    if not n:
        return []
    # pad short columns with '?'
    cols = [list(c) + ["?"] * (n - len(c)) if len(c) < n else list(c) for c in cols]

    rows = []
    new_id = 0
    for i in range(n):
        label_asym = cols[1][i]
        if chain_ids and label_asym not in chain_ids:
            continue
        new_id += 1
        # Renumber the id column so the merged loop has a clean 1..N sequence.
        vals = [str(new_id)] + [str(cols[j][i]) for j in range(1, len(cols))]
        rows.append(" ".join(_quote_cif(v) for v in vals))
    return rows


def _parse_crystallographic(
    cif_content: str, entry_id: str
) -> Tuple[list, list, list]:
    """Parse _cell, _symmetry, _atom_sites from CIF."""
    cell_lines = []
    symmetry_lines = []
    atom_sites_lines = []
    if not cif_content:
        return cell_lines, symmetry_lines, atom_sites_lines
    try:
        cif_dict = MMCIF2Dict(StringIO(cif_content))
    except Exception:
        return cell_lines, symmetry_lines, atom_sites_lines
    entry = entry_id
    if "_cell.entry_id" in cif_dict:
        def g(k: str, default: str = "?") -> str:
            v = cif_dict.get(k, default)
            return v if isinstance(v, str) else (v[0] if v else default)

        cell_lines = [
            f"_cell.entry_id           {entry}",
            f"_cell.length_a           {g('_cell.length_a')}",
            f"_cell.length_b           {g('_cell.length_b')}",
            f"_cell.length_c           {g('_cell.length_c')}",
            f"_cell.angle_alpha        {g('_cell.angle_alpha')}",
            f"_cell.angle_beta         {g('_cell.angle_beta')}",
            f"_cell.angle_gamma        {g('_cell.angle_gamma')}",
            f"_cell.Z_PDB              {g('_cell.Z_PDB')}",
        ]
    if "_symmetry.entry_id" in cif_dict:
        def s(k: str, default: str = "?") -> str:
            v = cif_dict.get(k, default)
            v = v if isinstance(v, str) else (v[0] if v else default)
            if v and v != "?" and " " in v and not (v.startswith("'") or v.startswith('"')):
                v = f"'{v}'"
            return v

        symmetry_lines = [
            f"_symmetry.entry_id                         {entry}",
            f"_symmetry.space_group_name_H-M             {s('_symmetry.space_group_name_H-M')}",
            f"_symmetry.pdbx_full_space_group_name_H-M   {s('_symmetry.pdbx_full_space_group_name_H-M', '?')}",
            f"_symmetry.cell_setting                     {s('_symmetry.cell_setting', '?')}",
            f"_symmetry.Int_Tables_number                {s('_symmetry.Int_Tables_number', '?')}",
        ]
    if "_atom_sites.entry_id" in cif_dict:
        def a(k: str, default: str = "?") -> str:
            v = cif_dict.get(k, default)
            return v if isinstance(v, str) else (v[0] if v else default)

        atom_sites_lines = [
            f"_atom_sites.entry_id                    {entry}",
            f"_atom_sites.fract_transf_matrix[1][1]   {a('_atom_sites.fract_transf_matrix[1][1]')}",
            f"_atom_sites.fract_transf_matrix[1][2]   {a('_atom_sites.fract_transf_matrix[1][2]')}",
            f"_atom_sites.fract_transf_matrix[1][3]   {a('_atom_sites.fract_transf_matrix[1][3]')}",
            f"_atom_sites.fract_transf_matrix[2][1]   {a('_atom_sites.fract_transf_matrix[2][1]')}",
            f"_atom_sites.fract_transf_matrix[2][2]   {a('_atom_sites.fract_transf_matrix[2][2]')}",
            f"_atom_sites.fract_transf_matrix[2][3]   {a('_atom_sites.fract_transf_matrix[2][3]')}",
            f"_atom_sites.fract_transf_matrix[3][1]   {a('_atom_sites.fract_transf_matrix[3][1]')}",
            f"_atom_sites.fract_transf_matrix[3][2]   {a('_atom_sites.fract_transf_matrix[3][2]')}",
            f"_atom_sites.fract_transf_matrix[3][3]   {a('_atom_sites.fract_transf_matrix[3][3]')}",
            f"_atom_sites.fract_transf_vector[1]      {a('_atom_sites.fract_transf_vector[1]')}",
            f"_atom_sites.fract_transf_vector[2]      {a('_atom_sites.fract_transf_vector[2]')}",
            f"_atom_sites.fract_transf_vector[3]      {a('_atom_sites.fract_transf_vector[3]')}",
        ]
    return cell_lines, symmetry_lines, atom_sites_lines


def _remove_chem_comp_block(cif_str: str) -> str:
    """Remove existing _chem_comp loop block from CIF string to avoid duplicates."""
    lines = cif_str.split("\n")
    result: list[str] = []
    skip = False
    # Track whether we just saw a `loop_` that starts a _chem_comp block
    i = 0
    while i < len(lines):
        line = lines[i]
        # Detect `loop_` followed by `_chem_comp.` columns
        if line.strip() == "loop_" and i + 1 < len(lines) and lines[i + 1].strip().startswith("_chem_comp."):
            # Skip the entire loop_ block: header columns + data rows + trailing #
            skip = True
            i += 1
            continue
        if skip:
            stripped = line.strip()
            if stripped.startswith("_chem_comp."):
                # Still in column headers
                i += 1
                continue
            if stripped == "#" or stripped == "":
                # End of block (or separator between blocks)
                if stripped == "#":
                    i += 1
                skip = False
                continue
            if stripped.startswith("_") or stripped.startswith("loop_") or stripped.startswith("data_"):
                # Entered a new section — stop skipping
                skip = False
                result.append(line)
                i += 1
                continue
            # Data row — skip it
            i += 1
            continue
        result.append(line)
        i += 1
    return "\n".join(result)


def _quote_cif(v: str) -> str:
    """Quote an mmCIF value if it contains whitespace (required by the mmCIF spec)."""
    s = str(v) if v is not None else "?"
    if s in ("?", "."):
        return s
    if " " in s or "\t" in s:
        # prefer single-quote wrapping; escape internal single quotes if needed
        if "'" not in s:
            return f"'{s}'"
        if '"' not in s:
            return f'"{s}"'
        # both quote types present — escape single quotes
        return "'" + s.replace("'", "\\'") + "'"
    return s


_STRUCT_CONN_KEYS = [
    "_struct_conn.id",
    "_struct_conn.conn_type_id",
    "_struct_conn.pdbx_leaving_atom_flag",
    "_struct_conn.pdbx_PDB_id",
    "_struct_conn.ptnr1_label_asym_id",
    "_struct_conn.ptnr1_label_comp_id",
    "_struct_conn.ptnr1_label_seq_id",
    "_struct_conn.ptnr1_label_atom_id",
    "_struct_conn.pdbx_ptnr1_label_alt_id",
    "_struct_conn.pdbx_ptnr1_PDB_ins_code",
    "_struct_conn.pdbx_ptnr1_standard_comp_id",
    "_struct_conn.ptnr1_symmetry",
    "_struct_conn.ptnr2_label_asym_id",
    "_struct_conn.ptnr2_label_comp_id",
    "_struct_conn.ptnr2_label_seq_id",
    "_struct_conn.ptnr2_label_atom_id",
    "_struct_conn.pdbx_ptnr2_label_alt_id",
    "_struct_conn.pdbx_ptnr2_PDB_ins_code",
    "_struct_conn.ptnr1_auth_asym_id",
    "_struct_conn.ptnr1_auth_comp_id",
    "_struct_conn.ptnr1_auth_seq_id",
    "_struct_conn.ptnr2_auth_asym_id",
    "_struct_conn.ptnr2_auth_comp_id",
    "_struct_conn.ptnr2_auth_seq_id",
    "_struct_conn.ptnr2_symmetry",
    "_struct_conn.pdbx_ptnr3_label_atom_id",
    "_struct_conn.pdbx_ptnr3_label_seq_id",
    "_struct_conn.pdbx_ptnr3_label_comp_id",
    "_struct_conn.pdbx_ptnr3_label_asym_id",
    "_struct_conn.pdbx_ptnr3_label_alt_id",
    "_struct_conn.pdbx_ptnr3_PDB_ins_code",
    "_struct_conn.details",
    "_struct_conn.pdbx_dist_value",
    "_struct_conn.pdbx_value_order",
    "_struct_conn.pdbx_role",
]


def merge_template_blocks_into_cif(
    output_cif_str: str,
    template_cif_path: str,
    entry_id: Optional[str] = None,
) -> str:
    """Append struct_conn, chem_comp, cell, symmetry, atom_sites from template CIF to prediction CIF.

    Parameters
    ----------
    output_cif_str : str
        The prediction CIF string (from to_mmcif).
    template_cif_path : str
        Path to the template/structure CIF file.
    entry_id : str, optional
        Entry id for cell/symmetry/atom_sites (default: from first data_ in output CIF).

    Returns
    -------
    str
        output_cif_str with template blocks appended (only chains/comp_ids present in output are kept).
    """
    path = Path(template_cif_path)
    if not path.is_file():
        return output_cif_str
    try:
        template_content = path.read_text()
    except Exception:
        return output_cif_str

    chain_ids, comp_ids = _get_output_cif_tags(output_cif_str)

    if entry_id is None:
        for line in output_cif_str.splitlines():
            if line.startswith("data_"):
                entry_id = line.split("data_")[-1].strip()
                break
        if not entry_id:
            entry_id = "prediction"

    # Collect comp_ids from template so we can include chem_comp even when output uses different tags
    try:
        td = MMCIF2Dict(StringIO(template_content))
        if "_atom_site.label_comp_id" in td:
            tc = td["_atom_site.label_comp_id"]
            comp_ids = comp_ids | (set(tc) if isinstance(tc, list) else {tc})
    except Exception:
        pass

    extra: list[str] = []

    # Build a coord lookup from the prediction CIF so struct_conn distances
    # are validated/recomputed against the generated coordinates.
    coord_lookup = _build_coord_lookup(output_cif_str)
    struct_conn_rows, struct_conn_type_ids = _parse_struct_conn(
        template_content, chain_ids, coord_lookup=coord_lookup
    )
    if struct_conn_rows:
        extra.append("loop_")
        extra.append("_struct_conn_type.id")
        extra.append("_struct_conn_type.criteria")
        extra.append("_struct_conn_type.reference")
        for ctid in sorted(struct_conn_type_ids):
            extra.append(f"{ctid} ? ?")
        extra.append("#")
        extra.append("loop_")
        for k in _STRUCT_CONN_KEYS:
            extra.append(k)
        for row in struct_conn_rows:
            vals = [row.get(k, "?") for k in _STRUCT_CONN_KEYS]
            extra.append(" ".join(_quote_cif(v) for v in vals))
        extra.append("#")

    chem_comp_lines = _parse_chem_comp(template_content, comp_ids)
    if chem_comp_lines:
        # Remove existing ModelCIF _chem_comp block to avoid duplicate tags
        output_cif_str = _remove_chem_comp_block(output_cif_str)
        extra.append("loop_")
        extra.append("_chem_comp.id")
        extra.append("_chem_comp.type")
        extra.append("_chem_comp.mon_nstd_flag")
        extra.append("_chem_comp.name")
        extra.append("_chem_comp.pdbx_synonyms")
        extra.append("_chem_comp.formula")
        extra.append("_chem_comp.formula_weight")
        extra.extend(chem_comp_lines)
        extra.append("#")

    mod_res_rows = _parse_mod_residue(template_content, chain_ids)
    if mod_res_rows:
        extra.append("loop_")
        for k in _MOD_RESIDUE_KEYS:
            extra.append(k)
        extra.extend(mod_res_rows)
        extra.append("#")

    cell_lines, symmetry_lines, atom_sites_lines = _parse_crystallographic(
        template_content, entry_id
    )
    if cell_lines:
        extra.extend(cell_lines)
        extra.append("#")
    if symmetry_lines:
        extra.extend(symmetry_lines)
        extra.append("#")
    if atom_sites_lines:
        extra.extend(atom_sites_lines)
        extra.append("#")

    if not extra:
        return output_cif_str
    return output_cif_str.rstrip() + "\n" + "\n".join(extra) + "\n"
