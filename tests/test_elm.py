"""The House0 plant with no Siegenthaler loop, driven as a scada drives it:
relays in, channel readings out. The house is a simulated Elm: a
gw.house0.no.sieg layout whose every sensing device is simulated, with Elm's
four zones and three store tanks."""

from collections.abc import Iterator, Mapping
from pathlib import Path

import pytest

from gwta.house0 import (
    NO_SIEG_SOURCE,
    effect_by_relay,
    house0_model,
    variable_by_channel,
)
from gwta.plant import fmu_model
from gwta.plant_layout import PlantLayout, load_layout, load_plant_layout, plant_layout
from house0_bench import START_MS, House0Bench

BUILD = Path(__file__).parent.parent / "build"
FMU_PATH = BUILD / "ElmPlant.fmu"
BEECH_FMU_PATH = BUILD / "BeechPlant.fmu"
CONFIG = Path(__file__).parent / "config"
ELM_PATH = CONFIG / "gw.house0.no.sieg.elm.layout.json"
HAZEL_PATH = CONFIG / "gw.house0.no.sieg.hazel.layout.json"

ZONES = (
    "zone1-living-kitchen",
    "zone2-bedrooms",
    "zone3-garage",
    "zone4-master-bedrm",
)
HELD_BY_SCADA = (
    "hp-failsafe-relay",
    "aquastat-ctrl-relay",
    *(f"{zone}-failsafe-relay" for zone in ZONES),
)
SECONDARY_PUMP_RELAYS = ("secondary-pump-relay", "secondary-pump-hack-relay")
CALL_W = 175
STANDBY_W = 20
COMPRESSOR_DELAY_S = 65

WARM_ZONES = {f"TStartZone[{zone}]": 295.15 for zone in range(1, 5)}
COLD_ZONES = {f"TStartZone[{zone}]": 288.15 for zone in range(1, 5)}


def layout() -> PlantLayout:
    return load_plant_layout(ELM_PATH)


class Bench(House0Bench):
    """An Elm plant. A scada in charge holds every call itself and makes
    none; with none in charge every relay is de-energized."""

    def __init__(
        self,
        overrides: Mapping[str, float],
        tick_s: int = 60,
        scada_in_charge: bool = True,
    ) -> None:
        super().__init__(
            fmu_path=FMU_PATH,
            layout_path=ELM_PATH,
            source=NO_SIEG_SOURCE,
            overrides=overrides,
            tick_s=tick_s,
        )
        if scada_in_charge:
            for relay in HELD_BY_SCADA:
                self.put(relay, "Scada")
            self.put("hp-scada-ops-relay", "RelayOpen")

    def run_secondary_pump(self, state: str) -> None:
        for relay in SECONDARY_PUMP_RELAYS:
            self.put(relay, state)

    def heat_from_heat_pump(self) -> None:
        self.put("hp-scada-ops-relay", "RelayClosed")
        self.run_secondary_pump("RelayClosed")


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
    tick_s: int = 60,
    scada_in_charge: bool = True,
) -> Bench:
    opened.append(Bench(overrides, tick_s, scada_in_charge))
    return opened[-1]


def test_every_channel_of_the_house_reads_an_fmu_output() -> None:
    variables = variable_by_channel(layout(), NO_SIEG_SOURCE)
    assert variables["hp-lwt"] == "hpLwt"
    assert variables["secondary-lwt"] == "secondaryLwt"
    assert variables["secondary-ewt"] == "secondaryEwt"
    assert variables["secondary-flow"] == "secondaryFlow"
    assert variables["secondary-pump-pwr"] == "secondaryPumpPower"
    assert variables["primary-flow-hz"] == "primaryFlow"
    assert variables["buffer-depth2-device"] == "bufferDepth[2]"
    assert variables["tank3-depth3-micro-v"] == "tankDepth[3,3]"
    assert variables["zone4-master-bedrm-whitewire-pwr"] == "zoneCallPower[4]"
    assert variables["zone3-garage-temp"] == "zoneTemperature[3]"
    assert "sieg-flow" not in variables
    assert "hp-idu-pwr" not in variables
    assert set(layout().telemetry_by_channel) <= set(variables)


def test_relays_rest_with_the_boiler_heating_the_house() -> None:
    effects = effect_by_relay(layout(), NO_SIEG_SOURCE)
    resting = {
        relay: (effect.variable, effect.de_energized)
        for relay, effect in effects.items()
    }
    assert resting == {
        "hp-failsafe-relay": ("hpScadaControl", 0.0),
        "hp-scada-ops-relay": ("hpEnable", 1.0),
        "aquastat-ctrl-relay": ("boilerScadaControl", 0.0),
        "secondary-pump-relay": ("secondaryPumpOn", 0.0),
        "secondary-pump-hack-relay": ("secondaryPumpFeed", 0.0),
        "charge-discharge-relay": ("valvedToCharge", 0.0),
        "store-pump-relay": ("storePumpOn", 0.0),
        **{
            f"{zone}-failsafe-relay": (f"zoneScadaControl[{i}]", 0.0)
            for i, zone in enumerate(ZONES, 1)
        },
        **{
            f"{zone}-ops-relay": (f"zoneScadaCall[{i}]", 0.0)
            for i, zone in enumerate(ZONES, 1)
        },
    }
    assert set(layout().relay_names) - set(effects) == {
        "vdc-relay",
        "tstat-common-relay",
    }


def test_a_house_with_no_hack_relay_is_refused() -> None:
    house = layout()
    without = {
        name: config
        for name, config in house.config_by_relay.items()
        if name != "secondary-pump-hack-relay"
    }
    with pytest.raises(
        ValueError,
        match="does not say which of secondary-pump-hack-relay's positions is "
        "RelayClosed and which RelayOpen",
    ):
        effect_by_relay(house._replace(config_by_relay=without), NO_SIEG_SOURCE)


@pytest.mark.fmu
def test_a_house0_no_sieg_layout_is_run_from_the_fmu_it_is_given() -> None:
    word = load_layout(ELM_PATH)
    model = fmu_model(
        word,
        fmu_path=FMU_PATH,
        layout=plant_layout(word),
        overrides={},
        start_ms=START_MS,
    )
    try:
        assert set(model.step(START_MS + 5000)) == set(layout().telemetry_by_channel)
    finally:
        model.close()


@pytest.mark.fmu
def test_a_siegenthaler_loop_fmu_is_refused_for_elm() -> None:
    word = load_layout(ELM_PATH)
    with pytest.raises(
        ValueError,
        match="BeechPlant.fmu is for gw.house0.layout, and the layout is "
        "gw.house0.no.sieg",
    ):
        fmu_model(
            word,
            fmu_path=BEECH_FMU_PATH,
            layout=plant_layout(word),
            overrides={},
            start_ms=START_MS,
        )


@pytest.mark.fmu
def test_a_house_of_another_size_is_refused() -> None:
    with pytest.raises(
        ValueError,
        match="1 zone circuits and 1 store tanks, and ElmPlant.fmu models "
        "4 zones and 3 tanks",
    ):
        house0_model(
            fmu_path=FMU_PATH,
            layout=load_plant_layout(HAZEL_PATH),
            source=NO_SIEG_SOURCE,
            overrides={},
            start_ms=START_MS,
        )


@pytest.mark.fmu
def test_a_plant_at_rest_reports_every_channel_and_moves_no_water(
    bench: list[Bench],
) -> None:
    plant = open_bench(bench, WARM_ZONES)
    values = plant.run(30 * 60)
    assert set(values) == set(plant.layout.telemetry_by_channel)
    for flow in ("primary-flow", "secondary-flow", "dist-flow", "store-flow"):
        assert values[flow] == 0
    for flow in ("primary-flow", "dist-flow", "store-flow"):
        assert values[f"{flow}-hz"] == 0
    assert values["hp-odu-pwr"] == STANDBY_W
    for pump in ("primary", "secondary", "store", "dist"):
        assert values[f"{pump}-pump-pwr"] == 0
    for zone in ZONES:
        assert values[f"{zone}-whitewire-pwr"] == 0
    assert 2000 < values["hp-lwt"] < 3020


@pytest.mark.fmu
def test_the_compressor_starts_a_minute_after_the_call_and_the_glycol_pump_at_once(
    bench: list[Bench],
) -> None:
    plant = open_bench(bench, WARM_ZONES, tick_s=5)
    plant.heat_from_heat_pump()
    waiting = plant.run(COMPRESSOR_DELAY_S - 5)
    assert waiting["primary-flow"] > 450
    assert waiting["primary-pump-pwr"] == 80
    assert waiting["hp-odu-pwr"] == STANDBY_W
    assert plant.model.read("heatPumpEnergy") == pytest.approx(0, abs=1)
    started = plant.run(30)
    assert started["hp-odu-pwr"] > 400
    running = plant.run(10 * 60)
    assert running["hp-odu-pwr"] > 2000
    assert running["hp-lwt"] > running["hp-ewt"] + 200


@pytest.mark.fmu
def test_the_draw_is_under_400_w_a_minute_after_the_call_drops(
    bench: list[Bench],
) -> None:
    plant = open_bench(bench, WARM_ZONES, tick_s=5)
    plant.heat_from_heat_pump()
    assert plant.run(10 * 60)["hp-odu-pwr"] > 2000
    plant.put("hp-scada-ops-relay", "RelayOpen")
    assert plant.run(10)["hp-odu-pwr"] > 400
    stopped = plant.run(50)
    assert STANDBY_W < stopped["hp-odu-pwr"] < 400
    assert stopped["primary-flow"] == 0
    assert stopped["primary-pump-pwr"] == 0
    assert plant.run(5 * 60)["hp-odu-pwr"] == STANDBY_W


@pytest.mark.fmu
def test_a_call_dropped_before_the_compressor_starts_runs_the_delay_again(
    bench: list[Bench],
) -> None:
    plant = open_bench(bench, WARM_ZONES, tick_s=5)
    plant.heat_from_heat_pump()
    plant.run(COMPRESSOR_DELAY_S - 15)
    plant.put("hp-scada-ops-relay", "RelayOpen")
    plant.run(5)
    plant.put("hp-scada-ops-relay", "RelayClosed")
    assert plant.run(COMPRESSOR_DELAY_S - 5)["hp-odu-pwr"] == STANDBY_W
    assert plant.run(30)["hp-odu-pwr"] > 400


@pytest.mark.fmu
@pytest.mark.parametrize("closed", SECONDARY_PUMP_RELAYS)
def test_the_secondary_pump_runs_only_with_both_its_relays_closed(
    bench: list[Bench], closed: str
) -> None:
    plant = open_bench(bench, WARM_ZONES)
    plant.put(closed, "RelayClosed")
    one = plant.run(5 * 60)
    assert one["secondary-flow"] == 0
    assert one["secondary-pump-pwr"] == 0
    plant.run_secondary_pump("RelayClosed")
    both = plant.run(5 * 60)
    assert both["secondary-flow"] > 300
    assert both["secondary-pump-pwr"] == 60
    plant.put(closed, "RelayOpen")
    assert plant.run(5 * 60)["secondary-flow"] == 0


@pytest.mark.fmu
def test_the_heat_pump_heats_the_buffer_through_the_exchanger(
    bench: list[Bench],
) -> None:
    plant = open_bench(bench, WARM_ZONES)
    start = plant.run(60)
    plant.heat_from_heat_pump()
    values = plant.run(60 * 60)
    assert values["hp-lwt"] > values["secondary-lwt"] > values["secondary-ewt"]
    assert values["hp-lwt"] > values["hp-ewt"] > values["secondary-ewt"]
    assert values["buffer-hot-pipe"] > start["buffer-hot-pipe"] + 500
    assert values["buffer-depth1-device"] > start["buffer-depth1-device"] + 500
    assert values["store-flow"] == 0
    assert values["tank1-depth1-device"] <= start["tank1-depth1-device"] + 100


@pytest.mark.fmu
def test_heat_the_exchanger_cannot_take_away_stops_the_compressor(
    bench: list[Bench],
) -> None:
    plant = open_bench(bench, WARM_ZONES)
    plant.put("hp-scada-ops-relay", "RelayClosed")
    plant.run(60 * 60)
    assert max(seen["hp-lwt"] for seen in plant.history) < 6200
    assert STANDBY_W in {seen["hp-odu-pwr"] for seen in plant.history[10:]}
    assert plant.history[-1]["secondary-flow"] == 0


@pytest.mark.fmu
def test_the_heat_pumps_call_does_not_reach_it_while_its_aquastat_holds_it(
    bench: list[Bench],
) -> None:
    plant = open_bench(bench, WARM_ZONES)
    plant.put("hp-failsafe-relay", "BufferTankAquastat")
    plant.heat_from_heat_pump()
    values = plant.run(10 * 60)
    assert values["secondary-flow"] > 300
    assert values["primary-flow"] == 0
    assert values["hp-odu-pwr"] == STANDBY_W


@pytest.mark.fmu
def test_with_no_scada_the_boiler_heats_the_house(bench: list[Bench]) -> None:
    plant = open_bench(bench, COLD_ZONES, scada_in_charge=False)
    start = plant.run(5)
    values = plant.run(2 * 3600)
    assert plant.model.read("boilerEnergy") > 20e6
    assert plant.model.read("heatPumpEnergy") == pytest.approx(0, abs=1)
    assert values["primary-flow"] == 0
    assert values["secondary-flow"] == 0
    assert values["buffer-depth2-device"] > start["buffer-depth2-device"] + 1000
    for zone in ZONES:
        assert CALL_W in {seen[f"{zone}-whitewire-pwr"] for seen in plant.history}
        assert values[f"{zone}-temp"] > start[f"{zone}-temp"]
    assert max(seen["dist-flow"] for seen in plant.history) > 250
    assert values["dist-swt"] > start["dist-swt"] + 1000


@pytest.mark.fmu
def test_the_store_charges_from_the_heat_pump_and_discharges_to_the_house(
    bench: list[Bench],
) -> None:
    plant = open_bench(bench, COLD_ZONES)
    plant.put("charge-discharge-relay", "ChargingStore")
    plant.heat_from_heat_pump()
    start = plant.run(60)
    charged = plant.run(2 * 3600)
    assert plant.model.read("storeCharge") > 2e-4
    assert charged["store-flow"] == 0
    assert charged["tank1-depth1-device"] > start["tank1-depth1-device"] + 1000
    assert charged["store-hot-pipe"] > charged["store-cold-pipe"]
    assert charged["buffer-depth1-device"] <= start["buffer-depth1-device"] + 100

    plant.put("hp-scada-ops-relay", "RelayOpen")
    plant.run_secondary_pump("RelayOpen")
    plant.put("charge-discharge-relay", "DischargingStore")
    plant.put("store-pump-relay", "RelayClosed")
    for zone in ZONES:
        plant.put(f"{zone}-ops-relay", "RelayClosed")
    discharged = plant.run(30 * 60)
    assert discharged["store-flow"] > 200
    assert discharged["store-pump-pwr"] > 0
    assert discharged["secondary-flow"] == 0
    assert plant.model.read("storeCharge") < -1e-4
    assert discharged["dist-flow"] > 250
    assert discharged["buffer-depth1-device"] > charged["buffer-depth1-device"] + 500
    assert discharged["tank1-depth1-device"] < charged["tank1-depth1-device"]


@pytest.mark.fmu
def test_a_zone_the_scada_holds_calls_only_when_the_scada_calls_it(
    bench: list[Bench],
) -> None:
    plant = open_bench(bench, COLD_ZONES)
    held = plant.run(30 * 60)
    for zone in ZONES:
        assert held[f"{zone}-whitewire-pwr"] == 0
    assert held["dist-flow"] == 0
    plant.put("zone3-garage-ops-relay", "RelayClosed")
    called = plant.run(5 * 60)
    assert called["zone3-garage-whitewire-pwr"] == CALL_W
    assert called["zone1-living-kitchen-whitewire-pwr"] == 0
    assert called["dist-flow"] > 50
    assert called["dist-pump-pwr"] > 0


@pytest.mark.fmu
def test_heat_is_neither_made_nor_lost_but_by_the_heat_pump_the_boiler_and_the_losses(
    bench: list[Bench],
) -> None:
    plant = open_bench(bench, COLD_ZONES, scada_in_charge=False)
    initial = plant.model.read("thermalEnergy")
    plant.run(3600)
    for relay in HELD_BY_SCADA:
        plant.put(relay, "Scada")
    plant.put("charge-discharge-relay", "ChargingStore")
    plant.run_secondary_pump("RelayClosed")
    plant.run(2 * 3600)
    plant.put("zone1-living-kitchen-ops-relay", "RelayClosed")
    plant.put("charge-discharge-relay", "DischargingStore")
    plant.put("store-pump-relay", "RelayClosed")
    plant.run(3600)
    assert plant.model.read("boilerEnergy") > 1e6
    assert plant.model.read("heatPumpEnergy") > 1e6
    assert abs(plant.energy_imbalance(initial)) < 1e4
