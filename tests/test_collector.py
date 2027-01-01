from collector import params_key


def test_params_key_stable_and_sensitive():
    seeds = [{"handle": "a.bsky.social"}]
    key = params_key(14, 10, 20, 50, seeds)
    assert key == params_key(14, 10, 20, 50, seeds)
    assert key != params_key(3, 10, 20, 50, seeds)
    assert key != params_key(14, 5, 20, 50, seeds)
    assert key != params_key(14, 10, 20, 50, [{"handle": "b.bsky.social"}])
