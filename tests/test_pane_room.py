"""What the window takes of the screen for its side pane, gives back and saves (`window_state.PaneRoom`, WP-412)."""
import unittest

from src.window_state import PANE_WIDTH, PaneRoom

FAR = 10_000


class PaneRoomTests(unittest.TestCase):
    def setUp(self):
        self.room = PaneRoom()

    def opened(self, width=900, most=FAR):
        asked = self.room.opened(width, PANE_WIDTH, most)
        self.room.settled(asked)
        return asked

    def test_opened_and_closed_ten_times_the_width_and_the_one_saved_stay(self):
        for _time in range(10):
            self.assertEqual(self.opened(), 1580)
            self.assertEqual(self.room.without(1580), 900)
            self.assertEqual(self.room.closed(1580, True), 900)
            self.assertEqual(self.room.without(900), 900)
            self.room.settled(900)

    def test_what_a_hand_widened_stays_and_a_narrowed_window_is_given_back_down_to_where_it_was(self):
        self.opened()
        for width, left in ((1900, 1220), (1580, 900), (1500, 900), (900, 900), (850, 850)):
            self.room.resized()
            self.assertEqual(self.room.without(width), left)
        self.assertEqual(self.room.closed(1900, True), 1220)
        self.room.settled(1220)
        self.assertEqual(self.room.without(1220), 1220)

    def test_only_what_the_screen_has_is_taken_and_given_back(self):
        self.assertEqual(self.opened(most=1366), 1366)
        self.assertEqual(self.room.closed(1366, True), 900)
        self.room.settled(900)
        self.assertEqual(self.opened(most=900), 900)
        self.assertEqual(self.room.closed(900, True), 900)
        self.assertEqual(self.opened(width=2000, most=1366), 2000)  # wider than the screen it was measured on

    def test_a_window_given_less_than_it_asked_for_gives_back_that_alone(self):
        self.room.opened(900, PANE_WIDTH, FAR)
        self.room.settled(1200)
        self.assertEqual(self.room.closed(1200, True), 900)
        self.room.settled(900)
        self.room.opened(900, PANE_WIDTH, FAR)
        self.room.settled(900)  # refused
        self.assertEqual(self.room.closed(900, True), 900)

    def test_what_a_window_could_not_give_back_is_not_saved_nor_taken_twice(self):
        self.opened()
        self.assertEqual(self.room.closed(1580, True), 900)
        self.room.settled(1385)  # its content needs as much
        self.assertEqual(self.room.without(1385), 900)
        self.assertEqual(self.opened(width=1385), 1580)
        self.assertEqual(self.room.closed(1580, True), 900)
        self.room.settled(1385)
        self.room.resized()  # by hand, since: the width is the person's
        self.assertEqual(self.room.without(1300), 1300)

    def test_closed_while_maximized_it_is_owed_until_the_window_is_free(self):
        self.opened()
        self.assertEqual(self.room.closed(1580, False), 1580)
        self.room.resized()
        self.assertTrue(self.room.owes)
        self.assertEqual(self.room.without(1580), 900)
        self.assertEqual(self.room.closed(1580, True), 900)
        self.assertFalse(self.room.owes)

    def test_opened_and_closed_before_the_desktop_answered(self):
        self.assertEqual(self.room.opened(900, PANE_WIDTH, FAR), 1580)
        self.assertEqual(self.room.closed(1580, True), 900)
        self.assertEqual(self.room.opened(900, PANE_WIDTH, FAR), 1580)
        self.assertEqual(self.room.without(1580), 900)


if __name__ == '__main__':
    unittest.main()
