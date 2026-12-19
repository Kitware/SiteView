"""VTK scene of the 3D view"""

import math
from types import SimpleNamespace

from trame.dataclasses.colormaps import ColormapConfig
from vtkmodules.vtkCommonDataModel import vtkDataObject, vtkPlane
from vtkmodules.vtkCommonMath import vtkMatrix4x4
from vtkmodules.vtkCommonTransforms import vtkTransform
from vtkmodules.vtkFiltersCore import (
    vtk3DLinearGridCrinkleExtractor,
    vtkAppendPolyData,
    vtkArrayCalculator,
    vtkPolyDataToUnstructuredGrid,
    vtkThreshold,
)
from vtkmodules.vtkFiltersGeneral import vtkCleanUnstructuredGrid
from vtkmodules.vtkFiltersSources import (
    vtkConeSource,
    vtkCylinderSource,
    vtkSphereSource,
    vtkTexturedSphereSource,
)
from vtkmodules.vtkInteractionWidgets import vtkOrientationMarkerWidget
from vtkmodules.vtkIOImage import vtkJPEGReader
from vtkmodules.vtkIOXML import vtkXMLPolyDataReader
from vtkmodules.vtkRenderingCore import (
    vtkActor,
    vtkAssembly,
    vtkBillboardTextActor3D,
    vtkCellPicker,
    vtkDataSetMapper,
    vtkRenderer,
    vtkRenderWindow,
    vtkRenderWindowInteractor,
    vtkTexture,
)

from e3sm_siteview.analysis.field_matrix.selection import (
    SELECTION_ARRAY,
    SelectionMask,
)
from e3sm_siteview.analysis.viz3d.camera import (
    CAMERA,
    create_north_up_interactor_style,
)
from e3sm_siteview.analysis.viz3d.constants import (
    COLUMN_MARKER_AMBIENT,
    COLUMN_MARKER_AREA_FRACTION,
    COLUMN_MARKER_SPHERE_SCALE,
    FIND_DATA_ARRAY,
    FIND_DATA_COLOR,
    SITE_MARKER_EARTH_RADIUS,
    SITE_MARKER_HEIGHT,
    SITE_MARKER_MIN_RADIUS,
    VIEW_THEMES,
)
from e3sm_siteview.io import (
    CONTINENT_PATH,
    EARTH_RADIUS,
    EARTH_TEXTURE_PATH,
    EAMColumnMarkers,
    EAMGridLines,
    EAMLevelCylinder,
    EAMProject,
)


class SceneMixin:
    """VTK pipelines, actors and render-time syncs of the 3D view"""

    def _proj(self):
        proj = EAMProject()
        proj.SetProjection(3)  # spherical
        self._projections.append(proj)
        return proj

    @staticmethod
    def _cell_array(algo, field):
        """Cell array of the algo output, None (not VTKNoneArray) when missing
        or empty (e.g. slice outside of the data) so that the colormap keeps
        its range"""
        if not field:
            return None
        algo.Update()
        array = algo.GetOutputDataObject(0).GetCellData().GetArray(field)
        if array is None or array.GetNumberOfTuples() == 0:
            return None
        return array

    def get_hslice_data_array(self):
        return self._cell_array(self.horizontal_slice, self.ctx.setup.hslice.color_by)

    def get_vslice_data_array(self):
        return self._cell_array(self.slice_v_cutter, self.ctx.setup.vslice.color_by)

    def get_surface_data_array(self):
        if self.surface_reader is None:
            return None
        return self._cell_array(self.surface, self.ctx.setup.surface.color_by)

    def _setup_vtk(self):
        self._setup_render_window()
        self._add_data_bounds()
        self._add_slices()
        self._add_find_data()
        self._add_field_selection()
        self._add_surface()
        self._add_level_cylinder()
        self._add_column_markers()
        self._add_probe_picker()  # before the cloud layers, picked as well
        self._add_cloud()
        self._add_earth()
        self._add_orientation_marker()
        self._reset_camera()

    def _setup_render_window(self):
        renderer = vtkRenderer(active_camera=CAMERA, gradient_background=True)
        renderWindow = vtkRenderWindow()
        renderWindow.AddRenderer(renderer)
        renderWindow.OffScreenRenderingOn()

        renderWindowInteractor = vtkRenderWindowInteractor()
        renderWindowInteractor.SetRenderWindow(renderWindow)
        self.interactor_style = create_north_up_interactor_style(
            self._rotation_center,
            on_hover=self._on_probe_hover,
            on_click=self._on_probe_click,
        )
        renderWindowInteractor.SetInteractorStyle(self.interactor_style)

        self.render_window = renderWindow
        self.interactor = renderWindowInteractor
        self.renderer = renderer

    def _add_data_bounds(self):
        # Projected columns, framed by the camera when focusing on the data
        self.data_bounds_proj = self._proj()
        self.clean_volume >> self.data_bounds_proj

    def data_bounds(self):
        self.data_bounds_proj.Update()
        return self.data_bounds_proj.GetOutputDataObject(0).GetBounds()

    def _add_slices(self):
        # HSlice
        self.slice_h_mapper = vtkDataSetMapper()
        self.slice_h_mapper.ScalarVisibilityOn()
        self.slice_h_mapper.SetColorModeToMapScalars()
        self.slice_h_mapper.SetScalarModeToUseCellFieldData()
        self.slice_h_actor = vtkActor(
            mapper=self.slice_h_mapper,
            force_opaque=1,
        )
        self.slice_h_actor.property.edge_visibility = 1
        self.renderer.AddActor(self.slice_h_actor)
        (
            self.horizontal_slice
            >> vtkCleanUnstructuredGrid()
            >> self._proj()
            >> self.slice_h_mapper
        )
        self.hslice_colormap_config.register_mapper(self.slice_h_mapper)

        # VSlice
        self.slice_v_plane = vtkPlane(normal=(1, 0, 0))
        # self.slice_v_cutter = vtkCutter(cut_function=self.slice_v_plane)
        self.slice_v_cutter = vtk3DLinearGridCrinkleExtractor(
            implicit_function=self.slice_v_plane
        )
        self.slice_v_cutter.CopyCellDataOn()
        self.slice_v_mapper = vtkDataSetMapper()
        self.slice_v_mapper.ScalarVisibilityOn()
        self.slice_v_mapper.SetColorModeToMapScalars()
        self.slice_v_mapper.SetScalarModeToUseCellFieldData()
        self.slice_v_actor = vtkActor(
            mapper=self.slice_v_mapper,
            force_opaque=1,
        )
        self.slice_v_actor.property.edge_visibility = 1
        self.renderer.AddActor(self.slice_v_actor)
        (
            self.clean_volume
            >> self.slice_v_cutter
            >> vtkCleanUnstructuredGrid()
            >> self._proj()
            >> self.slice_v_mapper
        )
        self.vslice_colormap_config.register_mapper(self.slice_v_mapper)

    def _add_find_data(self):
        self.find_data_calculator = vtkArrayCalculator(
            result_array_name=FIND_DATA_ARRAY
        )
        self.find_data_calculator.SetAttributeTypeToCellData()
        self.find_data_threshold = vtkThreshold()
        self.find_data_threshold.SetInputArrayToProcess(
            0, 0, 0, vtkDataObject.FIELD_ASSOCIATION_CELLS, FIND_DATA_ARRAY
        )
        self.find_data_threshold.SetThresholdFunction(vtkThreshold.THRESHOLD_UPPER)
        self.find_data_threshold.SetUpperThreshold(0.5)
        # Solid color wireframe of the found cells
        self.find_data_mapper = vtkDataSetMapper()
        self.find_data_mapper.ScalarVisibilityOff()
        self.find_data_actor = vtkActor(
            mapper=self.find_data_mapper,
            force_opaque=1,
            visibility=0,
        )
        self.find_data_actor.property.SetRepresentationToWireframe()
        self.find_data_actor.property.color = FIND_DATA_COLOR
        self.find_data_actor.property.lighting = 0
        self.renderer.AddActor(self.find_data_actor)
        (
            self.clean_volume
            >> self.find_data_calculator
            >> self.find_data_threshold
            >> self._proj()
            >> self.find_data_mapper
        )

    def _add_field_selection(self):
        # Cells selected in the field relationships matrix, as find data
        self.field_selection = SelectionMask()
        threshold = vtkThreshold()
        threshold.SetInputArrayToProcess(
            0, 0, 0, vtkDataObject.FIELD_ASSOCIATION_CELLS, SELECTION_ARRAY
        )
        threshold.SetThresholdFunction(vtkThreshold.THRESHOLD_UPPER)
        threshold.SetUpperThreshold(0.5)
        mapper = vtkDataSetMapper()
        mapper.ScalarVisibilityOff()
        self.field_selection_actor = vtkActor(
            mapper=mapper,
            force_opaque=1,
            visibility=0,
        )
        self.field_selection_actor.property.SetRepresentationToWireframe()
        self.field_selection_actor.property.color = FIND_DATA_COLOR
        self.field_selection_actor.property.lighting = 0
        self.renderer.AddActor(self.field_selection_actor)
        (
            self.clean_volume
            >> self.field_selection
            >> threshold
            >> self._proj()
            >> mapper
        )

    def _add_surface(self):
        self.surface_mapper = vtkDataSetMapper()
        self.surface_mapper.ScalarVisibilityOn()
        self.surface_mapper.SetColorModeToMapScalars()
        self.surface_mapper.SetScalarModeToUseCellFieldData()
        self.surface_actor = vtkActor(
            mapper=self.surface_mapper,
            force_opaque=1,
            visibility=0,
        )
        self.renderer.AddActor(self.surface_actor)
        if self.surface_reader is not None:
            self.surface >> self._proj() >> self.surface_mapper
        self.surface_colormap_config.register_mapper(self.surface_mapper)

    def _add_level_cylinder(self):
        self.level_cylinder = EAMLevelCylinder()
        self.level_cylinder.SetCenter(*self.ctx.setup.center[:2])
        self.level_cylinder.SetRadius(self.ctx.setup.radius_deg)
        level_cylinder_mapper = vtkDataSetMapper()
        level_cylinder_mapper.ScalarVisibilityOff()
        self.level_cylinder_actor = vtkActor(mapper=level_cylinder_mapper)
        self.level_cylinder_actor.property.color = (1, 1, 1)
        self.level_cylinder_actor.property.line_width = 2
        self.renderer.AddActor(self.level_cylinder_actor)
        self.level_cylinder_proj = self._proj()
        (
            self.clean_volume
            >> self.level_cylinder
            >> self.level_cylinder_proj
            >> level_cylinder_mapper
        )

        # Level cylinder labels: depth tested billboards (occluded by the
        # scene), synced with the projected cylinder right before each render.
        self.level_label_actors = []
        self._level_labels_mtime = 0
        self.render_window.AddObserver("StartEvent", self._sync_level_labels)

    def _add_column_markers(self):
        # Selected column markers: cylinders through the columns used by the
        # heat map / line chart, plus spheres on the line chart cells
        self.column_markers = EAMColumnMarkers()
        self.column_markers.SetAreaFraction(COLUMN_MARKER_AREA_FRACTION)
        self.column_markers.SetInputConnection(self.volume.GetOutputPort())
        column_cylinders_proj = self._proj()
        column_cylinders_proj.SetInputConnection(self.column_markers.GetOutputPort(0))
        column_cylinders_mapper = vtkDataSetMapper()
        column_cylinders_mapper.ScalarVisibilityOn()
        column_cylinders_mapper.SetScalarModeToUseCellFieldData()
        column_cylinders_mapper.SelectColorArray("colors")
        column_cylinders_mapper.SetColorModeToDirectScalars()
        column_cylinders_proj >> column_cylinders_mapper
        column_cylinders_actor = vtkActor(mapper=column_cylinders_mapper)
        # Keep the sides bright when looking down the columns
        column_cylinders_actor.property.ambient = COLUMN_MARKER_AMBIENT
        column_cylinders_actor.property.diffuse = 1 - COLUMN_MARKER_AMBIENT
        self.renderer.AddActor(column_cylinders_actor)

        # Column spheres: synced with the projected centers before each render
        self.column_spheres_proj = self._proj()
        self.column_spheres_proj.SetInputConnection(
            self.column_markers.GetOutputPort(1)
        )
        self.column_sphere_actors = []
        self._column_spheres_mtime = 0
        self.render_window.AddObserver("StartEvent", self._sync_column_spheres)

    def _add_cloud(self):
        # Independent threshold/actor of each cloud layer, by layer id
        self.cloud_input = self._proj()
        self.volume >> self.cloud_input
        self.cloud_layers = {}
        self._cloud_colormaps = {}  # kept when a layer is removed

    def _cloud_layer(self, layer_id):
        """VTK pipeline of a cloud layer, created on first use"""
        layer = self.cloud_layers.get(layer_id)
        if layer is not None:
            return layer

        threshold = vtkThreshold()
        output = vtkCleanUnstructuredGrid()
        mapper = vtkDataSetMapper()
        mapper.ScalarVisibilityOff()
        mapper.SetColorModeToMapScalars()
        mapper.SetScalarModeToUseCellFieldData()
        actor = vtkActor(mapper=mapper, visibility=0)
        self.cloud_input >> threshold >> output >> mapper
        self.renderer.AddActor(actor)
        self.probe_picker.AddPickList(actor)

        colormap = self._cloud_colormaps.get(layer_id)
        if colormap is None:
            colormap = ColormapConfig(self.server, preset="Blues")
            self._cloud_colormaps[layer_id] = colormap
            self._subscribe(colormap, ["mapper_change"], self._need_render)
        colormap.register_mapper(mapper)

        layer = SimpleNamespace(
            threshold=threshold,
            output=output,
            mapper=mapper,
            actor=actor,
            colormap=colormap,
            valid=False,
        )
        self.cloud_layers[layer_id] = layer
        return layer

    def _sync_cloud_layers(self):
        """Pipelines of the current cloud layers, in their order"""
        entries = self.ctx.setup.cloud.layers
        ids = {entry["id"] for entry in entries}
        for layer_id in list(self.cloud_layers):
            if layer_id not in ids:
                layer = self.cloud_layers.pop(layer_id)
                self.renderer.RemoveActor(layer.actor)
                self.probe_picker.DeletePickList(layer.actor)
                layer.colormap.unregister_mapper(layer.mapper)
        layers = [(entry, self._cloud_layer(entry["id"])) for entry in entries]
        self.cloud_colormap_ids.ids = {
            str(entry["id"]): layer.colormap._id for entry, layer in layers
        }
        return layers

    def _add_earth(self):
        # Continents
        reader = vtkXMLPolyDataReader(file_name=str(CONTINENT_PATH))
        mapper = vtkDataSetMapper()
        self.earth_actor = vtkActor(mapper=mapper)
        reader >> vtkPolyDataToUnstructuredGrid() >> self._proj() >> mapper
        self.renderer.AddActor(self.earth_actor)
        mapper.Update()

        self.earth_actor.property.render_lines_as_tubes = 1
        self.earth_actor.property.line_width = 1.0

        # Earth sphere
        sphere = vtkSphereSource(
            radius=EARTH_RADIUS - 10000, theta_resolution=180, phi_resolution=360
        )
        sphere_mapper = vtkDataSetMapper()
        self.sphere_actor = vtkActor(mapper=sphere_mapper)
        sphere >> sphere_mapper
        self.renderer.AddActor(self.sphere_actor)

        # Earth grid
        self.grid = EAMGridLines()
        self.grid.SetInterval(10)
        grid_mapper = vtkDataSetMapper()
        self.grid_actor = vtkActor(mapper=grid_mapper)
        self.grid >> self._proj() >> grid_mapper
        self.renderer.AddActor(self.grid_actor)

    def _add_orientation_marker(self):
        """Textured earth with its rotation axis and the selected site"""
        earth_texture = vtkTexture(interpolate=1, mipmap=1)
        vtkJPEGReader(file_name=str(EARTH_TEXTURE_PATH)) >> earth_texture
        earth_marker_mapper = vtkDataSetMapper()
        (
            vtkTexturedSphereSource(theta_resolution=64, phi_resolution=32)
            >> earth_marker_mapper
        )
        earth_marker = vtkActor(mapper=earth_marker_mapper, texture=earth_texture)
        # Mostly ambient lighting so the texture stays bright on all sides
        # while keeping a bit of shading for the 3D feel
        earth_marker.property.ambient = 0.6
        earth_marker.property.diffuse = 0.5
        earth_marker.property.specular = 0
        # Sphere source has poles on Z with lon=-180 on +X; align it with
        # EAMProject (north on +Y, lon=0 on +Z, lon=90 on +X)
        marker_matrix = vtkMatrix4x4()
        marker_matrix.DeepCopy(
            (
                *(0, -1, 0, 0),
                *(0, 0, 1, 0),
                *(-1, 0, 0, 0),
                *(0, 0, 0, 1),
            )
        )
        earth_marker.user_matrix = marker_matrix

        # Rotation axis: south to north (+Y) with a cone at the north tip
        rotation_axis = vtkAppendPolyData()
        vtkCylinderSource(radius=0.02, height=1.4, resolution=24) >> rotation_axis
        (
            vtkConeSource(
                center=(0, 0.7, 0),
                direction=(0, 1, 0),
                height=0.2,
                radius=0.07,
                resolution=24,
            )
            >> rotation_axis
        )
        rotation_axis_mapper = vtkDataSetMapper()
        rotation_axis >> rotation_axis_mapper
        rotation_axis_actor = vtkActor(mapper=rotation_axis_mapper)
        rotation_axis_actor.property.color = (0.9, 0.2, 0.2)

        # Selected site: bright cylinder sticking out of the earth surface,
        # placed by _update_site_marker() (cylinder source is along +Y)
        self.site_marker_source = vtkCylinderSource(
            height=SITE_MARKER_HEIGHT, resolution=24
        )
        site_marker_mapper = vtkDataSetMapper()
        self.site_marker_source >> site_marker_mapper
        self.site_marker_actor = vtkActor(mapper=site_marker_mapper)
        self.site_marker_actor.property.color = (1, 0.9, 0)
        self.site_marker_actor.property.lighting = 0
        self._update_site_marker()

        earth_with_axis = vtkAssembly()
        earth_with_axis.AddPart(earth_marker)
        earth_with_axis.AddPart(rotation_axis_actor)
        earth_with_axis.AddPart(self.site_marker_actor)

        self.orientation_widget = vtkOrientationMarkerWidget(
            orientation_marker=earth_with_axis,
            interactor=self.interactor,
            viewport=(0.88, 0.88, 1, 1),
            # Zoom in so the marker fills its viewport and hugs the corner
            zoom=1.25,
        )
        self.orientation_widget.EnabledOn()
        self.orientation_widget.InteractiveOff()

    def _add_probe_picker(self):
        # Pick the columns on the visible data (hidden actors are skipped)
        self.probe_picker = vtkCellPicker(tolerance=0.0005)
        self.probe_picker.PickFromListOn()
        for actor in (
            self.slice_h_actor,
            self.slice_v_actor,
            self.find_data_actor,
            self.surface_actor,
        ):
            self.probe_picker.AddPickList(actor)

    def _update_site_marker(self):
        """Place the orientation marker site cylinder at the selected region"""
        lon, lat = self.ctx.setup.center[:2]
        self.site_marker_source.radius = max(
            SITE_MARKER_MIN_RADIUS,
            SITE_MARKER_EARTH_RADIUS * math.radians(self.ctx.setup.radius_deg),
        )
        # Translate along +Y onto the surface, then tilt from the north pole
        # down to the site latitude and spin to its longitude (EAMProject frame)
        transform = vtkTransform()
        transform.RotateY(lon)
        transform.RotateX(90 - lat)
        transform.Translate(0, SITE_MARKER_EARTH_RADIUS, 0)
        self.site_marker_actor.user_transform = transform

    def _sync_level_labels(self, *_):
        self.level_cylinder_proj.Update()
        cylinder = self.level_cylinder_proj.GetOutputDataObject(0)
        if cylinder.GetMTime() == self._level_labels_mtime:
            return
        self._level_labels_mtime = cylinder.GetMTime()

        labels = cylinder.GetPointData().GetAbstractArray("labels")
        entries = []
        if labels is not None:
            for i in range(labels.GetNumberOfValues()):
                if text := labels.GetValue(i):
                    entries.append((text, cylinder.GetPoint(i)))

        while len(self.level_label_actors) < len(entries):
            actor = vtkBillboardTextActor3D()
            actor.text_property.color = (1, 1, 1)
            actor.text_property.font_size = 28
            actor.text_property.justification = 1  # center
            actor.text_property.vertical_justification = 1  # center
            self.renderer.AddActor(actor)
            self.level_label_actors.append(actor)

        for i, actor in enumerate(self.level_label_actors):
            if i < len(entries):
                actor.input, actor.position = entries[i]
                actor.visibility = 1
            else:
                actor.visibility = 0

    def _sync_column_spheres(self, *_):
        self.column_spheres_proj.Update()
        centers = self.column_spheres_proj.GetOutputDataObject(0)
        if centers.GetMTime() == self._column_spheres_mtime:
            return
        self._column_spheres_mtime = centers.GetMTime()

        n_spheres = centers.GetNumberOfPoints()
        while len(self.column_sphere_actors) < n_spheres:
            mapper = vtkDataSetMapper()
            source = vtkSphereSource(theta_resolution=24, phi_resolution=24)
            source >> mapper
            actor = vtkActor(mapper=mapper)
            actor.source = source
            actor.property.ambient = COLUMN_MARKER_AMBIENT
            actor.property.diffuse = 1 - COLUMN_MARKER_AMBIENT
            self.renderer.AddActor(actor)
            self.column_sphere_actors.append(actor)

        point_data = centers.GetPointData()
        for i, actor in enumerate(self.column_sphere_actors):
            if i < n_spheres:
                radius_deg = point_data.GetArray("radius").GetValue(i)
                actor.source.center = centers.GetPoint(i)
                actor.source.radius = (
                    COLUMN_MARKER_SPHERE_SCALE * math.radians(radius_deg) * EARTH_RADIUS
                )
                actor.property.color = [
                    v / 255 for v in point_data.GetArray("colors").GetTuple3(i)
                ]
                actor.visibility = 1
            else:
                actor.visibility = 0

    def _on_theme_change(self, dark):
        theme = VIEW_THEMES["dark" if dark else "light"]
        self.renderer.background = theme["background"]
        self.renderer.background2 = theme["background2"]
        self.sphere_actor.property.ambient_color = theme["earth"]
        self.sphere_actor.property.diffuse_color = theme["earth"]
        for actor in (self.earth_actor, self.grid_actor):
            actor.property.ambient_color = theme["lines"]
            actor.property.diffuse_color = theme["lines"]
        if self.view_handler:
            self.view_handler.update()
