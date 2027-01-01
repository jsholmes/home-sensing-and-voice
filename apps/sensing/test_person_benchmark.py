import math
import unittest
from dataclasses import replace

from apps.sensing.person_benchmark import (
    DEMO, Card, Event, Session, baseline, rate_upper, recall_lower, report, score,
)


class PersonBenchmarkTest(unittest.TestCase):
    def test_loss_is_not_exit_even_if_truth_agrees_and_later_cue_exists(self):
        for cue in '?x.':
            trial = Session('lost', 'a', 'test', 'day', f'+{cue}..o', (Event('exit', 1),))
            result = score(trial, (Card('exit', 1, 1),))
            self.assertEqual(result['unsupported_exit'], 1)
            self.assertEqual(result['hit'], 0)
            self.assertEqual(result['miss'], 1)
            self.assertEqual(result['cost'], 8 + (cue != '.'))
            self.assertEqual(baseline(trial.observations), (Card('exit', 4, 4),))

    def test_prefix_only_and_no_dwell_across_gap(self):
        stream = 'i+++x++++?o'
        expected = (Card('entry', 0, 0), Card('dwell', 3, 3), Card('exit', 10, 10))
        for end in range(len(stream) + 1):
            self.assertEqual(baseline(stream[:end]), tuple(c for c in expected if c.issued < end))
        self.assertEqual(baseline('i+x++++.'), (Card('entry', 0, 0),))
        self.assertEqual(baseline('++++.'), ())

    def test_boundaries_and_issue_order(self):
        trial = Session('edge', 'a', 'test', 'day', '..ii........', (Event('entry', 0),))
        r = score(trial, [Card('entry', 2, 10), Card('entry', 2, 6), Card('entry', 3, 3)])
        self.assertEqual((r['latency_6'], r['duplicate'], r['false_other'], r['cost']), (1, 1, 1, 3))
        self.assertEqual(score(trial, [Card('entry', 2, 10)])['hit'], 1)
        late = score(trial, [Card('entry', 2, 11)])
        self.assertEqual((late['late'], late['miss'], late['false'], late['cost']), (1, 1, 1, 5))
        for bad in (Card('entry', 2, 1), Card('entry', 2, 12), Card('entry', -1, 0)):
            with self.assertRaises(ValueError):
                score(trial, [bad])

    def test_same_evidence_cannot_win_twice(self):
        trial = Session('repeat', 'a', 'test', 'night', '..i', (Event('entry', 0), Event('entry', 2)))
        r = score(trial, [Card('entry', 2, 2)] * 2)
        self.assertEqual((r['hit'], r['duplicate'], r['miss'], r['cost']), (1, 1, 1, 4))

    def test_abstention_does_not_erase_truth_or_create_exposure(self):
        trial = Session('blind', 'a', 'test', 'night', 'x?', (Event('exit', 1),))
        r = score(trial, [], [0, 0, 1])
        self.assertEqual((r['abstain'], r['miss'], r['cost']), (2, 1, 5))
        night = report([trial])['test']['night']
        self.assertEqual(night['recall_lower95'], 0)
        for key in ('false_per_hour', 'false_upper95_per_hour', 'p95_latency_s', 'recording_loss_s'):
            self.assertIsNone(night[key])

    def test_splits_and_related_windows(self):
        s = DEMO[-1]
        for other in (s, replace(s, group='new', split='train'),
                      replace(s, name='related', split='validation')):
            with self.assertRaises(ValueError):
                report([s, other])
        self.assertEqual(report([s]), report([s, replace(DEMO[0], split='train')]))
        night = report([s, replace(s, name='related')])['test']['night']
        self.assertTrue(night['correlated'])
        self.assertIsNone(night['false_upper95_per_hour'])

    def test_one_sided_exact_limits(self):
        self.assertIsNone(recall_lower(0, 0))
        self.assertAlmostEqual(recall_lower(1, 1), .05)
        self.assertAlmostEqual(recall_lower(1, 2), 1 - math.sqrt(.95))
        self.assertLess(recall_lower(28, 28), .9)
        self.assertGreater(recall_lower(29, 29), .9)
        self.assertAlmostEqual(rate_upper(0, 30), -math.log(.05) / 30)
        self.assertAlmostEqual(rate_upper(1, 1), 4.743864518)
        s = Session('one', 'a', 'test', 'day', 'i.', (Event('entry', 0),), 1)
        day = report([s])['test']['day']
        self.assertTrue(day['insufficient_trials'])
        self.assertTrue(day['insufficient_exposure'])
        self.assertEqual(day['recording_loss_s'], 1)
        self.assertAlmostEqual(day['recall_lower95'], .05)

    def test_frozen_demo(self):
        result = report(DEMO)
        self.assertFalse(result['promotion_allowed'])
        day, night = result['test']['day'], result['test']['night']
        self.assertEqual(day['counts']['duplicate'], 1)
        self.assertEqual(day['counts']['cost'], 1)
        self.assertEqual(night['counts']['cost'], 10)
        self.assertEqual(night['events']['exit'], {'total': 1, 'hit': 0})
        self.assertTrue(night['correlated'])
        self.assertIsNone(night['recall_lower95'])

    def test_delayed_prediction_and_voluntary_unknown(self):
        s = Session('one', 'a', 'test', 'day', 'i......', (Event('entry', 0),))

        def predict(stream):
            self.assertEqual(stream, 'i......')
            return [Card('entry', 0, 6)], [1, 2]

        day = report([s], predict)['test']['day']
        self.assertEqual(day['p95_latency_s'], 6)
        self.assertEqual(day['covered_hours'], 5 / 3600)
        self.assertEqual(day['counts']['cost'], 2)

    def test_dwell_needs_continuous_evidence(self):
        trial = Session('inside', 'a', 'test', 'day', 'i+++', (Event('dwell', 3),))
        card = Card('dwell', 3, 3)
        self.assertEqual(score(trial, [card])['hit'], 1)
        self.assertEqual(score(trial, [card], [2])['hit'], 0)

    def test_invalid_inputs(self):
        for changes in ({'observations': ''}, {'observations': 'bad'}, {'light': 'other'},
                        {'recording_loss_s': -1}, {'reference': (Event('entry', 9),)}):
            with self.assertRaises(ValueError):
                replace(DEMO[0], **changes)
