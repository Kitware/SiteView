"""Field relationships: matrix of the 3D fields densities over the cells of
the columns, the selected cells being highlighted in the 3D view"""

import json

import numpy as np
from trame.app import TrameComponent
from trame.ui.html import DivLayout
from trame.widgets import html, plotly
from trame.widgets import vuetify4 as v4
from trame_client.encoders.numpy import encode
from vtkmodules.util import numpy_support

from e3sm_siteview.analysis import ANALYSIS_ID
from e3sm_siteview.analysis.field_matrix.figure import build_matrix_figure
from e3sm_siteview.analysis.field_matrix.selection import (
    normalize_polygon,
    same_selection,
    selection_mask,
)
from e3sm_siteview.components.controls import ChartExportMenu, ChartHint
from e3sm_siteview.io import EAMColumnVolume

NAME = "fieldMatrix"
BINS = [20, 40, 60, 100]
# Plotly modebar: only keep the selection tools
MODEBAR_REMOVE = [
    "zoom2d",
    "pan2d",
    "zoomIn2d",
    "zoomOut2d",
    "autoScale2d",
    "resetScale2d",
    "toImage",
]


def finite_values(arrays):
    """Values of the cells finite in every field"""
    if not arrays:
        return {}
    keep = np.logical_and.reduce([np.isfinite(a) for a in arrays.values()])
    return {field: a[keep] for field, a in arrays.items()}


def parse_selection(axes, select_range, lasso_points):
    """Selection of the plotly ``selected`` event (range or lassoPoints keyed
    by axis id), ``axes`` mapping "x2|y2" to its (x field, y field)"""
    data = lasso_points or select_range
    if not data:
        return None
    x_key = next((k for k in data if k.startswith("x")), None)
    y_key = next((k for k in data if k.startswith("y")), None)
    if x_key is None or y_key is None or f"{x_key}|{y_key}" not in axes:
        return None

    fx, fy = axes[f"{x_key}|{y_key}"]
    if lasso_points:
        points = normalize_polygon(zip(data[x_key], data[y_key], strict=False))
        return {"x": fx, "y": fy, "lasso": points} if len(points) > 2 else None
    bounds = {"x": [float(v) for v in data[x_key]]}
    if fy is not None:
        bounds["y"] = [float(v) for v in data[y_key]]
    return {"x": fx, "y": fy, "range": bounds}


class FieldMatrix(TrameComponent):
    def __init__(self, server, column_reader, _surface_reader=None):
        super().__init__(server)
        self._analysis_id = next(ANALYSIS_ID)
        self._subscriptions = []
        self._axes = {}

        # Cells of the columns, as the 3D view volume
        self.columns = column_reader
        self.volume = EAMColumnVolume()
        self.volume.SetInputConnection(0, self.ctx.mesh_algo.GetOutputPort())
        self.volume.SetInputConnection(1, self.columns.GetOutputPort())

        self._build_ui()
        self.bind_reactivity()

    @property
    def name(self):
        return self._analysis_id

    @property
    def controls(self):
        return self.ctx.setup.field_matrix

    def refresh_data(self):
        self._update()

    def _subscribe(self, obj, watch, callback, eager=False, sync=False):
        self._subscriptions.append(obj.watch(watch, callback, eager=eager, sync=sync))

    def bind_reactivity(self):
        self._subscribe(
            self.controls,
            ["fields", "bins", "log", "clip", "selection"],
            self._update,
            eager=True,
        )
        self._subscribe(self.ctx.setup.column, ["altitude_range"], self._update)
        self._subscribe(
            self.ctx.setup,
            ["time_value", "col_ids_str", "dark", "active_analysis"],
            self._update,
        )

    def unbind_reactivity(self):
        while self._subscriptions:
            self._subscriptions.pop()()

    def _cell_values(self, fields):
        self.volume.SetLevelRange(*self.ctx.setup.column.altitude_range)
        self.volume.Update()
        cell_data = self.volume.GetOutputDataObject(0).GetCellData()
        arrays = {}
        for field in fields:
            array = cell_data.GetArray(field)
            if array is None or array.GetNumberOfTuples() == 0:
                return {}
            arrays[field] = numpy_support.vtk_to_numpy(array).ravel()
        return finite_values(arrays)

    def _update(self, *_):
        # Only computed while shown
        if NAME not in self.ctx.setup.active_analysis:
            return

        controls = self.controls
        fields = list(controls.fields)
        values = self._cell_values(fields) if fields else {}
        if not values or next(iter(values.values())).size == 0:
            self._axes = {}
            controls.update(figure={}, n_cells=0, n_selected=0)
            return

        n_cells = next(iter(values.values())).size
        selection = controls.selection
        selected = None
        if selection:
            selected = selection_mask(values, selection, n_cells)

        units = {v.name: v.units for v in self.ctx.setup.variables_3d if v.units}
        fig, self._axes = build_matrix_figure(
            values,
            fields,
            bins=controls.bins,
            log=controls.log,
            clip=controls.clip,
            selected=selected,
            selection=selection,
            units=units,
            dark=self.ctx.setup.dark,
        )
        controls.update(
            figure=encode(fig.to_plotly_json()),
            n_cells=int(n_cells),
            n_selected=int(selected.sum()) if selected is not None else 0,
        )

    def on_select(self, select_range, lasso_points):
        # Clicks (no region) are not a selection, clear with a double click
        selection = parse_selection(self._axes, select_range, lasso_points)
        # Plotly may emit the selection drawn by the server back: skip it
        if selection is not None and not same_selection(
            selection, self.controls.selection
        ):
            self.controls.selection = selection

    def clear_selection(self):
        self.controls.selection = None

    def _build_ui(self):
        plotly.initialize(self.server)
        select = self.server.trigger_name(self.on_select)
        deselect = self.server.trigger_name(self.clear_selection)
        fm = "global.field_matrix"
        with DivLayout(self.server, self.name, classes="h-100") as self.ui:
            with (
                self.ctx.setup.provide_as("global"),
                html.Div(
                    style="position:absolute;top:0;left:0;width:100%;height:100%;",
                    classes="d-flex flex-column",
                ),
            ):
                with v4.VToolbar(
                    density="compact", classes="px-2 d-flex ga-2 sv-chart-toolbar"
                ):
                    v4.VIcon("mdi-chart-scatter-plot-hexbin", color="primary")
                    with v4.VSelect(
                        v_model=f"{fm}.fields",
                        items=(
                            "global.variables_3d.filter(v => v.selected).map(v => v.name)",
                        ),
                        multiple=True,
                        placeholder="Fields",
                        density="compact",
                        hide_details=True,
                        variant="flat",
                        classes="w-100",
                        style="min-width: 0;",
                    ):
                        # Compact summary of the (long) field names
                        with v4.Template(v_slot_selection="{ index }"):
                            html.Span(
                                f"{{{{ {fm}.fields.join(', ') }}}}",
                                v_if="index === 0",
                                classes="text-truncate",
                            )
                    with html.Div(classes="d-flex align-center ga-2"):
                        with v4.VChip(
                            v_if=f"{fm}.selection",
                            color="orange-darken-2",
                            size="small",
                            closable=True,
                            click_close=self.clear_selection,
                            v_tooltip_bottom="'Cells highlighted in the 3D view'",
                        ):
                            html.Span(
                                f"{{{{ {fm}.n_selected.toLocaleString() }}}}"
                                f" / {{{{ {fm}.n_cells.toLocaleString() }}}} cells"
                            )
                        with v4.VMenu(location="bottom end"):
                            with v4.Template(v_slot_activator="{ props }"):
                                v4.VBtn(
                                    f"{{{{ {fm}.bins }}}}",
                                    v_bind="props",
                                    v_tooltip_bottom="'Bins per field'",
                                    prepend_icon="mdi-grid",
                                    classes="rounded text-none",
                                    density="compact",
                                    variant="text",
                                )
                            with v4.VList(density="compact"):
                                v4.VListItem(
                                    v_for=f"b in {BINS}",
                                    key="b",
                                    title=("`${b} bins`",),
                                    active=(f"{fm}.bins === b",),
                                    click=f"{fm}.bins = b",
                                )
                        v4.VBtn(
                            icon="mdi-math-log",
                            v_tooltip_bottom=(
                                f"{fm}.log ? 'Linear density' : 'Log density'",
                            ),
                            color=(f"{fm}.log ? 'primary' : undefined",),
                            click=f"{fm}.log = !{fm}.log",
                            classes="rounded",
                            density="compact",
                        )
                        v4.VBtn(
                            icon="mdi-arrow-collapse-horizontal",
                            v_tooltip_bottom=(
                                f"{fm}.clip ? 'Show the extreme values'"
                                " : 'Exclude the extreme values (1st-99th percentile)'",
                            ),
                            color=(f"{fm}.clip ? 'primary' : undefined",),
                            click=f"{fm}.clip = !{fm}.clip",
                            classes="rounded",
                            density="compact",
                        )
                        ChartExportMenu(f"{self.name}_charts")

                with html.Div(
                    id=f"{self.name}_charts",
                    classes="flex-fill border-thin position-relative",
                    style="min-height: 0;",
                ) as container:
                    ChartHint(
                        "!global.variables_3d.some(v => v.selected)",
                        icon="mdi-cube-outline",
                        title="No 3D field loaded",
                        text="The matrix shows how the 3D fields relate over the cells.",
                        action="Choose fields",
                        click="global.active_page = 'fields'",
                    )
                    ChartHint(
                        (
                            "global.variables_3d.some(v => v.selected)"
                            f" && !{fm}.fields.length"
                        ),
                        icon="mdi-chart-scatter-plot-hexbin",
                        title="Choose fields above",
                        text=(
                            "Each field shows its histogram, each pair of fields"
                            " the density of the cells. Select a region of a plot"
                            " to highlight its cells in the 3D view."
                        ),
                    )
                    container.add_child(
                        f'<trame-plotly v-if="{fm}.figure.data" :key="global.dark"'
                        f' :data="{fm}.figure.data"'
                        f' :layout="utils.e3sm.plotlyLayout({fm}.figure.layout, global.dark)"'
                        ' :displayModeBar="true" :displaylogo="false"'
                        f" :modeBarButtonsToRemove='{json.dumps(MODEBAR_REMOVE)}'"
                        f" @selected=\"trigger('{select}', [$event?.range || null,"
                        ' $event?.lassoPoints || null])"'
                        f" @deselect=\"trigger('{deselect}')\""
                        ' style="position:absolute;inset:0;" />'
                    )
