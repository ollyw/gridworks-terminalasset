"""A House0 plant on a test's own clock, driven as a scada drives it."""

from collections.abc import Mapping
from pathlib import Path

import pytest

from gwta.house0 import SourceSide, house0_model
from gwta.plant_layout import load_plant_layout
from gwta.sema.enums import ChangeRelayPin
from gwta.sema.types import SimPlantActuation

START_MS = 1_794_300_000_000


class House0Bench:
    """One plant and the clock it is stepped by, started with every relay
    de-energized. `history` holds what the plant showed at each tick."""

    def __init__(
        self,
        *,
        fmu_path: Path,
        layout_path: Path,
        source: SourceSide,
        overrides: Mapping[str, float],
        tick_s: int,
    ) -> None:
        if not fmu_path.exists():
            pytest.fail(f"{fmu_path} is missing: run scripts/build_fmu.sh")
        self.layout = load_plant_layout(layout_path)
        self.model = house0_model(
            fmu_path=fmu_path,
            layout=self.layout,
            source=source,
            overrides=overrides,
            start_ms=START_MS,
        )
        self.now_ms = START_MS
        self.tick_s = tick_s
        self.history: list[dict[str, int]] = []

    def put(self, relay: str, state: str) -> None:
        """Bring a relay to the state the layout gives that name."""
        config = self.layout.config_by_relay[relay]
        action = {
            config.energized_state: ChangeRelayPin.Energize,
            config.de_energized_state: ChangeRelayPin.DeEnergize,
        }[state]
        self.model.actuate(
            SimPlantActuation(
                relay_name=relay,
                action=action,
                actuation_time_unix_ms=self.now_ms,
                actual_time_utc="2026-11-11T15:00:00.000Z",
            ),
            self.now_ms,
        )

    def run(self, seconds: int) -> dict[str, int]:
        end_ms = self.now_ms + seconds * 1000
        while self.now_ms < end_ms:
            self.now_ms = min(self.now_ms + self.tick_s * 1000, end_ms)
            self.history.append(self.model.step(self.now_ms))
        return self.history[-1]

    def energy_imbalance(self, initial_energy: float) -> float:
        return (self.model.read("thermalEnergy") - initial_energy) - (
            self.model.read("heatPumpEnergy")
            + self.model.read("boilerEnergy")
            - self.model.read("lossEnergy")
        )
