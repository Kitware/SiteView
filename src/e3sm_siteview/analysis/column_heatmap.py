import json

import numpy as np
import plotly.graph_objects as go
from trame.app import TrameComponent
from trame.app.dataclass import Sync, watch
from trame.dataclasses.colormaps import ColormapConfig
from trame.ui.html import DivLayout
from trame.widgets import colormaps, dataclass, html, plotly
from trame.widgets import vuetify4 as v4
from trame_client.encoders.numpy import encode
from vtkmodules.util import numpy_support
from vtkmodules.vtkRenderingCore import vtkPolyDataMapper

from e3sm_siteview.analysis import ANALYSIS_ID, register_analysis
from e3sm_siteview.components.controls import ChartExportMenu, ChartHint
from e3sm_siteview.data_models import ColumnHeatMaps, time_dates
from e3sm_siteview.io import EAMColumnSource

NAME = "columnHeatMap"


class HeatmapColormap(ColormapConfig):
    """Colormap of a heat map field, edited like the 3D view ones.

    ColormapConfig colors VTK mappers: an off screen one holds its lookup
    table, given to plotly as a colorscale.
    """

    colorscale = Sync(list, list)

    def __init__(self, server):
        self.values = None  # vtkDataArray of the heat map, for the data range
        self.mapper = vtkPolyDataMapper()
        super().__init__(
            server,
            mapper=self.mapper,
            data_array_fn=lambda: self.values,
            preset="Viridis",
        )

    @watch("mapper_change", sync=True)
    def _on_mapper_change(self, _):
        # sync: sent along with its color_range
        rgba = numpy_support.vtk_to_numpy(self.mapper.GetLookupTable().GetTable())
        self.colorscale = [
            [i / (len(rgba) - 1), f"rgb({r},{g},{b})"]
            for i, (r, g, b) in enumerate(rgba[:, :3])
        ]


class ColumnHeatMap(TrameComponent):
    def __init__(self, server, column_reader, surface_reader=None):
        super().__init__(server)
        self._analysis_id = next(ANALYSIS_ID)
        self._subscriptions = []
        self._colormaps = {}  # field => HeatmapColormap, kept when hidden
        self.heatmaps = ColumnHeatMaps(server)

        self.columns = column_reader
        self.surface_reader = surface_reader
        self.single_column_reader = EAMColumnSource()
        self.single_column_reader.SetDataFileName(self.columns.GetDataFileName())

        self._select_center_column()

        self._build_ui()
        self.bind_reactivity()
        self._compute_heatmap()

    @property
    def name(self):
        return self._analysis_id

    def _subscribe(self, obj, watch, callback, eager=False, sync=False):
        self._subscriptions.append(obj.watch(watch, callback, eager=eager, sync=sync))

    def bind_reactivity(self):
        self._subscribe(
            self.ctx.setup.surface_chart,
            ["color_by", "column", "extra_fields"],
            self._compute_heatmap,
        )
        self._subscribe(
            self.ctx.setup.column, ["altitude_range"], self._compute_heatmap
        )
        self._subscribe(self.ctx.setup, ["col_ids_str"], self._select_center_column)
        self._subscribe(self.ctx.setup, ["time_range"], self._compute_heatmap)

    def unbind_reactivity(self):
        while self._subscriptions:
            self._subscriptions.pop()()

    def _select_center_column(self, *_):
        # The column closest to the region center comes first
        col_ids = json.loads(self.ctx.setup.col_ids_str)
        self.ctx.setup.surface_chart.column = col_ids[0] if col_ids else None

    def _time_labels(self):
        tdim = self.single_column_reader.GetDimensions().get("time")
        if tdim is None:
            return [0]

        return time_dates(tdim) or list(range(tdim.size))

    def refresh_data(self):
        self._compute_heatmap()

    def _compute_heatmap(self, *_):
        primary = self.ctx.setup.surface_chart.color_by
        col_id = self.ctx.setup.surface_chart.column
        altitude_range = self.ctx.setup.column.altitude_range

        fields = [primary] if primary else []
        for field in self.ctx.setup.surface_chart.extra_fields:
            if field not in fields:
                fields.append(field)

        if not fields or col_id is None:
            self.heatmaps.results = []
            return

        col = self.single_column_reader
        col.SetColumnIds(json.dumps([col_id]))
        select_arrays = col.GetProfileVariables()

        select_arrays.DisableAllArrays()
        for field in fields:
            select_arrays.EnableArray(field)

        start, end = self.ctx.setup.time_range
        time_labels = self._time_labels()[start : end + 1]
        series = {field: [] for field in fields}
        levels = None
        for t in range(start, end + 1):
            col.SetSlicing(json.dumps({"time": t}))
            col.Update()
            table = col.GetOutputDataObject(0)
            for field in fields:
                array = table.GetColumnByName(field)
                profile = numpy_support.vtk_to_numpy(array)[0]  # (n_lev,)
                series[field].append(profile[altitude_range[0] : altitude_range[1]])

            if levels is None:
                levels = table.field_data["lev"][0][
                    altitude_range[0] : altitude_range[1]
                ]

        # Only label a handful of time steps to keep the axis readable
        tick_step = max(1, len(time_labels) // 6)
        tick_vals = time_labels[::tick_step]
        tick_text = [str(v).replace(" ", "<br>") for v in tick_vals]

        col_label = next(
            (
                item["title"]
                for item in self.ctx.setup.col_items
                if item["value"] == col_id
            ),
            str(col_id),
        )

        results = []
        for field in fields:
            values = np.array(series[field]).T  # (level, time)
            if field not in self._colormaps:
                self._colormaps[field] = HeatmapColormap(self.server)
            colormap = self._colormaps[field]
            colormap.values = numpy_support.numpy_to_vtk(values.ravel(), deep=True)
            colormap.update_color_range()

            fig = go.Figure(
                data=go.Heatmap(
                    z=values,
                    x=time_labels,
                    y=levels,
                    showscale=False,  # colormaps.VerticalScalarBar instead
                    hovertemplate=(
                        f"time: %{{x}}<br>lev: %{{y}}<br>{field}: %{{z}}<extra></extra>"
                    ),
                )
            )
            fig.update_layout(
                title={"text": f"{field} ({col_label})", "x": 0.5, "xanchor": "center"},
                xaxis={
                    "title": "time",
                    "side": "bottom",
                    "type": "category",
                    "tickmode": "array",
                    "tickvals": tick_vals,
                    "ticktext": tick_text,
                    "tickangle": 0,
                },
                yaxis={"autorange": "reversed"},
                showlegend=False,
                margin={"b": 60, "l": 0, "r": 0, "t": 30},
            )
            results.append(
                {
                    "field": field,
                    "removable": field != primary,
                    "colormap": colormap._id,
                    **encode(fig.to_plotly_json()),
                }
            )

        self.heatmaps.results = results

    def add_field(self, field):
        extra_fields = self.ctx.setup.surface_chart.extra_fields
        if field != self.ctx.setup.surface_chart.color_by and field not in extra_fields:
            self.ctx.setup.surface_chart.extra_fields = [*extra_fields, field]

    def remove_field(self, field):
        self.ctx.setup.surface_chart.extra_fields = [
            f for f in self.ctx.setup.surface_chart.extra_fields if f != field
        ]

    def shift_col_id(self, delta):
        all_ids = json.loads(self.ctx.setup.col_ids_str)
        if not all_ids:
            return

        current_col_id = self.ctx.setup.surface_chart.column
        if current_col_id in all_ids:
            i = all_ids.index(current_col_id)
            target_idx = min(max(0, i + delta), len(all_ids) - 1)
            self.ctx.setup.surface_chart.column = all_ids[target_idx]
            return

        self.ctx.setup.surface_chart.column = all_ids[0]

    def _build_ui(self):
        plotly.initialize(self.server)
        with DivLayout(self.server, self.name, classes="h-100") as self.ui:
            with (
                self.ctx.setup.provide_as("global"),
                self.heatmaps.provide_as("heatmaps"),
                html.Div(
                    style="position:absolute;top:0;left:0;width:100%;height:100%;",
                    classes="d-flex flex-column",
                ),
            ):
                with v4.VToolbar(
                    density="compact", classes="px-2 d-flex ga-2 sv-chart-toolbar"
                ):
                    v4.VIcon("mdi-timeline-clock-outline", color="primary")
                    v4.VSelect(
                        v_model="global.surface_chart.color_by",
                        items=(
                            "global.variables_3d.filter(v => v.selected).map(v => v.name)",
                        ),
                        density="compact",
                        hide_details=True,
                        variant="flat",
                        classes="w-100",
                    )
                    with html.Div(classes="d-flex ga-2"):
                        with v4.VMenu(location="bottom end"):
                            with v4.Template(v_slot_activator="{ props }"):
                                v4.VBtn(
                                    v_bind="props",
                                    icon="mdi-plus",
                                    classes="rounded",
                                    density="compact",
                                )
                            with v4.VList(density="compact", max_height="50vh"):
                                v4.VListItem(
                                    v_for=(
                                        "name in global.variables_3d.filter(v => v.selected).map(v => v.name)"
                                        ".filter(n => n !== global.surface_chart.color_by"
                                        " && !global.surface_chart.extra_fields.includes(n))"
                                    ),
                                    key="name",
                                    title=("name",),
                                    click=(self.add_field, "[name]"),
                                )

                        with v4.VMenu(location="bottom end"):
                            with v4.Template(v_slot_activator="{ props }"):
                                v4.VBtn(
                                    v_bind="props",
                                    icon="mdi-map-marker-outline",
                                    classes="rounded",
                                    density="compact",
                                )
                            with v4.VList(density="compact", max_height="50vh"):
                                v4.VListItem(
                                    v_for="item in global.col_items",
                                    key="item.value",
                                    title=("item.title",),
                                    active=(
                                        "item.value === global.surface_chart.column",
                                    ),
                                    click="global.surface_chart.column = item.value",
                                )
                        v4.VBtn(
                            icon="mdi-chevron-left",
                            click=(self.shift_col_id, "[-1]"),
                            classes="rounded",
                            density="compact",
                        )
                        v4.VBtn(
                            icon="mdi-chevron-right",
                            click=(self.shift_col_id, "[+1]"),
                            classes="rounded",
                            density="compact",
                        )
                        ChartExportMenu(f"{self.name}_charts", colorbars=True)

                with html.Div(
                    id=f"{self.name}_charts",
                    classes="flex-fill border-thin overflow-auto",
                ):
                    ChartHint(
                        "!global.surface_chart.color_by",
                        icon="mdi-cube-outline",
                        title="No 3D field loaded",
                        text="The heat map shows a column field over time.",
                        action="Choose fields",
                        click="global.active_page = 'fields'",
                    )
                    ChartHint(
                        "global.surface_chart.color_by && global.surface_chart.column == null",
                        icon="mdi-cursor-default-click-outline",
                        title="Click a column in the 3D view",
                        text=(
                            "With Probes on, click a column and choose"
                            " “Use for column heat map”, or pick one in the toolbar above."
                        ),
                        action="Change site",
                        click="global.active_page = 'site'",
                        action_if="!global.n_cols",
                    )
                    with v4.VCard(
                        v_for="(v, i) in heatmaps.results",
                        key="v.field",
                        variant="flat",
                        rounded=0,
                        classes="position-relative pa-2",
                        style=(
                            "`height: max(300px, 100% / ${heatmaps.results.length});`"
                            " + (i > 0 ? 'border-top: 1px solid rgba(var(--v-border-color), var(--v-border-opacity));' : '')",
                        ),
                    ):
                        with (
                            dataclass.Provider(
                                name="colormap", instance=("v.colormap",)
                            ),
                            html.Div(classes="d-flex h-100"),
                        ):
                            html.Div(classes="flex-fill overflow-hidden").add_child(
                                '<trame-plotly :key="global.dark"'
                                ' :data="v.data.map((d) => ({ ...d, colorscale: colormap.colorscale,'
                                ' zmin: colormap.color_range[0], zmax: colormap.color_range[1] }))"'
                                ' :layout="utils.e3sm.timeMarker(utils.e3sm.plotlyLayout(v.layout, global.dark),'
                                ' v.data[0].x[global.time_index - global.time_range[0]])"'
                                ' :displayModeBar="false" :displaylogo="false" />'
                            )
                            # Along the plot area: top and bottom margins of the layout
                            colormaps.VerticalScalarBar(
                                "colormap",
                                popup_location="start",
                                style="height: auto; margin: 30px 0 60px;",
                            )
                        v4.VBtn(
                            v_if="v.removable",
                            icon="mdi-close",
                            size="small",
                            variant="outlined",
                            classes="rounded",
                            density="compact",
                            style="position:absolute;top:6px;right:6px;z-index:1;",
                            click=(self.remove_field, "[v.field]"),
                        )


register_analysis(NAME, ColumnHeatMap)
