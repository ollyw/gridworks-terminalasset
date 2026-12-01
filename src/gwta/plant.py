"""A simulated plant: the terminal asset of one house, on the broker only.

Run it with::

    uv run ta-plant --layout <hardware-layout.json>

On a timer it publishes a ``sim.plant.flux`` carrying a value for every
channel a simulated sensing device in the layout captures, and it takes
each ``sim.plant.actuation`` addressed to it. Both ride the wrapped ``gw``
grammar on ``amq.topic``, where MQTT peers meet AMQP ones. Channel names
and relay node names are all that cross: what a relay does, the plant
works out from the layout.

With no more than a layout the values drift at random. With ``--fmu`` they
are the physics of the house, run from an FMU that ``scripts/build_fmu.sh``
generates: ``KatahdinPlant.fmu`` for a Katahdin house, ``BeechPlant.fmu``
for a House0 house with a Siegenthaler loop and ``ElmPlant.fmu`` for one
with none::

    uv run ta-plant --layout <katahdin-layout.json> --fmu build/KatahdinPlant.fmu
    uv run ta-plant --layout <house0-layout.json> --fmu build/BeechPlant.fmu
    uv run ta-plant --layout <house0-no-sieg-layout.json> --fmu build/ElmPlant.fmu

``GWTA_SERVICE_ALIAS`` must be the alias of the layout's TerminalAsset
GNode, whose ``g.node.gt`` the plant writes to ``GWTA_G_NODE_PATH`` when
that file is absent.
"""

import argparse
import json
import logging
import threading
import time
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from pathlib import Path

from gwbase.gridworks_actor import GridworksActor
from gwbase.sema.enums import GwGNodeClass
from gwbase.sema.types.gridworks_header import GridworksHeader
from gwbase.transport_encoding import RoutingEnvelope, WrappedRoutingEnvelope
from fmpy import read_model_description
from gwbase.wrapped import wrap_bytes
from pydantic import TypeAdapter

from gwta.config import GwtaSettings
from gwta.fmu_model import FmuPlantModel, require_layout_type
from gwta.outdoor import OUTDOOR_INPUT, WeatherOutdoor
from gwta.hello import provision_topology, wait_for_consuming
from gwta.house0 import NO_SIEG_SOURCE, SIEG_LOOP_SOURCE, house0_model
from gwta.katahdin import katahdin_model
from gwta.plant_layout import Layout, PlantLayout, load_layout, plant_layout
from gwta.plant_model import DriftModel, PlantModel
from gwta.sema.base import SemaError
from gwta.sema.codec import SemaCodec
from gwta.sema.property_format import (
    UTCMilliseconds,
    UtcIso8601Millis,
    UtcIso8601MillisFormat,
)
from gwta.sema.types import (
    GNodeGt,
    House0Layout,
    House0NoSieg,
    KatahdinLayout,
    SimPlantActuation,
    SimPlantFlux,
)

LOGGER = logging.getLogger(__name__)

DEFAULT_FLUX_SECONDS = 5.0
DEFAULT_SEED = 0

# An actuation stamped further than this from the plant's clock is logged as
# a warning: the scada's clock and the plant's disagree by more than the
# physics can show inside one flux period.
SKEW_WARN_MS = 2_000

OVERRIDES = TypeAdapter(dict[str, float])

ACTUATION_TYPE_NAME = "sim.plant.actuation"


def lrh(alias: str) -> str:
    return alias.replace(".", "-")


def actuation_binding_key(scada_alias: str, plant_alias: str) -> str:
    return WrappedRoutingEnvelope(
        type_name=ACTUATION_TYPE_NAME,
        from_alias=scada_alias,
        to_class_token=lrh(plant_alias),
    ).routing_key


def wall_ms() -> UTCMilliseconds:
    return int(time.time() * 1000)


def wall_time_utc() -> UtcIso8601Millis:
    return UtcIso8601MillisFormat.from_datetime(datetime.now(UTC))


def write_g_node_json(path: Path, g_node: GNodeGt) -> Path:
    """Write the plant's identity file from the layout's own TerminalAsset
    GNode if none exists."""
    if path.exists():
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(g_node.to_dict(), indent=2))
    return path


class SimulatedPlant(GridworksActor):
    """The transport around a plant model. The model is reached from two
    threads, the consumer's for actuations and the caller's for flux, so
    every call into it holds the lock."""

    def __init__(
        self,
        *,
        settings: GwtaSettings,
        layout: PlantLayout,
        model: PlantModel,
        now_ms: Callable[[], UTCMilliseconds],
    ):
        if settings.service_alias != layout.g_node.alias:
            raise ValueError(
                f"GWTA_SERVICE_ALIAS {settings.service_alias!r} is not the layout's "
                f"TerminalAsset {layout.g_node.alias!r}"
            )
        super().__init__(
            settings=settings,
            g_node_class=GwGNodeClass.TerminalAsset,
            my_super_alias=settings.super_alias,
            my_time_coordinator_alias=settings.time_coordinator_alias,
        )
        self.layout = layout
        self.model = model
        self.now_ms = now_ms
        self.outdoor: WeatherOutdoor | None = None
        self.model_lock = threading.Lock()
        self.codec = SemaCodec()

    def local_rabbit_startup(self) -> None:
        super().local_rabbit_startup()
        self.subscribe_amq_topic(
            binding_key=actuation_binding_key(self.layout.scada_alias, self.alias)
        )

    def process_message(
        self,
        *,
        envelope: RoutingEnvelope,
        body: bytes,
        header: GridworksHeader | None,  # noqa: ARG002 -- the header is not read
    ) -> None:
        if envelope.type_name != ACTUATION_TYPE_NAME:
            LOGGER.info(
                "[%s] ignored %s from %s",
                self.alias,
                envelope.type_name,
                envelope.from_alias,
            )
            return
        try:
            actuation = self.codec.from_dict(json.loads(body), expect=SimPlantActuation)
        except (SemaError, ValueError) as e:
            LOGGER.warning(
                "[%s] dropped a malformed %s: %s", self.alias, ACTUATION_TYPE_NAME, e
            )
            return
        if actuation.relay_name not in self.layout.relay_names:
            LOGGER.warning(
                "[%s] dropped an actuation of %s, which is no relay of this layout",
                self.alias,
                actuation.relay_name,
            )
            return
        now_ms = self.now_ms()
        skew_ms = actuation.actuation_time_unix_ms - now_ms
        LOGGER.info(
            "[%s] heard %s %s, stamped %+d ms from now",
            self.alias,
            actuation.relay_name,
            actuation.action.value,
            skew_ms,
        )
        if abs(skew_ms) > SKEW_WARN_MS:
            LOGGER.warning("[%s] actuation clock skew %+d ms", self.alias, skew_ms)
        with self.model_lock:
            self.model.actuate(actuation, now_ms)

    def next_flux(self) -> SimPlantFlux:
        now_ms = self.now_ms()
        with self.model_lock:
            if self.outdoor is not None and isinstance(self.model, FmuPlantModel):
                kelvin = self.outdoor.kelvin_at(now_ms / 1000)
                if kelvin is not None:
                    self.model.set_values({OUTDOOR_INPUT: kelvin})
            values = self.model.step(now_ms)
        return SimPlantFlux(
            channel_name_list=list(values),
            value_list=list(values.values()),
            scada_read_time_unix_ms=now_ms,
            actual_time_utc=wall_time_utc(),
        )

    def emit_flux(self) -> None:
        flux = self.next_flux()
        self.send(
            envelope=WrappedRoutingEnvelope(
                type_name=flux.type_name,
                from_alias=self.alias,
                to_class_token=lrh(self.layout.scada_alias),
            ),
            body=wrap_bytes(
                src=self.alias,
                dst=self.layout.scada_alias,
                inner_type_name=flux.type_name,
                inner_payload_dict=flux.to_dict(),
            ),
        )


def fmu_model(
    word: Layout,
    *,
    fmu_path: Path,
    layout: PlantLayout,
    overrides: Mapping[str, float],
    start_ms: UTCMilliseconds,
) -> FmuPlantModel:
    """The physics of the house a layout word describes. The FMU must
    declare that layout's type word."""
    require_layout_type(fmu_path, word.type_name)
    match word:
        case KatahdinLayout():
            return katahdin_model(
                fmu_path=fmu_path, layout=layout, overrides=overrides, start_ms=start_ms
            )
        case House0Layout():
            source = SIEG_LOOP_SOURCE
        case House0NoSieg():
            source = NO_SIEG_SOURCE
    return house0_model(
        fmu_path=fmu_path,
        layout=layout,
        source=source,
        overrides=overrides,
        start_ms=start_ms,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--layout", type=Path, required=True, help="the house's hardware layout"
    )
    parser.add_argument(
        "--flux-seconds",
        type=float,
        default=DEFAULT_FLUX_SECONDS,
        help=f"flux cadence (default {DEFAULT_FLUX_SECONDS})",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=DEFAULT_SEED,
        help=f"seed of the drift (default {DEFAULT_SEED})",
    )
    parser.add_argument(
        "--fmu",
        type=Path,
        help="the FMU of the layout's plant; without it the values drift at random",
    )
    parser.add_argument(
        "--fmu-overrides",
        type=Path,
        help="a JSON object of FMU parameter and input values that replace "
        "the FMU's own",
    )
    parser.add_argument(
        "--weather-url",
        help="the weather service the outdoor temperature is polled from; "
        "needs --weather-bundle and --fmu",
    )
    parser.add_argument(
        "--weather-bundle",
        help="the weather bundle whose temperature series is the outdoor air",
    )
    parser.add_argument(
        "--no-provision",
        action="store_true",
        help="skip declaring the exchange topology (it already exists)",
    )
    args = parser.parse_args()
    if args.fmu_overrides is not None and args.fmu is None:
        parser.error("--fmu-overrides needs --fmu")
    if (args.weather_url is None) != (args.weather_bundle is None):
        parser.error("--weather-url and --weather-bundle are set together")
    if args.weather_url is not None and args.fmu is None:
        parser.error("--weather-url needs --fmu")

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    logging.getLogger("pika").setLevel(logging.WARNING)

    settings = GwtaSettings.load()
    word = load_layout(args.layout)
    layout = plant_layout(word)
    if settings.service_alias != layout.g_node.alias:
        raise ValueError(
            f"GWTA_SERVICE_ALIAS {settings.service_alias!r} is not the layout's "
            f"TerminalAsset {layout.g_node.alias!r}"
        )
    write_g_node_json(settings.g_node_path, layout.g_node)

    if not args.no_provision:
        provision_topology(settings.rabbit.url.get_secret_value())

    if args.weather_url is not None:
        assert args.fmu is not None
        has_outdoor = any(
            variable.name == OUTDOOR_INPUT and variable.causality == "input"
            for variable in read_model_description(str(args.fmu)).modelVariables
        )
        if not has_outdoor:
            parser.error(f"{args.fmu} has no {OUTDOOR_INPUT} input")

    model: PlantModel
    if args.fmu is None:
        model = DriftModel(layout.telemetry_by_channel, seed=args.seed)
    else:
        overrides = (
            {}
            if args.fmu_overrides is None
            else OVERRIDES.validate_json(args.fmu_overrides.read_bytes())
        )
        model = fmu_model(
            word,
            fmu_path=args.fmu,
            layout=layout,
            overrides=overrides,
            start_ms=wall_ms(),
        )
    plant: SimulatedPlant | None = None
    outdoor: WeatherOutdoor | None = None
    try:
        plant = SimulatedPlant(
            settings=settings,
            layout=layout,
            model=model,
            now_ms=wall_ms,
        )
        if args.weather_url is not None:
            outdoor = WeatherOutdoor(args.weather_url, args.weather_bundle)
            plant.outdoor = outdoor
            outdoor.start()
        plant.start()
        wait_for_consuming(plant)
        LOGGER.info(
            "[%s] consuming; %d channels every %.1fs to %s",
            plant.alias,
            len(layout.telemetry_by_channel),
            args.flux_seconds,
            layout.scada_alias,
        )
        while True:
            plant.emit_flux()
            time.sleep(args.flux_seconds)
    except KeyboardInterrupt:
        LOGGER.info(
            "[%s] interrupted; stopping",
            plant.alias if plant else settings.service_alias,
        )
    finally:
        try:
            if outdoor is not None:
                outdoor.stop()
        finally:
            try:
                # stop joins the consumer thread, which raises if start
                # never ran it.
                if plant is not None and plant.consuming_thread.ident is not None:
                    plant.stop()
            finally:
                model.close()


if __name__ == "__main__":
    main()
