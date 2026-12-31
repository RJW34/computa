"""Tests for BIOS/firmware detector (cert rollout coverage focused)."""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from abso.core.bios_detector import (
    SECURE_BOOT_CERT_EXPIRY_DATE,
    BiosDetector,
    BiosFirmwareInfo,
    SecureBootCertState,
)
from abso.core.models import EvidenceTier


def test_security_features_do_not_produce_an_unmeasured_fps_promise():
    recommendations = BiosDetector().get_recommendations(
        BiosFirmwareInfo(vbs_status="enabled", memory_integrity="enabled")
    )
    recommendation = next(rec for rec in recommendations if "HVCI" in rec.title)
    assert recommendation.evidence_tier == EvidenceTier.EXPERIMENTAL
    assert "Keep enabled" in recommendation.recommended_value
    assert "5-10%" not in recommendation.explanation
    assert "has not measured" in recommendation.explanation


def _patch_reads(detector: BiosDetector, dwords: dict[str, int], values: dict[str, object]):
    """Patch _read_reg_dword / _read_reg_value to serve the given fixtures."""

    def _dword(hive, subkey, name):
        return dwords.get(name)

    def _value(hive, subkey, name):
        return values.get(name)

    return (
        patch.object(BiosDetector, "_read_reg_dword", staticmethod(_dword)),
        patch.object(BiosDetector, "_read_reg_value", staticmethod(_value)),
    )


class TestSecureBootCertDetect:
    def test_updated_reboot_pending(self):
        detector = BiosDetector()
        dwords = {
            "UEFISecureBootEnabled": 1,
            "WindowsUEFICA2023Capable": 2,
            "RebootRequested3POROMDB": 1,
        }
        values = {
            "UEFICA2023Status": "Updated",
            "ConfidenceLevel": "High Confidence",
        }
        p1, p2 = _patch_reads(detector, dwords, values)
        with p1, p2:
            cert = detector.detect_secure_boot_cert_state()
        assert cert.rollout_status == "updated_reboot_pending"
        assert cert.reboot_pending is True
        assert cert.capable == 2
        assert cert.needs_action is True

    def test_updated_clean(self):
        detector = BiosDetector()
        dwords = {
            "UEFISecureBootEnabled": 1,
            "WindowsUEFICA2023Capable": 2,
            "RebootRequested3POROMDB": 0,
        }
        values = {"UEFICA2023Status": "Updated"}
        p1, p2 = _patch_reads(detector, dwords, values)
        with p1, p2:
            cert = detector.detect_secure_boot_cert_state()
        assert cert.rollout_status == "updated"
        assert cert.needs_action is False

    def test_pending_when_status_not_updated(self):
        detector = BiosDetector()
        dwords = {"UEFISecureBootEnabled": 1, "WindowsUEFICA2023Capable": 1}
        values = {"UEFICA2023Status": "Pending"}
        p1, p2 = _patch_reads(detector, dwords, values)
        with p1, p2:
            cert = detector.detect_secure_boot_cert_state()
        assert cert.rollout_status == "pending"
        assert cert.needs_action is True

    def test_unknown_when_servicing_key_absent(self):
        detector = BiosDetector()
        dwords = {"UEFISecureBootEnabled": 1}
        values: dict[str, object] = {}
        p1, p2 = _patch_reads(detector, dwords, values)
        with p1, p2:
            cert = detector.detect_secure_boot_cert_state()
        assert cert.rollout_status == "unknown"
        assert cert.needs_action is True

    def test_disabled_secure_boot_marks_not_applicable(self):
        detector = BiosDetector()
        cert = detector.detect_secure_boot_cert_state(secure_boot="disabled")
        assert cert.rollout_status == "not_applicable"
        assert cert.needs_action is False


class TestSecureBootCertRecommendation:
    @pytest.fixture
    def reboot_pending(self) -> SecureBootCertState:
        return SecureBootCertState(
            enabled="enabled",
            capable=2,
            status_raw="Updated",
            reboot_pending=True,
            confidence="High Confidence",
            rollout_status="updated_reboot_pending",
        )

    @pytest.fixture
    def pending(self) -> SecureBootCertState:
        return SecureBootCertState(
            enabled="enabled",
            capable=1,
            status_raw=None,
            reboot_pending=False,
            confidence=None,
            rollout_status="pending",
        )

    def test_none_when_cert_absent(self):
        assert BiosDetector._secure_boot_cert_recommendation(None) is None

    def test_none_when_secure_boot_disabled(self):
        cert = SecureBootCertState(
            enabled="disabled",
            capable=None,
            status_raw=None,
            reboot_pending=False,
            confidence=None,
            rollout_status="not_applicable",
        )
        assert BiosDetector._secure_boot_cert_recommendation(cert) is None

    def test_reboot_pending_fires_with_high_impact_inside_window(self, reboot_pending):
        rec = BiosDetector._secure_boot_cert_recommendation(
            reboot_pending, today=SECURE_BOOT_CERT_EXPIRY_DATE
        )
        assert rec is not None
        assert rec.impact == "high"
        assert "Reboot" in rec.title

    def test_reboot_pending_medium_impact_before_window(self, reboot_pending):
        rec = BiosDetector._secure_boot_cert_recommendation(
            reboot_pending, today=date(2026, 1, 1)
        )
        assert rec is not None
        assert rec.impact == "medium"

    def test_pending_surfaces_rollout_message(self, pending):
        rec = BiosDetector._secure_boot_cert_recommendation(pending, today=date(2026, 5, 13))
        assert rec is not None
        assert "June 2026" in rec.explanation
        assert "rolling out" in rec.explanation.lower()


class TestXmpPartNumberDetection:
    @pytest.mark.parametrize(
        ("part_number", "current_speed", "expected_rated"),
        [
            ("UD5-5600", 4800, 5600),
            ("F5-6000J3038F16GX2-TZ5N", 4800, 6000),
            ("CMK32GX5M2B6000C30", 4800, 6000),
            ("KF556C36BBEK2-32", 4800, 5600),
            ("F4-3600C16D-32GTZNC", 2133, 3600),
            ("CMK32GX4M2D3600C18", 2400, 3600),
            ("DDR5-6400", 4800, 6400),
        ],
    )
    def test_detect_xmp_flags_jedec_kit_with_higher_part_number_rating(
        self, part_number: str, current_speed: int, expected_rated: int
    ):
        detector = BiosDetector()
        stick = SimpleNamespace(
            Speed=current_speed,
            ConfiguredClockSpeed=current_speed,
            PartNumber=part_number,
        )
        fake_wmi = MagicMock()
        fake_wmi.Win32_PhysicalMemory.return_value = [stick]

        with patch.object(detector, "_get_wmi", return_value=fake_wmi):
            status, rated, current = detector.detect_xmp()

        assert status == "xmp_disabled_likely"
        assert rated == expected_rated
        assert current == current_speed

    @pytest.mark.parametrize(
        "part_number",
        ["M323R2GA3BB0-CQKOL", "HMCG78MEBUA081N", "CT16G48C40U5", "UD5-4800", ""],
    )
    def test_detect_xmp_ignores_non_xmp_or_matching_part_numbers(self, part_number: str):
        detector = BiosDetector()
        stick = SimpleNamespace(
            Speed=4800,
            ConfiguredClockSpeed=4800,
            PartNumber=part_number,
        )
        fake_wmi = MagicMock()
        fake_wmi.Win32_PhysicalMemory.return_value = [stick]

        with patch.object(detector, "_get_wmi", return_value=fake_wmi):
            status, rated, current = detector.detect_xmp()

        assert status == "unknown"
        assert rated == 4800
        assert current == 4800


class TestRaptorLakeMicrocodeDetection:
    def test_detect_raptor_lake_outdated_microcode_4_byte_reg_binary(self):
        detector = BiosDetector()
        values: dict[str, object] = {
            "Update Revision": bytes([0x2B, 0x01, 0x00, 0x00]),
            "Identifier": "Intel64 Family 6 Model 183 Stepping 1",
            "ProcessorNameString": "Intel(R) Core(TM) i9-14900F",
        }
        p1, p2 = _patch_reads(detector, {}, values)
        with p1, p2:
            status, rev, name = detector.detect_cpu_microcode()

        assert status == "outdated"
        assert rev == 0x12B
        assert name == "Intel(R) Core(TM) i9-14900F"

    def test_detect_raptor_lake_current_microcode_8_byte_hi_word(self):
        detector = BiosDetector()
        values: dict[str, object] = {
            "Update Revision": bytes([0x00, 0x00, 0x00, 0x00, 0x2F, 0x01, 0x00, 0x00]),
            "Identifier": "Intel64 Family 6 Model 183 Stepping 1",
            "ProcessorNameString": "Intel(R) Core(TM) i9-14900K",
        }
        p1, p2 = _patch_reads(detector, {}, values)
        with p1, p2:
            status, rev, _ = detector.detect_cpu_microcode()

        assert status == "current"
        assert rev == 0x12F

    def test_detect_non_raptor_lake_cpu_stays_unknown(self):
        detector = BiosDetector()
        values: dict[str, object] = {
            "Update Revision": bytes([0x10, 0x00, 0x00, 0x00]),
            "Identifier": "AMD64 Family 25 Model 97 Stepping 2",
            "ProcessorNameString": "AMD Ryzen 7 7800X3D 8-Core Processor",
        }
        p1, p2 = _patch_reads(detector, {}, values)
        with p1, p2:
            status, rev, _ = detector.detect_cpu_microcode()

        assert status == "unknown"
        assert rev == 0x10

    @pytest.mark.parametrize(("model", "revision"), [(186, 0x4128), (191, 0x3A)])
    def test_models_with_other_microcode_numbering_stay_unknown(self, model, revision):
        detector = BiosDetector()
        values: dict[str, object] = {
            "Update Revision": revision.to_bytes(4, "little"),
            "Identifier": f"Intel64 Family 6 Model {model} Stepping 2",
            "ProcessorNameString": "Intel(R) Core(TM) i5-13400F",
        }
        p1, p2 = _patch_reads(detector, {}, values)
        with p1, p2:
            assert detector.detect_cpu_microcode()[0] == "unknown"

    def test_recommendation_severity_scales_by_microcode_baseline(self):
        rec_mid = BiosDetector().get_recommendations(
            BiosFirmwareInfo(
                cpu_microcode_revision=0x12B,
                cpu_model_name="Intel(R) Core(TM) i9-14900F",
                cpu_microcode_status="outdated",
            )
        )
        assert len(rec_mid) == 1
        assert rec_mid[0].impact == "medium"
        assert "0x12B" in rec_mid[0].current_value
        assert "0x12F" in rec_mid[0].title

        rec_old = BiosDetector().get_recommendations(
            BiosFirmwareInfo(
                cpu_microcode_revision=0x123,
                cpu_model_name="Intel(R) Core(TM) i9-14900F",
                cpu_microcode_status="outdated",
            )
        )
        assert len(rec_old) == 1
        assert rec_old[0].impact == "high"
