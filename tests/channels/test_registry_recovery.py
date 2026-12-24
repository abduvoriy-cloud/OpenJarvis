"""Registry recovery must not replace helper-module classes.

``ensure_registries_populated()`` reloads channel modules when the registry has
been cleared (the test suite clears it before every test). Reloading a module
that defines an adapter restores its registration. Reloading a *helper* module
restores nothing and instead rebinds its classes: ``ChannelTurnError`` became a
new object, so ``except ChannelTurnError`` in a caller that imported the old one
stopped matching what ``run_channel_turn()`` raised.
"""

from __future__ import annotations

import pytest

from openjarvis.agents import tool_resolver
from openjarvis.channels._stubs import ChannelStatus
from openjarvis.core.registry import ChannelRegistry


class TestChannelRegistryRecovery:
    def test_reload_keeps_channel_turn_class_identity(self) -> None:
        import openjarvis.channels.turn as turn_module

        error_cls = turn_module.ChannelTurnError
        fence = turn_module.fence_untrusted

        ChannelRegistry.clear()
        tool_resolver.ensure_registries_populated()

        # Registrations came back ...
        assert ChannelRegistry.contains("telegram")
        # ... without replacing the helper module's objects.
        assert turn_module.ChannelTurnError is error_cls
        assert turn_module.fence_untrusted is fence

        # The exception is still catchable through the original reference.
        with pytest.raises(error_cls):
            turn_module.run_channel_turn(None, fence("hello"))

    def test_recovered_adapters_still_report_a_status(self) -> None:
        ChannelRegistry.clear()
        tool_resolver.ensure_registries_populated()

        cls = ChannelRegistry.get("telegram")
        assert isinstance(cls().status(), ChannelStatus)

    def test_helper_modules_define_no_channel_adapter(self) -> None:
        """The skip rule is what keeps helper classes stable."""
        import openjarvis.channels.turn as turn_module
        from openjarvis.channels._stubs import BaseChannel

        assert tool_resolver._defines_channel_adapter(turn_module, BaseChannel) is False

        import openjarvis.channels.telegram as telegram_module

        assert (
            tool_resolver._defines_channel_adapter(telegram_module, BaseChannel) is True
        )
