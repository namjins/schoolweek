import sys
import types
import unittest
from unittest.mock import Mock, patch

import schoolweek_desktop as desktop


class MacMenuTests(unittest.TestCase):
    def test_menu_actions_are_dispatched_by_tk_and_stop_after_cleanup(self):
        root = Mock()
        remove = Mock()
        menu = Mock(return_value=remove)
        show, dashboard, quit_app = Mock(), Mock(), Mock()
        with patch.object(desktop.sys, 'platform', 'darwin'), \
             patch.dict(sys.modules, {'schoolweek_mac_menu': types.SimpleNamespace(create_menu_bar_item=menu)}):
            cleanup = desktop.create_tray(root, show, dashboard, quit_app, Mock())

        callbacks = menu.call_args.args[1]
        dispatch = root.after.call_args.args[1]
        root.after.reset_mock()
        for callback in callbacks:
            callback()
        root.after.assert_not_called()
        for action in (show, dashboard, quit_app):
            dispatch()
            action.assert_called_once_with()
        cleanup()
        remove.assert_called_once_with()
        root.after.reset_mock()
        dispatch()
        root.after.assert_not_called()
