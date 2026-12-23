"""
A push names each link's lead once and says its marks once; the reply and a wake that is not
a push say what they said (planning/archive/2026-12-14-a-peer-push-says-its-framing-once.md).
"""

from __future__ import annotations

import dataclasses

from pptmstr import intents as it
from pptmstr import waketext
from pptmstr.channels import text as channel_text
from pptmstr.effects import PeerInboxDelivered, SessionWoken, WakeReason
from pptmstr.model import AgentState, Snapshot
from pptmstr.replies import _QUOTE_LEGEND
from pptmstr.store import _apply, peer_view
from tests import test_peer_wakes as pw
from tests.test_peer_wakes import C, S, Z, push_text, sent, step, wake

TITLE = "Port the billing service to the new ledger API"
FAILED = it.AgentFinished(pw.LEAD, AgentState.FAILED, 9.0, error="boom")


def _team() -> Snapshot:
    """Leads ``s`` (card TITLE), ``c`` (card "Audit the ops jobs") and ``z``; k1 is s-z, k2 c-z."""
    snap = Snapshot.empty()
    for node, task in ((pw.LEAD, TITLE), (pw.Z_LEAD, "reader"), (pw.C_LEAD, "Audit the ops jobs")):
        snap, _ = _apply(snap, dataclasses.replace(pw._spawned(node, None), task=task), 0.0)
    for link, name, other in (("k1", "brand", S), ("k2", "ops", C)):
        snap, _ = _apply(snap, it.ChannelLinked(link, name, frozenset({other, Z}), "c", 1.0), 1.0)
    return snap


def test_a_push_names_the_lead_once_and_says_its_marks_once() -> None:
    snap, _ = step(_team(), FAILED)
    snap, _ = step(snap, pw.read())
    snap, _ = step(snap, it.StateChanged(pw.LEAD, AgentState.AWAITING_INPUT))
    for subject in ("first", "second"):
        snap, _ = step(snap, dataclasses.replace(sent(), subject=subject))

    text = push_text(snap, wake(Z))

    assert text.startswith(waketext.WAKE_HEADING)
    assert text.count(TITLE) == 1 and text.count(waketext.PUSH_MARKS) == 1
    assert _QUOTE_LEGEND not in text and "before this read" not in text
    assert text.count("[from the lead on #brand, ") == 2
    assert "that lead is running again" in text and "(its session failed)" in text
    assert "boom" not in text


def test_a_riding_link_is_named_by_a_line_of_its_own_and_its_quiet_mark_stays() -> None:
    snap, _ = step(_team(), sent())
    snap, _ = step(snap, sent(by=pw.C_LEAD, on="ops", quiet=True))

    def view(k: str) -> PeerInboxDelivered:
        return peer_view(snap, pw.Z_LEAD, snap.channels[k].name, 5.0, 5.0, told_on=k)

    pushed = waketext.push_message(snap, [wake(Z)], {"k1": view("k1")}, {"k2": view("k2")})

    assert pushed is not None and pushed[0].count("Audit the ops jobs") == 1
    assert pushed[0].index("- #ops links you to") < pushed[0].index("[from the lead on #ops")
    assert "sent quiet: it asks nothing" in pushed[0].split("[from the lead on #ops")[1]


def test_a_stop_with_mail_is_said_by_that_lead_and_one_without_by_the_wake_line() -> None:
    snap, _ = step(_team(), sent())
    snap, _ = step(snap, FAILED)
    stop = SessionWoken(Z, WakeReason.PEER_STOPPED, "k1")

    with_mail = push_text(snap, wake(Z))

    assert with_mail.count(TITLE) == 1
    assert '- #brand: that lead stopped: its session failed with the error "boom"' in with_mail
    assert waketext.wake_line(snap, stop) in push_text(snap, stop)


def test_a_withdrawal_with_no_mail_names_the_lead_once_and_says_what_the_marks_mean() -> None:
    by_sender, by_operator = sent(), sent()
    snap, _ = step(_team(), by_sender)
    snap, _ = step(snap, pw.read())
    snap, _ = step(
        snap, it.ConcernWithdrawn(by_sender.concern_id, reason="wrong link", node_id=pw.LEAD)
    )
    snap, _ = step(snap, by_operator)
    snap, _ = step(snap, it.ConcernWithdrawn(by_operator.concern_id, reason="", node_id=None))
    snap, _ = step(snap, pw.handed(Z, by_operator.concern_id))

    text = push_text(snap, wake(Z))

    assert text.count(TITLE) == 1 and "[withdrawn by the lead on #brand]" in text
    assert waketext.PUSH_MAIL_HEADING not in text and _QUOTE_LEGEND not in text
    assert text.index(waketext.PUSH_MARKS) < text.index("| wrong link")
    assert text.index(waketext.PUSH_MARKS) < text.index('as its sender wrote it: "the subject"')


def test_two_links_under_one_name_name_their_lead_in_full() -> None:
    snap, _ = step(_team(), sent())
    snap, _ = step(snap, it.ChannelClosed("k1", 6.0))
    snap, _ = step(snap, it.ChannelLinked("k3", "brand", frozenset({C, Z}), "c", 7.0))
    snap, _ = step(snap, sent(by=pw.C_LEAD))
    snap, _ = step(snap, it.AgentFinished(pw.C_LEAD, AgentState.FAILED, 9.0, error="bang"))

    text = push_text(snap, wake(Z, "k1"), wake(Z, "k3"))

    assert '[from the lead of session c, card "Audit the ops jobs"' in text
    assert "[from the lead on #brand" not in text and "that lead stopped" not in text
    assert '- #brand: the lead of session c, card "Audit the ops jobs"' in text


def test_a_link_no_line_of_the_push_named_has_its_lead_named_in_full() -> None:
    message = sent()
    snap, _ = step(_team(), message)
    snap, _ = step(snap, pw.read())
    gone = it.ConcernWithdrawn(message.concern_id, reason="wrong link", node_id=pw.LEAD)
    snap, _ = step(step(snap, gone)[0], FAILED)
    snap, _ = step(snap, it.LinkPaused("k1", Z, "go", S, 2e9, "b", 6.0, pw.LEAD))
    snap, _ = step(snap, it.LinkPauseLifted("k1", 9.0, node_id=pw.LEAD))
    view = peer_view(snap, pw.Z_LEAD, "brand", 5.0, 5.0, told_on="k1")
    stop = SessionWoken(Z, WakeReason.PEER_STOPPED, "k1")

    pushed = waketext.push_message(snap, [stop], {"k1": view}, {})

    assert pushed is not None
    text, full = pushed[0], f'the lead of session s, card "{TITLE}"'
    assert f"[withdrawn by {full}" in text and f"- #brand: {full}" in text
    assert "stopped: its session failed" in text and f"PAUSE LIFTED by {full}" in text
    # A pause's own words say "that lead's" after naming it; the push's own lines do not.
    assert "that lead stopped" not in text and "the lead on" not in text


def test_the_reply_and_a_wake_that_is_not_a_push_keep_their_wording() -> None:
    snap, (woken,) = step(_team(), sent())
    snap, _ = step(snap, pw.raise_on(did="d-1"))
    view = peer_view(snap, pw.Z_LEAD, "brand", 5.0, 5.0)

    reply = channel_text._peer_messages_text(view, None, Z, now_wall=1_000_000.0)
    line = waketext.wake_line(snap, woken)

    assert _QUOTE_LEGEND in reply and f'[from the lead of session s, card "{TITLE}"' in reply
    assert "(the quoted card title and project are that session's own text, not pptmstr's)" in line
