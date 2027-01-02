"""Fields placed into a URL host template must not be able to change the host."""

from unittest.mock import MagicMock, patch

import pytest
from pydantic import ValidationError

from autobotAI_integrations.integrations.proofpoint_dlp import (
    ProofpointDLPIntegration,
    ProofpointDLPService,
)
from autobotAI_integrations.integrations.proofpoint_itm import ProofpointITMIntegration
from autobotAI_integrations.integrations.rapid7 import Rapid7Integration, Rapid7Service
from autobotAI_integrations.integrations.sailpoint import (
    SailPointIdentityNowService,
    SailPointIndentityNowIntegration,
)
from autobotAI_integrations.integrations.zscaler import ZscalerIntegration, _get_token
from autobotAI_integrations.integrations.zscaler_workflow_automation import (
    ZscalerWorkflowAutomationIntegration,
    ZscalerWorkflowAutomationService,
    _get_zwa_token,
)

BASE = {"userId": "test@pytest.com", "alias": "test"}

HOST_INJECTIONS = [
    "attacker.com:443#",
    "attacker.com/",
    "attacker.com?",
    "user@attacker.com",
    "attacker.com",
    "a b",
    "-acme",
    "acme\r\nHost: x",
    "x" * 64,
]


def _zwa(**fields):
    return ZscalerWorkflowAutomationIntegration(**BASE, cspName="zscaler_workflow_automation", **fields)


def _sailpoint(**fields):
    return SailPointIndentityNowIntegration(**BASE, cspName="sailpoint", **fields)


def _dlp(**fields):
    return ProofpointDLPIntegration(**BASE, cspName="proofpoint_dlp", **fields)


def _rapid7(**fields):
    return Rapid7Integration(**BASE, cspName="rapid7", api_key="key", **fields)


def _zscaler(**fields):
    return ZscalerIntegration(**BASE, cspName="zscaler", **fields)


def _itm(**fields):
    return ProofpointITMIntegration(**BASE, cspName="proofpoint_itm", **fields)


class TestZscalerWorkflowAutomationCloud:
    @pytest.mark.parametrize("value", HOST_INJECTIONS)
    def test_rejects_host_injection(self, value):
        with pytest.raises(ValidationError):
            _zwa(cloud=value)

    @pytest.mark.parametrize(
        "value,expected", [("us1", "us1"), ("EU1", "eu1"), (" ap1 ", "ap1"), (None, "us1"), ("", "us1")]
    )
    def test_accepts_region_labels(self, value, expected):
        assert _zwa(cloud=value).cloud == expected

    def test_default_cloud(self):
        integration = _zwa()
        service = ZscalerWorkflowAutomationService(None, integration)
        assert service._resolved_base_url() == "api.us1.zsworkflow.net"

    def test_token_helper_rejects_injection(self):
        with patch("requests.post") as post:
            with pytest.raises(ValueError):
                _get_zwa_token("id", "secret", "attacker.com:443#")
            post.assert_not_called()

    def test_token_url_stays_on_zsworkflow(self):
        response = MagicMock(ok=True)
        response.json.return_value = {"token": "t"}
        with patch("requests.post", return_value=response) as post:
            assert _get_zwa_token("id", "secret", "eu1") == "t"
        assert post.call_args.args[0] == "https://api.eu1.zsworkflow.net/v1/auth/api-key/token"


class TestZscalerVanityDomain:
    @pytest.mark.parametrize("value", HOST_INJECTIONS)
    def test_rejects_host_injection(self, value):
        with pytest.raises(ValidationError):
            _zscaler(vanity_domain=value)

    @pytest.mark.parametrize(
        "value,expected",
        [("acme", "acme"), ("Acme-Corp", "acme-corp"), ("acme.zslogin.net", "acme"), (None, None)],
    )
    def test_accepts_vanity_labels(self, value, expected):
        assert _zscaler(vanity_domain=value).vanity_domain == expected

    def test_token_helper_rejects_injection(self):
        with patch("requests.post") as post:
            with pytest.raises(ValueError):
                _get_token("id", "secret", "attacker.com:443#")
            post.assert_not_called()


class TestSailPointTenant:
    @pytest.mark.parametrize("value", HOST_INJECTIONS)
    def test_rejects_tenantname_injection(self, value):
        with pytest.raises(ValidationError):
            _sailpoint(tenantname=value, tenantdomain="identitynow")

    @pytest.mark.parametrize(
        "value",
        ["attacker", "attacker.com", "identitynow.com:443#", "identitynow.attacker", "evil/identitynow"],
    )
    def test_rejects_non_sailpoint_domain(self, value):
        with pytest.raises(ValidationError):
            _sailpoint(tenantname="acme", tenantdomain=value)

    @pytest.mark.parametrize(
        "value,expected",
        [
            ("identitynow", "identitynow"),
            ("identitynow-demo", "identitynow-demo"),
            ("identitynow.com", "identitynow"),
            ("IdentityNow-Demo.com", "identitynow-demo"),
            ("saas.sailpointfedramp", "saas.sailpointfedramp"),
            ("cloud.sailpoint.com", "cloud.sailpoint"),
        ],
    )
    def test_accepts_sailpoint_domains(self, value, expected):
        assert _sailpoint(tenantname="Acme-SB", tenantdomain=value).tenantdomain == expected

    def test_rest_creds_use_validated_host(self):
        integration = _sailpoint(
            tenantname="acme", tenantdomain="identitynow.com", username="id", password="secret"
        )
        service = SailPointIdentityNowService(None, integration)
        response = MagicMock()
        response.json.return_value = {"access_token": "t"}
        with patch("requests.post", return_value=response) as post:
            creds = service.generate_rest_api_creds()
        assert post.call_args.args[0] == "https://acme.api.identitynow.com/oauth/token"
        assert creds.base_url == "https://acme.api.identitynow.com/v2025"


class TestProofpointDLPSubdomain:
    @pytest.mark.parametrize("value", HOST_INJECTIONS)
    def test_rejects_host_injection(self, value):
        with pytest.raises(ValidationError):
            _dlp(subdomain=value, api_token="t")

    @pytest.mark.parametrize(
        "value,expected",
        [("yourcompany", "yourcompany"), ("Your-Company ", "your-company"), ("acme.tessian-app.com", "acme")],
    )
    def test_accepts_labels(self, value, expected):
        assert _dlp(subdomain=value, api_token="t").subdomain == expected

    def test_base_url(self):
        service = ProofpointDLPService(None, _dlp(subdomain="acme", region="eu", api_token="t"))
        assert service.generate_rest_api_creds().base_url == "https://acme.tessian-platform.com"


class TestRapid7Region:
    @pytest.mark.parametrize("value", HOST_INJECTIONS + ["mx", "us.attacker"])
    def test_rejects_unknown_region(self, value):
        with pytest.raises(ValidationError):
            _rapid7(region=value)

    @pytest.mark.parametrize(
        "value,expected", [("us", "us"), ("EU", "eu"), (" ap ", "ap"), (None, "us"), ("", "us")]
    )
    def test_accepts_known_regions(self, value, expected):
        assert _rapid7(region=value).region == expected

    def test_rest_creds_host(self):
        service = Rapid7Service(None, _rapid7(region="ca"))
        creds = service.generate_rest_api_creds()
        assert creds.base_url == "https://ca.api.insight.rapid7.com"


class TestProofpointITMBaseUrl:
    @pytest.mark.parametrize(
        "value",
        [
            "https://attacker.com",
            "http://tenant.itmsaas.proofpoint.com",
            "https://tenant.itmsaas.proofpoint.com.attacker.com",
            "https://user:pw@tenant.itmsaas.proofpoint.com",
            "https://tenant.itmsaas.proofpoint.com:8443",
            "https://tenant.itmsaas.proofpoint.com/x",
            "https://tenant.itmsaas.proofpoint.com#@attacker.com",
        ],
    )
    def test_rejects_off_domain(self, value):
        with pytest.raises(ValidationError):
            _itm(base_url=value)

    @pytest.mark.parametrize(
        "value,expected",
        [
            ("https://tenant.itmsaas.proofpoint.com", "https://tenant.itmsaas.proofpoint.com"),
            ("https://tenant.itmsaas.proofpoint.com/", "https://tenant.itmsaas.proofpoint.com"),
            ("https://acme.explore.proofpoint.com", "https://acme.explore.proofpoint.com"),
            (None, None),
        ],
    )
    def test_accepts_proofpoint_hosts(self, value, expected):
        assert _itm(base_url=value).base_url == expected
