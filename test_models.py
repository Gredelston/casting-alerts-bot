import datetime
import unittest

import models


class TestModels(unittest.TestCase):
    def test_show_is_past(self):
        show = models.Show(
            date=datetime.date.today() - datetime.timedelta(days=1),
            cancelled=False,
            venue=models.Venue.LOUISVILLE_UNDERGROUND,
            host="",
            stage_manager="",
            greeter="",
            teams=[],
        )
        self.assertTrue(show.is_past())

        show.date = datetime.date.today()
        self.assertFalse(show.is_past())

        show.date = datetime.date.today() + datetime.timedelta(days=1)
        self.assertFalse(show.is_past())

    def test_is_placeholder_team(self):
        placeholders = [
            "",
            "  ",
            "Guest Team",
            "guest team (priority)",
            "Guest Team (Backup)",
            "Guest Team 2",
            "TBD",
            "TBA",
            "tbd (maybe The Nords?)",
            "?",
            "???",
            "Open",
            "Open Slot",
            "Placeholder",
        ]
        for label in placeholders:
            with self.subTest(label=label):
                self.assertTrue(models.is_placeholder_team(label))

        real_teams = [
            "The Nords",
            "Stranger Danger",
            "Guest Team Alpha Squad",  # A real name that merely starts with the phrase
            "Open Mic Knights",
        ]
        for name in real_teams:
            with self.subTest(name=name):
                self.assertFalse(models.is_placeholder_team(name))

    def test_real_teams_excludes_placeholders(self):
        show = models.Show(
            date=datetime.date.today(),
            cancelled=False,
            venue=models.Venue.THE_END,
            host="",
            stage_manager="",
            greeter="",
            teams=[
                "The Nords",
                "Guest Team (Priority)",
                " Stranger Danger ",
                "TBD",
                "",
            ],
        )
        self.assertEqual(show.real_teams(), ["The Nords", "Stranger Danger"])

    def test_is_house_team(self):
        # Spellings and former names the casting sheet has actually used.
        house_teams = [
            "Hot Plunge",
            "hot plunge",
            "Hot Plunge?",
            "  Hot Plunge  ",
            "Trust Fall Incident",
            "Trust Fall Incident (fka Only Ankles)",
            "TFI",
            "Only Ankles",
            "Budget Cuts",
            "budget cuts",
            "Budget Cuts (fka Shoulder Season)",
            "Shoulder Season",
            "Greg's Team",
            "Greg’s Team",  # curly apostrophe
            "Gregs Team",
            "Short Shorts",
            "short shorts",
            # Disbanded house teams, and the spellings the sheet used for them.
            "Welcome to the Dojo",
            "Dojo",
            "Yoko Chronos",
            "High Brow Fartz",
            "Highbrow Fartz",
        ]
        for name in house_teams:
            with self.subTest(name=name):
                self.assertTrue(models.is_house_team(name))

        guest_teams = [
            "Life's a Bit",
            "Basement Doctors",
            "Mouse Couch",
            "Hot Nap",
            "Vision Board",
            "Hot Plunge Revival",  # A distinct name that merely starts the same
        ]
        for name in guest_teams:
            with self.subTest(name=name):
                self.assertFalse(models.is_house_team(name))

    def test_guest_teams_excludes_house_teams_and_placeholders(self):
        show = models.Show(
            date=datetime.date.today(),
            cancelled=False,
            venue=models.Venue.LOUISVILLE_UNDERGROUND,
            host="",
            stage_manager="",
            greeter="",
            teams=[
                "Hot Plunge",
                "Life's a Bit",
                "Basement Doctors",
                "Trust Fall Incident (fka Only Ankles)",
                "Guest Team (Priority)",
            ],
        )
        self.assertEqual(show.guest_teams(), ["Life's a Bit", "Basement Doctors"])

    def test_guest_teams_is_empty_when_only_house_teams_are_cast(self):
        show = models.Show(
            date=datetime.date.today(),
            cancelled=False,
            venue=models.Venue.LOUISVILLE_UNDERGROUND,
            host="",
            stage_manager="",
            greeter="",
            teams=["Greg's Team", "TFI", "Guest Team"],
        )
        self.assertEqual(show.real_teams(), ["Greg's Team", "TFI"])
        self.assertEqual(show.guest_teams(), [])


if __name__ == "__main__":
    unittest.main()
