import datetime as dt
from unittest import TestCase
from unittest.mock import MagicMock

from workflows.execution.paperbroker_sim import discard_test_broker, execution_broker_for, sim_time


class PaperbrokerSimTimeTests(TestCase):
    """`sim_time` is the "go back in time" cursor for a `paperbroker`
    sub-node -- seeded at `start_date`, advancing one candle per Execute
    click, persisted in `run.context_data["_internal"]` (same namespace
    `paper_runner.py` uses for its own bookkeeping) so it survives between
    HTTP requests. NOT backtesting -- no loop, one step per call."""

    def setUp(self):
        # Real dict (not a MagicMock) -- `internal_ns` does a genuine
        # `dict.setdefault`, and `_test_brokers` is a plain module-level
        # dict keyed by `run.pk` -- isolate each test from the others.
        self.run = MagicMock(pk=id(self), context_data={})
        self.addCleanup(discard_test_broker, self.run.pk)

    def test_first_call_seeds_at_midnight_utc_on_start_date(self):
        result = sim_time(self.run, "2024-01-15", "1h")
        self.assertEqual(result, dt.datetime(2024, 1, 15, tzinfo=dt.timezone.utc))

    def test_second_call_advances_by_exactly_one_timeframe_step(self):
        first = sim_time(self.run, "2024-01-15", "1h")
        second = sim_time(self.run, "2024-01-15", "1h")
        self.assertEqual(second - first, dt.timedelta(hours=1))

    def test_third_call_advances_two_steps_total_from_start(self):
        sim_time(self.run, "2024-01-15", "4h")
        sim_time(self.run, "2024-01-15", "4h")
        third = sim_time(self.run, "2024-01-15", "4h")
        self.assertEqual(third, dt.datetime(2024, 1, 15, 8, tzinfo=dt.timezone.utc))

    def test_changing_start_date_resets_the_cursor(self):
        sim_time(self.run, "2024-01-15", "1h")
        sim_time(self.run, "2024-01-15", "1h")  # cursor now at 01:00
        reset = sim_time(self.run, "2024-03-01", "1h")
        self.assertEqual(reset, dt.datetime(2024, 3, 1, tzinfo=dt.timezone.utc))

    def test_changing_start_date_discards_the_persistent_broker(self):
        """A different start date means a different simulated timeline --
        simulated fills/orders from the OLD timeline must not leak in."""
        broker_before = execution_broker_for(self.run, 1000)
        sim_time(self.run, "2024-01-15", "1h")
        sim_time(self.run, "2024-03-01", "1h")  # different date -- reset
        broker_after = execution_broker_for(self.run, 1000)
        self.assertIsNot(broker_before, broker_after)

    def test_same_start_date_does_not_discard_the_persistent_broker(self):
        sim_time(self.run, "2024-01-15", "1h")  # seed the cursor first
        broker_before = execution_broker_for(self.run, 1000)
        sim_time(self.run, "2024-01-15", "1h")  # same date -- no reset
        broker_after = execution_broker_for(self.run, 1000)
        self.assertIs(broker_before, broker_after)


class PaperbrokerExecutionBrokerTests(TestCase):
    def setUp(self):
        self.run_a = MagicMock(pk=id(self) + 1)
        self.run_b = MagicMock(pk=id(self) + 2)
        self.addCleanup(discard_test_broker, self.run_a.pk)
        self.addCleanup(discard_test_broker, self.run_b.pk)

    def test_same_run_returns_the_same_broker_instance(self):
        first = execution_broker_for(self.run_a, 1000)
        second = execution_broker_for(self.run_a, 1000)
        self.assertIs(first, second)

    def test_different_runs_get_different_broker_instances(self):
        broker_a = execution_broker_for(self.run_a, 1000)
        broker_b = execution_broker_for(self.run_b, 1000)
        self.assertIsNot(broker_a, broker_b)

    def test_discard_forces_a_fresh_instance_on_next_call(self):
        first = execution_broker_for(self.run_a, 1000)
        discard_test_broker(self.run_a.pk)
        second = execution_broker_for(self.run_a, 1000)
        self.assertIsNot(first, second)

    def test_discarding_an_unknown_run_id_does_not_raise(self):
        discard_test_broker(999999999)
