import numpy as np
import pytest
from vtkmodules.util import numpy_support
from vtkmodules.vtkCommonDataModel import vtkUnstructuredGrid

from e3sm_siteview.analysis.field_matrix.figure import (
    build_matrix_figure,
    field_range,
)
from e3sm_siteview.analysis.field_matrix.selection import (
    SELECTION_ARRAY,
    SelectionMask,
    normalize_polygon,
    points_in_polygon,
    same_selection,
    selection_mask,
)
from e3sm_siteview.analysis.field_matrix.view import finite_values, parse_selection

VALUES = {
    "T": np.array([0.0, 1.0, 2.0, 3.0, np.nan]),
    "Q": np.array([10.0, 11.0, 12.0, 13.0, 14.0]),
}


def test_points_in_polygon():
    square = [[0, 0], [2, 0], [2, 2], [0, 2]]
    x = np.array([1.0, 3.0, 0.5, -1.0])
    y = np.array([1.0, 1.0, 1.9, 1.0])
    assert points_in_polygon(x, y, square).tolist() == [True, False, True, False]
    # Not a polygon
    assert not points_in_polygon(x, y, [[0, 0], [1, 1]]).any()


def test_selection_mask_range():
    selection = {"x": "T", "y": "Q", "range": {"x": [3, 1], "y": [10, 12]}}
    assert selection_mask(VALUES, selection, 5).tolist() == [
        False,
        True,
        True,
        False,
        False,
    ]
    # Histogram selection: x only, nan never selected
    selection = {"x": "T", "y": None, "range": {"x": [-1, 10]}}
    assert selection_mask(VALUES, selection, 5).tolist() == [True] * 4 + [False]


def test_selection_mask_lasso():
    triangle = [[-1, 9], [5, 9], [-1, 15]]
    selection = {"x": "T", "y": "Q", "lasso": triangle}
    assert selection_mask(VALUES, selection, 5).tolist() == [
        True,
        True,
        False,
        False,
        False,
    ]
    # Lasso on a histogram: its horizontal extent
    selection = {"x": "Q", "y": None, "lasso": [[11, 0], [13, 5], [12, 9]]}
    assert selection_mask(VALUES, selection, 5).tolist() == [
        False,
        True,
        True,
        True,
        False,
    ]


@pytest.mark.parametrize(
    "selection",
    [None, {}, {"x": "PS", "y": None, "range": {"x": [0, 1]}}],
)
def test_selection_mask_empty(selection):
    assert not selection_mask(VALUES, selection, 5).any()


def test_selection_mask_filter():
    grid = vtkUnstructuredGrid()
    array = numpy_support.numpy_to_vtk(VALUES["Q"], deep=True)
    array.SetName("Q")
    grid.GetCellData().AddArray(array)
    # Cells without geometry are enough for the cell data
    grid.Allocate(5)
    for _ in range(5):
        grid.InsertNextCell(1, 1, [0])

    mask = SelectionMask()
    mask.SetInputDataObject(0, grid)
    mask.SetSelection({"x": "Q", "y": None, "range": {"x": [12, 20]}})
    mask.Update()
    output = mask.GetOutputDataObject(0)
    result = numpy_support.vtk_to_numpy(output.GetCellData().GetArray(SELECTION_ARRAY))
    assert result.tolist() == [0, 0, 1, 1, 1]
    # The input is left untouched
    assert grid.GetCellData().GetArray(SELECTION_ARRAY) is None


def test_finite_values():
    values = finite_values(VALUES)
    assert values["T"].tolist() == [0, 1, 2, 3]
    assert values["Q"].tolist() == [10, 11, 12, 13]


def test_field_range():
    values = np.arange(101, dtype=float)
    assert field_range(values, clip=False) == (0, 100)
    assert field_range(values, clip=True) == pytest.approx((1, 99))
    # Constant field
    lo, hi = field_range(np.full(4, 2.0), clip=False)
    assert lo < 2 < hi


def test_build_matrix_figure():
    rng = np.random.default_rng(0)
    values = {f: rng.normal(size=500) for f in ("T", "Q", "U")}
    selected = values["T"] > 0
    selection = {"x": "T", "y": "Q", "range": {"x": [0, 5], "y": [-5, 5]}}
    fig, axes = build_matrix_figure(
        values,
        ["T", "Q", "U"],
        bins=20,
        selected=selected,
        selection=selection,
        units={"T": "K"},
    )
    # Corner matrix: 3 histograms + 3 pairs, each with its selection overlay
    assert sorted(map(str, axes.values())) == sorted(
        map(
            str,
            [
                ["T", None],
                ["Q", None],
                ["U", None],
                ["T", "Q"],
                ["T", "U"],
                ["Q", "U"],
            ],
        )
    )
    types = [trace.type for trace in fig.data]
    assert types.count("bar") == 6
    assert types.count("heatmap") == 6
    # The selection is drawn on its subplot
    (shape,) = fig.layout.selections
    xref, yref = next(k.split("|") for k, v in axes.items() if v == ["T", "Q"])
    assert (shape.xref, shape.yref) == (xref, yref)
    assert fig.layout.xaxis.title.text is None
    # Histogram counts: all the cells
    assert sum(fig.data[0].y) == 500


def test_build_matrix_figure_mirrored_selection():
    values = {f: np.arange(10, dtype=float) for f in ("T", "Q")}
    # Selection made while the fields were in the other order
    selection = {"x": "Q", "y": "T", "range": {"x": [1, 2], "y": [3, 4]}}
    fig, _ = build_matrix_figure(values, ["T", "Q"], selection=selection)
    (shape,) = fig.layout.selections
    assert (shape.x0, shape.x1, shape.y0, shape.y1) == (3, 4, 1, 2)


def test_parse_selection():
    axes = {"x|y": ["T", None], "x2|y2": ["T", "Q"]}
    assert parse_selection(axes, {"x2": [0, 1], "y2": [2, 3]}, None) == {
        "x": "T",
        "y": "Q",
        "range": {"x": [0, 1], "y": [2, 3]},
    }
    assert parse_selection(axes, {"x": [0, 1], "y": [2, 3]}, None) == {
        "x": "T",
        "y": None,
        "range": {"x": [0, 1]},
    }
    lasso = {"x2": [0, 1, 1], "y2": [0, 0, 1]}
    assert parse_selection(axes, None, lasso) == {
        "x": "T",
        "y": "Q",
        "lasso": [[0, 0], [1, 0], [1, 1]],
    }
    # Click (no region) or unknown subplot
    assert parse_selection(axes, None, None) is None
    assert parse_selection(axes, {"x3": [0, 1], "y3": [0, 1]}, None) is None


def test_same_selection():
    box = {"x": "T", "y": "Q", "range": {"x": [1.2, 2.2], "y": [1.5, 2.5]}}
    # As emitted back by plotly once drawn by the server
    echo = {
        "x": "T",
        "y": "Q",
        "range": {"x": [1.19998, 2.20002], "y": [1.50007, 2.49996]},
    }
    assert same_selection(box, echo)
    moved = {"x": "T", "y": "Q", "range": {"x": [1.3, 2.2], "y": [1.5, 2.5]}}
    assert not same_selection(box, moved)
    assert not same_selection(box, {**box, "y": "U"})
    assert not same_selection(box, None)
    assert same_selection(None, None)

    lasso = {"x": "T", "y": "Q", "lasso": [[0, 0], [1, 0], [1, 1]]}
    assert same_selection(lasso, {**lasso, "lasso": [[0, 0], [1, 0.0001], [1, 1]]})
    assert not same_selection(
        lasso, {**lasso, "lasso": [[0, 0], [1, 0], [1, 1], [0, 1]]}
    )
    assert not same_selection(lasso, box)

    # Tiny values (e.g. cloud mixing ratios)
    tiny = {"x": "T", "y": None, "range": {"x": [1e-30, 2e-30]}}
    assert same_selection(tiny, {**tiny, "range": {"x": [1.0000001e-30, 2e-30]}})
    assert not same_selection(tiny, {**tiny, "range": {"x": [1.5e-30, 2e-30]}})


def test_normalize_polygon():
    assert normalize_polygon([[0, 0], [1, 0], [1, 0], [1, 1], [0, 0], [0, 0]]) == [
        [0, 0],
        [1, 0],
        [1, 1],
    ]


def test_moved_lasso_echo():
    """A moved lasso is reported closed, then grows by a closing point each
    time the server draws it back: it must be the same selection."""
    axes = {"x|y": ["T", "Q"]}
    xs, ys = [1.4, 2.7, 2.4], [1.1, 1.2, 2.5]
    moved = parse_selection(axes, None, {"x": [*xs, 1.4], "y": [*ys, 1.1]})
    assert moved["lasso"] == [[1.4, 1.1], [2.7, 1.2], [2.4, 2.5]]
    for n_closing in (2, 3):
        echo = parse_selection(
            axes, None, {"x": xs + [1.4] * n_closing, "y": ys + [1.1] * n_closing}
        )
        assert same_selection(moved, echo)
    # Selections saved before the normalization
    assert same_selection(moved, {**moved, "lasso": [*moved["lasso"], [1.4, 1.1]]})
