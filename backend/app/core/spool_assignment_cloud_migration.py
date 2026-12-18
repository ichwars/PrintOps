"""Nullable cloud actor references for already installed spool inventories."""


async def add_spool_assignment_cloud_references(conn, safe_execute):
    for definition in (
        "cloud_preset_id VARCHAR(200)",
        "cloud_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL",
        "cloud_api_key_id INTEGER REFERENCES api_keys(id) ON DELETE SET NULL",
    ):
        await safe_execute(conn, f"ALTER TABLE spool_assignment ADD COLUMN {definition}")
