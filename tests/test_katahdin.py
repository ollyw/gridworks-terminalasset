"""The Katahdin plant, driven as a scada drives it: relays in, channel
readings out. The house is larch, whose layout is a copy of the one the
layout generator makes. A house with no boiler or another count of zones
is larch's layout adjusted and decoded again, so the layout word has
accepted every house a test runs."""

import json
import math
import time
from collections.abc import Callable, Iterator, Mapping
from pathlib import Path
from typing import Any

import pytest
from gwbase.transport_encoding import WrappedRoutingEnvelope
from gwbase.wrapped import unwrap_bytes, wrap_bytes
from test_plant import Listener

from gwta.config import GwtaSettings
from gwta.fmu_model import ENCODER_BY_UNIT_AND_TELEMETRY, FmuPlantModel, RelayEffect
from gwta.hello import provision_topology, wait_for_consuming
from gwta.katahdin import effect_by_relay, katahdin_model, variable_by_channel
from gwta.plant import (
    SimulatedPlant,
    actuation_binding_key,
    fmu_model,
    lrh,
    write_g_node_json,
)
from gwta.plant_layout import (
    PlantLayout,
    load_layout,
    load_plant_layout,
    plant_layout,
)
from gwta.sema.codec import SemaCodec
from gwta.sema.enums import (
    ChangeRelayPin,
    HeatCallInterpretation,
    RelayClosedOrOpen,
    TelemetryName,
    ValveOpenOrClosed,
)
from gwta.sema.types import (
    GpioRelayComponentGt,
    I2cRelayComponentGt,
    KatahdinLayout,
    RelayControlConfig,
    SimPlantActuation,
    SimPlantFlux,
)
from gwta.sensing import (
    device_encodings,
    pulse_microhertz,
    thermistor_microvolts,
    with_shared_thermistors,
)

BUILD = Path(__file__).parent.parent / "build"
FMU_PATH = BUILD / "KatahdinPlant.fmu"
BEECH_FMU_PATH = BUILD / "BeechPlant.fmu"
CONFIG = Path(__file__).parent / "config"
HAZEL_PATH = CONFIG / "gw.house0.no.sieg.hazel.layout.json"
LARCH_PATH = CONFIG / "gw.katahdin.larch.layout.json"
LARCH_ALIAS = "d1.isone.me.versant.keene.larch"
START_MS = 1_794_300_000_000

FLOWS = ("primary-flow", "secondary-flow", "dist-flow", "store-flow")
TANK_DEPTHS = tuple(
    f"tank{tank}-depth{depth}-device" for tank in (1, 2, 3) for depth in (1, 2, 3)
)
ZONES = ("zone1-living-rm", "zone2-kitchen", "zone3-bedrooms", "zone4-upstairs")
ZONE_VOLTAGES = tuple(f"{zone}-gw-microvolts" for zone in ZONES)
ZONE_PINS = tuple(f"{zone}-opto-input" for zone in ZONES)
TANK_VOLTAGES = tuple(
    f"tank{tank}-depth{depth}-micro-v" for tank in (1, 2, 3) for depth in (1, 2, 3)
)
BOILER_NODES = {"backup", "boiler-intercept-relay", "v5-boiler-relay"}

WARM_ZONES = {"TStartZone": 295.15}
COLD_ZONES = {"TStartZone": 291.15}


Adjust = Callable[[dict[str, Any]], None]


def adjusted(adjust: Adjust) -> KatahdinLayout:
    """Larch with its layout adjusted, as the layout word decodes it."""
    larch = json.loads(LARCH_PATH.read_text())
    adjust(larch)
    return KatahdinLayout.from_dict(larch)


def remove_nodes(larch: dict[str, Any], gone: Callable[[str], bool]) -> None:
    """The nodes whose names `gone` picks leave the layout, with their
    channels, their relay and channel configs and their components."""
    larch["ShNodes"] = [n for n in larch["ShNodes"] if not gone(n["Name"])]
    for channels in ("DataChannels", "DerivedChannels"):
        larch[channels] = [c for c in larch[channels] if not gone(c["Name"])]
    for component in larch["Components"]:
        if "ConfigList" in component:
            component["ConfigList"] = [
                config
                for config in component["ConfigList"]
                if not gone(config.get("ActorName") or config.get("ChannelName") or "")
            ]
    bound = {node.get("ComponentId") for node in larch["ShNodes"]}
    larch["Components"] = [c for c in larch["Components"] if c["ComponentId"] in bound]


def without_boiler(larch: dict[str, Any]) -> None:
    """No backup, none of the boiler's nodes, and V4 open with its relay at
    rest, so the store heats the house."""
    del larch["Hydronic"]["Backup"]
    remove_nodes(larch, lambda name: name in BOILER_NODES)
    [v4] = [
        config
        for component in larch["Components"]
        for config in component.get("ConfigList", [])
        if config.get("ActorName") == "v4-house-return-relay"
    ]
    v4["EnergizedState"], v4["DeEnergizedState"] = (
        v4["DeEnergizedState"],
        v4["EnergizedState"],
    )
    v4["EnergizingEvent"], v4["DeEnergizingEvent"] = (
        v4["DeEnergizingEvent"],
        v4["EnergizingEvent"],
    )


def two_circuits(larch: dict[str, Any]) -> None:
    """The first two zones and their circuits alone."""
    hydronic = larch["Hydronic"]
    hydronic["Zones"] = hydronic["Zones"][:2]
    hydronic["ZoneCallCircuits"] = hydronic["ZoneCallCircuits"][:2]
    remove_nodes(larch, lambda name: name.startswith(("zone3-", "zone4-")))


def layout(boiler: bool = True) -> PlantLayout:
    if boiler:
        return load_plant_layout(LARCH_PATH)
    return plant_layout(adjusted(without_boiler))


class Bench:
    """One plant and the clock it is stepped by, started with every relay
    de-energized: the heat pump is not called until a test closes its
    call's relay."""

    def __init__(
        self,
        overrides: Mapping[str, float],
        boiler: bool = True,
        tick_s: int = 60,
    ) -> None:
        if not FMU_PATH.exists():
            pytest.fail(f"{FMU_PATH} is missing: run scripts/build_fmu.sh")
        self.layout = layout(boiler)
        self.model = katahdin_model(
            fmu_path=FMU_PATH,
            layout=self.layout,
            overrides=overrides,
            start_ms=START_MS,
        )
        self.now_ms = START_MS
        self.tick_s = tick_s
        self.history: list[dict[str, int]] = []

    def actuate(
        self, relay: str, action: ChangeRelayPin, stamped_ms: int | None = None
    ) -> None:
        self.model.actuate(
            SimPlantActuation(
                relay_name=relay,
                action=action,
                actuation_time_unix_ms=self.now_ms
                if stamped_ms is None
                else stamped_ms,
                actual_time_utc="2026-11-11T15:00:00.000Z",
            ),
            self.now_ms,
        )

    def energize(self, *relays: str) -> None:
        for relay in relays:
            self.actuate(relay, ChangeRelayPin.Energize)

    def put(self, relay: str, state: str) -> None:
        energized = self.layout.config_by_relay[relay].energized_state == state
        self.actuate(
            relay, ChangeRelayPin.Energize if energized else ChangeRelayPin.DeEnergize
        )

    def close(self, *relays: str) -> None:
        for relay in relays:
            self.put(relay, RelayClosedOrOpen.RelayClosed.value)

    def open(self, *relays: str) -> None:
        for relay in relays:
            self.put(relay, RelayClosedOrOpen.RelayOpen.value)

    def open_valve(self, *relays: str) -> None:
        for relay in relays:
            self.put(relay, ValveOpenOrClosed.ValveOpen.value)

    def shut_valve(self, *relays: str) -> None:
        for relay in relays:
            self.put(relay, ValveOpenOrClosed.ValveClosed.value)

    def charge(self) -> None:
        """The heat pump called, with its heat sent on by the secondary pump."""
        self.open_valve("v1-hx-house-relay")
        self.close("secondary-pump-relay", "hp-scada-ops-relay")

    def stop_charging(self) -> None:
        self.shut_valve("v1-hx-house-relay")
        self.open("secondary-pump-relay", "hp-scada-ops-relay")

    def heat_house(self) -> None:
        """The house return through the exchanger and the boiler valved off."""
        self.open_valve("v4-house-return-relay")
        self.shut_valve("v5-boiler-relay")

    def run(self, seconds: int) -> dict[str, int]:
        end_ms = self.now_ms + seconds * 1000
        while self.now_ms < end_ms:
            self.now_ms = min(self.now_ms + self.tick_s * 1000, end_ms)
            self.history.append(self.model.step(self.now_ms))
        return self.history[-1]

    def energy_imbalance(self, initial_energy: float) -> float:
        return (self.model.read("thermalEnergy") - initial_energy) - (
            self.model.read("heatPumpEnergy") - self.model.read("lossEnergy")
        )


@pytest.fixture
def bench() -> Iterator[list[Bench]]:
    """Benches a test opens, closed when it ends."""
    opened: list[Bench] = []
    yield opened
    for one in opened:
        one.model.close()


def open_bench(
    opened: list[Bench],
    overrides: Mapping[str, float],
    boiler: bool = True,
    tick_s: int = 60,
) -> Bench:
    opened.append(Bench(overrides, boiler, tick_s))
    return opened[-1]


def test_a_house_with_no_boiler_has_no_backup_and_none_of_the_boilers_nodes() -> None:
    without = adjusted(without_boiler)
    assert without.hydronic.backup is None
    assert {node.name for node in without.sh_nodes} == {
        node.name for node in load_layout(LARCH_PATH).sh_nodes
    } - BOILER_NODES


def test_every_relay_of_the_house_is_on_a_board_output_of_its_own() -> None:
    output_by_node = {
        config.actor_name: component.relay_name
        if isinstance(component, I2cRelayComponentGt)
        else component.gpio_name
        for component in load_layout(LARCH_PATH).components
        if isinstance(component, (I2cRelayComponentGt, GpioRelayComponentGt))
        for config in component.config_list
    }
    assert set(output_by_node) == layout().relay_names
    assert len(set(output_by_node.values())) == len(output_by_node) == 17


def test_every_katahdin_channel_reads_an_fmu_output() -> None:
    variables = variable_by_channel(layout())
    assert variables["hp-lwt"] == "hpLwt"
    assert variables["store-flow"] == "storeFlow"
    assert variables["tank1-depth1"] == "tankDepth[1,1]"
    assert variables["tank3-depth3"] == "tankDepth[3,3]"
    assert variables["tank2-depth1-device"] == "tankDepth[2,1]"
    assert variables["tank2-depth1-micro-v"] == "tankDepth[2,1]"
    assert variables["zone2-kitchen-opto-input"] == "zoneCall[2]"
    assert variables["zone4-upstairs-gw-temp"] == "zoneTemperature[4]"
    shown = set(layout().telemetry_by_channel)
    assert shown - set(variables) == set(ZONE_VOLTAGES)
    variables = with_shared_thermistors(layout(), variables)
    assert variables["zone4-upstairs-gw-microvolts"] == "zoneTemperature[4]"
    assert shown <= set(variables)


def test_a_simulated_boards_own_inputs_are_the_plants_to_show() -> None:
    katahdin = layout()
    for zone in ZONES:
        assert katahdin.telemetry_by_channel[f"{zone}-gw-temp"] == (
            TelemetryName.CelsiusTimes100
        )
        assert katahdin.telemetry_by_channel[f"{zone}-gw-microvolts"] == (
            TelemetryName.MicroVolts
        )
        assert katahdin.telemetry_by_channel[f"{zone}-opto-input"] == (
            TelemetryName.BinaryState
        )
    adc = katahdin.thermistor_adc_by_channel["zone1-living-rm-gw-microvolts"]
    assert (adc.name, adc.series_resistance_k_ohms, adc.adc_reference_volts) == (
        "Thermistors1",
        5.65,
        3.3,
    )
    assert katahdin.heat_call_interpretation_by_channel == dict.fromkeys(
        ZONE_PINS, HeatCallInterpretation.DigitalZeroIsActive
    )


@pytest.mark.parametrize(
    ("interpretation", "calling", "quiet"),
    [
        (HeatCallInterpretation.DigitalZeroIsActive, 0, 1),
        (HeatCallInterpretation.DigitalOneIsActive, 1, 0),
    ],
)
def test_a_heat_calls_pin_is_at_the_level_its_interpretation_calls_active(
    interpretation: HeatCallInterpretation, calling: int, quiet: int
) -> None:
    katahdin = layout()
    pin = "zone1-living-rm-opto-input"
    read = katahdin._replace(heat_call_interpretation_by_channel={pin: interpretation})
    encode = device_encodings(read)[pin].encode
    assert (encode(1.0), encode(0.0)) == (calling, quiet)


def test_relays_rest_where_the_houses_failsafe_needs_them() -> None:
    with_boiler = effect_by_relay(layout())
    without = effect_by_relay(layout(boiler=False))
    resting = {
        relay: (effect.variable, effect.de_energized)
        for relay, effect in with_boiler.items()
    }
    assert resting == {
        "v1-hx-house-relay": ("v1Position", 0.0),
        "v2-store-hot-relay": ("v2Position", 1.0),
        "v3-store-cold-relay": ("v3Position", 0.0),
        "v4-house-return-relay": ("v4Position", 0.0),
        "v5-boiler-relay": ("v5Position", 1.0),
        "secondary-pump-relay": ("secondaryPumpOn", 0.0),
        "hp-scada-ops-relay": ("hpEnable", 0.0),
    }
    assert without["v4-house-return-relay"] == RelayEffect("v4Position", 0.0, 1.0)
    assert "v5-boiler-relay" not in without
    for effect in (*with_boiler.values(), *without.values()):
        assert {effect.energized, effect.de_energized} == {0.0, 1.0}


def rewired(config: RelayControlConfig, **fields: str) -> RelayControlConfig:
    return RelayControlConfig.model_validate(config.model_dump() | fields)


def test_a_relay_is_in_the_state_the_layout_gives_its_energized_position() -> None:
    katahdin = layout()
    pump = katahdin.config_by_relay["secondary-pump-relay"]
    assert pump.energized_state == "RelayClosed"
    swapped = katahdin._replace(
        config_by_relay=katahdin.config_by_relay
        | {
            "secondary-pump-relay": rewired(
                pump,
                energizing_event=pump.de_energizing_event,
                de_energizing_event=pump.energizing_event,
                energized_state=pump.de_energized_state,
                de_energized_state=pump.energized_state,
            )
        }
    )
    assert effect_by_relay(katahdin)["secondary-pump-relay"] == RelayEffect(
        "secondaryPumpOn", energized=1.0, de_energized=0.0
    )
    assert effect_by_relay(swapped)["secondary-pump-relay"] == RelayEffect(
        "secondaryPumpOn", energized=0.0, de_energized=1.0
    )


@pytest.mark.parametrize("relay", ["v1-hx-house-relay", "hp-scada-ops-relay"])
def test_a_relay_whose_states_the_layout_does_not_give_is_refused(
    relay: str,
) -> None:
    katahdin = layout()
    intercept = katahdin.config_by_relay["boiler-intercept-relay"]
    message = f"does not say which of {relay}'s positions is"
    for configs in (
        {name: c for name, c in katahdin.config_by_relay.items() if name != relay},
        katahdin.config_by_relay | {relay: intercept},
    ):
        with pytest.raises(ValueError, match=message):
            effect_by_relay(katahdin._replace(config_by_relay=configs))


@pytest.mark.parametrize(
    ("unit", "telemetry", "value", "encoded"),
    [
        ("K", TelemetryName.CelsiusTimes100, 321.65, 4850),
        ("K", TelemetryName.WaterTempCTimes1000, 321.65, 48500),
        ("K", TelemetryName.AirTempCTimes1000, 293.15, 20000),
        ("m3/s", TelemetryName.GpmTimes100, 3.15451e-4, 500),
        ("W", TelemetryName.PowerW, 3214.6, 3215),
    ],
)
def test_si_values_are_encoded_as_their_channel_reads(
    unit: str, telemetry: TelemetryName, value: float, encoded: int
) -> None:
    assert ENCODER_BY_UNIT_AND_TELEMETRY[(unit, telemetry)](value) == encoded


def test_a_thermistor_voltage_reads_back_as_the_water_it_stands_in() -> None:
    microvolts = thermistor_microvolts(3977, divider_kohms=5.65, volts=3.3)(273.15 + 50)
    volts = microvolts / 1e6
    kohms = 5.65 * volts / (3.3 - volts)
    assert 1 / (1 / 298 + math.log(kohms / 10) / 3977) - 273 == pytest.approx(
        50, abs=0.001
    )
    assert (
        thermistor_microvolts(3977, divider_kohms=5.65, volts=3.3)(298.15) == 2_108_626
    )


def test_a_pulse_rate_is_the_flow_over_the_meters_gallons_per_pulse() -> None:
    assert pulse_microhertz(0.0009)(5 * 6.30902e-5) == 92_592_593
    assert pulse_microhertz(0.0009)(0.0) == 0


def test_a_sensors_own_reading_is_encoded_as_that_sensor_does() -> None:
    encodings = device_encodings(layout())
    assert set(encodings) == set(TANK_VOLTAGES + ZONE_VOLTAGES + ZONE_PINS)
    assert {encodings[name].unit for name in ZONE_VOLTAGES} == {"K"}
    assert {encodings[name].unit for name in ZONE_PINS} == {"1"}
    assert {encodings[name].unit for name in TANK_VOLTAGES} == {"K"}


@pytest.mark.fmu
def test_a_tank_voltage_follows_the_water(bench: list[Bench]) -> None:
    plant = open_bench(bench, WARM_ZONES)
    plant.charge()
    values = plant.run(20 * 60)
    for depth, voltage in zip(TANK_DEPTHS, TANK_VOLTAGES, strict=True):
        kelvin = plant.model.read(variable_by_channel(layout())[depth])
        assert values[voltage] == thermistor_microvolts(
            3977, divider_kohms=5.65, volts=3.3
        )(kelvin)
    assert values["tank1-depth1-micro-v"] < values["tank3-depth3-micro-v"]


@pytest.mark.fmu
def test_a_plant_at_rest_reports_every_channel_and_moves_no_water(
    bench: list[Bench],
) -> None:
    plant = open_bench(bench, WARM_ZONES)
    values = plant.run(60)
    assert list(values) == list(layout().telemetry_by_channel)
    assert [values[name] for name in FLOWS] == [0, 0, 0, 0]
    assert values["hp-odu-pwr"] == 20
    assert values["tank2-depth2-device"] == 3000
    assert values["zone1-living-rm-gw-temp"] in range(2190, 2201)
    assert values["zone1-living-rm-gw-microvolts"] == thermistor_microvolts(
        3977, divider_kohms=5.65, volts=3.3
    )(plant.model.read("zoneTemperature[1]"))
    assert [values[pin] for pin in ZONE_PINS] == [1, 1, 1, 1]


@pytest.mark.fmu
def test_heat_store_from_hp_sends_the_whole_secondary_flow_down_the_store(
    bench: list[Bench],
) -> None:
    plant = open_bench(bench, WARM_ZONES)
    plant.charge()
    values = plant.run(20 * 60)
    assert values["secondary-flow"] in range(490, 511)
    assert values["store-flow"] == values["secondary-flow"]
    assert values["primary-flow"] == 500
    assert values["dist-flow"] == 0
    assert values["hp-odu-pwr"] in range(3000, 5001)
    assert values["hp-lwt"] > values["secondary-lwt"] > values["secondary-ewt"]
    assert values["tank1-depth1-device"] > 3400
    assert values["tank3-depth3-device"] in range(2995, 3006)
    assert plant.model.read("storeCharge") > 0


@pytest.mark.fmu
def test_heat_house_from_hp_leaves_the_store_what_the_house_does_not_take(
    bench: list[Bench],
) -> None:
    plant = open_bench(bench, COLD_ZONES)
    plant.charge()
    plant.heat_house()
    values = plant.run(20 * 60)
    assert values["secondary-flow"] in range(490, 541)
    assert values["dist-flow"] in range(480, 531)
    assert values["store-flow"] == 0
    surplus = plant.model.read("storeCharge")
    assert 0 < surplus < plant.model.read("VFlowMeterMin")
    assert values["dist-swt"] > values["dist-rwt"] + 300
    assert values["dist-pump-pwr"] == 60
    assert [values[pin] for pin in ZONE_PINS] == [0, 0, 0, 0]


@pytest.mark.fmu
def test_heat_house_from_store_draws_the_store_down_from_its_hot_end(
    bench: list[Bench],
) -> None:
    plant = open_bench(bench, COLD_ZONES | {"TStartPlant": 318.15})
    plant.heat_house()
    values = plant.run(30 * 60)
    assert values["secondary-flow"] == 0
    assert values["dist-flow"] in range(460, 511)
    assert values["store-flow"] == values["dist-flow"]
    assert plant.model.read("storeCharge") < 0
    assert values["hp-odu-pwr"] == 20
    assert values["tank1-depth1-device"] in range(4470, 4501)
    assert values["tank3-depth3-device"] < 4200
    assert values["dist-swt"] > values["dist-rwt"] + 300


@pytest.mark.fmu
def test_with_every_relay_de_energized_a_boiler_house_is_cut_off_from_the_store(
    bench: list[Bench],
) -> None:
    plant = open_bench(bench, COLD_ZONES | {"TStartPlant": 318.15})
    values = plant.run(10 * 60)
    assert [values[name] for name in FLOWS] == [0, 0, 0, 0]
    assert values["hp-odu-pwr"] == 20
    assert values["dist-pump-pwr"] == 60
    assert values["tank1-depth1-device"] in range(4490, 4501)


@pytest.mark.fmu
def test_with_every_relay_de_energized_a_house_with_no_boiler_heats_from_the_store(
    bench: list[Bench],
) -> None:
    plant = open_bench(
        bench,
        COLD_ZONES | {"TStartPlant": 318.15},
        boiler=False,
    )
    values = plant.run(10 * 60)
    assert values["dist-flow"] in range(460, 511)
    assert values["store-flow"] == values["dist-flow"]
    assert values["secondary-flow"] == 0


@pytest.mark.fmu
def test_a_pump_with_nowhere_to_send_water_moves_none_and_still_draws_power(
    bench: list[Bench],
) -> None:
    plant = open_bench(bench, WARM_ZONES)
    plant.open_valve("v1-hx-house-relay")
    plant.close("secondary-pump-relay")
    plant.shut_valve("v2-store-hot-relay")
    values = plant.run(5 * 60)
    assert values["secondary-flow"] == 0
    assert values["store-flow"] == 0
    assert values["secondary-pump-pwr"] == 60


@pytest.mark.fmu
def test_charging_through_v3_warms_the_cold_tank_and_no_other(
    bench: list[Bench],
) -> None:
    plant = open_bench(bench, WARM_ZONES)
    plant.charge()
    plant.shut_valve("v2-store-hot-relay")
    plant.open_valve("v3-store-cold-relay")
    values = plant.run(30 * 60)
    assert values["store-flow"] in range(490, 511)
    assert values["tank3-depth1-device"] > 3300
    for tank in (1, 2):
        for depth in (1, 2, 3):
            assert values[f"tank{tank}-depth{depth}-device"] in range(2990, 3001)


@pytest.mark.fmu
def test_a_charge_reaches_the_store_top_first_and_stays_layered(
    bench: list[Bench],
) -> None:
    plant = open_bench(bench, WARM_ZONES)
    plant.charge()
    values = plant.run(15 * 60)
    down_the_store = [values[name] for name in TANK_DEPTHS]
    assert down_the_store == sorted(down_the_store, reverse=True)
    assert down_the_store[0] - down_the_store[-1] > 500


@pytest.mark.fmu
def test_the_compressor_stops_at_its_leaving_temperature_limit(
    bench: list[Bench],
) -> None:
    plant = open_bench(bench, WARM_ZONES | {"TStartPlant": 313.15})
    plant.charge()
    plant.run(90 * 60)
    assert max(values["hp-lwt"] for values in plant.history) in range(5490, 5511)
    running = [values["hp-odu-pwr"] > 1000 for values in plant.history]
    assert running[0] and not running[-1]
    assert plant.history[-1]["primary-flow"] == 500


@pytest.mark.fmu
def test_colder_weather_makes_the_zones_call_for_longer(bench: list[Bench]) -> None:
    def calling_share(outdoor_k: float) -> float:
        plant = open_bench(bench, {"TOutdoor": outdoor_k})
        plant.charge()
        plant.heat_house()
        plant.run(12 * 3600)
        calls = [values["zone1-living-rm-opto-input"] == 0 for values in plant.history]
        assert True in calls and False in calls
        return sum(calls) / len(calls)

    assert calling_share(263.15) > calling_share(278.15) + 0.2


@pytest.mark.fmu
def test_heat_is_neither_made_nor_lost_across_every_mode(bench: list[Bench]) -> None:
    plant = open_bench(bench, COLD_ZONES)
    initial = plant.model.read("thermalEnergy")
    plant.charge()
    plant.run(3600 + 17)
    plant.heat_house()
    plant.run(3600 + 41)
    plant.stop_charging()
    plant.run(3600)
    plant.shut_valve("v2-store-hot-relay")
    plant.open_valve("v3-store-cold-relay")
    plant.open_valve("v5-boiler-relay")
    plant.run(3600)
    delivered = plant.model.read("heatPumpEnergy")
    assert delivered > 15 * 3.6e6
    assert abs(plant.energy_imbalance(initial)) < 1e-6 * delivered


@pytest.mark.fmu
def test_what_the_plant_does_is_the_same_at_a_one_second_and_a_one_minute_tick(
    bench: list[Bench],
) -> None:
    def day(tick_s: int) -> dict[str, int]:
        plant = open_bench(bench, COLD_ZONES, tick_s=tick_s)
        plant.charge()
        plant.run(2 * 3600 + 17)
        plant.heat_house()
        plant.run(2 * 3600 + 41)
        plant.stop_charging()
        return plant.run(2 * 3600 + 2)

    allowed_by_telemetry = {
        TelemetryName.CelsiusTimes100: 5,
        TelemetryName.GpmTimes100: 2,
        TelemetryName.PowerW: 5,
        TelemetryName.MicroVolts: 1500,
        TelemetryName.BinaryState: 0,
    }
    fine, coarse = day(1), day(60)
    for name, telemetry in layout().telemetry_by_channel.items():
        allowed = allowed_by_telemetry[telemetry]
        assert abs(coarse[name] - fine[name]) <= allowed, name


@pytest.mark.fmu
def test_an_actuation_takes_effect_at_the_instant_it_is_stamped(
    bench: list[Bench],
) -> None:
    stepped = open_bench(bench, WARM_ZONES)
    stepped.run(30)
    stepped.charge()
    stepped.tick_s = 30
    at_the_minute = stepped.run(30)

    stamped = open_bench(bench, WARM_ZONES)
    stamped.now_ms = START_MS + 30_000
    stamped.charge()
    assert stamped.model.step(START_MS + 60_000) == at_the_minute
    assert at_the_minute["secondary-flow"] > 0


@pytest.mark.fmu
def test_an_actuation_stamped_ahead_of_the_plants_clock_runs_the_model_no_further_than_now(
    bench: list[Bench],
) -> None:
    ahead = open_bench(bench, WARM_ZONES)
    ahead.actuate("hp-scada-ops-relay", ChangeRelayPin.Energize, START_MS + 3_600_000)
    assert ahead.model.time_s == 0.0
    assert ahead.model.read("hpEnable") == 1.0


@pytest.mark.fmu
def test_a_relay_the_plant_does_not_model_moves_nothing(bench: list[Bench]) -> None:
    quiet = open_bench(bench, COLD_ZONES)
    told = open_bench(bench, COLD_ZONES)
    told.energize("vdc-relay", "zone1-living-rm-ops-relay")
    assert told.run(600) == quiet.run(600)


@pytest.mark.fmu
def test_an_override_replaces_the_fmus_own_value(bench: list[Bench]) -> None:
    def charging(overrides: dict[str, float]) -> Bench:
        plant = open_bench(bench, WARM_ZONES | overrides)
        plant.charge()
        plant.run(10 * 60)
        return plant

    def approach(plant: Bench) -> int:
        values = plant.history[-1]
        return values["hp-lwt"] - values["secondary-lwt"]

    def heat_per_watt(plant: Bench) -> float:
        return plant.model.read("heatPumpHeat") / plant.history[-1]["hp-odu-pwr"]

    as_built = charging({})
    assert approach(charging({"UAExchanger": 600.0})) > approach(as_built) + 300
    tight_pipework = charging({"dpSecondaryNominal": 60e3})
    assert tight_pipework.history[-1]["secondary-flow"] in range(200, 301)
    assert heat_per_watt(charging({"TOutdoor": 283.15})) > heat_per_watt(as_built) + 0.5
    flat_cop = {
        f"COPTable[{row},{col}]": 2.0 for row in (1, 2, 3, 4) for col in (1, 2, 3)
    }
    assert 1.9 < heat_per_watt(charging(flat_cop)) < 2.0


@pytest.mark.fmu
@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"UAExchangr": 600.0}, "UAExchangr is not a parameter"),
        ({"v1Position": 1.0}, "v1Position is not a parameter"),
        ({"hpLwt": 300.0}, "hpLwt is not a parameter"),
        ({"layoutType": 1.0}, "layoutType is not a parameter"),
    ],
    ids=["unknown", "relay-driven", "an-output", "layout-type"],
)
def test_an_override_of_what_cannot_be_set_is_refused_by_name(
    overrides: Mapping[str, float], message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        Bench(overrides)


@pytest.mark.fmu
def test_a_channel_the_plant_has_no_value_for_is_refused_by_name() -> None:
    house0 = load_plant_layout(HAZEL_PATH)
    with pytest.raises(ValueError, match="no value for: buffer-depth1-device"):
        FmuPlantModel(
            fmu_path=FMU_PATH,
            telemetry_by_channel=house0.telemetry_by_channel,
            variable_by_channel=variable_by_channel(house0),
            encoding_by_channel={},
            effect_by_relay={},
            overrides={},
            start_ms=START_MS,
        )


@pytest.mark.fmu
def test_a_channel_in_an_encoding_the_plant_cannot_write_is_refused_by_name() -> None:
    katahdin = layout()
    with pytest.raises(ValueError, match=r"hp-lwt is MicroVolts.*hpLwt \(K\)"):
        katahdin_model(
            fmu_path=FMU_PATH,
            layout=katahdin._replace(
                telemetry_by_channel=katahdin.telemetry_by_channel
                | {"hp-lwt": TelemetryName.MicroVolts}
            ),
            overrides={},
            start_ms=START_MS,
        )


@pytest.mark.fmu
def test_a_house_with_another_number_of_zones_is_refused() -> None:
    with pytest.raises(ValueError, match="2 zone circuits and .* models 4 zones"):
        katahdin_model(
            fmu_path=FMU_PATH,
            layout=plant_layout(adjusted(two_circuits)),
            overrides={},
            start_ms=START_MS,
        )


@pytest.mark.fmu
def test_a_house0_fmu_is_refused_for_a_katahdin_layout() -> None:
    word = load_layout(LARCH_PATH)
    with pytest.raises(
        ValueError,
        match="BeechPlant.fmu is for gw.house0.layout, and the layout is "
        "gw.katahdin.layout",
    ):
        fmu_model(
            word,
            fmu_path=BEECH_FMU_PATH,
            layout=plant_layout(word),
            overrides={},
            start_ms=START_MS,
        )


@pytest.mark.live
@pytest.mark.fmu
def test_a_katahdin_plant_answers_its_scada_across_the_broker(tmp_path: Path) -> None:
    katahdin = layout()
    plant_alias = katahdin.g_node.alias
    assert (plant_alias, katahdin.scada_alias) == (
        f"{LARCH_ALIAS}.ta",
        f"{LARCH_ALIAS}.scada",
    )
    actuation_key = actuation_binding_key(katahdin.scada_alias, plant_alias)
    clock = [START_MS]
    model = katahdin_model(
        fmu_path=FMU_PATH, layout=katahdin, overrides=WARM_ZONES, start_ms=START_MS
    )
    plant = SimulatedPlant(
        settings=GwtaSettings(
            service_alias=plant_alias,
            g_node_path=write_g_node_json(tmp_path / "g.node.gt.json", katahdin.g_node),
        ),
        layout=katahdin,
        model=model,
        now_ms=lambda: clock[0],
    )
    url = plant.settings.rabbit.url.get_secret_value()
    provision_topology(url)
    listener = Listener(
        url,
        WrappedRoutingEnvelope(
            type_name="sim.plant.flux",
            from_alias=plant_alias,
            to_class_token=lrh(katahdin.scada_alias),
        ).routing_key,
    )

    def next_flux() -> dict[str, int]:
        plant.emit_flux()
        _, body = listener.next_body(timeout_s=5)
        _, payload = unwrap_bytes(body)
        flux = SemaCodec().from_dict(payload, expect=SimPlantFlux)
        assert flux.scada_read_time_unix_ms == clock[0]
        return dict(zip(flux.channel_name_list, flux.value_list, strict=True))

    def energize(relay: str, variable: str) -> None:
        payload = SimPlantActuation(
            relay_name=relay,
            action=ChangeRelayPin.Energize,
            actuation_time_unix_ms=clock[0],
            actual_time_utc="2026-11-11T15:00:00.000Z",
        ).to_dict()
        body = wrap_bytes(
            src=katahdin.scada_alias,
            dst=plant_alias,
            inner_type_name="sim.plant.actuation",
            inner_payload_dict=payload,
        )
        deadline = time.time() + 5
        while time.time() < deadline:
            listener.publish(actuation_key, body)
            time.sleep(0.1)
            with plant.model_lock:
                if model.read(variable) == 1.0:
                    return
        raise AssertionError(f"{relay} never reached the plant")

    plant.start()
    try:
        wait_for_consuming(plant)
        at_rest = next_flux()
        assert set(at_rest) == set(katahdin.telemetry_by_channel)
        assert at_rest["secondary-flow"] == 0
        assert at_rest["hp-odu-pwr"] == 20

        energize("v1-hx-house-relay", "v1Position")
        energize("secondary-pump-relay", "secondaryPumpOn")
        energize("hp-scada-ops-relay", "hpEnable")
        clock[0] += 20 * 60 * 1000
        charging = next_flux()
        assert charging["secondary-flow"] in range(490, 511)
        assert charging["store-flow"] == charging["secondary-flow"]
        assert charging["tank1-depth1-device"] > at_rest["tank1-depth1-device"] + 300
        assert charging["hp-odu-pwr"] > 3000
    finally:
        plant.stop()
        listener.close()
        model.close()
