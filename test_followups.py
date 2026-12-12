import datetime
import unittest
from unittest.mock import MagicMock

import slack_sdk.errors

import logic
import models
import spreadsheet


def _make_show(**kwargs) -> models.Show:
    defaults = dict(
        date=datetime.date(2026, 7, 8),
        cancelled=False,
        venue=models.Venue.THE_END,
        host="Jane Doe",
        stage_manager="",
        greeter="",
        teams=["Team Apple", "Team Banana"],
        theme="",
        host_cc_contact="Cody",
        guest_cc_contact="Chris",
    )
    defaults.update(kwargs)
    return models.Show(**defaults)


class TestFindDueFollowups(unittest.TestCase):
    def test_show_within_a_week_generates_both_followups(self):
        show = _make_show(date=datetime.date(2026, 7, 8))
        reminders = logic.find_due_followups([show], today=datetime.date(2026, 7, 1))
        self.assertEqual(
            [(r.kind, r.contact) for r in reminders],
            [
                (models.FollowUpKind.HOST, "Cody"),
                (models.FollowUpKind.GUEST_TEAMS, "Chris"),
            ],
        )

    def test_show_more_than_a_week_out_generates_no_followups(self):
        show = _make_show(date=datetime.date(2026, 7, 9))
        reminders = logic.find_due_followups([show], today=datetime.date(2026, 7, 1))
        self.assertEqual(reminders, [])

    def test_cancelled_show_generates_no_followups(self):
        show = _make_show(cancelled=True)
        reminders = logic.find_due_followups([show], today=datetime.date(2026, 7, 7))
        self.assertEqual(reminders, [])

    def test_missing_contact_skips_that_followup(self):
        show = _make_show(host_cc_contact="  ")
        reminders = logic.find_due_followups([show], today=datetime.date(2026, 7, 7))
        self.assertEqual([r.kind for r in reminders], [models.FollowUpKind.GUEST_TEAMS])

    def test_no_guest_teams_skips_only_the_guest_followup(self):
        # Nothing for the guest contact to do when every cast team is ours.
        show = _make_show(teams=["Hot Plunge", "TFI", "Guest Team (Priority)"])
        reminders = logic.find_due_followups([show], today=datetime.date(2026, 7, 7))
        self.assertEqual([r.kind for r in reminders], [models.FollowUpKind.HOST])

    def test_house_teams_alongside_a_guest_still_generate_the_followup(self):
        show = _make_show(teams=["Hot Plunge", "TFI", "Basement Doctors"])
        reminders = logic.find_due_followups([show], today=datetime.date(2026, 7, 7))
        self.assertEqual(
            [r.kind for r in reminders],
            [models.FollowUpKind.HOST, models.FollowUpKind.GUEST_TEAMS],
        )


class TestFindMissingCcContacts(unittest.TestCase):
    TODAY = datetime.date(2026, 7, 1)

    def test_both_contacts_blank_alerts_on_both(self):
        show = _make_show(
            date=datetime.date(2026, 7, 8), host_cc_contact="", guest_cc_contact=""
        )
        alerts = logic.find_missing_cc_contacts([show], today=self.TODAY)
        self.assertEqual(
            [a.role for a in alerts],
            [models.Role.HOST_CC_CONTACT, models.Role.GUEST_CC_CONTACT],
        )

    def test_alert_is_addressed_to_the_casting_committee(self):
        show = _make_show(date=datetime.date(2026, 7, 8), host_cc_contact="")
        alert = logic.find_missing_cc_contacts([show], today=self.TODAY)[0]
        self.assertEqual(alert.responsible_party, logic.CASTING_COMMITTEE_CHANNEL)
        self.assertEqual(alert.deadline, datetime.date(2026, 6, 24))

    def test_assigned_contacts_generate_no_alerts(self):
        show = _make_show(date=datetime.date(2026, 7, 8))
        self.assertEqual(logic.find_missing_cc_contacts([show], today=self.TODAY), [])

    def test_whitespace_only_contact_counts_as_missing(self):
        show = _make_show(date=datetime.date(2026, 7, 8), guest_cc_contact="   ")
        alerts = logic.find_missing_cc_contacts([show], today=self.TODAY)
        self.assertEqual([a.role for a in alerts], [models.Role.GUEST_CC_CONTACT])

    def test_show_beyond_the_lead_time_is_not_alerted_yet(self):
        show = _make_show(
            date=datetime.date(2026, 7, 16), host_cc_contact="", guest_cc_contact=""
        )
        self.assertEqual(logic.find_missing_cc_contacts([show], today=self.TODAY), [])

    def test_show_exactly_at_the_lead_time_is_alerted(self):
        show = _make_show(
            date=datetime.date(2026, 7, 15), host_cc_contact="", guest_cc_contact=""
        )
        self.assertEqual(
            len(logic.find_missing_cc_contacts([show], today=self.TODAY)), 2
        )

    def test_alert_persists_inside_the_followup_window(self):
        # The follow-up itself is already due, so the gap must still be loud.
        show = _make_show(
            date=datetime.date(2026, 7, 3), host_cc_contact="", guest_cc_contact=""
        )
        self.assertEqual(
            len(logic.find_missing_cc_contacts([show], today=self.TODAY)), 2
        )

    def test_cancelled_show_generates_no_alerts(self):
        show = _make_show(
            date=datetime.date(2026, 7, 8),
            cancelled=True,
            host_cc_contact="",
            guest_cc_contact="",
        )
        self.assertEqual(logic.find_missing_cc_contacts([show], today=self.TODAY), [])

    def test_alert_message_names_the_missing_role_and_show(self):
        show = _make_show(date=datetime.date(2026, 7, 8), host_cc_contact="")
        alerts = logic.find_missing_cc_contacts([show], today=self.TODAY)
        message = models.format_alerts(alerts)
        self.assertIn("Host CC Contact", message)
        self.assertIn("July 08, 2026", message)
        self.assertIn("June 24, 2026", message)

    def test_cc_contact_rule_does_not_crash_unfilled_role_scan(self):
        # Nothing should add these to the Alert Configs tab, but a stray row
        # must not take the whole run down.
        rule = models.CastingRule(
            role=models.Role.HOST_CC_CONTACT,
            venues=[models.Venue.THE_END],
            responsible_party="#casting-committee",
            deadline=datetime.timedelta(days=30),
        )
        show = _make_show(date=datetime.date(2026, 7, 8), host_cc_contact="")
        self.assertEqual(logic.find_unfilled_roles([show], [rule]), [])


class TestFollowupFormatting(unittest.TestCase):
    def test_host_reminder_without_theme(self):
        reminder = models.FollowUpReminder(
            show=_make_show(theme=""),
            kind=models.FollowUpKind.HOST,
            contact="Cody",
        )
        result = models.format_followup_reminder(reminder, "<@U123>")
        self.assertIn("<@U123>", result)
        self.assertIn("Laughayette", result)
        self.assertIn("Jane Doe", result)
        self.assertIn("Host CC Contact", result)
        self.assertIn("Slack channel", result)
        self.assertNotIn("theme", result.lower())
        self.assertIn(":+1:", result)
        self.assertIn("Greg Edelston", result)

    def test_host_reminder_with_theme(self):
        reminder = models.FollowUpReminder(
            show=_make_show(theme="Pirates"),
            kind=models.FollowUpKind.HOST,
            contact="Cody",
        )
        result = models.format_followup_reminder(reminder, "<@U123>")
        self.assertIn("*Pirates*", result)
        self.assertIn("main ambassador", result)

    def test_guest_teams_reminder_laughayette(self):
        reminder = models.FollowUpReminder(
            show=_make_show(venue=models.Venue.THE_END),
            kind=models.FollowUpKind.GUEST_TEAMS,
            contact="Chris",
        )
        result = models.format_followup_reminder(reminder, "<@U456>")
        self.assertIn("<@U456>", result)
        self.assertIn("Guest Team CC Contact", result)
        self.assertIn("The End in Lafayette", result)
        self.assertIn("Team Apple, Team Banana", result)
        self.assertIn("6:55", result)
        self.assertIn("8:00", result)
        self.assertIn("social media handles", result)
        self.assertIn("promotional materials", result)
        self.assertIn(":+1:", result)
        self.assertIn("Greg Edelston", result)

    def test_guest_teams_reminder_improvarama(self):
        reminder = models.FollowUpReminder(
            show=_make_show(venue=models.Venue.LOUISVILLE_UNDERGROUND),
            kind=models.FollowUpKind.GUEST_TEAMS,
            contact="Chris",
        )
        result = models.format_followup_reminder(reminder, "<@U456>")
        self.assertIn("Improvarama", result)
        self.assertIn("the Louisville Underground", result)

    def test_guest_teams_reminder_omits_house_teams(self):
        # Regression: the reminder used to list every cast team, so house
        # teams got described to the contact as guest teams to reach out to.
        reminder = models.FollowUpReminder(
            show=_make_show(
                teams=["Hot Plunge", "Life's a Bit", "Basement Doctors"],
            ),
            kind=models.FollowUpKind.GUEST_TEAMS,
            contact="Chris",
        )
        result = models.format_followup_reminder(reminder, "<@U456>")
        self.assertIn("guest teams (Life's a Bit, Basement Doctors)", result)
        self.assertNotIn("Hot Plunge", result)


class TestDispatchFollowups(unittest.TestCase):
    def setUp(self):
        self.show = _make_show()
        self.host_reminder = models.FollowUpReminder(
            show=self.show, kind=models.FollowUpKind.HOST, contact="Cody"
        )
        self.guest_reminder = models.FollowUpReminder(
            show=self.show, kind=models.FollowUpKind.GUEST_TEAMS, contact="Chris"
        )
        self.slack_client = MagicMock()
        self.slack_client.get_channel_id_by_name.return_value = "C123"
        self.slack_client.get_user_id_by_name.return_value = "U999"

    def _reminder_message(self, reminder, reactions=None, ts="1000.0"):
        message = {
            "ts": ts,
            "metadata": models.followup_metadata(reminder),
        }
        if reactions:
            message["reactions"] = reactions
        return message

    def test_posts_reminders_with_metadata(self):
        self.slack_client.fetch_channel_messages.return_value = []
        logic.dispatch_followups(
            [self.host_reminder, self.guest_reminder], self.slack_client
        )
        self.assertEqual(self.slack_client.post_message.call_count, 2)
        _, kwargs = self.slack_client.post_message.call_args_list[0]
        self.assertEqual(kwargs["conversation_id"], "C123")
        self.assertEqual(
            kwargs["metadata"], models.followup_metadata(self.host_reminder)
        )

    def test_acknowledged_reminder_is_skipped(self):
        self.slack_client.fetch_channel_messages.return_value = [
            self._reminder_message(
                self.host_reminder,
                reactions=[{"name": "+1", "users": ["U999"], "count": 1}],
            )
        ]
        logic.dispatch_followups(
            [self.host_reminder, self.guest_reminder], self.slack_client
        )
        self.assertEqual(self.slack_client.post_message.call_count, 1)
        _, kwargs = self.slack_client.post_message.call_args
        self.assertEqual(
            kwargs["metadata"], models.followup_metadata(self.guest_reminder)
        )

    def test_skin_tone_thumbsup_counts_as_ack(self):
        self.slack_client.fetch_channel_messages.return_value = [
            self._reminder_message(
                self.host_reminder,
                reactions=[{"name": "+1::skin-tone-3", "users": ["U9"], "count": 1}],
            )
        ]
        logic.dispatch_followups([self.host_reminder], self.slack_client)
        self.slack_client.post_message.assert_not_called()

    def test_other_reaction_does_not_count_as_ack(self):
        self.slack_client.fetch_channel_messages.return_value = [
            self._reminder_message(
                self.host_reminder,
                reactions=[{"name": "eyes", "users": ["U9"], "count": 1}],
            )
        ]
        logic.dispatch_followups([self.host_reminder], self.slack_client)
        self.assertEqual(self.slack_client.post_message.call_count, 1)

    def test_reminder_already_posted_today_is_skipped(self):
        now_ts = str(datetime.datetime.now(logic.LOCAL_TIMEZONE).timestamp())
        self.slack_client.fetch_channel_messages.return_value = [
            self._reminder_message(self.host_reminder, ts=now_ts)
        ]
        logic.dispatch_followups([self.host_reminder], self.slack_client)
        self.slack_client.post_message.assert_not_called()

    def test_reminder_posted_yesterday_is_reposted(self):
        yesterday = datetime.datetime.now(logic.LOCAL_TIMEZONE) - datetime.timedelta(
            days=1
        )
        self.slack_client.fetch_channel_messages.return_value = [
            self._reminder_message(self.host_reminder, ts=str(yesterday.timestamp()))
        ]
        logic.dispatch_followups([self.host_reminder], self.slack_client)
        self.assertEqual(self.slack_client.post_message.call_count, 1)

    def test_missing_scope_is_nonfatal(self):
        response = MagicMock()
        response.__getitem__.side_effect = {"error": "missing_scope"}.__getitem__
        self.slack_client.get_channel_id_by_name.side_effect = (
            slack_sdk.errors.SlackApiError("missing_scope", response)
        )
        logic.dispatch_followups([self.host_reminder], self.slack_client)
        self.slack_client.post_message.assert_not_called()

    def test_channel_not_found_is_nonfatal(self):
        self.slack_client.get_channel_id_by_name.side_effect = ValueError(
            "No Slack channel found with name '#casting-committee'"
        )
        logic.dispatch_followups([self.host_reminder], self.slack_client)
        self.slack_client.post_message.assert_not_called()

    def test_unknown_contact_falls_back_to_bold_name(self):
        self.slack_client.fetch_channel_messages.return_value = []
        self.slack_client.get_user_id_by_name.return_value = ""
        reminder = models.FollowUpReminder(
            show=self.show, kind=models.FollowUpKind.HOST, contact="Zelda"
        )
        logic.dispatch_followups([reminder], self.slack_client)
        _, kwargs = self.slack_client.post_message.call_args
        self.assertIn("*Zelda*", kwargs["message"])

    def test_short_contact_name_maps_to_full_slack_name(self):
        self.slack_client.fetch_channel_messages.return_value = []
        logic.dispatch_followups(
            [self.host_reminder, self.guest_reminder], self.slack_client
        )
        self.slack_client.get_user_id_by_name.assert_any_call(
            "Cody Esser", allow_none=True
        )
        self.slack_client.get_user_id_by_name.assert_any_call(
            "Chris Anderson", allow_none=True
        )


class TestCleanupStaleMessages(unittest.TestCase):
    """The daily sweep that keeps #casting-committee readable."""

    TODAY = datetime.date(2026, 7, 1)

    def setUp(self):
        self.show = _make_show(date=datetime.date(2026, 7, 8))
        self.host_reminder = models.FollowUpReminder(
            show=self.show, kind=models.FollowUpKind.HOST, contact="Cody"
        )
        self.slack_client = MagicMock()
        self.slack_client.get_channel_id_by_name.return_value = "C123"

    def _reminder_message(self, reminder, ts, reactions=None, text="the reminder"):
        message = {
            "ts": ts,
            "text": text,
            "metadata": models.followup_metadata(reminder),
        }
        if reactions:
            message["reactions"] = reactions
        return message

    def _alert_message(self, show_dates, ts, text="the alert"):
        return {
            "ts": ts,
            "text": text,
            "metadata": {
                "event_type": models.CASTING_ALERT_EVENT_TYPE,
                "event_payload": {"show_dates": ",".join(show_dates)},
            },
        }

    def _cleanup(self, messages, today=None):
        self.slack_client.fetch_channel_messages.return_value = messages
        logic.cleanup_stale_messages(self.slack_client, today or self.TODAY)
        return self.slack_client.update_message.call_args_list

    def test_newest_unacknowledged_reminder_is_left_alone(self):
        calls = self._cleanup([self._reminder_message(self.host_reminder, "1000.0")])
        self.assertEqual(calls, [])

    def test_older_repeat_is_replaced_and_newest_kept(self):
        calls = self._cleanup(
            [
                self._reminder_message(self.host_reminder, "1000.0"),
                self._reminder_message(self.host_reminder, "2000.0"),
            ]
        )
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0].kwargs["timestamp"], "1000.0")
        self.assertIn("superseded", calls[0].kwargs["message"])

    def test_acknowledged_followup_retires_the_whole_group(self):
        # The :+1: lands on whichever repeat the contact happened to see, so
        # it retires the newest reminder too, not just the one it is on.
        calls = self._cleanup(
            [
                self._reminder_message(
                    self.host_reminder,
                    "1000.0",
                    reactions=[{"name": "+1", "users": ["U9"], "count": 1}],
                ),
                self._reminder_message(self.host_reminder, "2000.0"),
            ]
        )
        self.assertEqual(
            sorted(c.kwargs["timestamp"] for c in calls), ["1000.0", "2000.0"]
        )
        self.assertIn("done", calls[0].kwargs["message"])

    def test_past_show_reminder_is_replaced(self):
        calls = self._cleanup(
            [self._reminder_message(self.host_reminder, "1000.0")],
            today=datetime.date(2026, 7, 9),
        )
        self.assertEqual(len(calls), 1)
        self.assertIn("already happened", calls[0].kwargs["message"])

    def test_replacement_names_the_show_and_the_kind(self):
        calls = self._cleanup(
            [
                self._reminder_message(self.host_reminder, "1000.0"),
                self._reminder_message(self.host_reminder, "2000.0"),
            ]
        )
        message = calls[0].kwargs["message"]
        self.assertIn("Host follow-up reminder", message)
        self.assertIn("Jul 8", message)

    def test_metadata_is_preserved_so_the_bot_still_knows_its_own_message(self):
        # The edit must not cost the bot the metadata it uses to find prior
        # reminders, or it would start nagging about acknowledged follow-ups.
        calls = self._cleanup(
            [
                self._reminder_message(self.host_reminder, "1000.0"),
                self._reminder_message(self.host_reminder, "2000.0"),
            ]
        )
        self.assertEqual(
            calls[0].kwargs["metadata"], models.followup_metadata(self.host_reminder)
        )

    def test_already_tidied_message_is_not_edited_again(self):
        tombstone = models.format_tombstone("Whatever", "some reason")
        calls = self._cleanup(
            [
                self._reminder_message(self.host_reminder, "1000.0", text=tombstone),
                self._reminder_message(self.host_reminder, "2000.0"),
            ]
        )
        self.assertEqual(calls, [])

    def test_messages_from_humans_are_untouched(self):
        calls = self._cleanup(
            [
                {"ts": "1000.0", "text": "hey has anyone seen my keys"},
                {"ts": "2000.0", "text": "in the green room", "metadata": {}},
            ]
        )
        self.assertEqual(calls, [])

    def test_superseded_casting_alert_is_replaced(self):
        calls = self._cleanup(
            [
                self._alert_message(["2026-07-08"], "1000.0"),
                self._alert_message(["2026-07-08", "2026-07-15"], "2000.0"),
            ]
        )
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0].kwargs["timestamp"], "1000.0")
        self.assertIn("replaced by a newer alert", calls[0].kwargs["message"])

    def test_latest_casting_alert_survives_until_its_shows_pass(self):
        messages = [self._alert_message(["2026-07-08"], "1000.0")]
        self.assertEqual(self._cleanup(messages), [])

    def test_casting_alert_for_past_shows_only_is_replaced(self):
        calls = self._cleanup(
            [self._alert_message(["2026-06-24", "2026-06-30"], "1000.0")]
        )
        self.assertEqual(len(calls), 1)
        self.assertIn("Jun 24, Jun 30 shows", calls[0].kwargs["message"])

    def test_casting_alert_with_one_upcoming_show_survives(self):
        messages = [self._alert_message(["2026-06-24", "2026-07-08"], "1000.0")]
        self.assertEqual(self._cleanup(messages), [])

    def test_failed_edit_does_not_stop_the_sweep(self):
        response = MagicMock()
        response.__getitem__.side_effect = {"error": "message_not_found"}.__getitem__
        self.slack_client.update_message.side_effect = [
            slack_sdk.errors.SlackApiError("nope", response),
            None,
        ]
        calls = self._cleanup(
            [
                self._reminder_message(self.host_reminder, "1000.0"),
                self._reminder_message(self.host_reminder, "2000.0"),
                self._alert_message(["2026-06-24"], "3000.0"),
            ]
        )
        self.assertEqual(len(calls), 2)

    def test_missing_scope_is_nonfatal(self):
        response = MagicMock()
        response.__getitem__.side_effect = {"error": "missing_scope"}.__getitem__
        self.slack_client.get_channel_id_by_name.side_effect = (
            slack_sdk.errors.SlackApiError("missing_scope", response)
        )
        logic.cleanup_stale_messages(self.slack_client, self.TODAY)
        self.slack_client.update_message.assert_not_called()

    def test_channel_not_found_is_nonfatal(self):
        self.slack_client.get_channel_id_by_name.side_effect = ValueError("nope")
        logic.cleanup_stale_messages(self.slack_client, self.TODAY)
        self.slack_client.update_message.assert_not_called()

    def test_tidied_reminder_still_counts_as_acknowledged(self):
        # The reason these are edited rather than deleted: dispatch_followups
        # reads the reaction off the tidied message and stays quiet.
        acked = self._reminder_message(
            self.host_reminder,
            "1000.0",
            reactions=[{"name": "+1", "users": ["U9"], "count": 1}],
            text=models.format_tombstone("Host follow-up reminder", "done"),
        )
        self.slack_client.fetch_channel_messages.return_value = [acked]
        logic.dispatch_followups([self.host_reminder], self.slack_client)
        self.slack_client.post_message.assert_not_called()


class TestChannelAlertMetadata(unittest.TestCase):
    def test_channel_alert_is_tagged_for_later_cleanup(self):
        alert = models.CastingAlert(
            show=_make_show(date=datetime.date(2026, 7, 8), host_cc_contact=""),
            role=models.Role.HOST_CC_CONTACT,
            responsible_party=logic.CASTING_COMMITTEE_CHANNEL,
            deadline=datetime.date(2026, 6, 24),
        )
        slack_client = MagicMock()
        logic.dispatch_alerts([alert], slack_client)
        _, kwargs = slack_client.post_message.call_args
        self.assertEqual(
            kwargs["metadata"]["event_type"], models.CASTING_ALERT_EVENT_TYPE
        )
        self.assertEqual(
            kwargs["metadata"]["event_payload"]["show_dates"], "2026-07-08"
        )


class TestParseShowsNewColumns(unittest.TestCase):
    HEADER = [
        "Date",
        "Cancelled?",
        "Venue",
        "Host",
        "Stage Manager",
        "Greeter",
        "Team Order",
    ]

    def test_parse_shows_without_new_columns(self):
        rows = [
            self.HEADER,
            ["2099-01-01", "FALSE", "The End", "Jane", "Sam", "Gil", "A\nB"],
        ]
        shows = spreadsheet.parse_shows(rows)
        self.assertEqual(len(shows), 1)
        self.assertEqual(shows[0].theme, "")
        self.assertEqual(shows[0].host_cc_contact, "")
        self.assertEqual(shows[0].guest_cc_contact, "")

    def test_parse_shows_with_new_columns(self):
        header = self.HEADER + ["Theme", "Host CC Contact", "Guest Team CC Contact"]
        rows = [
            header,
            [
                "2099-01-01",
                "FALSE",
                "The End",
                "Jane",
                "Sam",
                "Gil",
                "A\nB",
                "Pirates",
                "Cody",
                "Chris",
            ],
        ]
        shows = spreadsheet.parse_shows(rows)
        self.assertEqual(len(shows), 1)
        self.assertEqual(shows[0].theme, "Pirates")
        self.assertEqual(shows[0].host_cc_contact, "Cody")
        self.assertEqual(shows[0].guest_cc_contact, "Chris")


if __name__ == "__main__":
    unittest.main()
