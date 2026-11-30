"""A plant model whose physics is a co-simulation FMU (FMI 2.0).

The FMU is the plant in SI units and knows nothing of channels or relays.
This module is its edge: a relay actuation becomes an input value at the
instant the relay moved, an output becomes a channel reading in the
channel's encoding, and simulated time advances to whatever instant the
caller names.
"""

import logging
import shutil
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import NamedTuple

from fmpy import extract, read_model_description
from fmpy.fmi2 import FMU2Slave

from gwta.plant_layout import PlantLayout
from gwta.plant_model import PlantModel
from gwta.sema.enums import ChangeRelayPin, RelayClosedOrOpen, TelemetryName
from gwta.sema.property_format import SpaceheatName, UTCMilliseconds
from gwta.sema.types import SimPlantActuation

LOGGER = logging.getLogger(__name__)

# An FMU built by OpenModelica looks for its own events (a thermostat
# closing, a compressor cutting out) only at the end of a step, so a long
# advance is taken in pieces no longer than this and what the model does
# stays the same whatever cadence the caller keeps.
MAX_FMU_STEP_S = 5.0

# Fixed String parameter every plant FMU declares: the layout word it was
# built for. Compared with the loaded layout before any channel is bound.
LAYOUT_TYPE_PARAMETER = "layoutType"

KELVIN_AT_0_C = 273.15
M3_PER_S_PER_GPM = 6.30902e-5

# Channel-name endings that share one tank or buffer depth's FMU output:
# the depth itself, the module's temperature, and the thermistor voltage.
DEPTH_SUFFIXES = ("", "-device", "-micro-v")

ENCODER_BY_UNIT_AND_TELEMETRY: dict[
    tuple[str | None, TelemetryName], Callable[[float], int]
] = {
    ("K", TelemetryName.CelsiusTimes100): lambda k: round((k - KELVIN_AT_0_C) * 100),
    ("K", TelemetryName.WaterTempCTimes1000): lambda k: round(
        (k - KELVIN_AT_0_C) * 1000
    ),
    ("K", TelemetryName.AirTempCTimes1000): lambda k: round((k - KELVIN_AT_0_C) * 1000),
    ("m3/s", TelemetryName.GpmTimes100): lambda q: round(q / M3_PER_S_PER_GPM * 100),
    ("W", TelemetryName.PowerW): round,
}


class DeviceEncoding(NamedTuple):
    """How a sensing device turns a plant value into what its channel
    carries, where that is the device's own reading and not a change of
    unit: the unit it takes the value in and the conversion."""

    unit: str
    encode: Callable[[float], int]


class RelayEffect(NamedTuple):
    """What one relay does to the plant: the FMU input it drives and the
    value that input takes in each of the relay's two states."""

    variable: str
    energized: float
    de_energized: float


class StateEffect(NamedTuple):
    """What one relay does to the plant: the FMU input it drives and the
    value that input takes in each of the relay's two states, by the
    state's name in the relay's relay.control.config."""

    variable: str
    value_by_state: Mapping[str, float]


CONTACT = {
    RelayClosedOrOpen.RelayClosed.value: 1.0,
    RelayClosedOrOpen.RelayOpen.value: 0.0,
}


def layout_type_of(fmu_path: Path) -> str:
    """The layout word the FMU was built for, from its fixed String
    parameter. Refused if the FMU does not declare one."""
    variable = next(
        (
            v
            for v in read_model_description(str(fmu_path)).modelVariables
            if v.name == LAYOUT_TYPE_PARAMETER
        ),
        None,
    )
    if variable is None or variable.type != "String" or not variable.start:
        raise ValueError(f"{fmu_path.name} does not declare its layout type")
    return variable.start


def require_layout_type(fmu_path: Path, layout_type: str) -> None:
    """Refuse an FMU built for another layout word than the one loaded."""
    declared = layout_type_of(fmu_path)
    if declared != layout_type:
        raise ValueError(
            f"{fmu_path.name} is for {declared}, and the layout is {layout_type}"
        )


def relay_effects(
    layout: PlantLayout, state_effects: Mapping[SpaceheatName, StateEffect]
) -> dict[SpaceheatName, RelayEffect]:
    """What each relay in `state_effects` drives. Which of a relay's two
    states it is in when energized is the layout's to say, and a layout that
    does not say it for a relay the model needs is refused."""
    effects: dict[SpaceheatName, RelayEffect] = {}
    for relay, effect in state_effects.items():
        config = layout.config_by_relay.get(relay)
        if config is None or {
            config.energized_state,
            config.de_energized_state,
        } != set(effect.value_by_state):
            raise ValueError(
                f"the layout does not say which of {relay}'s positions is "
                f"{' and which '.join(effect.value_by_state)}"
            )
        effects[relay] = RelayEffect(
            effect.variable,
            energized=effect.value_by_state[config.energized_state],
            de_energized=effect.value_by_state[config.de_energized_state],
        )
    return effects


class FmuPlantModel(PlantModel):
    """One running instance of an FMU, started with every relay
    de-energized. `variable_by_channel` names the FMU output each channel
    reads. A channel in `encoding_by_channel` is encoded as its sensing
    device does and every other one by its telemetry. `effect_by_relay`
    names what each relay drives, and a relay it leaves out moves nothing.
    `overrides` replace the FMU's own values for
    parameters, and for inputs that no relay drives, before the run
    starts."""

    def __init__(
        self,
        *,
        fmu_path: Path,
        telemetry_by_channel: Mapping[SpaceheatName, TelemetryName],
        variable_by_channel: Mapping[SpaceheatName, str],
        encoding_by_channel: Mapping[SpaceheatName, DeviceEncoding],
        effect_by_relay: Mapping[SpaceheatName, RelayEffect],
        overrides: Mapping[str, float],
        start_ms: UTCMilliseconds,
    ) -> None:
        description = read_model_description(str(fmu_path))
        if description.coSimulation is None:
            raise ValueError(f"{fmu_path} is not a co-simulation FMU")
        variables = {v.name: v for v in description.modelVariables}

        unbound = sorted(set(telemetry_by_channel) - set(variable_by_channel))
        if unbound:
            raise ValueError(f"the plant has no value for: {', '.join(unbound)}")
        self.reference_by_channel: dict[SpaceheatName, int] = {}
        self.encoder_by_channel: dict[SpaceheatName, Callable[[float], int]] = {}
        for channel, telemetry in telemetry_by_channel.items():
            name = variable_by_channel[channel]
            variable = variables.get(name)
            if variable is None or variable.causality != "output":
                raise ValueError(
                    f"{channel} reads {name}, which is no output of {fmu_path.name}"
                )
            encoding = encoding_by_channel.get(channel)
            if encoding is None:
                encoder = ENCODER_BY_UNIT_AND_TELEMETRY.get((variable.unit, telemetry))
            elif encoding.unit == variable.unit:
                encoder = encoding.encode
            else:
                raise ValueError(
                    f"{channel} is encoded from {encoding.unit}, and {name} is "
                    f"in {variable.unit}"
                )
            if encoder is None:
                raise ValueError(
                    f"{channel} is {telemetry.value}, and no encoding takes "
                    f"{name} ({variable.unit}) to it"
                )
            self.reference_by_channel[channel] = variable.valueReference
            self.encoder_by_channel[channel] = encoder

        self.effect_by_relay = dict(effect_by_relay)
        driven = {effect.variable for effect in self.effect_by_relay.values()}
        for relay, effect in self.effect_by_relay.items():
            variable = variables.get(effect.variable)
            if variable is None or variable.causality != "input":
                raise ValueError(
                    f"{relay} drives {effect.variable}, which is no input of "
                    f"{fmu_path.name}"
                )
        for name in overrides:
            variable = variables.get(name)
            settable = (
                variable is not None
                and variable.type == "Real"
                and (
                    variable.causality == "parameter"
                    or (variable.causality == "input" and name not in driven)
                )
            )
            if not settable:
                raise ValueError(
                    f"{name} is not a parameter of {fmu_path.name}, nor an input "
                    "that no relay drives"
                )
        self.reference_by_variable = {
            name: variable.valueReference for name, variable in variables.items()
        }

        self.start_ms = start_ms
        self.time_s = 0.0
        self.fmu: FMU2Slave | None = None
        self.unzip_directory: str | None = None
        self._instantiated = False
        try:
            self.unzip_directory = str(extract(str(fmu_path)))
            slave = FMU2Slave(
                guid=description.guid,
                unzipDirectory=self.unzip_directory,
                modelIdentifier=description.coSimulation.modelIdentifier,
                instanceName=fmu_path.stem,
            )
            slave.instantiate()
            self.fmu = slave
            self._instantiated = True
            slave.setupExperiment(startTime=0.0)
            self.set_values(
                dict(overrides)
                | {
                    effect.variable: effect.de_energized
                    for effect in self.effect_by_relay.values()
                }
            )
            slave.enterInitializationMode()
            slave.exitInitializationMode()
        except BaseException:
            self.close()
            raise

    def _slave(self) -> FMU2Slave:
        fmu = self.fmu
        if fmu is None:
            raise RuntimeError("the FMU is closed")
        return fmu

    def set_values(self, value_by_variable: Mapping[str, float]) -> None:
        if value_by_variable:
            self._slave().setReal(
                [self.reference_by_variable[name] for name in value_by_variable],
                list(value_by_variable.values()),
            )

    def advance_to(self, now_ms: UTCMilliseconds) -> None:
        """Run the FMU up to now_ms. Time does not run backwards: an instant
        the model is already past leaves it where it is."""
        target_s = (now_ms - self.start_ms) / 1000
        while self.time_s < target_s:
            step_s = min(MAX_FMU_STEP_S, target_s - self.time_s)
            self._slave().doStep(
                currentCommunicationPoint=self.time_s, communicationStepSize=step_s
            )
            self.time_s += step_s

    def step(self, now_ms: UTCMilliseconds) -> dict[SpaceheatName, int]:
        self.advance_to(now_ms)
        values = self._slave().getReal(list(self.reference_by_channel.values()))
        return {
            channel: self.encoder_by_channel[channel](value)
            for channel, value in zip(self.reference_by_channel, values, strict=True)
        }

    def actuate(self, actuation: SimPlantActuation, now_ms: UTCMilliseconds) -> None:
        """Run the model to the actuation's instant, or to now_ms when the
        actuation is stamped ahead of the plant's clock, then set the relay's
        input."""
        effect = self.effect_by_relay.get(actuation.relay_name)
        if effect is None:
            return
        self.advance_to(min(actuation.actuation_time_unix_ms, now_ms))
        energized = actuation.action == ChangeRelayPin.Energize
        self.set_values(
            {effect.variable: effect.energized if energized else effect.de_energized}
        )

    def read(self, variable: str) -> float:
        """The present value of any FMU variable, in the FMU's own unit."""
        [value] = self._slave().getReal([self.reference_by_variable[variable]])
        return value

    def close(self) -> None:
        """Release the slave and the unzipped FMU. Safe when startup failed
        part way, and when called again."""
        fmu = self.fmu
        unzip = self.unzip_directory
        instantiated = self._instantiated
        self.fmu = None
        self.unzip_directory = None
        self._instantiated = False
        if instantiated and fmu is not None:
            try:
                fmu.terminate()
            except Exception:
                LOGGER.warning("FMU terminate failed", exc_info=True)
            try:
                fmu.freeInstance()
            except Exception:
                LOGGER.warning("FMU freeInstance failed", exc_info=True)
        if unzip is not None:
            shutil.rmtree(unzip, ignore_errors=True)
