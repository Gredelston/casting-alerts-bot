#!/usr/bin/env python3

"""
Core business logic for the Casting Alerts Bot.

This module contains the purely functional rules of the application.
It compares scheduled shows against defined casting expectations and
deadlines to identify missing roles and generate actionable alerts.
"""

import collections
import datetime
import logging
import zoneinfo

import slack_sdk.errors

import models
import slack

logger = logging.getLogger(__name__)

LOCAL_TIMEZONE = zoneinfo.ZoneInfo("America/Denver")

CASTING_COMMITTEE_CHANNEL = "#casting-committee"

# How far in advance of a show the follow-up reminders begin.
FOLLOWUP_LEAD_TIME = datetime.timedelta(days=7)

# How far in advance of a show its CC contacts must be assigned. Deliberately a
# week earlier than FOLLOWUP_LEAD_TIME, so there is runway to fill the gap
# before the follow-up reminders are due to go out.
CC_CONTACT_LEAD_TIME = datetime.timedelta(days=14)

# How far back to search #casting-committee for prior reminders and their
# acknowledgments. Comfortably covers the reminder window.
FOLLOWUP_LOOKBACK = datetime.timedelta(days=14)

# Short names used in the spreadsheet's CC Contact columns, mapped to the
# contacts' full names on Slack.
CC_CONTACT_FULL_NAMES = {
    "cody": "Cody Esser",
    "chris": "Chris Anderson",
    "greg": "Greg Edelston",
}


def find_unfilled_roles(
    upcoming_shows: list[models.Show], casting_rules: list[models.CastingRule]
) -> list[models.CastingAlert]:
    """Identify roles that should have been cast but remain unfilled.

    Evaluates upcoming shows against the specified casting rules to determine
    if any deadlines have been missed for required roles.

    Args:
        upcoming_shows: A list of future Show objects to evaluate.
        casting_rules: A list of CastingRule objects detailing casting
            expectations.

    Returns:
        A list of CastingAlert objects for each missed casting deadline.
    """
    alerts: list[models.CastingAlert] = []
    for show in upcoming_shows:
        if show.cancelled:
            continue
        for rule in casting_rules:
            if show.venue not in rule.venues:
                continue
            deadline = show.date - rule.deadline
            if deadline > datetime.date.today():
                continue
            is_met: bool
            match rule.role:
                case models.Role.TEAMS:
                    is_met = len(show.real_teams()) >= 3
                case models.Role.HOST:
                    is_met = bool(show.host.strip())
                case models.Role.STAGE_MANAGER:
                    is_met = bool(show.stage_manager.strip())
                case models.Role.GREETER:
                    is_met = bool(show.greeter.strip())
                case _:
                    # Roles with no casting deadline of their own, such as the
                    # CC contacts, are alerted on separately.
                    continue
            if not is_met:
                alerts.append(
                    models.CastingAlert(
                        show=show,
                        role=rule.role,
                        responsible_party=rule.responsible_party,
                        deadline=deadline,
                    )
                )
    return alerts


def dispatch_alerts(
    alerts: list[models.CastingAlert],
    slack_client: slack.SlackClient,
) -> None:
    """Send all generated casting alerts to their responsible parties via Slack.

    Args:
        alerts: A list of CastingAlert objects representing missed deadlines.
        slack_client: An initialized SlackClient to handle message dispatching.
    """
    logger.info(f"Dispatching {len(alerts)} casting alerts...")
    alerts_by_party = collections.defaultdict(list)
    for alert in alerts:
        alerts_by_party[alert.responsible_party].append(alert)

    for responsible_party, party_alerts in alerts_by_party.items():
        # Only channel messages are tagged: the metadata exists so the cleanup
        # pass can recognize the message later, and the bot can only read back
        # the history of a channel, not of a DM.
        metadata = None
        if responsible_party.startswith("#"):
            metadata = models.casting_alert_metadata(party_alerts)
        # post_message automatically handles routing "#channels" vs "Real Names"
        slack_client.post_message(
            conversation_id=responsible_party,
            message=models.format_alerts(party_alerts),
            metadata=metadata,
        )
    logger.info("Finished dispatching alerts.")


def find_missing_cc_contacts(
    upcoming_shows: list[models.Show],
    today: datetime.date,
) -> list[models.CastingAlert]:
    """Identify upcoming shows with no CC contact assigned for a follow-up.

    The pre-show follow-up reminders are addressed to the CC contacts named on
    the casting sheet, so a blank contact silently costs us the reminder
    altogether. Surfacing it as a missing-role alert keeps the gap visible
    while there is still time to assign somebody.

    Args:
        upcoming_shows: A list of future Show objects to evaluate.
        today: The current date.

    Returns:
        A list of CastingAlert objects, one per unassigned CC contact.
    """
    alerts: list[models.CastingAlert] = []
    for show in upcoming_shows:
        if show.cancelled:
            continue
        if show.date - today > CC_CONTACT_LEAD_TIME:
            continue
        for role, contact in (
            (models.Role.HOST_CC_CONTACT, show.host_cc_contact),
            (models.Role.GUEST_CC_CONTACT, show.guest_cc_contact),
        ):
            if contact.strip():
                continue
            alerts.append(
                models.CastingAlert(
                    show=show,
                    role=role,
                    responsible_party=CASTING_COMMITTEE_CHANNEL,
                    deadline=show.date - CC_CONTACT_LEAD_TIME,
                )
            )
    logger.info("Found %d shows missing a CC contact.", len(alerts))
    return alerts


def find_due_followups(
    upcoming_shows: list[models.Show],
    today: datetime.date,
) -> list[models.FollowUpReminder]:
    """Identify pre-show follow-ups whose reminder window has begun.

    A follow-up is due starting one week before the show. Shows without a
    CC contact listed for a given follow-up are skipped with a warning,
    since there is nobody to remind. The guest-team follow-up is likewise
    skipped when no guest teams are cast, since there is nobody to reach
    out to.

    Args:
        upcoming_shows: A list of future Show objects to evaluate.
        today: The current date.

    Returns:
        A list of FollowUpReminder objects for follow-ups within the window.
    """
    reminders: list[models.FollowUpReminder] = []
    for show in upcoming_shows:
        if show.cancelled:
            continue
        if show.date - today > FOLLOWUP_LEAD_TIME:
            continue
        for kind, contact in (
            (models.FollowUpKind.HOST, show.host_cc_contact),
            (models.FollowUpKind.GUEST_TEAMS, show.guest_cc_contact),
        ):
            if not contact.strip():
                # There is nobody to address the reminder to. The gap is
                # reported separately by find_missing_cc_contacts.
                logger.warning(
                    "Show on %s has no %s CC contact listed; skipping follow-up "
                    "reminder. Please fill it in on the casting spreadsheet.",
                    show.date,
                    kind.value,
                )
                continue
            if kind is models.FollowUpKind.GUEST_TEAMS and not show.guest_teams():
                # Only house teams and/or unfilled placeholder slots, so there
                # is no guest to reach out to. The empty slot is reported
                # separately by the Teams casting rule.
                logger.warning(
                    "Show on %s has no guest teams cast (team order: %s); "
                    "skipping the guest-team follow-up reminder.",
                    show.date,
                    show.real_teams(),
                )
                continue
            reminders.append(
                models.FollowUpReminder(show=show, kind=kind, contact=contact)
            )
    logger.info("Found %d follow-up reminders in the window.", len(reminders))
    return reminders


def _followup_key(message: dict) -> tuple[str, str] | None:
    """Extract the (show_date, kind) key from a reminder message's metadata.

    Args:
        message: A Slack message dictionary from conversations.history.

    Returns:
        The (show_date, kind) key if the message is one of our follow-up
        reminders, otherwise None.
    """
    metadata = message.get("metadata") or {}
    if metadata.get("event_type") != models.FOLLOWUP_EVENT_TYPE:
        return None
    payload = metadata.get("event_payload") or {}
    show_date = payload.get("show_date")
    kind = payload.get("kind")
    if not show_date or not kind:
        return None
    return (show_date, kind)


def _is_acknowledged(message: dict) -> bool:
    """Check whether a Slack message has a :+1: reaction.

    Args:
        message: A Slack message dictionary from conversations.history.

    Returns:
        True if anyone reacted with :+1: (including skin-tone variants).
    """
    for reaction in message.get("reactions", []):
        if reaction["name"].split("::")[0] in ("+1", "thumbsup"):
            return True
    return False


def _contact_mention(contact: str, slack_client: slack.SlackClient) -> str:
    """Build the Slack mention text for a CC contact.

    Args:
        contact: The contact as listed in the spreadsheet (e.g. "Cody").
        slack_client: An initialized SlackClient for user lookups.

    Returns:
        A "<@USER_ID>" mention if the contact can be resolved to a Slack
        user, otherwise their name in bold.
    """
    full_name = CC_CONTACT_FULL_NAMES.get(contact.strip().lower(), contact.strip())
    user_id = slack_client.get_user_id_by_name(full_name, allow_none=True)
    if user_id:
        return f"<@{user_id}>"
    logger.warning("Could not find Slack user for CC contact '%s'.", full_name)
    return f"*{full_name}*"


def _read_committee_channel(
    slack_client: slack.SlackClient,
) -> tuple[str, list[dict]] | None:
    """Resolve #casting-committee and read its recent history.

    Args:
        slack_client: An initialized SlackClient for channel operations.

    Returns:
        A (channel_id, messages) pair, or None if the channel or the scopes
        needed to read it are unavailable. Neither the reminders nor the
        cleanup pass are worth failing the whole job over, so that case is
        logged and left to the caller to skip.
    """
    now = datetime.datetime.now(LOCAL_TIMEZONE)
    try:
        channel_id = slack_client.get_channel_id_by_name(CASTING_COMMITTEE_CHANNEL)
        slack_client.join_channel(channel_id)
        messages = slack_client.fetch_channel_messages(
            channel_id, oldest=(now - FOLLOWUP_LOOKBACK).timestamp()
        )
    except slack_sdk.errors.SlackApiError as e:
        if e.response["error"] == "missing_scope":
            logger.error(
                "Slack token is missing scopes needed to read %s "
                "(channels:read, channels:history, channels:join; plus "
                "groups:read and groups:history if the channel is private). "
                "Please add them to the Slack app and reinstall it. Skipping "
                "follow-ups and message cleanup. Error: %s",
                CASTING_COMMITTEE_CHANNEL,
                e,
            )
            return None
        raise
    except ValueError as e:
        logger.error(
            "Could not find the %s channel; skipping follow-up reminders and "
            "message cleanup. If the channel is private, the bot must be "
            "invited to it and the Slack token needs the groups:read and "
            "groups:history scopes. Error: %s",
            CASTING_COMMITTEE_CHANNEL,
            e,
        )
        return None
    return channel_id, messages


def dispatch_followups(
    reminders: list[models.FollowUpReminder],
    slack_client: slack.SlackClient,
) -> None:
    """Post follow-up reminders to #casting-committee, respecting :+1: acks.

    Reads the channel's recent history to find previously-posted reminders
    (identified by message metadata). A reminder is skipped if any prior
    reminder for the same (show, kind) has a :+1: reaction, or if one was
    already posted today.

    Args:
        reminders: The follow-up reminders currently in their window.
        slack_client: An initialized SlackClient for channel operations.
    """
    if not reminders:
        logger.info("No follow-up reminders to dispatch.")
        return

    channel = _read_committee_channel(slack_client)
    if channel is None:
        return
    channel_id, messages = channel
    now = datetime.datetime.now(LOCAL_TIMEZONE)

    acknowledged: set[tuple[str, str]] = set()
    posted_today: set[tuple[str, str]] = set()
    for message in messages:
        key = _followup_key(message)
        if key is None:
            continue
        if _is_acknowledged(message):
            acknowledged.add(key)
        message_date = datetime.datetime.fromtimestamp(
            float(message["ts"]), tz=LOCAL_TIMEZONE
        ).date()
        if message_date == now.date():
            posted_today.add(key)

    for reminder in reminders:
        key = (reminder.show.date.isoformat(), reminder.kind.value)
        if key in acknowledged:
            logger.info("Follow-up %s already acknowledged with :+1:.", key)
            continue
        if key in posted_today:
            logger.info("Follow-up %s already posted today.", key)
            continue
        mention = _contact_mention(reminder.contact, slack_client)
        slack_client.post_message(
            conversation_id=channel_id,
            message=models.format_followup_reminder(reminder, mention),
            metadata=models.followup_metadata(reminder),
        )
    logger.info("Finished dispatching follow-up reminders.")


def _format_show_date(iso_date: str) -> str:
    """Render an ISO show date from message metadata for human prose.

    Args:
        iso_date: A show date as stored in message metadata, e.g. "2026-08-22".

    Returns:
        The date as e.g. "Aug 22", or the raw string if it cannot be parsed.
    """
    try:
        return datetime.date.fromisoformat(iso_date).strftime("%b %-d")
    except ValueError:
        return iso_date


def _show_date_is_past(iso_date: str, today: datetime.date) -> bool:
    """Check whether an ISO show date from metadata is before today.

    Args:
        iso_date: A show date as stored in message metadata.
        today: The current date.

    Returns:
        True if the date parses and is in the past. An unparseable date is
        treated as not past, so a message is never tidied up on a guess.
    """
    try:
        return datetime.date.fromisoformat(iso_date) < today
    except ValueError:
        return False


def _followup_summary(show_date: str, kind: str) -> str:
    """Describe a follow-up reminder in one phrase, for its tombstone text.

    Args:
        show_date: The show's ISO date, from the message's metadata.
        kind: The FollowUpKind value, from the message's metadata.

    Returns:
        A phrase such as "Host follow-up reminder for the Aug 22 show".
    """
    try:
        label = models.FOLLOWUP_LABELS[models.FollowUpKind(kind)]
    except ValueError:
        # Metadata written by an older (or newer) version of the bot.
        label = kind
    return f"{label} follow-up reminder for the {_format_show_date(show_date)} show"


def _alert_show_dates(message: dict) -> list[str] | None:
    """Extract the show dates a casting-alert message covers.

    Args:
        message: A Slack message dictionary from conversations.history.

    Returns:
        The ISO show dates the alert covers if the message is one of our
        casting alerts, otherwise None. The list may be empty if the alert
        predates this metadata.
    """
    metadata = message.get("metadata") or {}
    if metadata.get("event_type") != models.CASTING_ALERT_EVENT_TYPE:
        return None
    payload = metadata.get("event_payload") or {}
    return [d for d in (payload.get("show_dates") or "").split(",") if d]


def _stale_followups(
    messages: list[dict], today: datetime.date
) -> list[tuple[dict, str]]:
    """Pick out the follow-up reminders that no longer need to be read.

    A reminder is worth keeping in full only while it is the live ask: the
    most recent reminder for its (show, kind), not yet acknowledged, for a
    show that has not happened yet. Everything else is the daily repeat that
    crowds the channel.

    Args:
        messages: Recent messages from #casting-committee.
        today: The current date.

    Returns:
        A list of (message, replacement text) pairs.
    """
    groups: dict[tuple[str, str], list[dict]] = collections.defaultdict(list)
    for message in messages:
        key = _followup_key(message)
        if key is not None:
            groups[key].append(message)

    stale: list[tuple[dict, str]] = []
    for (show_date, kind), group in groups.items():
        group.sort(key=lambda m: float(m["ts"]))
        # An acknowledgment applies to the follow-up, not to the one message
        # it happened to land on, so any :+1: in the group retires all of them.
        acknowledged = any(_is_acknowledged(m) for m in group)
        for index, message in enumerate(group):
            if _show_date_is_past(show_date, today):
                reason = "that show has already happened"
            elif acknowledged:
                reason = "this follow-up is done"
            elif index < len(group) - 1:
                reason = "superseded by a newer reminder"
            else:
                # The live ask. Leave it alone.
                continue
            stale.append(
                (
                    message,
                    models.format_tombstone(_followup_summary(show_date, kind), reason),
                )
            )
    return stale


def _stale_alerts(messages: list[dict], today: datetime.date) -> list[tuple[dict, str]]:
    """Pick out the casting alerts that no longer describe anything actionable.

    Each alert message restates every gap the bot knows about, so an earlier
    one is fully replaced by a later one. The most recent alert stays until
    every show it names has come and gone.

    Args:
        messages: Recent messages from #casting-committee.
        today: The current date.

    Returns:
        A list of (message, replacement text) pairs.
    """
    alerts = [
        (m, dates) for m in messages if (dates := _alert_show_dates(m)) is not None
    ]
    alerts.sort(key=lambda pair: float(pair[0]["ts"]))

    stale: list[tuple[dict, str]] = []
    for index, (message, show_dates) in enumerate(alerts):
        if index < len(alerts) - 1:
            reason = "replaced by a newer alert"
        elif show_dates and all(
            _show_date_is_past(show_date, today) for show_date in show_dates
        ):
            reason = "those shows have already happened"
        else:
            # Still the current picture of what needs casting.
            continue
        summary = "Casting alert"
        if show_dates:
            summary += " for the " + ", ".join(map(_format_show_date, show_dates))
            summary += " show" if len(show_dates) == 1 else " shows"
        stale.append((message, models.format_tombstone(summary, reason)))
    return stale


def cleanup_stale_messages(
    slack_client: slack.SlackClient, today: datetime.date
) -> None:
    """Replace the bot's outdated #casting-committee messages with placeholders.

    Reminders repeat daily and alerts repeat twice a week, so the channel
    fills up with long messages that no longer ask for anything. Each spent
    one is edited down to a single line saying what it was and why it went
    away.

    They are edited rather than deleted on purpose. An edit keeps the message
    metadata and the :+1: reactions that dispatch_followups reads to decide
    whether a reminder still needs repeating, and it leaves any replies people
    made in the message's thread where they are; deleting the message would
    take both with it.

    Args:
        slack_client: An initialized SlackClient for channel operations.
        today: The current date.
    """
    channel = _read_committee_channel(slack_client)
    if channel is None:
        return
    channel_id, messages = channel

    tidied = 0
    for message, replacement in _stale_followups(messages, today) + _stale_alerts(
        messages, today
    ):
        if message.get("text", "").startswith(models.TOMBSTONE_PREFIX):
            # Already tidied up on an earlier run.
            continue
        try:
            slack_client.update_message(
                channel_id=channel_id,
                timestamp=message["ts"],
                message=replacement,
                metadata=message.get("metadata"),
            )
        except slack_sdk.errors.SlackApiError as e:
            # Tidying is cosmetic; never fail the run over it.
            logger.warning("Could not tidy up message %s: %s", message["ts"], e)
            continue
        tidied += 1
    logger.info(
        "Tidied up %d outdated messages in %s.", tidied, CASTING_COMMITTEE_CHANNEL
    )
