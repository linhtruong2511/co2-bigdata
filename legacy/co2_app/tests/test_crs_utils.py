import pytest
from publish.crs_utils import determine_target_crs, transform_bbox_to_metric

def test_determine_target_crs_vietnam():
    # Vietnam bounds (e.g. Hanoi / Central VN)
    crs = determine_target_crs(min_lat=8.0, max_lat=24.0, min_lon=102.0, max_lon=110.0)
    assert crs == "EPSG:3405"

def test_determine_target_crs_international():
    # Japan (Tokyo region ~ 35.6°N, 139.6°E) -> UTM Zone 54N
    crs = determine_target_crs(min_lat=35.0, max_lat=36.0, min_lon=139.0, max_lon=140.0)
    assert crs == "EPSG:32654"

def test_transform_bbox_to_metric_vietnam():
    # Transform Vietnam bbox corners to VN-2000 UTM 48N meters
    min_x, min_y, max_x, max_y = transform_bbox_to_metric(
        min_lat=10.0, max_lat=20.0, min_lon=104.0, max_lon=108.0, target_crs="EPSG:3405"
    )
    # Coordinates in meters must be positive and within reasonable UTM range
    assert min_x < max_x
    assert min_y < max_y
    assert min_x > 0
    assert min_y > 1000000
