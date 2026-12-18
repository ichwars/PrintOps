"""Generic and Slack-compatible webhook transport for notifications."""

import base64
from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Any

import httpx

from backend.app.services.notification_plain_text import send_parts, slack_app_payloads


async def send_webhook(
    get_client: Callable[[], Awaitable[httpx.AsyncClient]],
    validate_url: Callable[..., str | None],
    http_failure: Callable[..., str],
    config: dict,
    title: str,
    message: str,
    image_data: bytes | None,
    event_type: str | None,
    variables: dict | None,
    image_url: str | None,
) -> tuple[bool, str]:
    """Send notification via generic webhook (POST JSON).

    Supports two payload formats:
    - generic: Custom field names with timestamp/source metadata + structured event data
    - slack: Slack/Mattermost compatible format (just {"text": "..."})
    """
    webhook_url = config.get("webhook_url", "").strip()
    auth_header = config.get("auth_header", "").strip()
    payload_format = config.get("payload_format", "generic").strip()

    if not webhook_url:
        return False, "Webhook URL is required"

    url_error = validate_url(webhook_url, label="Webhook URL")
    if url_error:
        return False, url_error

    data: dict[str, Any]
    if payload_format == "slack":
        # Slack/Mattermost format - just text field
        data = {"text": f"*{title}*\n{message}"}
    else:
        # Generic format with custom field names
        custom_field_title = config.get("field_title", "title").strip() or "title"
        custom_field_message = config.get("field_message", "message").strip() or "message"
        data = {
            custom_field_title: title,
            custom_field_message: message,
            "timestamp": datetime.now().isoformat(),
            "source": "PrintOps",
        }

    # For generic format, include structured event data for automation tools
    if payload_format != "slack":
        if event_type:
            data["event"] = event_type
        if variables:
            for key, value in variables.items():
                if key not in data:  # Don't overwrite title/message/timestamp/source
                    data[key] = value

    if image_url and payload_format == "slack":
        data["blocks"] = [
            {"type": "section", "text": {"type": "plain_text", "text": f"{title}\n{message}"}},
            {"type": "image", "image_url": image_url, "alt_text": "Printer camera snapshot"},
        ]
    elif image_url:
        data["image_url"] = image_url

    # Attach base64-encoded image when available (generic format only)
    if image_data and payload_format != "slack":
        data["image"] = base64.b64encode(image_data).decode("ascii")

    headers = {"Content-Type": "application/json"}
    if auth_header:
        # Support "Bearer token" or just "token" format
        if " " in auth_header:
            headers["Authorization"] = auth_header
        else:
            headers["Authorization"] = f"Bearer {auth_header}"

    client = await get_client()

    async def send(payload: dict[str, Any]) -> tuple[bool, str]:
        try:
            response = await client.post(webhook_url, json=payload, headers=headers)
            if response.status_code in (200, 201, 202, 204):
                return True, "Webhook delivered successfully"
            if "submitted_by_email" in payload:
                return False, f"HTTP {response.status_code} from the configured webhook endpoint"
            return False, http_failure(response, label="webhook endpoint")
        except Exception as e:
            if "submitted_by_email" in payload:
                return False, "Webhook delivery failed"
            return False, f"Webhook error: {str(e)}"

    if payload_format == "slack" and event_type == "app_message":
        return await send_parts(send, slack_app_payloads(title, message, image_url))
    return await send(data)
