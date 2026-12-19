"""Matrix of the fields relationships: 2D density heat maps below the
diagonal, each field histogram on the diagonal"""

import numpy as np
import plotly.graph_objects as go
from plotly.subplots import make_subplots

# Same orange as the 3D view highlight (FIND_DATA_COLOR)
SELECTION_COLOR = "rgb(255, 140, 0)"
SELECTION_FILL = "rgba(255, 140, 0, 0.6)"
# Single hue sequential density, low density stays close to the background
DENSITY_COLORSCALES = {
    "light": [
        [0, "#deebf7"],
        [0.35, "#9ecae1"],
        [0.7, "#3182bd"],
        [1, "#08306b"],
    ],
    "dark": [
        [0, "#16324f"],
        [0.35, "#2b6aa3"],
        [0.7, "#6baed6"],
        [1, "#deebf7"],
    ],
}
HISTOGRAM_COLORS = {"light": "#6b8fb8", "dark": "#5b86b5"}
# Axis titles longer than this are truncated (the diagonal shows the name)
MAX_TITLE_LENGTH = 28
# Percentiles bounding the axes when clipping the extreme values
CLIP_PERCENTILES = (1, 99)


def field_range(values, clip):
    """Axis range of a field, excluding the extreme values when clipping"""
    if clip:
        lo, hi = np.percentile(values, CLIP_PERCENTILES)
    else:
        lo, hi = values.min(), values.max()
    lo, hi = float(lo), float(hi)
    if lo >= hi:
        pad = abs(lo) * 0.01 or 0.5
        lo, hi = lo - pad, hi + pad
    return lo, hi


def axis_id(axis):
    """'x2' for the layout 'xaxis2'"""
    return axis.plotly_name.replace("axis", "")


def _label(field, units):
    unit = units.get(field)
    return f"{field} ({unit})" if unit else field


def _short(text):
    if len(text) <= MAX_TITLE_LENGTH:
        return text
    return text[: MAX_TITLE_LENGTH - 1] + "…"


def _log_ticks(max_count):
    """Colorbar ticks (log10 values) labeled as cell counts"""
    decades = range(int(np.floor(np.log10(max(max_count, 1)))) + 1)
    return [float(d) for d in decades], [f"{10**d:,}" for d in decades]


def _selection_shape(selection, subplots, max_counts):
    """layout.selections entry drawing the selection on its subplot"""
    fx, fy = selection.get("x"), selection.get("y")
    swap = False
    key = (fx, fy)
    if key not in subplots and (fy, fx) in subplots:
        key, swap = (fy, fx), True
    if key not in subplots:
        return None

    xref, yref = subplots[key]
    style = {"xref": xref, "yref": yref, "line": {"color": SELECTION_COLOR}}
    if selection.get("lasso"):
        points = [(p[1], p[0]) if swap else (p[0], p[1]) for p in selection["lasso"]]
        if fy is None:
            xs = [p[0] for p in points]
            return {
                **style,
                "type": "rect",
                "x0": min(xs),
                "x1": max(xs),
                "y0": 0,
                "y1": max_counts.get(fx, 1),
            }
        path = "M" + "L".join(f"{x},{y}" for x, y in points) + "Z"
        return {**style, "type": "path", "path": path}

    bounds = selection.get("range") or {}
    x_range, y_range = bounds.get("x"), bounds.get("y")
    if swap:
        x_range, y_range = y_range, x_range
    if x_range is None:
        return None
    if fy is None or y_range is None:
        y_range = (0, max_counts.get(fx, 1))
    return {
        **style,
        "type": "rect",
        "x0": x_range[0],
        "x1": x_range[1],
        "y0": y_range[0],
        "y1": y_range[1],
    }


def build_matrix_figure(
    values,
    fields,
    bins=40,
    log=True,
    clip=False,
    selected=None,
    selection=None,
    units=None,
    dark=False,
):
    """Plotly figure of the fields relationships.

    ``values`` are the cell values (same size and finite) by field and
    ``selected`` the mask of the selected cells (None when no selection).
    Returns the figure and the subplot axes ids by (x field, y field), y
    field being None for the histograms of the diagonal.
    """
    units = units or {}
    theme = "dark" if dark else "light"
    n = len(fields)
    n_cells = int(next(iter(values.values())).size) if values else 0
    ranges = {f: field_range(values[f], clip) for f in fields}
    has_selection = selected is not None and selected.any()

    fig = make_subplots(
        rows=n,
        cols=n,
        specs=[[{} if col <= row else None for col in range(n)] for row in range(n)],
        horizontal_spacing=0.12 / n if n > 1 else 0,
        vertical_spacing=0.12 / n if n > 1 else 0,
    )

    subplots = {}
    max_counts = {}
    max_density = 0
    for row, fy in enumerate(fields):
        for col, fx in enumerate(fields[: row + 1]):
            subplot = fig.get_subplot(row + 1, col + 1)
            xref, yref = axis_id(subplot.xaxis), axis_id(subplot.yaxis)
            cell = {"row": row + 1, "col": col + 1}
            x_title = _short(_label(fx, units)) if row == n - 1 else None
            fig.update_xaxes(
                range=ranges[fx],
                title_text=x_title,
                showticklabels=row == n - 1,
                fixedrange=True,
                **cell,
            )

            if col == row:
                # Histogram of the field
                subplots[(fx, None)] = (xref, yref)
                counts, edges = np.histogram(values[fx], bins=bins, range=ranges[fx])
                centers = (edges[:-1] + edges[1:]) / 2
                max_counts[fx] = int(counts.max()) if counts.size else 1
                percents = 100 * counts / max(n_cells, 1)
                fig.add_trace(
                    go.Bar(
                        x=centers,
                        y=counts,
                        width=np.diff(edges),
                        marker={"color": HISTOGRAM_COLORS[theme], "line_width": 0},
                        customdata=np.column_stack((edges[:-1], edges[1:], percents)),
                        hovertemplate=(
                            f"<b>{fx}</b>: [%{{customdata[0]:.4g}}, "
                            "%{customdata[1]:.4g}]<br>"
                            "<b>Cells</b>: %{y:,} (%{customdata[2]:.1f}%)"
                            "<extra></extra>"
                        ),
                    ),
                    **cell,
                )
                if has_selection:
                    sel_counts, _ = np.histogram(
                        values[fx][selected], bins=bins, range=ranges[fx]
                    )
                    fig.add_trace(
                        go.Bar(
                            x=centers,
                            y=sel_counts,
                            width=np.diff(edges),
                            marker={"color": SELECTION_COLOR, "line_width": 0},
                            hovertemplate="<b>Selected</b>: %{y:,}<extra></extra>",
                        ),
                        **cell,
                    )
                # Name of the field of this row and column
                fig.add_annotation(
                    text=f"<b>{_label(fx, units)}</b>",
                    xref=f"{xref} domain",
                    yref=f"{yref} domain",
                    x=0,
                    y=1,
                    xanchor="left",
                    yanchor="bottom",
                    showarrow=False,
                    font={"size": 11},
                )
                fig.update_yaxes(
                    title_text="cells" if n == 1 else None,
                    showticklabels=n == 1,
                    showgrid=False,
                    rangemode="tozero",
                    fixedrange=True,
                    **cell,
                )
                continue

            # Density of the (fx, fy) pair
            subplots[(fx, fy)] = (xref, yref)
            counts, x_edges, y_edges = np.histogram2d(
                values[fx], values[fy], bins=bins, range=(ranges[fx], ranges[fy])
            )
            counts = counts.T  # rows along y
            max_density = max(max_density, counts.max())
            density = counts.astype(float)
            if log:
                with np.errstate(divide="ignore"):
                    density = np.log10(density)
            density[counts == 0] = np.nan
            x_centers = (x_edges[:-1] + x_edges[1:]) / 2
            y_centers = (y_edges[:-1] + y_edges[1:]) / 2
            fig.add_trace(
                go.Heatmap(
                    x=x_centers,
                    y=y_centers,
                    z=density,
                    customdata=counts,
                    coloraxis="coloraxis",
                    hoverongaps=False,
                    hovertemplate=(
                        f"<b>{fx}</b>: %{{x:.4g}}<br><b>{fy}</b>: %{{y:.4g}}"
                        "<br><b>Cells</b>: %{customdata:,}<extra></extra>"
                    ),
                ),
                **cell,
            )
            if has_selection:
                sel_counts, _, _ = np.histogram2d(
                    values[fx][selected],
                    values[fy][selected],
                    bins=bins,
                    range=(ranges[fx], ranges[fy]),
                )
                fig.add_trace(
                    go.Heatmap(
                        x=x_centers,
                        y=y_centers,
                        z=np.where(sel_counts.T > 0, 1.0, np.nan),
                        colorscale=[[0, SELECTION_FILL], [1, SELECTION_FILL]],
                        showscale=False,
                        hoverinfo="skip",
                    ),
                    **cell,
                )
            fig.update_yaxes(
                range=ranges[fy],
                showticklabels=col == 0,
                fixedrange=True,
                **cell,
            )

    coloraxis = {
        "showscale": n > 1,
        "colorscale": DENSITY_COLORSCALES[theme],
        "colorbar": {"title": {"text": "cells", "side": "right"}, "thickness": 12},
    }
    if log:
        tickvals, ticktext = _log_ticks(max_density)
        coloraxis["cmin"] = 0
        coloraxis["cmax"] = max(float(np.log10(max(max_density, 1))), 1)
        coloraxis["colorbar"].update(tickvals=tickvals, ticktext=ticktext)
    else:
        coloraxis["cmin"] = 0
    if n > 1:
        # Colorbar in the empty upper triangle
        coloraxis["colorbar"].update(x=1, xanchor="right", y=1, yanchor="top", len=0.45)

    shapes = []
    if selection:
        shape = _selection_shape(selection, subplots, max_counts)
        if shape:
            shapes.append(shape)

    title = f"Field relationships ({n_cells:,} cells)"
    fig.update_layout(
        title={"text": title, "x": 0.5, "xanchor": "center", "font": {"size": 12}},
        coloraxis=coloraxis,
        showlegend=False,
        barmode="overlay",
        bargap=0,
        dragmode="select",
        selections=shapes,
        margin={"b": 50, "l": 50, "r": 10, "t": 40},
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        font={"size": 10},
        hoverlabel={"font": {"size": 11}},
    )
    axes = {f"{x}|{y}": [fx, fy] for (fx, fy), (x, y) in subplots.items()}
    return fig, axes
