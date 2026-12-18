"""Add optional VP network configuration without changing existing rows."""


async def migrate_vp_network_config(conn, safe_execute, *, sqlite: bool) -> None:
    """Support SQLite and PostgreSQL through the idempotent DDL executor."""
    # Tailscale remains opt-in; PostgreSQL requires a boolean literal.
    default = "1" if sqlite else "true"
    await safe_execute(conn, f"ALTER TABLE virtual_printers ADD COLUMN tailscale_disabled BOOLEAN DEFAULT {default}")
    await safe_execute(conn, "ALTER TABLE virtual_printers ADD COLUMN advertised_ip VARCHAR(15)")


async def migrate_personal_vp_codes(conn, safe_execute) -> None:
    """Add personal codes and ownership to existing accounts and reviews."""
    await safe_execute(conn, "ALTER TABLE users ADD COLUMN personal_vp_code_digest VARCHAR(64)")
    await safe_execute(
        conn, "ALTER TABLE pending_uploads ADD COLUMN created_by_id INTEGER REFERENCES users(id) ON DELETE SET NULL"
    )
    await safe_execute(
        conn, "CREATE UNIQUE INDEX IF NOT EXISTS ix_users_personal_vp_code_digest ON users (personal_vp_code_digest)"
    )
