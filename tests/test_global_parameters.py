import json

import pytest
from conftest import N_TIME
from trame.app import get_server

from e3sm_siteview.constants import ZSCALE_MAX
from e3sm_siteview.data_models import GlobalParameters
from e3sm_siteview.io import EAMColumnSource, EAMMeshSource, EAMSurfaceSource


@pytest.fixture
def setup(request, connectivity_file, data_file):
    server = get_server(request.node.name, client_type="vue3")
    server.controller.update_color_range = lambda: None
    server.controller.render = lambda: None

    mesh = EAMMeshSource()
    mesh.SetFileName(str(connectivity_file))
    mesh.Update()
    server.context.mesh = mesh.GetOutputDataObject(0)

    params = GlobalParameters(server)
    columns = EAMColumnSource()
    columns.SetDataFileName(str(data_file))
    params.register_data_reader(columns)
    surface = EAMSurfaceSource()
    surface.SetDataFileName(str(data_file))
    params.register_surface_reader(surface)
    return params


def test_register_readers(setup):
    assert [v.name for v in setup.variables_3d] == ["T", "Q"]
    assert [v.name for v in setup.variables_2d] == ["PS"]
    assert setup.time_values == list(range(N_TIME))
    assert setup.time_labels == [
        "2008-07-20 00:00",
        "2008-07-20 06:00",
        "2008-07-20 12:00",
    ]


def test_apply_region(setup):
    # Cell centers are at 175E + 10 * i, 55N + 10 * j and col_id = 4 * j + i
    setup.apply_region(7.5, (185, 65, 0))
    col_ids = json.loads(setup.col_ids_str)
    # Neighbors are 10 degrees away
    assert col_ids == [5]
    setup.apply_region(10.5, (185, 65, 0))
    col_ids = json.loads(setup.col_ids_str)
    # Closest column first
    assert col_ids[0] == 5
    assert sorted(col_ids) == [1, 4, 5, 6, 9]
    assert setup.n_cols == 5
    assert setup.col_items[0] == {"title": "65.00°N, 175.00°W", "value": 5}


def test_apply_region_across_antimeridian(setup):
    # 195E expressed as -165 still finds the column
    setup.apply_region(0.1, (-165, 55, 0))
    assert json.loads(setup.col_ids_str) == [2]


def test_load_fields_color_by(setup):
    t, q = setup.variables_3d
    (ps,) = setup.variables_2d
    q.selected = True
    ps.selected = True
    setup.load_fields()
    assert setup.surface_chart.color_by == "Q"
    assert setup.hslice.color_by == "Q"
    assert setup.vslice.color_by == "Q"
    assert setup.surface.color_by == "PS"

    columns = next(iter(setup.readers))
    selection = columns.GetProfileVariables()
    assert selection.ArrayIsEnabled("Q")
    assert not selection.ArrayIsEnabled("T")

    # color_by keeps a still loaded field
    t.selected = True
    setup.load_fields()
    assert setup.surface_chart.color_by == "Q"

    # Each slice has its own color_by
    setup.hslice.color_by = "T"
    assert setup.surface_chart.color_by == "Q"
    assert setup.vslice.color_by == "Q"
    q.selected = False
    setup.load_fields()
    assert setup.surface_chart.color_by == "T"
    assert setup.hslice.color_by == "T"
    assert setup.vslice.color_by == "T"


def test_load_fields_without_selection(setup):
    setup.load_fields()
    assert setup.surface_chart.color_by == ""
    assert setup.hslice.color_by == ""
    assert setup.vslice.color_by == ""
    assert setup.surface.color_by == ""


def test_time_values_update(setup):
    setup.time_index = 2
    setup.time_values = [0, 1]
    assert setup.time_index_max == 1
    assert setup.time_range == [0, 1]
    assert setup.time_index == 1
    assert setup.time_value == 1
    setup.time_values = []
    assert setup.time_index_max == 0
    assert setup.time_value == 0


def test_time_crop(setup):
    setup.time_index = 2
    setup.time_crop = True
    setup.time_range = [0, 1]
    # The time step stays within the range
    assert setup.time_index == 1
    assert setup.time_value == 1
    # Showing all the time steps again
    setup.time_crop = False
    assert setup.time_range == [0, 2]


def test_zscale_fit_range(setup):
    zscale = setup.zscale
    zscale.fit_range(4000)
    assert zscale.scale_max == ZSCALE_MAX
    zscale.fit_range(4600)
    assert zscale.scale_max == 2 * ZSCALE_MAX
    zscale.fit_range(9500)
    assert zscale.scale_max == 4 * ZSCALE_MAX
    zscale.fit_range(8000)
    assert zscale.scale_max == 4 * ZSCALE_MAX
    zscale.fit_range(100)
    assert zscale.scale_max == ZSCALE_MAX


def test_settings_round_trip(setup):
    setup.time_index = 2
    setup.update(time_crop=True, time_range=[1, 2])
    setup.active_viz = ["cloud", "find_data"]
    setup.field_matrix.update(
        fields=["T", "Q"],
        bins=60,
        log=False,
        selection={"x": "T", "y": "Q", "range": {"x": [1, 2], "y": [3, 4]}},
    )
    setup.column.altitude_range = (1, 3)
    setup.hslice.color_by = "Q"
    setup.line_chart.update(fields=["T", "PS"], columns=[5, 6])
    # As read from a state file
    settings = json.loads(json.dumps(setup.get_settings()))

    setup.time_crop = False
    setup.time_index = 0
    setup.active_viz = []
    setup.field_matrix.update(fields=[], bins=40, log=True, selection=None)
    setup.column.altitude_range = (0, 3)
    setup.hslice.color_by = "T"
    setup.line_chart.update(fields=[], columns=[])

    setup.set_settings(settings)
    assert json.loads(json.dumps(setup.get_settings())) == settings
    # Watchers ran
    assert setup.time_value == 2


def test_set_settings_time_crop(setup):
    # The saved time step is outside of the current range
    setup.update(time_crop=True, time_range=[0, 0])
    setup.set_settings({"time_index": 2, "time_crop": True, "time_range": [1, 2]})
    assert setup.time_index == 2


def test_set_settings_keeps_missing(setup):
    setup.cloud.opacity = 0.25
    setup.set_settings({"time_index": 1, "line_chart": {"columns": [5]}})
    assert setup.time_index == 1
    assert setup.line_chart.columns == [5]
    assert setup.cloud.opacity == 0.25


def test_cloud_layers(setup):
    t, q = setup.variables_3d
    q.selected = True
    setup.load_fields()
    # Default cloud on the first loaded field, solid color
    assert [c["field"] for c in setup.cloud.layers] == ["Q"]
    assert not setup.cloud.layers[0]["color"]

    t.selected = True
    setup.load_fields()
    setup.add_cloud_layer()  # on the first loaded field
    assert [c["field"] for c in setup.cloud.layers] == ["Q", "T"]
    assert [c["id"] for c in setup.cloud.layers] == [0, 1]
    assert setup.cloud.layers[1]["mode"] == "above"
    assert setup.cloud.layers[1]["opacity"] == 0.5

    # Clouds of unloaded fields move to a loaded one
    q.selected = False
    setup.load_fields()
    assert [c["field"] for c in setup.cloud.layers] == ["T", "T"]

    setup.cloud.remove_layer(0)
    assert [c["id"] for c in setup.cloud.layers] == [1]
    setup.add_cloud_layer()
    assert [c["id"] for c in setup.cloud.layers] == [1, 2]


def test_set_settings_cloud_threshold(setup):
    # State file prior to the cloud layers
    setup.set_settings(
        {"cloud": {"threshold_by": "T", "threshold_value": 0.7, "opacity": 0.3}}
    )
    assert setup.cloud.layers == [
        {
            "id": 0,
            "field": "T",
            "mode": "above",
            "value": 0.7,
            "range": [0.25, 0.75],
            "opacity": 0.3,
            "color": False,
        }
    ]


def test_set_settings_volume(setup):
    # State file prior to the removal of the volume layer
    setup.set_settings(
        {
            "active_viz": ["volume", "hslice"],
            "volume": {"show": True, "color_by": "T"},
        }
    )
    assert setup.active_viz == ["hslice"]


def test_set_settings_histogram(setup):
    # State file prior to the replacement of the histogram layer
    setup.set_settings(
        {
            "active_viz": ["histogram", "cloud"],
            "histogram": {"show": True, "range": [0, 1]},
        }
    )
    assert setup.active_viz == ["cloud"]


def test_load_fields_field_matrix(setup):
    t, q = setup.variables_3d
    # A few loaded fields by default
    t.selected = True
    q.selected = True
    setup.load_fields()
    assert setup.field_matrix.fields == ["T", "Q"]

    # Fields no longer loaded are removed, with their selection
    setup.field_matrix.update(
        fields=["Q"], selection={"x": "T", "y": None, "range": {"x": [0, 1]}}
    )
    t.selected = False
    setup.load_fields()
    assert setup.field_matrix.fields == ["Q"]
    assert setup.field_matrix.selection is None
