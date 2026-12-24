"""Pairing challenges: out-of-band, single-use, bound and rate limited."""

from __future__ import annotations

from pathlib import Path

from openjarvis.security.pairing import (
    PAIRING_EXPIRED,
    PAIRING_INVALID,
    PAIRING_PAIRED,
    PAIRING_PENDING,
    PAIRING_RATE_LIMITED,
    PAIRING_USED,
    PairingStore,
)


class _Clock:
    def __init__(self, value: float = 1000.0) -> None:
        self.value = value

    def __call__(self) -> float:
        return self.value


def _store(tmp_path: Path, clock: _Clock, **kwargs) -> PairingStore:
    return PairingStore(
        path=tmp_path / "pairing.json",
        clock=clock,
        ttl_seconds=kwargs.pop("ttl_seconds", 300.0),
        **kwargs,
    )


def test_a_code_pairs_exactly_one_bound_identity(tmp_path):
    clock = _Clock()
    store = _store(tmp_path, clock)

    issued = store.issue(
        channel_type="telegram",
        sender_id="42",
        conversation_id="chat-7",
    )
    assert issued.status == PAIRING_PENDING
    assert issued.code

    redeemed = store.redeem(
        issued.code,
        channel_type="telegram",
        sender_id="42",
        conversation_id="chat-7",
    )
    assert redeemed.status == PAIRING_PAIRED
    assert store.is_paired("telegram", "42")
    assert not store.is_paired("telegram", "43")
    assert store.list_paired()[0]["sender_id"] == "42"


def test_a_paired_code_cannot_be_replayed(tmp_path):
    clock = _Clock()
    store = _store(tmp_path, clock)
    issued = store.issue(channel_type="discord", sender_id="u1")

    first = store.redeem(issued.code, channel_type="discord", sender_id="u1")
    second = store.redeem(issued.code, channel_type="discord", sender_id="u1")

    assert first.status == PAIRING_PAIRED
    assert second.status == PAIRING_USED
    assert store.is_paired("discord", "u1")


def test_a_code_is_bound_to_the_named_sender_and_cannot_be_stolen(tmp_path):
    clock = _Clock()
    store = _store(tmp_path, clock)
    issued = store.issue(channel_type="telegram", sender_id="owner")

    stolen = store.redeem(
        issued.code,
        channel_type="telegram",
        sender_id="attacker",
    )
    assert stolen.status == PAIRING_INVALID
    assert not store.is_paired("telegram", "attacker")

    # The attacker's guesses must not burn the legitimate owner's challenge.
    owner = store.redeem(
        issued.code,
        channel_type="telegram",
        sender_id="owner",
    )
    assert owner.status == PAIRING_PAIRED


def test_a_conversation_binding_is_enforced_when_present(tmp_path):
    clock = _Clock()
    store = _store(tmp_path, clock)
    issued = store.issue(
        channel_type="slack",
        sender_id="U1",
        conversation_id="C-allowed",
    )

    wrong_room = store.redeem(
        issued.code,
        channel_type="slack",
        sender_id="U1",
        conversation_id="C-other",
    )
    assert wrong_room.status == PAIRING_INVALID
    assert not store.is_paired("slack", "U1")

    correct_room = store.redeem(
        issued.code,
        channel_type="slack",
        sender_id="U1",
        conversation_id="C-allowed",
    )
    assert correct_room.status == PAIRING_PAIRED


def test_a_code_expires(tmp_path):
    clock = _Clock()
    store = _store(tmp_path, clock, ttl_seconds=60.0)
    issued = store.issue(channel_type="telegram", sender_id="42")
    clock.value += 61

    result = store.redeem(issued.code, channel_type="telegram", sender_id="42")
    assert result.status == PAIRING_EXPIRED
    assert not store.is_paired("telegram", "42")


def test_repeated_failures_temporarily_lock_the_sender(tmp_path):
    clock = _Clock()
    store = _store(tmp_path, clock, failure_limit=3)

    for _ in range(3):
        result = store.redeem(
            "WRONGCOD",
            channel_type="telegram",
            sender_id="42",
        )
        assert result.status == PAIRING_INVALID

    locked = store.redeem(
        "WRONGCOD",
        channel_type="telegram",
        sender_id="42",
    )
    assert locked.status == PAIRING_RATE_LIMITED

    # A different sender is not punished for the first one's guesses.
    issued = store.issue(channel_type="telegram", sender_id="43")
    assert issued.status == PAIRING_PENDING


def test_issuing_codes_is_rate_limited_per_sender(tmp_path):
    clock = _Clock()
    store = _store(tmp_path, clock, issue_limit=2)

    assert store.issue(channel_type="telegram", sender_id="42").code
    assert store.issue(channel_type="telegram", sender_id="42").code
    third = store.issue(channel_type="telegram", sender_id="42")
    assert third.status == PAIRING_RATE_LIMITED
    assert third.code == ""


def test_a_challenge_issued_in_one_process_is_usable_in_another(tmp_path):
    clock = _Clock()
    path = tmp_path / "pairing.json"

    issuer = PairingStore(path=path, clock=clock)
    issued = issuer.issue(channel_type="telegram", sender_id="42")

    # A running server constructed its store before the CLI issued the code.
    server = PairingStore(path=path, clock=clock)
    redeemed = server.redeem(
        issued.code,
        channel_type="telegram",
        sender_id="42",
    )

    assert redeemed.status == PAIRING_PAIRED
    assert server.is_paired("telegram", "42")


def test_plaintext_codes_are_never_persisted(tmp_path):
    clock = _Clock()
    path = tmp_path / "pairing.json"
    store = PairingStore(path=path, clock=clock)
    issued = store.issue(channel_type="telegram", sender_id="42")

    raw = path.read_text(encoding="utf-8")
    assert issued.code.replace("-", "") not in raw
    assert issued.code not in raw
    assert "code_hash" in raw


def test_revoking_a_pairing_removes_it(tmp_path):
    clock = _Clock()
    store = _store(tmp_path, clock)
    issued = store.issue(channel_type="telegram", sender_id="42")
    store.redeem(issued.code, channel_type="telegram", sender_id="42")
    assert store.is_paired("telegram", "42")

    assert store.revoke("telegram", "42") is True
    assert not store.is_paired("telegram", "42")
    assert store.revoke("telegram", "42") is False
