import pytest
from httpx import AsyncClient, ASGITransport
from main import app

@pytest.mark.asyncio
async def test_get_raster_layers_endpoint(monkeypatch):
    class MockResponse:
        status_code = 200
        def json(self):
            return {
                "total": 1,
                "datasets": [
                    {
                        "pk": "16",
                        "name": "co2_quang_ninh",
                        "title": "CO2 Quang Ninh",
                        "alternate": "geonode:co2_quang_ninh",
                        "subtype": "raster",
                        "default_style": {"name": "co2_quang_ninh"},
                        "links": [
                            {"extension": "tif", "link_type": "data", "name": "Original"}
                        ],
                        "ll_bbox_polygon": {
                            "type": "Polygon",
                            "coordinates": [[[106.4, 20.65], [106.4, 21.85], [108.2, 21.85], [108.2, 20.65], [106.4, 20.65]]]
                        }
                    }
                ]
            }

    import requests
    monkeypatch.setattr(requests, "get", lambda url, **kwargs: MockResponse())

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        response = await ac.get("/api/co2/geonode/raster-layers")
    assert response.status_code == 200
    data = response.json()
    assert isinstance(data, list)
    assert len(data) == 1
    assert data[0]["name"] == "co2_quang_ninh"
    assert data[0]["alternate"] == "geonode:co2_quang_ninh"
    assert data[0]["default_style"] == "co2_quang_ninh"
