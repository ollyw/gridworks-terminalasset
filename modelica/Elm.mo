package Elm
  "The Elm heating plant as connected components, with the parts of Hydronic"

  model Plant
    "Relays, pump speeds and weather in; every sensed temperature, flow and power out"
    extends House0.HouseSide(
      nZones = 4 "living-kitchen, bedrooms, garage, master-bedrm",
      VFlowZoneNominal = 7.886e-5 "1.25 US gpm",
      dpDistPumpShutoff = 40e3,
      PDistPump = 60,
      dpZoneNominal = fill(18.5e3, nZones),
      CEmitter = fill(45e3, nZones),
      UAEmitter = fill(100, nZones),
      CAir = fill(1e6, nZones) "A quarter of the 4e6 J/K a Katahdin zone holds as one lump",
      UAFabric = fill(500, nZones),
      CFabric = fill(3e6, nZones) "The rest of that lump",
      UAZone = fill(71, nZones),
      TZoneSet = fill(293.15, nZones),
      PZoneValve = 175,
      TStartZone = fill(293.15, nZones) "At its setpoint");

    parameter String layoutType = "gw.house0.no.sieg" "Layout word this plant is built for";

    Hydronic.RealInput hpEnable(start = 0) "The scada's call for the heat pump: 0 no call, 1 call"
      annotation(Placement(transformation(origin = {1470, -180}, extent = {{-5, -5}, {5, 5}}, rotation = 180)));
    // TODO: confirm at Elm. The heat pump failsafe relay at rest hands the
    // call to a buffer tank aquastat, and position 0 here makes no call, as
    // at Beech. If Elm has an aquastat wired to call the unit, it is a part
    // this plant lacks.
    Hydronic.RealInput hpScadaControl(start = 1) "Who holds the heat pump's call: 0 its aquastat, which makes none here, 1 the scada"
      annotation(Placement(transformation(origin = {1470, -240}, extent = {{-5, -5}, {5, 5}}, rotation = 180)));
    Hydronic.RealInput secondaryPumpOn(start = 0) "The secondary pump's relay: 0 off, 1 on"
      annotation(Placement(transformation(origin = {1080, -210}, extent = {{-5, -5}, {5, 5}}, rotation = -90)));
    Hydronic.RealInput secondaryPumpFeed(start = 0) "The contact the secondary pump's feed passes through after its relay: 0 open, 1 closed"
      annotation(Placement(transformation(origin = {1092.8, -210}, extent = {{-5, -5}, {5, 5}}, rotation = -90)));
    Hydronic.RealInput secondaryPumpSpeed(start = 1) "Secondary pump speed as a fraction of full"
      annotation(Placement(transformation(origin = {1107.2, -210}, extent = {{-5, -5}, {5, 5}}, rotation = -90)));

    parameter Real rhoGlycol(unit = "kg/m3") = 1017;
    parameter Real cpGlycol(unit = "J/(kg.K)") = 3870;
    parameter Real VFlowPrimaryNominal(unit = "m3/s") = 3.155e-4 "Glycol flow while the heat pump is called: 5 US gpm";
    parameter Real dpSecondaryPumpShutoff(unit = "Pa") = 40e3 "Head of the secondary pump at full speed and no flow";
    parameter Real dpSecondaryNominal(unit = "Pa") = 18.5e3 "Cold header through the exchanger and its check valve to the hot header, beyond the cracking pressure";
    parameter Real PSecondaryPump(unit = "W") = 60 "Secondary pump at full speed";

    parameter Real UAExchanger(unit = "W/K") = 3000 "Plate exchanger at design flow";
    parameter Real UAExchangerStatic(unit = "W/K") = 20 "Conduction across the plates with no flow";
    parameter Real CExchangerSide(unit = "J/K") = 9e3 "Fluid and plate on one side of the exchanger";

    parameter Real CHeatPump(unit = "J/K") = 22e3 "Glycol and metal in the heat pump condenser";
    parameter Real UAHeatPump(unit = "W/K") = 3.0 "Loss of the condenser and outdoor pipe to the outdoor air";
    parameter Real TLwtMax(unit = "K") = 328.15 "Leaving glycol temperature at which the compressor stops";
    parameter Real dTLwtRestart(unit = "K") = 8 "Fall below TLwtMax at which the compressor may restart";
    parameter Real TOutdoorGrid[4](each unit = "K") = {253.15, 263.15, 273.15, 283.15};
    parameter Real TLwtGrid[3](each unit = "K") = {308.15, 318.15, 328.15};
    parameter Real QHeatPumpTable[4, 3](each unit = "W") =
      {{8000, 7500, 7000}, {10000, 9500, 9000}, {12000, 11500, 11000}, {14000, 13500, 13000}}
      "Heat output by outdoor and leaving glycol temperature: a Katahdin heat pump's, until Elm's is fitted";
    parameter Real COPTable[4, 3] =
      {{2.4, 2.0, 1.7}, {2.9, 2.4, 2.0}, {3.5, 2.9, 2.4}, {4.3, 3.5, 2.9}}
      "Heat out over compressor power in, by outdoor and leaving glycol temperature: a Katahdin heat pump's, until Elm's is fitted";
    parameter Real tStartDelay(unit = "s") = 65 "Time a call stands before the compressor is asked to run";
    parameter Real tauRamp(unit = "s") = 60 "First-order rise of compressor heat and power once it is asked to run";
    parameter Real tauStop(unit = "s") = 22 "Fall of compressor heat and power after the call drops: under 400 W within a minute";
    parameter Real PHeatPumpStandby(unit = "W") = 20 "Outdoor unit with the compressors stopped";
    parameter Real PPrimaryPump(unit = "W") = 80 "The heat pump's own glycol pump";

    Hydronic.RealOutput hpLwt(unit = "K") "Glycol leaving the heat pump"
      annotation(Placement(transformation(origin = {1590, -45}, extent = {{-5, -5}, {5, 5}})));
    Hydronic.RealOutput hpEwt(unit = "K") "Glycol entering the heat pump"
      annotation(Placement(transformation(origin = {1590, -78}, extent = {{-5, -5}, {5, 5}})));
    Hydronic.RealOutput primaryFlow(unit = "m3/s") "Glycol flow through the heat pump"
      annotation(Placement(transformation(origin = {1590, -111}, extent = {{-5, -5}, {5, 5}})));
    Hydronic.RealOutput secondaryLwt(unit = "K") "Water leaving the exchanger"
      annotation(Placement(transformation(origin = {1590, -144}, extent = {{-5, -5}, {5, 5}})));
    Hydronic.RealOutput secondaryEwt(unit = "K") "Water coming to the exchanger from the cold header"
      annotation(Placement(transformation(origin = {1590, -177}, extent = {{-5, -5}, {5, 5}})));
    Hydronic.RealOutput secondaryFlow(unit = "m3/s") "Water flow through the exchanger"
      annotation(Placement(transformation(origin = {1590, -210}, extent = {{-5, -5}, {5, 5}})));
    Hydronic.RealOutput secondaryPumpPower(unit = "W")
      annotation(Placement(transformation(origin = {1590, -243}, extent = {{-5, -5}, {5, 5}})));
    Hydronic.RealOutput hpOduPower(unit = "W") "The outdoor unit, which holds both compressor stages"
      annotation(Placement(transformation(origin = {1590, -573}, extent = {{-5, -5}, {5, 5}})));
    Hydronic.RealOutput primaryPumpPower(unit = "W")
      annotation(Placement(transformation(origin = {1590, -639}, extent = {{-5, -5}, {5, 5}})));

    Hydronic.HeatPump heatPump(c = cGlycol, VFlowNominal = VFlowPrimaryNominal, tStartDelay = tStartDelay, C = CHeatPump, UA = UAHeatPump, TLwtMax = TLwtMax, dTLwtRestart = dTLwtRestart, TOutdoorGrid = TOutdoorGrid, TLwtGrid = TLwtGrid, QTable = QHeatPumpTable, COPTable = COPTable, tauRamp = tauRamp, tauStop = tauStop, PStandby = PHeatPumpStandby, PPump = PPrimaryPump, TStart = TStartPlant) "The monobloc outdoors, and the glycol pump it runs while it is called"
      annotation(Placement(transformation(origin = {1387.5, -210}, extent = {{45, -60}, {-45, 60}})));
    Hydronic.Pipe glycolSupply(c = cGlycol)
      annotation(Placement(transformation(origin = {1300, -165}, extent = {{-12, -12}, {12, 12}}, rotation = 180)));
    Hydronic.PlateExchanger exchanger(cGlycol = cGlycol, cWater = cWater, UA = UAExchanger, UAStatic = UAExchangerStatic, CSide = CExchangerSide, UALoss = UAPipe, TSurroundings = TAmbient, TStart = TStartPlant)
      annotation(Placement(transformation(origin = {1230, -210}, extent = {{30, -45}, {-30, 45}})));
    Hydronic.Expansion glycolExpansion
      annotation(Placement(transformation(origin = {1300, -300}, extent = {{-15, -15}, {15, 15}})));
    Hydronic.Pump secondaryPump(c = cWater, dpShutoff = dpSecondaryPumpShutoff, VFlowMax = VFlowPumpMax, PNominal = PSecondaryPump) "Cold header to the exchanger"
      annotation(Placement(transformation(origin = {1100, -243.75}, extent = {{-12, -12}, {12, 12}})));
    Hydronic.CheckValve secondaryCheck(c = cWater, dpNominal = dpSecondaryNominal, VFlowNominal = VFlowNominal, dpCrack = dpCrack, leakage = leakage) "The exchanger's water side and the check valve at its outlet, where the secondary flow is metered"
      annotation(Placement(transformation(origin = {1100, -176.25}, extent = {{-12, -12}, {12, 12}}, rotation = 180)));

  protected
    parameter Real cGlycol(unit = "J/(m3.K)") = rhoGlycol * cpGlycol;

  equation
    connect(heatPump.outlet, glycolSupply.port_a)
      annotation(Line(points = {{1342.5, -165}, {1312, -165}}, color = {160, 60, 160}, thickness = 0.5));
    connect(glycolSupply.port_b, exchanger.glycol_a)
      annotation(Line(points = {{1288, -165}, {1270, -165}, {1270, -176.25}, {1260, -176.25}}, color = {160, 60, 160}, thickness = 0.5));
    connect(exchanger.glycol_b, heatPump.inlet)
      annotation(Line(points = {{1260, -243.75}, {1270, -243.75}, {1270, -255}, {1342.5, -255}}, color = {160, 60, 160}, thickness = 0.5));
    connect(glycolExpansion.port, exchanger.glycol_b)
      annotation(Line(points = {{1300, -285}, {1300, -255}, {1270, -255}, {1270, -243.75}, {1260, -243.75}}, color = {160, 60, 160}, thickness = 0.5));
    connect(coldHeader.port_b, secondaryPump.port_a)
      annotation(Line(points = {{897, -475.5}, {1002, -475.5}, {1002, -243.75}, {1088, -243.75}}, color = {0, 90, 180}, thickness = 0.5));
    connect(secondaryPump.port_b, exchanger.water_a)
      annotation(Line(points = {{1112, -243.75}, {1200, -243.75}}, color = {0, 90, 180}, thickness = 0.5));
    connect(exchanger.water_b, secondaryCheck.port_a)
      annotation(Line(points = {{1200, -176.25}, {1112, -176.25}}, color = {0, 90, 180}, thickness = 0.5));
    connect(secondaryCheck.port_b, hotHeader.port_b)
      annotation(Line(points = {{1088, -176.25}, {939, -176.25}, {939, -193.5}, {897, -193.5}}, color = {0, 90, 180}, thickness = 0.5));
    connect(hpEnable, heatPump.call)
      annotation(Line(points = {{1470, -180}, {1432.5, -180}}, color = {0, 0, 127}));
    connect(hpScadaControl, heatPump.scadaControl)
      annotation(Line(points = {{1470, -240}, {1432.5, -240}}, color = {0, 0, 127}));
    connect(TOutdoor, heatPump.TOutdoor)
      annotation(Line(points = {{1410, -112.5}, {1410, -135}, {1387.5, -135}, {1387.5, -150}}, color = {0, 0, 127}));
    connect(secondaryPumpSpeed, secondaryPump.speed)
      annotation(Line(points = {{1107.2, -210}, {1107.2, -231.75}}, color = {0, 0, 127}));
    secondaryPump.on = secondaryPumpOn * secondaryPumpFeed "The pump's feed passes through both contacts in series";

    hpLwt = heatPump.T;
    hpEwt = exchanger.TGlycol;
    primaryFlow = Hydronic.meterReading(heatPump.q, VFlowMeterMin);
    secondaryLwt = exchanger.TWater;
    secondaryEwt = coldHeader.T;
    secondaryFlow = Hydronic.meterReading(secondaryCheck.q, VFlowMeterMin);
    secondaryPumpPower = secondaryPump.power;
    hpOduPower = heatPump.oduPower;
    primaryPumpPower = heatPump.pumpPower;
    heatPumpHeat = heatPump.Q;
    QLossSource = heatPump.QLoss + exchanger.QLoss;
    ESource = heatPump.E + exchanger.E;
    annotation(
      experiment(StartTime = 0, StopTime = 86400, Tolerance = 1e-6, Interval = 60),
      Diagram(coordinateSystem(extent = {{0, -1200}, {1890, 90}}, preserveAspectRatio = true)),
      Icon(graphics = {
        Rectangle(extent = {{-100, -100}, {100, 100}}, lineColor = {0, 0, 0}, fillColor = {255, 255, 255}, fillPattern = FillPattern.Solid),
        Text(extent = {{-90, 30}, {90, -30}}, textString = "%name", textColor = {0, 0, 0})}),
      Documentation(info = "<html><p>The pipework of the Elm schematic, built of the parts in Hydronic: a monobloc heat pump on a glycol loop, a plate exchanger and a secondary pump, heating the house side every House0 plant has. The heat pump's coefficients and the zones' are a Katahdin house's, standing in until Elm's are fitted.</p></html>"));
  end Plant;
end Elm;
