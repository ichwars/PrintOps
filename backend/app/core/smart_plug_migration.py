"""Schema upgrades for MQTT smart plug settings."""


async def migrate_mqtt_smart_plug_fields(conn, execute):
    for definition in (
        "mqtt_topic VARCHAR(200)",
        "mqtt_power_path VARCHAR(100)",
        "mqtt_energy_path VARCHAR(100)",
        "mqtt_state_path VARCHAR(100)",
        "mqtt_multiplier REAL DEFAULT 1.0",
        "mqtt_power_topic VARCHAR(200)",
        "mqtt_power_multiplier REAL DEFAULT 1.0",
        "mqtt_energy_topic VARCHAR(200)",
        "mqtt_energy_multiplier REAL DEFAULT 1.0",
        "mqtt_state_topic VARCHAR(200)",
        "mqtt_state_on_value VARCHAR(50)",
        "mqtt_energy_total_path VARCHAR(100)",
        "mqtt_energy_total_multiplier FLOAT NOT NULL DEFAULT '1.0'",
        "mqtt_meter_config_changed_at TIMESTAMP",
    ):
        await execute(conn, f"ALTER TABLE smart_plugs ADD COLUMN {definition}")
