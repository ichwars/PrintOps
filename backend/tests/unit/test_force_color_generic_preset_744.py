"""A generic preset names no filament variant (#4036).

A file sliced with Generic PLA asks for no brand, so a forced colour match
must not hold the slot to the generic preset id. Counting it as one turned away
a SUNLU PLA spool for a slot loaded with exactly that colour. Two Bambu
variants - PLA Basic and PLA Matte - still do not match each other (#2650).
"""

from unittest.mock import MagicMock, patch

import pytest

from backend.app.services.print_scheduler import PrintScheduler
from backend.app.services.queue_loaded_filament import _mapping_confirms_filament
from backend.app.utils.color_utils import forced_variant, forced_variants_match


class TestForcedVariant:
    def test_a_generic_preset_names_no_variant(self):
        assert forced_variant("GFL99") == ""
        assert forced_variant("GFN99") == ""
        assert forced_variant("GFG99") == ""

    def test_an_empty_or_missing_id_names_no_variant(self):
        assert forced_variant("") == ""
        assert forced_variant(None) == ""
        assert forced_variant("   ") == ""

    def test_a_brand_preset_is_its_own_variant(self):
        assert forced_variant("GFA00") == "GFA00"
        assert forced_variant("GFA01") == "GFA01"

    def test_a_generic_one_matches_any_brand(self):
        assert forced_variants_match("GFL99", "GFA00") is True
        assert forced_variants_match("GFA00", "GFL99") is True
        assert forced_variants_match("GFL99", "") is True

    def test_two_brands_still_have_to_agree(self):
        assert forced_variants_match("GFA00", "GFA01") is False
        assert forced_variants_match("GFA00", "GFA00") is True
        assert forced_variants_match("GFA00", "") is True


class TestMissingForceColorSlots:
    """The slot card's "waits for a forced colour" check."""

    @pytest.fixture
    def scheduler(self):
        return PrintScheduler()

    def _status(self, idx: str) -> MagicMock:
        trays = [{"id": 0, "tray_type": "PLA", "tray_color": "FFFFFFFF", "tray_info_idx": idx}]
        return MagicMock(raw_data={"ams": [{"id": 0, "tray": trays}]})

    def _override(self, idx: str | None) -> list[dict]:
        override = {"slot_id": 1, "type": "PLA", "color": "#FFFFFF", "force_color_match": True}
        if idx is not None:
            override["tray_info_idx"] = idx
        return [override]

    @patch("backend.app.services.print_scheduler.printer_manager")
    def test_a_generic_preset_accepts_a_spool_of_another_brand(self, mock_pm, scheduler):
        mock_pm.get_status.return_value = self._status("GFA00")

        assert scheduler._get_missing_force_color_slots(5, self._override("GFL99")) == []

    @patch("backend.app.services.print_scheduler.printer_manager")
    def test_a_generic_loaded_preset_accepts_a_branded_requirement(self, mock_pm, scheduler):
        mock_pm.get_status.return_value = self._status("GFL99")

        assert scheduler._get_missing_force_color_slots(5, self._override("GFA01")) == []

    @patch("backend.app.services.print_scheduler.printer_manager")
    def test_two_bambu_variants_still_do_not_match(self, mock_pm, scheduler):
        mock_pm.get_status.return_value = self._status("GFA00")

        assert scheduler._get_missing_force_color_slots(5, self._override("GFA01")) == ["PLA (#FFFFFF)"]


class TestStoredMappingConfirmsFilament:
    def _loaded(self, idx: str) -> dict:
        return {
            3: {
                "type": "PLA",
                "tray_info_idx": idx,
                "reported_color": "FFFFFFFF",
                "extruder_id": 0,
            }
        }

    def _filament(self, color: str = "#FFFFFF", idx: str = "GFL99", forced: bool = True) -> list[dict]:
        return [
            {
                "slot_id": 1,
                "type": "PLA",
                "color": color,
                "tray_info_idx": idx,
                "force_color_match": forced,
            }
        ]

    def test_a_generic_slot_is_satisfied_by_another_brand(self):
        assert _mapping_confirms_filament(
            PrintScheduler(), self._filament(), self._loaded("GFA00"), [3], switch_installed=False
        )

    def test_a_branded_slot_is_not_satisfied_by_another_brand(self):
        assert not _mapping_confirms_filament(
            PrintScheduler(), self._filament(idx="GFA01"), self._loaded("GFA00"), [3], switch_installed=False
        )

    def test_the_forced_colour_still_has_to_match(self):
        assert not _mapping_confirms_filament(
            PrintScheduler(), self._filament(color="#000000"), self._loaded("GFA00"), [3], switch_installed=False
        )


class TestGenericSlotYieldsToAVariant:
    """A generic slot asks for no brand, so a variant-specific slot goes first (#4036)."""

    def test_the_specific_slot_takes_its_variant_first(self):
        scheduler = PrintScheduler()
        required = [
            {"slot_id": 1, "type": "PLA", "color": "#FFFFFF", "tray_info_idx": "GFL99", "force_color_match": True},
            {"slot_id": 2, "type": "PLA", "color": "#FFFFFF", "tray_info_idx": "GFA01", "force_color_match": True},
        ]
        loaded = [
            {"global_tray_id": 0, "type": "PLA", "color": "#FFFFFF", "tray_info_idx": "GFA00"},
            {"global_tray_id": 1, "type": "PLA", "color": "#FFFFFF", "tray_info_idx": "GFA01"},
        ]

        # Matte (GFA01) can only go on tray 1, so the generic slot takes tray 0.
        assert scheduler._match_filaments_to_slots(required, loaded) == [0, 1]
