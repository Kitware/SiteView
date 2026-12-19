"""Cells selected in the field matrix, shared with the 3D view highlight.

A selection is a JSON friendly dict (saved in the state files):

    {"x": field, "y": field or None, "range": {"x": [a, b], "y": [c, d]}}
    {"x": field, "y": field, "lasso": [[x, y], ...]}

``y`` is None for a selection made on a field histogram (only ``x`` matters).
"""

import numpy as np
from vtkmodules.util import numpy_support
from vtkmodules.util.vtkAlgorithm import VTKPythonAlgorithmBase
from vtkmodules.vtkCommonDataModel import vtkUnstructuredGrid

from e3sm_siteview.data_models import selection_fields

SELECTION_ARRAY = "__field_matrix_selection__"


def normalize_polygon(points):
    """Lasso points [[x, y], ...] without repeated consecutive points nor
    the closing point (plotly reports a moved lasso closed, then appends
    one more closing point each time the server draws it back)"""
    polygon = []
    for x, y in points:
        point = [float(x), float(y)]
        if not polygon or point != polygon[-1]:
            polygon.append(point)
    while len(polygon) > 1 and polygon[-1] == polygon[0]:
        polygon.pop()
    return polygon


def points_in_polygon(x, y, polygon):
    """Mask of the (x, y) points inside the polygon [[x, y], ...] (even-odd)"""
    px, py = np.asarray(polygon, dtype=float).reshape(-1, 2).T
    inside = np.zeros(np.shape(x), dtype=bool)
    if px.size < 3:
        return inside
    j = px.size - 1
    for i in range(px.size):
        crosses = (py[i] > y) != (py[j] > y)
        with np.errstate(divide="ignore", invalid="ignore"):
            x_at = (px[j] - px[i]) * (y - py[i]) / (py[j] - py[i]) + px[i]
        inside ^= crosses & (x < x_at)
        j = i
    return inside


def _in_range(values, bounds):
    lo, hi = sorted(float(v) for v in bounds)
    return (values >= lo) & (values <= hi)


def selection_mask(values, selection, size):
    """Mask of the ``size`` cells within the selection, ``values`` being the
    cell values by field name (a missing field selects nothing)"""
    mask = np.zeros(size, dtype=bool)
    fields = selection_fields(selection)
    if not fields or any(values.get(f) is None for f in fields):
        return mask

    x = np.asarray(values[selection["x"]], dtype=float).ravel()
    y_field = selection.get("y")
    y = np.asarray(values[y_field], dtype=float).ravel() if y_field else None

    if selection.get("lasso"):
        if y is None:
            # Histogram: the lasso horizontal extent
            xs = [p[0] for p in selection["lasso"]]
            mask = _in_range(x, (min(xs), max(xs)))
        else:
            mask = points_in_polygon(x, y, selection["lasso"])
    elif selection.get("range"):
        bounds = selection["range"]
        mask = _in_range(x, bounds["x"])
        if y is not None and bounds.get("y") is not None:
            mask &= _in_range(y, bounds["y"])
    return mask & np.isfinite(x) & (np.isfinite(y) if y is not None else True)


def _coords(selection):
    """(x values, y values) defining the selection region"""
    if selection.get("lasso"):
        points = np.asarray(normalize_polygon(selection["lasso"]), dtype=float)
        points = points.reshape(-1, 2)
        return points[:, 0], points[:, 1]
    bounds = selection.get("range") or {}
    return (
        np.asarray(bounds.get("x") or [], dtype=float),
        np.asarray(bounds.get("y") or [], dtype=float),
    )


def same_selection(a, b, tolerance=1e-3):
    """Whether the selections match within ``tolerance`` of their extent.

    Plotly emits back the selection drawn by the server rounded to the
    pixels, which must not be taken as a new selection.
    """
    if not a or not b:
        return a == b
    keys = ("x", "y")
    if any(a.get(k) != b.get(k) for k in keys) or bool(a.get("lasso")) != bool(
        b.get("lasso")
    ):
        return False
    for va, vb in zip(_coords(a), _coords(b), strict=True):
        if va.shape != vb.shape:
            return False
        if va.size:
            span = max(np.ptp(va), np.ptp(vb), np.finfo(float).tiny)
            if not np.allclose(va, vb, rtol=0, atol=tolerance * span):
                return False
    return True


class SelectionMask(VTKPythonAlgorithmBase):
    """Add the SELECTION_ARRAY cell array (1 when selected) to the grid"""

    def __init__(self):
        super().__init__(
            nInputPorts=1,
            nOutputPorts=1,
            inputType="vtkUnstructuredGrid",
            outputType="vtkUnstructuredGrid",
        )
        self._selection = None

    def SetSelection(self, selection):
        if selection != self._selection:
            self._selection = selection
            self.Modified()

    def GetSelection(self):
        return self._selection

    def RequestData(self, _request, in_info, out_info):
        input_grid = vtkUnstructuredGrid.GetData(in_info[0])
        output = vtkUnstructuredGrid.GetData(out_info)
        output.ShallowCopy(input_grid)

        cell_data = input_grid.GetCellData()
        values = {}
        for field in selection_fields(self._selection):
            array = cell_data.GetArray(field)
            if array is not None:
                values[field] = numpy_support.vtk_to_numpy(array)

        mask = selection_mask(
            values, self._selection, input_grid.GetNumberOfCells()
        ).astype(np.uint8)
        vtk_mask = numpy_support.numpy_to_vtk(mask, deep=True)
        vtk_mask.SetName(SELECTION_ARRAY)
        output.GetCellData().AddArray(vtk_mask)
        return 1
