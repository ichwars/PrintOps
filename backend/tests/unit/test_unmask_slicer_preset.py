"""Tests for restoring masked slicer-preset credentials."""

from copy import deepcopy

import pytest

from backend.app.services.secret_fields import SECRET_PLACEHOLDER, mask_slicer_preset, unmask_slicer_preset


@pytest.mark.parametrize(
    "original",
    [
        {
            "printhost_apikey": "flat-api-creds-670",
            "printhost_password": "flat-password-creds-670",
            "printhost_user": "flat-user-creds-670",
        },
        {"outer": {"printhost_apikey": "nested-api-creds-670"}, "plain": "value"},
        [{"printhost_password": "list-password-creds-670"}, {"plain": "value"}],
        {"print_host": "http://url-user-creds-670:password@192.0.2.20/path"},
        {"printhost_apikey": 123456},
        {"PrInThOsT_aPiKeY": "mixed-case-creds-670"},
    ],
)
def test_mask_then_unmask_round_trip(original):
    masked = mask_slicer_preset(original)
    assert masked != original
    assert unmask_slicer_preset(masked, original) == original


def test_changed_secret_is_kept_and_unchanged_secret_is_restored():
    stored = {"printhost_apikey": "old-api-creds-670", "printhost_user": "stored-user-creds-670"}
    content = {"printhost_apikey": "new-api-creds-670", "printhost_user": SECRET_PLACEHOLDER}

    assert unmask_slicer_preset(content, stored) == {
        "printhost_apikey": "new-api-creds-670",
        "printhost_user": "stored-user-creds-670",
    }


def test_removed_key_stays_removed():
    stored = {"printhost_apikey": "old-api-creds-670", "printhost_user": "stored-user-creds-670"}
    content = {"printhost_user": SECRET_PLACEHOLDER}

    result = unmask_slicer_preset(content, stored)
    assert result == {"printhost_user": "stored-user-creds-670"}
    assert "printhost_apikey" not in result


def test_new_key_and_extra_list_item_stay_as_sent():
    stored = {"items": [{"printhost_user": "stored-user-creds-670"}]}
    content = {
        "items": [{"printhost_user": SECRET_PLACEHOLDER}, {"printhost_password": SECRET_PLACEHOLDER}],
        "new_key": SECRET_PLACEHOLDER,
    }

    assert unmask_slicer_preset(content, stored) == {
        "items": [{"printhost_user": "stored-user-creds-670"}, {"printhost_password": SECRET_PLACEHOLDER}],
        "new_key": SECRET_PLACEHOLDER,
    }


@pytest.mark.parametrize(
    "content,stored",
    [
        ({"value": [SECRET_PLACEHOLDER]}, {"value": "stored-creds-670"}),
        ({"value": {"nested": SECRET_PLACEHOLDER}}, {"value": ["stored-creds-670"]}),
        ({"value": SECRET_PLACEHOLDER}, ["stored-creds-670"]),
    ],
)
def test_differing_types_do_not_raise_and_stay_as_sent(content, stored):
    assert unmask_slicer_preset(content, stored) == content


def test_non_dict_stored_value_does_not_raise():
    content = {"nested": {"printhost_apikey": SECRET_PLACEHOLDER}}
    assert unmask_slicer_preset(content, "not-a-dict") == content


def test_arguments_are_not_mutated():
    stored = {
        "nested": {"printhost_apikey": "stored-api-creds-670"},
        "items": [{"printhost_user": "stored-user-creds-670"}],
    }
    content = mask_slicer_preset(stored)
    content["nested"]["printhost_apikey"] = "changed-api-creds-670"
    content_before = deepcopy(content)
    stored_before = deepcopy(stored)

    unmask_slicer_preset(content, stored)
    assert content == content_before
    assert stored == stored_before
