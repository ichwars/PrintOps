"""Plate thumbnail injection for sliced 3MFs.

When the slicer CLI (Bambu Studio or OrcaSlicer in the docker sidecar)
produces a ``.gcode.3mf`` without ``Metadata/plate_N.png``, the archive
card has nothing to show. Both CLIs skip the plate-thumbnail render when
invoked with ``--slice --export-3mf`` headlessly — that render is a
GUI-side action that only fires in the desktop Studio. The
``--export-png`` flag exists but is mutually exclusive with
``--export-3mf`` and additionally needs a Wayland compositor in the
container, so we can't reach it from the sidecar's current invocation
shape.

This module fills the gap server-side: it parses the sliced 3MF, and
for every ``plate_N.gcode`` entry that doesn't have a matching
``plate_N.png`` it renders one from the embedded 3D model using the
same trimesh + matplotlib path as :mod:`backend.app.services.stl_thumbnail`,
then injects ``Metadata/plate_N.png`` (512x512) + ``Metadata/plate_N_small.png``
(128x128) into the zip. Best-effort: any failure (no model file,
trimesh can't parse, matplotlib render fails) returns the input bytes
unchanged so the slice flow itself never breaks.
"""

from __future__ import annotations

import io
import logging
import re
import threading
import zipfile
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from backend.app.services.thumbnail_lighting import (
    BACKGROUND_COLOR as _BACKGROUND_COLOR,
    BAMBU_GREEN as _BAMBU_GREEN,
    VIEW_AZIMUTH,
    VIEW_ELEVATION,
    thumbnail_faces,
    thumbnail_shading,
)
from backend.app.utils.archive_budget import (
    DEFAULT_ARCHIVE_BUDGET,
    MAX_3MF_PLATES,
    MAX_UPLOAD_BYTES,
    ArchiveBudgetError,
    read_zip_member,
    validate_zip_archive,
)

logger = logging.getLogger(__name__)


# Bambu Studio's plate covers. Match the dimensions BS uses on desktop so
# the rendered images flow through the same archive UI code paths without
# special-casing.
_PLATE_PNG_SIZE = 512
_PLATE_PNG_SMALL_SIZE = 128

# Limits include all instances, not just a mesh's unique vertices.
_RENDER_FACE_BUDGET = 200_000
_MIN_FACES_PER_MESH = 200
_MAX_PLACED_FACES = 1_000_000
_MAX_PLACED_VERTICES = 3_000_000
_MAX_COMPONENT_DEPTH = 16
_MAX_PLACEMENTS = 20_000
_MAX_GRAPH_VISITS = 100_000
_MODEL_ROOT = "3D/3dmodel.model"
_render_lock = threading.Lock()

# Plate-gcode entries look like ``Metadata/plate_1.gcode``,
# ``Metadata/plate_12.gcode`` — anything else is a md5 / json sidecar.
_PLATE_GCODE_RE = re.compile(r"^Metadata/plate_(\d+)\.gcode$")


def inject_plate_thumbnails_if_missing(
    threemf_bytes: bytes,
    *,
    source_bytes: bytes | None = None,
) -> bytes:
    """Return ``threemf_bytes`` with ``plate_N.png`` injected for every
    plate that's missing one.

    No-op fast path when every plate already has a thumbnail — the input
    bytes are returned verbatim (same object identity), so the common
    case of a desktop-Studio-sliced 3MF flowing through this function
    is essentially free.

    ``source_bytes`` is the project 3MF the slice was made from. A re-slice
    often carries the source's GUI-rendered ``plate_N.png`` over unchanged,
    which then still shows the old colour although one filament's colour
    changed. Such a plate is redrawn in the new colour (#725). The redraw is
    a whole-model render: there is no per-plate instance mapping here, so the
    model is drawn again in one colour. When the plates to draw do not all
    share one colour, the render stays Bambu green.

    On any failure the input bytes are returned unchanged. A missing
    thumbnail is a visual degradation; failing the slice would be worse.
    """
    try:
        if len(threemf_bytes) > MAX_UPLOAD_BYTES:
            return threemf_bytes
        with zipfile.ZipFile(io.BytesIO(threemf_bytes), "r") as zf:
            validate_zip_archive(zf)
            names = set(zf.namelist())
            missing = _missing_plate_ids(names)
            # A carried-over preview is only redrawn when it exists: a plate
            # without one is already covered by ``missing``.
            stale = (
                [
                    plate_id
                    for plate_id in _recoloured_plate_ids(zf, source_bytes)
                    if f"Metadata/plate_{plate_id}.png" in names
                ]
                if source_bytes is not None
                else []
            )
            targets = sorted({*missing, *stale})
            if not targets:
                return threemf_bytes
            if "3D/3dmodel.model" not in names:
                logger.debug(
                    "plate_thumbnail: sliced 3MF has no 3D/3dmodel.model — skipping (plates %s)",
                    targets,
                )
                return threemf_bytes
            colours = _single_filament_colours(zf)
    except (ArchiveBudgetError, zipfile.BadZipFile, OSError) as exc:
        logger.warning("plate_thumbnail: input is not a readable zip: %s", exc)
        return threemf_bytes

    shared = {colours.get(plate_id, _BAMBU_GREEN) for plate_id in targets}
    colour = shared.pop() if len(shared) == 1 else _BAMBU_GREEN

    try:
        with _render_lock:
            large_png, small_png = _render_model_thumbnails(threemf_bytes, colour=colour)
    except Exception as exc:
        logger.warning(
            "plate_thumbnail: render failed, returning sliced 3MF without injected thumbs: %s",
            exc,
            exc_info=True,
        )
        return threemf_bytes

    if large_png is None or small_png is None:
        return threemf_bytes

    try:
        return _inject_pngs(threemf_bytes, targets, large_png, small_png, stale_plate_ids=set(stale))
    except (ArchiveBudgetError, zipfile.BadZipFile, OSError) as exc:
        logger.warning("plate_thumbnail: zip re-pack failed: %s", exc)
        return threemf_bytes


def _missing_plate_ids(names: set[str]) -> list[int]:
    """Plate IDs that have a ``plate_N.gcode`` but no ``plate_N.png``.

    Multi-plate slices produce one gcode per plate; we render the model
    once and reuse it for every missing plate. The visual is identical
    across plates of the same model, which matches what users see today
    for desktop-Studio-sliced multi-plate projects — Studio also reuses
    the model render across plates that share geometry.
    """
    plate_ids: list[int] = []
    for name in names:
        m = _PLATE_GCODE_RE.match(name)
        if not m:
            continue
        n = int(m.group(1))
        if not 1 <= n <= MAX_3MF_PLATES:
            raise ArchiveBudgetError("thumbnail plate index exceeds plate limit")
        if f"Metadata/plate_{n}.png" not in names:
            plate_ids.append(n)
    return sorted(plate_ids)


_HEX_COLOUR_RE = re.compile(r"^#?([0-9A-Fa-f]{6})(?:[0-9A-Fa-f]{2})?$")


def _normalise_colour(value: object) -> str | None:
    """``#RRGGBB`` (upper case) of a ``#RRGGBB`` / ``#RRGGBBAA`` string, else None."""
    if not isinstance(value, str):
        return None
    match = _HEX_COLOUR_RE.match(value.strip())
    return f"#{match.group(1).upper()}" if match else None


def _used_filaments(zf: zipfile.ZipFile) -> dict[int, list[tuple[int, str | None]]]:
    """Per plate index, the ``(slot id, colour)`` of each filament ``slice_info.config`` lists as used."""
    import defusedxml.ElementTree as ET

    try:
        root = ET.fromstring(zf.read("Metadata/slice_info.config"))
    except (KeyError, ET.ParseError, ValueError, zipfile.BadZipFile, OSError, RuntimeError):
        return {}
    plates: dict[int, list[tuple[int, str | None]]] = {}
    for plate in root.iter("plate"):
        index = next(
            (m.get("value") for m in plate.findall("metadata") if m.get("key") == "index"),
            None,
        )
        try:
            plate_id = int(index) if index is not None else None
        except ValueError:
            plate_id = None
        if plate_id is None:
            continue
        used: list[tuple[int, str | None]] = []
        for fil in plate.findall("filament"):
            try:
                if float(fil.get("used_g") or 0) <= 0 and float(fil.get("used_m") or 0) <= 0:
                    continue
                slot = int(fil.get("id") or 0)
            except ValueError:
                continue
            used.append((slot, _normalise_colour(fil.get("color"))))
        plates[plate_id] = used
    return plates


def _single_filament_colours(zf: zipfile.ZipFile) -> dict[int, str]:
    """The colour of each plate printed with exactly one filament."""
    return {
        plate_id: used[0][1]
        for plate_id, used in _used_filaments(zf).items()
        if len(used) == 1 and used[0][1] is not None
    }


def _recoloured_plate_ids(zf: zipfile.ZipFile, source_bytes: bytes) -> list[int]:
    """Plates whose single-filament colour differs from the source project.

    A re-slice carries the source's ``plate_N.png`` over, so a plate whose
    one filament changed colour still shows the old colour. Only plates that
    are single-filament on both sides have a colour to compare: a multi-colour
    plate has no one colour, and a plate missing from either side's
    ``slice_info.config`` is left alone. Returns ``[]`` when the source isn't
    a readable 3MF.
    """
    current = _single_filament_colours(zf)
    if not current:
        return []
    previous = _single_filament_colours_at(source_bytes)
    return sorted(
        plate_id for plate_id, colour in current.items() if plate_id in previous and previous[plate_id] != colour
    )


def plate_colour_changed(
    source: bytes | str | Path | None,
    sliced: bytes | str | Path,
    plate_id: int,
) -> bool:
    """Whether ``plate_id``'s single-filament colour differs between two 3MFs.

    Callers that would otherwise copy an archive's old per-plate render onto
    a re-sliced file (#1493 follow-up) use this to skip the copy and keep the
    freshly rendered preview instead (#725). False whenever either side has no
    single colour for the plate — then there is nothing provably stale.
    Both arguments are 3MF bytes or a path to one.
    """
    before = _single_filament_colours_at(source).get(plate_id)
    after = _single_filament_colours_at(sliced).get(plate_id)
    return before is not None and after is not None and before != after


def _single_filament_colours_at(source: bytes | str | Path | None) -> dict[int, str]:
    """``_single_filament_colours`` of 3MF bytes or a path to one; empty when unreadable."""
    if source is None or (isinstance(source, bytes) and len(source) > MAX_UPLOAD_BYTES):
        return {}
    try:
        with zipfile.ZipFile(io.BytesIO(source) if isinstance(source, bytes) else source, "r") as zf:
            return _single_filament_colours(zf)
    except (zipfile.BadZipFile, OSError, RuntimeError) as exc:
        logger.debug("plate_thumbnail: 3MF is not readable, no colour to compare: %s", exc)
        return {}


def _render_model_thumbnails(threemf_bytes: bytes, *, colour: str = _BAMBU_GREEN) -> tuple[bytes | None, bytes | None]:
    """Render an isometric view of the 3MF's model at both plate sizes.

    Returns (large, small) PNG bytes, or (None, None) if the model
    couldn't be loaded. Mirrors stl_thumbnail.py's style (mesh in the
    plate's filament colour, Bambu green when that is unknown, on a dark
    background, ~25deg elev / 45deg azim) so this output blends into
    PrintOps's existing library/archive cards.
    """
    # Local imports so a `import backend.app.services.plate_thumbnail` from
    # an environment without matplotlib/trimesh doesn't fail at import time —
    # the function will simply degrade to no-op via the exception branch.
    from backend.app.services.stl_thumbnail import _configure_matplotlib_cache

    _configure_matplotlib_cache()

    import trimesh
    from mpl_toolkits.mplot3d.art3d import Poly3DCollection

    with zipfile.ZipFile(io.BytesIO(threemf_bytes), "r") as zf:
        placed = _load_plate_geometry(zf, trimesh)
    if placed is None:
        return None, None
    vertices, faces = placed
    bounds_min = vertices.min(axis=0)
    bounds_max = vertices.max(axis=0)
    centered = vertices - (bounds_min + bounds_max) / 2
    max_extent = (bounds_max - bounds_min).max()
    scaled = centered / max_extent if max_extent > 0 else centered
    poly3d = scaled[faces]
    large = _render_at_size(poly3d, _PLATE_PNG_SIZE, Poly3DCollection, colour)
    small = _render_at_size(poly3d, _PLATE_PNG_SMALL_SIZE, Poly3DCollection, colour)
    return large, small


@dataclass
class _Object3MF:
    """One ``<object>``: its own mesh, and the objects it places as components."""

    vertices: object = None  # np.ndarray (n, 3) or None
    faces: object = None  # np.ndarray (m, 3) or None
    # (model path or None for "same file", object id, 4x4 transform)
    components: list = field(default_factory=list)


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _transform(attr: str | None):
    """A 3MF ``transform`` attribute as a 4x4 matrix for column vectors.

    3MF lists the 3x4 matrix row by row for ROW vectors (``m00 m01 m02 m10 ...
    m32``, the last three being the translation); transposing it gives the usual
    column-vector form. Same reading as trimesh's ``_attrib_to_transform``.
    """
    import numpy as np

    matrix = np.eye(4)
    if attr:
        values = [float(x) for x in attr.split()]
        if len(values) == 12:
            matrix[:3, :4] = np.array(values).reshape(4, 3).T
    return matrix


def _parse_model_file(zf: zipfile.ZipFile, path: str, xml_nodes: list[int]) -> tuple[dict[str, _Object3MF], list]:
    """Every object in one model file, and its build items (root file only).

    Streams the file and drops each element as soon as it is read, so memory
    stays at the numbers collected rather than an XML tree — one Bambu model
    file seen in the wild is a single 163 MB mesh. lxml rather than the stdlib
    parser: ElementTree builds a Python object per vertex and took ~3x as long
    on that file. The input is untrusted, so entities, DTDs and network access
    are all off; trimesh, which this replaces here, parses the same files with
    lxml already.
    """
    import numpy as np
    from lxml import etree

    objects: dict[str, _Object3MF] = {}
    build: list = []
    vertices: list = []
    triangles: list = []
    components: list = []

    with zf.open(path) as source:
        parse = etree.iterparse(
            source,
            events=("start", "end"),
            resolve_entities=False,
            no_network=True,
            load_dtd=False,
        )
        depth = 0
        for event, elem in parse:
            if event == "start":
                depth += 1
                xml_nodes[0] += 1
                if depth > DEFAULT_ARCHIVE_BUDGET.max_xml_depth:
                    raise ArchiveBudgetError("thumbnail XML exceeds maximum depth")
                if xml_nodes[0] > DEFAULT_ARCHIVE_BUDGET.max_xml_nodes:
                    raise ArchiveBudgetError("thumbnail XML exceeds aggregate node budget")
                continue
            depth -= 1
            name = _local(elem.tag) if isinstance(elem.tag, str) else ""
            if name == "vertex":
                try:
                    vertices.append((float(elem.get("x")), float(elem.get("y")), float(elem.get("z"))))
                except (TypeError, ValueError):
                    vertices.append((0.0, 0.0, 0.0))  # keeps the indices of later vertices right
            elif name == "triangle":
                try:
                    triangles.append((int(elem.get("v1")), int(elem.get("v2")), int(elem.get("v3"))))
                except (TypeError, ValueError):
                    pass
            elif name == "component" and elem.get("objectid") is not None:
                # ``p:path`` (production extension): the object lives in another
                # model file. Bambu Studio and OrcaSlicer put every mesh in
                # ``3D/Objects/`` and place it this way.
                ref = next((val for key, val in elem.attrib.items() if _local(key) == "path"), None)
                components.append((_model_reference(ref), elem.get("objectid"), _transform(elem.get("transform"))))
            elif name == "object":
                obj = _Object3MF(components=components)
                if triangles:
                    v = np.array(vertices, dtype=float).reshape(-1, 3)
                    f = np.array(triangles, dtype=np.int64).reshape(-1, 3)
                    # A triangle naming a vertex that isn't there would index past
                    # the array at render time; drop it here instead.
                    obj.vertices, obj.faces = v, f[(f >= 0).all(axis=1) & (f < len(v)).all(axis=1)]
                if elem.get("id") is not None:
                    objects[elem.get("id")] = obj
                vertices, triangles, components = [], [], []
            elif name == "item" and elem.get("objectid") is not None:
                # The production extension allows ``p:path`` here too, naming the
                # file the object lives in; the root file when absent.
                ref = next((val for key, val in elem.attrib.items() if _local(key) == "path"), None)
                build.append((_model_reference(ref), elem.get("objectid"), _transform(elem.get("transform"))))
            # Free what has been read: the element, and the siblings before it that
            # lxml would otherwise keep attached to the parent.
            elem.clear()
            while elem.getprevious() is not None:
                del elem.getparent()[0]
    return objects, build


def _model_reference(ref: str | None) -> str | None:
    if not ref:
        return None
    path = ref.replace("\\", "/").lstrip("/")
    if ".." in path.split("/") or ":" in path:
        raise ArchiveBudgetError("unsafe thumbnail model reference")
    return path


def _load_plate_geometry(zf: zipfile.ZipFile, trimesh):
    """The plate as one (vertices, faces) pair, every instance placed, within budget.

    Not ``trimesh.load``: its 3MF reader re-parses a ``p:path`` component's file
    for EVERY component that references it and appends the meshes again each
    time. Bambu Studio and OrcaSlicer write each instance as its own object with
    one such component, so N copies of a part came back as one mesh holding N
    copies of every triangle — N² of them once placed — while the vertex count,
    merged back down, looked normal. 25 bins of 10k faces loaded as 6.4M faces
    and took 8.4 GB to render (#3135; trimesh 4.12 and 5.1 alike).

    Here each model file is parsed once and each mesh is kept once, decimated
    once to its share of the face budget, and only then placed per instance.
    Returns None when there is nothing to draw or the plate is over the ceiling.
    """
    import numpy as np

    validate_zip_archive(zf)
    xml_nodes = [0]
    files: dict[str, dict[str, _Object3MF]] = {}
    names = set(zf.namelist())

    def objects_in(path: str) -> dict[str, _Object3MF]:
        if path not in files:
            files[path] = _parse_model_file(zf, path, xml_nodes)[0] if path in names else {}
        return files[path]

    root_objects, build = _parse_model_file(zf, _MODEL_ROOT, xml_nodes)
    files[_MODEL_ROOT] = root_objects

    placements: dict[tuple[str, str], list] = defaultdict(list)
    count = 0
    visits = 0

    def place(path: str, object_id: str, matrix, depth: int, trail: frozenset) -> None:
        nonlocal count, visits
        visits += 1
        if visits > _MAX_GRAPH_VISITS or depth > _MAX_COMPONENT_DEPTH:
            raise ArchiveBudgetError("thumbnail object graph exceeds traversal budget")
        key = (path, object_id)
        if key in trail:
            return
        if count >= _MAX_PLACEMENTS:
            raise ArchiveBudgetError("thumbnail exceeds placement budget")
        obj = objects_in(path).get(object_id)
        if obj is None:
            return
        if obj.faces is not None and len(obj.faces):
            placements[key].append(matrix)
            count += 1
        for ref, child_id, child_matrix in obj.components:
            place(ref or path, child_id, matrix @ child_matrix, depth + 1, trail | {key})

    for ref, object_id, matrix in build:
        place(ref or _MODEL_ROOT, object_id, matrix, 0, frozenset())

    if count > _MAX_PLACEMENTS:
        logger.info("plate_thumbnail: over %d placed parts, skipping the thumbnail", _MAX_PLACEMENTS)
        return None
    if not placements:
        logger.debug("plate_thumbnail: 3MF places no mesh")
        return None

    def faces_of(key) -> int:
        return len(files[key[0]][key[1]].faces)

    def over_ceiling(faces: int) -> bool:
        if faces <= _MAX_PLACED_FACES:
            return False
        logger.info(
            "plate_thumbnail: %d faces even after decimation (ceiling %d), skipping the thumbnail",
            faces,
            _MAX_PLACED_FACES,
        )
        return True

    total = sum(faces_of(key) * len(ms) for key, ms in placements.items())
    scale = min(1.0, _RENDER_FACE_BUDGET / total)
    targets = {key: max(_MIN_FACES_PER_MESH, int(faces_of(key) * scale)) for key in placements}
    # What decimation can actually reach: it removes at most 99% of a mesh, so a
    # part needing more keeps 1% of its faces rather than its target. Checked
    # before any mesh is built, so a hopeless plate costs nothing but the parse.
    reachable = sum(
        min(faces_of(key), max(targets[key], -(-faces_of(key) // 100))) * len(ms) for key, ms in placements.items()
    )
    if over_ceiling(reachable):
        return None

    prepared = []
    for key, matrices in placements.items():
        obj = files[key[0]][key[1]]
        mesh = trimesh.Trimesh(vertices=obj.vertices, faces=obj.faces, process=True)
        if targets[key] < len(mesh.faces):
            try:
                # ``percent`` (the share to REMOVE), the form this module has always
                # called. ``face_count`` reaches the same size, but on a real 2M-face
                # model it left the winding inconsistent where ``percent`` did not,
                # which costs the repair below ~14 s.
                reduction = 1.0 - targets[key] / len(mesh.faces)
                mesh = mesh.simplify_quadric_decimation(max(0.01, min(0.99, reduction)))
            except Exception as exc:
                logger.debug("plate_thumbnail: mesh simplification failed, using original: %s", exc)
        mesh.remove_unreferenced_vertices()
        prepared.append((mesh, matrices))

    # Again on what decimation delivered: it can stop short of its target, or
    # fail and leave the mesh whole, and the render's memory follows the faces
    # it is actually handed.
    if over_ceiling(sum(len(mesh.faces) * len(ms) for mesh, ms in prepared)):
        return None

    if sum(len(mesh.vertices) * len(matrices) for mesh, matrices in prepared) > _MAX_PLACED_VERTICES:
        raise ArchiveBudgetError("thumbnail exceeds placed vertex budget")

    all_vertices = []
    all_faces = []
    offset = 0
    for mesh, matrices in prepared:
        # Once per mesh, before it is placed: ``faces`` below index these vertices,
        # so a repair that ever moves one would leave the two out of step. Shared
        # with stl_thumbnail rather than copied — the renderers agree because they
        # run the same code.
        try:
            thumbnail_faces(mesh, trimesh)
        except Exception as e:  # best-effort, as the whole module is
            logger.debug("plate_thumbnail: winding repair skipped (%s)", e)
        vertices = np.asarray(mesh.vertices, dtype=float)
        faces = np.asarray(mesh.faces, dtype=np.int64)
        for matrix in matrices:
            all_vertices.append(vertices @ matrix[:3, :3].T + matrix[:3, 3])
            # A mirroring transform turns every triangle inside out; flip the
            # winding back so shading still sees the outside.
            placed = faces[:, ::-1] if np.linalg.det(matrix[:3, :3]) < 0 else faces
            all_faces.append(placed + offset)
            offset += len(vertices)

    return np.vstack(all_vertices), np.vstack(all_faces)


# Lowest relative luminance a model colour is drawn with. Black or near-black
# filament on the dark background would leave an empty square, so such colours
# are lifted towards grey; the hue stays.
_MIN_MODEL_LUMINANCE = 0.15


def _visible_colour(colour: str) -> str:
    """``colour`` lightened just enough to stand out from the dark background."""
    hex_value = colour.lstrip("#")
    if len(hex_value) != 6:
        return colour
    try:
        rgb = [int(hex_value[i : i + 2], 16) / 255 for i in (0, 2, 4)]
    except ValueError:
        return colour

    def luminance(channels: list[float]) -> float:
        linear = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
        return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]

    if luminance(rgb) >= _MIN_MODEL_LUMINANCE:
        return colour
    low, high = 0.0, 1.0
    for _ in range(20):
        mid = (low + high) / 2
        if luminance([c + (1 - c) * mid for c in rgb]) < _MIN_MODEL_LUMINANCE:
            low = mid
        else:
            high = mid
    lifted = [round((c + (1 - c) * high) * 255) for c in rgb]
    return "#" + "".join(f"{c:02X}" for c in lifted)


def _render_at_size(poly3d, size: int, Poly3DCollection, colour: str = _BAMBU_GREEN) -> bytes:
    """Render the prepared poly3d collection to an in-memory PNG."""
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure

    fig = Figure(figsize=(size / 100, size / 100), dpi=100)
    FigureCanvasAgg(fig)
    fig.patch.set_facecolor(_BACKGROUND_COLOR)
    ax = fig.add_subplot(111, projection="3d")
    ax.set_facecolor(_BACKGROUND_COLOR)
    colour = _visible_colour(colour)
    ax.add_collection3d(
        Poly3DCollection(
            poly3d,
            facecolors=colour,
            edgecolors=colour,
            linewidths=0.1,
            alpha=0.9,
            **thumbnail_shading(poly3d),
        )
    )
    ax.set_xlim(-0.6, 0.6)
    ax.set_ylim(-0.6, 0.6)
    ax.set_zlim(-0.6, 0.6)
    ax.view_init(elev=VIEW_ELEVATION, azim=VIEW_AZIMUTH)
    ax.set_axis_off()
    ax.grid(False)
    fig.subplots_adjust(left=0, right=1, top=1, bottom=0)

    buf = io.BytesIO()
    fig.savefig(
        buf,
        format="png",
        facecolor=_BACKGROUND_COLOR,
        edgecolor="none",
        bbox_inches="tight",
        pad_inches=0.05,
        dpi=100,
    )
    return buf.getvalue()


def render_mesh_png(mesh, *, size: int = 256, label: str = "mesh") -> bytes:
    """Render already bounded mesh geometry with the existing lighting and lock."""
    import numpy as np
    import trimesh
    from mpl_toolkits.mplot3d.art3d import Poly3DCollection

    from backend.app.services.thumbnail_lighting import thumbnail_faces

    vertices = mesh.vertices
    bounds_min = vertices.min(axis=0)
    bounds_max = vertices.max(axis=0)
    centered = vertices - (bounds_min + bounds_max) / 2
    extent = (bounds_max - bounds_min).max()
    if not np.isfinite(extent):
        raise ValueError(f"Non-finite mesh: {label}")
    if extent > 0:
        centered /= extent
    poly3d = centered[thumbnail_faces(mesh, trimesh)]
    with _render_lock:
        return _render_at_size(poly3d, size, Poly3DCollection)


def _inject_pngs(
    threemf_bytes: bytes,
    plate_ids: list[int],
    large_png: bytes,
    small_png: bytes,
    *,
    stale_plate_ids: set[int] | None = None,
) -> bytes:
    """Copy every entry from the input zip to a new one, then append the
    plate PNGs. Re-pack rather than mutate-in-place because zipfile doesn't
    support adding entries to an existing archive read from bytes.

    A plate's existing ``plate_N.png`` is dropped from the copy, so a
    redrawn preview replaces it instead of being appended as a duplicate
    member. Existing small previews are kept unless the plate is being
    redrawn (``stale_plate_ids``), where they are just as out of date.
    """
    replace_small = stale_plate_ids or set()
    replaced = {f"Metadata/plate_{n}.png" for n in plate_ids}
    replaced |= {f"Metadata/plate_{n}_small.png" for n in replace_small}
    out_buf = io.BytesIO()
    with (
        zipfile.ZipFile(io.BytesIO(threemf_bytes), "r") as src,
        zipfile.ZipFile(out_buf, "w", zipfile.ZIP_DEFLATED) as dst,
    ):
        validate_zip_archive(src)
        for item in src.infolist():
            if item.filename in replaced:
                continue
            dst.writestr(item, read_zip_member(src, item))
        names = set(src.namelist())
        for n in plate_ids:
            dst.writestr(f"Metadata/plate_{n}.png", large_png)
            if n in replace_small or f"Metadata/plate_{n}_small.png" not in names:
                dst.writestr(f"Metadata/plate_{n}_small.png", small_png)
    result = out_buf.getvalue()
    if len(result) > MAX_UPLOAD_BYTES:
        raise ArchiveBudgetError("thumbnail injection exceeds output byte limit")
    return result
