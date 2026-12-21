from installers.windows import build


def test_main_release_uses_verified_tag_for_installer_version(monkeypatch):
    monkeypatch.setenv("GITHUB_REF", "refs/heads/main")
    monkeypatch.setenv("PRINTOPS_RELEASE_TAG", "v1.2.8.1b1-daily.20261221")
    assert build._resolve_installer_version() == "1.2.8.1b1-daily.20261221"


def test_preview_preserves_tag_and_local_version_fallbacks(monkeypatch):
    monkeypatch.delenv("PRINTOPS_RELEASE_TAG", raising=False)
    monkeypatch.setattr(build, "_read_app_version", lambda: "1.2.8.0")
    monkeypatch.setenv("GITHUB_REF", "refs/tags/v1.2.8.1")
    assert build._resolve_installer_version() == "1.2.8.1"
    monkeypatch.setenv("GITHUB_REF", "refs/heads/main")
    assert build._resolve_installer_version() == "1.2.8.0"
