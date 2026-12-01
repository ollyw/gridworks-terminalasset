# gridworks-terminalasset

A GridWorks **terminal asset** actor: the avatar for a real-world transactive
device — a heating system, a thermal store, an EV charger — represented as a
GNode that communicates over a RabbitMQ broker.

In the GridWorks fleet, a SCADA reports on behalf of a terminal asset and an
aggregator or leaf transactive node trades on its behalf. This repo holds the
terminal asset itself as a service built on
[gridworks-base](https://github.com/thegridelectric/gridworks-base).

## First use: simulated terminal assets

The first inhabitants of this repo are **simulated** terminal assets: actors
that model a (deliberately simple) heating system and publish synthetic sensor
telemetry over a broker, so that a whole house — terminal asset, sensors,
SCADA control — can be stood up in software and exercised end to end. The
simulated assets double as traffic generators for communications experiments:
tunable emission cadence, scriptable silence, and burst modes are first-class
features.

The longer arc is a hybrid fleet where simulated houses run alongside real
ones on the same brokers, indistinguishable in their communication patterns.

Message types are governed by **Sema** — the versioned vocabulary of
JSON-Schema contracts for all GridWorks message boundaries, canonical at
[`thegridelectric/sema`](https://github.com/thegridelectric/sema) (schema
ids under `https://schemas.electricity.works`). This repo carries a vendored
snapshot at `src/gwta/sema` — generated, never hand-edit; regenerate with
`scripts/regen_sema_snapshot.sh` from the seed
`src/gwta/sema_seed_request.yaml`. See `src/gwta/sema/README.md` for the
working rules.

## Status

Early. Two actors run against a dev RabbitMQ broker: `ta-hello`, which
connects and emits a heartbeat, and `ta-plant`, a simulated plant whose
values either drift at random or are the physics of its house.

## The simulated plant

```shell
GWTA_SERVICE_ALIAS=<the layout's TerminalAsset alias> \
  uv run ta-plant --layout <hardware-layout.json>
```

The plant reads one house's hardware layout (a `gw.house0.layout`, a
`gw.house0.no.sieg` or a `gw.katahdin.layout`) and speaks two words, both
wrapped in a `gw` envelope on `amq.topic`:

- `sim.plant.flux`, every `--flux-seconds`: a value for each enabled channel
  that a simulated sensing device captures or a simulated board reads on
  its own pins and ADCs, in the channel's own encoding.
  Routing key `gw.<plant>.to.<scada>.sim-plant-flux`, aliases with their
  dots as hyphens.
- `sim.plant.actuation`, taken from
  `gw.<scada>.to.<plant>.sim-plant-actuation`: a relay's node name and
  whether it was energised or de-energised.

Channel names and relay node names are all that cross the broker. A relay's
state and an output's level are never in the flux.

The plant's inside is a `PlantModel` (`src/gwta/plant_model.py`): time and
actuations in, channel values out, with no knowledge of the broker. There
are two. `DriftModel` is a seeded random walk per channel inside bounds set
by the channel's telemetry, which keeps the actuations it hears and does
not act on them. `FmuPlantModel` is the physics of the house, run from an
FMU: `KatahdinPlant.fmu` for a `gw.katahdin.layout`, `BeechPlant.fmu` for a
`gw.house0.layout` and `ElmPlant.fmu` for a `gw.house0.no.sieg`.

## The Katahdin plant

```shell
scripts/build_fmu.sh
GWTA_SERVICE_ALIAS=<the layout's TerminalAsset alias> \
  uv run ta-plant --layout <katahdin-layout.json> --fmu build/KatahdinPlant.fmu
```

A Katahdin house is a monobloc heat pump on a glycol loop, a plate
exchanger, a secondary pump, three store tanks in series, a zoned
distribution loop with its own circulator, five motorised valves (V1 to V5)
and an oil boiler or immersion elements as backup. Its physics is one
Modelica model, `modelica/Katahdin.mo`, with no library behind it:

- **Water moves where the valves and pumps send it.** The pipework is a
  pressure network solved at every instant, so a flow splits between the
  store and the house by their resistances, reverses through the store
  when the house draws more than the exchanger gives, and stops when a
  pump has nowhere to send it.
- **Heat follows the water.** Each store tank is thirty-six layers that keep
  their stratification, mixing only where a warmer layer lies under a
  colder one. The heat pump's capacity and COP are tables over outdoor
  temperature and leaving glycol temperature; its compressor rises to
  steady heat on a first-order ramp and stops at a leaving-temperature
  limit. Each zone is a thermostat with a deadband, an emitter and a room
  that loses heat to the outdoors.
- **What it leaves out:** the immersion elements, a firing boiler (the
  boiler is a volume of water on its branch), defrost and valve travel
  time.

`scripts/build_fmu.sh` compiles the model with OpenModelica, in docker, to
`build/KatahdinPlant.fmu`: an FMI 2.0 co-simulation FMU that carries its own
variable-step solver, so what the plant does is the same whether `ta-plant`
steps it every second or every minute. `src/gwta/fmu_model.py` runs an FMU
as a `PlantModel`; `src/gwta/katahdin.py` says which FMU output each
channel of a Katahdin layout reads and which FMU input each relay drives;
`src/gwta/sensing.py` gives a thermistor's voltage, a flow meter's pulse
rate and the level of a pin a heat call is read from, for the channels
that have those.

`modelica/Hydronic.mo` is a library of the parts of a heating plant (pipes,
valves, check valves, pumps, flow meters, tanks, a plate exchanger, heat
pumps, a boiler, a zoned house), each with an icon, for a Modelica tool such
as OMEdit or Dymola. Three plants are built of it, each a placed diagram of
connected parts:

- `KatahdinComponents.Plant` (`modelica/KatahdinComponents.mo`) is the
  Katahdin house, with the inputs, outputs and parameters of
  `Katahdin.Plant`.
- `Beech.Plant` (`modelica/Beech.mo`) is a House0 plant, Beech: a split
  heat pump behind a Siegenthaler valve, a buffer, three store tanks behind
  an ISO valve and a charge/discharge valve, an oil boiler with its own
  pump, and two zones, each part placed where the plant's schematic draws
  it. Its inputs are what the relays and the 0-10 V outputs do (the heat
  pump's call and who holds it, the Siegenthaler valve's motor and
  direction, the charge/discharge relay, each pump and who runs the
  primary one, each zone's call and who holds it, who holds the boiler);
  its outputs are the temperatures, flows and powers the house senses. Its
  coefficients are placeholders, but for its zones', which are fitted to
  the house.
- `Elm.Plant` (`modelica/Elm.mo`) is a House0 plant with no Siegenthaler
  loop, Elm: a monobloc heat pump on a glycol loop, a plate exchanger and a
  secondary pump in place of Beech's split heat pump and its valve, and four
  zones.

Beech and Elm are one house from the hot and cold headers on, and that
house is written once: `House0.HouseSide` (`modelica/House0.mo`) is a
partial model of the ISO valve, the buffer, the store behind its
charge/discharge valve and store pump, the distribution loop and its zones,
and the boiler with its pump and aquastat. Each plant extends it with what
heats the water between the cold header and the hot one, and gives it the
number of its zones and their coefficients.

`KatahdinPlant.fmu` is built from `Katahdin.mo`, `BeechPlant.fmu` from
`Beech.mo` and `ElmPlant.fmu` from `Elm.mo`; the FMU build also checks that
`KatahdinComponents.Plant` translates.

`katahdin.py` holds which input of the model each relay drives (a valve's
position, the secondary pump, the heat pump's call) and the value that
input takes in each of the relay's two states. The layout's
`relay.control.config` names those states and says which one the relay is
in when energised, so where a valve rests is the layout's to say. The
boiler's intercept relay drives nothing in the model: the model's boiler
has no burner. In a real house that relay stops the boiler firing on its
own aquastat.

Every coefficient is a parameter of the model with a placeholder value:
pipe resistances, pump curves, tank and exchanger conductances, the heat
pump tables, the zones' heat loss. `--fmu-overrides <file.json>` replaces
any of them, and any input no relay drives, at start:

```json
{"UAExchanger": 2500, "COPTable[2,1]": 2.4, "TOutdoor": 263.15, "TStartPlant": 318.15}
```

The values are SI (kelvin, m3/s, W, Pa); the parameters and their meanings
are the declarations at the top of `model Plant`, and a table is set one
cell at a time. The pump speeds (`secondaryPumpSpeed`, `distPumpSpeed`,
each 0 to 1) are inputs that hold their start value through a run.
`--weather-url` and `--weather-bundle` poll that bundle's temperature
forecast and set `TOutdoor` from it: each slice is a point at the slice's
start, and between points the temperature moves in a straight line. Until
the first forecast arrives, `TOutdoor` holds the value it started with.

The plant refuses, by name, a layout it cannot serve: an FMU built for
another layout type than the one loaded (each plant declares a fixed
`layoutType` String), one with a channel the model has no value for, one
with a number of zone circuits other than the four the FMU is generated
with, one that does not say which of a relay's two states it is in when
energised, and an override that names neither a Real parameter nor an
input free of a relay.

### A Katahdin layout

`tests/config/gw.katahdin.larch.layout.json` is larch, a simulated Katahdin
house with an oil boiler and four zones. The tests that need a house with
no boiler or with two zones adjust larch's layout and decode it again as a
`gw.katahdin.layout`, so every house a test runs is one the word accepts.

### In a container

Each push to `dev` that changes the code, the Modelica, the lock or the
image files builds one image for linux/amd64 and linux/arm64 and pushes
it to `ghcr.io/thegridelectric/gwta`, tagged `<YYYYMMDD>__<short sha>`
(the commit's UTC date and its first seven hex) and `latest`. Pin the
dated tag; the full commit sha is inside the image as the label
`org.opencontainers.image.revision`.

The image generates the three FMUs, `/opt/gwta/KatahdinPlant.fmu`,
`/opt/gwta/BeechPlant.fmu` and `/opt/gwta/ElmPlant.fmu`, and installs the
package beside them; its
entrypoint is `ta-plant`. An FMU's binary is for Linux on the processor it
was built on, so an FMU from `scripts/build_fmu.sh` loads on a Linux host
and, on a Mac, the container is the place to run it. Every setting is a
`GWTA_` environment variable; there is no `.env` in the image.

```shell
docker run --rm --network host \
  -e GWTA_SERVICE_ALIAS=<the layout's TerminalAsset alias> \
  -v <dir holding the layout>:/layouts:ro \
  ghcr.io/thegridelectric/gwta:<tag> --layout /layouts/<katahdin-layout.json> \
  --fmu /opt/gwta/KatahdinPlant.fmu
```

A local build is `docker build --target plant -t gwta:<tag>__dirty .`
with the same `<YYYYMMDD>__<short sha>` tag: no registry prefix, so it
cannot be pushed by mistake, and the `__dirty` suffix says the tree it
came from is not a commit.

## The House0 plants

```shell
scripts/build_fmu.sh
GWTA_SERVICE_ALIAS=<the layout's TerminalAsset alias> \
  uv run ta-plant --layout <house0-layout.json> --fmu build/BeechPlant.fmu
GWTA_SERVICE_ALIAS=<the layout's TerminalAsset alias> \
  uv run ta-plant --layout <house0-no-sieg-layout.json> --fmu build/ElmPlant.fmu
```

`src/gwta/house0.py` serves both: the channels and relays every House0
house has, and for each of the two ways one is heated a `SourceSide` with
the channels and relays that way adds.

### With a Siegenthaler loop

A House0 house with a Siegenthaler loop is run from `Beech.Plant`, so the
house it can be is Beech's: two zone circuits and three store tanks. The
plant refuses a layout with another count of either. The buffer and each
store tank are the house's 119 US gal vessels, each 36 layers, with the
three depth sensors on the layers whose centres sit near 101, 58 and 5 US
gal from the bottom; an inverted layer mixes in about a second. The heat
pump's capacity and COP tables, and a one-minute soft start of compressor
heat and power, are fitted to Beech's buffer charges with the Millinocket
forecast outdoor air; the indoor unit draws 36 % of the compressor power.
What each relay drives:

| Relay | De-energised | Energised |
| --- | --- | --- |
| `hp-failsafe-relay` | the heat pump is its aquastat's, which makes no call | the scada holds the call |
| `hp-scada-ops-relay` | the scada calls the heat pump | no call |
| `aquastat-ctrl-relay` | the boiler holds the middle of the buffer at its aquastat setting | the boiler is off |
| `primary-pump-failsafe-relay` | the heat pump runs the primary pump while it is called | the scada runs it |
| `primary-pump-scada-ops-relay` | off | the scada's primary pump is on |
| `hp-loop-on-off-relay` | the Siegenthaler valve's motor runs | the valve holds |
| `hp-loop-keep-send-relay` | the motor runs toward send | toward keep |
| `charge-discharge-relay` | valved to discharge, with the ISO valve open | valved to charge, with the ISO valve closed |
| `store-pump-relay` | off | the store pump is on |
| a zone's failsafe relay | the zone's thermostat calls | the scada holds the zone's call |
| a zone's ops relay | no call | the scada calls the zone |

The table is for a house whose layout gives each relay those two states
that way round: which state a relay is in when energised is read from its
`relay.control.config`, and a layout that does not say it is refused. With
every relay de-energised the boiler heats the house and the Siegenthaler
valve travels to send. The relay that powers the picos and the one on the
thermostats' common wire switch nothing the model has.

Each zone has coefficients of its own (`Hydronic.Zones`), one value a zone,
down then up:

- **A thermostat cycles its call.** The share of the time it calls rises
  from none to all as its air falls through `dTZoneThrottle` about its
  setpoint (`TZoneSet`, 67 °F down and 63 °F up), and no call and no pause
  is shorter than `tCallMin`: five minutes, which is three cycles an hour
  at half load. While it calls, the meter on its wire reads `PZoneValve`.
- **The water passes along an emitter** cut into four lengths
  (`CEmitter`, `UAEmitter`), so the return stays cool until the hot water
  has crossed it, and an emitter filled by a short call gives its heat up
  over the half hour after.
- **A room is its air and its fabric.** The air, with what warms with it
  within the hour (`CAir`), is what the thermostat and the zone's
  temperature channel read; it passes heat to the fabric (`UAFabric`,
  `CFabric`), which loses it outdoors (`UAZone`).

The thermostat timing and emitter sizes are fitted to what Beech's
thermostat wires, zone temperatures and distribution loop showed overnight
on 17 November 2026, its buffer near 77 °C: the down zone called for six
minutes every 50 and its air moved under half a kelvin, the up zone called
for five minutes every three and a half hours, and its air rose three
kelvin after each call, and a call put about 6 MJ into the down zone and
4.4 MJ into the up zone. The zone losses to outdoor air (`UAZone`) are
fitted to the house's distribution heat on October nights that carry a
Millinocket forecast outdoor air: about 164 W/K in all, 138 down and 26 up.
The zone resistances (`dpZoneNominal`) and the distribution pump's own
shutoff (`dpDistPumpShutoff`) are fitted to the house's meter: 2.0 US gpm
with the down zone calling, 1.5 with the up zone, 3.0 with both, at full
speed, and a head of about 11 kPa on the downstairs flow. The pump draws
7 W at that speed (`PDistPump`). The primary pump draws 15 W
(`PPrimaryPump`) and its shutoff (`dpPrimaryPumpShutoff`) is set so it
moves 5.2 US gpm through the heat-pump loop. Each zone starts at its
setpoint (`TStartZone`).

The Siegenthaler valve takes 94 seconds between its stops and passes from
all sent to all kept between 26 and 56 seconds of that travel
(`siegTravel`, `siegOnset`, `siegComplete`). The pump speeds
(`primaryPumpSpeed`, `storePumpSpeed`, `distPumpSpeed`, each 0 to 1) hold
their start value through a run. `TOutdoor` does the same unless
`--weather-url` names a service: then it follows that bundle's temperature
forecast, a straight line between the slices. `--fmu-overrides` sets any
parameter, and any input the weather is not driving, as it does for a
Katahdin house.

### With no Siegenthaler loop

A House0 house with no Siegenthaler loop is run from `Elm.Plant`, so the
house it can be is Elm's: four zone circuits and three store tanks. From
the headers on it is the house above, and the relays of that house (the
heat pump's two, the boiler's, the store's two, each zone's two) do what
the table above says. What heats it differs:

- **A monobloc heat pump outdoors, on a glycol loop.** It runs its own
  glycol pump from the moment it is called (`primary-flow`,
  `primary-pump-pwr`). The compressor is asked to run once the call has
  stood for 65 seconds (`tStartDelay`), rises to steady heat over a minute
  (`tauRamp`), and after the call drops its draw is under 400 W within a
  minute (`tauStop`). Both compressor stages are in the outdoor unit, so
  `hp-odu-pwr` is the whole of the heat pump but its pump.
- **A plate exchanger and a secondary pump** carry that heat to the hot
  header (`secondary-lwt`, `secondary-ewt`, `secondary-flow`,
  `secondary-pump-pwr`), through a check valve that keeps the boiler and
  the store from sending water back through the exchanger.

| Relay | De-energised | Energised |
| --- | --- | --- |
| `secondary-pump-relay` | off | the secondary pump's relay is closed |
| `secondary-pump-hack-relay` | the pump's feed is broken | the pump's feed is made |

The pump's feed passes through both contacts in series: the secondary pump
runs only while both relays are closed. A layout without either relay is
refused.

Elm's coefficients are not fitted to Elm. The heat pump's tables, the
exchanger, the pumps and the zones' heat loss are a Katahdin house's
placeholders; each zone's single Katahdin lump of 4 MJ/K is split a quarter
air and three quarters fabric; the meter on a calling zone's wire reads
Beech's 175 W.

## Development

Requires Python 3.12+ and [uv](https://docs.astral.sh/uv/).

```shell
uv sync
./ci.sh
```

`ci.sh` is the gate: ruff, ruff format, pyright, the FMU build and the
test suite, including the `live` tests, which need the dev RabbitMQ on
`localhost:5672` (start it with gridworks-base's `arm.sh` or `x86.sh`), and
the `fmu` tests, which need docker: `scripts/build_fmu.sh` generates the
FMUs and `scripts/test_fmu.sh` runs those tests in a Linux container, since
an FMU's binary loads on Linux only. The GitHub workflow runs the same
script against the same broker image, so a local pass is a CI pass.
`uv run pytest` alone runs the offline tests.
