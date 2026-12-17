from researchlens_backend.main import get_health_status


def test_get_health_status() -> None:
    """Test the get_health_status function"""
    expected_response = {"status": "healthy", "service": "researchlens_backend"}
    assert get_health_status() == expected_response
