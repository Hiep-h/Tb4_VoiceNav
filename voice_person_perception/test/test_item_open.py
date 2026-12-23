import numpy as np

from voice_person_perception import item_open as io


def test_only_banned_words_count_and_the_best_score_wins():
    seen = [('plastic lighter', 0.5), ('cigarette lighter', 0.7), ('pen', 0.9),
            ('battery', 0.2), ('hand', 0.8)]
    assert io.banned(seen) == {'bật lửa': 0.7}


def test_numbers_in_the_repo_belong_to_the_words():
    with np.load(io.words_path(), allow_pickle=False) as d:
        assert [str(n) for n in d['names']] == list(io.WORDS)
        assert d['numbers'].shape[1] == len(io.WORDS)
