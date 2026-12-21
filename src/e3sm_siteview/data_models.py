import asyncio
import json
import logging

import netCDF4
from trame.app import asynchronous, dataclass
from vtkmodules.util import numpy_support
from vtkmodules.vtkCommonCore import vtkIdList
from vtkmodules.vtkCommonDataModel import vtkStaticPointLocator
from vtkmodules.vtkCommonTransforms import vtkTransform
from vtkmodules.vtkFiltersCore import vtkAppendPolyData, vtkCellCenters
from vtkmodules.vtkFiltersGeneral import vtkTransformFilter

from e3sm_siteview.constants import FIELDS_METADATA, ZSCALE_MAX

logger = logging.getLogger(__name__)

# Fields of the field relationships matrix when none were chosen yet
FIELD_MATRIX_DEFAULT_FIELDS = 3


def selection_fields(selection):
    """Fields used by a field matrix selection"""
    if not selection:
        return []
    return [f for f in (selection.get("x"), selection.get("y")) if f]


def normalize_lon(lon):
    return (float(lon) + 180) % 360 - 180


def format_lat_lon(lon, lat):
    lon = normalize_lon(lon)
    lat = float(lat)
    return (
        f"{abs(lat):.2f}°{'N' if lat >= 0 else 'S'}, "
        f"{abs(lon):.2f}°{'E' if lon >= 0 else 'W'}"
    )


def time_dates(tdim):
    """Formatted dates for a time dimension, or None when not decodable."""
    if tdim is None or tdim.data is None or not tdim.units:
        return None
    try:
        dates = netCDF4.num2date(
            tdim.data, tdim.units, calendar=tdim.calendar or "standard"
        )
        return [d.strftime("%Y-%m-%d %H:%M") for d in dates]
    except (ValueError, TypeError):
        return None


class Variable(dataclass.StateDataModel):
    name = dataclass.Sync(str)
    selected = dataclass.Sync(bool, False)
    units = dataclass.Sync(str)
    description = dataclass.Sync(str)

    @dataclass.watch("name", sync=True, eager=True)
    def _on_name_change(self, name):
        tokens = name.split("_")
        for i in range(1, len(tokens) + 1):
            base_name = "_".join(tokens[:i])
            entry = FIELDS_METADATA.get(base_name)
            if entry:
                self.units = entry.get("units")
                self.description = entry.get("description")
                return

        logger.info("No metadata for field %s", name)

    @dataclass.watch("selected", sync=True)
    def _on_selected(self, _):
        self.server.controller.load_fields()


def cloud_layer(
    layer_id=0,
    field="",
    mode="above",
    value=0.5,
    value_range=(0.25, 0.75),
    opacity=0.5,
    color=False,
):
    """Cloud of the cells of ``field`` above/below ``value`` or between
    ``value_range`` (fractions of the field range), shown with its own
    opacity and either a solid color or colored by ``field``"""
    return {
        "id": layer_id,
        "field": field,
        "mode": mode,
        "value": value,
        "range": list(value_range),
        "opacity": opacity,
        "color": color,
    }


class CloudControls(dataclass.StateDataModel):
    show = dataclass.Sync(bool, True)
    # Independent clouds (see cloud_layer), the client edits the items in
    # place while the server replaces the list.
    layers = dataclass.Sync(
        list,
        lambda: [cloud_layer()],
        client_deep_reactive=True,
        type_checking=dataclass.TypeValidation.SKIP,
    )

    def add_layer(self, field=""):
        layer_id = max((layer["id"] for layer in self.layers), default=-1) + 1
        self.layers = [*self.layers, cloud_layer(layer_id, field)]

    def remove_layer(self, layer_id):
        self.layers = [layer for layer in self.layers if layer["id"] != layer_id]


class ColorByControls(dataclass.StateDataModel):
    show = dataclass.Sync(bool, True)
    color_by = dataclass.Sync(str)


class VSliceControls(dataclass.StateDataModel):
    show = dataclass.Sync(bool, True)
    color_by = dataclass.Sync(str)
    orientation = dataclass.Sync(int, 0)
    edges = dataclass.Sync(bool, True)


class HSliceControls(dataclass.StateDataModel):
    show = dataclass.Sync(bool, True)
    color_by = dataclass.Sync(str)
    altitude = dataclass.Sync(int, 0)
    edges = dataclass.Sync(bool, True)


class FindDataControls(dataclass.StateDataModel):
    show = dataclass.Sync(bool, True)
    formula = dataclass.Sync(str, "")
    error = dataclass.Sync(str, "")

    # Sync: an async reset would clear the error of the formula being applied
    @dataclass.watch("formula", sync=True)
    def _on_formula_change(self, _):
        self.error = ""


class FieldMatrixControls(dataclass.StateDataModel):
    """Density matrix of the relationships between 3D fields"""

    fields = dataclass.Sync(list[str], list)
    bins = dataclass.Sync(int, 40)
    log = dataclass.Sync(bool, True)  # log scale density
    clip = dataclass.Sync(bool, False)  # axes excluding the extreme values
    # Cells selected on a plot, highlighted in the 3D view (see
    # analysis.field_matrix.selection), None when nothing is selected
    selection = dataclass.Sync(dict, None, type_checking=dataclass.TypeValidation.SKIP)
    n_cells = dataclass.Sync(int, 0)
    n_selected = dataclass.Sync(int, 0)
    figure = dataclass.Sync(dict, dict)


class ColumnControls(dataclass.StateDataModel):
    show = dataclass.Sync(bool, True)
    altitude_range = dataclass.Sync(
        tuple[int, int], (0, 100), type_checking=dataclass.TypeValidation.SKIP
    )
    col_max_idx = dataclass.Sync(int, 0)
    levels = dataclass.Sync(list[float], list)  # pressure (hPa) per level index


class ZScaleControls(dataclass.StateDataModel):
    show = dataclass.Sync(bool, True)
    scale = dataclass.Sync(float, 500, type_checking=dataclass.TypeValidation.SKIP)
    scale_max = dataclass.Sync(
        float, ZSCALE_MAX, type_checking=dataclass.TypeValidation.SKIP
    )

    def fit_range(self, scale):
        """Double the slider range when the scale is close to its end, and
        halve it back (down to ZSCALE_DEFAULT_MAX) while in its lower quarter."""
        scale_max = self.scale_max
        if scale >= 0.9 * scale_max:
            scale_max *= 2
        while scale_max > ZSCALE_MAX and scale < 0.25 * scale_max:
            scale_max /= 2
        self.scale_max = scale_max


class ProbeInfo(dataclass.StateDataModel):
    # Hovered column (x, y are fractions of the view size from the top left)
    hover = dataclass.Sync(bool, False)
    hover_x = dataclass.Sync(float, 0, type_checking=dataclass.TypeValidation.SKIP)
    hover_y = dataclass.Sync(float, 0, type_checking=dataclass.TypeValidation.SKIP)
    hover_title = dataclass.Sync(str, "")
    hover_value = dataclass.Sync(str, "")
    # Clicked column: menu to use it in the charts
    menu = dataclass.Sync(bool, False)
    menu_x = dataclass.Sync(float, 0, type_checking=dataclass.TypeValidation.SKIP)
    menu_y = dataclass.Sync(float, 0, type_checking=dataclass.TypeValidation.SKIP)
    menu_title = dataclass.Sync(str, "")
    menu_col_id = dataclass.Sync(int, -1)


class CloudColormaps(dataclass.StateDataModel):
    """Colormap (ColormapConfig id) of each cloud layer id of a 3D view"""

    ids = dataclass.Sync(dict, dict, type_checking=dataclass.TypeValidation.SKIP)


class VisualizationAnalysis(dataclass.StateDataModel):
    panels = dataclass.Sync(dict[str, str], dict)


class DrappedChart(dataclass.StateDataModel):
    color_by = dataclass.Sync(str)
    column = dataclass.Sync(int, 0)
    extra_fields = dataclass.Sync(list[str], list)


class ColumnHeatMaps(dataclass.StateDataModel):
    """Heat maps of the DrappedChart fields, for one data file"""

    results = dataclass.Sync(list, list)


class CellTimeCharts(dataclass.StateDataModel):
    fields = dataclass.Sync(list[str], list)
    columns = dataclass.Sync(list[int], list)
    results = dataclass.Sync(list, list)


# Fields saved in the state files, the others derive from the data:
# GlobalParameters fields, then the fields of each of its controls
SETTINGS = (
    "time_index",
    "time_crop",
    "time_range",
    "active_analysis",
    "active_viz",
    "camera_focus",
    "show_tools",
)
CONTROLS_SETTINGS = {
    "cloud": ("show", "layers"),
    "surface": ("show", "color_by"),
    "vslice": ("show", "color_by", "orientation", "edges"),
    "hslice": ("show", "color_by", "altitude", "edges"),
    "find_data": ("show", "formula"),
    "column": ("show", "altitude_range"),
    "zscale": ("show", "scale", "scale_max"),
    "surface_chart": ("color_by", "column", "extra_fields"),
    "line_chart": ("fields", "columns"),
    "field_matrix": ("fields", "bins", "log", "clip", "selection"),
}
# Layers of the state files that were removed since
REMOVED_VIZ_LAYERS = ("volume", "histogram")


class GlobalParameters(dataclass.StateDataModel):
    # Data handling
    readers = dataclass.ServerOnly(set, set)
    surface_readers = dataclass.ServerOnly(set, set)
    variables_2d = dataclass.Sync(list[Variable], list, has_dataclass=True)
    variables_3d = dataclass.Sync(list[Variable], list, has_dataclass=True)
    # General workflow
    active_page = dataclass.Sync(str, "welcome")  # welcome, site, fields, viz
    data_loaded = dataclass.Sync(bool, False)
    dark = dataclass.Sync(bool, False)  # UI theme
    # Time
    time_values = dataclass.Sync(list[int], list)
    time_index = dataclass.Sync(int, 0)
    time_index_max = dataclass.Sync(int, 0)
    time_value = dataclass.Sync(int, 0)
    time_labels = dataclass.Sync(list[str], list)  # dates, empty if unknown
    time_animating = dataclass.Sync(bool, False)
    time_crop = dataclass.Sync(bool, False)  # show the time_range slider
    # [first, last] time steps of the charts and playback
    time_range = dataclass.Sync(list[int], lambda: [0, 0])
    # Columns selection
    radius_deg = dataclass.Sync(float, 1.0)
    center = dataclass.Sync(tuple[float, float, float], (0, 0, 0))
    col_ids_str = dataclass.Sync(str, "[]")
    col_items = dataclass.Sync(list, list)  # [{title: "lat, lon", value: col_id}]
    n_cols = dataclass.Sync(int, 0)
    # 3D Viz controls
    camera_focus = dataclass.Sync(str, "data")  # data, earth
    show_tools = dataclass.Sync(bool, True)  # floating tools over the 3D view

    active_viz = dataclass.Sync(list[str], ["cloud"])
    cloud = dataclass.Sync(CloudControls, has_dataclass=True)
    surface = dataclass.Sync(ColorByControls, has_dataclass=True)
    vslice = dataclass.Sync(VSliceControls, has_dataclass=True)
    hslice = dataclass.Sync(HSliceControls, has_dataclass=True)
    find_data = dataclass.Sync(FindDataControls, has_dataclass=True)
    column = dataclass.Sync(ColumnControls, has_dataclass=True)
    zscale = dataclass.Sync(ZScaleControls, has_dataclass=True)
    # Heatmap Chart controls
    surface_chart = dataclass.Sync(DrappedChart, has_dataclass=True)
    # Line chart controls
    line_chart = dataclass.Sync(CellTimeCharts, has_dataclass=True)
    # Field relationships controls
    field_matrix = dataclass.Sync(FieldMatrixControls, has_dataclass=True)
    # Analysis
    active_analysis = dataclass.Sync(list[str], ["viz"])
    available_analysis = dataclass.Sync(
        list,
        [
            ("viz", "mdi-earth", "3D view"),
            ("columnHeatMap", "mdi-view-grid-compact", "Column heat map"),
            ("cellTimeChart", "mdi-chart-line", "Cell time chart"),
            ("fieldMatrix", "mdi-chart-scatter-plot-hexbin", "Field relationships"),
        ],
    )

    def __init__(self, server, **defaults):
        super().__init__(server, **defaults)
        self.cloud = CloudControls(server)
        self.surface = ColorByControls(server)
        self.vslice = VSliceControls(server)
        self.hslice = HSliceControls(server)
        self.find_data = FindDataControls(server)
        self.column = ColumnControls(server)
        self.surface_chart = DrappedChart(server)
        self.line_chart = CellTimeCharts(server)
        self.field_matrix = FieldMatrixControls(server)
        self.zscale = ZScaleControls(server)

        self.ctrl.load_fields = self.load_fields

        # VTK pipeline to compute col_ids
        centers = vtkCellCenters()
        centers.SetInputData(self.ctx.mesh)
        centers.Update()

        transform = vtkTransform()
        transform.Translate(-360, 0, 0)
        translate = vtkTransformFilter(transform=transform)

        band_0_360 = centers.GetOutput()
        band_360_0 = translate(band_0_360)

        loop = vtkAppendPolyData()
        loop.AddInputData(band_0_360)
        loop.AddInputData(band_360_0)
        loop.Update()

        self.col_ids = vtkIdList()
        self.locator = vtkStaticPointLocator()
        self.locator.SetDataSet(loop.GetOutput())
        self.locator.BuildLocator()

    @property
    def ctrl(self):
        return self.server.controller

    @property
    def ctx(self):
        return self.server.context

    def get_settings(self):
        """User settings saved in the state files"""
        settings = {name: getattr(self, name) for name in SETTINGS}
        for name, fields in CONTROLS_SETTINGS.items():
            controls = getattr(self, name)
            settings[name] = {field: getattr(controls, field) for field in fields}
        return settings

    def set_settings(self, settings):
        """Apply get_settings() content, missing settings are left unchanged"""
        settings = self._migrate_removed_layers(settings)
        self.update(**{k: v for k, v in settings.items() if k in SETTINGS})
        for name, fields in CONTROLS_SETTINGS.items():
            values = settings.get(name, {})
            if name == "cloud":
                values = self._migrate_cloud_settings(values)
            getattr(self, name).update(
                **{k: v for k, v in values.items() if k in fields}
            )

    @staticmethod
    def _migrate_removed_layers(settings):
        """Layers of the state files prior to their removal"""
        if "active_viz" not in settings:
            return settings
        active_viz = [v for v in settings["active_viz"] if v not in REMOVED_VIZ_LAYERS]
        return {**settings, "active_viz": active_viz}

    @staticmethod
    def _migrate_cloud_settings(values):
        """Single threshold of the state files prior to the cloud layers"""
        if "threshold_by" not in values or "layers" in values:
            return values
        layer = cloud_layer(
            field=values.get("threshold_by") or "",
            value=values.get("threshold_value", 0.5),
            opacity=values.get("opacity", 0.5),
        )
        return {**values, "layers": [layer]}

    @dataclass.watch("time_values", sync=True)
    def _on_time_values(self, values):
        self.time_index_max = max(len(values) - 1, 0)
        self.time_range = [0, self.time_index_max]
        self.time_index = min(self.time_index, self.time_index_max)
        self.time_value = values[self.time_index] if values else 0

    @dataclass.watch("time_index", sync=True)
    def _on_time_index(self, time_index):
        if time_index < len(self.time_values):
            self.time_value = self.time_values[time_index]

    @dataclass.watch("time_crop", sync=True)
    def _on_time_crop(self, time_crop):
        if not time_crop:
            self.time_range = [0, self.time_index_max]

    @dataclass.watch("time_range", sync=True)
    def _on_time_range(self, time_range):
        start, end = time_range
        self.time_index = min(max(self.time_index, start), end)

    @dataclass.watch("time_animating")
    def _on_animation(self, time_animating):
        if time_animating:
            asynchronous.create_task(self._animate())

    @dataclass.watch("radius_deg", "center")
    def apply_region(self, radius_deg, center):
        self.locator.FindPointsWithinRadius(radius_deg, center, self.col_ids)
        self.col_ids.Sort()
        dataset = self.locator.GetDataSet()
        col_id = numpy_support.vtk_to_numpy(dataset.GetPointData().GetArray("col_id"))
        points = numpy_support.vtk_to_numpy(dataset.GetPoints().GetData())
        point_ids = [
            self.col_ids.GetId(i) for i in range(self.col_ids.GetNumberOfIds())
        ]
        # Order by (lat, lon) with the column closest to the center first
        point_ids.sort(key=lambda pid: (points[pid][1], normalize_lon(points[pid][0])))
        center_id = self.locator.FindClosestPoint(center)
        if center_id in point_ids:
            point_ids.remove(center_id)
            point_ids.insert(0, center_id)
        selected_ids = [int(col_id[pid]) for pid in point_ids]
        self.col_items = [
            {"title": format_lat_lon(*points[pid][:2]), "value": int(col_id[pid])}
            for pid in point_ids
        ]
        self.col_ids_str = json.dumps(selected_ids)
        self.n_cols = len(selected_ids)

    async def _animate(self):
        while self.time_animating:
            await asyncio.sleep(0.1)
            start, end = self.time_range
            if self.time_index < end:
                self.time_index += 1
            else:
                self.time_index = start

    def register_data_reader(self, reader):
        if len(self.readers) == 0:
            selection = reader.GetProfileVariables()
            names = [
                selection.GetArrayName(i) for i in range(selection.GetNumberOfArrays())
            ]
            self.variables_3d = [Variable(self.server, name=str(n)) for n in names]
            tdim = reader.GetDimensions().get("time")
            n_time = tdim.size if tdim is not None else 1
            self.time_labels = time_dates(tdim) or []
            self.time_values = list(range(n_time))

            if names:
                for controls in self.colored_3d_controls:
                    controls.color_by = names[0]

        self.readers.add(reader)

    def register_surface_reader(self, reader):
        if len(self.surface_readers) == 0:
            selection = reader.GetProfileVariables()
            names = [
                selection.GetArrayName(i) for i in range(selection.GetNumberOfArrays())
            ]
            self.variables_2d = [Variable(self.server, name=str(n)) for n in names]

        reader.SetSlicing(json.dumps({"time": self.time_value}))
        reader.SetColumnIds(self.col_ids_str)
        self.surface_readers.add(reader)

    @property
    def colored_3d_controls(self):
        """Controls colored by their own 3D field (slices and heat map)"""
        return (self.hslice, self.vslice, self.surface_chart)

    def add_cloud_layer(self):
        selected = [f.name for f in self.variables_3d if f.selected]
        self.cloud.add_layer(selected[0] if selected else "")

    @property
    def all_readers(self):
        return self.readers | self.surface_readers

    @staticmethod
    def _enable_selected(readers, variables):
        selected = [f.name for f in variables if f.selected]
        for reader in readers:
            array_selection = reader.GetProfileVariables()
            array_selection.DisableAllArrays()
            for name in selected:
                array_selection.EnableArray(name)

    def load_fields(self):
        # Keep each reader to its own variables: EnableArray() on an unknown
        # name would add it to the reader's selection.
        self._enable_selected(self.surface_readers, self.variables_2d)
        self._enable_selected(self.readers, self.variables_3d)

        # Color by loaded fields only
        for controls, variables in (
            (self.surface, self.variables_2d),
            *((c, self.variables_3d) for c in self.colored_3d_controls),
        ):
            selected = [f.name for f in variables if f.selected]
            if controls.color_by not in selected:
                controls.color_by = selected[0] if selected else ""

        # Field relationships of loaded fields only, topped up to a few
        selected = [f.name for f in self.variables_3d if f.selected]
        fields = [f for f in self.field_matrix.fields if f in selected]
        extra = [f for f in selected if f not in fields]
        n_extra = max(FIELD_MATRIX_DEFAULT_FIELDS - len(fields), 0)
        self.field_matrix.fields = fields + extra[:n_extra]
        if any(
            f not in selected for f in selection_fields(self.field_matrix.selection)
        ):
            self.field_matrix.selection = None

        # Clouds of loaded fields only
        default = selected[0] if selected else ""
        self.cloud.layers = [
            layer if layer["field"] in selected else {**layer, "field": default}
            for layer in self.cloud.layers
        ]

    @dataclass.watch("time_value", sync=True)
    def update_reader_time(self, time_value):
        slice_desc = json.dumps({"time": time_value})
        for reader in self.all_readers:
            reader.SetSlicing(slice_desc)
        self.ctrl.update_color_range()
        self.ctrl.render()

    @dataclass.watch("col_ids_str")
    def update_reader_col_ids(self, col_ids_str):
        for reader in self.all_readers:
            reader.SetColumnIds(col_ids_str)
