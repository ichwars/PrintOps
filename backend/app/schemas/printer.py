from datetime import date, datetime
from decimal import Decimal
from urllib.parse import urlparse

from pydantic import BaseModel, ConfigDict, Field, field_serializer, field_validator, model_validator

from backend.app.core.logging_filters import redact_camera_url
from backend.app.schemas.not_null import IgnoresNullForRequiredColumns
from backend.app.schemas.preheat_status import QueuePreheatStatus
from backend.app.services.equipment_costs import calculate_hourly_rate, calculate_residual_value
from backend.app.utils.printer_models import supports_nozzle_flow_type


class WLEDPresets(BaseModel):
    idle: int | None = Field(default=None, ge=1, le=250)
    prepare: int | None = Field(default=None, ge=1, le=250)
    printing: int | None = Field(default=None, ge=1, le=250)
    paused: int | None = Field(default=None, ge=1, le=250)
    finished: int | None = Field(default=None, ge=1, le=250)
    error: int | None = Field(default=None, ge=1, le=250)
    queue_waiting: int | None = Field(default=None, ge=1, le=250)
    filament_problem: int | None = Field(default=None, ge=1, le=250)
    hms_error: int | None = Field(default=None, ge=1, le=250)
    offline: int | None = Field(default=None, ge=1, le=250)


class WLEDStoredConfig(BaseModel):
    enabled: bool = False
    base_url: str | None = None
    presets: WLEDPresets = Field(default_factory=WLEDPresets)
    finished_timeout_seconds: int | None = Field(default=None, ge=0, le=86400)

    @field_serializer("base_url")
    def _mask_stored_url_login(self, value: str | None) -> str | None:
        return redact_camera_url(value) if value else value


class WLEDConfig(WLEDStoredConfig):
    base_url: str | None = Field(default=None, max_length=500)

    @field_validator("base_url")
    @classmethod
    def _validate_base_url(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.strip().rstrip("/")
        if not normalized:
            return None

        from backend.app.api.routes._url_safety import assert_safe_lan_service_url

        assert_safe_lan_service_url(normalized, label="WLED URL")
        parsed = urlparse(normalized)
        if parsed.username is not None or parsed.password is not None:
            raise ValueError("WLED URL must not include credentials")
        if parsed.path or parsed.params or parsed.query or parsed.fragment or not parsed.hostname or parsed.port == 0:
            raise ValueError("WLED URL requires only the controller address and optional port")
        return normalized

    @model_validator(mode="after")
    def _require_base_url_when_enabled(self):
        if self.enabled and not self.base_url:
            raise ValueError("base_url is required when WLED is enabled")
        return self


class WLEDPreset(BaseModel):
    id: int
    name: str


class WLEDPresetListRequest(BaseModel):
    base_url: str = Field(max_length=500)

    @field_validator("base_url")
    @classmethod
    def _validate_base_url(cls, value: str) -> str:
        normalized = WLEDConfig._validate_base_url(value)
        if not normalized:
            raise ValueError("base_url is required")
        return normalized


class WLEDPresetTestRequest(WLEDPresetListRequest):
    preset_id: int = Field(ge=1, le=250)


class WLEDConnectionInfo(BaseModel):
    name: str | None = None
    version: str | None = None


class PrinterBase(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)
    serial_number: str = Field(..., min_length=1, max_length=50)

    @field_validator("serial_number")
    @classmethod
    def _normalize_serial_number(cls, v: str) -> str:
        """Uppercase and trim the serial number.

        Bambu serial numbers are uppercase alphanumeric, and the MQTT report
        topic ``device/<serial>/report`` is case-sensitive. A serial entered
        in the wrong case (or with stray whitespace) connects and subscribes
        without error but never receives a message — the printer publishes to
        the correctly-cased topic, so every status field stays unknown (#1465).
        Normalising on input makes the subscribed topic always match.
        """
        normalized = v.strip().upper()
        if not normalized:
            raise ValueError("serial_number must not be blank")
        return normalized

    ip_address: str = Field(
        ...,
        max_length=253,
        pattern=r"^(\d{1,3}(\.\d{1,3}){3}|[a-zA-Z0-9]([a-zA-Z0-9\-]{0,61}[a-zA-Z0-9])?(\.[a-zA-Z0-9]([a-zA-Z0-9\-]{0,61}[a-zA-Z0-9])?)*)$",
    )
    model: str | None = None
    model_code: str | None = Field(default=None, max_length=20)

    @field_validator("model_code")
    @classmethod
    def _normalize_model_code(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.strip().upper()
        return normalized or None

    location: str | None = None  # Group/location name
    auto_archive: bool = True
    require_plate_clear: bool | None = None
    external_camera_url: str | None = None
    external_camera_type: str | None = None  # "mjpeg", "rtsp", "snapshot", "usb"
    external_camera_enabled: bool = False
    camera_light_auto: bool = False
    external_camera_snapshot_url: str | None = None  # Optional single-frame override; #1177
    camera_rotation: int = 0  # 0, 90, 180, 270 degrees
    acquisition_date: date | None = None
    acquisition_value: Decimal | None = Field(default=None, ge=0)
    service_years: Decimal | None = Field(default=None, gt=0)
    annual_hours: Decimal | None = Field(default=None, gt=0)
    maintenance_rate: Decimal | None = Field(default=None, ge=0)
    nominal_power_watts: Decimal | None = Field(default=None, ge=0)


class PrinterCreate(PrinterBase):
    # access_code lives on the input shapes only — never on the default
    # PrinterResponse. Direct exposure on PRINTERS_READ would let a Viewer
    # connect to the printer's MQTT and bypass PrintOps's RBAC.
    access_code: str = Field(..., min_length=1, max_length=20)
    # Input shape validates the URL; PrinterResponse serialises stored rows
    # with WLEDStoredConfig so one bad stored URL cannot break GET /printers.
    wled_config: WLEDConfig | None = None

    @model_validator(mode="after")
    def _require_h2c_raw_model_code(self) -> "PrinterCreate":
        if (self.model or "").strip().upper() == "H2C" and self.model_code not in {"O1C", "O1C2"}:
            raise ValueError("H2C printers require raw model_code O1C or O1C2")
        return self


class PlateDetectionROI(BaseModel):
    """Region of interest for plate detection (percentages 0.0-1.0)."""

    x: float = Field(..., ge=0.0, le=1.0)  # X start %
    y: float = Field(..., ge=0.0, le=1.0)  # Y start %
    w: float = Field(..., ge=0.0, le=1.0)  # Width %
    h: float = Field(..., ge=0.0, le=1.0)  # Height %


class PrinterCostValues(BaseModel):
    acquisition_date: date | None = None
    acquisition_value: Decimal | None = Field(default=None, ge=0)
    service_years: Decimal | None = Field(default=None, gt=0)
    annual_hours: Decimal | None = Field(default=None, gt=0)
    maintenance_rate: Decimal | None = Field(default=None, ge=0)
    nominal_power_watts: Decimal | None = Field(default=None, ge=0)


class PrinterCostUpdate(PrinterCostValues):
    model_config = ConfigDict(extra="forbid")


class PrinterCostEntry(PrinterCostValues):
    model_config = ConfigDict(from_attributes=True)

    id: int
    provider: str
    name: str
    model: str | None
    residual_value: Decimal | None
    hourly_rate: Decimal | None


class PrinterCostInventory(BaseModel):
    printers: list[PrinterCostEntry]
    beta_providers: set[str]


class PrinterUpdate(IgnoresNullForRequiredColumns, PrinterCostValues):
    __orm_table__ = "printers"

    name: str | None = None
    ip_address: str | None = Field(
        default=None,
        max_length=253,
        pattern=r"^(\d{1,3}(\.\d{1,3}){3}|[a-zA-Z0-9]([a-zA-Z0-9\-]{0,61}[a-zA-Z0-9])?(\.[a-zA-Z0-9]([a-zA-Z0-9\-]{0,61}[a-zA-Z0-9])?)*)$",
    )
    access_code: str | None = None
    model: str | None = None
    model_code: str | None = Field(default=None, max_length=20)
    location: str | None = None
    is_active: bool | None = None
    auto_archive: bool | None = None
    require_plate_clear: bool | None = None
    print_hours_offset: float | None = None
    external_camera_url: str | None = None
    external_camera_type: str | None = None
    external_camera_enabled: bool | None = None
    camera_light_auto: bool | None = None
    external_camera_snapshot_url: str | None = None  # #1177
    camera_rotation: int | None = None  # 0, 90, 180, 270 degrees
    plate_detection_enabled: bool | None = None
    plate_detection_roi: PlateDetectionROI | None = None
    wled_config: WLEDConfig | None = None


class PrinterResponse(PrinterBase):
    wled_config: WLEDStoredConfig | None = None
    id: int
    is_active: bool
    nozzle_count: int = 1  # 1 or 2, auto-detected from MQTT
    firmware_version: str | None = None
    supports_nozzle_flow_type: bool = True
    print_hours_offset: float = 0.0
    external_camera_url: str | None = None
    external_camera_type: str | None = None
    external_camera_enabled: bool = False
    external_camera_snapshot_url: str | None = None  # #1177
    camera_rotation: int = 0  # 0, 90, 180, 270 degrees
    plate_detection_enabled: bool = False
    plate_detection_roi: PlateDetectionROI | None = None
    created_at: datetime
    updated_at: datetime
    residual_value: Decimal | None = None
    hourly_rate: Decimal | None = None

    class Config:
        from_attributes = True

    @field_validator("external_camera_url", "external_camera_snapshot_url", mode="after")
    @classmethod
    def _camera_credentials(cls, value: str | None) -> str | None:
        return redact_camera_url(value)

    @classmethod
    def from_orm_with_roi(cls, printer) -> "PrinterResponse":
        """Create response from ORM model, converting ROI fields to nested object."""
        data = {
            "id": printer.id,
            "name": printer.name,
            "serial_number": printer.serial_number,
            "ip_address": printer.ip_address,
            "model": printer.model,
            "model_code": printer.model_code,
            "firmware_version": printer.firmware_version,
            "location": printer.location,
            "auto_archive": printer.auto_archive,
            "external_camera_url": printer.external_camera_url,
            "external_camera_type": printer.external_camera_type,
            "external_camera_enabled": printer.external_camera_enabled,
            "camera_light_auto": bool(getattr(printer, "camera_light_auto", False)),
            "external_camera_snapshot_url": printer.external_camera_snapshot_url,
            "camera_rotation": printer.camera_rotation,
            "is_active": printer.is_active,
            "nozzle_count": printer.nozzle_count,
            "supports_nozzle_flow_type": supports_nozzle_flow_type(printer.model),
            "print_hours_offset": printer.print_hours_offset,
            "acquisition_date": printer.acquisition_date,
            "acquisition_value": printer.acquisition_value,
            "service_years": printer.service_years,
            "annual_hours": printer.annual_hours,
            "maintenance_rate": printer.maintenance_rate,
            "nominal_power_watts": printer.nominal_power_watts,
            "plate_detection_enabled": printer.plate_detection_enabled,
            "created_at": printer.created_at,
            "updated_at": printer.updated_at,
        }
        if printer.acquisition_date and printer.acquisition_value is not None and printer.service_years is not None:
            data["residual_value"] = calculate_residual_value(
                printer.acquisition_value, printer.acquisition_date, printer.service_years
            )
        if (
            printer.acquisition_value is not None
            and printer.service_years is not None
            and printer.annual_hours is not None
            and printer.maintenance_rate is not None
        ):
            data["hourly_rate"] = calculate_hourly_rate(
                printer.acquisition_value, printer.service_years, printer.annual_hours, printer.maintenance_rate
            )
        # Build ROI object if any ROI field is set
        if any(
            [
                printer.plate_detection_roi_x is not None,
                printer.plate_detection_roi_y is not None,
                printer.plate_detection_roi_w is not None,
                printer.plate_detection_roi_h is not None,
            ]
        ):
            data["plate_detection_roi"] = PlateDetectionROI(
                x=printer.plate_detection_roi_x or 0.15,
                y=printer.plate_detection_roi_y or 0.35,
                w=printer.plate_detection_roi_w or 0.70,
                h=printer.plate_detection_roi_h or 0.55,
            )
        return cls(**data)


class PrinterResponseWithSecret(PrinterResponse):
    """PrinterResponse + access_code. Returned ONLY to callers with
    PRINTERS_UPDATE (Admin / Operator JWTs, or single-trust auth-disabled mode).

    Viewers and API keys never receive this shape — they get the bare
    PrinterResponse without access_code, since holding the access_code lets
    the caller talk to the printer's MQTT directly and bypass PrintOps's RBAC.
    """

    access_code: str

    @field_validator("external_camera_url", "external_camera_snapshot_url", mode="after")
    @classmethod
    def _camera_credentials(cls, value: str | None) -> str | None:
        return value


class HMSErrorResponse(BaseModel):
    code: str
    attr: int = 0  # Attribute value for constructing wiki URL
    module: int
    severity: int  # 1=error, 2=warning, 3=notice, 0=invalid
    description: str | None = None  # Manufacturer text; no text is distinct from a guessed message.
    actions: list[str] = []  # List of user-facing action keys (e.g. "CHECK_FILAMENT")
    job_id: str | None = None  # Optional job ID for actions that require it (e.g. "CHECK_ASSISTANT")
    # Canonical hex identifier the firmware uses to match HMS-related commands.
    # 16 chars for `hms[]`-array faults (full 64-bit attr+code), 8 chars for
    # `print_error` faults. The frontend echoes this back as
    # HmsActionBody.print_error so we send the firmware-recognised key, not the
    # truncated short_code that historically caused silent command rejection
    # (#1830, H2D wrong-plate verification).
    full_code: str = ""


def hms_error_responses(errors: list | None) -> list[HMSErrorResponse]:
    """Use the same live fault contract in printer and API-key status views."""
    return [
        HMSErrorResponse(
            code=e.code,
            attr=e.attr,
            module=e.module,
            severity=e.severity,
            description=e.description,
            actions=e.actions,
            job_id=e.job_id,
            full_code=e.full_code,
        )
        for e in (errors or [])
    ]


class ExtruderSlot(BaseModel):
    ams_id: int | None = None
    has_filament: bool


class SlotCalibrationContext(BaseModel):
    extruder: int
    diameter: str
    flow: str | None = None


class AMSTray(BaseModel):
    id: int
    tray_color: str | None = None
    tray_type: str | None = None
    tray_sub_brands: str | None = None  # Full name like "PLA Basic", "PETG HF"
    tray_id_name: str | None = None  # Bambu filament ID like "A00-Y2" (can decode to color)
    tray_info_idx: str | None = None  # Filament preset ID like "GFA00"
    remain: int = 0
    k: float | None = None  # Pressure advance value (from tray or K-profile lookup)
    cali_idx: int | None = None  # Calibration index for K-profile lookup
    calibration_context: SlotCalibrationContext | None = None
    tag_uid: str | None = None  # RFID tag UID (any tag)
    tray_uuid: str | None = None  # Bambu Lab spool UUID (32-char hex)
    nozzle_temp_min: int | None = None  # Min nozzle temperature
    nozzle_temp_max: int | None = None  # Max nozzle temperature
    drying_temp: int | None = None  # RFID-recommended drying temp
    drying_time: int | None = None  # RFID-recommended drying time (hours)
    state: int | None = None  # AMS tray state: 9=empty, 10=spool present not loaded, 11=loaded
    hotend_installed: bool | None = None
    in_hotend: bool | None = None
    exists: bool | None = None  # Physical spool presence from tray_exist_bits, if available


class AMSUnit(BaseModel):
    id: int
    humidity: int | None = None
    temp: float | None = None
    is_ams_ht: bool = False  # True for AMS-HT (single spool), False for regular AMS (4 spools)
    tray: list[AMSTray] = []
    serial_number: str = ""  # AMS unit serial number (sn from MQTT)
    sw_ver: str = ""  # AMS firmware version (from get_version info.module)
    dry_time: int = 0  # Minutes remaining (0 = not drying, >0 = drying active)
    dry_status: int = 0  # 0=Off, 1=Checking, 2=Drying, 3=Cooling, 4=Stopping, 5=Error
    dry_sub_status: int = 0  # 0=Off, 1=Heating, 2=Dehumidify
    dry_sf_reason: list[int] = []  # Cannot-dry reasons from firmware (see CannotDryReason)
    dry_target_temp: int | None = None  # Active-cycle target °C (Bambu doesn't echo this)
    dry_filament: str | None = None  # Active-cycle filament name we sent
    module_type: str = ""
    ams_type: int | None = None
    dryer_slots: list[int] = Field(default_factory=list)
    dryer_humidity: int | None = None
    dryer_temp: float | None = None


class NozzleInfoResponse(BaseModel):
    nozzle_type: str = ""  # "stainless_steel" or "hardened_steel"
    nozzle_diameter: str = ""  # e.g., "0.4"


class NozzleRackSlot(BaseModel):
    """H2C nozzle rack slot (6-position tool-changer dock)."""

    id: int = 0
    nozzle_type: str = ""
    nozzle_diameter: str = ""
    wear: int | None = None
    print_time_s: int | None = None  # H2C: seconds this nozzle has printed, from "p_t" (#1908)
    stat: int | None = None  # Nozzle status (e.g. mounted/docked)
    max_temp: int = 0  # Max temperature rating °C (0 = not set)
    serial_number: str = ""  # Nozzle serial number
    filament_color: str = ""  # RGBA hex ("00000000" = no filament)
    filament_id: str = ""  # Bambu filament ID
    filament_type: str = ""  # Material type (e.g. "PLA", "PETG")
    addr_id: int | None = None  # H3C: home rack position 0-8 (the mounted hotend reports id 0)


class AmsLabelBody(BaseModel):
    label: str = Field(..., min_length=1, max_length=100)
    ams_serial: str = Field(default="", max_length=50)


class HmsActionBody(BaseModel):
    # Canonical hex identifier (HMSErrorResponse.full_code): 8 chars for
    # `print_error`-sourced faults, 16 chars for `hms[]`-array faults whose
    # full 64-bit code is the firmware's matching key. Length-bounded to
    # those two valid shapes to keep stray input from reaching the dispatcher.
    print_error: str = Field(..., min_length=8, max_length=16, pattern=r"^[0-9A-Fa-f]{8}([0-9A-Fa-f]{8})?$")
    # One of the HMSAction enum values. Length-capped to keep stray input from
    # reaching the dispatcher's `match` statement.
    action: str = Field(..., min_length=1, max_length=64)
    # The `subtask_id` snapshot from the HMSError that surfaced this dialog.
    # Bambu echoes it back in HMS-aware commands. Optional for idle errors.
    job_id: str | None = Field(default=None, max_length=64)


class FilaSwitchResponse(BaseModel):
    """Filament Track Switch (FTS) state — accessory that mediates AMS-to-extruder routing.

    When installed, the AMS info field reports bits 8-11 = 0xE (uninitialized)
    because slots are dynamically routed via the FTS rather than tied to a
    specific extruder. Frontend uses `installed` to suppress the per-extruder
    slot filter in the print modal. See #1162.
    """

    installed: bool = False
    # in[track] = currently loaded slot for that track (-1 = empty)
    in_slots: list[int] = []
    # out[track] = extruder this track terminates at (0 = right, 1 = left)
    out_extruders: list[int] = []
    stat: int = 0
    info: int = 0


class PrintOptionsResponse(BaseModel):
    """AI detection and print options from xcam data."""

    # Core AI detectors
    spaghetti_detector: bool = False
    print_halt: bool = False
    halt_print_sensitivity: str = "medium"  # Spaghetti sensitivity
    first_layer_inspector: bool = False
    printing_monitor: bool = False
    buildplate_marker_detector: bool = False
    allow_skip_parts: bool = False
    # Additional AI detectors (decoded from cfg bitmask)
    nozzle_clumping_detector: bool = True
    nozzle_clumping_sensitivity: str = "medium"
    pileup_detector: bool = True
    pileup_sensitivity: str = "medium"
    airprint_detector: bool = True
    airprint_sensitivity: str = "medium"
    auto_recovery_step_loss: bool = True
    filament_tangle_detect: bool = False


class PrinterControlConnection(BaseModel):
    """Current control-channel availability for a printer card."""

    local_status_available: bool = False
    local_control_available: bool = False
    developer_lan: bool | None = None
    cloud_configured: bool = False
    cloud_device_id: str | None = None
    active_control_path: str = "none"  # "local" | "cloud" | "none"


class NextPause(BaseModel):
    layer: int
    minutes: int | None = None


class PrinterStatus(BaseModel):
    id: int
    name: str
    connected: bool
    state: str | None = None
    plate_detection_paused: bool = False
    current_print: str | None = None
    subtask_name: str | None = None
    gcode_file: str | None = None
    progress: float | None = None
    remaining_time: int | None = None
    next_pause: NextPause | None = None
    queue_preheat: QueuePreheatStatus | None = None
    layer_num: int | None = None
    total_layers: int | None = None
    temperatures: dict | None = None
    cover_url: str | None = None
    hms_errors: list[HMSErrorResponse] = []
    ams: list[AMSUnit] = []
    ams_exists: bool = False
    extruder_slots: dict[str, ExtruderSlot] = {}
    vt_tray: list[AMSTray] = []  # Virtual tray / external spool(s)
    sdcard: bool = False  # SD card inserted
    store_to_sdcard: bool = False  # Store sent files on SD card
    timelapse: bool = False  # Timelapse recording active
    ipcam: bool = False  # Live view enabled
    wifi_signal: int | None = None  # WiFi signal strength in dBm
    wired_network: bool = False  # Ethernet connection detected
    door_open: bool = False  # Enclosure door open (X1 family/X2D/P2S/H2*)
    nozzles: list[NozzleInfoResponse] = []  # Nozzle hardware info (index 0=left/primary, 1=right)
    nozzle_rack: list[NozzleRackSlot] = []  # H2C 6-nozzle tool-changer rack
    print_options: PrintOptionsResponse | None = None  # AI detection and print options
    # Calibration stage tracking
    stg_cur: int = -1  # Current stage number (-1 = not calibrating)
    stg_cur_name: str | None = None  # Human-readable current stage name
    stg: list[int] = []  # List of stage numbers in calibration sequence
    # Air conditioning mode (0=cooling, 1=heating)
    airduct_mode: int = 0
    # Print speed level (1=silent, 2=standard, 3=sport, 4=ludicrous)
    speed_level: int = 2
    # Chamber light on/off
    chamber_light: bool = False
    # Active extruder for dual nozzle (0=right, 1=left)
    active_extruder: int = 0
    # AMS mapping for dual nozzle: which AMS is connected to which nozzle
    ams_mapping: list[int] = []
    print_ams_mapping: list[int] | None = None
    # Per-AMS extruder map: {ams_id: extruder_id} where 0=right, 1=left
    ams_extruder_map: dict[str, int] = {}
    # Filament Track Switch (FTS) accessory — when installed, AMS reports
    # bits 8-11 = 0xE (uninitialized) and routing is dynamic via the FTS. See #1162.
    fila_switch: FilaSwitchResponse | None = None
    # Currently loaded tray (global ID): 254 = external spool, 255 = no filament
    tray_now: int = 255
    current_backup_trays: dict[int, int] = {}
    expected_tray: int | None = None
    previous_tray: int | None = None
    # AMS status for filament change tracking
    # Main status: 0=idle, 1=filament_change, 2=rfid_identifying, 3=assist, 4=calibration
    ams_status_main: int = 0
    # Sub status: specific step within filament change (when main=1)
    # Known values: 4=retraction, 6=load verification, 7=purge
    ams_status_sub: int = 0
    # mc_print_sub_stage - filament change step indicator used by OrcaSlicer/BambuStudio
    mc_print_sub_stage: int = 0
    # Timestamp of last AMS data update (for RFID refresh detection)
    last_ams_update: float = 0.0
    # Number of printable objects in current print (for skip objects feature)
    printable_objects_count: int = 0
    # Fan speeds (0-100 percentage, None if not available for this model)
    cooling_fan_speed: int | None = None  # Part cooling fan
    big_fan1_speed: int | None = None  # Auxiliary fan
    big_fan2_speed: int | None = None  # Chamber/exhaust fan
    heatbreak_fan_speed: int | None = None  # Hotend heatbreak fan
    left_aux_fan_speed: int | None = None  # Part 10, second aux (right on X2D)
    exhaust_fan_present: bool | None = None
    # Firmware version (from info.module[name="ota"].sw_ver)
    firmware_version: str | None = None
    # Developer LAN mode: True = enabled, False = disabled (MQTT encryption), None = unknown
    developer_mode: bool | None = None
    control_connection: PrinterControlConnection | None = None
    # AMS Filament Backup ("auto-switch" to a second spool when one runs out).
    # True = ON, False = OFF, None = unknown / unsupported (A1 family — protocol field
    # not yet identified). UI treats None as "status unavailable", not as a hard disable.
    ams_filament_backup: bool | None = None
    # Queue: printer is awaiting the user to acknowledge the build plate is cleared
    # after a finished/failed print. Persisted across restarts (#961).
    awaiting_plate_clear: bool = False
    # AMS drying support
    supports_drying: bool = False
    # AMS "Print While Drying" — drying mid-print. Verified per Bambu wiki release notes;
    # see _DRY_WHILE_PRINTING_MIN_FIRMWARE in printer_manager.py for the matrix.
    supports_drying_while_printing: bool = False
    drying_screen_only: bool = False
    # Active chamber heater (responds to M141). True only for H2C/H2D/H2DPro/H2S/X2D.
    supports_chamber_heater: bool = False
    # Linked archive for the active print (resolved via subtask_id). Frontend uses
    # this to fetch plate metadata and show the plate name when the source 3MF is
    # multi-plate (#881 follow-up).
    current_archive_id: int | None = None
    current_run_id: int | None = None
    # 1-indexed plate number parsed from gcode_file (e.g. /Metadata/plate_2.gcode).
    # Set for every active print regardless of plate count; the frontend decides
    # whether to render it based on current_archive_id's is_multi_plate flag.
    current_plate_id: int | None = None


class DiagnosticCheck(BaseModel):
    """One connection-diagnostic check result.

    ``id`` is a stable key (port_mqtt, port_ftps, port_rtsps, network_mode,
    subnet, mqtt_auth, developer_mode); the frontend renders the localized
    title and fix text from id + status. ``params`` carries interpolation
    values (e.g. network mode, IP addresses) for that text.
    """

    id: str
    status: str  # "pass" | "fail" | "warn" | "skip"
    params: dict = Field(default_factory=dict)


class PrinterDiagnosticResult(BaseModel):
    """Result of a printer connection diagnostic run."""

    printer_id: int | None = None
    ip_address: str
    overall: str  # "ok" | "warnings" | "problems"
    checks: list[DiagnosticCheck]


class DiagnosticRequest(BaseModel):
    """Pre-save (Add Printer) connection diagnostic request.

    serial_number + access_code are optional: when both are present the
    diagnostic also probes MQTT credentials, otherwise only the
    network-level checks run.
    """

    ip_address: str
    serial_number: str | None = None
    access_code: str | None = None
