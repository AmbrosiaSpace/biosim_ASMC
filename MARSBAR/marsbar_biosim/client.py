"""Typed REST client for a local BioSim server.

This is the only module in MARSBAR that speaks HTTP to BioSim. It parses every
response into frozen dataclasses at this boundary -- nothing downstream sees raw
JSON (build spec standard 4).

Two things confirmed against the live server and `SimulationController.java` /
`BioDriver.java` while designing this module, not assumed from documentation:

1. **BioSim's driver free-runs on a background thread unless the XML config sets
   `startPaused="true"`.** There is no REST pause/resume endpoint. `POST .../tick`
   calls `BioDriver.advanceOneTick()`, which force-pauses first, but its own
   doc-comment warns "not pausing the simulation before using this method can be
   very risky." A freshly-started `default.biosim` (`startPaused="false"`)
   advanced ~230 ticks on its own in a few seconds of nothing but GETs. `tick()`
   here single-steps correctly, but it is only a safe control mode if the config
   started paused -- that is `config/xml_builder.py`'s responsibility (build spec
   step 3), not this module's.
2. **`initialFlowRates` is not the value at simulation start.**
   `SingleFlowRateControllable.setInitialDesiredFlowRates()` -- called by every
   generated REST setter -- overwrites the reset-baseline and the live
   `desiredFlowRates` together. After MARSBAR starts writing setpoints every
   tick, `initial == desired` holds at all times by construction. See
   `FlowRates` below.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal, NoReturn

import requests
from requests.adapters import HTTPAdapter
from urllib3.util import Retry

from marsbar_biosim.units import Ticks

# --------------------------------------------------------------------------- #
# Exceptions
# --------------------------------------------------------------------------- #


class BioSimError(Exception):
    """Base for every error this client raises; carries the failing request."""

    def __init__(
        self, message: str, *, status_code: int | None = None, endpoint: str | None = None
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.endpoint = endpoint


class SimulationEndedError(BioSimError):
    """Raised by `tick()` once this client has observed `simulation_ended=True`
    for that `sim_id` (tracked from the last `get_state()`/`get_globals()` call).

    BioSim itself does not reject calls on an ended simulation, so this is a
    client-side, best-effort guard -- it only catches misuse if something calls
    `tick()` again after code in this process already saw the end condition via
    a state fetch. It cannot catch the very first over-tick, and a fresh client
    instance has no memory of prior runs.
    """


class BioSimModuleNotFoundError(BioSimError):
    """BioSim returned 404 for an unknown module name or an unknown consumer/
    producer resource type on an otherwise-valid module.

    Named to avoid shadowing Python's builtin `ModuleNotFoundError` (raised by
    failed imports) -- build spec section 6 names this exception
    `ModuleNotFoundError`, but reusing that name here would risk a bare
    `except ModuleNotFoundError:` elsewhere in the codebase silently catching
    the wrong thing.
    """


# --------------------------------------------------------------------------- #
# Value dataclasses
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class FlowRates:
    """The four flow-rate arrays BioSim reports per consumer/producer definition.

    `initial` is the desired rate as of the last explicit configuration (XML at
    start, or a REST `set_*_flows()` call since) -- not a fixed t=0 baseline.
    Once MARSBAR is writing setpoints every tick, `initial == desired` always.
    `actual` is the starvation diagnostic: `actual < desired` means the store
    behind this connection could not supply what was asked for.
    """

    max: tuple[float, ...]
    desired: tuple[float, ...]
    actual: tuple[float, ...]
    initial: tuple[float, ...]


@dataclass(frozen=True)
class ConsumerDefinition:
    resource_type: str
    rates: FlowRates
    connections: tuple[str, ...]


@dataclass(frozen=True)
class ProducerDefinition:
    resource_type: str
    rates: FlowRates
    connections: tuple[str, ...]


@dataclass(frozen=True)
class Malfunction:
    id: int
    name: str
    intensity: str
    length: str
    performed: bool
    tick_to_malfunction: int
    done_enough_repair_work: bool


@dataclass(frozen=True)
class GlobalState:
    sim_id: int
    simulation_is_paused: bool
    simulation_started: bool
    simulation_ended: bool
    ticks_gone_by: Ticks
    run_till_n: int
    run_till_crew_death: bool
    run_till_plant_death: bool
    looping: bool
    driver_stutter_length: int
    tick_length: float


@dataclass(frozen=True)
class StoreProperties:
    current_level: float
    current_capacity: float
    overflow: float
    """Nonzero in a nominal run means `Store.add()` silently discarded mass --
    monitor every store every tick (CLAUDE.md guardrail 7)."""
    is_pipe: bool | None


@dataclass(frozen=True)
class SimEnvironmentProperties:
    temperature: float
    temperature_kelvin: float
    light_intensity: float
    current_volume: float
    initial_volume: float
    day_length: float
    hour_of_day_start: float
    max_lumens: float
    relative_humidity: float
    airlock_volume: float
    total_pressure: float
    total_moles: float
    dangerous_oxygen_threshold: float
    leak_rate: float
    initial_total_pressure: float
    o2_moles: float
    co2_moles: float
    other_moles: float
    vapor_moles: float
    nitrogen_moles: float


@dataclass(frozen=True)
class ScheduledActivity:
    name: str
    time_length: float
    activity_intensity: float


@dataclass(frozen=True)
class CrewPersonInfo:
    """`o2_consumed` through `grey_water_produced` are **per-tick** values --
    BaseCrewPerson.java's javadoc is explicit ("...during the current tick")
    -- not running totals. Reading one at the end of a long run and seeing 0
    most often means the person had nothing to consume that tick (e.g. an
    empty FoodStore), not that consumption was never tracked; check a tick
    where the relevant store still has stock before concluding otherwise.
    """

    name: str
    age: float
    weight: float
    sex: str
    current_activity: ScheduledActivity | None
    time_activity_performed: float
    o2_consumed: float
    co2_produced: float
    calories_consumed: float
    potable_water_consumed: float
    dirty_water_produced: float
    grey_water_produced: float
    schedule: tuple[ScheduledActivity, ...]


@dataclass(frozen=True)
class CrewGroupProperties:
    crew_people: tuple[CrewPersonInfo, ...]


@dataclass(frozen=True)
class ShelfInfo:
    plant_type: str
    crop_area_used: float
    crop_area_total: float
    time_till_canopy_closure: float
    harvest_interval: float
    ppf_needed: float
    moles_of_co2_inhaled: float


@dataclass(frozen=True)
class BiomassPSProperties:
    shelves: tuple[ShelfInfo, ...]


# --------------------------------------------------------------------------- #
# ModuleState: a tagged union over the closed set of "properties" shapes
# confirmed from SimulationController.buildModuleProperties() -- Store,
# SimEnvironment, CrewGroup, BiomassPS, GenericSensor/GenericActuator, and
# "no properties key at all" are the only cases that method ever produces.
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class _ModuleStateBase:
    module_name: str
    module_type: str
    consumers: tuple[ConsumerDefinition, ...]
    producers: tuple[ProducerDefinition, ...]
    malfunctions: tuple[Malfunction, ...]


@dataclass(frozen=True)
class StoreModuleState(_ModuleStateBase):
    properties: StoreProperties


@dataclass(frozen=True)
class SimEnvironmentModuleState(_ModuleStateBase):
    properties: SimEnvironmentProperties


@dataclass(frozen=True)
class CrewGroupModuleState(_ModuleStateBase):
    properties: CrewGroupProperties


@dataclass(frozen=True)
class BiomassPSModuleState(_ModuleStateBase):
    properties: BiomassPSProperties


@dataclass(frozen=True)
class FlowModuleState(_ModuleStateBase):
    """Modules with no bespoke `"properties"` block: PowerPS, VCCR, OGS, CRS,
    CDRS, Incinerator, WaterRS, Dehumidifier, Fan, Injector/Accumulator, RPCM,
    IATCS, etc. Confirmed exhaustive against `buildModuleProperties()` -- every
    module type not covered by the other variants returns an empty properties
    map, and BioSim omits the `"properties"` key entirely in that case."""


@dataclass(frozen=True)
class UnparsedModuleState(_ModuleStateBase):
    """Fallback for module types without a typed shape yet: `GenericSensor`'s
    `alarmThresholds` is a sparse dict (only enabled bands appear) that doesn't
    fit a fixed dataclass well, and neither Sensor nor Actuator modules are in
    MARSBAR's component list (build spec section 4). Kept typed-but-opaque
    rather than modeled, and also covers any future module type this client
    hasn't seen -- `get_state()` never crashes on an unrecognized module."""

    raw_properties: Mapping[str, object]


ModuleState = (
    StoreModuleState
    | SimEnvironmentModuleState
    | CrewGroupModuleState
    | BiomassPSModuleState
    | FlowModuleState
    | UnparsedModuleState
)


@dataclass(frozen=True)
class SimulationState:
    globals: GlobalState
    modules: Mapping[str, ModuleState]


@dataclass(frozen=True)
class RunLog:
    config_xml: str
    run_started: str
    sim_id: int
    run_ended: bool
    ticks: tuple[SimulationState, ...]
    """Per-tick log records (`ticks.jsonl`, only present with `--writeTicks`).
    Confirmed structurally identical to `get_state()`'s response
    (`{"globals": ..., "modules": ...}`), so the same parser produces these."""


# --------------------------------------------------------------------------- #
# Parsing: BioSim JSON (as returned by requests' `.json()`, typed `Any`) ->
# the dataclasses above. This is the only part of the module that touches
# untyped data; everything past this boundary is typed.
# --------------------------------------------------------------------------- #


def _dict(data: Any, key: str) -> dict[str, Any]:
    value = data[key]
    if not isinstance(value, dict):
        raise BioSimError(f"expected {key!r} to be an object, got {type(value).__name__}")
    return value


def _list(data: Any, key: str, default: list[Any] | None = None) -> list[Any]:
    value = data.get(key, default if default is not None else [])
    if not isinstance(value, list):
        raise BioSimError(f"expected {key!r} to be an array, got {type(value).__name__}")
    return value


def _floats(data: Any, key: str) -> tuple[float, ...]:
    return tuple(float(v) for v in _list(data, key))


def _parse_flow_rates(data: Any) -> FlowRates:
    return FlowRates(
        max=_floats(data, "maxFlowRates"),
        desired=_floats(data, "desiredFlowRates"),
        actual=_floats(data, "actualFlowRates"),
        initial=_floats(data, "initialFlowRates"),
    )


def _parse_consumer(data: Any) -> ConsumerDefinition:
    return ConsumerDefinition(
        resource_type=str(data["type"]),
        rates=_parse_flow_rates(_dict(data, "rates")),
        connections=tuple(str(c) for c in _list(data, "connections")),
    )


def _parse_producer(data: Any) -> ProducerDefinition:
    return ProducerDefinition(
        resource_type=str(data["type"]),
        rates=_parse_flow_rates(_dict(data, "rates")),
        connections=tuple(str(c) for c in _list(data, "connections")),
    )


def _parse_malfunction(data: Any) -> Malfunction:
    return Malfunction(
        id=int(data["id"]),
        name=str(data["name"]),
        intensity=str(data["intensity"]),
        length=str(data["length"]),
        performed=bool(data["performed"]),
        tick_to_malfunction=int(data["tickToMalfunction"]),
        done_enough_repair_work=bool(data["doneEnoughRepairWork"]),
    )


def _parse_globals(data: Any) -> GlobalState:
    return GlobalState(
        sim_id=int(data["myID"]),
        simulation_is_paused=bool(data["simulationIsPaused"]),
        simulation_started=bool(data["simulationStarted"]),
        simulation_ended=bool(data["simulationEnded"]),
        ticks_gone_by=Ticks(int(data["ticksGoneBy"])),
        run_till_n=int(data["runTillN"]),
        run_till_crew_death=bool(data["runTillCrewDeath"]),
        run_till_plant_death=bool(data["runTillPlantDeath"]),
        looping=bool(data["looping"]),
        driver_stutter_length=int(data["driverStutterLength"]),
        tick_length=float(data["tickLength"]),
    )


def _parse_store_properties(data: Any) -> StoreProperties:
    is_pipe = data.get("isPipe")
    return StoreProperties(
        current_level=float(data["currentLevel"]),
        current_capacity=float(data["currentCapacity"]),
        overflow=float(data["overflow"]),
        is_pipe=bool(is_pipe) if is_pipe is not None else None,
    )


def _parse_sim_environment_properties(data: Any) -> SimEnvironmentProperties:
    return SimEnvironmentProperties(
        temperature=float(data["temperature"]),
        temperature_kelvin=float(data["temperatureInKelvin"]),
        light_intensity=float(data["lightIntensity"]),
        current_volume=float(data["currentVolume"]),
        initial_volume=float(data["initialVolume"]),
        day_length=float(data["dayLength"]),
        hour_of_day_start=float(data["hourOfDayStart"]),
        max_lumens=float(data["maxLumens"]),
        relative_humidity=float(data["relativeHumidity"]),
        airlock_volume=float(data["airLockVolume"]),
        total_pressure=float(data["totalPressure"]),
        total_moles=float(data["totalMoles"]),
        dangerous_oxygen_threshold=float(data["dangerousOxygenThreshold"]),
        leak_rate=float(data["leakRate"]),
        initial_total_pressure=float(data["initialTotalPressure"]),
        o2_moles=float(data["o2Moles"]),
        co2_moles=float(data["co2Moles"]),
        other_moles=float(data["otherMoles"]),
        vapor_moles=float(data["vaporMoles"]),
        nitrogen_moles=float(data["nitrogenMoles"]),
    )


def _parse_scheduled_activity(data: Any) -> ScheduledActivity:
    return ScheduledActivity(
        name=str(data["name"]),
        time_length=float(data["timeLength"]),
        activity_intensity=float(data["activityIntensity"]),
    )


def _parse_crew_person(data: Any) -> CrewPersonInfo:
    current_activity_data = data.get("currentActivity")
    current_activity = (
        _parse_scheduled_activity(current_activity_data) if current_activity_data else None
    )
    schedule_data = _dict(data, "schedule")
    return CrewPersonInfo(
        name=str(data["name"]),
        age=float(data["age"]),
        weight=float(data["weight"]),
        sex=str(data["sex"]),
        current_activity=current_activity,
        time_activity_performed=float(data["timeActivityPerformed"]),
        o2_consumed=float(data["O2Consumed"]),
        co2_produced=float(data["CO2Produced"]),
        calories_consumed=float(data["caloriesConsumed"]),
        potable_water_consumed=float(data["potableWaterConsumed"]),
        dirty_water_produced=float(data["dirtyWaterProduced"]),
        grey_water_produced=float(data["greyWaterProduced"]),
        schedule=tuple(
            _parse_scheduled_activity(a) for a in _list(schedule_data, "orderedSchedule")
        ),
    )


def _parse_crew_group_properties(data: Any) -> CrewGroupProperties:
    return CrewGroupProperties(
        crew_people=tuple(_parse_crew_person(p) for p in _list(data, "crewPeople"))
    )


def _parse_shelf(data: Any) -> ShelfInfo:
    return ShelfInfo(
        plant_type=str(data["plantType"]),
        crop_area_used=float(data["cropAreaUsed"]),
        crop_area_total=float(data["cropAreaTotal"]),
        time_till_canopy_closure=float(data["timeTillCanopyClosure"]),
        harvest_interval=float(data["harvestInterval"]),
        ppf_needed=float(data["ppfNeeded"]),
        moles_of_co2_inhaled=float(data["molesOfCO2Inhaled"]),
    )


def _parse_biomass_ps_properties(data: Any) -> BiomassPSProperties:
    return BiomassPSProperties(shelves=tuple(_parse_shelf(s) for s in _list(data, "shelves")))


def _parse_module(data: Any) -> ModuleState:
    consumers = tuple(_parse_consumer(c) for c in _list(data, "consumers"))
    producers = tuple(_parse_producer(p) for p in _list(data, "producers"))
    malfunctions = tuple(_parse_malfunction(m) for m in _list(data, "malfunctions"))
    base_kwargs: dict[str, Any] = {
        "module_name": str(data["moduleName"]),
        "module_type": str(data["moduleType"]),
        "consumers": consumers,
        "producers": producers,
        "malfunctions": malfunctions,
    }

    properties = data.get("properties")
    if properties is None:
        return FlowModuleState(**base_kwargs)
    if not isinstance(properties, dict):
        raise BioSimError(f"expected 'properties' to be an object, got {type(properties).__name__}")

    if "currentLevel" in properties and "currentCapacity" in properties:
        return StoreModuleState(**base_kwargs, properties=_parse_store_properties(properties))
    if "o2Moles" in properties:
        return SimEnvironmentModuleState(
            **base_kwargs, properties=_parse_sim_environment_properties(properties)
        )
    if "crewPeople" in properties:
        return CrewGroupModuleState(
            **base_kwargs, properties=_parse_crew_group_properties(properties)
        )
    if "shelves" in properties:
        return BiomassPSModuleState(
            **base_kwargs, properties=_parse_biomass_ps_properties(properties)
        )
    return UnparsedModuleState(**base_kwargs, raw_properties=properties)


def _parse_simulation_state(data: Any) -> SimulationState:
    globals_state = _parse_globals(_dict(data, "globals"))
    modules_data = _dict(data, "modules")
    modules: dict[str, ModuleState] = {}
    for module_data in modules_data.values():
        module_state = _parse_module(module_data)
        modules[module_state.module_name] = module_state
    return SimulationState(globals=globals_state, modules=modules)


# --------------------------------------------------------------------------- #
# Client
# --------------------------------------------------------------------------- #

MalfunctionIntensity = Literal["LOW_MALF", "MEDIUM_MALF", "SEVERE_MALF"]
MalfunctionLength = Literal["TEMPORARY_MALF", "PERMANENT_MALF"]


class BioSimClient:
    """Typed wrapper over a single BioSim server's REST API.

    Retry-with-backoff applies to GET requests only. Retrying a failed
    `POST .../tick` or a flow-rate update on a network hiccup is not safe: if
    the original request actually reached the server before the connection
    dropped, a blind retry would double-tick the simulation or double-apply a
    setpoint. Mutating calls get an explicit timeout and raise immediately on
    failure -- the caller decides whether to re-check state and retry by hand.
    """

    def __init__(
        self,
        base_url: str = "http://localhost:8009",
        *,
        timeout: float = 10.0,
        max_retries: int = 3,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout
        self._ended_sims: set[int] = set()
        self._session = requests.Session()
        retry = Retry(
            total=max_retries,
            backoff_factor=0.5,
            status_forcelist=(502, 503, 504),
            allowed_methods=frozenset({"GET"}),
        )
        adapter = HTTPAdapter(max_retries=retry)
        self._session.mount("http://", adapter)
        self._session.mount("https://", adapter)

    def _request(self, method: str, path: str, **kwargs: Any) -> requests.Response:
        url = f"{self._base_url}{path}"
        try:
            response = self._session.request(method, url, timeout=self._timeout, **kwargs)
        except requests.RequestException as exc:
            raise BioSimError(f"{method} {path} failed: {exc}", endpoint=path) from exc
        if not response.ok:
            self._raise_for_error(method, path, response)
        return response

    def _raise_for_error(self, method: str, path: str, response: requests.Response) -> NoReturn:
        message = f"{method} {path} -> HTTP {response.status_code}"
        error: str | None = None
        try:
            body = response.json()
            if isinstance(body, dict):
                raw_error = body.get("error")
                error = str(raw_error) if raw_error is not None else None
        except ValueError:
            pass
        if error:
            message = f"{message}: {error}"
            if response.status_code == 404 and "module" in error.lower():
                raise BioSimModuleNotFoundError(
                    message, status_code=response.status_code, endpoint=path
                )
        raise BioSimError(message, status_code=response.status_code, endpoint=path)

    def _track_ended(self, sim_id: int, globals_state: GlobalState) -> None:
        if globals_state.simulation_ended:
            self._ended_sims.add(sim_id)

    def start(self, config_xml: str) -> int:
        response = self._request(
            "POST",
            "/api/simulation/start",
            data=config_xml.encode("utf-8"),
            headers={"Content-Type": "text/plain"},
        )
        return int(response.json()["simId"])

    def tick(self, sim_id: int) -> Ticks:
        if sim_id in self._ended_sims:
            raise SimulationEndedError(
                f"simulation {sim_id} already ended; refusing to tick it further"
            )
        response = self._request("POST", f"/api/simulation/{sim_id}/tick")
        return Ticks(int(response.json()["ticks"]))

    def get_state(self, sim_id: int) -> SimulationState:
        response = self._request("GET", f"/api/simulation/{sim_id}")
        state = _parse_simulation_state(response.json())
        self._track_ended(sim_id, state.globals)
        return state

    def get_globals(self, sim_id: int) -> GlobalState:
        response = self._request("GET", f"/api/simulation/{sim_id}/globals")
        globals_state = _parse_globals(response.json())
        self._track_ended(sim_id, globals_state)
        return globals_state

    def get_module(self, sim_id: int, module_name: str) -> ModuleState:
        response = self._request("GET", f"/api/simulation/{sim_id}/modules/{module_name}")
        return _parse_module(response.json())

    def _set_flows(
        self,
        kind: Literal["consumers", "producers"],
        sim_id: int,
        module_name: str,
        resource_type: str,
        desired_flow_rates: Sequence[float],
        connections: Sequence[str] | None,
    ) -> None:
        payload: dict[str, object] = {"desiredFlowRates": [float(r) for r in desired_flow_rates]}
        if connections is not None:
            payload["connections"] = list(connections)
        self._request(
            "POST",
            f"/api/simulation/{sim_id}/modules/{module_name}/{kind}/{resource_type}",
            json=payload,
        )

    def set_consumer_flows(
        self,
        sim_id: int,
        module_name: str,
        resource_type: str,
        desired_flow_rates: Sequence[float],
        *,
        connections: Sequence[str] | None = None,
    ) -> None:
        self._set_flows(
            "consumers", sim_id, module_name, resource_type, desired_flow_rates, connections
        )

    def set_producer_flows(
        self,
        sim_id: int,
        module_name: str,
        resource_type: str,
        desired_flow_rates: Sequence[float],
        *,
        connections: Sequence[str] | None = None,
    ) -> None:
        self._set_flows(
            "producers", sim_id, module_name, resource_type, desired_flow_rates, connections
        )

    def malfunction(
        self,
        sim_id: int,
        module_name: str,
        intensity: MalfunctionIntensity,
        length: MalfunctionLength,
        *,
        tick_to_occur: int | None = None,
    ) -> int:
        """Starts a malfunction on `module_name`, returning its malfunction ID
        (needed to later target it with `clear_malfunctions`)."""
        payload: dict[str, object] = {"intensity": intensity, "length": length}
        if tick_to_occur is not None:
            payload["tickToOccur"] = tick_to_occur
        response = self._request(
            "POST", f"/api/simulation/{sim_id}/modules/{module_name}/malfunctions", json=payload
        )
        return int(response.json()["malfunctionID"])

    def get_malfunctions(self, sim_id: int, module_name: str) -> tuple[Malfunction, ...]:
        response = self._request(
            "GET", f"/api/simulation/{sim_id}/modules/{module_name}/malfunctions"
        )
        return tuple(_parse_malfunction(m) for m in response.json())

    def clear_malfunctions(
        self, sim_id: int, module_name: str, malfunction_id: int | None = None
    ) -> None:
        path = f"/api/simulation/{sim_id}/modules/{module_name}/malfunctions"
        if malfunction_id is not None:
            path = f"{path}/{malfunction_id}"
        self._request("DELETE", path)

    def get_log(self, sim_id: int) -> RunLog:
        response = self._request("GET", f"/api/simulation/{sim_id}/log")
        body = response.json()
        return RunLog(
            config_xml=str(body["configXML"]),
            run_started=str(body["runStarted"]),
            sim_id=int(body["simID"]),
            run_ended=bool(body["runEnded"]),
            ticks=tuple(_parse_simulation_state(t) for t in body["ticks"]),
        )

    def list_simulations(self) -> tuple[int, ...]:
        response = self._request("GET", "/api/simulation")
        return tuple(int(i) for i in response.json()["simulations"])
