#!/usr/bin/env python3

"""
Core data structures and domain models for the Casting Alerts Bot.

This module defines the classes, enums, and exceptions used to represent
the fundamental concepts of the application, including improv shows, venues,
casting rules, and triggered alerts. It is designed to be free of external
API dependencies.
"""

import dataclasses
import datetime
import enum
import logging
import re

logger = logging.getLogger(__name__)

# Labels in the Team Order column that mark a slot still needing a real team
# (e.g. "Guest Team (Priority)", "TBD"), optionally followed by a number.
# Parenthetical qualifiers are stripped before matching.
_TEAM_PLACEHOLDER_RE = re.compile(
    r"(guest team|open slot|open|placeholder|tba|tbd|\?+)(\s+\d+)?",
    re.IGNORECASE,
)


def is_placeholder_team(team: str) -> bool:
    """Check whether a Team Order entry is a placeholder rather than a team.

    Args:
        team: One line from the spreadsheet's Team Order cell.

    Returns:
        True if the entry is blank or a placeholder label like
        "Guest Team (Priority)" or "TBD", False if it names a real team.
    """
    base = re.sub(r"\([^)]*\)", " ", team)
    base = " ".join(base.split())
    if not base:
        return True
    return _TEAM_PLACEHOLDER_RE.fullmatch(base) is not None


# Apostrophes sit inside a word, so they are deleted outright: that way
# "Greg's Team", "Greg’s Team" and "Gregs Team" all compare equal. Any other
# punctuation separates words and becomes a space, which also absorbs the
# stray "?" in sheet entries like "Hot Plunge?".
_TEAM_NAME_APOSTROPHE_RE = re.compile(r"['‘’]")
_TEAM_NAME_PUNCTUATION_RE = re.compile(r"[^a-z0-9 ]")


def _normalize_team_name(team: str) -> str:
    """Reduce a team name to a form suitable for comparing names.

    Parenthetical qualifiers are dropped, so "Trust Fall Incident (fka Only
    Ankles)" compares equal to "Trust Fall Incident". Case, punctuation, and
    extra whitespace are all folded away.

    Args:
        team: A team name, typically one line of a Team Order cell.

    Returns:
        The normalized name, e.g. "gregs team" for "Greg's Team".
    """
    base = re.sub(r"\([^)]*\)", " ", team).casefold()
    base = _TEAM_NAME_APOSTROPHE_RE.sub("", base)
    base = _TEAM_NAME_PUNCTUATION_RE.sub(" ", base)
    return " ".join(base.split())


# Improv Boulder's own house teams, mapped to the spellings and former names
# the casting sheet has actually used for them. House teams share the Team
# Order cell with booked guest teams, but the Guest Team CC Contact only ever
# reaches out to the guests, so these must be filtered out of that reminder.
#
# "Only Ankles" is Trust Fall Incident's former name; the team has not gone by
# it in a long time, but it appears on its own in older rows. Budget Cuts was
# renamed from "Shoulder Season" (Oct 2026), whose working name "Greg's Team"
# is still on the sheet; all three are the same team. Names are matched after
# normalization, so casing, punctuation, and "(fka ...)" notes don't matter.
HOUSE_TEAM_ALIASES = {
    "Hot Plunge": ["Hot Plunge"],
    "Trust Fall Incident": ["Trust Fall Incident", "TFI", "Only Ankles"],
    "Budget Cuts": ["Budget Cuts", "Shoulder Season", "Greg's Team"],
    "Short Shorts": ["Short Shorts"],
}

# House teams that have since disbanded. They appear only on past shows, which
# the bot never reads, so listing them changes no behavior today. They are kept
# because they were ours: a rescheduled or backfilled row must not resurrect
# the bug, and the older sheet entries stay decipherable to whoever reads this
# next. "Welcome to the Dojo" was previously named "Yoko Chronos".
FORMER_HOUSE_TEAM_ALIASES = {
    "Welcome to the Dojo": ["Welcome to the Dojo", "Dojo", "Yoko Chronos"],
    "High Brow Fartz": ["High Brow Fartz", "Highbrow Fartz"],
}

_HOUSE_TEAM_NAMES = {
    _normalize_team_name(alias)
    for aliases in (
        *HOUSE_TEAM_ALIASES.values(),
        *FORMER_HOUSE_TEAM_ALIASES.values(),
    )
    for alias in aliases
}


def is_house_team(team: str) -> bool:
    """Check whether a Team Order entry names one of our own house teams.

    Args:
        team: One line from the spreadsheet's Team Order cell.

    Returns:
        True if the entry names an Improv Boulder house team (under any of
        the aliases in HOUSE_TEAM_ALIASES), False otherwise.
    """
    return _normalize_team_name(team) in _HOUSE_TEAM_NAMES


class Venue(enum.StrEnum):
    """Venues where improv shows are performed."""

    LOUISVILLE_UNDERGROUND = "Louisville Underground"
    FULL_CYCLE = "Full Cycle"
    THE_END = "The End"


@dataclasses.dataclass
class Show:
    """Represents a scheduled improv show and its casting details.

    Attributes:
        date: The scheduled date of the show.
        cancelled: Whether the show has been officially cancelled.
        venue: The venue where the show will take place.
        host: The assigned host for the show.
        stage_manager: The assigned stage manager.
        greeter: The assigned greeter/door person.
        teams: The Team Order cell's lines, which may mix real team names
            with placeholder labels like "Guest Team (Priority)"; use
            real_teams() for just the booked teams, or guest_teams() to
            further exclude our own house teams.
        theme: The show's theme, if any.
        host_cc_contact: The casting committee member responsible for
            following up with the host before the show.
        guest_cc_contact: The casting committee member responsible for
            following up with the guest teams before the show.
    """

    date: datetime.date
    cancelled: bool
    venue: Venue
    host: str
    stage_manager: str
    greeter: str
    teams: list[str]
    theme: str = ""
    host_cc_contact: str = ""
    guest_cc_contact: str = ""

    def is_past(self) -> bool:
        """Check whether a show occurred in the past.

        Returns:
            True if the show's date is strictly before today, False otherwise.
        """
        return self.date < datetime.date.today()

    def real_teams(self) -> list[str]:
        """Return the actually-booked teams, excluding placeholder labels.

        The Team Order cell often holds placeholder lines like
        "Guest Team (Priority)" for slots that still need casting; those
        must not count as cast teams.

        Returns:
            The stripped names of the real teams scheduled to perform.
        """
        return [t.strip() for t in self.teams if not is_placeholder_team(t)]

    def guest_teams(self) -> list[str]:
        """Return the booked teams that are visiting rather than our own.

        The Team Order cell mixes our house teams in with the guest teams, but
        the Guest Team CC Contact only follows up with the guests, so house
        teams must not be listed as ones to reach out to.

        Returns:
            The stripped names of the real, non-house teams scheduled to
            perform.
        """
        return [t for t in self.real_teams() if not is_house_team(t)]


SHOW_BRANDS = {
    Venue.THE_END: "Laughayette",
    Venue.LOUISVILLE_UNDERGROUND: "Improvarama",
}

VENUE_DIRECTIONS = {
    Venue.THE_END: "The End in Lafayette",
    Venue.LOUISVILLE_UNDERGROUND: "the Louisville Underground",
}


class Role(enum.StrEnum):
    """Different roles need to be cast for each show."""

    TEAMS = "Teams"
    HOST = "Host"
    STAGE_MANAGER = "Stage Manager"
    GREETER = "Greeter"
    # These two are assignments on the casting sheet rather than deadlines from
    # the Alert Configs tab, so they are alerted on by
    # logic.find_missing_cc_contacts instead of by a CastingRule.
    HOST_CC_CONTACT = "Host CC Contact"
    GUEST_CC_CONTACT = "Guest Team CC Contact"


@dataclasses.dataclass
class CastingRule:
    """An expectation of who should cast which role, and by when.

    Attributes:
        role: The specific casting role this rule applies to.
        venues: A list of venues where this rule is applicable.
        responsible_party: The name of the person or group responsible for
            ensuring the role is cast.
        deadline: The time duration before the show date by which the role
            must be cast.
    """

    role: Role
    venues: list[Venue]
    responsible_party: str
    deadline: str


class ShowParsingError(ValueError):
    """Raised when show data cannot be parsed from the casting spreadsheet."""


@dataclasses.dataclass
class CastingAlert:
    """Instance of a role that should have been cast by a deadline, but has not.

    Attributes:
        show: The specific show that is missing a casted role.
        role: The role that remains unfilled.
        responsible_party: The person or group responsible for casting the role.
        deadline: The date by which the role was supposed to be cast.
    """

    show: Show
    role: Role
    responsible_party: str
    deadline: datetime.datetime


class FollowUpKind(enum.StrEnum):
    """The kinds of pre-show follow-ups a casting committee member performs."""

    HOST = "host"
    GUEST_TEAMS = "guest_teams"


# How each follow-up kind is described in prose, e.g. when a spent reminder is
# tidied up and replaced by a one-line placeholder.
FOLLOWUP_LABELS = {
    FollowUpKind.HOST: "Host",
    FollowUpKind.GUEST_TEAMS: "Guest-team",
}


@dataclasses.dataclass
class FollowUpReminder:
    """A reminder for a casting committee member to follow up before a show.

    Attributes:
        show: The upcoming show that needs a human follow-up.
        kind: Which follow-up is needed (host or guest teams).
        contact: The casting committee member responsible for the follow-up,
            as listed in the spreadsheet (e.g. "Cody").
    """

    show: Show
    kind: FollowUpKind
    contact: str


# Identifies this bot's follow-up reminder messages in Slack message metadata,
# so later runs can find them and check for :+1: acknowledgments.
FOLLOWUP_EVENT_TYPE = "cc_followup_reminder"


def followup_metadata(reminder: FollowUpReminder) -> dict:
    """Build the Slack message metadata that identifies a follow-up reminder.

    Args:
        reminder: The follow-up reminder being posted.

    Returns:
        A metadata dict suitable for chat.postMessage, uniquely identifying
        the (show, kind) pair so future runs can detect acknowledgments.
    """
    return {
        "event_type": FOLLOWUP_EVENT_TYPE,
        "event_payload": {
            "show_date": reminder.show.date.isoformat(),
            "kind": reminder.kind.value,
        },
    }


# Identifies this bot's casting-alert messages in Slack message metadata. Only
# the ones posted to a channel are tagged; alerts sent as DMs are never tidied
# up, since reading a DM's history would need scopes the bot does not have.
CASTING_ALERT_EVENT_TYPE = "casting_alert"


def casting_alert_metadata(alerts: list[CastingAlert]) -> dict:
    """Build the Slack message metadata that identifies a casting alert.

    Args:
        alerts: The alerts combined into the message being posted.

    Returns:
        A metadata dict suitable for chat.postMessage, recording which shows
        the alert covers so a later run can tell when it has gone stale.
    """
    return {
        "event_type": CASTING_ALERT_EVENT_TYPE,
        "event_payload": {
            "show_dates": ",".join(
                sorted({alert.show.date.isoformat() for alert in alerts})
            ),
        },
    }


# Marks the short placeholder text left behind when the bot tidies up one of
# its own outdated messages. Later runs use it to recognize a message they
# have already tidied, so it is not rewritten every day.
TOMBSTONE_PREFIX = "🧹"


def format_tombstone(summary: str, reason: str) -> str:
    """Write the placeholder text that replaces an outdated bot message.

    The message itself is edited rather than deleted, so this text has to
    stand alone for anyone scrolling back: it says what used to be here and
    why it is gone.

    Args:
        summary: What the original message was, e.g. "Host follow-up reminder
            for the Aug 22 show".
        reason: Why it is no longer relevant, e.g. "that show has passed".

    Returns:
        The one-line replacement text.
    """
    return f"{TOMBSTONE_PREFIX} _{summary} — {reason}._"


def _followup_footer() -> str:
    return (
        "\n\nOnce you've reached out, please react to this message with a "
        ":+1: and I'll stop reminding you.\n\n"
        "🤖 _If you have any issues with this automation, please contact "
        "Greg Edelston._"
    )


def _show_brand(show: Show) -> str:
    return SHOW_BRANDS.get(show.venue, show.venue.value)


def _venue_directions(show: Show) -> str:
    return VENUE_DIRECTIONS.get(show.venue, show.venue.value)


def format_host_followup_reminder(reminder: FollowUpReminder, mention: str) -> str:
    """Write the #casting-committee reminder to follow up with a show's host.

    Args:
        reminder: The follow-up reminder to format.
        mention: Slack mention text for the responsible contact (e.g.
            "<@U123ABC>", or a plain name if the user couldn't be resolved).

    Returns:
        The full Slack message text, including a copyable sample message.
    """
    show = reminder.show
    brand = _show_brand(show)
    formatted_date = show.date.strftime("%A, %B %-d")
    host = show.host.strip() or "(host TBD)"

    todo_lines = ["• Confirm they're still available to host the show"]
    sample_theme = ""
    if show.theme.strip():
        todo_lines.append(
            f"• Make sure they know the show's theme is *{show.theme.strip()}*, "
            f"that they're our main ambassador for the theme, and ask them to "
            f"find some ways to incorporate it into their hosting"
        )
        sample_theme = (
            f" Also, this show's theme is *{show.theme.strip()}* — as host, "
            f"you're our main ambassador for the theme, so we'd love for you "
            f"to find some fun ways to work it into your hosting!"
        )
    todo_lines.append(
        "• Remind them that all the info they need is in the show's Slack channel"
    )

    sample = (
        f"> Hey {host}! Just checking in ahead of {brand} on {formatted_date} — "
        f"are you still good to host?{sample_theme} All the info you need is in "
        f"the show's Slack channel. Thanks so much! 🎉"
    )

    return (
        f"👋 Hey {mention}! *{brand}* on *{formatted_date}* is one week out "
        f"(or less), and you're the Host CC Contact. Please reach out to our "
        f"host, *{host}*, to:\n" + "\n".join(todo_lines) + "\n\n"
        f"Here's a sample message you're welcome to copy:\n{sample}"
        + _followup_footer()
    )


def format_guest_teams_followup_reminder(
    reminder: FollowUpReminder, mention: str
) -> str:
    """Write the #casting-committee reminder to follow up with guest teams.

    Args:
        reminder: The follow-up reminder to format.
        mention: Slack mention text for the responsible contact (e.g.
            "<@U123ABC>", or a plain name if the user couldn't be resolved).

    Returns:
        The full Slack message text, including a copyable sample message.
    """
    show = reminder.show
    brand = _show_brand(show)
    where = _venue_directions(show)
    formatted_date = show.date.strftime("%A, %B %-d")
    teams = show.guest_teams()
    teams_text = ", ".join(teams) if teams else "(no guest teams cast yet)"

    todo_lines = [
        "• Confirm they're ready for the show",
        f"• Confirm the where & when: {where}; call time is generally 6:55 PM "
        f"for the 8:00 showtime, but arriving a bit later is OK if they'd prefer",
        "• Ask them to remind us of their social media handles so we can tag "
        "them in our promotional posts",
        "• Offer to send them some promotional materials they can use in "
        "their own social posts",
    ]

    sample = (
        f"> Hey folks! Looking forward to having you at {brand} at {where} on "
        f"{formatted_date}! A few things:\n"
        f"> 1. Are you all set for the show? Call time is generally 6:55 PM "
        f"for the 8:00 showtime — if you'd prefer to arrive a bit later, "
        f"that's totally fine, just let us know.\n"
        f"> 2. Could you remind us of your social media handles so we can tag "
        f"you in our promotional posts?\n"
        f"> 3. We'd be happy to send you some promotional materials you can "
        f"use in your own social posts — just say the word!\n"
        f"> See you soon! 🎉"
    )

    return (
        f"👋 Hey {mention}! *{brand}* on *{formatted_date}* is one week out "
        f"(or less), and you're the Guest Team CC Contact. Please reach out "
        f"to the guest teams ({teams_text}) to:\n" + "\n".join(todo_lines) + "\n\n"
        f"Here's a sample message you're welcome to copy:\n{sample}"
        + _followup_footer()
    )


def format_followup_reminder(reminder: FollowUpReminder, mention: str) -> str:
    """Write the #casting-committee reminder message for a follow-up.

    Args:
        reminder: The follow-up reminder to format.
        mention: Slack mention text for the responsible contact.

    Returns:
        The full Slack message text for the reminder's kind.
    """
    match reminder.kind:
        case FollowUpKind.HOST:
            return format_host_followup_reminder(reminder, mention)
        case FollowUpKind.GUEST_TEAMS:
            return format_guest_teams_followup_reminder(reminder, mention)


def format_alerts(alerts: list[CastingAlert]) -> str:
    """Write a friendly message to send the responsible party via Slack for one or more alerts."""
    if not alerts:
        return ""

    config_url = "https://docs.google.com/spreadsheets/d/1sOcW4siUOLxd5Mt6WeOQ9vk05LZXDA6rHXulHcdQP4A/edit?gid=1914067327#gid=1914067327"
    footer = (
        f"\n\n⚙️ _Note: You can configure deadlines and who gets tagged on the "
        f"<{config_url}|Alerts Config tab> of the performance casting spreadsheet._\n"
        f"❓ _If you need any help, feel free to reach out to Greg Edelston._\n\n"
        f"Thanks! 💖"
    )

    if len(alerts) == 1:
        alert = alerts[0]
        formatted_date = alert.show.date.strftime("%B %d, %Y")
        formatted_deadline = alert.deadline.strftime("%B %d, %Y")
        article = "" if alert.role == Role.TEAMS else "a "

        msg = (
            f"Hey there! 👋 Just a quick heads-up that we're still missing {article}"
            f"*{alert.role.value}* for the upcoming show on *{formatted_date}* "
            f"at *{alert.show.venue.value}*. The ideal deadline for this was "
            f"*{formatted_deadline}*."
        )

        if alert.role == Role.TEAMS:
            cast_teams = alert.show.real_teams()
            if cast_teams:
                msg += f" (Currently cast: {', '.join(cast_teams)})"

        return (
            msg + " Please update the casting sheet once you get this sorted." + footer
        )

    message_lines = [
        "Hey there! 👋 Just a quick heads-up that we're still missing the following roles for upcoming shows:"
    ]

    for alert in alerts:
        formatted_date = alert.show.date.strftime("%B %d, %Y")
        formatted_deadline = alert.deadline.strftime("%B %d, %Y")
        article = "" if alert.role == Role.TEAMS else "a "

        extra_info = ""
        if alert.role == Role.TEAMS:
            cast_teams = alert.show.real_teams()
            if cast_teams:
                extra_info = f" (Currently cast: {', '.join(cast_teams)})"

        message_lines.append(
            f"• {article}*{alert.role.value}* for the show on *{formatted_date}* "
            f"at *{alert.show.venue.value}* (deadline was *{formatted_deadline}*){extra_info}"
        )

    message_lines.append("\nPlease update the casting sheet once you get this sorted.")

    return "\n".join(message_lines) + footer
