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
        trial = Session('edge', 'a', 'test', 'day', '.oii........',
                        (Event('entry', 0), Event('exit', 1)))
        leave = Card('exit', 1, 1)
        r = score(trial, [leave, Card('entry', 2, 10), Card('entry', 2, 6), Card('entry', 3, 3)])
        self.assertEqual((r['latency_6'], r['duplicate'], r['false_other'], r['cost']), (1, 1, 1, 3))
        self.assertEqual(score(trial, [Card('entry', 2, 10)])['hit'], 1)
        late = score(trial, [leave, Card('entry', 2, 11)])
        self.assertEqual((late['late'], late['miss'], late['false'], late['cost']), (1, 1, 1, 5))
        for bad in (Card('entry', 2, 1), Card('entry', 2, 12), Card('entry', -1, 0)):
            with self.assertRaises(ValueError):
                score(trial, [bad])

    def test_same_evidence_cannot_win_twice(self):
        trial = Session('repeat', 'a', 'test', 'night', '.oi',
                        (Event('entry', 0), Event('exit', 1), Event('entry', 2)))
        r = score(trial, [Card('exit', 1, 1)] + [Card('entry', 2, 2)] * 2)
        self.assertEqual((r['hit'], r['duplicate'], r['miss'], r['cost']), (2, 1, 1, 4))

    def test_abstention_does_not_erase_truth_or_create_exposure(self):
        trial = Session('blind', 'a', 'test', 'night', 'x?', (Event('exit', 1),))
        r = score(trial, [], [0, 0, 1])
        self.assertEqual((r['abstain'], r['miss'], r['cost']), (2, 1, 5))
        night = report([trial])['test']['night']
        self.assertEqual(night['events']['exit']['recall_lower95'], 0)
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
        self.assertAlmostEqual(day['events']['entry']['recall_lower95'], .05)

    def test_frozen_demo(self):
        result = report(DEMO)
        self.assertFalse(result['promotion_allowed'])
        day, night = result['test']['day'], result['test']['night']
        self.assertEqual(day['counts']['duplicate'], 1)
        self.assertEqual(day['counts']['cost'], 1)
        self.assertEqual(night['counts']['cost'], 10)
        self.assertEqual(night['events']['exit']['recall'], 0)
        self.assertTrue(night['correlated'])
        self.assertEqual(night['events']['exit']['recall_lower95'], 0)
        self.assertEqual([score(s, baseline(s.observations))['cost'] for s in DEMO], [0, 1, 8, 2])

    def test_returned_weights_cannot_change_future_scores(self):
        first = report(DEMO)
        first['weights']['miss'] = 0
        second = report(DEMO)
        self.assertEqual(second['weights']['miss'], 3)
        self.assertEqual(second['test']['night']['counts']['cost'], 10)

    def test_delayed_prediction_and_voluntary_unknown(self):
        s = Session('one', 'a', 'test', 'day', 'o......', (Event('exit', 0),))

        def predict(stream):
            self.assertEqual(stream, 'o......')
            return [Card('exit', 0, 6)], [1, 2]

        day = report([s], predict)['test']['day']
        self.assertEqual(day['p95_latency_s'], 6)
        self.assertEqual(day['covered_hours'], 5 / 3600)
        self.assertEqual(day['counts']['cost'], 2)

    def test_dwell_needs_continuous_evidence(self):
        trial = Session('inside', 'a', 'test', 'day', 'i+++', (Event('entry', 0), Event('dwell', 3)))
        card = Card('dwell', 3, 3)
        self.assertEqual(score(trial, [card])['hit'], 1)
        self.assertEqual(score(trial, [card], [2])['hit'], 0)

    def test_invalid_inputs(self):
        for changes in ({'observations': ''}, {'observations': 'bad'}, {'light': 'other'},
                        {'recording_loss_s': -1}, {'reference': (Event('entry', 9),)}):
            with self.assertRaises(ValueError):
                replace(DEMO[0], **changes)

    def test_entry_only_is_not_enough(self):
        sessions = [Session(str(i), str(i), 'test', 'day', 'i+', (Event('entry', 0),))
                    for i in range(29)]
        day = report(sessions)['test']['day']
        self.assertTrue(day['insufficient_trials'])
        self.assertNotIn('recall_lower95', day)
        self.assertGreater(day['events']['entry']['recall_lower95'], .9)
        for kind in ('exit', 'dwell'):
            event = day['events'][kind]
            self.assertTrue(event['insufficient_trials'])
            self.assertIsNone(event['recall'])
            self.assertIsNone(event['recall_lower95'])

    def test_full_visits_and_repeated_kind(self):
        visits = [replace(DEMO[0], name=str(i), group=str(i)) for i in range(40)]
        day = report(visits)['test']['day']
        self.assertFalse(day['insufficient_trials'])
        self.assertTrue(day['correlated'])
        for event in day['events'].values():
            self.assertEqual(event['total'], 40)
            self.assertAlmostEqual(event['recall_lower95'], .05 ** (1/40))
        extra = Session('extra', '0', 'test', 'day', '..', (Event('entry', 0),))
        events = report([*visits, extra])['test']['day']['events']
        self.assertEqual(events['entry']['recall'], 40/41)
        self.assertTrue(events['entry']['insufficient_trials'])
        self.assertIsNone(events['entry']['recall_lower95'])
        self.assertGreater(events['dwell']['recall_lower95'], .9)

    def test_pooled_latency_can_hide_slow_exits(self):
        entries = [Session(str(i), str(i), 'test', 'day', 'i', (Event('entry', 0),))
                   for i in range(19)]
        leave = Session('leave', 'extra', 'test', 'day', 'o' + '.' * 10, (Event('exit', 0),))

        def predict(stream):
            if stream == 'i':
                return [Card('entry', 0, 0)], []
            return [Card('exit', 0, 10)], []

        day = report([*entries, leave], predict)['test']['day']
        self.assertEqual(day['p95_latency_s'], 0)
        self.assertEqual(day['events']['entry']['p95_latency_s'], 0)
        self.assertEqual(day['events']['exit']['p95_latency_s'], 10)
        self.assertIsNone(day['events']['dwell']['p95_latency_s'])

    def test_group_time_share_excludes_unknown_seconds(self):
        s = Session('a', 'same', 'test', 'day', '....', ())
        more = replace(s, name='b', observations='..')
        rest = replace(s, name='c', group='other', observations='?.x.')
        result = report([s, more, rest])['test']
        self.assertEqual(result['day']['largest_covered_share'], 6/8)
        self.assertIsNone(result['night']['largest_covered_share'])
        long = replace(s, observations='.' * 108000)
        short = [replace(rest, name=str(i), group=str(i), observations='.') for i in range(29)]
        day = report([long, *short])['test']['day']
        self.assertGreater(day['largest_covered_share'], .999)

    def test_independent_exposure_and_false_cluster(self):
        quiet = Session('long', 'long', 'test', 'day', '.' * 108000, ())
        single = report([quiet])['test']['day']
        self.assertTrue(single['insufficient_exposure'])
        self.assertIsNone(single['false_upper95_per_hour'])
        sessions = [replace(quiet, name=str(i), group=str(i), observations='.' * 3600)
                    for i in range(30)]
        day = report(sessions)['test']['day']
        self.assertFalse(day['insufficient_exposure'])
        self.assertAlmostEqual(day['false_upper95_per_hour'], -math.log(.05)/30)
        blind = replace(sessions[-1], observations='?')
        self.assertEqual(report([*sessions[:-1], blind])['test']['day']['covered_groups'], 29)
        sessions.append(replace(quiet, observations='o' * 8 + '.' * 600000))
        day = report(sessions)['test']['day']
        self.assertEqual(day['counts']['false_other'], 8)
        self.assertTrue(day['correlated'])
        self.assertTrue(day['clustered_false'])
        self.assertIsNone(day['false_upper95_per_hour'])

    def test_equal_issue_order_is_canonical(self):
        trial = Session('ties', 'a', 'test', 'day', 'ioi',
                        (Event('entry', 0), Event('exit', 1), Event('entry', 2)))
        cards = [Card('entry', 2, 2), Card('entry', 0, 2)]
        self.assertEqual(score(trial, cards), score(trial, cards[::-1]))
        self.assertEqual(score(trial, cards)['hit'], 2)

    def test_reference_history_and_censoring(self):
        entry, dwell, leave = Event('entry', 0), Event('dwell', 3), Event('exit', 3)
        for ref in ((entry, Event('entry', 1)), (dwell,), (entry, Event('dwell', 2)),
                    (entry,), (entry, Event('exit', 4)), (leave, Event('exit', 4))):
            with self.assertRaises(ValueError):
                replace(DEMO[0], reference=ref)
        for ref in ((entry, leave), (entry, dwell), (leave,)):
            replace(DEMO[0], reference=ref)
        replace(DEMO[0], observations='i++', reference=(entry,))
        for changes in ({'name': ' visible'}, {'group': 'a '}, {'name': 'a b'}):
            with self.assertRaises(ValueError):
                replace(DEMO[0], **changes)

    def test_sufficient_samples_can_still_fail_targets(self):
        sessions = [Session(str(i), str(i), 'test', 'day', '.' * 3600,
                            (Event('exit', 0),)) for i in range(30)]
        sessions[0] = replace(sessions[0], observations='i' + '.' * 3599)
        day = report(sessions)['test']['day']
        self.assertFalse(day['events']['exit']['insufficient_trials'])
        self.assertEqual(day['events']['exit']['recall_lower95'], 0)
        self.assertFalse(day['insufficient_exposure'])
        self.assertGreater(day['false_upper95_per_hour'], .1)
        self.assertEqual(day['pooled_precision'], 0)
