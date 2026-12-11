from trame.widgets import html
from trame.widgets import vuetify4 as v4


def TooltipButton(tooltip, **kwargs):
    return v4.VBtn(v_tooltip_top=f"{tooltip}", **kwargs)


class TimeControls(v4.VFooter):
    """Media player like time navigation"""

    def __init__(self):
        super().__init__(app=True, border="t", classes="py-1")

        with self, self.ctx.setup.provide_as("controls"):
            with html.Div(classes="d-flex align-center ga-1"):
                TooltipButton(
                    "'First time step'",
                    icon="mdi-skip-previous",
                    variant="text",
                    density="comfortable",
                    classes="rounded",
                    click="controls.time_index = controls.time_range[0]",
                )
                TooltipButton(
                    "'Previous time step (←)'",
                    icon="mdi-step-backward",
                    variant="text",
                    density="comfortable",
                    classes="rounded",
                    click="controls.time_index > controls.time_range[0] && controls.time_index--",
                )
                TooltipButton(
                    "controls.time_animating ? 'Pause animation (Space)' : 'Play animation (Space)'",
                    icon=("controls.time_animating ? 'mdi-pause' : 'mdi-play'",),
                    color="primary",
                    variant="flat",
                    density="comfortable",
                    classes="rounded",
                    click="controls.time_animating = !controls.time_animating",
                )
                TooltipButton(
                    "'Next time step (→)'",
                    icon="mdi-step-forward",
                    variant="text",
                    density="comfortable",
                    classes="rounded",
                    click="controls.time_index < controls.time_range[1] && controls.time_index++",
                )
                TooltipButton(
                    "'Last time step'",
                    icon="mdi-skip-next",
                    variant="text",
                    density="comfortable",
                    classes="rounded",
                    click="controls.time_index = controls.time_range[1]",
                )

            html.Div(
                "{{ controls.time_labels[controls.time_index] }} ({{ controls.time_index + 1 }}/{{ controls.time_index_max + 1 }})",
                v_if="controls.time_labels.length",
                classes="text-body-medium text-no-wrap ml-4",  # text-caption  text-medium-emphasis
                style="min-width: 13rem;",
            )
            with html.Div(classes="flex-fill mr-2"):
                v4.VSlider(
                    v_model="controls.time_index",
                    min=("controls.time_range[0]",),
                    max=("controls.time_range[1]",),
                    step=1,
                    density="compact",
                    hide_details=True,
                    color="primary",
                )
                with v4.VRangeSlider(
                    v_if="controls.time_crop",
                    v_model="controls.time_range",
                    min=0,
                    max=("controls.time_index_max",),
                    step=1,
                    thumb_label=True,
                    density="compact",
                    hide_details=True,
                    color="primary",
                ):
                    with v4.Template(v_slot_thumb_label="{ modelValue }"):
                        html.Span(
                            "{{ controls.time_labels[modelValue] ?? modelValue + 1 }}",
                            classes="text-no-wrap",
                        )
            TooltipButton(
                "controls.time_crop ? 'Show all time steps' : 'Crop time range'",
                icon="mdi-ray-start-end",
                active=("controls.time_crop",),
                active_color="primary",
                variant="text",
                density="comfortable",
                classes="rounded",
                disabled=("!controls.time_index_max",),
                click="controls.time_crop = !controls.time_crop",
            )
