import asyncio

import numpy as np
from trame.app import get_server
from vtkmodules.util import numpy_support

from e3sm_siteview.analysis.column_heatmap import HeatmapColormap


def vtk_array(values):
    return numpy_support.numpy_to_vtk(np.array(values, dtype=float), deep=True)


def test_heatmap_colormap():
    async def run():
        colormap = HeatmapColormap(get_server("test_heatmap_colormap"))
        # Plotly colorscale of the Viridis lookup table
        assert colormap.colorscale[0] == [0.0, "rgb(68,1,84)"]
        assert colormap.colorscale[-1] == [1.0, "rgb(253,231,37)"]

        # Range of the heat map values, fill values (NaN) ignored
        colormap.values = vtk_array([1, np.nan, 5])
        colormap.update_color_range()
        assert colormap.color_range == (1, 5)

        # Edited like the 3D view colormaps
        colormap.update(preset="Inferno", invert=True)
        await colormap.completion()
        assert colormap.colorscale[0][1] == "rgb(252,255,164)"

        # A custom range is kept with new values
        colormap.update(override_range=True, color_value_min="2", color_value_max="3")
        await colormap.completion()
        colormap.values = vtk_array([0, 10])
        colormap.update_color_range()
        assert colormap.color_range == (2, 3)

    asyncio.run(run())
