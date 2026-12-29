"""Tests for Bambu Cloud service - TOTP and email verification flows."""

import base64
import json
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

from backend.app.services.bambu_cloud import (
    BambuCloudAuthError,
    BambuCloudError,
    BambuCloudService,
    extract_cloud_user_id,
)


def _fake_jwt(payload: dict) -> str:
    encoded = base64.urlsafe_b64encode(json.dumps(payload).encode("utf-8")).decode("ascii").rstrip("=")
    return f"header.{encoded}.signature"


class TestBambuCloudMqttControl:
    def test_extract_cloud_user_id_from_flat_and_nested_payloads(self):
        assert extract_cloud_user_id({"user_id": "12345"}) == "12345"
        assert extract_cloud_user_id({"data": {"uid": 98765}}) == "98765"
        assert extract_cloud_user_id({"data": {}}) is None

    @pytest.mark.asyncio
    async def test_publish_mqtt_command_uses_user_id_from_token(self):
        cloud = BambuCloudService()
        cloud.set_token(_fake_jwt({"uid": "42"}))

        with patch.object(cloud, "_publish_mqtt_command_sync", return_value=True) as publish:
            result = await cloud.publish_mqtt_command("00M09A111111111", {"print": {"command": "pause"}})

        assert result is True
        publish.assert_called_once()
        assert publish.call_args.args[0] == "42"
        assert publish.call_args.args[1] == "00M09A111111111"
        assert publish.call_args.args[2] == {"print": {"command": "pause"}}

    @pytest.mark.asyncio
    async def test_publish_mqtt_command_falls_back_to_profile_user_id(self):
        cloud = BambuCloudService()
        cloud.set_token("opaque-token")

        with (
            patch.object(cloud, "get_user_profile", new_callable=AsyncMock) as profile,
            patch.object(cloud, "_publish_mqtt_command_sync", return_value=True) as publish,
        ):
            profile.return_value = {"data": {"userId": "abc"}}
            result = await cloud.publish_mqtt_command("00M09A111111111", {"print": {"command": "stop"}})

        assert result is True
        publish.assert_called_once()
        assert publish.call_args.args[0] == "abc"


class TestBambuCloudLogin:
    """Test login flow detection (email vs TOTP)."""

    @pytest.fixture
    def cloud_service(self):
        """Create a BambuCloudService instance."""
        return BambuCloudService()

    @pytest.mark.asyncio
    async def test_login_detects_email_verification(self, cloud_service):
        """When loginType is verifyCode, should return email verification type."""
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {
            "loginType": "verifyCode",
        }

        with (
            patch.object(cloud_service, "_fetch_csrf_token", new_callable=AsyncMock, return_value="test-csrf"),
            patch.object(cloud_service._client, "post", new_callable=AsyncMock) as mock_post,
        ):
            mock_post.return_value = mock_response

            result = await cloud_service.login_request("test@example.com", "password")

            assert result["success"] is False
            assert result["needs_verification"] is True
            assert result["verification_type"] == "email"
            assert result["tfa_key"] is None
            assert "email" in result["message"].lower()

    @pytest.mark.asyncio
    async def test_login_detects_totp(self, cloud_service):
        """When loginType is tfa, should return TOTP verification type with tfaKey."""
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {
            "loginType": "tfa",
            "tfaKey": "test-tfa-key-123",
        }

        with (
            patch.object(cloud_service, "_fetch_csrf_token", new_callable=AsyncMock, return_value="test-csrf"),
            patch.object(cloud_service._client, "post", new_callable=AsyncMock) as mock_post,
        ):
            mock_post.return_value = mock_response

            result = await cloud_service.login_request("test@example.com", "password")

            assert result["success"] is False
            assert result["needs_verification"] is True
            assert result["verification_type"] == "totp"
            assert result["tfa_key"] == "test-tfa-key-123"
            assert "authenticator" in result["message"].lower()

    @pytest.mark.asyncio
    async def test_login_direct_success(self, cloud_service):
        """When accessToken is returned directly, should succeed without verification."""
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {
            "accessToken": "test-access-token",
            "refreshToken": "test-refresh-token",
        }

        with (
            patch.object(cloud_service, "_fetch_csrf_token", new_callable=AsyncMock, return_value="test-csrf"),
            patch.object(cloud_service._client, "post", new_callable=AsyncMock) as mock_post,
        ):
            mock_post.return_value = mock_response

            result = await cloud_service.login_request("test@example.com", "password")

            assert result["success"] is True
            assert result["needs_verification"] is False
            assert cloud_service.access_token == "test-access-token"

    @pytest.mark.asyncio
    async def test_login_failure(self, cloud_service):
        """When login fails, should return error message."""
        mock_response = MagicMock()
        mock_response.status_code = 401
        mock_response.json.return_value = {
            "message": "Invalid credentials",
        }

        with (
            patch.object(cloud_service, "_fetch_csrf_token", new_callable=AsyncMock, return_value="test-csrf"),
            patch.object(cloud_service._client, "post", new_callable=AsyncMock) as mock_post,
        ):
            mock_post.return_value = mock_response

            result = await cloud_service.login_request("test@example.com", "wrong-password")

            assert result["success"] is False
            assert result["needs_verification"] is False
            assert "Invalid credentials" in result["message"]


class TestBambuCloudEmailVerification:
    """Test email verification flow."""

    @pytest.fixture
    def cloud_service(self):
        """Create a BambuCloudService instance."""
        return BambuCloudService()

    @pytest.mark.asyncio
    async def test_verify_code_success(self, cloud_service):
        """When email code is correct, should return success with token."""
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {
            "accessToken": "test-access-token",
            "refreshToken": "test-refresh-token",
        }

        with (
            patch.object(cloud_service, "_fetch_csrf_token", new_callable=AsyncMock, return_value="test-csrf"),
            patch.object(cloud_service._client, "post", new_callable=AsyncMock) as mock_post,
        ):
            mock_post.return_value = mock_response

            result = await cloud_service.verify_code("test@example.com", "123456")

            assert result["success"] is True
            assert cloud_service.access_token == "test-access-token"

    @pytest.mark.asyncio
    async def test_verify_code_failure(self, cloud_service):
        """When email code is incorrect, should return failure."""
        mock_response = MagicMock()
        mock_response.status_code = 400
        mock_response.json.return_value = {
            "message": "Invalid verification code",
        }

        with patch.object(cloud_service._client, "post", new_callable=AsyncMock) as mock_post:
            mock_post.return_value = mock_response

            result = await cloud_service.verify_code("test@example.com", "000000")

            assert result["success"] is False
            assert "Invalid" in result["message"] or "Verification failed" in result["message"]


class TestBambuCloudTOTPVerification:
    """Test TOTP verification flow."""

    @pytest.fixture
    def cloud_service(self):
        """Create a BambuCloudService instance."""
        return BambuCloudService()

    @pytest.mark.asyncio
    async def test_verify_totp_success(self, cloud_service):
        """When TOTP code is correct, should return success with token."""
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.text = '{"token": "test-access-token"}'
        mock_response.json.return_value = {
            "token": "test-access-token",
        }
        mock_response.cookies = {}

        with (
            patch.object(cloud_service, "_fetch_csrf_token", new_callable=AsyncMock, return_value="test-csrf"),
            patch.object(cloud_service._client, "post", new_callable=AsyncMock) as mock_post,
        ):
            mock_post.return_value = mock_response

            result = await cloud_service.verify_totp("test-tfa-key", "123456")

            assert result["success"] is True
            assert cloud_service.access_token == "test-access-token"

    @pytest.mark.asyncio
    async def test_verify_totp_uses_correct_endpoint(self, cloud_service):
        """TOTP verification should use bambulab.com, not api.bambulab.com."""
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.text = '{"token": "test-token"}'
        mock_response.json.return_value = {"token": "test-token"}
        mock_response.cookies = {}

        with (
            patch.object(cloud_service, "_fetch_csrf_token", new_callable=AsyncMock, return_value="test-csrf"),
            patch.object(cloud_service._client, "post", new_callable=AsyncMock) as mock_post,
        ):
            mock_post.return_value = mock_response

            await cloud_service.verify_totp("test-tfa-key", "123456")

            # Check the URL used
            call_args = mock_post.call_args
            url = call_args[0][0]
            assert "bambulab.com/api/sign-in/tfa" in url
            assert "api.bambulab.com" not in url

    @pytest.mark.asyncio
    async def test_verify_totp_empty_response(self, cloud_service):
        """When TOTP returns empty response, should handle gracefully."""
        mock_response = MagicMock()
        mock_response.status_code = 400
        mock_response.text = ""

        with (
            patch.object(cloud_service, "_fetch_csrf_token", new_callable=AsyncMock, return_value="test-csrf"),
            patch.object(cloud_service._client, "post", new_callable=AsyncMock) as mock_post,
        ):
            mock_post.return_value = mock_response

            result = await cloud_service.verify_totp("test-tfa-key", "123456")

            assert result["success"] is False
            assert "empty response" in result["message"].lower()

    @pytest.mark.asyncio
    async def test_verify_totp_cloudflare_blocked(self, cloud_service):
        """When Cloudflare returns a 'Just a moment...' interstitial instead of
        JSON, surface the actionable CF-specific message (issue #1575) rather
        than the opaque "Invalid response from Bambu Cloud" parse error."""
        mock_response = MagicMock()
        mock_response.status_code = 403
        mock_response.text = "<!DOCTYPE html><html><head><title>Just a moment...</title>"
        mock_response.headers = {}
        # json() raises an error when response is HTML
        mock_response.json.side_effect = ValueError("No JSON")

        with (
            patch.object(cloud_service, "_fetch_csrf_token", new_callable=AsyncMock, return_value="test-csrf"),
            patch.object(cloud_service._client, "post", new_callable=AsyncMock) as mock_post,
        ):
            mock_post.return_value = mock_response

            result = await cloud_service.verify_totp("test-tfa-key", "123456")

            assert result["success"] is False
            assert "Cloudflare" in result["message"]
            assert "bambulab.com" in result["message"]

    @pytest.mark.asyncio
    async def test_verify_totp_uses_honest_printops_user_agent(self, cloud_service):
        """TOTP verification identifies as PrintOps, not as a browser.

        The TOTP endpoint previously sent a Chrome User-Agent + Origin/Referer
        headers under the assumption Cloudflare would block non-browser
        identification. Verified 2026-05-12 that ``https://bambulab.com/api/sign-in/tfa``
        accepts ``PrintOps/X.Y.Z`` cleanly — the expected application-level
        response comes back, no Cloudflare interstitial. Browser impersonation
        was removed to stay clearly on the right side of Bambu Lab's
        "no falsified client identity" line from the 2026-05-12 cloud-access
        blog post.
        """
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.text = '{"token": "test-token"}'
        mock_response.json.return_value = {"token": "test-token"}
        mock_response.cookies = {}

        with (
            patch.object(cloud_service, "_fetch_csrf_token", new_callable=AsyncMock, return_value="test-csrf"),
            patch.object(cloud_service._client, "post", new_callable=AsyncMock) as mock_post,
        ):
            mock_post.return_value = mock_response

            await cloud_service.verify_totp("test-tfa-key", "123456")

            call_args = mock_post.call_args
            headers = call_args[1]["headers"]
            assert headers["User-Agent"].startswith("PrintOps/")
            # Browser-impersonation strings must not creep back in
            assert "Mozilla" not in headers["User-Agent"]
            assert "Chrome" not in headers["User-Agent"]
            # Origin / Referer headers were spoofing bambulab.com origin — gone
            assert "Origin" not in headers
            assert "Referer" not in headers


class TestBambuCloudRegion:
    """Region routing — China-region instances must hit api.bambulab.cn."""

    def test_global_region_uses_com_base(self):
        """Default / 'global' region should use api.bambulab.com."""
        cloud = BambuCloudService()  # default region
        assert cloud.base_url == "https://api.bambulab.com"

        cloud_explicit = BambuCloudService(region="global")
        assert cloud_explicit.base_url == "https://api.bambulab.com"

    def test_china_region_uses_cn_base(self):
        """'china' region should use api.bambulab.cn."""
        cloud = BambuCloudService(region="china")
        assert cloud.base_url == "https://api.bambulab.cn"

    @pytest.mark.asyncio
    async def test_china_region_login_hits_cn_endpoint(self):
        """A login_request from a China-region instance must POST to api.bambulab.cn."""
        cloud = BambuCloudService(region="china")

        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {"loginType": "verifyCode"}

        with (
            patch.object(cloud, "_fetch_csrf_token", new_callable=AsyncMock, return_value="test-csrf"),
            patch.object(cloud._client, "post", new_callable=AsyncMock) as mock_post,
        ):
            mock_post.return_value = mock_response

            await cloud.login_request("test@example.com", "password")

            url = mock_post.call_args[0][0]
            assert "api.bambulab.cn" in url
            assert "api.bambulab.com" not in url

    @pytest.mark.asyncio
    async def test_china_region_totp_hits_cn_tfa_endpoint(self):
        """TOTP verification from a China-region instance uses the CN TFA endpoint."""
        cloud = BambuCloudService(region="china")

        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.text = '{"token": "t"}'
        mock_response.json.return_value = {"token": "t"}
        mock_response.cookies = {}

        with (
            patch.object(cloud, "_fetch_csrf_token", new_callable=AsyncMock, return_value="test-csrf"),
            patch.object(cloud._client, "post", new_callable=AsyncMock) as mock_post,
        ):
            mock_post.return_value = mock_response

            await cloud.verify_totp("tfa-key", "123456")

            url = mock_post.call_args[0][0]
            assert "bambulab.cn/api/sign-in/tfa" in url
            assert "bambulab.com" not in url


# ===========================================================================
# Issue #1575: Cloudflare interstitial → actionable error message
# ===========================================================================


class TestCloudflareChallengeDetection:
    """The _detect_cloudflare_challenge helper inspects a response and returns
    the user-actionable message when CF returned a challenge / mitigation page
    instead of JSON. None otherwise."""

    # The actual interstitial fragment captured from issue #1575's log — keeping
    # this verbatim so future regressions in detection are checked against the
    # exact body shape the user hit, not a stylised copy.
    _REPORTER_INTERSTITIAL = (
        '<!DOCTYPE html><html lang="en-US"><head><title>Just a moment...'
        '</title><meta http-equiv="Content-Type" content="text/html; charset=UTF-8">'
        '<meta http-equiv="X-UA-Compatible" content="IE=Edge">'
        '<meta name="robots" content="noindex,nofollow">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
    )

    def test_just_a_moment_title_in_body(self):
        from backend.app.services.bambu_cloud import _detect_cloudflare_challenge

        response = MagicMock()
        response.text = self._REPORTER_INTERSTITIAL
        response.status_code = 200
        response.headers = {}
        assert _detect_cloudflare_challenge(response) is not None

    def test_challenges_cloudflare_com_in_body(self):
        from backend.app.services.bambu_cloud import _detect_cloudflare_challenge

        response = MagicMock()
        response.text = (
            '<html><body><script src="https://challenges.cloudflare.com/turnstile/v0/api.js"></script></body></html>'
        )
        response.status_code = 200
        response.headers = {}
        assert _detect_cloudflare_challenge(response) is not None

    def test_cf_mitigated_403(self):
        from backend.app.services.bambu_cloud import _detect_cloudflare_challenge

        response = MagicMock()
        response.text = ""
        response.status_code = 403
        response.headers = {"cf-mitigated": "challenge"}
        assert _detect_cloudflare_challenge(response) is not None

    def test_cf_ray_503(self):
        from backend.app.services.bambu_cloud import _detect_cloudflare_challenge

        response = MagicMock()
        response.text = "<html>Under attack</html>"
        response.status_code = 503
        response.headers = {"cf-ray": "abc-DEF"}
        assert _detect_cloudflare_challenge(response) is not None

    def test_real_json_400_is_not_a_challenge(self):
        """Application-level 400 with the real "Login failed" JSON the API
        normally returns must NOT be misclassified as a CF challenge — that
        would suppress the actionable upstream error."""
        from backend.app.services.bambu_cloud import _detect_cloudflare_challenge

        response = MagicMock()
        response.text = '{"code":5,"error":"Login failed"}'
        response.status_code = 400
        response.headers = {"cf-ray": "abc-DEF", "server": "cloudflare"}
        assert _detect_cloudflare_challenge(response) is None

    def test_message_mentions_bambu_lab_and_cloudflare(self):
        """The message must clearly attribute the block to Bambu Lab's
        Cloudflare protection — not to PrintOps — so users know what to do."""
        from backend.app.services.bambu_cloud import _detect_cloudflare_challenge

        response = MagicMock()
        response.text = "<title>Just a moment...</title>"
        response.status_code = 200
        response.headers = {}
        msg = _detect_cloudflare_challenge(response)
        assert msg is not None
        assert "Cloudflare" in msg
        assert "bambulab.com" in msg

    @pytest.mark.asyncio
    async def test_verify_code_surfaces_cf_message_on_interstitial(self):
        """verify_code (email-code path) must surface the CF message when the
        endpoint returns an HTML interstitial — same shape as verify_totp."""
        cloud = BambuCloudService()

        mock_response = MagicMock()
        mock_response.status_code = 403
        mock_response.text = self._REPORTER_INTERSTITIAL
        mock_response.headers = {}
        mock_response.json.side_effect = ValueError("No JSON")

        with patch.object(cloud._client, "post", new_callable=AsyncMock) as mock_post:
            mock_post.return_value = mock_response

            result = await cloud.verify_code("test@example.com", "123456")

            assert result["success"] is False
            assert "Cloudflare" in result["message"]

    @pytest.mark.asyncio
    async def test_login_request_surfaces_cf_message_on_interstitial(self):
        """login_request must surface the CF message when the endpoint returns
        an HTML interstitial. Previously the parse error bubbled to
        BambuCloudAuthError with an opaque "Expecting value..." detail."""
        cloud = BambuCloudService()

        mock_response = MagicMock()
        mock_response.status_code = 403
        mock_response.text = self._REPORTER_INTERSTITIAL
        mock_response.headers = {}
        mock_response.json.side_effect = ValueError("No JSON")

        with patch.object(cloud._client, "post", new_callable=AsyncMock) as mock_post:
            mock_post.return_value = mock_response

            result = await cloud.login_request("test@example.com", "password")

            assert result["success"] is False
            assert result["needs_verification"] is False
            assert "Cloudflare" in result["message"]


# ===========================================================================
# Issue #1815: PFUS cloud user preset lookup silently 400s in resolver
# ===========================================================================


class TestSlicerSettingVersionParam:
    """`/v1/iot-service/api/slicer/setting` endpoints require ?version=XX.YY.ZZ.WW.

    The plural GET (`get_slicer_settings`) has always sent it. The singular
    GET (`get_setting_detail`) and DELETE (`delete_setting`) hit the same
    subtree and were silently omitting it since #1013's compliance rework
    (2026-05-12), which surfaced as #1815: every PFUS-prefix cloud user preset
    lookup in the slicer_filament_resolver 400'd, so BambuStudio saw the
    generic-material fallback instead of the user's actual custom profile
    (rescued in most cases by slot-tray_info_idx reuse or K-profile realign,
    Bgabor997's spool 54 had neither).
    """

    def _auth(self) -> BambuCloudService:
        cloud = BambuCloudService()
        cloud.access_token = "test-token"
        return cloud

    @pytest.mark.asyncio
    async def test_get_setting_detail_sends_version_param(self):
        """`get_setting_detail` must include the version query param — without
        it Bambu Cloud returns HTTP 400 'field version is not set'."""
        cloud = self._auth()

        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {"filament_id": "P4d64437", "name": "Overture Matte PLA"}

        with patch.object(cloud._client, "get", new_callable=AsyncMock) as mock_get:
            mock_get.return_value = mock_response

            result = await cloud.get_setting_detail("PFUS992454068158eb")

            assert result["filament_id"] == "P4d64437"
            url = mock_get.call_args[0][0]
            assert url.endswith("/v1/iot-service/api/slicer/setting/PFUS992454068158eb")
            params = mock_get.call_args.kwargs.get("params") or {}
            assert params.get("version"), "get_setting_detail must send ?version=… to avoid 400"

    @pytest.mark.asyncio
    async def test_get_setting_detail_error_includes_response_body(self):
        """The 400 body identifies the exact contract violation. Callers include
        it in log warnings so a next contract change is self-diagnostic instead
        of surfacing an opaque status code (which cost 50 days on #1815)."""
        cloud = self._auth()

        from backend.app.services.bambu_cloud import BambuCloudError

        mock_response = MagicMock()
        mock_response.status_code = 400
        mock_response.text = "field 'version' is not set"

        with patch.object(cloud._client, "get", new_callable=AsyncMock) as mock_get:
            mock_get.return_value = mock_response

            with pytest.raises(BambuCloudError) as exc:
                await cloud.get_setting_detail("PFUS992454068158eb")

            assert "400" in str(exc.value)
            assert "field 'version'" in str(exc.value)

    @pytest.mark.asyncio
    async def test_delete_setting_sends_version_param(self):
        """`delete_setting` hits the same subtree; same requirement applies."""
        cloud = self._auth()

        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.content = b"{}"
        mock_response.json.return_value = {}

        with patch.object(cloud._client, "delete", new_callable=AsyncMock) as mock_delete:
            mock_delete.return_value = mock_response

            result = await cloud.delete_setting("PFUS992454068158eb")

            assert result["success"] is True
            url = mock_delete.call_args[0][0]
            assert url.endswith("/v1/iot-service/api/slicer/setting/PFUS992454068158eb")
            params = mock_delete.call_args.kwargs.get("params") or {}
            assert params.get("version"), "delete_setting must send ?version=… to avoid 400"


@pytest.mark.asyncio
async def test_slicer_settings_normalizes_empty_cloud_categories_and_lists():
    source = {
        "filament": None,
        "printer": {"private": None, "public": [{"setting_id": "printer-1"}], "revision": 3},
        "print": {"private": [{"setting_id": "process-1"}], "public": None},
        "next_page": "cursor",
    }
    cloud = BambuCloudService()
    cloud.set_token("test-token")
    try:
        with patch.object(cloud._client, "get", new_callable=AsyncMock) as mock_get:
            mock_get.return_value = MagicMock(status_code=200, **{"json.return_value": source})
            result = await cloud.get_slicer_settings("1.2.3.4")
            assert mock_get.call_args.kwargs["params"] == {"version": "1.2.3.4"}
    finally:
        await cloud.close()

    assert result == {
        "filament": {"private": [], "public": []},
        "printer": {"private": [], "public": [{"setting_id": "printer-1"}], "revision": 3},
        "print": {"private": [{"setting_id": "process-1"}], "public": []},
        "next_page": "cursor",
    }
    assert source["filament"] is None
    assert source["printer"]["private"] is None
    assert source["print"]["public"] is None


@pytest.mark.asyncio
async def test_slicer_settings_accepts_missing_keys_and_preserves_valid_entries():
    entries = [{"name": "First", "setting_id": "P1", "metadata": {"updated": 42}}, {"id": "P2"}]
    source = {"filament": {"private": entries, "public": []}, "printer": {}}
    response = httpx.Response(200, json=source)
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _: response)) as client:
        cloud = BambuCloudService(client=client)
        cloud.set_token("test-token")
        settings = await cloud.get_slicer_settings()

    assert settings == {
        "filament": {"private": entries, "public": []},
        "printer": {"private": [], "public": []},
        "print": {"private": [], "public": []},
    }


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("response", "error"),
    [
        (httpx.Response(200, content=b"not JSON"), "Invalid response from Bambu Cloud"),
        (httpx.Response(200, json=[]), "Invalid response from Bambu Cloud"),
        (httpx.Response(200, json={"filament": []}), "category: filament"),
        (httpx.Response(200, json={"printer": {"private": {}}}), "list: printer.private"),
        (httpx.Response(200, json={"print": {"public": [None]}}), "list: print.public"),
        (httpx.Response(401, json={}), "Failed to get settings: 401"),
        (httpx.Response(503, json={}), "Failed to get settings: 503"),
    ],
)
async def test_slicer_settings_rejects_unexpected_responses(response, error):
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _: response)) as client:
        cloud = BambuCloudService(client=client)
        cloud.set_token("test-token")
        with pytest.raises(BambuCloudError, match=error):
            await cloud.get_slicer_settings()


@pytest.mark.asyncio
async def test_slicer_settings_preserves_authentication_and_transport_errors():
    def offline(request):
        raise httpx.ConnectError("offline", request=request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(offline)) as client:
        cloud = BambuCloudService(client=client)
        with pytest.raises(BambuCloudAuthError, match="Not authenticated"):
            await cloud.get_slicer_settings()
        cloud.set_token("test-token")
        with pytest.raises(BambuCloudError, match="Bambu Cloud is unreachable"):
            await cloud.get_slicer_settings()


class TestPresetValuesAsStudioStrings:
    """Bambu Cloud only takes preset values as strings (#4001).

    Measured against the live API: a create with a list, number, bool or
    null value answers 422 "Invalid input parameters", and the same values
    serialized the way Studio does (``225,225``) are accepted and stored.
    """

    def test_values_serialize_like_studio(self):
        from backend.app.services.bambu_cloud import studio_setting_strings

        assert studio_setting_strings(
            {
                "nozzle_temperature": ["220", "220"],
                "filament_flow_ratio": [0.98, 0.95],
                "filament_extruder_variant": ["Direct Drive Standard", "Direct Drive High Flow"],
                "filament_type": ["PLA"],
                "enable_pressure_advance": True,
                "slow_down_layer_time": 8,
                "filament_start_gcode": ["; start\nG1"],
                "bed_shape": ["0x0", "256x0"],
                "infill_density": ["15%"],
                "filament_retraction_length": [None, "1"],
                "filament_notes": None,
                "filament_settings_id": '"My PLA"',
                "inherits": "Generic PLA Silk @BBL X2D 0.4 nozzle",
            }
        ) == {
            "nozzle_temperature": "220,220",
            "filament_flow_ratio": "0.98,0.95",
            "filament_extruder_variant": '"Direct Drive Standard";"Direct Drive High Flow"',
            "filament_type": "PLA",
            "enable_pressure_advance": "1",
            "slow_down_layer_time": "8",
            "filament_start_gcode": '"; start\\nG1"',
            "bed_shape": "0x0,256x0",
            "infill_density": "15%",
            "filament_retraction_length": "nil,1",
            # Strings are already serialized and pass through as they are.
            "filament_settings_id": '"My PLA"',
            "inherits": "Generic PLA Silk @BBL X2D 0.4 nozzle",
        }

    @staticmethod
    def _ok() -> MagicMock:
        response = MagicMock()
        response.status_code = 200
        response.content = b"x"
        response.json.return_value = {"message": "success", "setting_id": "PFUSnew"}
        return response

    @pytest.mark.asyncio
    async def test_create_sends_only_strings(self):
        cloud = BambuCloudService()
        cloud.set_token("test-token")
        with patch.object(cloud._client, "post", new_callable=AsyncMock) as mock_post:
            mock_post.return_value = self._ok()
            await cloud.create_setting(
                "filament", "My PLA", "GFSL96_06", {"nozzle_temperature": [225, 225], "enable_pressure_advance": False}
            )

        sent = mock_post.call_args.kwargs["json"]["setting"]
        assert sent["nozzle_temperature"] == "225,225"
        assert sent["enable_pressure_advance"] == "0"
        assert all(isinstance(value, str) for value in sent.values())

    @pytest.mark.asyncio
    async def test_update_sends_only_strings(self):
        cloud = BambuCloudService()
        cloud.set_token("test-token")
        current = {
            "type": "filament",
            "name": "My PLA",
            "version": "2.9.0.89",
            "base_id": "GFSL96_06",
            "setting": {},
        }
        with (
            patch.object(cloud, "get_setting_detail", new_callable=AsyncMock, return_value=current),
            patch.object(cloud, "delete_setting", new_callable=AsyncMock),
            patch.object(cloud._client, "post", new_callable=AsyncMock) as mock_post,
        ):
            mock_post.return_value = self._ok()
            await cloud.update_setting("PFUSold", setting={"filament_flow_ratio": [0.97, 0.97]})

        sent = mock_post.call_args.kwargs["json"]["setting"]
        assert sent["filament_flow_ratio"] == "0.97,0.97"
        assert all(isinstance(value, str) for value in sent.values())


class TestPresetFailureReason:
    """A refused preset request says why (#4001).

    Bambu Cloud does not always put its reason under ``message`` or
    ``error``. A New Preset that failed with 422 showed a bare "HTTP 422",
    and nothing was logged, so the cause could not be found.
    """

    def _auth(self) -> BambuCloudService:
        cloud = BambuCloudService()
        cloud.set_token("test-token")
        return cloud

    @staticmethod
    def _refusal(status: int, body: dict) -> MagicMock:
        response = MagicMock()
        response.status_code = status
        response.content = b"x"
        response.json.return_value = body
        return response

    @pytest.mark.asyncio
    async def test_create_reports_and_logs_the_cloud_body(self, caplog):
        from backend.app.services.bambu_cloud import BambuCloudError

        cloud = self._auth()
        body = {"code": 3, "detail": "base preset version mismatch"}
        with patch.object(cloud._client, "post", new_callable=AsyncMock) as mock_post:
            mock_post.return_value = self._refusal(422, body)
            with (
                caplog.at_level("WARNING", logger="backend.app.services.bambu_cloud"),
                pytest.raises(BambuCloudError) as exc,
            ):
                await cloud.create_setting("filament", "My PLA", "GFSL96_06", {"inherits": "x"})

        assert "422" in str(exc.value)
        assert "base preset version mismatch" in str(exc.value)
        assert "base preset version mismatch" in caplog.text
        assert "test-token" not in caplog.text

    @pytest.mark.asyncio
    async def test_create_keeps_the_cloud_message(self):
        from backend.app.services.bambu_cloud import BambuCloudError

        cloud = self._auth()
        with patch.object(cloud._client, "post", new_callable=AsyncMock) as mock_post:
            mock_post.return_value = self._refusal(400, {"message": "Name already exists"})
            with pytest.raises(BambuCloudError) as exc:
                await cloud.create_setting("filament", "My PLA", "GFSL96_06", {})

        assert str(exc.value) == "Failed to create setting: Name already exists"

    @pytest.mark.asyncio
    async def test_delete_reports_the_cloud_body(self):
        from backend.app.services.bambu_cloud import BambuCloudError

        cloud = self._auth()
        body = {"detail": "preset is locked"}
        with patch.object(cloud._client, "delete", new_callable=AsyncMock) as mock_delete:
            mock_delete.return_value = self._refusal(422, body)
            with pytest.raises(BambuCloudError) as exc:
                await cloud.delete_setting("PFUS1")
        assert "preset is locked" in str(exc.value)

    def test_semicolons_and_newlines_round_trip(self):
        """A `;` or a newline inside an element must not split it (#702)."""
        from backend.app.services.bambu_cloud import studio_setting_strings
        from backend.app.utils.slicer_strings import unescape_strings_cstyle

        sent = studio_setting_strings(
            {
                "filament_start_gcode": ["G28;home"],
                "filament_end_gcode": ["; end\nM400"],
            }
        )

        assert sent["filament_start_gcode"] == '"G28;home"'
        assert sent["filament_end_gcode"] == '"; end\\nM400"'
        assert unescape_strings_cstyle(sent["filament_start_gcode"]) == ["G28;home"]
        assert unescape_strings_cstyle(sent["filament_end_gcode"]) == ["; end\nM400"]

    def test_scientific_notation_stays_a_number_list(self):
        """`str(1e-05)` is an exponent; the slicer still reads it as a number (#702)."""
        from backend.app.services.bambu_cloud import studio_setting_strings

        sent = studio_setting_strings({"pressure_advance": [0.00001, 0.02]})

        assert sent["pressure_advance"] == "1e-05,0.02"
