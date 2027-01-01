from src.storage.quality import delta_ratio


def test_delta_ratio():
    assert delta_ratio(100, 100) == 0.0
    assert delta_ratio(150, 100) == 0.5
    assert delta_ratio(50, 100) == 0.5
    assert delta_ratio(10, 0) == 0.0
    assert delta_ratio(0, 100) == 1.0
