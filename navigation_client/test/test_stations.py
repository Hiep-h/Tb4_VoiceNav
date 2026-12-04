from navigation_client.stations import parse_stations


def test_station_ids_ignore_case():
    st = parse_stations({'destinations': [{'id': 'b', 'pose': {'x': 1, 'y': 2}}]})
    assert st.has('B') and st.has(' b ') and st.pose('B').x == 1.0
