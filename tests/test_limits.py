from front_door.limits import Allowance, pause_seconds


def test_the_pause_grows_from_a_quarter_of_an_hour_to_a_week():
    hours = [pause_seconds(before) / 3600 for before in range(8)]
    assert hours == [0.25, 1, 4, 16, 64, 168, 168, 168]
    assert pause_seconds(10**6) == 168 * 3600


def test_an_allowance_is_used_up_and_comes_back_with_time():
    allowance = Allowance(at_once=3, per_second=0.5)
    assert [allowance.take("a", 0) for _ in range(4)] == [True, True, True, False]
    assert allowance.take("b", 0)
    assert not allowance.take("a", 1)
    assert allowance.take("a", 2.1)
    assert [allowance.take("a", 1000) for _ in range(4)] == [True, True, True, False]


def test_a_clock_that_goes_back_gives_nothing_away():
    allowance = Allowance(at_once=1, per_second=1)
    assert allowance.take("a", 100)
    assert not allowance.take("a", 50)


def test_it_remembers_only_so_many():
    allowance = Allowance(at_once=1, per_second=0, most_keys=2)
    assert allowance.take("a", 0) and allowance.take("b", 0) and allowance.take("c", 0)
    assert not allowance.take("c", 0)
    assert allowance.take("a", 0), "forgotten as the quietest"
