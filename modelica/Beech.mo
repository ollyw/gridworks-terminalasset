package Beech
  "The Beech heating plant as connected components, each placed where the plant's schematic draws it, with the parts of Hydronic"

  model Plant
    "Relays, pump speeds and weather in; every sensed temperature, flow and power out"
    extends House0.HouseSide(
      nZones = 2 "down, up",
      VFlowZoneNominal = 1.577e-4 "2.5 US gpm",
      dpDistPumpShutoff = 13.8e3,
      PDistPump = 7,
      dpZoneNominal = {13.4e3, 19.6e3},
      CEmitter = {185e3, 107e3},
      UAEmitter = {100, 90},
      CAir = {3e6, 0.9e6},
      UAFabric = {1500, 250},
      CFabric = {15e6, 10e6},
      UAZone = {138, 26},
      TZoneSet = {292.59, 290.37} "67 degF down, 63 degF up",
      PZoneValve = 175,
      TStartZone = {292.59, 290.37} "At its setpoint");

    parameter String layoutType = "gw.house0.layout" "Layout word this plant is built for";

    Hydronic.RealInput hpEnable(start = 0) "The scada's call for the heat pump: 0 no call, 1 call"
      annotation(Placement(transformation(origin = {1365, -112.5}, extent = {{-5, -5}, {5, 5}}, rotation = -90)));
    Hydronic.RealInput hpScadaControl(start = 1) "Who holds the heat pump's call: 0 its aquastat, which makes none here, 1 the scada"
      annotation(Placement(transformation(origin = {1387.5, -112.5}, extent = {{-5, -5}, {5, 5}}, rotation = -90)));
    Hydronic.RealInput primaryPumpScadaControl(start = 1) "Who runs the primary pump: 0 the heat pump, while it is called, 1 the scada"
      annotation(Placement(transformation(origin = {1140, -250.5}, extent = {{-5, -5}, {5, 5}}, rotation = 90)));
    Hydronic.RealInput primaryPumpOn(start = 0) "The scada's primary pump relay: 0 off, 1 on"
      annotation(Placement(transformation(origin = {1110, -224.7}, extent = {{-5, -5}, {5, 5}})));
    Hydronic.RealInput primaryPumpSpeed(start = 1) "Primary pump speed as a fraction of full"
      annotation(Placement(transformation(origin = {1187.7, -210}, extent = {{-5, -5}, {5, 5}}, rotation = -90)));
    Hydronic.RealInput siegMotorOn(start = 0) "Siegenthaler valve motor: 0 stopped, 1 running"
      annotation(Placement(transformation(origin = {1081.5, -18}, extent = {{-5, -5}, {5, 5}}, rotation = -90)));
    Hydronic.RealInput siegTowardKeep(start = 0) "Which way the Siegenthaler valve motor runs: 0 toward send, 1 toward keep"
      annotation(Placement(transformation(origin = {1060.5, -18}, extent = {{-5, -5}, {5, 5}}, rotation = -90)));

    parameter Real dpPrimaryPumpShutoff(unit = "Pa") = 35.5e3 "Head of the primary pump at full speed and no flow";
    parameter Real dpHeatPumpNominal(unit = "Pa") = 6.0e3 "The heat pump's water side and its check valve, beyond the cracking pressure";
    parameter Real dpHeatPumpReturnNominal(unit = "Pa") = 1.0e3 "Cold header to the Siegenthaler tee";
    parameter Real dpSiegSendNominal(unit = "Pa") = 4.0e3 "Siegenthaler valve, fully sending, to the hot header";
    parameter Real dpSiegKeepNominal(unit = "Pa") = 4.0e3 "Siegenthaler valve, fully keeping, to the Siegenthaler tee";
    parameter Real CHeatPump(unit = "J/K") = 30e3 "Water and metal in the indoor unit";
    parameter Real UAHeatPump(unit = "W/K") = 3.0 "Loss of the indoor unit to the room";
    parameter Real VFlowHeatPumpMin(unit = "m3/s") = 6.3e-5 "Water flow below which the compressor does not run: 1 US gpm";
    parameter Real TLwtMax(unit = "K") = 353.15 "Leaving water temperature at which the compressor stops";
    parameter Real dTLwtRestart(unit = "K") = 8 "Fall below TLwtMax at which the compressor may restart";
    parameter Real TOutdoorGrid[4](each unit = "K") = {253.15, 263.15, 273.15, 283.15};
    parameter Real TLwtGrid[4](each unit = "K") = {308.15, 323.15, 338.15, 353.15};
    parameter Real QHeatPumpTable[4, 4](each unit = "W") =
      {{16000, 15000, 14000, 13000}, {21000, 20500, 20000, 19000}, {23000, 22500, 22000, 21000}, {24500, 24000, 23500, 22500}}
      "Heat output by outdoor and leaving water temperature, fitted to Beech buffer charges";
    parameter Real COPTable[4, 4] =
      {{2.0, 1.75, 1.55, 1.35}, {2.4, 2.25, 2.15, 2.05}, {2.55, 2.45, 2.35, 2.2}, {2.7, 2.55, 2.45, 2.4}}
      "Heat out over compressor power in, by outdoor and leaving water temperature, fitted to Beech buffer charges";
    parameter Real tauRamp(unit = "s") = 60 "First-order rise of compressor heat and power after a call";
    parameter Real tauStop(unit = "s") = 5 "Fall of compressor heat and power after the call drops";
    parameter Real indoorShare = 0.36 "Share of the compressor power drawn by the indoor unit";
    parameter Real PStandbyOutdoor(unit = "W") = 20 "Outdoor unit with the compressors stopped";
    parameter Real PStandbyIndoor(unit = "W") = 10 "Indoor unit with the compressors stopped";
    parameter Real PPrimaryPump(unit = "W") = 15 "Primary pump at full speed";
    parameter Real siegTravel(unit = "s") = 94 "Siegenthaler valve motor time from the send stop to the keep stop";
    parameter Real siegOnset(unit = "s") = 26 "Motor time from the send stop at which the valve begins to keep";
    parameter Real siegComplete(unit = "s") = 56 "Motor time from the send stop at which the valve keeps all";
    parameter Real siegStart(unit = "s") = 94 "Motor time from the send stop at time zero: at the keep stop";

    Hydronic.RealOutput hpLwt(unit = "K") "Water leaving the heat pump"
      annotation(Placement(transformation(origin = {1590, -45}, extent = {{-5, -5}, {5, 5}})));
    Hydronic.RealOutput hpEwt(unit = "K") "Water entering the heat pump"
      annotation(Placement(transformation(origin = {1590, -78}, extent = {{-5, -5}, {5, 5}})));
    Hydronic.RealOutput primaryFlow(unit = "m3/s") "Flow through the heat pump"
      annotation(Placement(transformation(origin = {1590, -111}, extent = {{-5, -5}, {5, 5}})));
    Hydronic.RealOutput siegFlow(unit = "m3/s") "Flow the Siegenthaler valve keeps"
      annotation(Placement(transformation(origin = {1590, -144}, extent = {{-5, -5}, {5, 5}})));
    Hydronic.RealOutput siegHot(unit = "K") "Kept water at the Siegenthaler flow meter"
      annotation(Placement(transformation(origin = {1590, -177}, extent = {{-5, -5}, {5, 5}})));
    Hydronic.RealOutput siegCold(unit = "K") "Water coming to the Siegenthaler tee from the cold pipe"
      annotation(Placement(transformation(origin = {1590, -210}, extent = {{-5, -5}, {5, 5}})));
    Hydronic.RealOutput siegKeep "Siegenthaler valve: 0 all sent, 1 all kept"
      annotation(Placement(transformation(origin = {1590, -243}, extent = {{-5, -5}, {5, 5}})));
    Hydronic.RealOutput hpOduPower(unit = "W")
      annotation(Placement(transformation(origin = {1590, -573}, extent = {{-5, -5}, {5, 5}})));
    Hydronic.RealOutput hpIduPower(unit = "W")
      annotation(Placement(transformation(origin = {1590, -606}, extent = {{-5, -5}, {5, 5}})));
    Hydronic.RealOutput primaryPumpPower(unit = "W")
      annotation(Placement(transformation(origin = {1590, -639}, extent = {{-5, -5}, {5, 5}})));

    Hydronic.SplitHeatPump heatPump(C = CHeatPump, UA = UAHeatPump, TSurroundings = TAmbient, VFlowMin = VFlowHeatPumpMin, indoorShare = indoorShare, PStandbyOutdoor = PStandbyOutdoor, PStandbyIndoor = PStandbyIndoor, TLwtMax = TLwtMax, dTLwtRestart = dTLwtRestart, TOutdoorGrid = TOutdoorGrid, TLwtGrid = TLwtGrid, QTable = QHeatPumpTable, COPTable = COPTable, tauRamp = tauRamp, tauStop = tauStop, TStart = TStartPlant) "The indoor unit"
      annotation(Placement(transformation(origin = {1387.5, -210}, extent = {{-45, -60}, {45, 60}})));
    Hydronic.CheckValve hpCheck(c = cWater, dpNominal = dpHeatPumpNominal, VFlowNominal = VFlowNominal, dpCrack = dpCrack, leakage = leakage) "The heat pump's water side and the check valve at its outlet"
      annotation(Placement(transformation(origin = {1294.5, -225}, extent = {{-12, -12}, {12, 12}}, rotation = 180)));
    Hydronic.Volume hpSupply(C = cWater * VPipe, UA = UAPipe, TSurroundings = TAmbient, TStart = TStartPlant)
      annotation(Placement(transformation(origin = {1246.5, -192}, extent = {{-12, -12}, {12, 12}}, rotation = 90)));
    Hydronic.FlowMeter primaryMeter(c = cWater, VFlowMin = VFlowMeterMin)
      annotation(Placement(transformation(origin = {1246.5, -150}, extent = {{-12, -12}, {12, 12}}, rotation = 90)));
    Hydronic.ThreeWayValve siegValve(c = cWater, C = cWater * VPipe, UA = UAPipe, TSurroundings = TAmbient, TStart = TStartPlant, dpRestNominal = dpSiegSendNominal, dpDrivenNominal = dpSiegKeepNominal, VFlowNominal = VFlowNominal, leakage = leakage) "The Siegenthaler valve: at rest all sent to the hot header, driven all kept"
      annotation(Placement(transformation(origin = {1071, -117}, extent = {{-12, -12}, {12, 12}})));
    Hydronic.ValveMotor siegMotor(travel = siegTravel, tOnset = siegOnset, tComplete = siegComplete, tStart = siegStart)
      annotation(Placement(transformation(origin = {1071, -63}, extent = {{-12, -21}, {12, 21}}, rotation = -90)));
    Hydronic.Volume siegKeepPipe(C = cWater * VPipe, UA = UAPipe, TSurroundings = TAmbient, TStart = TStartPlant) "Sensed pipe of the kept water"
      annotation(Placement(transformation(origin = {1071, -157.5}, extent = {{-12, -12}, {12, 12}}, rotation = -90)));
    Hydronic.FlowMeter siegMeter(c = cWater, VFlowMin = VFlowMeterMin)
      annotation(Placement(transformation(origin = {1071, -199.5}, extent = {{-12, -12}, {12, 12}}, rotation = -90)));
    Hydronic.Volume siegTee(C = cWater * VPipe, UA = UAPipe, TSurroundings = TAmbient, TStart = TStartPlant) "Where the kept water joins the return to the heat pump"
      annotation(Placement(transformation(origin = {1071, -237}, extent = {{-12, -12}, {12, 12}}, rotation = -90)));
    Hydronic.Resistance hpReturn(c = cWater, dpNominal = dpHeatPumpReturnNominal, VFlowNominal = VFlowNominal) "Cold header to the Siegenthaler tee"
      annotation(Placement(transformation(origin = {1002, -375}, extent = {{-12, -12}, {12, 12}}, rotation = 90)));
    Hydronic.Pump primaryPump(c = cWater, dpShutoff = dpPrimaryPumpShutoff, VFlowMax = VFlowPumpMax, PNominal = PPrimaryPump)
      annotation(Placement(transformation(origin = {1180.5, -255}, extent = {{-12, -12}, {12, 12}})));
    Hydronic.Changeover primaryPumpRelay "Who runs the primary pump: at rest the heat pump, driven the scada"
      annotation(Placement(transformation(origin = {1140, -217.5}, extent = {{-12, -12}, {12, 12}})));

  equation
    connect(heatPump.outlet, hpCheck.port_a)
      annotation(Line(points = {{1342.5, -225}, {1306.5, -225}}, color = {0, 90, 180}, thickness = 0.5));
    connect(hpCheck.port_b, hpSupply.port_a)
      annotation(Line(points = {{1282.5, -225}, {1246.5, -225}, {1246.5, -204}}, color = {0, 90, 180}, thickness = 0.5));
    connect(hpSupply.port_b, primaryMeter.port_a)
      annotation(Line(points = {{1246.5, -180}, {1246.5, -162}}, color = {0, 90, 180}, thickness = 0.5));
    connect(primaryMeter.port_b, siegValve.common)
      annotation(Line(points = {{1246.5, -138}, {1246.5, -117}, {1083, -117}}, color = {0, 90, 180}, thickness = 0.5));
    connect(siegValve.driven, siegKeepPipe.port_a)
      annotation(Line(points = {{1071, -129}, {1071, -145.5}}, color = {0, 90, 180}, thickness = 0.5));
    connect(siegKeepPipe.port_b, siegMeter.port_a)
      annotation(Line(points = {{1071, -169.5}, {1071, -187.5}}, color = {0, 90, 180}, thickness = 0.5));
    connect(siegMeter.port_b, siegTee.port_a)
      annotation(Line(points = {{1071, -211.5}, {1071, -225}}, color = {0, 90, 180}, thickness = 0.5));
    connect(siegTee.port_b, primaryPump.port_a)
      annotation(Line(points = {{1071, -249}, {1071, -255}, {1168.5, -255}}, color = {0, 90, 180}, thickness = 0.5));
    connect(hpReturn.port_b, siegTee.port_b)
      annotation(Line(points = {{1002, -363}, {1002, -255}, {1071, -255}, {1071, -249}}, color = {0, 90, 180}, thickness = 0.5));
    connect(primaryPump.port_b, heatPump.inlet)
      annotation(Line(points = {{1192.5, -255}, {1342.5, -255}}, color = {0, 90, 180}, thickness = 0.5));
    connect(coldHeader.port_b, hpReturn.port_a)
      annotation(Line(points = {{897, -475.5}, {1002, -475.5}, {1002, -387}}, color = {0, 90, 180}, thickness = 0.5));
    connect(siegValve.rest, hotHeader.port_b)
      annotation(Line(points = {{1059, -117}, {939, -117}, {939, -193.5}, {897, -193.5}}, color = {0, 90, 180}, thickness = 0.5));
    connect(hpEnable, heatPump.call)
      annotation(Line(points = {{1365, -112.5}, {1365, -150}}, color = {0, 0, 127}));
    connect(hpScadaControl, heatPump.scadaControl)
      annotation(Line(points = {{1387.5, -112.5}, {1387.5, -150}}, color = {0, 0, 127}));
    connect(TOutdoor, heatPump.TOutdoor)
      annotation(Line(points = {{1410, -112.5}, {1410, -150}}, color = {0, 0, 127}));
    connect(primaryPumpOn, primaryPumpRelay.u1)
      annotation(Line(points = {{1110, -224.7}, {1128, -224.7}}, color = {0, 0, 127}));
    connect(primaryPumpScadaControl, primaryPumpRelay.control)
      annotation(Line(points = {{1140, -250.5}, {1140, -229.5}}, color = {0, 0, 127}));
    connect(heatPump.pumpCall, primaryPumpRelay.u0)
      annotation(Line(points = {{1342.5, -240}, {1320, -240}, {1320, -177}, {1113, -177}, {1113, -210.3}, {1128, -210.3}}, color = {0, 0, 127}));
    connect(primaryPumpRelay.y, primaryPump.on)
      annotation(Line(points = {{1152, -217.5}, {1173.3, -217.5}, {1173.3, -243}}, color = {0, 0, 127}));
    connect(primaryPumpSpeed, primaryPump.speed)
      annotation(Line(points = {{1187.7, -210}, {1187.7, -243}}, color = {0, 0, 127}));
    connect(siegMotorOn, siegMotor.on)
      annotation(Line(points = {{1081.5, -18}, {1081.5, -51}}, color = {0, 0, 127}));
    connect(siegTowardKeep, siegMotor.toward)
      annotation(Line(points = {{1060.5, -18}, {1060.5, -51}}, color = {0, 0, 127}));
    connect(siegMotor.position, siegValve.position)
      annotation(Line(points = {{1071, -75}, {1071, -105}}, color = {0, 0, 127}));
    hpLwt = heatPump.T;
    hpEwt = siegTee.T;
    primaryFlow = primaryMeter.reading;
    siegFlow = siegMeter.reading;
    siegHot = siegKeepPipe.T;
    siegCold = coldHeader.T;
    siegKeep = siegMotor.position;
    hpOduPower = heatPump.oduPower;
    hpIduPower = heatPump.iduPower;
    primaryPumpPower = primaryPump.power;
    heatPumpHeat = heatPump.Q;
    QLossSource = heatPump.QLoss + hpSupply.QLoss + siegValve.QLoss + siegKeepPipe.QLoss + siegTee.QLoss;
    ESource = heatPump.E + hpSupply.E + siegValve.E + siegKeepPipe.E + siegTee.E;
    annotation(
      experiment(StartTime = 0, StopTime = 86400, Tolerance = 1e-6, Interval = 60),
      Diagram(coordinateSystem(extent = {{0, -1200}, {1890, 90}}, preserveAspectRatio = true), graphics = {
        Rectangle(extent = {{1305, -375}, {1410, -585}}, lineColor = {0, 0, 0}, fillColor = {235, 235, 235}, fillPattern = FillPattern.Solid),
        Ellipse(extent = {{1320, -390}, {1395, -465}}, lineColor = {0, 0, 0}, fillColor = {255, 255, 255}, fillPattern = FillPattern.Solid),
        Ellipse(extent = {{1320, -495}, {1395, -570}}, lineColor = {0, 0, 0}, fillColor = {255, 255, 255}, fillPattern = FillPattern.Solid),
        Line(points = {{1365, -270}, {1365, -375}}, color = {255, 190, 0}, thickness = 1),
        Line(points = {{1380, -270}, {1380, -375}}, color = {255, 190, 0}, thickness = 1),
        Text(extent = {{1290, -595}, {1425, -625}}, textString = "outdoor unit", textColor = {0, 0, 0})}),
      Icon(graphics = {
        Rectangle(extent = {{-100, -100}, {100, 100}}, lineColor = {0, 0, 0}, fillColor = {255, 255, 255}, fillPattern = FillPattern.Solid),
        Text(extent = {{-90, 30}, {90, -30}}, textString = "%name", textColor = {0, 0, 0})}),
      Documentation(info = "<html><p>The pipework of the Beech schematic, built of the parts in Hydronic. The outdoor unit is drawn and not modelled apart from the indoor unit: the heat pump is one part.</p></html>"));
  end Plant;
end Beech;
